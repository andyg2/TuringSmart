"""Settings endpoints: connectors to hardware monitors and other sources.

Kept behind a test-before-save flow. A connector that cannot be reached is the
normal state while someone is setting one up, so the page has to be able to say
what went wrong without saving a broken configuration first.
"""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import settings as store
from ..sensors import connectors as C

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ConnectorSpec(BaseModel):
    """What gets written to disk.

    A field missing here is dropped on save without a word, which is how a
    Home Assistant token and an MQTT topic were being thrown away: the page
    sent them, the test used them, and the saved source then had neither.
    Anything the form collects has to appear here.
    """

    kind: str = "lhm-web"
    url: str = ""
    enabled: bool = True
    # Which source of this kind this is, from 1. The readings it supplies are
    # bound as /weather1/..., /weather2/..., so this number is part of what a
    # panel points at and must never change once saved.
    instance: int = 1
    token: str = ""
    query: str = ""
    topic: str = ""
    username: str = ""
    password: str = ""
    # Seconds a fetched reading is reused before asking again. None is the
    # kind's own default, which suits a public service's free quota.
    cache: int | None = Field(default=None, ge=0, le=86400)
    mapping: dict = Field(default_factory=dict)
    # A secret this Windows account cannot unlock: which fields, and their
    # locked originals, so a save from the page keeps them rather than
    # writing an empty password over one its owner can still open.
    locked: list[str] = Field(default_factory=list)
    sealed: dict[str, str] = Field(default_factory=dict)
    # A source described by a spec: its settings, its secret settings (kept
    # apart so they are locked like a token), and the sign-in method chosen.
    values: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    method: str = ""


class SettingsBody(BaseModel):
    connectors: list[ConnectorSpec] = Field(default_factory=list)
    monitor_path: str = ""


@router.get("")
def get_settings() -> dict:
    """Current settings, plus what kinds of connector exist."""
    data = store.load()
    # Each kind also says what it calls its readings, so the page can label a
    # source the way a panel refers to it: "Weather2", not "the second
    # Weather (Open-Meteo)".
    # Each kind also says what it calls its readings, so the page can label a
    # source the way a panel refers to it: "Weather2", not "the second
    # Weather (Open-Meteo)". And whether it can run here at all, so the page
    # can say so rather than offering something that is certain to fail.
    kinds = {k: {**v, "source": C.source_name(k), "here": C.runs_here(k)}
             for k, v in C.KINDS.items()}
    return {**data, "kinds": kinds, "file": str(store.path())}


@router.put("")
def put_settings(body: SettingsBody) -> dict:
    """Replace the settings, then forget any cached sensor reading.

    Clearing the cache matters: without it the editor would go on showing a
    reading as unavailable for up to half a minute after it was wired up, which
    reads as the setting not having worked.
    """
    saved = store.save(body.model_dump())
    from .render import clear_live_cache

    clear_live_cache()
    return {**saved, "file": str(store.path())}


class TestBody(BaseModel):
    kind: str = "lhm-web"
    # Which source of this kind is being set up, so each reading is shown
    # under the path it will actually be bound by. 0 means a new one.
    instance: int = 0
    url: str = ""
    suggest: bool = True
    # Extras that only some connectors want. Carried here rather than in a
    # free-form dict so an unknown field is rejected at the edge instead of
    # being silently dropped and leaving a connector wondering why it was
    # never given a token.
    token: str = ""
    query: str = ""
    topic: str = ""
    username: str = ""
    password: str = ""
    values: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    method: str = ""


def _probe_spec(body: TestBody):
    """Probe a spec source, trying each method in turn for `choose: try`.

    Returns the probe and the method that answered. For `choose: ask` only
    the chosen method is tried: the person said how they sign in.
    """
    from ..sensors import specs

    spec = specs.get(body.kind)
    entry = body.model_dump()
    if spec is None:
        return C.build(entry).probe(), body.method
    methods = spec.methods()
    choice = getattr(spec.auth, "choose", None)
    order = [spec.method(body.method)]
    if choice == "try" and not body.method:
        order = methods
    first = None
    for m in order:
        probe = C.build({**entry, "method": m.id}).probe()
        if probe.ok:
            return probe, m.id
        if first is None:
            first = probe
        elif len(order) > 1:
            first.detail += f" Tried {m.label or m.id} too: {probe.detail}"
    return first, order[0].id


@router.post("/test")
def test_connector(body: TestBody) -> dict:
    """Try a connector without saving it, and suggest a mapping if it works.

    The suggestion is returned with its runners-up, because a machine usually
    reports several temperatures and picking the wrong one puts a believable
    but wrong number on the panel. The person reading this page is the one who
    knows which fan is on the processor.
    """
    if not C.runs_here(body.kind):
        raise HTTPException(400, f"{body.kind} does not run on {sys.platform}.")
    missing = C.missing_requirement(body.kind)
    if missing:
        pip = C.KINDS.get(body.kind, {}).get("pip", missing)
        return {"ok": False,
                "detail": f"Needs the {pip} package, which is not installed. "
                          f"Run: pip install {pip}"}
    method = body.method
    try:
        if C.is_spec(body.kind):
            probe, method = _probe_spec(body)
        else:
            probe = C.build(body.model_dump()).probe()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    out: dict = {
        "method": method,
        "ok": probe.ok,
        "detail": probe.detail,
        "sensors": [
            {"sensor_id": s.id, "name": s.name, "kind": s.kind,
             "where": s.where, "value": s.value, "unit": s.unit}
            for s in probe.sensors
        ],
    }
    if probe.ok and body.suggest:
        # Everything the source returned, each under the path a panel would
        # bind it by. The reading keeps the name its own source gave it, under
        # the number of this source: /weather1/relative_humidity_2m. There is
        # no project-wide name for it, deliberately - three weather sources
        # would have had to fight over one, and the answer to "the weather in
        # three towns" has to be three sources on one panel.
        instance = body.instance or C.next_instance(
            body.kind, store.load().get("connectors") or [])
        out["instance"] = instance
        out["found"] = [
            {"source": s.id,
             "path": C.binding_path(body.kind, instance, s.id),
             "name": s.name, "where": s.where, "unit": s.unit,
             "value": s.value, "text": s.text}
            for s in probe.sensors
        ]
    return out


class SpecUpload(BaseModel):
    text: str = Field(max_length=512 * 1024)
    # The person has seen the addresses it contacts and wants it anyway.
    confirm: bool = False


@router.get("/specs")
def list_specs() -> dict:
    """Installed specs, the folders they come from, and any that were refused."""
    from ..sensors import specs

    return {"folders": [str(f) for f in specs.folders()],
            "specs": [{"id": k, "name": v.name, "category": v.category,
                       "file": specs.file_of(k), "hosts": specs.written_hosts(v)}
                      for k, v in sorted(specs.all_specs().items())],
            "problems": specs.problems()}


@router.post("/specs")
def install_spec(body: SpecUpload) -> dict:
    """Check a spec and, once confirmed, put it in the person's specs folder.

    Installing lists every address the spec contacts on its own, before
    anything is written: a spec is told passwords and decides where requests
    go, so what it will talk to is the thing worth reading first.
    """
    from ..paths import USER_SPECS
    from ..sensors import specs

    try:
        spec = specs.load_text(body.text, "that file")
    except specs.SpecError as e:
        raise HTTPException(400, str(e)) from e
    if spec.id in C.BUILT_IN:
        raise HTTPException(400, f"{spec.id} is the name of a built-in source")
    hosts = specs.written_hosts(spec)
    if not body.confirm:
        return {"ok": True, "installed": False, "id": spec.id, "name": spec.name,
                "hosts": hosts, "replaces": specs.get(spec.id) is not None}
    folder = USER_SPECS
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{spec.id}.yaml").write_text(body.text, encoding="utf-8")
    specs.refresh()
    return {"ok": True, "installed": True, "id": spec.id, "name": spec.name, "hosts": hosts}


@router.get("/recommend")
def recommend() -> dict:
    """Which connectors work on this machine right now, and what is installed.

    Probed rather than inferred. A program being installed says nothing about
    whether it is running or whether its shared memory is switched on, so a
    recommendation made from the installed list would suggest things that then
    fail, which is worse than suggesting nothing.
    """
    return {"options": C.recommend(), "installed": _installed_monitors()}


# Known monitors, with what to do once one is found. Listed so the page can say
# something useful about a program that is installed but not currently usable.
MONITORS = [
    {"match": "core temp", "kind": "coretemp", "label": "Core Temp",
     "note": "Start it and this works at once: nothing to configure, no port "
             "to open, and nothing needs elevating."},
    {"match": "hwinfo", "kind": "hwinfo", "label": "HWiNFO",
     "note": "Turn on Shared Memory Support in Settings, Main Settings."},
    {"match": "libre hardware", "kind": "lhm-web", "label": "LibreHardwareMonitor",
     "note": "Turn on Options, Remote web server, Run."},
    {"match": "open hardware", "kind": "lhm-web", "label": "OpenHardwareMonitor",
     "note": "Turn on Options, Remote web server, Run."},
]


def _installed_monitors() -> list[dict]:
    """Monitors this machine has, from the uninstall registry.

    Reported so the page can say "you already have this, here is what to switch
    on" rather than leaving someone to go and install something twice.
    """
    import sys

    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []

    roots = [
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    names: set[str] = set()
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, i)) as entry:
                            names.add(str(winreg.QueryValueEx(entry, "DisplayName")[0]))
                    except OSError:
                        continue
        except OSError:
            continue

    out = []
    for monitor in MONITORS:
        hit = next((n for n in names if monitor["match"] in n.lower()), None)
        if hit:
            out.append({**{k: v for k, v in monitor.items() if k != "match"},
                        "installed_as": hit})
    return out


@router.get("/monitor")
def find_monitor() -> dict:
    """Look in the usual places for an installed hardware monitor.

    Only reports what it finds; nothing is launched and nothing is downloaded.
    """
    names = ("LibreHardwareMonitor.exe", "OpenHardwareMonitor.exe")
    roots = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "USERPROFILE"):
        import os

        base = os.environ.get(var)
        if base:
            roots.append(Path(base))
    found = []
    for root in roots:
        for name in names:
            for candidate in (root / name.replace(".exe", "") / name, root / name):
                if candidate.is_file():
                    found.append(str(candidate))
    # Downloads and Desktop, because a portable copy usually lands there.
    for var in ("USERPROFILE",):
        import os

        base = os.environ.get(var)
        if not base:
            continue
        for sub in ("Downloads", "Desktop"):
            for name in names:
                c = Path(base) / sub / name.replace(".exe", "") / name
                if c.is_file():
                    found.append(str(c))
    return {"found": sorted(set(found))}
