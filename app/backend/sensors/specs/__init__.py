"""Sources described by spec files, found in the specs folders.

Two folders are read: the one shipped with the editor, and the person's own
(`specs` in their TuringSmart folder). Dropping a file into either makes the
source appear in the catalogue without a restart, and removing it takes it
away: the folders are looked at again whenever their contents change.

A spec that cannot be used is not silently skipped. It is listed in
`problems()` with the reason, which the settings page shows.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .model import FORMAT, Spec
from .engine import (BUILT_IN_AUTH, NAMED_AUTH, NAMED_PROTOCOLS, SpecError,
                     SpecSource, check_hosts, written_hosts)
from . import named  # noqa: F401  registers the named types

__all__ = ["FORMAT", "Spec", "SpecSource", "SpecError", "folders", "all_specs", "get",
           "problems", "load_text", "kind_info", "sample", "source_for", "is_spec_kind"]

RESCAN_EVERY = 2.0
PROTOCOLS = ("http",)


def folders() -> list[Path]:
    from ...paths import SPECS, USER_SPECS

    out = []
    for f in (SPECS, USER_SPECS):
        if f not in out:
            out.append(f)
    return out


def _reserved() -> set[str]:
    from ..connectors import BUILT_IN
    return set(BUILT_IN)


def load_text(text: str, where: str = "spec") -> Spec:
    """A spec from YAML text, checked, or SpecError with the reason."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise SpecError(f"{where} is not valid YAML: {e}") from e
    if not isinstance(raw, dict):
        raise SpecError(f"{where} is not a spec: it should be a mapping of fields")
    try:
        spec = Spec.model_validate(raw)
    except ValidationError as e:
        first = e.errors()[0]
        loc = ".".join(str(x) for x in first.get("loc", ()))
        raise SpecError(f"{where}: {loc + ': ' if loc else ''}{first.get('msg')}") from e
    check_usable(spec)
    return spec


def check_usable(spec: Spec) -> None:
    """Refuse, with the reason, a spec this version cannot run."""
    if spec.protocol not in PROTOCOLS and spec.protocol not in NAMED_PROTOCOLS:
        raise SpecError(f"this source needs the protocol {spec.protocol}, which this "
                        f"version of TuringSmart does not have")
    for m in spec.methods():
        t = m.type or "none"
        if t not in BUILT_IN_AUTH and t not in NAMED_AUTH:
            raise SpecError(f"this source needs the sign-in type {t}, which this "
                            f"version of TuringSmart does not have")
        if t == "login" and m.request is None:
            raise SpecError(f"the login method {m.id or ''} needs its request".replace("  ", " "))
        if t == "oauth2" and not m.token_url:
            raise SpecError("an oauth2 method needs its token_url")
    check_hosts(spec)


_lock = threading.Lock()
_state: dict[str, Any] = {"key": None, "at": 0.0, "specs": {}, "problems": [], "files": {}}


def _files() -> list[Path]:
    out = []
    for folder in folders():
        if folder.is_dir():
            out += sorted(p for p in folder.iterdir()
                          if p.suffix.lower() in (".yaml", ".yml") and p.is_file())
    return out


def _scan(force: bool = False) -> None:
    now = time.monotonic()
    if (not force and now - _state["at"] < RESCAN_EVERY and _state["key"] is not None
            and _state["key"][0] == tuple(str(f) for f in folders())):
        return
    files = _files()
    key = (tuple(str(f) for f in folders()),
           tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files))
    _state["at"] = now
    if key == _state["key"] and not force:
        return
    specs: dict[str, Spec] = {}
    where: dict[str, str] = {}
    probs = []
    reserved = _reserved()
    for p in files:
        try:
            spec = load_text(p.read_text(encoding="utf-8"), p.name)
        except (SpecError, OSError, UnicodeDecodeError) as e:
            probs.append({"file": p.name, "folder": str(p.parent), "error": str(e)})
            continue
        if spec.id in reserved:
            probs.append({"file": p.name, "folder": str(p.parent),
                          "error": f"{spec.id} is the name of a built-in source"})
            continue
        # The person's own folder is read last, so their copy of a spec wins.
        specs[spec.id] = spec
        where[spec.id] = str(p)
    _state.update(key=key, specs=specs, problems=probs, files=where)


def all_specs() -> dict[str, Spec]:
    with _lock:
        _scan()
        return dict(_state["specs"])


def problems() -> list[dict]:
    with _lock:
        _scan()
        return list(_state["problems"])


def file_of(spec_id: str) -> str | None:
    with _lock:
        _scan()
        return _state["files"].get(spec_id)


def refresh() -> None:
    with _lock:
        _scan(force=True)


def get(spec_id: str) -> Spec | None:
    return all_specs().get(spec_id)


def is_spec_kind(kind: str) -> bool:
    return get(kind) is not None


def source_for(entry: dict, spec: Spec | None = None, timeout: float | None = None) -> SpecSource:
    """The connector for a saved source whose kind is a spec.

    An exported app has no specs folder: the builder writes the spec into the
    saved source as `spec_doc`, so the app reads exactly the spec it was
    built with.
    """
    if spec is None:
        doc = entry.get("spec_doc")
        if isinstance(doc, dict):
            try:
                spec = Spec.model_validate(doc)
            except ValidationError as e:
                raise SpecError(f"the spec built into this app is damaged: {e}") from e
        else:
            spec = get(entry.get("kind") or "")
    if spec is None:
        raise SpecError(f"no spec called {entry.get('kind')} is installed")
    src = SpecSource(spec=spec, values=dict(entry.get("values") or {}),
                     secrets=dict(entry.get("secrets") or {}),
                     method_id=str(entry.get("method") or ""),
                     instance=int(entry.get("instance") or 1))
    if timeout:
        src.timeout = timeout
    return src


def kind_info(spec: Spec) -> dict:
    """What the settings page and the registry need to know about a spec."""
    fields = []
    methods = spec.methods()
    # A method that lists its settings uses those and the ones nobody lists;
    # one that lists none uses every setting no other method claims.
    claimed = {k for m in methods for k in (m.settings or [])}
    for s in spec.settings:
        used_by = [m.id for m in methods
                   if s.key not in claimed or s.key in (m.settings or [])]
        fields.append({"key": s.key, "label": s.label, "hint": s.hint,
                       "placeholder": s.placeholder, "default": s.default,
                       "required": s.required, "secret": s.secret,
                       "type": "password" if s.secret else s.type,
                       "options": s.options,
                       "methods": used_by if len(methods) > 1 else None})
    hosts = written_hosts(spec)
    hint = spec.hint or spec.needs or spec.name
    if hosts:
        hint += (" " if hint.endswith(".") else ". ") + "Contacts " + ", ".join(hosts) + "."
    return {
        "label": spec.name,
        "platforms": None,
        "requires": (),
        "needs": "fields",
        "spec": True,
        "category": spec.category,
        "brand": spec.brand,
        "aliases": spec.aliases,
        "hint": hint,
        "hosts": hosts,
        "fields": fields,
        "methods": [{"id": m.id, "label": m.label, "type": m.type} for m in methods]
        if len(methods) > 1 else [],
        "choose": getattr(spec.auth, "choose", None),
        "default_url": "",
        "cache": max(spec.poll.every, spec.poll.at_least),
        "cache_min": spec.poll.at_least,
        "source_name": spec.source,
    }


def plain_sample(name: str) -> str:
    """Only the file's own name: a sample never reaches outside its folder."""
    return Path(name.replace("\\", "/")).name or "missing"


def sample(source: str, reading: str):
    """A spec's own sample for one of its readings, for the preview."""
    from ..samples import Sample

    for spec in all_specs().values():
        if spec.source != source:
            continue
        for m in spec.methods():
            for r in (m.readings or []) + spec.readings:
                if r.each:
                    if reading in r.samples:
                        given = r.samples[reading]
                        unit = r.unit.replace("{key}", reading)
                        if isinstance(given, str):
                            return Sample(value=1.0, text=given, unit=unit)
                        return Sample(value=float(given), unit=unit, moves=r.moves)
                    continue
                if r.id == reading and r.sample is not None:
                    if r.kind == "picture":
                        # A picture's sample names one of the shipped sample
                        # pictures, which is what the preview then shows.
                        from ..samples import EXAMPLES
                        shot = EXAMPLES / "samples" / plain_sample(str(r.sample))
                        return Sample(value=1.0, text=str(shot.resolve()))
                    if r.bands and isinstance(r.sample, str):
                        # A banded number previews as its word, with a number
                        # from inside that band behind it for a bar or a rule.
                        tops = [t for t, w in r.bands if w == r.sample and t is not None]
                        below = [t for t, _ in r.bands if t is not None]
                        number = tops[0] if tops else (below[-1] + 1 if below else 1.0)
                        return Sample(value=float(number), text=r.sample, unit=r.unit)
                    if isinstance(r.sample, str) or r.kind != "number":
                        return Sample(value=1.0, text=str(r.sample), unit=r.unit)
                    return Sample(value=float(r.sample), unit=r.unit, moves=r.moves)
    return None


def check(spec: Spec) -> list[str]:
    """What is wrong with a spec against its own recorded answers.

    Every reading that is not one-per-item must come out of the recorded
    answer it reads from, and a one-per-item reading must give at least one.
    A spec with no recorded answers is reported, because without them nobody
    can check it without the device.
    """
    from .engine import extract, parse_answer

    out = []
    if not spec.recorded:
        return ["it has no recorded answers, so it cannot be checked without the device"]
    answers = {}
    for name, value in spec.recorded.items():
        if isinstance(value, str):
            req = spec.requests.get(name)
            for m in spec.methods():
                req = req or (m.requests or {}).get(name)
            how = req.parse if req is not None else "auto"
            try:
                value = parse_answer(value.encode("utf-8"), "", how)
            except Exception as e:
                out.append(f"the recorded answer {name} cannot be read: {e}")
                continue
        answers[name] = value
    # A setting with nothing in it is given its example, so a sum that needs
    # a latitude can be worked out.
    values = {s.key: s.default or s.placeholder for s in spec.settings}
    for m in spec.methods():
        readings = m.readings or spec.readings
        first = next(iter({**spec.requests, **(m.requests or {})}), None)
        for r in readings:
            if r.calc is not None:
                found = extract(spec, readings, answers, values)
                if not any(s.id.rsplit("/", 1)[-1] == r.id for s in found):
                    out.append(f"reading {r.id} cannot be worked out from the "
                               f"recorded answers")
                continue
            src = r.from_ or first
            if spec.protocol == "http" and src not in answers:
                out.append(f"reading {r.id} reads {src}, which has no recorded answer")
                continue
            got = extract(spec, [r], answers if spec.protocol != "http"
                          else {src: answers.get(src)})
            if not got:
                out.append(f"reading {r.id} is not in the recorded answer {src}")
            elif r.kind == "number" and r.sample is not None and isinstance(r.sample, str) \
                    and not r.bands:
                out.append(f"reading {r.id} is a number but its sample is a word")
    return out
