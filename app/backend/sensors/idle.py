"""How long since anyone touched the keyboard or mouse.

For dimming the panel when nobody is at the desk. Windows answers this for an
ordinary process through GetLastInputInfo. Elsewhere there is no one portable
question to ask, so the answer is None and nothing dims for idleness.
"""
from __future__ import annotations

import sys


def idle_seconds() -> float | None:
    """Seconds since the last input on this session, or None when unknown."""
    if sys.platform != "win32":
        return None
    try:
        # Inside the function: ctypes.wintypes raises on import off Windows,
        # and the runtime has to start on a Pi.
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        # Both are milliseconds since boot in 32 bits, so they wrap after 49
        # days; the subtraction is done in 32 bits for the same reason.
        now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None
