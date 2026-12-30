"""Checks on anything that arrives from outside: a request, a panel file, a
source's reply.

The editor listens on 127.0.0.1, but that does not make every caller the
user. Any web page open in the same browser can send requests to it, and a
panel file can come from someone else. These are the checks that hold either
way.
"""
from __future__ import annotations

import re
import string

# A file name the editor makes or serves: no folders, no drive, no "..".
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,150}$")


def plain_name(name: str) -> bool:
    """True for a bare file name, with nothing that could leave a folder.

    Checked before the name touches the filesystem at all. On Windows even
    resolving a path such as \\\\host\\share contacts that host and offers it the
    login's password hash, so a containment check after resolve() is too late.
    """
    return bool(_NAME.match(name or "")) and ".." not in name


def is_remote_path(path: str) -> bool:
    """A network share (\\\\host\\share, //host/share) or a URL, not a local file."""
    p = (path or "").strip()
    return p.startswith(("\\\\", "//")) or bool(re.match(r"^[A-Za-z][A-Za-z0-9+.-]+://", p))


def relative_inside(path: str) -> bool:
    """A relative path that stays inside its folder: no drive, root or "..". """
    p = (path or "").replace("\\", "/")
    if not p or p.startswith("/") or ":" in p:
        return False
    return all(part not in ("", "..") for part in p.split("/"))


# ------------------------------------------------------------ format strings

FORMAT_FIELDS = ("value", "unit", "text")
MAX_FORMAT = 200          # characters
MAX_FORMAT_NUMBER = 3     # digits in a width or precision: up to 999

_BIG_NUMBER = re.compile(r"\d{%d,}" % (MAX_FORMAT_NUMBER + 1))


def format_problem(spec: str) -> str | None:
    """Why this format string must not be used, or None when it is fine.

    A format string is Python's str.format, which is safe from code execution
    with only three plain names to fill, but not from size: "{value:>500000000}"
    builds half a gigabyte. So the fields are named, and widths and
    precisions are kept to three digits.
    """
    if len(spec) > MAX_FORMAT:
        return f"a format can be at most {MAX_FORMAT} characters"
    try:
        parts = list(string.Formatter().parse(spec))
    except ValueError as e:
        return f"not a format: {e}"
    for _, field_name, format_spec, _ in parts:
        if field_name is None:
            continue
        if field_name not in FORMAT_FIELDS:
            return ("a format can only use " + ", ".join("{%s}" % f for f in FORMAT_FIELDS)
                    + f", not {{{field_name}}}")
        if format_spec and ("{" in format_spec or "}" in format_spec):
            return "a format cannot nest one field inside another"
        if format_spec and _BIG_NUMBER.search(format_spec):
            return "a width or precision can be at most 999"
    return None
