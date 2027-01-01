"""What is playing on this PC, from the Windows media session.

Spotify, a browser tab, Windows Media Player and most other players tell
Windows what they are playing, so the volume flyout and the lock screen can
show it. This reads the same thing. It needs no key, no account and no
elevation, and it works whichever player is in use, which no per-player
connector could.

Silence is a normal state, not a fault: with nothing playing the probe still
succeeds, with "nothing playing" as the status and empty titles, so a panel
showing the current song goes quiet rather than marking itself broken.

The Windows API is asynchronous and lives behind the winrt packages. That part
is kept to one function returning a plain dictionary, so everything that
decides what a panel shows can be tested without Windows or a player.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import Probe, Sensor

TIMEOUT = 3.0
MAX_ART = 8 * 1024 * 1024
ART_NAME = "now-playing.png"
PIP = ("winrt-runtime winrt-Windows.Media.Control winrt-Windows.Storage.Streams "
       "winrt-Windows.Foundation winrt-Windows.Foundation.Collections")

# GlobalSystemMediaTransportControlsSessionPlaybackStatus, by number, so the
# pure half of this module does not need winrt to know what 4 means.
PLAYBACK = {0: "closed", 1: "opened", 2: "changing", 3: "stopped",
            4: "playing", 5: "paused"}

# The ids players register under are not names a person would recognise:
# Windows Media Player is "Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic"
# and Firefox registers under a hash of its install path.
APP_NAMES = {
    "spotify": "Spotify", "spotifymusic": "Spotify", "chrome": "Chrome", "msedge": "Edge",
    "firefox": "Firefox", "308046b0af4a39cb": "Firefox",
    "zunemusic": "Media Player", "zunevideo": "Films & TV",
    "vlc": "VLC", "brave": "Brave", "opera": "Opera", "itunes": "iTunes",
    "applemusic": "Apple Music", "foobar2000": "foobar2000", "musicbee": "MusicBee",
    "tidal": "TIDAL", "deezer": "Deezer", "amazonmusic": "Amazon Music",
}


def default_art_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) if local else Path.home() / "AppData" / "Local"
    return root / "TuringSmart" / "media"


# ----------------------------------------------------------- pure functions

def tidy_app(app_id: str) -> str:
    """ "Spotify.exe" -> "Spotify", and the same for the less friendly ids."""
    raw = (app_id or "").strip()
    if not raw:
        return ""
    raw = raw.replace("/", "\\").rsplit("\\", 1)[-1]
    raw = raw.split("!", 1)[0]
    if raw.lower().endswith(".exe"):
        raw = raw[:-4]
    # A Store app's id is Publisher.Name_publisherhash.
    if "_" in raw and "." in raw:
        raw = raw.rsplit("_", 1)[0]
    if "." in raw:
        raw = raw.rsplit(".", 1)[-1]
    known = APP_NAMES.get(raw.lower())
    if known:
        return known
    return raw[:1].upper() + raw[1:] if raw else ""


def clock(seconds: float) -> str:
    """m:ss, or h:mm:ss for anything an hour or longer."""
    total = max(0, int(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _seconds(value: object) -> float:
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def position_now(info: dict, now: datetime) -> float:
    """Where in the track playback is now, not when the player last said.

    Players report their position only now and then, stamped with when. So
    while playing, the time since that stamp is added, or a panel's progress
    bar would sit still for ten seconds and then jump.
    """
    start = _seconds(info.get("start"))
    end = _seconds(info.get("end"))
    position = _seconds(info.get("position")) - start
    duration = max(0.0, end - start)
    updated = info.get("updated")
    if info.get("status") == "playing" and isinstance(updated, datetime):
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        elapsed = (now - updated).total_seconds()
        # A player that never stamped its position reports a date in 1601.
        # Adding four centuries is not a position, so only a plausible gap is.
        if 0 <= elapsed < 86400:
            position += elapsed
    position = max(0.0, position)
    if duration > 0:
        position = min(position, duration)
    return position


def status_of(info: dict) -> tuple[str, float]:
    if not info.get("session"):
        return "nothing playing", 0.0
    state = info.get("status") or ""
    # "changing" is the moment between tracks; calling it stopped would make a
    # panel flicker on every skip.
    if state in ("playing", "changing"):
        return "playing", 1.0
    if state == "paused":
        return "paused", 0.0
    return "stopped", 0.0


def build_sensors(info: dict, art_path: str, art_mtime: float,
                  now: datetime) -> list[Sensor]:
    """The readings for one look at the media session. No Windows needed."""
    status, playing = status_of(info)
    has = bool(info.get("session"))
    position = position_now(info, now) if has else 0.0
    duration = max(0.0, _seconds(info.get("end")) - _seconds(info.get("start"))) if has else 0.0
    progress = round(100.0 * position / duration, 1) if duration > 0 else 0.0
    app = tidy_app(info.get("app", "")) if has else ""
    where = app or "media"

    def text(key: str, name: str, value: str) -> Sensor:
        return Sensor(id=f"/media/{key}", name=name, kind="Text", value=0.0,
                      where=where, text=value)

    album = (info.get("album") or "") if has else ""
    artist = (info.get("artist") or info.get("album_artist") or "") if has else ""
    return [
        text("title", "Title", (info.get("title") or "") if has else ""),
        text("artist", "Artist", artist),
        text("album", "Album", album),
        text("app", "Player", app),
        Sensor(id="/media/status", name="Status", kind="Status", value=playing,
               where=where, text=status),
        Sensor(id="/media/position", name="Position", kind="Time",
               value=round(position, 1), unit=" s", where=where, text=clock(position)),
        Sensor(id="/media/duration", name="Duration", kind="Time",
               value=round(duration, 1), unit=" s", where=where, text=clock(duration)),
        Sensor(id="/media/progress", name="Progress", kind="Load",
               value=progress, unit="%", where=where),
        # The value is the file's time, so a panel binding it changes exactly
        # when the picture does.
        Sensor(id="/media/art", name="Album art", kind="Image", value=art_mtime,
               where=where, text=art_path),
    ]


# Last art written, per file, by the hash of the bytes the player handed over.
# Rewriting an identical picture every probe would change its mtime and throw
# away the compositor's cached copy for nothing.
_written: dict[str, str] = {}


def save_art(data: bytes | None, art_dir: Path) -> tuple[str, float]:
    """Keep the cover as a PNG and say where, or ("", 0) when there is none.

    Written to a temporary name and moved into place, so a panel reading the
    file never sees half a picture.
    """
    if not data:
        return "", 0.0
    target = Path(art_dir) / ART_NAME
    digest = hashlib.sha256(data).hexdigest()
    key = str(target)
    if _written.get(key) == digest and target.exists():
        return str(target.resolve()), target.stat().st_mtime

    from PIL import Image

    # A player can hand over anything as a thumbnail. Pillow opening it is the
    # check that it is a picture at all, before it goes anywhere near a panel.
    with Image.open(io.BytesIO(data)) as probe_image:
        probe_image.verify()
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{ART_NAME}.{os.getpid()}.tmp")
        image.save(temporary, format="PNG")
    os.replace(temporary, target)
    _written[key] = digest
    return str(target.resolve()), target.stat().st_mtime


# --------------------------------------------------------- the Windows half

async def _session_info(timeout: float) -> dict:
    """One look at the current media session, as a plain dictionary."""
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager,
    )

    manager = await asyncio.wait_for(Manager.request_async(), timeout)
    session = manager.get_current_session()
    if session is None:
        return {"session": False}

    props = await asyncio.wait_for(session.try_get_media_properties_async(), timeout)
    playback = session.get_playback_info()
    timeline = session.get_timeline_properties()
    status = int(playback.playback_status) if playback is not None else -1
    info = {
        "session": True,
        "app": session.source_app_user_model_id or "",
        "title": getattr(props, "title", "") or "",
        "artist": getattr(props, "artist", "") or "",
        "album": getattr(props, "album_title", "") or "",
        "album_artist": getattr(props, "album_artist", "") or "",
        "status": PLAYBACK.get(status, "stopped"),
        "position": timeline.position if timeline else timedelta(0),
        "start": timeline.start_time if timeline else timedelta(0),
        "end": timeline.end_time if timeline else timedelta(0),
        "updated": timeline.last_updated_time if timeline else None,
        "thumbnail": None,
    }
    thumbnail = getattr(props, "thumbnail", None)
    if thumbnail is not None:
        try:
            info["thumbnail"] = await asyncio.wait_for(_read_thumbnail(thumbnail), timeout)
        except Exception:
            # No cover is a lesser loss than no title; the rest still stands.
            info["thumbnail"] = None
    return info


async def _read_thumbnail(reference) -> bytes | None:
    from winrt.windows.storage.streams import DataReader

    stream = await reference.open_read_async()
    try:
        size = int(stream.size)
        if size <= 0 or size > MAX_ART:
            return None
        reader = DataReader(stream.get_input_stream_at(0))
        loaded = await reader.load_async(size)
        # pywinrt has offered both over its versions: read_buffer hands back a
        # buffer that supports the buffer protocol, read_bytes fills one.
        if hasattr(reader, "read_buffer"):
            data = bytes(memoryview(reader.read_buffer(loaded)))
        else:
            out = bytearray(loaded)
            reader.read_bytes(out)
            data = bytes(out)
        reader.close()
        return data
    finally:
        stream.close()


def read_session(timeout: float = TIMEOUT) -> dict:
    """Run the asynchronous look to completion, leaving no event loop behind.

    asyncio.run cannot be called from a thread that already has a loop running,
    which is the case inside the editor's request handlers, so there the look
    runs in a short-lived thread of its own.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_session_info(timeout))

    box: dict = {}

    def worker() -> None:
        try:
            box["info"] = asyncio.run(_session_info(timeout))
        except BaseException as e:
            box["error"] = e

    thread = threading.Thread(target=worker, name="media-session", daemon=True)
    thread.start()
    thread.join(timeout * 3 + 1)
    if "error" in box:
        raise box["error"]
    if "info" not in box:
        raise TimeoutError("Windows did not answer in time")
    return box["info"]


@dataclass
class MediaConnector:
    """The song, video or podcast this PC is playing, whichever app plays it."""

    art_dir: Path = field(default_factory=default_art_dir)
    timeout: float = TIMEOUT

    def probe(self) -> Probe:
        if sys.platform != "win32":
            return Probe(detail="This reads the Windows media session, so it "
                                "only works on Windows.")
        try:
            import winrt.windows.media.control  # noqa: F401
            import winrt.windows.storage.streams  # noqa: F401
        except ImportError:
            return Probe(detail=f"Needs the winrt packages, which are not "
                                f"installed. Run: pip install {PIP}")
        try:
            info = read_session(self.timeout)
        except Exception as e:
            return Probe(detail=f"Could not ask Windows what is playing: {e}")

        art_path, art_mtime = "", 0.0
        try:
            art_path, art_mtime = save_art(info.get("thumbnail"), Path(self.art_dir))
        except Exception:
            # A cover that will not decode or save costs the picture only.
            art_path, art_mtime = "", 0.0

        try:
            sensors = build_sensors(info, art_path, art_mtime, datetime.now(timezone.utc))
        except Exception as e:
            return Probe(detail=f"Windows answered in a way this did not expect: {e}")
        if not info.get("session"):
            return Probe(ok=True, sensors=sensors,
                         detail="Nothing is playing right now. That is fine: "
                                "the readings fill in when something starts.")
        status = sensors[4].text
        title = info.get("title") or "untitled"
        app = tidy_app(info.get("app", "")) or "a player"
        return Probe(ok=True, sensors=sensors,
                     detail=f"{status.capitalize()} in {app}: {title}.")
