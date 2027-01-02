"""Export a panel to a standalone exe.

A build takes about 30 seconds, which is far too long to hold a request open,
so it runs on a worker thread and the editor polls. Only one build at a time:
PyInstaller shares a work directory and concurrent builds would collide.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..export.builder import build, safe_name
from ..model.panel import Panel

router = APIRouter()
from ..paths import EXAMPLES

_lock = threading.Lock()
_job: dict = {"state": "idle"}


class ExportRequest(BaseModel):
    panel: Panel
    name: str = "Panel"
    console: bool = False
    # Passwords and tokens go in locked to this Windows account unless this is
    # set, which makes them readable to anyone who has a copy of the exe.
    readable_credentials: bool = False


def _run(panel: Panel, name: str, console: bool, readable: bool = False) -> None:
    started = time.monotonic()
    try:
        result = build(panel, name, source_dir=EXAMPLES, console=console,
                       readable_credentials=readable)
        _job.update(state="done", exe=str(result.exe), size=result.size,
                    seconds=result.seconds, fonts=result.fonts,
                    images=result.images, external=result.external,
                    credentials=result.credentials, error=None)
    except Exception as e:
        _job.update(state="failed", error=str(e),
                    seconds=round(time.monotonic() - started, 1))


@router.post("/api/export")
def start_export(req: ExportRequest) -> dict:
    with _lock:
        if _job.get("state") == "running":
            raise HTTPException(409, "a build is already running")
        _job.clear()
        _job.update(state="running", name=safe_name(req.name), started=time.time())
    threading.Thread(target=_run, args=(req.panel, req.name, req.console,
                                        req.readable_credentials),
                     daemon=True, name="export").start()
    return {"state": "running", "name": _job["name"]}


@router.get("/api/export")
def export_status() -> dict:
    job = dict(_job)
    if job.get("state") == "running":
        job["elapsed"] = round(time.time() - job["started"], 1)
    return job
