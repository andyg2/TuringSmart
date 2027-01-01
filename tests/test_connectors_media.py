"""What is playing, tested without a player.

The Windows half is one function returning a dictionary, so everything that
decides what a panel shows is tested here from dictionaries written by hand.
The real session is asked once, on Windows, and only for not raising: whether
anything is playing on the machine running the tests is nobody's business.
"""
from __future__ import annotations

import importlib
import io
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

from app.backend.sensors.connectors import media as M

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _info(**over) -> dict:
    info = {
        "session": True, "app": "Spotify.exe", "title": "Song", "artist": "Band",
        "album": "Record", "album_artist": "", "status": "playing",
        "position": timedelta(seconds=60), "start": timedelta(0),
        "end": timedelta(seconds=200), "updated": NOW - timedelta(seconds=5),
        "thumbnail": None,
    }
    info.update(over)
    return info


def _readings(sensors) -> dict:
    return {s.id: s for s in sensors}


def test_a_playing_track_is_read():
    r = _readings(M.build_sensors(_info(), "", 0.0, NOW))
    assert r["/media/title"].text == "Song"
    assert r["/media/artist"].text == "Band"
    assert r["/media/album"].text == "Record"
    assert r["/media/app"].text == "Spotify"
    assert r["/media/status"].text == "playing" and r["/media/status"].value == 1
    assert r["/media/duration"].value == 200 and r["/media/duration"].text == "3:20"


def test_the_position_moves_on_from_when_it_was_reported():
    """Players stamp their position now and then; a bar must not sit still."""
    r = _readings(M.build_sensors(_info(), "", 0.0, NOW))
    assert r["/media/position"].value == 65
    assert r["/media/position"].text == "1:05"
    assert r["/media/progress"].value == 32.5
    assert r["/media/progress"].unit == "%"


def test_a_paused_track_does_not_move():
    r = _readings(M.build_sensors(_info(status="paused"), "", 0.0, NOW))
    assert r["/media/position"].value == 60
    assert r["/media/status"].text == "paused" and r["/media/status"].value == 0


def test_the_position_never_runs_past_the_end():
    info = _info(position=timedelta(seconds=198), updated=NOW - timedelta(seconds=30))
    r = _readings(M.build_sensors(info, "", 0.0, NOW))
    assert r["/media/position"].value == 200
    assert r["/media/progress"].value == 100


def test_a_position_never_stamped_is_not_four_centuries_in():
    info = _info(updated=datetime(1601, 1, 1, tzinfo=timezone.utc))
    assert M.position_now(info, NOW) == 60


def test_a_stream_with_no_length_has_no_progress():
    info = _info(end=timedelta(0), updated=NOW)
    r = _readings(M.build_sensors(info, "", 0.0, NOW))
    assert r["/media/duration"].value == 0
    assert r["/media/progress"].value == 0


def test_long_positions_show_hours():
    assert M.clock(3725) == "1:02:05"
    assert M.clock(59) == "0:59"
    assert M.clock(-3) == "0:00"


@pytest.mark.parametrize("raw, wanted", [
    ("Spotify.exe", "Spotify"),
    ("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "Spotify"),
    ("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic", "Media Player"),
    ("MSEdge", "Edge"),
    ("Chrome", "Chrome"),
    ("308046B0AF4A39CB", "Firefox"),
    ("C:\\Program Files\\VideoLAN\\VLC\\vlc.exe", "VLC"),
    ("someplayer.exe", "Someplayer"),
    ("", ""),
])
def test_the_player_gets_a_name_a_person_knows(raw, wanted):
    assert M.tidy_app(raw) == wanted


@pytest.mark.parametrize("state, wanted", [
    ("playing", ("playing", 1.0)), ("changing", ("playing", 1.0)),
    ("paused", ("paused", 0.0)), ("stopped", ("stopped", 0.0)),
    ("closed", ("stopped", 0.0)), ("opened", ("stopped", 0.0)),
])
def test_status_words(state, wanted):
    assert M.status_of(_info(status=state)) == wanted


def test_nothing_playing_is_a_state_not_a_fault():
    r = _readings(M.build_sensors({"session": False}, "", 0.0, NOW))
    assert r["/media/status"].text == "nothing playing"
    assert r["/media/status"].value == 0
    assert r["/media/title"].text == "" and r["/media/app"].text == ""
    assert r["/media/position"].text == "0:00"
    assert r["/media/art"].text == ""
    assert len(r) == 9


def test_the_art_reading_points_at_the_file():
    r = _readings(M.build_sensors(_info(), "C:/art/now-playing.png", 123.0, NOW))
    assert r["/media/art"].text == "C:/art/now-playing.png"
    assert r["/media/art"].value == 123.0


def _jpeg(colour) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(out, format="JPEG")
    return out.getvalue()


def test_art_is_saved_as_a_png_and_only_rewritten_when_it_changes(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(M, "_written", {})
    replaced = []
    real_replace = os.replace
    monkeypatch.setattr(M.os, "replace",
                        lambda a, b: replaced.append(b) or real_replace(a, b))

    red = _jpeg((255, 0, 0))
    path, mtime = M.save_art(red, tmp_path)
    assert path.endswith("now-playing.png") and os.path.isabs(path)
    with Image.open(path) as im:
        assert im.format == "PNG"
    assert mtime > 0

    again, again_mtime = M.save_art(red, tmp_path)
    assert (again, again_mtime) == (path, mtime)
    assert len(replaced) == 1, "the same picture was written twice"

    M.save_art(_jpeg((0, 0, 255)), tmp_path)
    assert len(replaced) == 2
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_bytes_that_are_not_a_picture_are_not_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "_written", {})
    with pytest.raises(Exception):
        M.save_art(b"not a picture", tmp_path)
    assert not (tmp_path / "now-playing.png").exists()


def test_no_art_is_an_empty_path(tmp_path):
    assert M.save_art(None, tmp_path) == ("", 0.0)


def test_off_windows_it_says_so_rather_than_raising(monkeypatch):
    monkeypatch.setattr(M.sys, "platform", "linux")
    probe = M.MediaConnector().probe()
    assert not probe.ok and "Windows" in probe.detail


def test_missing_winrt_names_the_packages(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("the packages are only asked for on Windows")
    import builtins

    real = builtins.__import__

    def refuse(name, *a, **k):
        if name.startswith("winrt"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", refuse)
    probe = M.MediaConnector().probe()
    assert not probe.ok
    assert "pip install" in probe.detail and "winrt-Windows.Media.Control" in probe.detail


def test_a_session_that_raises_is_a_detail(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows only")

    def boom(timeout):
        raise OSError("the media service is not running")

    monkeypatch.setattr(M, "read_session", boom)
    probe = M.MediaConnector().probe()
    assert not probe.ok and "media service" in probe.detail


def test_the_real_session_answers_without_raising(tmp_path):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    pytest.importorskip("winrt.windows.media.control")
    probe = M.MediaConnector(art_dir=tmp_path).probe()
    assert probe.ok, probe.detail
    assert "/media/status" in {s.id for s in probe.sensors}


def test_the_real_session_answers_inside_a_running_loop(tmp_path):
    """The editor's handlers run inside an event loop, where asyncio.run
    refuses to start another."""
    if sys.platform != "win32":
        pytest.skip("Windows only")
    pytest.importorskip("winrt.windows.media.control")
    import asyncio

    async def inside():
        return M.MediaConnector(art_dir=tmp_path).probe()

    probe = asyncio.run(inside())
    assert probe.ok, probe.detail


def test_imports_without_windows(monkeypatch):
    import ctypes

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    monkeypatch.delattr(ctypes, "windll", raising=False)
    name = "app.backend.sensors.connectors.media"
    sys.modules.pop(name, None)
    importlib.import_module(name)
