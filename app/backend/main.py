"""TuringSmart editor backend.

  uvicorn app.backend.main:app --reload --port 8765
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import render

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


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "turingsmart", "version": app.version}
