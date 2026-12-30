"""The image library: pictures imported through the editor.

Panels reference these as `library/<name>`, so a panel and this folder are all
you need to move a design to another machine.

Everything is confined to that one folder, in two independent ways: an incoming
name is reduced to a bare filename, and every path is re-checked against the
library root before it is opened. Either alone would do; both means a mistake in
one does not become a way out of the folder.
"""
from __future__ import annotations

import io
import re
import unicodedata
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from PIL import Image, UnidentifiedImageError

router = APIRouter(prefix="/api/library", tags=["library"])

ROOT = Path(__file__).resolve().parents[3]
LIBRARY = ROOT / "library"
PICTURE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
MAX_BYTES = 40 * 1024 * 1024
THUMB = 160

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(raw: str) -> str:
    """Reduce an incoming name to a bare filename inside the library.

    Any directory part is dropped rather than refused, because browsers have
    historically sent full paths and a photo called `../holiday.jpg` is far more
    likely to be clumsy than hostile. What is refused is a name with nothing
    usable left, or one that is not a picture.
    """
    stem = Path(raw.replace("\\", "/")).name
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    stem = _SAFE.sub("-", stem).strip("-._")
    if not stem or stem.startswith("."):
        raise HTTPException(422, f"cannot use {raw!r} as a file name")
    if Path(stem).suffix.lower() not in PICTURE_TYPES:
        raise HTTPException(422, f"{Path(raw).suffix or 'that'} is not an image type")
    return stem


def _unique(name: str) -> Path:
    """Never overwrite: a second kitten.jpg becomes kitten-2.jpg."""
    target = LIBRARY / name
    if not target.exists():
        return target
    stem, suffix = Path(name).stem, Path(name).suffix
    for n in range(2, 1000):
        candidate = LIBRARY / f"{stem}-{n}{suffix}"
        if not candidate.exists():
            return candidate
    raise HTTPException(409, "too many files with that name")


def _resolve(name: str) -> Path:
    path = (LIBRARY / safe_name(name)).resolve()
    if not path.is_relative_to(LIBRARY.resolve()):
        raise HTTPException(400, "outside the library")
    if not path.exists():
        raise HTTPException(404, f"{name} is not in the library")
    return path


def _entry(path: Path) -> dict:
    out = {"name": path.name, "source": f"library/{path.name}",
           "bytes": path.stat().st_size, "width": None, "height": None}
    try:
        with Image.open(path) as im:
            out["width"], out["height"] = im.width, im.height
    except (OSError, UnidentifiedImageError):
        out["broken"] = True
    return out


@router.get("")
def listing() -> dict:
    LIBRARY.mkdir(exist_ok=True)
    files = sorted((p for p in LIBRARY.iterdir()
                    if p.is_file() and p.suffix.lower() in PICTURE_TYPES),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return {"images": [_entry(p) for p in files]}


@router.post("")
async def upload(file: UploadFile = File(...)) -> dict:
    LIBRARY.mkdir(exist_ok=True)
    name = safe_name(file.filename or "image.png")
    body = await file.read()
    if len(body) > MAX_BYTES:
        raise HTTPException(413, f"{len(body) // 1024 // 1024} MB is over the "
                                 f"{MAX_BYTES // 1024 // 1024} MB limit")
    try:
        with Image.open(io.BytesIO(body)) as probe:
            # A small file can declare an enormous picture, which then takes
            # gigabytes to thumbnail. 64 megapixels is a large camera photo.
            if probe.width * probe.height > 64_000_000:
                raise ValueError("too many pixels")
            probe.verify()
    except Exception:
        raise HTTPException(422, f"{name} is not an image this can read") from None
    target = _unique(name)
    target.write_bytes(body)
    return _entry(target)


@router.get("/{name}/thumb")
def thumb(name: str) -> Response:
    path = _resolve(name)
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((THUMB, THUMB), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=80)
    return Response(buf.getvalue(), media_type="image/webp",
                    headers={"Cache-Control": "max-age=60"})


@router.get("/{name}/full")
def full(name: str) -> Response:
    path = _resolve(name)
    kinds = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}
    return Response(path.read_bytes(),
                    media_type=kinds.get(path.suffix.lower(), "application/octet-stream"))


@router.delete("/{name}")
def remove(name: str) -> dict:
    path = _resolve(name)
    path.unlink()
    return {"removed": path.name}
