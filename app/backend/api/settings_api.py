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
