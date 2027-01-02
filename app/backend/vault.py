"""Keeping a source's token and password unreadable to anyone but the person.

Secrets are encrypted with Windows' per-user data protection (DPAPI): only
the same Windows account, on the same PC, can decrypt them. So the editor's
settings file and every exported app carry a secret that works for the
person who saved it and reads as noise to anyone holding a copy.

What this does not do, and cannot: protect a PC where something already runs
as that person. And it deliberately does not hide a key inside the program to
"encrypt" secrets with, which would protect nothing, because the key would
ship with them.

A stored secret looks like "dpapi1:<base64>". Anything without that prefix is
a plain value, from before this existed or from a file the person wrote by
hand, and is used as it stands.

Off Windows there is no DPAPI: `protect` returns the value unchanged and
`available()` says so, so a build can refuse to pretend.
"""
from __future__ import annotations

import base64
import sys

PREFIX = "dpapi1:"
# Which settings of a source are secrets. With spec files each spec marks its
# own; these are the two fields a saved source can carry today.
SECRET_FIELDS = ("token", "password")
# Mixed into the encryption so a blob made by another program that uses DPAPI
# is never mistaken for one of ours, and the reverse.
_ENTROPY = b"TuringSmart credentials v1"


def available() -> bool:
    return sys.platform == "win32"


def is_protected(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def _blob(data: bytes):
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB, DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt(data: bytes, encrypt: bool) -> bytes:
    import ctypes

    DATA_BLOB, blob_in, _keep_in = _blob(data)
    _, entropy, _keep_e = _blob(_ENTROPY)
    blob_out = DATA_BLOB()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    UI_FORBIDDEN = 0x1          # never show a prompt: this runs unattended
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, ctypes.byref(entropy), None, None,
            UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise OSError(ctypes.get_last_error(), "Windows could not "
                      + ("protect" if encrypt else "unlock") + " the secret")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect(value: str) -> str:
    """The value locked to this Windows account. Empty and protected values pass through."""
    if not value or is_protected(value) or not available():
        return value
    raw = _crypt(value.encode("utf-8"), encrypt=True)
    return PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect(value: str) -> str | None:
    """The plain value, or None when this account cannot unlock it.

    None means the secret was locked by someone else or on another PC: the
    caller should ask for it, not treat it as an empty password.
    """
    if not is_protected(value):
        return value
    if not available():
        return None
    try:
        return _crypt(base64.b64decode(value[len(PREFIX):]), encrypt=False).decode("utf-8")
    except (OSError, ValueError):
        return None


def secret_names(entry: dict) -> list[str]:
    """Every secret field of one saved source, by name.

    The built-in ones are `token` and `password`. A source described by a
    spec keeps all of its secret settings in `secrets`, named here as
    `secrets.<key>`, whatever the spec calls them.
    """
    names = [f for f in SECRET_FIELDS if f in entry]
    nested = entry.get("secrets")
    if isinstance(nested, dict):
        names += [f"secrets.{k}" for k in nested]
    return names


def get_field(entry: dict, name: str):
    head, _, key = name.partition(".")
    if key:
        nested = entry.get(head)
        return nested.get(key) if isinstance(nested, dict) else None
    return entry.get(name)


def set_field(entry: dict, name: str, value) -> None:
    head, _, key = name.partition(".")
    if key:
        nested = dict(entry.get(head) or {})
        nested[key] = value
        entry[head] = nested
    else:
        entry[name] = value


def protect_entry(entry: dict) -> dict:
    """A copy of one saved source with its secret fields locked."""
    out = dict(entry)
    for field in secret_names(out):
        value = get_field(out, field)
        if isinstance(value, str):
            set_field(out, field, protect(value))
    return out
