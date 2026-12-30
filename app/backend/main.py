"""TuringSmart editor backend.

  uvicorn app.backend.main:app --reload --port 8765
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import editor, export, render, library, settings_api

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(
    title="TuringSmart",
    description="Visual editor for Turing Smart Screen panels.",
    version="0.1.0",
)

# The editor is served from the same origin in production; permissive during
# development so a Vite dev server on another port can talk to it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(render.router)
app.include_router(editor.router)
app.include_router(export.router)
app.include_router(library.router)
app.include_router(settings_api.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "turingsmart", "version": app.version}


# The editor is plain ES modules with no build step, served from the same origin
# as the API: start uvicorn, open the page, done.
app.mount("/js", StaticFiles(directory=FRONTEND / "js"), name="js")
app.mount("/css", StaticFiles(directory=FRONTEND / "css"), name="css")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")
