"""Asking once for passwords and tokens this app cannot unlock.

An exe carries its sources' secrets locked to the Windows account that built
it (see app/backend/vault.py). Run by someone else, or on another PC, those
cannot be unlocked, and signing in with a blank password would only produce
a panel of zeros with no explanation. So at start-up the app asks for each
one, with Windows' own masked credential prompt, and keeps the answer locked
to this account in its application data. It asks again only if that answer
is ever lost.

Nothing is asked when every secret unlocks, which is the usual case: the
person who built the app, on the PC they built it on.
"""
from __future__ import annotations

import sys
from typing import Callable

# (title, message, username) -> the secret, or None when the person cancels.
Prompt = Callable[[str, str, str], "str | None"]

_LABELS = {"token": "token", "password": "password"}


def missing(data: dict) -> list[tuple[dict, str]]:
    """Every (source, field) whose secret could not be unlocked here."""
    return [(c, f) for c in data.get("connectors") or []
            for f in c.get("locked") or []]


def ensure(prompt: Prompt | None = None) -> int:
    """Ask for each locked secret once. Returns how many were answered.

    A cancelled prompt is left unanswered, so the source reports that it
    could not sign in and the next start asks again.
    """
    from app.backend import settings as store
    from app.backend.sensors import connectors as C

    todo = missing(store.load())
    if not todo:
        return 0
    if prompt is None:
        if sys.platform != "win32":
            return 0
        prompt = windows_prompt
    answered = 0
    for entry, field in todo:
        kind = entry.get("kind", "source")
        name, label = _names(entry, field)
        name = name or C.KINDS.get(kind, {}).get("label", kind)
        where = entry.get("url") or ""
        message = (f"This panel reads from {name}{' at ' + where if where else ''}. "
                   f"Its {label} was saved by someone else, so "
                   "it cannot be used here. Type it in once and it is kept for this "
                   "Windows account only.")
        secret = prompt(f"TuringSmart: {name}", message, entry.get("username") or name)
        if secret:
            store.asked_put(entry, field, secret)
            answered += 1
    return answered


def _names(entry: dict, field: str) -> tuple[str | None, str]:
    """The source's name and what the secret is called, as its spec says."""
    doc = entry.get("spec_doc")
    key = field.partition(".")[2]
    if isinstance(doc, dict) and key:
        for s in doc.get("settings") or []:
            if s.get("key") == key:
                return doc.get("name"), str(s.get("label") or key).lower()
        return doc.get("name"), key
    return None, _LABELS.get(field, key or field)


def windows_prompt(title: str, message: str, username: str) -> str | None:
    """Windows' credential dialog, with the password box masked.

    The username box shows which source is asking and cannot be changed.
    """
    import ctypes
    from ctypes import wintypes

    class CREDUI_INFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hwndParent", wintypes.HWND),
                    ("pszMessageText", wintypes.LPCWSTR), ("pszCaptionText", wintypes.LPCWSTR),
                    ("hbmBanner", wintypes.HBITMAP)]

    GENERIC, ALWAYS_SHOW, DO_NOT_PERSIST, KEEP_USERNAME = 0x40000, 0x80, 0x2, 0x100000
    info = CREDUI_INFOW(ctypes.sizeof(CREDUI_INFOW), None, message, title, None)
    user = ctypes.create_unicode_buffer(username[:512], 513)
    secret = ctypes.create_unicode_buffer(1025)
    save = wintypes.BOOL(False)
    credui = ctypes.WinDLL("credui")
    fn = credui.CredUIPromptForCredentialsW
    fn.argtypes = [ctypes.POINTER(CREDUI_INFOW), wintypes.LPCWSTR, ctypes.c_void_p,
                   wintypes.DWORD, wintypes.LPWSTR, wintypes.ULONG, wintypes.LPWSTR,
                   wintypes.ULONG, ctypes.POINTER(wintypes.BOOL), wintypes.DWORD]
    fn.restype = wintypes.DWORD
    result = fn(ctypes.byref(info), "TuringSmart", None, 0, user, 513, secret, 1025,
                ctypes.byref(save), GENERIC | ALWAYS_SHOW | DO_NOT_PERSIST | KEEP_USERNAME)
    value = secret.value if result == 0 else None
    ctypes.memset(secret, 0, ctypes.sizeof(secret))
    return value or None
