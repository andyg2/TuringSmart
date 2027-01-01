"""A picture fetched from an address: a webcam snapshot, a weather radar tile.

The reading is a file, not a number. Each look downloads the picture, makes
sure it really is one by decoding it, and keeps it as a PNG on this machine;
the panel's image layer then binds to the file's path, which is the reading's
text. The value is the file's modification time, so anything that caches by
path and time sees a new picture as new.

The file is only rewritten when the pixels actually changed. A snapshot that
has not moved since the last look would otherwise be written again, and the
compositor's image cache and the panel's frame diffing would redo their work
for a picture that is identical.

A download that fails after one that worked keeps showing the last picture,
and says so. A camera that drops off the network for a minute should not
blank the panel.
"""
from __future__ import annotations

import hashlib
import io
import os
import time
import urllib.error
import urllib.request
import warnings
from dataclasses import dataclass, field
from pathlib import Path

from .base import Probe, Sensor, open_url

TIMEOUT = 8.0
# Far bigger than the panel, which is 320 by 480. Anything larger is either a
# mistake in the address or a picture built to exhaust memory when decoded.
MAX_SIDE = 4096


def _default_cache_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "TuringSmart" / "pictures"


class _NotAPicture(Exception):
    pass


@dataclass
class PictureConnector:
    """One picture, fetched again on every look. `base` is its http(s) address."""

    base: str = ""
    cache_dir: Path = field(default_factory=_default_cache_dir)
    timeout: float = TIMEOUT
    # Kept between looks, which is what lets an unchanged picture go unwritten.
    _hash: str = field(default="", repr=False)
    _changed_at: float = field(default=0.0, repr=False)
    _size: tuple[int, int] = field(default=(0, 0), repr=False)

    def _path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode()).hexdigest()[:12]
        return Path(self.cache_dir) / f"picture-{digest}.png"

    @staticmethod
    def _decode(body: bytes):
        """The picture as Pillow sees it, or a plain reason it is not one."""
        from PIL import Image

        with warnings.catch_warnings():
            # Pillow only warns at its first bomb threshold; here that is a refusal.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                im = Image.open(io.BytesIO(body))
                # The size is in the header, so this is checked before a single
                # pixel is decoded.
                w, h = im.size
                if w > MAX_SIDE or h > MAX_SIDE:
                    raise _NotAPicture(f"the picture is {w} by {h}, larger than the "
                                       f"{MAX_SIDE} by {MAX_SIDE} allowed")
                im.load()
            except _NotAPicture:
                raise
            except (Image.DecompressionBombError, Image.DecompressionBombWarning):
                raise _NotAPicture("the picture is far too large to open") from None
            except Exception:
                raise _NotAPicture("what came back is not a picture") from None
        has_alpha = "A" in im.getbands() or "transparency" in im.info
        return im.convert("RGBA" if has_alpha else "RGB")

    @staticmethod
    def _pixels_hash(im) -> str:
        h = hashlib.sha256(f"{im.mode}{im.size}".encode())
        h.update(im.tobytes())
        return h.hexdigest()

    def _remember_file(self, path: Path) -> None:
        """Pick up a picture an earlier run left, so it is not rewritten needlessly."""
        if self._hash or not path.exists():
            return
        try:
            from PIL import Image

            with Image.open(path) as old:
                old.load()
                im = old.convert(old.mode if old.mode in ("RGB", "RGBA") else "RGBA")
            self._hash = self._pixels_hash(im)
            self._size = im.size
            self._changed_at = path.stat().st_mtime
        except Exception:
            pass        # unreadable, so it will simply be replaced

    def _write(self, path: Path, im) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the real file and swapped in, so the compositor never
        # opens a PNG that is half written.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        im.save(tmp, format="PNG")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Windows will not replace a file that is open at that instant,
                # and the compositor may be reading it.
                time.sleep(0.05 * (attempt + 1))
        tmp.unlink(missing_ok=True)
        raise OSError(f"could not replace {path}")

    def probe(self) -> Probe:
        url = (self.base or "").strip()
        if not url:
            return Probe(detail="Give the address of a picture, for example a "
                                "webcam's snapshot.jpg or a weather radar image.")
        if not url.lower().startswith(("http://", "https://")):
            return Probe(detail="The address has to start with http:// or https://.")
        path = self._path(url)
        self._remember_file(path)

        req = urllib.request.Request(url, headers={"User-Agent": "TuringSmart",
                                                   "Accept": "image/*"})
        problem = ""
        try:
            with open_url(req, timeout=self.timeout) as r:
                body = r.read()
            im = self._decode(body)
            digest = self._pixels_hash(im)
            if digest != self._hash or not path.exists():
                self._write(path, im)
                self._hash = digest
                self._changed_at = time.time()
            self._size = im.size
        except urllib.error.HTTPError as e:
            problem = f"the address answered {e.code}"
        except _NotAPicture as e:
            problem = str(e)
        except Exception as e:
            problem = f"could not fetch it: {e}"

        if problem and not (self._hash and path.exists()):
            return Probe(detail=f"No picture: {problem}. Check the address opens "
                                f"a picture in a browser.")

        try:
            mtime = path.stat().st_mtime
        except OSError as e:
            return Probe(detail=f"The picture could not be kept on this machine: {e}")
        age = max(0.0, (time.time() - (self._changed_at or mtime)) / 60.0)
        w, h = self._size
        sensors = [
            Sensor(id="/picture/image", name="Picture", kind="Image", value=mtime,
                   where="picture", text=str(path.resolve())),
            Sensor(id="/picture/width", name="Width", kind="Size", value=float(w),
                   unit=" px", where="picture"),
            Sensor(id="/picture/height", name="Height", kind="Size", value=float(h),
                   unit=" px", where="picture"),
            Sensor(id="/picture/age_minutes", name="Minutes since it changed",
                   kind="Age", value=round(age, 1), unit=" min", where="picture"),
        ]
        if problem:
            detail = f"Showing the last picture it fetched, because {problem}."
        else:
            detail = f"A {w} by {h} picture, kept on this machine as a PNG."
        return Probe(ok=True, sensors=sensors, detail=detail)
