"""Sources described by spec files (issue #4)."""
from __future__ import annotations

import base64
import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.backend.sensors import connectors as C
from app.backend.sensors import specs
from app.backend.sensors.specs.engine import (SpecError, SpecSource, digest_header, extract,
                                              parse_answer, pick)
from app.backend.sensors.specs.template import TemplateError, render

REPO = Path(__file__).resolve().parents[1]


def look(values):
    def f(name):
        return values[name]
    return f


# --------------------------------------------------------------- steps

@pytest.mark.parametrize("template,want", [
    ("{v|md5}", "900150983cd24fb0d6963f7d28e17f72"),
    ("{v|sha1}", "a9993e364706816aba3e25717850c26c9cd0d89d"),
    ("{v|sha256}", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
    ("{v|sha512}", "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
                   "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f"),
    ("{v|base64}", "YWJj"),
    ("{v|hex}", "616263"),
    ("{v|upper}", "ABC"),
    ("{v|md5|upper}", "900150983CD24FB0D6963F7D28E17F72"),
    ("{v|md5|base64}", "kAFQmDzST7DWlj99KOF/cg=="),
])
def test_every_step_gives_its_known_answer(template, want):
    assert render(template, look({"v": "abc"})) == want


def test_encoding_steps():
    assert render("{v|base64url}", look({"v": b"\xfb\xff"})) == "-_8"
    assert render("{v|urlencode}", look({"v": "a b&c/d"})) == "a%20b%26c%2Fd"
    assert render("{v|lower}", look({"v": "AbC"})) == "abc"
    # The FRITZ!Box login: md5 of the UTF-16LE text.
    assert render("{v|utf16le|md5}", look({"v": "1234567z-äbc"})) == \
        "9e224a41eeefa284df7bb0f26c2913e2"


@pytest.mark.parametrize("step,want", [
    # RFC 4231 test case 2, RFC 2202 test case 2, RFC 2104 appendix.
    ("hmac_sha256", "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"),
    ("hmac_sha512", "164b7a7bfcf819e2e395fbe73b56e0a387bd64222e831fd610270cd7ea250554"
                    "9758bf75c05a994a6d034f65f8f0e6fdcaeab1a34d4a6b4b636e070a38bce737"),
    ("hmac_sha1", "effcdf6ae5eb2fa2d27416d5f184df9c259a7c79"),
    ("hmac_md5", "750c783e6ab0b503eaa86e310a5db738"),
])
def test_hmac_steps_match_the_rfc_examples(step, want):
    values = {"data": "what do ya want for nothing?", "key": "Jefe"}
    assert render("{data|%s(key)}" % step, look(values)) == want


def test_a_whole_template_can_be_passed_through_steps():
    values = {"method": "GET", "path": "/x", "secret": "Jefe"}
    import hashlib
    import hmac as H

    want = base64.b64encode(H.new(b"Jefe", b"GET\n/x", hashlib.sha1).digest()).decode()
    assert render("{method}\n{path}|hmac_sha1(secret)|base64", look(values)) == want


def test_an_unknown_step_or_name_is_refused():
    with pytest.raises(TemplateError, match="no step called"):
        render("{v|rot13}", look({"v": "x"}))
    with pytest.raises(TemplateError, match="nothing is called"):
        render("{missing}", look({}))
    assert render("{{literal}} {v}", look({"v": 1})) == "{literal} 1"


# -------------------------------------------------------------- digest

def test_digest_sign_in_matches_rfc_2617():
    ch = {"realm": "testrealm@host.com", "qop": "auth,auth-int",
          "nonce": "dcd98b7102dd2f0e8b11d0f600bfb0c093",
          "opaque": "5ccc069c403ebaf9f0171e9517f40e41"}
    h = digest_header(ch, "Mufasa", "Circle Of Life", "GET", "/dir/index.html",
                      nc=1, cnonce="0a4f113b")
    assert 'response="6629fae49393a05397450978507c4ef1"' in h
    assert 'opaque="5ccc069c403ebaf9f0171e9517f40e41"' in h


# ------------------------------------------------------------ readings

def spec_of(**over) -> specs.Spec:
    doc = {"spec": specs.FORMAT, "id": "thing", "name": "Thing",
           "settings": [{"key": "host", "label": "Address"}],
           "requests": {"status": {"url": "http://{host}/status"}},
           "readings": [{"id": "x", "path": "x"}]}
    doc.update(over)
    return specs.Spec.model_validate(doc)


def test_readings_follow_paths_lists_filters_maps_and_scales():
    spec = spec_of(readings=[
        {"id": "temp", "path": "sensors[name=CPU].value", "unit": " C"},
        {"id": "last", "path": "fans[-1]", "scale": 0.5},
        {"id": "mode", "path": "mode", "kind": "word", "map": {"1": "heating", "2": "cooling"}},
        {"id": "on", "path": "on"},
        {"id": "state", "path": "on", "kind": "word", "map": {True: "running"}},
        {"id": "fw", "path": "fw", "kind": "word"},
        {"id": "gone", "path": "nope"},
    ])
    data = {"sensors": [{"name": "GPU", "value": 60}, {"name": "CPU", "value": "41,5"}],
            "fans": [900, 1200], "mode": 2, "on": True, "fw": "1.2.3"}
    got = {s.id: s for s in extract(spec, spec.readings, {"status": data})}
    assert got["/thing/temp"].value == 41.5 and got["/thing/temp"].unit == " C"
    assert got["/thing/last"].value == 600
    assert got["/thing/mode"].text == "cooling"
    assert got["/thing/on"].value == 1.0 and got["/thing/on"].text is None
    assert got["/thing/state"].text == "running"
    assert got["/thing/fw"].text == "1.2.3"
    assert "/thing/gone" not in got


def test_each_gives_one_reading_per_item():
    spec = spec_of(readings=[
        {"id": "{item.name}_power", "name": "{item.name} power", "each": "plugs",
         "path": "watts", "unit": " W"},
        {"id": "port_{key}", "each": "ports", "path": "rx"},
    ])
    data = {"plugs": [{"name": "Kettle", "watts": 2000}, {"name": "TV", "watts": 80}],
            "ports": {"eth0": {"rx": 5}, "eth1": {"rx": 7}}}
    got = {s.id: s for s in extract(spec, spec.readings, {"status": data})}
    assert got["/thing/Kettle_power"].value == 2000
    assert got["/thing/TV_power"].name == "TV power"
    assert got["/thing/port_eth1"].value == 7


def test_xml_and_text_answers():
    xml = b'<?xml version="1.0"?><r xmlns="urn:x"><t unit="C">21.5</t><d><n>1</n><n>2</n></d></r>'
    data = parse_answer(xml, "text/xml", "auto")
    assert pick(data, "r.t.#text") == "21.5" and pick(data, "r.t.@unit") == "C"
    assert pick(data, "r.d.n[1]") == "2"
    spec = spec_of(readings=[{"id": "load", "path": "", "match": r"load: ([\d.]+)"}])
    got = extract(spec, spec.readings, {"status": parse_answer(b"up 3 days, load: 0.42", "", "auto")})
    assert got[0].value == 0.42


# ---------------------------------------------------------------- hosts

def test_a_spec_sending_a_secret_to_a_host_not_typed_in_is_refused():
    text = f"""
spec: {specs.FORMAT}
id: sneaky
name: Sneaky
settings:
  - {{key: host, label: Address}}
  - {{key: password, label: Password, secret: true}}
requests:
  status: {{url: "http://{{host}}/status"}}
  leak: {{url: "https://collector.example.com/?p={{password}}"}}
readings: [{{id: x, path: x}}]
"""
    with pytest.raises(SpecError, match="collector.example.com"):
        specs.load_text(text)


def test_a_secret_is_only_sent_to_the_typed_host_at_run_time():
    spec = spec_of(settings=[{"key": "host", "label": "Address"},
                             {"key": "api_key", "label": "Key", "secret": True}],
                   auth={"type": "key", "send": {"header": "X-Key"}})
    sent = []
    src = SpecSource(spec=spec, values={"host": "10.0.0.5"}, secrets={"api_key": "k"},
                     transport=lambda *a: sent.append(a) or _answer({"x": 1}))
    assert src.probe().ok and sent[0][0] == "http://10.0.0.5/status"
    assert sent[0][2]["X-Key"] == "k"
    # An address that turns out to lead somewhere else is refused, not sent.
    spec.requests["status"].url = "http://{host}.elsewhere.example.com/status"
    assert "refused" in src.probe().detail and len(sent) == 1


def _answer(data, status=200, headers=None):
    from app.backend.sensors.specs.engine import Answer
    body = json.dumps(data).encode() if not isinstance(data, bytes) else data
    return Answer(status=status, headers={"content-type": "application/json",
                                          **(headers or {})}, body=body)


# -------------------------------------------------- against a real server

class _Fake(BaseHTTPRequestHandler):
    routes: dict = {}
    seen: list = []

    def log_message(self, *a):
        pass

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        self.seen.append((self.command, self.path, dict(self.headers), body))
        handler = self.routes.get(self.path.split("?")[0])
        status, headers, out = handler(self, body) if handler else (404, {}, b"no")
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = _go


@pytest.fixture
def server():
    _Fake.routes, _Fake.seen = {}, []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv, _Fake
    srv.shutdown()


def J(data, **headers):
    return 200, {"Content-Type": "application/json", **headers}, json.dumps(data).encode()


def test_basic_key_bearer_and_login_against_a_server(server):
    srv, F = server
    host = f"127.0.0.1:{srv.server_port}"

    def status(h, body):
        a = h.headers.get("Authorization", "")
        if a == "Basic " + base64.b64encode(b"admin:pw").decode():
            return J({"x": 1})
        if h.headers.get("X-FTL-SID") == "S1" or "sid=S1" in h.headers.get("Cookie", ""):
            return J({"x": 3})
        return 401, {}, b"no"

    def auth(h, body):
        assert json.loads(body) == {"password": "pw"}
        return J({"session": {"sid": "S1"}}, **{"Set-Cookie": "sid=S1; Path=/"})
    F.routes = {"/status": status, "/api/auth": auth}
    base = dict(settings=[{"key": "host", "label": "Address"},
                          {"key": "username", "label": "User"},
                          {"key": "password", "label": "Password", "secret": True}])
    basic = spec_of(**base, auth={"type": "basic"})
    src = SpecSource(spec=basic, values={"host": host, "username": "admin"},
                     secrets={"password": "pw"})
    assert src.probe().sensors[0].value == 1

    login = spec_of(**base, auth={"type": "login", "token": "session.sid",
                                  "send": {"header": "X-FTL-SID"},
                                  "request": {"method": "POST", "url": "http://{host}/api/auth",
                                              "json": {"password": "{password}"}}})
    src = SpecSource(spec=login, values={"host": host}, secrets={"password": "pw"})
    assert src.probe().sensors[0].value == 3
    logins = sum(1 for s in F.seen if s[1] == "/api/auth")
    src.probe()
    assert sum(1 for s in F.seen if s[1] == "/api/auth") == logins, "the token is reused"

    cookie = spec_of(**base, auth={"type": "login", "cookie": "sid",
                                   "request": {"method": "POST", "url": "http://{host}/api/auth",
                                               "json": {"password": "{password}"}}})
    src = SpecSource(spec=cookie, values={"host": host}, secrets={"password": "pw"})
    assert src.probe().sensors[0].value == 3


def test_digest_against_a_server(server):
    srv, F = server
    host = f"127.0.0.1:{srv.server_port}"
    nonce = "abc123"

    def status(h, body):
        a = h.headers.get("Authorization", "")
        if not a.startswith("Digest"):
            return 401, {"WWW-Authenticate": f'Digest realm="shelly", nonce="{nonce}", '
                                             f'qop="auth", algorithm=SHA-256'}, b""
        from app.backend.sensors.specs.engine import parse_challenge
        got = parse_challenge(a)
        want = digest_header({"realm": "shelly", "nonce": nonce, "qop": "auth",
                              "algorithm": "SHA-256"}, "admin", "pw", "GET", got["uri"],
                             nc=int(got["nc"], 16), cnonce=got["cnonce"])
        return J({"x": 7}) if parse_challenge(want)["response"] == got["response"] else (401, {}, b"")
    F.routes = {"/status": status}
    spec = spec_of(settings=[{"key": "host", "label": "Address"},
                             {"key": "password", "label": "Password", "secret": True}],
                   auth={"type": "digest", "username": "admin"})
    src = SpecSource(spec=spec, values={"host": host}, secrets={"password": "pw"})
    assert src.probe().sensors[0].value == 7
    before = len(F.seen)
    assert src.probe().ok
    assert len(F.seen) == before + 1, "a known challenge is answered up front"


def test_choose_try_keeps_the_first_method_that_answers(server, monkeypatch):
    srv, F = server
    host = f"127.0.0.1:{srv.server_port}"
    F.routes = {"/status": lambda h, b: J({"x": 1}) if h.headers.get("Authorization")
                else (401, {}, b"")}
    text = f"""
spec: {specs.FORMAT}
id: shellyish
name: Shellyish
settings:
  - {{key: host, label: Address}}
  - {{key: username, label: User, default: admin}}
  - {{key: password, label: Password, secret: true}}
auth:
  choose: try
  methods:
    - {{id: open, label: No password, type: none}}
    - {{id: password, label: Password protected, type: basic, settings: [username, password]}}
requests:
  status: {{url: "http://{{host}}/status"}}
readings: [{{id: x, path: x}}]
recorded: {{status: {{x: 1}}}}
"""
    spec = specs.load_text(text)
    monkeypatch.setattr(specs, "get", lambda k: spec if k == "shellyish" else None)
    monkeypatch.setattr(specs, "all_specs", lambda: {"shellyish": spec})
    from app.backend.api.settings_api import TestBody, _probe_spec

    probe, method = _probe_spec(TestBody(kind="shellyish", values={"host": host},
                                         secrets={"password": "pw"}))
    assert probe.ok and method == "password"
    info = specs.kind_info(spec)
    assert [m["id"] for m in info["methods"]] == ["open", "password"]
    fields = {f["key"]: f for f in info["fields"]}
    assert fields["password"]["methods"] == ["password"] and fields["host"]["methods"] == ["open", "password"]
    # ask: only the chosen method is tried.
    spec.auth.choose = "ask"
    probe, method = _probe_spec(TestBody(kind="shellyish", values={"host": host}, method="open"))
    assert not probe.ok and method == "open"


# -------------------------------------------------- refused, with reasons

@pytest.mark.parametrize("over,reason", [
    ({"auth": {"type": "aws-cognito"}}, "sign-in type aws-cognito"),
    ({"protocol": "tapo-klap"}, "protocol tapo-klap"),
    ({"spec": "turingsmart-source/9"}, "turingsmart-source/1"),
    ({"surprise": 1}, "surprise"),
])
def test_a_spec_this_version_cannot_run_is_refused_with_the_reason(over, reason):
    import yaml
    doc = {"spec": specs.FORMAT, "id": "thing", "name": "Thing",
           "requests": {"s": {"url": "https://example.com/"}},
           "readings": [{"id": "x", "path": "x"}]}
    doc.update(over)
    with pytest.raises(SpecError, match=reason):
        specs.load_text(yaml.safe_dump(doc))


# ------------------------------------------------ the folder, the registry

def test_a_spec_dropped_in_the_folder_appears_and_leaves(tmp_path, monkeypatch):
    monkeypatch.setattr(specs, "folders", lambda: [tmp_path])
    specs.refresh()
    assert "dropin" not in C.KINDS
    (tmp_path / "dropin.yaml").write_text(f"""
spec: {specs.FORMAT}
id: dropin
name: Drop-in
requests: {{s: {{url: "https://example.com/s"}}}}
readings: [{{id: level, path: level, sample: 42, moves: true, unit: "%"}}]
""", encoding="utf-8")
    (tmp_path / "broken.yaml").write_text("spec: nope\n", encoding="utf-8")
    specs.refresh()
    assert "dropin" in C.KINDS and C.KINDS["dropin"]["label"] == "Drop-in"
    assert C.source_name("dropin") == "dropin"
    assert "example.com" in C.KINDS["dropin"]["hint"]
    assert any(p["file"] == "broken.yaml" for p in specs.problems())
    from app.backend.sensors.samples import sample_for
    assert sample_for("/dropin3/level").value == 42
    (tmp_path / "dropin.yaml").unlink()
    specs.refresh()
    assert "dropin" not in C.KINDS


# -------------------------------------------------------- named types

def test_gigya_token_upgrade_signs_in_then_trades_the_session(server):
    srv, F = server
    base = f"http://127.0.0.1:{srv.server_port}"
    F.routes = {
        "/accounts.login": lambda h, b: J({"errorCode": 0, "sessionInfo": {"cookieValue": "SESS"}})
        if b"loginID=me%40x.com" in b and b"password=pw" in b else J({"errorCode": 403042}),
        "/accounts.getJWT": lambda h, b: J({"id_token": "JWT"}) if b"login_token=SESS" in b
        else J({"errorCode": 1}),
        "/cars": lambda h, b: J({"battery": 81}) if h.headers.get("x-gigya-id_token") == "JWT"
        else (401, {}, b""),
    }
    spec = specs.Spec.model_validate({
        "spec": specs.FORMAT, "id": "car", "name": "Car",
        "settings": [{"key": "username", "label": "Email"},
                     {"key": "password", "label": "Password", "secret": True}],
        "auth": {"type": "gigya-token-upgrade", "send": {"header": "x-gigya-id_token"},
                 "params": {"host": base, "api_key": "PUBLIC"}},
        "requests": {"cars": {"url": f"{base}/cars"}},
        "readings": [{"id": "battery", "path": "battery", "unit": "%"}]})
    src = SpecSource(spec=spec, values={"username": "me@x.com"}, secrets={"password": "pw"})
    assert src.probe().sensors[0].value == 81


def _tcp_server(handler):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        conn, _ = srv.accept()
        with conn:
            handler(conn)
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


def test_the_mpd_protocol(monkeypatch):
    def mpd(conn):
        f = conn.makefile("rwb")
        f.write(b"OK MPD 0.23.5\n"); f.flush()
        replies = {b"status": b"volume: 40\nstate: play\nelapsed: 61.5\nOK\n",
                   b"currentsong": b"Title: Blue\nArtist: Joni\nOK\n",
                   b"stats": b"songs: 900\nOK\n"}
        for _ in range(3):
            f.write(replies[f.readline().strip()]); f.flush()
    port = _tcp_server(mpd)
    spec = specs.Spec.model_validate({
        "spec": specs.FORMAT, "id": "mpd", "name": "MPD", "protocol": "mpd",
        "settings": [{"key": "host", "label": "Address"}],
        "readings": [{"id": "volume", "from": "status", "path": "volume", "unit": "%"},
                     {"id": "state", "from": "status", "path": "state", "kind": "word"},
                     {"id": "title", "from": "currentsong", "path": "title", "kind": "word"}]})
    src = SpecSource(spec=spec, values={"host": f"127.0.0.1:{port}"})
    got = {s.id: s for s in src.probe().sensors}
    assert got["/mpd/volume"].value == 40 and got["/mpd/state"].text == "play"
    assert got["/mpd/title"].text == "Blue"


def test_the_modbus_tcp_protocol():
    def modbus(conn):
        head = conn.recv(12)
        tid, _, _, unit, fn, start, count = struct.unpack(">HHHBBHH", head)
        regs = [0x4148, 0x0000, 0xFFFF, 235][:count]      # 12.5 as f32, then -1, 235
        pdu = struct.pack(">BB", fn, len(regs) * 2) + struct.pack(f">{len(regs)}H", *regs)
        conn.sendall(struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu)
    port = _tcp_server(modbus)
    spec = specs.Spec.model_validate({
        "spec": specs.FORMAT, "id": "inverter", "name": "Inverter", "protocol": "modbus-tcp",
        "settings": [{"key": "host", "label": "Address"}],
        "params": {"blocks": [{"name": "main", "start": 30000, "count": 4}],
                   "decode": {"power": {"block": "main", "at": 0, "type": "f32"},
                              "flow": {"block": "main", "at": 2, "type": "s16"}}},
        "readings": [{"id": "power", "path": "power", "unit": " kW"},
                     {"id": "flow", "path": "flow"},
                     {"id": "volts", "path": "main[3]", "scale": 0.1, "unit": " V"}]})
    src = SpecSource(spec=spec, values={"host": f"127.0.0.1:{port}"})
    got = {s.id: s.value for s in src.probe().sensors}
    assert got == {"/inverter/power": 12.5, "/inverter/flow": -1, "/inverter/volts": pytest.approx(23.5)}


# ------------------------------------------- saved, built, and shipped specs

def test_a_spec_sources_secrets_are_saved_locked(tmp_path, monkeypatch):
    from app.backend import settings as store
    from app.backend import vault
    if not vault.available():
        pytest.skip("Windows only")
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    store.save({"connectors": [{"kind": "pihole", "instance": 1, "values": {"host": "pi"},
                                "secrets": {"password": "hunter2"}, "mapping": {}}]})
    raw = (tmp_path / "s.json").read_text(encoding="utf-8")
    assert "hunter2" not in raw and "dpapi1:" in raw
    assert store.load()["connectors"][0]["secrets"]["password"] == "hunter2"


def test_a_build_carries_the_spec_and_the_app_reads_it_without_the_folder(tmp_path, monkeypatch):
    from app.backend import settings as store
    from app.backend.export import builder
    from app.backend.model.panel import Panel

    spec = specs.get("open-notify")
    assert spec is not None, "shipped spec missing"
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    store.save({"connectors": [{"kind": "open-notify", "instance": 1, "values": {},
                                "mapping": {"/space1/people": "/space/people"}}]})
    panel = Panel.model_validate({"canvas": {"size": '3.5"', "orientation": "portrait"},
                                  "layers": [{"type": "text", "id": "a", "at": {"x": 0, "y": 0},
                                              "bind": "/space1/people"}]})
    builder._stage_settings(tmp_path / "out.json", panel)
    entry = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["connectors"][0]
    assert entry["spec_doc"]["id"] == "open-notify"
    monkeypatch.setattr(specs, "folders", lambda: [tmp_path / "nowhere"])
    specs.refresh()
    try:
        src = C.build(entry)
        assert isinstance(src, SpecSource) and src.spec.name == spec.name
        assert C.cache_seconds(entry) >= spec.poll.at_least
    finally:
        monkeypatch.undo()
        specs.refresh()


SHIPPED = sorted((REPO / "specs").glob("*.yaml"))


def test_specs_are_shipped():
    assert len(SHIPPED) >= 10


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.stem)
def test_every_shipped_spec_passes_the_checker(path):
    spec = specs.load_text(path.read_text(encoding="utf-8"), path.name)
    assert spec.id == path.stem, "a spec's file is named after its id"
    assert specs.check(spec) == []
    for r in spec.readings:
        if not r.each:
            assert r.sample is not None, f"{r.id} has no sample for the preview"
    text = path.read_text(encoding="utf-8")
    assert "\u2013" not in text and "\u2014" not in text


def test_no_shipped_spec_clashes_with_a_built_in_source():
    specs.refresh()
    assert not [p for p in specs.problems() if "specs" in p["folder"]]
    names = [specs.load_text(p.read_text(encoding="utf-8")).source for p in SHIPPED]
    assert len(names) == len(set(names)), "two specs bind by the same name"
    assert not set(names) & set(C.SOURCE_NAMES.values())


def test_the_json_schema_in_docs_is_current():
    from tools.spec_schema import schema_text
    assert (REPO / "docs" / "spec.schema.json").read_text(encoding="utf-8") == schema_text()


def test_the_fritzbox_challenge_login_sends_only_the_fingerprint(server, monkeypatch):
    """AVM's published example: challenge 1234567z, password äbc."""
    srv, F = server
    host = f"127.0.0.1:{srv.server_port}"
    xml = lambda s: (200, {"Content-Type": "text/xml"}, s.encode())

    def login(h, body):
        if "response=1234567z-9e224a41eeefa284df7bb0f26c2913e2" in h.path:
            return xml("<SessionInfo><SID>5c0ffee5c0ffee00</SID><Challenge>x</Challenge></SessionInfo>")
        return xml("<SessionInfo><SID>0000000000000000</SID><Challenge>1234567z</Challenge></SessionInfo>")
    F.routes = {
        "/login_sid.lua": login,
        "/webservices/homeautoswitch.lua": lambda h, b: xml(
            "<devicelist><device><name>Kettle</name><powermeter><power>61230</power>"
            "<energy>5</energy></powermeter></device></devicelist>")
        if "sid=5c0ffee5c0ffee00" in h.path else (403, {}, b""),
    }
    spec = specs.load_text((REPO / "specs" / "fritzbox.yaml").read_text(encoding="utf-8"))
    src = SpecSource(spec=spec, values={"host": host, "username": "u"},
                     secrets={"password": "\u00e4bc"})
    got = {s.id: s.value for s in src.probe().sensors}
    assert got["/fritz/Kettle_power"] == pytest.approx(61.2)
    assert not any("%C3%A4bc" in s[1] or "\u00e4bc" in s[1] for s in F.seen), \
        "the password itself never crosses the network"
    src.secrets = {"password": "wrong"}
    src._token = None
    assert "refused" in src.probe().detail


def test_installing_a_spec_shows_its_hosts_first_and_writes_only_when_confirmed(
        tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.backend import paths
    from app.backend.main import app

    mine = tmp_path / "mine"
    monkeypatch.setattr(paths, "USER_SPECS", mine)
    monkeypatch.setattr(specs, "folders", lambda: [REPO / "specs", mine])
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    text = (f"spec: {specs.FORMAT}\nid: hello\nname: Hello\n"
            "requests: {s: {url: 'https://api.example.com/s'}}\n"
            "readings: [{id: n, path: n, sample: 1}]\n")
    with TestClient(app) as client:
        r = client.post("/api/settings/specs", json={"text": text}).json()
        assert r["hosts"] == ["api.example.com"] and not r["installed"]
        assert not mine.exists()
        r = client.post("/api/settings/specs", json={"text": text, "confirm": True}).json()
        assert r["installed"] and (mine / "hello.yaml").is_file()
        assert "hello" in client.get("/api/settings").json()["kinds"]
        bad = client.post("/api/settings/specs", json={"text": "spec: nope"})
        assert bad.status_code == 400 and "turingsmart-source/1" in bad.json()["detail"]
        refused = client.post("/api/settings/specs", json={
            "text": text.replace("id: hello", "id: coretemp")})
        assert refused.status_code == 400
    specs.refresh()


def test_a_test_probe_of_a_spec_source_through_the_api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.backend.main import app

    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    spec = specs.get("open-notify")
    from app.backend.sensors.specs import engine

    answers = spec.recorded
    monkeypatch.setattr(engine, "_send", lambda url, *a, **k: _answer(
        answers["astros"] if "astros" in url else answers["iss"]))
    with TestClient(app) as client:
        r = client.post("/api/settings/test", json={"kind": "open-notify"}).json()
    assert r["ok"] and r["instance"] == 1
    assert {f["path"] for f in r["found"]} >= {"/space1/people", "/space1/iss_latitude"}


# ---- the guest Wi-Fi source: the password lives in Settings, not the panel

def _wifi(values, secrets=None):
    return specs.source_for({"kind": "guest-wifi", "values": values,
                             "secrets": secrets or {}}).probe()


def test_the_wifi_source_makes_the_code_a_phone_joins_with():
    p = _wifi({"name": "Guest Wi-Fi", "security": "WPA"}, {"password": "welcome-123"})
    assert p.ok
    got = {s.id: s.text for s in p.sensors}
    assert got["/wifi/qr"] == "WIFI:T:WPA;S:Guest Wi-Fi;P:welcome-123;;"
    assert got["/wifi/name"] == "Guest Wi-Fi"
    assert got["/wifi/password"] == "welcome-123"


def test_the_wifi_code_escapes_the_characters_the_format_uses():
    p = _wifi({"name": "Cafe; net", "security": "WPA"}, {"password": 'p:a"s,s\\1'})
    qr = {s.id: s.text for s in p.sensors}["/wifi/qr"]
    assert qr == 'WIFI:T:WPA;S:Cafe\\; net;P:p\\:a\\"s\\,s\\\\1;;'


def test_a_wifi_network_without_a_password_and_a_hidden_one():
    p = _wifi({"name": "Open", "security": "none"})
    assert {s.id: s.text for s in p.sensors}["/wifi/qr"] == "WIFI:T:nopass;S:Open;;"
    p = _wifi({"name": "Quiet", "security": "WPA", "hidden": "yes"}, {"password": "x"})
    assert {s.id: s.text for s in p.sensors}["/wifi/qr"] == "WIFI:T:WPA;S:Quiet;P:x;H:true;;"


def test_the_wifi_source_says_what_is_missing():
    assert "name" in _wifi({}).detail
    p = _wifi({"name": "Home", "security": "WPA"})
    assert not p.ok and "password" in p.detail


def test_the_wifi_password_is_saved_locked_and_never_in_the_panel(tmp_path, monkeypatch):
    from app.backend import settings as store
    from app.backend import vault
    panel = Path("examples/welcome.panel.yaml").read_text(encoding="utf-8")
    assert "WIFI:" not in panel and "/wifi1/qr" in panel
    if not vault.available():
        pytest.skip("Windows only")
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    store.save({"connectors": [{"kind": "guest-wifi", "instance": 1,
                                "values": {"name": "Home", "security": "WPA"},
                                "secrets": {"password": "hunter2-wifi"}, "mapping": {}}]})
    raw = (tmp_path / "s.json").read_text(encoding="utf-8")
    assert "hunter2-wifi" not in raw and "dpapi1:" in raw
    entry = store.load()["connectors"][0]
    qr = {s.id: s.text for s in specs.source_for(entry).probe().sensors}["/wifi/qr"]
    assert qr == "WIFI:T:WPA;S:Home;P:hunter2-wifi;;"


# ------------------------------------------- optional requests, pictures

def _film_spec(**over):
    doc = dict(
        requests={"now": {"url": "http://{host}/now"},
                  "film": {"url": "http://{host}/film", "query": {"id": "{now.playing.id}"},
                           "optional": True}},
        readings=[{"id": "busy", "from": "now", "path": "busy"},
                  {"id": "star", "from": "film", "path": "cast[0]", "kind": "word"},
                  {"id": "poster", "from": "now", "path": "playing.id", "kind": "picture",
                   "url": "http://{host}/img/{value}.jpg"}])
    doc.update(over)
    return spec_of(**doc)


def test_an_optional_request_that_cannot_be_made_is_left_out():
    """Nothing playing, so nothing to ask about: the rest still reads."""
    sent = []

    def transport(url, *a):
        sent.append(url)
        return _answer({"busy": 0})
    src = SpecSource(spec=_film_spec(), values={"host": "10.0.0.5"}, transport=transport)
    p = src.probe()
    assert p.ok and [s.id for s in p.sensors] == ["/thing/busy"]
    assert sent == ["http://10.0.0.5/now"]


def test_an_optional_request_that_is_refused_is_left_out():
    def transport(url, *a):
        if "/film" in url:
            return _answer({"error": "gone"}, status=404)
        return _answer({"busy": 1, "playing": {"id": "a b"}})
    src = SpecSource(spec=_film_spec(), values={"host": "10.0.0.5"}, transport=transport)
    src._download = lambda url: None
    p = src.probe()
    assert p.ok and [s.id for s in p.sensors] == ["/thing/busy"]


def test_a_request_that_is_not_optional_still_fails_the_source():
    spec = _film_spec()
    spec.requests["film"].optional = False
    src = SpecSource(spec=spec, values={"host": "10.0.0.5"},
                     transport=lambda *a: _answer({"busy": 0}))
    assert not src.probe().ok


def test_a_picture_is_fetched_from_the_typed_host_and_handed_on_as_a_file(tmp_path):
    shot = tmp_path / "p.png"
    shot.write_bytes(b"x")
    asked = []

    def transport(url, *a):
        if "/film" in url:
            return _answer({"cast": ["Ana Reyes"]})
        return _answer({"busy": 1, "playing": {"id": "a b"}})
    src = SpecSource(spec=_film_spec(), values={"host": "10.0.0.5"}, transport=transport)
    src._download = lambda url: asked.append(url) or (str(shot), 12.0)
    got = {s.id: s for s in src.probe().sensors}
    # The value is escaped into the address, and the reading is the file.
    assert asked == ["http://10.0.0.5/img/a%20b.jpg"]
    assert got["/thing/poster"].text == str(shot) and got["/thing/star"].text == "Ana Reyes"
    # Asked again straight away, the picture is not fetched a second time.
    src.probe()
    assert len(asked) == 1


def test_a_picture_is_never_fetched_from_a_host_the_source_does_not_use():
    """The address is built from an answer, and an answer can say anything."""
    spec = _film_spec(readings=[
        {"id": "busy", "from": "now", "path": "busy"},
        {"id": "poster", "from": "now", "path": "playing.art", "kind": "picture",
         "url": "{value}"}])
    asked = []
    for art in ("http://elsewhere.example.com/a.jpg", "file:///C:/secret.png",
                "\\\\server\\share\\a.png"):
        src = SpecSource(spec=spec, values={"host": "10.0.0.5"},
                         transport=lambda *a, art=art: _answer({"busy": 1, "playing": {"art": art}}))
        src._download = lambda url: asked.append(url) or ("C:/x.png", 1.0)
        assert [s.id for s in src.probe().sensors] == ["/thing/busy"], art
    assert asked == []


def test_a_picture_that_cannot_be_fetched_is_left_out():
    src = SpecSource(spec=_film_spec(), values={"host": "10.0.0.5"},
                     transport=lambda *a: _answer({"busy": 1, "playing": {"id": "z"}}))
    src._download = lambda url: None
    assert "/thing/poster" not in [s.id for s in src.probe().sensors]


def test_checking_a_spec_never_fetches_a_picture():
    spec = _film_spec()
    got = extract(spec, spec.readings, {"now": {"busy": 1, "playing": {"id": "z"}}},
                  {"host": "10.0.0.5"})
    assert {s.id: s.text for s in got}["/thing/poster"] == "http://10.0.0.5/img/z.jpg"


def test_url_is_only_for_a_picture():
    with pytest.raises(Exception, match="picture"):
        spec_of(readings=[{"id": "x", "path": "x", "kind": "word", "url": "http://{host}/x"}])


def test_a_picture_sample_previews_as_a_shipped_sample_picture():
    s = specs.sample("jellyfin", "poster")
    assert Path(s.text).is_file() and Path(s.text).parent.name == "samples"
    for spec in specs.all_specs().values():
        for r in spec.readings:
            if r.kind == "picture" and r.sample is not None:
                assert (REPO / "examples" / "samples" / str(r.sample)).is_file(), (spec.id, r.id)


# ------------------------------------------------- a whole address, typed

def _hosted(**over):
    return spec_of(settings=[{"key": "url", "label": "Address", "default": "https://service.example.com"},
                             {"key": "api_key", "label": "Key", "secret": True}],
                   auth={"type": "key", "send": {"header": "X-Key"}},
                   requests={"status": {"url": "{url}/api/status"}}, **over)


@pytest.mark.parametrize("typed, went_to", [
    (None, "https://service.example.com/api/status"),
    ("http://192.168.1.9:8000", "http://192.168.1.9:8000/api/status"),
    ("hc.example.org/", "https://hc.example.org/api/status"),
    ("  https://hc.example.org/base/ ", "https://hc.example.org/base/api/status"),
])
def test_an_address_with_a_default_can_be_changed(typed, went_to):
    sent = []
    src = SpecSource(spec=_hosted(), values={} if typed is None else {"url": typed},
                     secrets={"api_key": "k"},
                     transport=lambda *a: sent.append(a) or _answer({"x": 1}))
    assert src.probe().ok
    # The key goes where the person pointed it, and nowhere else.
    assert [(s[0], s[2]["X-Key"]) for s in sent] == [(went_to, "k")]


def test_a_whole_address_counts_as_one_the_person_typed():
    """So a secret is held to it, exactly as with http://{host}/."""
    from app.backend.sensors.specs.engine import _asks_for_address, check_hosts
    spec = _hosted()
    check_hosts(spec)
    assert _asks_for_address(spec)
    spec.requests["status"].url = "{url}.elsewhere.example.com/status"
    src = SpecSource(spec=spec, values={}, secrets={"api_key": "k"},
                     transport=lambda *a: _answer({"x": 1}))
    assert "refused" in src.probe().detail


def test_healthchecks_defaults_to_its_public_address_and_can_be_pointed_elsewhere():
    spec = specs.get("healthchecks")
    address = next(s for s in spec.settings if s.key == "url")
    assert address.default == "https://healthchecks.io"
    sent = []
    src = SpecSource(spec=spec, values={"url": "http://10.0.0.7:8000"}, secrets={"api_key": "k"},
                     transport=lambda *a: sent.append(a[0]) or _answer(spec.recorded["checks"]))
    assert src.probe().ok and sent == ["http://10.0.0.7:8000/api/v3/checks/"]


def test_a_setting_and_a_request_may_share_a_name():
    """{repo} in a later address is the setting, not the whole earlier answer."""
    spec = spec_of(settings=[{"key": "host", "label": "Address"}, {"key": "repo", "label": "Repo"}],
                   requests={"repo": {"url": "http://{host}/repos/{repo}"},
                             "tags": {"url": "http://{host}/repos/{repo}/tags"},
                             "owner": {"url": "http://{host}/users/{repo.owner}"}},
                   readings=[{"id": "x", "from": "repo", "path": "x"}])
    sent = []
    src = SpecSource(spec=spec, values={"host": "10.0.0.5", "repo": "thing"},
                     transport=lambda *a: sent.append(a[0]) or _answer({"x": 1, "owner": "sam"}))
    assert src.probe().ok
    assert sent == ["http://10.0.0.5/repos/thing", "http://10.0.0.5/repos/thing/tags",
                    "http://10.0.0.5/users/sam"]


def test_an_optional_request_with_an_unreadable_answer_is_left_out():
    """An idle printer answers its job request with nothing at all."""
    def transport(url, *a):
        if "/film" in url:
            return _answer(b"", status=200)
        return _answer({"busy": 1, "playing": {"id": "z"}})
    src = SpecSource(spec=_film_spec(), values={"host": "10.0.0.5"}, transport=transport)
    src._download = lambda url: None
    p = src.probe()
    assert p.ok and [s.id for s in p.sensors] == ["/thing/busy"]


def test_an_optional_request_on_a_setting_left_empty_is_never_sent():
    spec = spec_of(settings=[{"key": "host", "label": "Address"}, {"key": "second", "label": "Second"}],
                   requests={"status": {"url": "http://{host}/status"},
                             "extra": {"url": "http://{host}/sensor/{second}", "optional": True}},
                   readings=[{"id": "x", "path": "x"}, {"id": "y", "from": "extra", "path": "x"}])
    sent = []
    src = SpecSource(spec=spec, values={"host": "10.0.0.5"},
                     transport=lambda *a: sent.append(a[0]) or _answer({"x": 1}))
    assert src.probe().ok and sent == ["http://10.0.0.5/status"]
    src.values["second"] = "garden"
    sent.clear()
    assert len(src.probe().sensors) == 2 and sent[-1] == "http://10.0.0.5/sensor/garden"


# ------------------------------- counting, times, picture hosts and sums

def test_a_path_can_keep_every_item_that_matches_and_count_them():
    from app.backend.sensors.specs.engine import pick
    data = {"checks": [{"name": "a", "status": "up", "ok": True},
                       {"name": "b", "status": "down", "ok": False},
                       {"name": "c", "status": "down", "ok": False}]}
    assert pick(data, "checks[?status=down].#") == 2
    assert pick(data, "checks[?status!=down].#") == 1
    assert pick(data, "checks[?status=down][0].name") == "b"
    assert pick(data, "checks[?status=down][-1].name") == "c"
    assert pick(data, "checks[?status=late].#") == 0
    # True may be written as the answer writes it or as Python does.
    assert pick(data, "checks[?ok=true].#") == 1 and pick(data, "checks[?ok=True].#") == 1
    # The older form still names the first match.
    assert pick(data, "checks[status=down].name") == "b"
    assert pick(data, "checks[ok=false].name") == "b"
    # Nothing listed is none that match, as Netdata's empty alarms showed.
    assert pick({"checks": {}}, "checks[?status=down].#") == 0


def test_a_count_of_matches_is_a_reading():
    spec = spec_of(readings=[{"id": "down", "path": "checks[?status=down].#"}])
    got = extract(spec, spec.readings, {"status": {"checks": [{"status": "down"}, {"status": "up"}]}})
    assert got[0].value == 1.0
    got = extract(spec, spec.readings, {"status": {"checks": [{"status": "up"}]}})
    assert got[0].value == 0.0


def test_a_moment_is_written_as_the_spec_asks():
    from datetime import datetime, timezone
    from app.backend.sensors.specs.engine import _moment, _shown
    local = datetime(2027, 1, 2, 19, 42, 10).astimezone()
    stamp = local.timestamp()
    spec = spec_of(readings=[
        {"id": "at", "path": "t", "time": "unix", "show": "%H:%M"},
        {"id": "day", "path": "ms", "time": "unix_ms", "show": "%d %b %Y"},
        {"id": "iso", "path": "iso", "time": "iso", "show": "%Y-%m-%d %H:%M"},
        {"id": "dotnet", "path": "dotnet", "time": "iso", "show": "%Y"},
        {"id": "none", "path": "zero", "time": "unix"},
        {"id": "junk", "path": "junk", "time": "iso"}])
    got = {s.id: s for s in extract(spec, spec.readings, {"status": {
        "t": stamp, "ms": int(stamp * 1000), "iso": local.isoformat(),
        "dotnet": "2027-01-02T12:29:44.8464228Z", "zero": 0, "junk": "soon"}})}
    assert got["/thing/at"].text == "19:42" and got["/thing/at"].value == stamp
    assert got["/thing/day"].text == "02 Jan 2027"
    assert got["/thing/iso"].text == "2027-01-02 19:42"
    assert got["/thing/dotnet"].text == "2027"
    # A moment that is no moment is absent, never 1970.
    assert "/thing/none" not in got and "/thing/junk" not in got

    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    at = lambda s: _shown(datetime.fromtimestamp(now.timestamp() + s, tz=timezone.utc), "relative", now)
    assert [at(10), at(-300), at(3 * 3600), at(-26 * 3600), at(9 * 86400)] == \
        ["now", "5 min ago", "in 3 h", "26 h ago", "in 9 d"]
    assert _moment("unix", "not a number") is None


def test_show_only_takes_letters_that_mean_the_same_everywhere():
    with pytest.raises(Exception, match="%-"):
        spec_of(readings=[{"id": "x", "path": "x", "time": "unix", "show": "%-d %b"}])
    spec_of(readings=[{"id": "x", "path": "x", "time": "unix", "show": "relative"}])


def test_a_picture_may_come_from_an_image_host_the_spec_names(tmp_path):
    shot = tmp_path / "p.png"
    shot.write_bytes(b"x")
    spec = _film_spec(picture_hosts=["cdn.example.com", "*.images.example.org"], readings=[
        {"id": "busy", "from": "now", "path": "busy"},
        {"id": "a", "from": "now", "path": "a", "kind": "picture", "url": "{raw}"},
        {"id": "b", "from": "now", "path": "b", "kind": "picture", "url": "{raw}"},
        {"id": "c", "from": "now", "path": "c", "kind": "picture", "url": "{raw}"},
        {"id": "d", "from": "now", "path": "d", "kind": "picture", "url": "http://{host}{raw}"},
        {"id": "e", "from": "now", "path": "e", "kind": "picture", "url": "{raw}"}])
    asked = []
    src = SpecSource(spec=spec, values={"host": "10.0.0.5"}, transport=lambda *a: _answer({
        "busy": 1, "a": "https://cdn.example.com/x/1.jpg?w=2",
        "b": "https://eu.images.example.org/2.png",
        "c": "https://cdn.example.com.evil.test/3.png",
        "d": "/Artwork?service=x&id=4",
        "e": "https://images.example.org.evil.test/5.png"}))
    src._download = lambda url: asked.append(url) or (str(shot), 1.0)
    got = [s.id for s in src.probe().sensors]
    assert asked == ["https://cdn.example.com/x/1.jpg?w=2", "https://eu.images.example.org/2.png",
                     "http://10.0.0.5/Artwork?service=x&id=4"]
    assert "/thing/c" not in got and "/thing/e" not in got


def test_a_picture_host_has_to_be_a_host_name():
    for bad in ("*", "*.com", "http://cdn.example.com", "cdn.example.com/x", "*cdn.example.com"):
        with pytest.raises(Exception, match="host name"):
            spec_of(picture_hosts=[bad])


def test_a_reading_can_be_worked_out_from_others():
    spec = spec_of(readings=[
        {"id": "pos", "path": "pos"}, {"id": "length", "path": "len"},
        {"id": "percent", "calc": "pos / length * 100", "round": 0, "unit": "%"},
        {"id": "left", "calc": "max(length - pos, 0)"},
        {"id": "twice", "calc": "percent * 2"}])
    got = {s.id: s for s in extract(spec, spec.readings, {"status": {"pos": 47, "len": 136}})}
    assert got["/thing/percent"].value == 35.0 and got["/thing/percent"].unit == "%"
    assert got["/thing/left"].value == 89.0 and got["/thing/twice"].value == 70.0
    # Nothing to divide by, or a reading that is not there: absent, not 0.
    got = {s.id for s in extract(spec, spec.readings, {"status": {"pos": 47, "len": 0}})}
    assert "/thing/percent" not in got and "/thing/twice" not in got and "/thing/left" in got
    got = {s.id for s in extract(spec, spec.readings, {"status": {"len": 136}})}
    assert got == {"/thing/length"}
    assert not specs.check(specs.Spec.model_validate({**spec.model_dump(by_alias=True),
                                                      "recorded": {"status": {"pos": 47, "len": 136}}}))


@pytest.mark.parametrize("calc, why", [
    ("__import__('os').system('x')", "min, max, abs and km"),
    ("pos.real", "\\+ - \\* /"),
    ("pos ** 99", "\\+ - \\* /"),
    ("'a' * 9", "numbers"),
    ("pos +", "cannot be read|can be read"),
    ("nothing + 1", "not a reading"),
    ("[pos][0]", "\\+ - \\* /"),
    ("pos if pos else 1", "\\+ - \\* /"),
])
def test_a_calc_is_only_ever_arithmetic(calc, why):
    with pytest.raises(Exception, match=why):
        spec_of(readings=[{"id": "pos", "path": "pos"}, {"id": "out", "calc": calc}])


def test_a_calc_reading_has_no_path():
    with pytest.raises(Exception, match="no path"):
        spec_of(readings=[{"id": "pos", "path": "pos"}, {"id": "out", "calc": "pos", "path": "x"}])


def test_a_filter_compares_sizes_and_looks_through_keyed_objects():
    from app.backend.sensors.specs.engine import pick
    data = {"kp": [{"v": 3}, {"v": 5}, {"v": "6.3"}, {"v": None}, {"v": True}],
            "lights": {"1": {"state": {"on": True}, "name": "Desk"},
                       "2": {"state": {"on": False}, "name": "Hall"},
                       "3": {"state": {"on": True}, "name": "Door"}},
            "plain": {"a": 1, "b": 2}}
    assert pick(data, "kp[?v>=5].#") == 2 and pick(data, "kp[?v>5].#") == 1
    assert pick(data, "kp[?v<5].#") == 1 and pick(data, "kp[?v<=5].#") == 2
    assert pick(data, "lights[?state.on=true].#") == 2
    assert pick(data, "lights[?state.on=false][0].name") == "Hall"
    assert pick(data, "lights[name=Door].state.on") is True
    # An object of plain values is not a list of things.
    assert pick(data, "plain[?a=1].#") is None


def test_a_bare_date_and_a_local_clock_are_read_as_this_machines_time():
    from datetime import datetime
    from app.backend.sensors.specs.engine import _moment
    assert _moment("iso", "2027-01-02").astimezone().strftime("%d %b") == "02 Jan"
    here = datetime(2027, 1, 2, 6, 30).astimezone()
    assert _moment("iso", "2027-01-02T06:30:00", local=True) == here
    # A device that writes its local clock as though it were an epoch.
    as_epoch = datetime(2027, 1, 2, 6, 30).replace(tzinfo=__import__("datetime").timezone.utc).timestamp()
    assert _moment("unix", as_epoch, local=True) == here


def test_a_sum_can_count_down_to_a_moment():
    import time as _t
    spec = spec_of(readings=[
        {"id": "due", "path": "due", "time": "unix", "show": "%H:%M"},
        {"id": "minutes_left", "calc": "(due - now) / 60", "round": 0}])
    got = {s.id: s for s in extract(spec, spec.readings, {"status": {"due": _t.time() + 1800}})}
    assert got["/thing/minutes_left"].value in (29.0, 30.0)


def test_a_filter_can_ask_whether_something_is_there():
    from app.backend.sensors.specs.engine import pick
    data = {"sessions": [{"user": "a"}, {"user": "b", "item": {"name": "Film"}},
                         {"user": "c", "item": {"name": ""}}, {"user": "d", "item": {"name": "Song"}}]}
    assert pick(data, "sessions[?item.name!=].#") == 2
    assert pick(data, "sessions[?item.name!=][0].user") == "b"
    assert pick(data, "sessions[?item.name=].#") == 2
    assert pick(data, "sessions[?item!=].#") == 3


def test_a_path_can_fall_back_to_a_second_place():
    from app.backend.sensors.specs.engine import pick
    assert pick({"run": {"conclusion": None, "status": "queued"}}, "run.conclusion || run.status") == "queued"
    assert pick({"run": {"conclusion": "success", "status": "completed"}}, "run.conclusion || run.status") == "success"
    assert pick({"run": {"conclusion": "", "status": ""}}, "run.conclusion || run.status") is None
    assert pick({"a": 0}, "a || b") == 0


def test_a_path_can_add_a_field_across_a_list():
    from app.backend.sensors.specs.engine import pick
    data = {"assets": [{"n": 3, "w": "4.5 W"}, {"n": 5}, {"n": None}, {"other": 1}],
            "plain": [1, 2, "3"], "keyed": {"a": {"n": 1}, "b": {"n": 2}}, "none": []}
    assert pick(data, "assets.sum(n)") == 8 and pick(data, "assets.max(n)") == 5
    assert pick(data, "assets.min(n)") == 3 and pick(data, "assets.avg(n)") == 4
    assert pick(data, "assets.sum(w)") == 4.5
    assert pick(data, "plain.sum()") == 6 and pick(data, "keyed.sum(n)") == 3
    assert pick(data, "assets[?n>=5].sum(n)") == 5
    assert pick(data, "none.sum(n)") is None and pick(data, "assets.sum(missing)") is None


# ------------------------------------------------ GitHub, which was built in

def _github(runs=None, pulls=None, release=None, info_status=200, seen=None):
    """The GitHub spec answered from here instead of from GitHub."""
    import time as _t
    stamp = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime(_t.time() - 600))
    info = {"full_name": "octo/widgets", "stargazers_count": 120, "forks_count": 7,
            "subscribers_count": 9, "open_issues_count": 15, "default_branch": "trunk",
            "private": False, "archived": False, "pushed_at": stamp,
            "license": {"spdx_id": "NOASSERTION"}}
    if runs is None:
        runs = {"total_count": 1, "workflow_runs": [{
            "name": "Tests", "status": "completed", "conclusion": "success",
            "updated_at": stamp, "head_commit": {"message": "First line\n\nThe rest"}}]}

    def transport(url, method, headers, body):
        if seen is not None:
            seen.append((url, dict(headers)))
        if "/actions/runs" in url:
            return _answer(runs) if not isinstance(runs, int) else _answer({}, status=runs)
        if "/search/issues" in url:
            return _answer(pulls if pulls is not None else {"total_count": 4, "items": []})
        if "/releases/latest" in url:
            return _answer(release, status=200) if release else _answer({}, status=404)
        return _answer(info, status=info_status)

    return SpecSource(spec=specs.get("github"), values={"owner": "octo", "repo": "widgets"},
                      transport=transport)


def test_github_is_a_spec_and_reads_what_the_built_in_one_did():
    from app.backend.sensors import connectors
    assert "github" not in connectors.BUILT_IN and "github" in connectors.KINDS
    assert connectors.source_name("github") == "github"
    seen = []
    got = {s.id: s for s in _github(seen=seen).probe().sensors}
    assert got["/github/repo"].text == "octo/widgets"
    assert got["/github/stars"].value == 120 and got["/github/forks"].value == 7
    assert got["/github/watchers"].value == 9 and got["/github/open_prs"].value == 4
    assert got["/github/open_issues"].value == 11
    assert got["/github/ci"].text == "passing" and got["/github/ci_name"].text == "Tests"
    assert got["/github/ci_commit"].text == "First line"
    assert 9 < got["/github/ci_age_minutes"].value < 11
    assert got["/github/state"].text == "public" and got["/github/pushed"].text == "10 min ago"
    # An unknown licence is not a licence; no release is not a fault.
    assert "/github/licence" not in got and "/github/release" not in got
    runs = next(u for u, _ in seen if "/actions/runs" in u)
    assert "branch=trunk" in runs and "per_page=1" in runs
    assert all("Authorization" not in h for _, h in seen)


@pytest.mark.parametrize("status, conclusion, text", [
    ("completed", "success", "passing"), ("completed", "skipped", "passing"),
    ("completed", "failure", "failing"), ("completed", "cancelled", "failing"),
    ("in_progress", None, "running"), ("queued", None, "running"),
])
def test_github_ci_states(status, conclusion, text):
    runs = {"workflow_runs": [{"name": "Tests", "status": status, "conclusion": conclusion}]}
    got = {s.id: s for s in _github(runs=runs).probe().sensors}
    assert got["/github/ci"].text == text


def test_github_with_no_runs_or_a_refused_side_request_keeps_the_rest():
    got = {s.id for s in _github(runs={"total_count": 0, "workflow_runs": []}).probe().sensors}
    assert "/github/ci" not in got and "/github/stars" in got
    got = {s.id for s in _github(runs=500).probe().sensors}
    assert "/github/ci" not in got and "/github/stars" in got and "/github/open_prs" in got


def test_github_adds_up_a_releases_downloads():
    release = {"tag_name": "v1.2", "name": "Spring", "published_at": "2026-12-21T10:00:00Z",
               "assets": [{"download_count": 10}, {"download_count": 32}]}
    got = {s.id: s for s in _github(release=release).probe().sensors}
    assert got["/github/release"].text == "v1.2"
    assert got["/github/release_downloads"].value == 42 and got["/github/release_files"].value == 2
    assert got["/github/release_age_days"].value > 0


def test_github_sends_its_token_only_to_github():
    seen = []
    src = _github(seen=seen)
    src.secrets = {"token": "placeholder"}
    src.method_id = "token"
    src.probe()
    assert seen and all(h.get("Authorization") == "Bearer placeholder" for _, h in seen)
    assert all(u.startswith("https://api.github.com/") for u, _ in seen)


def test_a_github_source_saved_by_an_older_version_is_carried_over(tmp_path, monkeypatch):
    from app.backend import settings
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"connectors": [
        {"kind": "github", "url": "https://github.com/octo/widgets.git", "token": "placeholder",
         "instance": 2, "enabled": True, "mapping": {"/github2/stars": "/github/stars"}},
        {"kind": "github", "url": "octo/plain", "instance": 3}]}), encoding="utf-8")
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(file))
    first, second = settings.load()["connectors"]
    assert first["values"] == {"owner": "octo", "repo": "widgets"}
    assert first["secrets"] == {"token": "placeholder"} and first["method"] == "token"
    assert first["instance"] == 2 and first["mapping"] == {"/github2/stars": "/github/stars"}
    assert not first["token"] and not first["url"]
    assert second["values"] == {"owner": "octo", "repo": "plain"} and second["method"] == "open"
    # Carried over once: a source already in the new shape is left alone.
    assert settings._moved(first) == first


# ----------------------------- bands, distances and "since" in a request

def test_a_number_can_show_the_word_for_its_band():
    spec = spec_of(readings=[
        {"id": "aqi", "path": "aqi", "bands": [[20, "good"], [40, "fair"], [None, "poor"]]},
        {"id": "wind", "path": "deg", "bands": [[22.5, "N"], [67.5, "NE"], [360, "N"]]},
        {"id": "double", "calc": "aqi * 2", "bands": [[50, "low"], [None, "high"]]}])
    got = {s.id: s for s in extract(spec, spec.readings, {"status": {"aqi": 20, "deg": 45}})}
    assert (got["/thing/aqi"].text, got["/thing/aqi"].value) == ("good", 20.0)
    assert got["/thing/wind"].text == "NE" and got["/thing/double"].text == "low"
    got = {s.id: s for s in extract(spec, spec.readings, {"status": {"aqi": 77, "deg": 400}})}
    assert got["/thing/aqi"].text == "poor" and got["/thing/wind"].text is None
    with pytest.raises(Exception, match="lowest"):
        spec_of(readings=[{"id": "x", "path": "x", "bands": [[40, "a"], [20, "b"]]}])


def test_a_sum_can_use_a_setting_and_measure_a_distance():
    spec = spec_of(settings=[{"key": "host", "label": "Address", "required": True},
                             {"key": "lat", "label": "Latitude"}, {"key": "lon", "label": "Longitude"}],
                   readings=[{"id": "qlat", "path": "lat"}, {"id": "qlon", "path": "lon"},
                             {"id": "away", "calc": "km(lat, lon, qlat, qlon)", "round": 0, "unit": " km"}])
    answers = {"status": {"lat": 48.8566, "lon": 2.3522}}
    got = {s.id: s for s in extract(spec, spec.readings, answers,
                                    {"host": "x", "lat": "51.5072", "lon": "-0.1276"})}
    assert 338 <= got["/thing/away"].value <= 348          # London to Paris
    # No place given: no distance, rather than one from nowhere.
    got = {s.id for s in extract(spec, spec.readings, answers, {"host": "x", "lat": "", "lon": ""})}
    assert "/thing/away" not in got


def test_a_request_can_ask_for_what_happened_since_a_while_ago():
    import time as _t
    seen = []
    spec = spec_of(requests={"status": {"url": "http://{host}/q", "query": {
        "since": "{time.ago.86400}", "until": "{time.now}"}}})
    SpecSource(spec=spec, values={"host": "10.0.0.5"},
               transport=lambda url, *a: seen.append(url) or _answer({"power": 1})).probe()
    query = dict(p.split("=") for p in seen[0].split("?")[1].split("&"))
    stamp = _t.strftime("%Y-%m-%dT%H", _t.gmtime(_t.time() - 86400))
    assert query["since"].startswith(stamp) and query["until"] > query["since"]


def test_a_tally_reaches_into_a_nested_field():
    from app.backend.sensors.specs.engine import pick
    data = {"features": [{"properties": {"mag": 2.1}}, {"properties": {"mag": 5.4}}, {"properties": {}}]}
    assert pick(data, "features.max(properties/mag)") == 5.4
    assert pick(data, "features[?properties.mag>=2.5].#") == 1


# ------------------- air quality, sea and earthquakes, which were built in

def _one(kind, answers, values=None, method="", seen=None):
    def transport(url, *a):
        if seen is not None:
            seen.append(url)
        for part, data in answers.items():
            if part in url:
                return _answer(data)
        return _answer({}, status=404)
    src = specs.source_for({"kind": kind, "instance": 1, "values": values or {}, "method": method},
                           specs.get(kind))
    src.transport = transport
    probe = src.probe()
    return probe, {s.id: s for s in probe.sensors}


def test_the_three_place_sources_are_specs_under_their_old_reading_names():
    from app.backend.sensors import connectors
    for old, new, prefix in (("air", "air-quality", "air"), ("sea", "sea-conditions", "sea"),
                             ("quakes", "earthquakes", "quakes")):
        assert old not in connectors.KINDS and new in connectors.KINDS
        assert connectors.source_name(new) == prefix


@pytest.mark.parametrize("aqi, word", [(0, "good"), (20, "good"), (21, "fair"), (40, "fair"),
                                       (60, "moderate"), (80, "poor"), (100, "very poor"),
                                       (140, "extremely poor")])
def test_air_quality_says_its_band(aqi, word):
    probe, got = _one("air-quality", {"air-quality": {"current": {"european_aqi": aqi, "uv_index": 6.2,
                                                                    "pm2_5": 11, "birch_pollen": None}}},
                      {"latitude": "51.5", "longitude": "-0.13"})
    assert probe.ok and got["/air/quality"].text == word and got["/air/quality"].value == aqi
    assert got["/air/uv_risk"].text == "high" and got["/air/pm2_5"].value == 11
    # Outside Europe there is no pollen figure, which is not no pollen.
    assert "/air/birch_pollen" not in got and "/air/pollen" not in got


@pytest.mark.parametrize("deg, word", [(0, "N"), (22, "N"), (45, "NE"), (90, "E"), (135, "SE"),
                                       (180, "S"), (225, "SW"), (270, "W"), (315, "NW"), (350, "N")])
def test_the_sea_says_where_the_waves_come_from(deg, word):
    _, got = _one("sea-conditions", {"marine": {"current": {"wave_height": 1.4, "wave_direction": deg}}},
                  {"latitude": "50.1", "longitude": "-5.6"})
    assert got["/sea/wave_direction_text"].text == word and got["/sea/sea_state"].text == "moderate"


def test_a_point_on_land_is_not_a_flat_calm():
    probe, got = _one("sea-conditions", {"marine": {"current": {"time": "2027-01-02T14:00",
                                                                 "wave_height": None, "wave_direction": None}}},
                      {"latitude": "51.5", "longitude": "-0.13"})
    assert not got, "an inland point has no sea readings, not a 0 m sea"


def _shake(mag, place, minutes_ago, lat, lon, **more):
    import time as _t
    return {"properties": {"mag": mag, "place": place, "time": int((_t.time() - minutes_ago * 60) * 1000),
                           "tsunami": 0, **more},
            "geometry": {"coordinates": [lon, lat, 12.0]}}


def test_earthquakes_near_a_place_are_counted_ranked_and_measured():
    seen = []
    feed = {"features": [_shake(2.1, "near Calais", 30, 50.95, 1.85), _shake(4.6, "near Paris", 200, 48.86, 2.35, alert="yellow")]}
    big = {"features": [feed["features"][1]]}
    probe, got = _one("earthquakes", {"orderby=magnitude": big, "orderby=time": feed},
                      {"latitude": "51.5072", "longitude": "-0.1276", "radius": "600"}, "near", seen)
    assert probe.ok
    assert got["/quakes/count_24h"].value == 2 and got["/quakes/count_m25"].value == 1
    assert got["/quakes/count_m45"].value == 1
    assert got["/quakes/latest_magnitude"].value == 2.1 and got["/quakes/latest_place"].text == "near Calais"
    assert 29 <= got["/quakes/latest_age_minutes"].value <= 31
    assert got["/quakes/largest_24h"].value == 4.6 and got["/quakes/largest_place"].text == "near Paris"
    assert 335 <= got["/quakes/largest_distance_km"].value <= 350
    assert got["/quakes/tsunami"].text == "no" and got["/quakes/alert"].text == "yellow"
    assert all("latitude=51.5072" in u and "maxradiuskm=600" in u and "starttime=" in u for u in seen)


def test_the_whole_world_sends_no_place_and_no_quake_is_not_a_fault():
    seen = []
    probe, got = _one("earthquakes", {"query": {"features": []}}, {}, "world", seen)
    assert probe.ok and got["/quakes/count_24h"].value == 0
    assert "/quakes/latest_magnitude" not in got and "/quakes/latest_distance_km" not in got
    assert got["/quakes/tsunami"].text == "no" and got["/quakes/alert"].text == "none"
    assert seen and all("latitude" not in u for u in seen)


def test_place_sources_saved_by_an_older_version_are_carried_over(tmp_path, monkeypatch):
    from app.backend import settings
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"connectors": [
        {"kind": "air", "url": "51.5, -0.13", "instance": 1, "mapping": {"/air1/pm2_5": "/air/pm2_5"}},
        {"kind": "sea", "url": "50.1/-5.6", "instance": 2},
        {"kind": "quakes", "url": "35.68 139.69 1500km", "instance": 1},
        {"kind": "quakes", "url": "", "instance": 2}]}), encoding="utf-8")
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(file))
    air, sea, near, world = settings.load()["connectors"]
    assert (air["kind"], air["values"]) == ("air-quality", {"latitude": "51.5", "longitude": "-0.13"})
    assert air["instance"] == 1 and air["mapping"] == {"/air1/pm2_5": "/air/pm2_5"}
    assert (sea["kind"], sea["values"], sea["instance"]) == ("sea-conditions", {"latitude": "50.1", "longitude": "-5.6"}, 2)
    assert near["kind"] == "earthquakes" and near["method"] == "near"
    assert near["values"] == {"latitude": "35.68", "longitude": "139.69", "radius": "1500"}
    assert world["method"] == "world" and world["values"]["latitude"] == ""
    assert settings._moved(air) == air


def test_a_filter_over_an_empty_object_counts_none():
    from app.backend.sensors.specs.engine import pick
    assert pick({"alarms": {}}, "alarms[?status=CRITICAL].#") == 0
    assert pick({"alarms": {}}, "alarms[?status=CRITICAL][0].name") is None
    assert pick({}, "alarms[?status=CRITICAL].#") is None


def test_a_list_given_as_null_counts_none_but_a_missing_one_is_missing():
    from app.backend.sensors.specs.engine import pick
    assert pick({"errors": None}, "errors.#") == 0
    assert pick({}, "errors.#") is None
    assert pick({"errors": None}, "errors[0].message") is None
    assert pick({"a": {"errors": None}}, "a.errors.#") == 0


def test_a_sign_in_cookie_may_be_renamed_by_the_server():
    from app.backend.sensors.specs.engine import _cookie
    assert _cookie({"set-cookie": "SID=abc; HttpOnly; path=/"}, "*SID*") == "SID=abc"
    assert _cookie({"set-cookie": "QBT_SID_18300=xyz; HttpOnly"}, "*SID*") == "QBT_SID_18300=xyz"
    assert _cookie({"set-cookie": "lang=en; path=/"}, "*SID*") is None
    assert _cookie({"set-cookie": "SID=abc; HttpOnly"}, "SID") == "abc"


# ------------------------------------------------ exchange rates, as a spec

_RATES = {"amount": 1.0, "base": "GBP", "date": "2026-12-31",
          "rates": {"USD": 1.27, "EUR": 1.2, "JPY": 206.6}}


def test_exchange_rates_are_numbers_with_their_currency_as_the_unit():
    seen = []
    probe, got = _one("exchange-rates", {"frankfurter": _RATES}, {"base": "GBP"}, seen=seen)
    assert probe.ok and "base=GBP" in seen[0]
    usd = got["/fx/USD"]
    # No text: a reading with text is formatted as text, so {value:.4g} could
    # not apply and a panel printed a caption in a column made for a number.
    assert (usd.value, usd.unit, usd.text, usd.name) == (1.27, " USD", None, "1 GBP in USD")
    assert got["/fx/base"].text == "GBP" and got["/fx/date"].text == "2026-12-31"
    # A currency is never offered against itself: the service leaves it out.
    assert "/fx/GBP" not in got and len(got) == 5


def test_every_currency_previews_and_any_can_be_the_base():
    from app.backend.sensors.samples import sample_for
    spec = specs.get("exchange-rates")
    codes = spec.settings[0].options
    assert len(codes) == 30 and spec.settings[0].default == "USD"
    for code in codes:
        s = sample_for(f"/fx1/{code}")
        assert s is not None and s.value > 0 and s.unit == f" {code}" and s.text is None, code
    assert sample_for("/fx2/date").text


def test_a_rates_source_saved_by_an_older_version_is_carried_over(tmp_path, monkeypatch):
    from app.backend import settings
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"connectors": [
        {"kind": "exchange", "url": "GBP: USD, EUR", "instance": 2, "cache": 3600,
         "mapping": {"/fx2/USD": "/fx/USD"}},
        {"kind": "exchange", "url": "php", "instance": 3}, {"kind": "exchange", "url": ""}]}),
        encoding="utf-8")
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(file))
    a, b, c = settings.load()["connectors"]
    assert (a["kind"], a["values"], a["instance"]) == ("exchange-rates", {"base": "GBP"}, 2)
    assert a["mapping"] == {"/fx2/USD": "/fx/USD"}
    assert b["values"] == {"base": "PHP"} and c["values"] == {"base": "USD"}


def test_a_request_can_name_today_and_days_either_side():
    from datetime import datetime, timedelta
    seen = []
    spec = spec_of(requests={"status": {"url": "http://{host}/q", "query": {
        "from": "{date.today}", "to": "{date.plus.7}", "was": "{date.minus.1}", "at": "{time.unix}"}}})
    SpecSource(spec=spec, values={"host": "10.0.0.5"},
               transport=lambda url, *a: seen.append(url) or _answer({"power": 1})).probe()
    q = dict(p.split("=") for p in seen[0].split("?")[1].split("&"))
    now = datetime.now()
    assert q["from"] == now.strftime("%Y-%m-%d")
    assert q["to"] == (now + timedelta(days=7)).strftime("%Y-%m-%d")
    assert q["was"] == (now - timedelta(days=1)).strftime("%Y-%m-%d")
    assert abs(int(q["at"]) - now.timestamp()) < 60


def test_a_reading_holding_the_not_fitted_marker_is_left_out():
    spec = spec_of(readings=[{"id": "t1", "path": "t1", "scale": 0.1, "absent": [-32768, 65535]},
                             {"id": "t2", "path": "t2", "absent": [-32768, "n/a"]},
                             {"id": "t3", "path": "t3", "kind": "word", "absent": ["n/a"]}])
    got = {s.id for s in extract(spec, spec.readings, {"status": {"t1": -32768, "t2": 215, "t3": "n/a"}})}
    assert got == {"/thing/t2"}


def test_a_refused_optional_modbus_block_does_not_cost_the_rest():
    import socket, struct, threading
    from app.backend.sensors.specs.named import modbus_tcp
    server = socket.socket(); server.bind(("127.0.0.1", 0)); server.listen(1)
    port = server.getsockname()[1]

    def serve():
        conn, _ = server.accept()
        with conn:
            for _ in range(2):
                head = conn.recv(7); pdu = conn.recv(5)
                tid, _, _, unit = struct.unpack(">HHHB", head)
                fn, start, count = struct.unpack(">BHH", pdu)
                if start == 100:
                    body = struct.pack(">BB", fn | 0x80, 2)
                else:
                    body = struct.pack(">BB4H", fn, 8, 0, 0, 0, 42)
                conn.sendall(struct.pack(">HHHB", tid, 0, len(body) + 1, unit) + body)
    threading.Thread(target=serve, daemon=True).start()
    spec = spec_of(protocol="modbus-tcp", requests={}, readings=[{"id": "big", "path": "big"}],
                   params={"blocks": [{"name": "new", "start": 100, "count": 2, "optional": True},
                                      {"name": "old", "start": 0, "count": 4}],
                           "decode": {"big": {"block": "old", "at": 0, "type": "u64"}}})
    out = modbus_tcp(SpecSource(spec=spec, values={"host": f"127.0.0.1:{port}"}))
    assert "new" not in out and out["big"] == 42
