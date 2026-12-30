"""Reading a named shared memory block, and telling absent from refused apart.

`mmap.mmap(-1, n, tagname=...)` always goes through CreateFileMapping, which
**creates** the object when it does not exist. That makes it useless for asking
whether a monitor is publishing anything:

- For an ordinary name it quietly succeeds and hands back a zero-filled block
  of our own making, which reads as a monitor reporting nothing.
- For a `Global\\` name it fails with access denied, because creating there
  needs a privilege an ordinary process does not have. So a monitor that is
  simply not running looks exactly like one we are not allowed to read.

That second case matters: it is the difference between telling someone an
elevated build might help and telling them to start their monitor. OpenFileMapping
makes the distinction, because it does not create: error 2 means there is nothing
there, error 5 means there is and we may not see it.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

FILE_MAP_READ = 0x0004
ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5


@dataclass(slots=True)
class Block:
    """The outcome of looking for a named block."""

    state: str            # "ok" | "absent" | "refused" | "unsupported"
    data: bytes = b""
    detail: str = ""


def _kernel32():
    # Imported here, not at the top: `ctypes.wintypes` raises on anything that
    # is not Windows, and this module has to be importable on the machines the
    # runtime is meant to run on even though nothing here will work there.
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.OpenFileMappingW.restype = wintypes.HANDLE
    k.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                wintypes.DWORD, ctypes.c_size_t]
    k.MapViewOfFile.restype = ctypes.c_void_p
    k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k.UnmapViewOfFile.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


def read(tag: str, size: int) -> Block:
    """Read `size` bytes of an existing named block, without creating one."""
    if sys.platform != "win32":
        return Block("unsupported", detail="Named shared memory is Windows only.")
    try:
        k = _kernel32()
    except Exception as e:                      # pragma: no cover - no kernel32
        return Block("unsupported", detail=str(e))

    handle = k.OpenFileMappingW(FILE_MAP_READ, False, tag)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED:
            return Block("refused",
                         detail=f"Windows would not let this app read {tag}. The monitor "
                                f"is publishing it, but it was started as administrator "
                                f"and this app was not. Close it and start it normally.")
        if err == ERROR_FILE_NOT_FOUND:
            return Block("absent", detail=f"Nothing is publishing {tag}.")
        return Block("absent", detail=f"Could not open {tag} (error {err}).")

    view = None
    try:
        view = k.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, size)
        if not view:
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED:
                return Block("refused", detail=f"Windows refused to map {tag} (error 5).")
            return Block("absent", detail=f"Could not map {tag} (error {err}).")
        buf = ctypes.create_string_buffer(size)
        ctypes.memmove(buf, view, size)
        return Block("ok", data=buf.raw)
    finally:
        if view:
            k.UnmapViewOfFile(ctypes.c_void_p(view))
        k.CloseHandle(handle)
