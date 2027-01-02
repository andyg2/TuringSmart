"""Passwords and tokens: locked to the person and the PC, asked for once
elsewhere, readable in an exported app only when that was chosen (issue #6)."""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

from runtime import bundle

ROOT = Path(__file__).resolve().parents[1]
SECRET = "hunter2-very-secret-token"

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows data protection")


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("TURINGSMART_ASKED", str(tmp_path / "asked.json"))
    from app.backend import settings

    return settings


def _source(**extra) -> dict:
    return {"kind": "hass", "url": "http://ha.local:8123", "enabled": True, "instance": 1,
            "token": SECRET, "mapping": {"/hass1/sensor.door": "sensor.door"}, **extra}


def _panel():
    from app.backend.model.panel import Panel

    return Panel.model_validate({"canvas": {"size": '3.5"'}, "layers": [
        {"type": "text", "id": "t", "at": {"x": 0, "y": 0}, "bind": "/hass1/sensor.door"}]})


def _foreign(value: str = SECRET) -> str:
    """A secret locked by someone else: well formed, and not ours to open."""
    from app.backend import vault

    return vault.PREFIX + "AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAAnotOurs" + "A" * 40


# ------------------------------------------------------------------ the vault

@windows
def test_a_secret_round_trips_and_is_not_readable_while_locked():
    from app.backend import vault

    locked = vault.protect(SECRET)
    assert vault.is_protected(locked) and SECRET not in locked
    assert vault.unprotect(locked) == SECRET
    assert vault.protect(locked) == locked, "never locked twice"


def test_a_plain_value_is_used_as_it_stands():
    """From before secrets were locked, or from a file the person wrote."""
    from app.backend import vault

    assert vault.unprotect("plain") == "plain" and vault.protect("") == ""


def test_a_secret_locked_by_someone_else_is_none_not_blank():
    """None means ask for it. An empty string would sign in with a blank password."""
    from app.backend import vault

    assert vault.unprotect(_foreign()) is None


# ------------------------------------------------------------------ the editor's file

@windows
def test_the_settings_file_never_holds_a_secret_in_plain_text(store):
    store.save({"connectors": [_source(password="p4ss-word")]})
    on_disk = Path(store.path()).read_text(encoding="utf-8")
    assert SECRET not in on_disk and "p4ss-word" not in on_disk
    loaded = store.load()["connectors"][0]
    assert loaded["token"] == SECRET and loaded["password"] == "p4ss-word"


@windows
def test_plain_secrets_from_before_are_locked_when_the_editor_starts(store):
    Path(store.path()).write_text(json.dumps({"connectors": [_source()]}), encoding="utf-8")
    assert store.protect_plain() is True
    assert SECRET not in Path(store.path()).read_text(encoding="utf-8")
    assert store.load()["connectors"][0]["token"] == SECRET
    assert store.protect_plain() is False, "nothing left to lock"


def test_a_secret_nobody_here_can_unlock_is_named_not_blanked(store):
    foreign = _foreign()
    Path(store.path()).write_text(json.dumps({"connectors": [_source(token=foreign)]}),
                                  encoding="utf-8")
    entry = store.load()["connectors"][0]
    assert entry["token"] == "" and entry["locked"] == ["token"]
    # Saving again must not replace it with nothing: its owner can still open it.
    store.save(store.load())
    assert json.loads(Path(store.path()).read_text(encoding="utf-8"))["connectors"][0]["token"] == foreign


@windows
def test_an_answer_given_here_is_used_for_a_locked_secret(store):
    Path(store.path()).write_text(json.dumps({"connectors": [_source(token=_foreign())]}),
                                  encoding="utf-8")
    store.asked_put(store.load()["connectors"][0], "token", "typed-in-here")
    entry = store.load()["connectors"][0]
    assert entry["token"] == "typed-in-here" and "locked" not in entry
    assert "typed-in-here" not in Path(store.asked_path()).read_text(encoding="utf-8")


# ------------------------------------------------------------------ building

@windows
def test_a_build_locks_secrets_by_default(store, tmp_path):
    from app.backend.export import builder as B

    store.save({"connectors": [_source()]})
    target = tmp_path / "staged.json"
    assert B._stage_settings(target, _panel()) == "locked"
    text = target.read_text(encoding="utf-8")
    assert SECRET not in text
    from app.backend import vault
    assert vault.unprotect(json.loads(text)["connectors"][0]["token"]) == SECRET


def test_a_build_includes_them_readable_only_when_asked(store, tmp_path):
    from app.backend.export import builder as B

    store.save({"connectors": [_source()]})
    target = tmp_path / "staged.json"
    assert B._stage_settings(target, _panel(), readable_credentials=True) == "readable"
    assert SECRET in target.read_text(encoding="utf-8")


def test_a_build_without_secrets_says_so(store, tmp_path):
    from app.backend.export import builder as B

    store.save({"connectors": [_source(token="")]})
    assert B._stage_settings(tmp_path / "staged.json", _panel()) == "none"


@windows
def test_a_built_exe_contains_no_readable_secret_by_default(store, tmp_path, monkeypatch):
    """The promise of #6, checked on the finished exe rather than on staging."""
    from app.backend.export import builder

    monkeypatch.setattr(builder, "DIST", tmp_path / "out")
    store.save({"connectors": [_source(password="p4ss-word")]})
    player = tmp_path / "TuringSmartPlayer.exe"
    player.write_bytes(b"MZ" + b"\0" * 4096)

    locked = builder.build_from_player(_panel(), "Mine", source_dir=ROOT / "examples", player=player)
    assert locked.credentials == "locked"
    raw = locked.exe.read_bytes()
    payload = zipfile.ZipFile(io.BytesIO(bundle.read_payload(locked.exe)))
    inside = b"".join(payload.read(n) for n in payload.namelist())
    for secret in (SECRET, "p4ss-word"):
        assert secret.encode() not in raw and secret.encode() not in inside

    readable = builder.build_from_player(_panel(), "Open", source_dir=ROOT / "examples",
                                         player=player, readable_credentials=True)
    payload = zipfile.ZipFile(io.BytesIO(bundle.read_payload(readable.exe)))
    assert SECRET.encode() in payload.read("settings.json")


# ------------------------------------------------------------------ the exported app

def test_an_app_asks_once_for_a_secret_it_cannot_unlock(store):
    from runtime import credentials

    Path(store.path()).write_text(json.dumps({"connectors": [_source(token=_foreign())]}),
                                  encoding="utf-8")
    asked = []

    def prompt(title, message, username):
        asked.append((title, message))
        return "typed-in-here"

    assert credentials.ensure(prompt) == 1
    assert "Home Assistant" in asked[0][0] and "saved by someone else" in asked[0][1]
    assert store.load()["connectors"][0]["token"] == "typed-in-here"
    assert credentials.ensure(prompt) == 0 and len(asked) == 1, "asked once, not every start"


def test_an_app_asks_nothing_when_every_secret_unlocks(store):
    from runtime import credentials

    store.save({"connectors": [_source()]})
    assert credentials.ensure(lambda *a: pytest.fail("must not ask")) == 0


def test_a_cancelled_prompt_leaves_it_to_ask_again(store):
    from runtime import credentials

    Path(store.path()).write_text(json.dumps({"connectors": [_source(token=_foreign())]}),
                                  encoding="utf-8")
    assert credentials.ensure(lambda *a: None) == 0
    assert store.load()["connectors"][0]["locked"] == ["token"]


def test_a_save_from_the_settings_page_keeps_a_secret_it_cannot_unlock(store):
    """The page posts back what it was given; a model that dropped the locked
    original would turn someone else's secret into an empty one."""
    from fastapi.testclient import TestClient

    from app.backend.main import app

    foreign = _foreign()
    Path(store.path()).write_text(json.dumps({"connectors": [_source(token=foreign)]}),
                                  encoding="utf-8")
    with TestClient(app) as client:
        page = client.get("/api/settings").json()
        assert page["connectors"][0]["token"] == ""
        r = client.put("/api/settings", json={"connectors": page["connectors"],
                                               "monitor_path": ""})
        assert r.status_code == 200, r.text
    saved = json.loads(Path(store.path()).read_text(encoding="utf-8"))["connectors"][0]
    assert saved["token"] == foreign
