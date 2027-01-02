"""TuringSmart editor backend.

  uvicorn app.backend.main:app --reload --port 8765
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import editor, export, render, library, settings_api

from .paths import FRONTEND, home_id
from .version import VERSION

@asynccontextmanager
async def _lifespan(_app):
    """Settings saved before secrets were protected are locked at start-up,
    rather than staying readable until someone happens to press Save."""
    from . import settings as store

    try:
        store.protect_plain()
    except Exception:
        pass        # never a reason for the editor not to start
    yield


app = FastAPI(
    lifespan=_lifespan,
    title="TuringSmart",
    description="Visual editor for Turing Smart Screen panels.",
    version=VERSION,
)

# The editor is served from the same origin in production; permissive during
# development so a Vite dev server on another port can talk to it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Names this server answers to. A page on another site can point its own
# domain at 127.0.0.1 (DNS rebinding) and then counts as same-origin, but its
# requests still carry its own domain as the Host, so they are refused here.
# "testserver" is the name the test client uses.
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}
ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}
MAX_BODY = 48 * 1024 * 1024     # above the 40 MB picture upload limit


@app.middleware("http")
async def _only_this_machine(request, call_next):
    """Refuse requests that did not come from the editor or an exported app.

    Host: see ALLOWED_HOSTS. Origin: a browser names the page that sent a
    request, so a change sent by any other site is refused; the exported app
    and the test client send no Origin and are unaffected. Size: refused from
    the declared length, before the body is read.
    """
    from fastapi.responses import JSONResponse

    host = (request.headers.get("host") or "").rsplit(":", 1)[0].lower()
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "this server only answers to 127.0.0.1"}, status_code=421)
    origin = request.headers.get("origin")
    if origin and request.method not in ("GET", "HEAD", "OPTIONS"):
        own = {f"http://{request.headers.get('host')}"} | ALLOWED_ORIGINS
        if origin not in own:
            return JSONResponse({"detail": "changes are only accepted from the editor itself"},
                                status_code=403)
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY:
        return JSONResponse({"detail": "request too large"}, status_code=413)
    return await call_next(request)


app.include_router(render.router)
app.include_router(editor.router)
app.include_router(export.router)
app.include_router(library.router)
app.include_router(settings_api.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "turingsmart", "version": app.version,
            "home": home_id()}


@app.middleware("http")
async def _always_revalidate(request, call_next):
    """The editor's files are checked with the server on every load.

    With no cache header a browser guesses how long a file stays fresh, from
    how old it is, and an old module can be reused for hours after it changed.
    Modules are loaded separately, so one new file and one stale one ran
    together: the format box's new handlers called into an old properties
    panel that never passed them the live update. "no-cache" still lets the
    browser keep a copy; it only has to ask first, and an unchanged file comes
    back as a short 304.
    """
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith(("/js/", "/css/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


# The editor is plain ES modules with no build step, served from the same origin
# as the API: start uvicorn, open the page, done.
app.mount("/js", StaticFiles(directory=FRONTEND / "js"), name="js")
app.mount("/css", StaticFiles(directory=FRONTEND / "css"), name="css")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")
