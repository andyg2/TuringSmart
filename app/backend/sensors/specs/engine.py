"""Reading a source from its spec: signing in, asking, and picking out readings.

Everything here is mechanism, written once. A spec only says which of it to
use for one device or service. The rules that protect a person's password sit
here too, because a spec can come from anywhere:

- a secret, or anything worked out from one, only goes to a host the person
  typed in or one written in the spec itself, and never to a written host
  when the spec also asks for an address (`check_hosts` refuses such a spec);
- a request carrying a secret is never redirected;
- every request goes through the same checks as any other source: http and
  https only, and a size limit on the answer.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from email.utils import formatdate
from typing import Any, Callable

from ..connectors.base import MAX_REPLY, Probe, Sensor, parse_number
from .model import Auth, Reading, Request, Spec
from .template import TemplateError, names_in, render, walk

TIMEOUT = 8.0
# What a picture reading is filed under, which is also how one is recognised.
PICTURE_KIND = "Image"
# How long a fetched picture is trusted before it is fetched again, in seconds.
PICTURE_KEEP = 600.0


class SpecError(ValueError):
    """A spec cannot be used as written, with the reason."""


# ------------------------------------------------------------------ hosts

_HOST_HOLE = re.compile(r"^[a-z]+://([^/?#]*)", re.I)
# A request that starts with a setting, "{url}/api/...": the person types the
# whole address, https:// and all, so a service with a public home can default
# to it and still be pointed at a server of their own.
_WHOLE_ADDRESS = re.compile(r"^\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _url_host_part(url: str) -> str:
    m = _HOST_HOLE.match(url or "") or _WHOLE_ADDRESS.match(url or "")
    return m.group(1) if m and m.re is _HOST_HOLE else (m.group(0) if m else "")


def whole_address(typed: str) -> str:
    """A typed address as the start of a URL: https:// unless it says otherwise."""
    typed = str(typed or "").strip().rstrip("/")
    if typed and "://" not in typed:
        typed = "https://" + typed
    return typed


def _host_of(value: str) -> str | None:
    """The host in a typed value: an address, host:port or a whole URL."""
    value = (value or "").strip()
    if not value:
        return None
    if "://" not in value:
        value = "http://" + value
    try:
        host = urllib.parse.urlsplit(value).hostname
    except ValueError:
        return None
    return host.lower() if host else None


def _all_requests(spec: Spec) -> list[tuple[str, Request, Auth | None]]:
    out = [(k, r, None) for k, r in spec.requests.items()]
    for m in spec.methods():
        for k, r in (m.requests or {}).items():
            out.append((k, r, m))
        if m.request is not None:
            out.append(("login", m.request, m))
        if m.challenge is not None:
            out.append(("challenge", m.challenge, m))
        if m.token_url:
            out.append(("token", Request(url=m.token_url), m))
    return out


def written_hosts(spec: Spec) -> list[str]:
    """Every address the spec names itself, for the catalogue to list."""
    hosts = set()
    choices = {st.key: st.options for st in spec.settings if st.type == "select" and st.options}
    for _, r, _ in _all_requests(spec):
        part = _url_host_part(r.url)
        holes = names_in(part)
        if part and not holes:
            hosts.add(_host_of(part))
        elif part and len(holes) == 1 and next(iter(holes)) in choices:
            # A host picked from a fixed list is still a host the spec names.
            key = next(iter(holes))
            for option in choices[key]:
                hosts.add(_host_of(render(part, lambda n, o=option: o)))
    for m in spec.methods():
        for v in (m.params or {}).values():
            if isinstance(v, str) and v.startswith(("http://", "https://")) and "{" not in v:
                hosts.add(_host_of(v))
    return sorted(h for h in hosts if h)


def _uses_secret(spec: Spec, req: Request, method: Auth | None) -> bool:
    secrets = spec.secret_keys() | {"token"}
    text = [req.url, req.body or "", json.dumps(req.json_body or ""),
            *req.headers.values(), *req.query.values(), *(req.form or {}).values(),
            *(s.value for s in req.sign)]
    if any(names_in(t) & secrets for t in text):
        return True
    # The request is sent signed in, so the method's credential goes with it.
    return method is not None and method.type not in ("none", "")


def _asks_for_address(spec: Spec) -> bool:
    choices = {st.key for st in spec.settings if st.type == "select" and st.options}
    return any(names_in(_url_host_part(r.url)) - choices for _, r, _ in _all_requests(spec)) \
        or "address" in spec.params


def check_hosts(spec: Spec) -> None:
    """Refuse a spec that would send a secret somewhere the person did not type.

    A spec that asks for an address is about a device the person has, so its
    secrets go there and only there. Written hosts are for cloud services,
    where the spec asks for no address and the catalogue names the host.
    """
    if not _asks_for_address(spec):
        return
    for name, r, m in _all_requests(spec):
        part = _url_host_part(r.url)
        if "{" in part:
            continue
        method = m
        if method is None:
            signed = [x for x in spec.methods() if x.type not in ("none", "")]
            method = signed[0] if signed else None
        if _uses_secret(spec, r, method):
            raise SpecError(f"the request {name} would send a password or token to "
                            f"{_host_of(part)}, which is not the address the person "
                            f"types in, so this spec is refused")


# -------------------------------------------------------------- answers

def _strip(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def xml_to_data(el: ET.Element) -> Any:
    """An XML element as plain data: attributes, children and text.

    Namespaces are dropped. A repeated child becomes a list. An element with
    only text is its text.
    """
    out: dict[str, Any] = {f"@{_strip(k)}": v for k, v in el.attrib.items()}
    grouped: dict[str, list] = {}
    for child in el:
        grouped.setdefault(_strip(child.tag), []).append(xml_to_data(child))
    for key, values in grouped.items():
        out[key] = values if len(values) > 1 else values[0]
    text = (el.text or "").strip()
    if not out:
        return text
    if text:
        out["#text"] = text
    return out


def parse_answer(body: bytes, content_type: str, how: str) -> Any:
    text = body.decode("utf-8", "replace")
    kind = how
    if how == "auto":
        ct = (content_type or "").lower()
        stripped = text.lstrip()
        if "json" in ct or stripped[:1] in ("{", "["):
            kind = "json"
        elif "xml" in ct or stripped.startswith("<"):
            kind = "xml"
        else:
            kind = "text"
    if kind == "json":
        return json.loads(text)
    if kind == "xml":
        root = ET.fromstring(body)
        return {_strip(root.tag): xml_to_data(root)}
    return text


_SEG = re.compile(r"([^.\[\]]+)|\[(-?\d+)\]|\[\?([^\]=!<>]+)(!=|>=|<=|=|>|<)([^\]]*)\]"
                  r"|\[([^\]=]+)=([^\]]*)\]|(\[\])")


_TALLY = re.compile(r"(sum|min|max|avg)\(([A-Za-z0-9_/-]*)\)")


def _tally(items: list | None, how: str, field: str) -> float | None:
    """The total, least, most or average of one field across a list, or of the
    list's own numbers when no field is named. None when there is nothing to add."""
    if items is None:
        return None
    # A field inside another is written with a slash: max(properties/mag).
    path = field.replace("/", ".")
    held = [pick(x, path) if path and isinstance(x, dict) else x for x in items]
    found = [parse_number(v) for v in held if not isinstance(v, (bool, dict, list))]
    numbers = [n for n in found if n is not None]
    if not numbers:
        return None
    if how == "avg":
        return sum(numbers) / len(numbers)
    return {"sum": sum, "min": min, "max": max}[how](numbers)


def _meets(found: Any, op: str, wanted: str) -> bool:
    """Whether a value passes a filter: the same, different, or a size."""
    if op == "=":
        return _is(found, wanted)
    if op == "!=":
        return not _is(found, wanted)
    a, b = parse_number(found), parse_number(wanted)
    if a is None or b is None or isinstance(found, bool):
        return False
    return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]


def _items(cur: Any) -> list | None:
    """What a filter looks through: a list, or the values of an object keyed
    by name or number, which is how many devices list their parts."""
    if isinstance(cur, list):
        return cur
    # An object with nothing in it is none of them, not a missing answer: no
    # alarm raised has to count as 0, or the reading vanishes when all is well.
    if isinstance(cur, dict) and all(isinstance(v, dict) for v in cur.values()):
        return list(cur.values())
    return None


def _numbers_or_items(cur: Any) -> list | None:
    return cur if isinstance(cur, list) else _items(cur)


def _is(found: Any, wanted: str) -> bool:
    """Whether a value is the one a filter names. True may be written true."""
    if isinstance(found, bool):
        return str(found).lower() == wanted.lower()
    if found is None or isinstance(found, (dict, list)):
        # Nothing there is the empty word, so `[?playing.title!=]` keeps the
        # items that have one. A whole object or list is something.
        return wanted == "" and found is None
    return str(found) == wanted


def pick(data: Any, path: str) -> Any:
    """Follow a path: a.b, list[0], list[-1], items[name=CPU].value, list.#

    `[?state=down]` keeps every item that matches, and `[?state!=up]` every
    one that does not, so `checks[?status=down].#` counts them and
    `checks[?status=down][0].name` names the first. `[?level>=5]` and the
    other sizes compare numbers. A filter also looks through an object whose
    values are all objects, such as lights keyed by number.

    `#` is how many items a list or object has. `[]` makes a list of one out
    of a single item, for XML, where one <device> and several look different.
    Returns None when anything along the way is missing.
    """
    if not path:
        return data
    if " || " in path:
        # The first of several places that holds something: a run's outcome,
        # or while it has none yet, its progress.
        for choice in path.split(" || "):
            found = pick(data, choice.strip())
            if found is not None and found != "":
                return found
        return None
    cur = data
    empty = False
    for m in _SEG.finditer(path):
        key, index, akey, aop, aval, fkey, fval, as_list = m.groups()
        if cur is None:
            # A list the answer gives as null holds nothing, so counting it is
            # 0: Syncthing's errors and AdGuard's rules are null when empty. A
            # field that is not there at all is still not there.
            if empty and key == "#":
                cur, empty = 0, False
                continue
            return None
        if akey is not None:
            cur = _items(cur)
            if cur is None:
                return None
            cur = [x for x in cur if isinstance(x, dict)
                   and _meets(pick(x, akey), aop, aval)]
        elif as_list:
            cur = cur if isinstance(cur, list) else [cur]
        elif key == "#":
            cur = len(cur) if isinstance(cur, (list, dict)) else None
        elif key is not None and (tally := _TALLY.fullmatch(key)):
            cur = _tally(_numbers_or_items(cur), *tally.groups())
        elif key is not None:
            if isinstance(cur, dict):
                empty = key in cur and cur[key] is None
                cur = cur.get(key)
            elif isinstance(cur, list) and key.isdigit() and int(key) < len(cur):
                cur = cur[int(key)]
            else:
                return None
        elif index is not None:
            i = int(index)
            cur = cur[i] if isinstance(cur, list) and -len(cur) <= i < len(cur) else None
        else:
            cur = _items(cur)
            if cur is None:
                return None
            cur = next((x for x in cur if isinstance(x, dict)
                        and _is(pick(x, fkey), fval)), None)
    return cur


# ------------------------------------------------------------- requests

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes
    data: Any = None


def _send(url: str, method: str, headers: dict, body: bytes | None,
          timeout: float, secret: bool, verify: bool = True) -> Answer:
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        raise SpecError("only http:// and https:// addresses can be used")
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    handlers: list = [_NoRedirect()] if secret else []
    if not verify:
        # A device on the person's own network with the certificate it made
        # for itself. Only ever for an address the person typed in.
        import ssl

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as r:
            data = r.read(MAX_REPLY + 1)
            status, hdrs = r.status, dict(r.headers.items())
    except urllib.error.HTTPError as e:
        try:
            data = e.read(MAX_REPLY + 1)
        except Exception:
            data = b""
        status, hdrs = e.code, dict(e.headers.items()) if e.headers else {}
    if len(data) > MAX_REPLY:
        raise SpecError(f"the answer was over {MAX_REPLY // 1024 // 1024} MB")
    return Answer(status=status, headers={k.lower(): v for k, v in hdrs.items()}, body=data)


# -------------------------------------------------------------- digest

def _dh(algorithm: str, text: str) -> str:
    algo = algorithm.upper().replace("-SESS", "")
    fn = hashlib.sha256 if algo == "SHA-256" else hashlib.md5
    return fn(text.encode("utf-8")).hexdigest()


def parse_challenge(header: str) -> dict[str, str]:
    out = {}
    for m in re.finditer(r'(\w+)=(?:"([^"]*)"|([^,\s]+))', header):
        out[m.group(1).lower()] = m.group(2) if m.group(2) is not None else m.group(3)
    return out


def digest_header(ch: dict, username: str, password: str, method: str, uri: str,
                  nc: int = 1, cnonce: str | None = None) -> str:
    """The Authorization header answering an HTTP digest challenge (RFC 2617, 7616)."""
    algorithm = ch.get("algorithm", "MD5")
    realm, nonce = ch.get("realm", ""), ch.get("nonce", "")
    qop_offered = [q.strip() for q in ch.get("qop", "").split(",") if q.strip()]
    cnonce = cnonce or os.urandom(8).hex()
    ha1 = _dh(algorithm, f"{username}:{realm}:{password}")
    if algorithm.upper().endswith("-SESS"):
        ha1 = _dh(algorithm, f"{ha1}:{nonce}:{cnonce}")
    ha2 = _dh(algorithm, f"{method}:{uri}")
    ncs = f"{nc:08x}"
    if "auth" in qop_offered:
        response = _dh(algorithm, f"{ha1}:{nonce}:{ncs}:{cnonce}:auth:{ha2}")
        tail = f', qop=auth, nc={ncs}, cnonce="{cnonce}"'
    else:
        response = _dh(algorithm, f"{ha1}:{nonce}:{ha2}")
        tail = ""
    opaque = f', opaque="{ch["opaque"]}"' if "opaque" in ch else ""
    return (f'Digest username="{username}", realm="{realm}", nonce="{nonce}", '
            f'uri="{uri}", algorithm={algorithm}, response="{response}"{opaque}{tail}')


# ---------------------------------------------------------- the engine

@dataclass
class SpecSource:
    """One source, read the way its spec says."""

    spec: Spec
    values: dict[str, str] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)
    method_id: str = ""
    instance: int = 1
    timeout: float = TIMEOUT
    # Test seam: replaces the network. (url, method, headers, body) -> Answer.
    transport: Callable | None = None
    _token: tuple[float, str] | None = None
    _digest: dict | None = None
    _nc: int = 0
    kind: str = "spec"
    # Pictures already fetched: address -> (when, file, when it changed).
    _pics: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self.kind = self.spec.id
        check_hosts(self.spec)

    # ---- values a template can see
    def _vars(self) -> dict[str, Any]:
        out = {s.key: s.default for s in self.spec.settings}
        out.update({k: v for k, v in self.values.items() if v is not None})
        out.update({k: v for k, v in self.secrets.items() if v is not None})
        return out

    def method(self) -> Auth:
        return self.spec.method(self.method_id)

    def _typed_hosts(self) -> set[str]:
        secret = self.spec.secret_keys()
        return {h for k, v in self._vars().items()
                if k not in secret and isinstance(v, str) for h in [_host_of(v)] if h}

    def _lookup(self, extra: dict[str, Any]):
        base = self._vars()

        def look(name: str):
            # A setting and a request may share a name, "repo" say. Written
            # bare, the name means the setting: a whole answer is never what
            # belongs in an address, and it used to be put there.
            if name in base and isinstance(extra.get(name), (dict, list)):
                return base[name]
            if name in extra:
                return extra[name]
            if name in base:
                return base[name]
            head, _, rest = name.partition(".")
            if head == "time":
                # {time.now} and {time.ago.86400}: the present, or so many
                # seconds before it, as a service's "since" wants it.
                back = rest.partition(".")[2] if rest.startswith("ago.") else "0"
                if (rest == "now" or rest.startswith("ago.")) and back.isdigit():
                    return datetime.fromtimestamp(time.time() - int(back), tz=timezone.utc) \
                        .strftime("%Y-%m-%dT%H:%M:%S")
                if rest in ("unix", "unix_ms"):
                    return int(time.time() * (1000 if rest == "unix_ms" else 1))
            if head == "date":
                # {date.today}, {date.plus.7}, {date.minus.1}: a day here, not
                # in Greenwich, since "today" is the person's own.
                word, _, days = rest.partition(".")
                if rest == "today" or (word in ("plus", "minus") and days.isdigit()):
                    shift = int(days or 0) * (-1 if word == "minus" else 1)
                    return (datetime.now() + timedelta(days=shift)).strftime("%Y-%m-%d")
            if head in extra and isinstance(extra[head], (dict, list)):
                v = pick(extra[head], rest)
                if v is None:
                    raise KeyError(name)
                return v
            raise KeyError(name)
        return look

    # ---- one request
    def _request(self, name: str, req: Request, answers: dict[str, Any],
                 signed: bool = True) -> Answer:
        m = self.method()
        extra: dict[str, Any] = dict(answers)
        if self._token:
            extra["token"] = self._token[1]
        look = self._lookup(extra)

        def r(t, raw=False):
            return render(t, look, raw=raw)

        whole = _WHOLE_ADDRESS.match(req.url)
        if whole:
            url = whole_address(look(whole.group(1))) + r(req.url[whole.end():])
        else:
            url = r(req.url)
        query = {k: r(v) for k, v in req.query.items()}
        headers = {k: r(v) for k, v in req.headers.items()}
        body: bytes | None = None
        ctype = req.content_type
        if req.json_body is not None:
            body = json.dumps(walk(req.json_body, lambda s: r(s, raw=True))).encode("utf-8")
            ctype = ctype or "application/json"
        elif req.form is not None:
            body = urllib.parse.urlencode({k: r(v) for k, v in req.form.items()}).encode()
            ctype = ctype or "application/x-www-form-urlencoded"
        elif req.body is not None:
            body = r(req.body).encode("utf-8")
            ctype = ctype or "text/plain; charset=utf-8"
        if ctype:
            headers.setdefault("Content-Type", ctype)
        headers.setdefault("Accept", "application/json, application/xml, text/*;q=0.8")
        headers.setdefault("User-Agent", "TuringSmart")

        secret = _uses_secret(self.spec, req, m if signed else None)
        cookies = {}
        if signed:
            self._apply_auth(m, headers, query, cookies)
        if cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())

        if query:
            sep = "&" if "?" in url else "?"
            url = url + sep + urllib.parse.urlencode(query)
        split = urllib.parse.urlsplit(url)
        if signed and m.type == "digest" and self._digest is not None:
            # Answered up front once a challenge is known, saving a round trip.
            self._apply_digest(m, headers, req.method, split)
        # Values describing this request, one each for all of it.
        now = time.time()
        rv = {"method": req.method, "path": split.path or "/", "query": split.query,
              "body": (body or b"").decode("utf-8", "replace"),
              "content_type": ctype or "", "date": formatdate(now, usegmt=True),
              "timestamp": str(int(now)), "timestamp_ms": str(int(now * 1000)),
              "nonce": os.urandom(8).hex()}
        if req.sign:
            slook = self._lookup({**extra, **rv})
            for s in req.sign:
                value = render(s.value, slook)
                if s.header:
                    headers[s.header] = value
                if s.query:
                    url += ("&" if "?" in url else "?") + urllib.parse.urlencode({s.query: value})
            secret = True
        if secret:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
            # The same rule as check_hosts: a spec that asks for an address
            # sends its secrets there; only one that asks for none may send
            # them to the hosts it names.
            allowed = self._typed_hosts() if _asks_for_address(self.spec) \
                else set(written_hosts(self.spec))
            if host not in allowed:
                raise SpecError(f"refused to send a password or token to {host}")

        if not req.verify and "{" not in _url_host_part(req.url):
            raise SpecError("only a device at an address the person types in can be "
                            "trusted without checking its certificate")
        answer = self._transport(url, req.method, headers, body, secret, req.verify)
        if (answer.status == 401 and signed and m.type == "digest"
                and "digest" in answer.headers.get("www-authenticate", "").lower()):
            self._digest = parse_challenge(answer.headers["www-authenticate"])
            self._nc = 0
            self._apply_digest(m, headers, req.method, split)
            answer = self._transport(url, req.method, headers, body, True, req.verify)
        if answer.status >= 400:
            snippet = answer.body[:140].decode("utf-8", "replace").strip()
            raise SpecError(f"{name} answered {answer.status}" + (f": {snippet}" if snippet else ""))
        answer.data = parse_answer(answer.body, answer.headers.get("content-type", ""), req.parse)
        return answer

    # ---- pictures
    def _picture_allowed(self, url: str) -> bool:
        """A picture comes only from where this source already goes.

        The address is built from an answer, and an answer can say anything.
        So it must be http(s), on a host the person typed in or one the
        spec's own requests name. Nothing secret is sent with it either way.
        """
        split = urllib.parse.urlsplit(url)
        if split.scheme not in ("http", "https"):
            return False
        host = (split.hostname or "").lower()
        if host in self._typed_hosts() or host in set(written_hosts(self.spec)):
            return True
        # Or a picture host the spec names outright, "*.example.com" meaning
        # any host under example.com.
        return any(host == h or (h.startswith("*.") and host.endswith(h[1:]))
                   for h in self.spec.picture_hosts)

    def _download(self, url: str) -> tuple[str, float] | None:
        """The picture at `url` as a file on this machine, and when it changed."""
        from ..connectors.picture import PictureConnector
        probe = PictureConnector(base=url, timeout=self.timeout).probe()
        first = probe.sensors[0] if probe.ok and probe.sensors else None
        return (first.text, first.value) if first and first.text else None

    def _with_pictures(self, sensors: list[Sensor]) -> list[Sensor]:
        """Fetch each picture reading's address and hand on the file instead.

        A picture that cannot be fetched is left out, like any reading that
        is not there. One fetched in the last few minutes is not fetched
        again: a poster does not change, and a source is read every few
        seconds.
        """
        out: list[Sensor] = []
        now = time.time()
        for s in sensors:
            url = (s.text or "") if s.kind == PICTURE_KIND else ""
            if not url.lower().startswith(("http://", "https://")):
                out.append(s)
                continue
            if not self._picture_allowed(url):
                continue
            kept = self._pics.get(url)
            if not (kept and now - kept[0] < PICTURE_KEEP and os.path.isfile(kept[1])):
                try:
                    got = self._download(url)
                except Exception:
                    got = None
                if got is None:
                    self._pics.pop(url, None)
                    continue
                kept = (now, got[0], got[1])
                self._pics[url] = kept
                if len(self._pics) > 64:
                    self._pics.pop(next(iter(self._pics)))
            out.append(replace(s, text=kept[1], value=float(kept[2])))
        return out

    def _transport(self, url, method, headers, body, secret, verify=True) -> Answer:
        if self.transport is not None:
            return self.transport(url, method, headers, body)
        return _send(url, method, headers, body, self.timeout, secret, verify)

    def _apply_digest(self, m: Auth, headers: dict, method: str, split) -> None:
        look = self._lookup({})
        self._nc += 1
        uri = split.path + (f"?{split.query}" if split.query else "")
        headers["Authorization"] = digest_header(
            self._digest, render(m.username or "{username}", look),
            render(m.password or "{password}", look), method, uri or "/", nc=self._nc)

    def _apply_auth(self, m: Auth, headers: dict, query: dict, cookies: dict) -> None:
        look = self._lookup({"token": self._token[1]} if self._token else {})
        t = m.type or "none"
        if t == "none":
            return
        if t == "basic":
            import base64

            who = f"{render(m.username or '{username}', look)}:{render(m.password or '{password}', look)}"
            headers["Authorization"] = "Basic " + base64.b64encode(who.encode()).decode()
            return
        if t == "digest":
            return
        if t in ("key", "bearer"):
            value = render(m.value or ("{token}" if t == "bearer" else "{api_key}"), look)
            send = m.send
            if t == "bearer" and send is None:
                headers["Authorization"] = f"Bearer {value}"
                return
            self._put(send, value, headers, query, cookies)
            return
        if t in ("login", "oauth2") or t in NAMED_AUTH:
            token = self._signed_in(m)
            send = m.send
            if send is None:
                if m.cookie and t == "login":
                    if "*" in m.cookie:
                        name, _, token = token.partition("=")
                        cookies[name] = token
                    else:
                        cookies[m.cookie] = token
                    return
                headers["Authorization"] = f"Bearer {token}"
                return
            self._put(send, token, headers, query, cookies)
            return
        raise SpecError(f"this source needs the sign-in type {t}, which this version "
                        f"of TuringSmart does not have")

    @staticmethod
    def _put(send, value, headers, query, cookies) -> None:
        if send is None:
            raise SpecError("say where the key goes: send: {header: ...} or {query: ...}")
        v = f"{send.prefix}{value}"
        if send.header:
            headers[send.header] = v
        if send.query:
            query[send.query] = v
        if send.cookie:
            cookies[send.cookie] = v

    def _signed_in(self, m: Auth) -> str:
        if self._token and time.monotonic() < self._token[0]:
            return self._token[1]
        t = m.type
        if t in NAMED_AUTH:
            token, life = NAMED_AUTH[t](self, m)
        elif t == "oauth2":
            token, life = self._oauth2(m)
        else:
            if m.request is None:
                raise SpecError("a login needs its request")
            first = {}
            if m.challenge is not None:
                first["challenge"] = self._request("challenge", m.challenge, {},
                                                   signed=False).data
            for name, template in m.compute.items():
                first[name] = render(template, self._lookup(first))
            ans = self._request("login", m.request, first, signed=False)
            if m.cookie:
                token = _cookie(ans.headers, m.cookie)
            else:
                token = pick(ans.data, m.token or "token")
            if token in (None, "") or str(token) in m.refuse:
                raise SpecError("signing in was refused; check the username and "
                                "password")
            life = m.expires
        self._token = (time.monotonic() + max(30, life - 30), str(token))
        return self._token[1]

    def _oauth2(self, m: Auth) -> tuple[str, int]:
        look = self._lookup({})
        form = {"grant_type": m.grant or "refresh_token"}
        form.update({k: render(v, look) for k, v in m.fields.items()})
        req = Request(method="POST", url=m.token_url or "", form=form)
        ans = self._request("token", req, {}, signed=False)
        token = pick(ans.data, "access_token")
        if not token:
            raise SpecError("the token request returned no access_token")
        return str(token), int(pick(ans.data, "expires_in") or m.expires)

    # ---- the whole source
    def fetch(self) -> dict[str, Any]:
        """Every request's answer, as data, in order."""
        m = self.method()
        if self.spec.protocol != "http":
            proto = NAMED_PROTOCOLS.get(self.spec.protocol)
            if proto is None:
                raise SpecError(f"this source needs the protocol {self.spec.protocol}, "
                                f"which this version of TuringSmart does not have")
            return proto(self)
        reqs = {**self.spec.requests, **(m.requests or {})}
        answers: dict[str, Any] = {}
        blank = {k for k, v in self._vars().items() if v is None or str(v).strip() == ""}
        for name, req in reqs.items():
            # An optional request built on a setting left empty is not made
            # at all: a spare "second sensor" box nobody filled in would
            # otherwise cost the device a refused request on every read.
            if req.optional and blank & names_in(" ".join([req.url, *req.query.values()])):
                continue
            try:
                answers[name] = self._request(name, req, answers).data
            except (TemplateError, ValueError, ET.ParseError):
                # An optional request that cannot be made, or whose answer
                # cannot be read (an empty one from an idle printer, say),
                # costs only its own readings.
                if not req.optional:
                    raise
            except SpecError as e:
                if req.optional and "refused to send" not in str(e):
                    continue
                if "401" in str(e) and self._token:
                    self._token = None     # expired early: sign in again once
                    answers[name] = self._request(name, req, answers).data
                else:
                    raise
        return answers

    def readings(self) -> list[Reading]:
        return self.method().readings or self.spec.readings

    def probe(self) -> Probe:
        try:
            answers = self.fetch()
        except TemplateError as e:
            return Probe(detail=f"{self.spec.name}: {e}")
        except SpecError as e:
            return Probe(detail=f"{self.spec.name}: {e}")
        except urllib.error.URLError as e:
            return Probe(detail=f"Could not reach {self.spec.name}: {e.reason}")
        except (ValueError, ET.ParseError) as e:
            return Probe(detail=f"{self.spec.name} answered with something that could "
                                f"not be read: {e}")
        except OSError as e:
            return Probe(detail=f"Could not reach {self.spec.name}: {e}")
        secret = self.spec.secret_keys()
        sensors = extract(self.spec, self.readings(), answers,
                          {k: v for k, v in self._vars().items() if k not in secret})
        sensors = self._with_pictures(sensors)
        if not sensors:
            return Probe(detail=f"{self.spec.name} answered, but none of the readings "
                                f"its spec describes were in the answer.")
        return Probe(ok=True, sensors=sensors,
                     detail=f"{self.spec.name}: {len(sensors)} readings.")


def _cookie(headers: dict, name: str) -> str | None:
    """The value of a cookie the answer set.

    A name with a star matches whatever the server called it this time -
    qBittorrent went from SID to QBT_SID_<port> - and the answer is then
    "name=value", so it can be sent back under the name it came with.
    """
    raw = headers.get("set-cookie", "")
    if "*" in name:
        loose = r"[^=;,\s]*".join(re.escape(p) for p in name.split("*"))
        m = re.search(rf"(?:^|[,;\s])({loose})=([^;,\s]+)", raw)
        return f"{m.group(1)}={m.group(2)}" if m else None
    m = re.search(rf"(?:^|[,;\s]){re.escape(name)}=([^;,\s]+)", raw)
    return m.group(1) if m else None


# ----------------------------------------------------------- readings

def _each(data: Any) -> list[tuple[str, int, Any]]:
    if isinstance(data, list):
        return [(str(i), i, x) for i, x in enumerate(data)]
    if isinstance(data, dict):
        return [(str(k), i, x) for i, (k, x) in enumerate(data.items())]
    return []


_NUMERIC = re.compile(r"[-+]?\d+(?:[.,]\d+)?")
_SLUG = re.compile(r"[^A-Za-z0-9_.\-\[\]]+")


def _value(r: Reading, raw: Any, source: str, rid: str, name: str) -> Sensor | None:
    if isinstance(raw, (dict, list)):
        return None
    if raw is None:
        return None
    if r.absent and not isinstance(raw, bool):
        # What the device sends to say nothing is fitted there.
        number = parse_number(raw)
        for marker in r.absent:
            if str(raw).strip() == str(marker) or (
                    number is not None and not isinstance(marker, str) and number == marker):
                return None
    if r.match is not None:
        m = re.search(r.match, str(raw))
        if not m:
            return None
        raw = m.group(1)
    key = str(raw).lower() if isinstance(raw, bool) else str(raw)
    label = r.name or name or rid
    sid = f"/{source}/{rid}"
    if r.time is not None:
        moment = _moment(r.time, raw, r.local)
        if moment is None:
            return None
        return Sensor(id=sid, name=label, kind=r.category or "Time",
                      value=moment.timestamp(), unit="", text=_shown(moment, r.show))
    cat = r.category or ("Status" if r.kind == "word" else "Reading")
    if r.kind == "picture":
        cat = PICTURE_KIND
    if r.kind in ("word", "picture") or (r.map and key in r.map):
        text = r.map.get(key, str(raw) if not isinstance(raw, bool) else key)
        # The number behind a word is the word itself only when it is one.
        number = parse_number(raw) if _NUMERIC.fullmatch(str(raw).strip()) else None
        if isinstance(raw, bool):
            number = 1.0 if raw else 0.0
        if r.kind == "number":
            n = parse_number(text)
            if n is None:
                return Sensor(id=sid, name=label, kind=cat, value=number or 0.0,
                              unit=r.unit, text=text)
            number = n
            text = None
        return Sensor(id=sid, name=label, kind=cat, value=float(number or 0.0),
                      unit=r.unit, text=text if r.kind != "number" else None)
    number = 1.0 if raw is True else 0.0 if raw is False else parse_number(raw)
    if number is None:
        return None
    number = number * r.scale + r.offset
    if r.round is not None:
        number = round(number, r.round)
    return Sensor(id=sid, name=label, kind=cat, value=float(number), unit=r.unit,
                  text=band_word(r.bands, number))


def band_word(bands: list, number: float) -> str | None:
    """The word for a number's band: the first whose top it does not pass."""
    for top, word in bands or ():
        if top is None or number <= top:
            return word
    return None


def _moment(how: str, raw: Any, local: bool = False) -> datetime | None:
    """The moment a value names, or None when it names none.

    `local` is for a device that reports its own wall clock with no zone: the
    figures are taken to be this machine's time, which is right whenever the
    two sit in the same zone, as a device on the same desk does.
    """
    try:
        if how == "iso":
            text = str(raw).strip().replace("Z", "+00:00")
            # Seven decimals, as .NET writes them, are more than Python reads.
            text = re.sub(r"(\.\d{6})\d+", r"\1", text)
            moment = datetime.fromisoformat(text)
            if moment.tzinfo:
                return moment
            # A bare date is that day here, not midnight in Greenwich, or it
            # would show as the day before anywhere west of it.
            if local or len(text) == 10:
                return moment.astimezone()
            return moment.replace(tzinfo=timezone.utc)
        number = parse_number(raw)
        if number is None or number <= 0:
            return None
        moment = datetime.fromtimestamp(number / (1000.0 if how == "unix_ms" else 1.0),
                                        tz=timezone.utc)
        return moment.replace(tzinfo=None).astimezone() if local else moment
    except (ValueError, OverflowError, OSError):
        return None


def _shown(moment: datetime, show: str, now: datetime | None = None) -> str:
    """A moment as the spec asks: a pattern in local time, or how long from now."""
    if show != "relative":
        return moment.astimezone().strftime(show)
    now = now or datetime.now(timezone.utc)
    gap = (moment - now).total_seconds()
    size = abs(gap)
    for limit, each, word in ((90, 1, "s"), (5400, 60, "min"), (129600, 3600, "h")):
        if size < limit:
            amount = f"{round(size / each)} {word}"
            break
    else:
        amount = f"{round(size / 86400)} d"
    if size < 45:
        return "now"
    return f"in {amount}" if gap > 0 else f"{amount} ago"


_CALC_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
             ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}
def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """How far apart two places are, over the surface, in kilometres."""
    import math
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


_CALC_FNS = {"min": min, "max": max, "abs": abs, "km": _km}


def work_out(expr: str, values: dict[str, float]) -> float | None:
    """A calc's answer, or None when a reading it names is absent.

    The sum was checked to be only arithmetic when the spec loaded; this
    walks the same tree rather than handing text to eval.
    """
    def go(node):
        if isinstance(node, ast.Expression):
            return go(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp):
            v = go(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            return _CALC_OPS[type(node.op)](go(node.left), go(node.right))
        if isinstance(node, ast.Call):
            return float(_CALC_FNS[node.func.id](*[go(a) for a in node.args]))
        raise ValueError("not arithmetic")
    try:
        answer = go(ast.parse(expr.strip(), mode="eval"))
    except (KeyError, ZeroDivisionError, ValueError, TypeError, SyntaxError, OverflowError):
        return None
    return answer if answer == answer and abs(answer) != float("inf") else None


def _addressed(r: Reading, s: Sensor | None, setting) -> Sensor | None:
    """A picture reading with a `url`: the address its value makes.

    Nothing is fetched here. The source fetches it afterwards, so checking a
    spec against recorded answers never touches the network.
    """
    if s is None or r.kind != "picture" or not r.url:
        return s
    found = (s.text or "").strip()
    if not found:
        return None

    def look(n):
        # {value} is one piece of an address, so it is escaped. {raw} is the
        # value as it came, for an answer that gives a whole address or a
        # path of its own; where it may lead is checked before fetching.
        if n == "value":
            return urllib.parse.quote(found, safe="")
        return found if n == "raw" else setting(n)
    try:
        url = str(render(r.url, look))
    except TemplateError:
        return None
    # An address that is not one is dropped here, not handed on as if it
    # were a file for a picture layer to open.
    return replace(s, text=url) if url.lower().startswith(("http://", "https://")) else None


def extract(spec: Spec, readings: list[Reading], answers: dict[str, Any],
            values: dict[str, Any] | None = None) -> list[Sensor]:
    """The readings a spec describes, out of the answers its requests got.

    A path may use a setting, such as `switch:{channel}.apower`.
    """
    first = next(iter(answers), None)
    out: list[Sensor] = []
    seen = set()
    if values is None:
        values = {s.key: s.default for s in spec.settings}

    def setting(name):
        if name in values:
            return values[name]
        raise KeyError(name)
    for r in readings:
        if r.calc is not None:
            continue
        if r.path and "{" in r.path and not r.each:
            try:
                r = r.model_copy(update={"path": render(r.path, setting)})
            except TemplateError:
                continue
        if r.from_ is None and spec.protocol != "http":
            # A named protocol's answer is one document; a path reads into it.
            data = answers
        else:
            data = answers.get(r.from_ or first) if answers else None
        if data is None:
            continue
        if r.each:
            for key, index, item in _each(pick(data, r.each)):
                ctx = {"key": key, "index": index, "item": item}

                def look(n, ctx=ctx):
                    if n in ctx:
                        return ctx[n]
                    if n.startswith("item."):
                        v = pick(item, n[5:])
                        if v is None:
                            raise KeyError(n)
                        return v
                    # A setting too: "1 {base} in {key}".
                    return setting(n)
                try:
                    rid = _SLUG.sub("_", str(render(r.id, look))).strip("_")
                    name = str(render(r.name, look)) if r.name else rid
                    path = str(render(r.path, look)) if r.path else ""
                    unit = str(render(r.unit, look)) if "{" in r.unit else r.unit
                except TemplateError:
                    continue
                s = _value(r.model_copy(update={"name": name, "unit": unit}), pick(item, path),
                           spec.source, rid, name)
                s = _addressed(r, s, setting)
                if s is not None and s.id not in seen:
                    seen.add(s.id)
                    out.append(s)
            continue
        s = _addressed(r, _value(r, pick(data, r.path), spec.source, r.id, r.name), setting)
        if s is not None and s.id not in seen:
            seen.add(s.id)
            out.append(s)
    # Sums last, in the order written, so one may build on another.
    have = {s.id.rsplit("/", 1)[-1]: s.value for s in out}
    # `now`, in seconds, so a sum can say how long until a moment: a time
    # reading's number is its moment in seconds.
    have.setdefault("now", time.time())
    # A setting that is a number may be used in a sum: a latitude, a capacity.
    for key, value in values.items():
        number = parse_number(value) if isinstance(value, str) else None
        if number is not None and _NUMERIC.fullmatch(value.strip()):
            have.setdefault(key, number)
    for r in readings:
        if r.calc is None:
            continue
        answer = work_out(r.calc, have)
        if answer is None:
            continue
        answer = answer * r.scale + r.offset
        if r.round is not None:
            answer = round(answer, r.round)
        worded = band_word(r.bands, answer)
        have[r.id] = answer
        sid = f"/{spec.source}/{r.id}"
        if sid not in seen:
            seen.add(sid)
            out.append(Sensor(id=sid, name=r.name or r.id, kind=r.category or "Reading",
                              value=float(answer), unit=r.unit, text=worded))
    return out


# Named types, in code, registered by name. See named.py.
NAMED_AUTH: dict[str, Callable[[SpecSource, Auth], tuple[str, int]]] = {}
NAMED_PROTOCOLS: dict[str, Callable[[SpecSource], dict[str, Any]]] = {}
BUILT_IN_AUTH = ("none", "key", "basic", "digest", "bearer", "login", "oauth2")
