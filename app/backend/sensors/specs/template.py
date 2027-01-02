"""Templates and steps: the only calculation a spec can ask for.

A template is text with `{name}` holes. A hole may be passed through named
steps, `{password|md5}`, and a whole template may be too, by writing the steps
after it: `"{method}\\n{path}|hmac_sha1(secret)|base64"`. The list of steps is
closed. A spec names them; it never writes one.

Hashes give their raw digest to a step that encodes (`base64`, `base64url`,
`hex`) and lowercase hex everywhere else, so `{body|md5|base64}` is the
Content-MD5 a vendor wants and `{password|sha256}` is the hex a login form
wants. Anything a step cannot express is a named type, in code.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import urllib.parse


class TemplateError(ValueError):
    """A template names something that does not exist."""


class Digest(bytes):
    """The raw output of a hash: hex when shown, raw when encoded."""

    def __str__(self) -> str:        # pragma: no cover - str() of bytes subclass
        return self.hex()


_HASHES = {"md5": hashlib.md5, "sha1": hashlib.sha1,
           "sha256": hashlib.sha256, "sha512": hashlib.sha512}
_HMACS = {f"hmac_{k}": v for k, v in _HASHES.items()}
STEPS = (tuple(_HASHES) + tuple(_HMACS)
         + ("base64", "base64url", "hex", "upper", "lower", "urlencode", "utf16le"))


def _text(value) -> str:
    if isinstance(value, Digest):
        return value.hex()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def _bytes(value) -> bytes:
    if isinstance(value, Digest):
        return value.hex().encode("ascii")
    if isinstance(value, bytes):
        return value
    return _text(value).encode("utf-8")


def _raw(value) -> bytes:
    """What an encoding step encodes: a digest's own bytes, else the text's."""
    if isinstance(value, (Digest, bytes)):
        return bytes(value)
    return _text(value).encode("utf-8")


_STEP = re.compile(r"^([a-z0-9_]+)(?:\(([A-Za-z0-9_.]+)\))?$")


def apply_step(value, step: str, lookup):
    m = _STEP.match(step.strip())
    if not m or m.group(1) not in STEPS:
        raise TemplateError(f"there is no step called {step.strip()!r}")
    name, arg = m.group(1), m.group(2)
    if name in _HASHES:
        return Digest(_HASHES[name](_bytes(value)).digest())
    if name in _HMACS:
        if not arg:
            raise TemplateError(f"{name} needs a key: {name}(setting)")
        key = lookup(arg)
        return Digest(hmac.new(_bytes(key), _bytes(value), _HMACS[name]).digest())
    if arg:
        raise TemplateError(f"the step {name} takes no argument")
    if name == "base64":
        return base64.b64encode(_raw(value)).decode("ascii")
    if name == "base64url":
        return base64.urlsafe_b64encode(_raw(value)).decode("ascii").rstrip("=")
    if name == "hex":
        return _raw(value).hex()
    if name == "upper":
        return _text(value).upper()
    if name == "lower":
        return _text(value).lower()
    if name == "urlencode":
        return urllib.parse.quote(_text(value), safe="")
    if name == "utf16le":
        return _text(value).encode("utf-16-le")
    raise TemplateError(step)      # pragma: no cover - STEPS and branches agree


_HOLE = re.compile(r"\{\{|\}\}|\{([^{}]+)\}")
# Steps written after the whole template: "...}|hmac_sha1(secret)|base64".
_TAIL = re.compile(r"((?:\|[a-z0-9_]+(?:\([A-Za-z0-9_.]+\))?)+)$")


def render(template: str, lookup, raw: bool = False):
    """Fill in a template. `lookup(name)` returns a value or raises KeyError.

    With `raw`, a template that is a single hole returns its value unchanged,
    so a number stays a number inside a JSON body.
    """
    if not isinstance(template, str):
        return template
    steps_after: list[str] = []
    m = _TAIL.search(template)
    if m and "}" in template[: m.start()]:
        candidate = [s for s in m.group(1).split("|") if s]
        if all(_STEP.match(s) and _STEP.match(s).group(1) in STEPS for s in candidate):
            steps_after = candidate
            template = template[: m.start()]

    def get(name: str):
        try:
            return lookup(name)
        except KeyError:
            raise TemplateError(f"nothing is called {name!r}") from None

    def hole(expr: str):
        parts = [p.strip() for p in expr.split("|")]
        value = get(parts[0])
        for step in parts[1:]:
            value = apply_step(value, step, get)
        return value

    single = _HOLE.fullmatch(template)
    if raw and single and single.group(1) and not steps_after:
        value = hole(single.group(1))
        return _text(value) if isinstance(value, bytes) else value

    def sub(mt):
        tok = mt.group(0)
        if tok == "{{":
            return "{"
        if tok == "}}":
            return "}"
        return _text(hole(mt.group(1)))

    out = _HOLE.sub(sub, template)
    if steps_after:
        value = out
        for step in steps_after:
            value = apply_step(value, step, get)
        return _text(value)
    return out


def names_in(template) -> set[str]:
    """Every name a template reads, including step keys."""
    out: set[str] = set()
    if not isinstance(template, str):
        return out
    for m in _HOLE.finditer(template):
        if not m.group(1):
            continue
        parts = [p.strip() for p in m.group(1).split("|")]
        out.add(parts[0])
        for step in parts[1:]:
            sm = _STEP.match(step)
            if sm and sm.group(2):
                out.add(sm.group(2))
    tail = _TAIL.search(template)
    if tail:
        for step in tail.group(1).split("|"):
            sm = _STEP.match(step) if step else None
            if sm and sm.group(2):
                out.add(sm.group(2))
    return out


def walk(value, fn):
    """Apply fn to every string inside a YAML structure."""
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [walk(v, fn) for v in value]
    if isinstance(value, dict):
        return {k: walk(v, fn) for k, v in value.items()}
    return value
