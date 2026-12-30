"""Settings endpoints: connectors to hardware monitors and other sources.

Kept behind a test-before-save flow. A connector that cannot be reached is the
normal state while someone is setting one up, so the page has to be able to say
what went wrong without saving a broken configuration first.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import settings as store
from ..sensors import connectors as C

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ConnectorSpec(BaseModel):
    kind: str = "lhm-web"
    url: str = ""
    enabled: bool = True
    mapping: dict = Field(default_factory=dict)


class SettingsBody(BaseModel):
    connectors: list[ConnectorSpec] = Field(default_factory=list)
    monitor_path: str = ""


@router.get("")
def get_settings() -> dict:
    """Current settings, plus what kinds of connector exist."""
    data = store.load()
    return {**data, "kinds": C.KINDS, "targets": sorted(C.TARGETS),
            "file": str(store.path())}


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
    url: str = ""
    suggest: bool = True


@router.post("/test")
def test_connector(body: TestBody) -> dict:
    """Try a connector without saving it, and suggest a mapping if it works.

    The suggestion is returned with its runners-up, because a machine usually
    reports several temperatures and picking the wrong one puts a believable
    but wrong number on the panel. The person reading this page is the one who
    knows which fan is on the processor.
    """
    try:
        connector = C.build(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    probe = connector.probe()
    out: dict = {
        "ok": probe.ok,
        "detail": probe.detail,
        "sensors": [
            {"sensor_id": s.id, "name": s.name, "kind": s.kind,
             "where": s.where, "value": s.value, "unit": s.unit}
            for s in probe.sensors
        ],
    }
    if probe.ok and body.suggest:
        out["suggested"] = C.auto_map(probe.sensors)
    return out


@router.get("/elevation")
def elevation() -> dict:
    """Whether an elevated build would help, answered rather than explained.

    This used to be a paragraph asking the reader to reason about integrity
    levels, which is work the program can do: we already probe the connector,
    so we already know whether it reads fine unelevated, was refused, or is
    simply not there. Only the refusal case can be fixed by elevating.
    """
    data = store.load()
    entries = [c for c in (data.get("connectors") or []) if c.get("enabled", True)]

    if not entries:
        return {"verdict": "no",
                "headline": "You do not need this.",
                "detail": "No hardware monitor is connected, and elevation cannot "
                          "read sensors by itself: that needs a driver this app does "
                          "not ship. Connect a monitor in Settings instead."}

    refused, failed, working = [], [], []
    for entry in entries:
        label = C.KINDS.get(entry.get("kind"), {}).get("label", entry.get("kind"))
        try:
            probe = C.build(entry, timeout=C.SWEEP_TIMEOUT).probe()
        except Exception as e:
            failed.append((label, f"{type(e).__name__}: {e}"))
            continue
        if probe.ok:
            working.append(label)
        elif probe.permission:
            refused.append((label, probe.detail))
        else:
            failed.append((label, probe.detail))

    if refused:
        names = ", ".join(label for label, _ in refused)
        return {"verdict": "maybe",
                "headline": f"This may help: {names} refused access.",
                "detail": refused[0][1] + " An elevated build would match it. "
                          "Running the monitor unelevated instead would also work, "
                          "and costs nothing at launch."}
    if working and not failed:
        return {"verdict": "no",
                "headline": f"You do not need this. {', '.join(working)} "
                            f"reads fine without it.",
                "detail": "It was just read from this unelevated process, so "
                          "elevating the built app would change nothing and would "
                          "cost a prompt on every launch."}
    if failed:
        return {"verdict": "no-help",
                "headline": "This will not help.",
                "detail": failed[0][1] + " That is not a permissions problem, so "
                          "elevating would not change it."}
    return {"verdict": "no", "headline": "You do not need this.", "detail": ""}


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
