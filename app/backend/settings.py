"""Where connector settings live, and how they are read and written.

Kept out of the panel documents on purpose: a panel is a design and should be
shareable, while these are facts about one machine. A panel that reads CPU
temperature should open on a machine that cannot supply it, and simply say so.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .paths import DATA as ROOT

SETTINGS = Path(os.environ.get("TURINGSMART_SETTINGS") or (ROOT / "settings.json"))


def path() -> Path:
    """Where settings live, re-read each time.

    Looked up per call rather than fixed at import, so a test can point this
    somewhere harmless. Reading the developer's own settings made one test pass
    or fail depending on whether a monitor happened to be configured.

    In an exported exe the order is: an explicit override, then a file beside
    the exe, then the copy built into it. Beside-the-exe comes first so a build
    can be moved to a machine whose monitor is on a different port without
    rebuilding, while the built-in copy means the usual case needs no files at
    all.
    """
    env = os.environ.get("TURINGSMART_SETTINGS")
    if env:
        return Path(env)

    import sys

    if getattr(sys, "frozen", False):
        beside = Path(sys.executable).resolve().parent / "TuringSmart.settings.json"
        if beside.is_file():
            return beside
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            built_in = Path(meipass) / "settings.json"
            if built_in.is_file():
                return built_in
        return beside
    return SETTINGS

DEFAULTS: dict[str, Any] = {
    "connectors": [],
    # Path to the monitor's own executable. Not used to read anything: it is
    # remembered so the settings page can offer to start it, and so there is
    # one obvious place to record where the vetted copy lives.
    "monitor_path": "",
}


def load() -> dict:
    """Current settings, falling back to defaults rather than raising.

    A corrupt settings file must not stop the editor opening: it would leave no
    way to fix the setting that broke it.
    """
    out = {**DEFAULTS, "connectors": []}
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return out
    except Exception as e:
        out["error"] = f"{path().name} could not be read, so defaults are in use: {e}"
        return out
    if isinstance(raw, dict):
        for key, value in raw.items():
            out[key] = value
    out["connectors"] = [_moved(_unlock(c)) for c in out.get("connectors") or []
                         if isinstance(c, dict)]
    return out


# Sources that were built in and took "latitude, longitude" as their address.
# Each is a spec file now, under a fuller name, with the same readings.
_PLACES = {"air": "air-quality", "sea": "sea-conditions", "quakes": "earthquakes"}


def _place_moved(entry: dict) -> dict:
    """Air quality, sea conditions or earthquakes as an older version saved it."""
    import re

    out = dict(entry)
    kind = out["kind"]
    parts = [p for p in re.split(r"[\s,/]+", str(out.get("url") or "").strip()) if p]
    out["kind"] = _PLACES[kind]
    out["url"] = ""
    values = {"latitude": parts[0] if len(parts) > 1 else "",
              "longitude": parts[1] if len(parts) > 1 else ""}
    if kind == "quakes":
        radius = parts[2].lower().removesuffix("km") if len(parts) > 2 else "500"
        values["radius"] = radius
        # No place meant the whole world.
        out["method"] = "near" if len(parts) > 1 else "world"
    out["values"] = values
    return out


def _moved(entry: dict) -> dict:
    """A source saved by an older version, in the shape this one reads.

    GitHub was built in and kept its repository in `url` and its token in
    `token`. It is a spec file now, which keeps settings in `values` and
    secrets in `secrets`. The source keeps its number, so every panel bound
    to /github1/... carries on reading the same repository.
    """
    if entry.get("kind") in _PLACES and not entry.get("values"):
        return _place_moved(entry)
    if entry.get("kind") == "exchange":
        # "GBP: USD, EUR" or a bare "GBP": the base is all that mattered.
        out = dict(entry)
        base = str(out.get("url") or "").partition(":")[0].strip().upper()
        out["kind"] = "exchange-rates"
        out["url"] = ""
        out["values"] = {"base": base if len(base) == 3 and base.isalpha() else "USD"}
        return out
    if entry.get("kind") != "github" or entry.get("values"):
        return entry
    import re

    out = dict(entry)
    raw = re.sub(r"^(https?://)?(www\.)?github\.com/", "", str(out.pop("url", "") or "").strip(),
                 flags=re.I)
    parts = [p for p in raw.split("/") if p]
    owner = parts[0] if parts else ""
    repo = parts[1] if len(parts) > 1 else ""
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    out["url"] = ""
    out["values"] = {"owner": owner, "repo": repo}
    token = str(out.pop("token", "") or "")
    out["token"] = ""
    was_locked = "token" in (out.get("locked") or [])
    out["secrets"] = {"token": token} if token or was_locked else {}
    out["method"] = "token" if token or was_locked else "open"
    if was_locked:
        # A token this account cannot unlock stays locked, under its new name.
        out["locked"] = ["secrets.token" if f == "token" else f for f in out["locked"]]
        sealed = dict(out.get("sealed") or {})
        sealed["secrets.token"] = sealed.pop("token", "")
        out["sealed"] = sealed
    return out


def _unlock(entry: dict) -> dict:
    """One saved source with its secrets readable, or marked as locked.

    A secret this Windows account cannot unlock was saved by someone else or
    on another PC, usually inside an exe that was passed on. It falls back to
    an answer this account gave before (see `asked`), and failing that is left
    empty and named in `locked`, so the app can ask rather than sign in with
    a blank password.
    """
    from . import vault

    out = dict(entry)
    locked = []
    sealed = {}
    for field in vault.secret_names(out):
        value = vault.get_field(out, field)
        if not vault.is_protected(value):
            continue
        plain = vault.unprotect(value)
        if plain is None:
            plain = asked_get(out, field)
        if plain is None:
            locked.append(field)
            sealed[field] = value
            plain = ""
        vault.set_field(out, field, plain)
    if locked:
        # The original stays with it, so saving the settings again does not
        # replace a secret someone else can still unlock with an empty one.
        out["locked"] = locked
        out["sealed"] = sealed
    return out


# ------------------------------------------------------------------ asked for
#
# Secrets typed in on this PC for an exe whose own copy is locked to someone
# else. Kept per Windows account, locked the same way, in the account's own
# application data rather than beside the exe, so passing the exe on again
# never passes the answers with it.

def asked_path() -> Path:
    env = os.environ.get("TURINGSMART_ASKED")
    if env:
        return Path(env)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "TuringSmart" / "credentials.json"


def _asked_key(entry: dict, field: str) -> str:
    return f"{entry.get('kind')}#{entry.get('instance', 1)}@{entry.get('url', '')}:{field}"


def _asked_all() -> dict:
    try:
        data = json.loads(asked_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def asked_get(entry: dict, field: str) -> str | None:
    from . import vault

    value = _asked_all().get(_asked_key(entry, field))
    return vault.unprotect(value) if isinstance(value, str) else None


def asked_put(entry: dict, field: str, secret: str) -> None:
    from . import vault

    data = _asked_all()
    data[_asked_key(entry, field)] = vault.protect(secret)
    target = asked_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(data: dict) -> dict:
    """Write settings, replacing the file atomically.

    Written to a temporary file and moved into place: a half-written settings
    file is the one thing here that could stop the editor starting.
    """
    from . import vault

    keep = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    # Secrets are written locked to this Windows account, never in plain text.
    conns = []
    for c in keep.get("connectors") or []:
        if not isinstance(c, dict):
            continue
        conns.append(vault.protect_entry(restore_sealed(c)))
    keep["connectors"] = conns
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(keep, fh, indent=2)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return load()


def restore_sealed(entry: dict) -> dict:
    """A saved source with its locked originals back in any empty field."""
    from . import vault

    sealed = entry.get("sealed") or {}
    out = {k: v for k, v in entry.items() if k not in ("locked", "sealed")}
    for field, blob in sealed.items():
        if not vault.get_field(out, field):
            vault.set_field(out, field, blob)
    return out


def protect_plain() -> bool:
    """Lock any secret still stored in plain text. True if the file changed.

    Run when the editor starts, so settings saved before secrets were
    protected do not stay readable until the person happens to press Save.
    A file beside an exported exe is the person's own and is left alone.
    """
    from . import vault

    if not vault.available():
        return False
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    conns = raw.get("connectors") if isinstance(raw, dict) else None
    if not isinstance(conns, list):
        return False
    plain = any(isinstance(v, str) and v and not vault.is_protected(v)
                for c in conns if isinstance(c, dict)
                for v in (vault.get_field(c, f) for f in vault.secret_names(c)))
    if plain:
        save(load())
    return plain
