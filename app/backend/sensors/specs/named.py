"""Named types: mechanisms a spec cannot say as data, written once here.

A spec refers to one by name. Each earns its place by being shared or by one
source being worth it, and each is added by a change to this file, never by a
spec. The spec still names, scales and samples the readings; a named type only
decides how to talk.
"""
from __future__ import annotations

import socket
import struct
import time
from typing import Any

from .engine import NAMED_AUTH, NAMED_PROTOCOLS, SpecError, SpecSource
from .model import Auth, Request
from .template import render


# ------------------------------------------------------------ sign-in types

def gigya_token_upgrade(src: SpecSource, m: Auth) -> tuple[str, int]:
    """SAP Gigya: log in for a session, then trade it for a signed token.

    Shared by several car and appliance clouds (Renault and Dacia, De'Longhi
    Coffee Link). The spec gives the Gigya host and the vendor's public API
    key as params; the person gives an email and password.
    """
    p = m.params
    host = str(p.get("host") or "").rstrip("/")
    key = str(p.get("api_key") or "")
    if not host or not key:
        raise SpecError("gigya-token-upgrade needs params host and api_key")
    look = src._lookup({})
    login = src._request("login", Request(method="POST", url=f"{host}/accounts.login", form={
        "loginID": render(m.username or "{username}", look),
        "password": render(m.password or "{password}", look),
        "apiKey": key}), {}, signed=False).data
    if not isinstance(login, dict) or login.get("errorCode"):
        raise SpecError(f"signing in was refused: "
                        f"{(login or {}).get('errorMessage', 'check the email and password')}")
    session = (login.get("sessionInfo") or {}).get("cookieValue")
    if not session:
        raise SpecError("signing in returned no session")
    life = int(p.get("expiration") or 900)
    jwt = src._request("token", Request(method="POST", url=f"{host}/accounts.getJWT", form={
        "login_token": session, "apiKey": key,
        "fields": str(p.get("fields") or "data.personId,data.gigyaDataCenter"),
        "expiration": str(life)}), {}, signed=False).data
    token = (jwt or {}).get("id_token") if isinstance(jwt, dict) else None
    if not token:
        raise SpecError("the session could not be traded for a token")
    return str(token), life


NAMED_AUTH["gigya-token-upgrade"] = gigya_token_upgrade


# --------------------------------------------------------------- protocols

def _host_port(src: SpecSource, default_port: int) -> tuple[str, int]:
    look = src._lookup({})
    raw = render(str(src.spec.params.get("address") or "{host}"), look).strip()
    host, _, port = raw.rpartition(":") if raw.count(":") == 1 else (raw, "", "")
    return (host or raw), int(port or src.spec.params.get("port") or default_port)


def mpd(src: SpecSource) -> dict[str, Any]:
    """Music Player Daemon: a line protocol on TCP 6600.

    Answers: status and currentsong, as `key: value` lines, each an object.
    """
    host, port = _host_port(src, 6600)
    look = src._lookup({})
    password = ""
    if any(s.key == "password" for s in src.spec.settings):
        password = str(look("password") or "")
    out: dict[str, Any] = {}
    with socket.create_connection((host, port), timeout=src.timeout) as sock:
        f = sock.makefile("rwb")
        hello = f.readline().decode("utf-8", "replace")
        if not hello.startswith("OK MPD"):
            raise SpecError("that address did not answer as an MPD server")

        def ask(cmd: str) -> dict[str, str]:
            f.write(cmd.encode("utf-8") + b"\n")
            f.flush()
            got: dict[str, str] = {}
            while True:
                line = f.readline().decode("utf-8", "replace").rstrip("\n")
                if not line:
                    raise SpecError("the MPD server closed the connection")
                if line == "OK":
                    return got
                if line.startswith("ACK"):
                    raise SpecError(f"MPD refused {cmd.split()[0]}: {line}")
                k, _, v = line.partition(": ")
                got.setdefault(k.lower(), v)
        if password:
            ask(f'password "{password}"')
        for cmd in ("status", "currentsong", "stats"):
            out[cmd] = ask(cmd)
    return out


NAMED_PROTOCOLS["mpd"] = mpd


def modbus_tcp(src: SpecSource) -> dict[str, Any]:
    """Modbus TCP: read the register blocks the spec lists.

    params.blocks: [{name, unit_id, function: holding|input, start, count}].
    Each block's answer is a list of 16-bit registers; a reading's path picks
    one with `[n]`, and `decode` params turn pairs into 32-bit values:
    params.decode: {name: {block, at, type: u32|s32|f32|s16|u64|s64, order: big|little}}.

    A block marked `optional: true` that the device refuses is left out and
    the rest are still read: registers a newer firmware added must not cost an
    older device everything. `params.pause` waits that many seconds after
    connecting, for a dongle that is not ready at once.
    """
    host, port = _host_port(src, 502)
    blocks = src.spec.params.get("blocks") or []
    if not blocks:
        raise SpecError("a modbus-tcp spec needs params.blocks")
    look = src._lookup({})
    out: dict[str, Any] = {}
    with socket.create_connection((host, port), timeout=src.timeout) as sock:
        pause = min(3.0, max(0.0, float(src.spec.params.get("pause") or 0)))
        if pause:
            time.sleep(pause)
        for tid, b in enumerate(blocks, start=1):
            fn = 4 if str(b.get("function", "holding")) == "input" else 3
            unit = int(render(str(b.get("unit_id", 1)), look) or 1)
            start, count = int(b["start"]), int(b.get("count", 1))
            if not 1 <= count <= 125:
                raise SpecError("a block reads 1 to 125 registers")
            pdu = struct.pack(">BHH", fn, start, count)
            sock.sendall(struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu)
            head = _recv(sock, 7)
            _, _, length, _ = struct.unpack(">HHHB", head)
            body = _recv(sock, length - 1)
            if body[0] & 0x80 and b.get("optional"):
                continue
            if body[0] & 0x80:
                raise SpecError(f"the device refused block {b.get('name')}: "
                                f"exception {body[1]}")
            n = body[1] // 2
            out[str(b.get("name") or f"block{tid}")] = list(struct.unpack(f">{n}H", body[2:2 + n * 2]))
    for name, d in (src.spec.params.get("decode") or {}).items():
        regs = out.get(str(d.get("block")))
        at = int(d.get("at", 0))
        if not regs:
            continue
        typ = str(d.get("type", "u32"))
        if typ == "s16":
            out[name] = struct.unpack(">h", struct.pack(">H", regs[at]))[0]
            continue
        if typ in ("u64", "s64"):
            if at + 3 >= len(regs):
                continue
            words = regs[at:at + 4]
            if str(d.get("order", "big")) == "little":
                words = words[::-1]
            out[name] = struct.unpack(">Q" if typ == "u64" else ">q", struct.pack(">4H", *words))[0]
            continue
        if at + 1 >= len(regs):
            continue
        hi, lo = regs[at], regs[at + 1]
        if str(d.get("order", "big")) == "little":
            hi, lo = lo, hi
        raw = struct.pack(">HH", hi, lo)
        out[name] = struct.unpack({"u32": ">I", "s32": ">i", "f32": ">f"}[typ], raw)[0]
    return out


def _recv(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise SpecError("the device closed the connection")
        data += chunk
    return data


NAMED_PROTOCOLS["modbus-tcp"] = modbus_tcp


def _wifi_escape(text: str) -> str:
    """The characters the Wi-Fi code format gives a meaning to, made plain."""
    return "".join("\\" + c if c in '\\;,:"' else c for c in text)


def wifi_qr(src: SpecSource) -> dict[str, Any]:
    """A Wi-Fi network's details as the text a phone's camera offers to join.

    Nothing is asked of anything: the name and password come from Settings,
    where the password is locked like any other, so a panel design carries
    neither and can be shared.
    """
    look = src._lookup({})

    def setting(key: str) -> str:
        try:
            return str(look(key) or "").strip()
        except KeyError:
            return ""
    name, password = setting("name"), setting("password")
    security = setting("security") or "WPA"
    if not name:
        raise SpecError("give the network's name")
    if security.lower() in ("none", "nopass") or not password:
        if security.lower() not in ("none", "nopass"):
            raise SpecError(f"a {security} network needs its password; choose "
                            f"none for a network without one")
        code, security, password = f"WIFI:T:nopass;S:{_wifi_escape(name)};", "none", ""
    else:
        code = f"WIFI:T:{security};S:{_wifi_escape(name)};P:{_wifi_escape(password)};"
    if setting("hidden").lower() == "yes":
        code += "H:true;"
    return {"qr": code + ";", "name": name, "password": password, "security": security}


NAMED_PROTOCOLS["wifi-qr"] = wifi_qr
