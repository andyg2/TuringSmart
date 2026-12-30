"""M4: importing pictures, adjusting them, and getting them into an exe."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.backend.api import library as lib
from app.backend.export.builder import external_sources, plan_images, referenced_images
from app.backend.main import app
from app.backend.model.panel import Panel
from app.backend.render.compositor import Compositor
from app.backend.sensors.base import Snapshot

client = TestClient(app)


def photo(path: Path, size=(200, 120)) -> Path:
    """A picture with both smooth gradients and hard edges.

    The edges matter: a pure gradient has almost no local variation for a blur
    to remove, so a blur test against one passes or fails on rounding.
    """
    a = np.zeros((size[1], size[0], 3), np.uint8)
    a[:, :, 0] = np.linspace(20, 230, size[0], dtype=np.uint8)[None, :]
    a[:, :, 1] = np.linspace(200, 30, size[1], dtype=np.uint8)[:, None]
    a[:, :, 2] = 128
    a[:, ::6, :] = 255          # hard vertical rules
    a[::5, :, :] = 0            # hard horizontal rules
    Image.fromarray(a).save(path)
    return path


def render(tmp_path, **adjust) -> Image.Image:
    src = photo(tmp_path / "p.png")
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"', "background": "#000000"},
        "layers": [{"type": "image", "id": "bg", "at": {"x": 0, "y": 0},
                    "size": {"w": 320, "h": 480}, "source": str(src),
                    "fit": "cover", "adjust": adjust}]})
    return Compositor(panel, base_dir=tmp_path).frame(Snapshot()).convert("RGB")


def mean(img) -> float:
    return float(np.asarray(img, np.float32).mean())


def saturation(img) -> float:
    a = np.asarray(img, np.float32)
    return float((a.max(axis=2) - a.min(axis=2)).mean())


# ----------------------------------------------------------------- adjustments

def test_defaults_change_nothing(tmp_path):
    assert np.array_equal(np.asarray(render(tmp_path)),
                          np.asarray(render(tmp_path, blur=0, brightness=1.0)))


def test_brightness_moves_the_right_way(tmp_path):
    assert mean(render(tmp_path, brightness=0.5)) < mean(render(tmp_path)) \
           < mean(render(tmp_path, brightness=1.5))


def test_saturation_zero_is_greyscale(tmp_path):
    assert saturation(render(tmp_path, saturation=0.0)) < 0.5


def test_blur_reduces_local_variation(tmp_path):
    def roughness(img):
        a = np.asarray(img, np.float32).mean(axis=2)
        return float(np.abs(np.diff(a, axis=1)).mean())
    assert roughness(render(tmp_path, blur=8)) < roughness(render(tmp_path)) * 0.6


def test_vignette_darkens_corners_not_the_centre(tmp_path):
    plain, shaded = render(tmp_path), render(tmp_path, vignette=0.9)
    p, s = np.asarray(plain, np.float32), np.asarray(shaded, np.float32)
    centre = slice(220, 260), slice(140, 180)
    corner = slice(0, 40), slice(0, 40)
    assert s[corner].mean() < p[corner].mean() * 0.6, "corners were not darkened"
    assert s[centre].mean() > p[centre].mean() * 0.9, "the centre was darkened too"


def test_tint_pulls_toward_its_colour(tmp_path):
    blue = np.asarray(render(tmp_path, tint="#0000ffcc"), np.float32)
    plain = np.asarray(render(tmp_path), np.float32)
    assert blue[:, :, 2].mean() > plain[:, :, 2].mean()
    assert blue[:, :, 0].mean() < plain[:, :, 0].mean()


def test_a_fully_transparent_tint_does_nothing(tmp_path):
    assert np.array_equal(np.asarray(render(tmp_path, tint="#ff000000")),
                          np.asarray(render(tmp_path)))


@pytest.mark.parametrize("bad", [{"blur": -1}, {"brightness": 9}, {"vignette": 2}])
def test_adjustments_are_range_checked(bad):
    with pytest.raises(ValueError):
        Panel.model_validate({"canvas": {"size": '3.5"'},
                              "layers": [{"type": "image", "id": "i", "at": {"x": 0, "y": 0},
                                          "source": "x.png", "adjust": bad}]})


# -------------------------------------------------------------------- library

def test_upload_rejects_a_file_that_is_not_an_image(tmp_path):
    r = client.post("/api/library", files={"file": ("x.png", b"not a picture", "image/png")})
    assert r.status_code == 422
    assert "not an image" in r.json()["detail"]


@pytest.mark.parametrize("name", ["no-extension", "script.exe", ".hidden", "..."])
def test_names_that_are_not_pictures_are_refused(name):
    with pytest.raises(Exception):
        lib.safe_name(name)


@pytest.mark.parametrize("name", ["../escape.png", "..\\escape.png",
                                  "C:/Windows/evil.png", "a/b/c.png",
                                  "....//....//x.png"])
def test_a_name_can_never_point_outside_the_library(name):
    """The directory part is dropped, so the result lands in the library."""
    cleaned = lib.safe_name(name)
    assert "/" not in cleaned and "\\" not in cleaned and ".." not in cleaned
    assert (lib.LIBRARY / cleaned).resolve().parent == lib.LIBRARY.resolve()


def test_safe_names_keep_their_extension():
    assert lib.safe_name("My Holiday Photo!.JPG").endswith(".JPG")
    assert "/" not in lib.safe_name("a/b/c.png")


def test_upload_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "LIBRARY", tmp_path)
    buf = tmp_path / "s.png"
    photo(buf, (8, 8))
    body = buf.read_bytes()
    first = client.post("/api/library", files={"file": ("s.png", body, "image/png")}).json()
    second = client.post("/api/library", files={"file": ("s.png", body, "image/png")}).json()
    assert first["name"] != second["name"], "an upload replaced an existing picture"
    assert (tmp_path / first["name"]).exists() and (tmp_path / second["name"]).exists()


# --------------------------------------------------------------------- export

def test_a_picture_outside_the_repo_is_embedded(tmp_path):
    outside = photo(tmp_path / "outside.png")
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"'},
        "layers": [{"type": "image", "id": "i", "at": {"x": 0, "y": 0},
                    "source": str(outside)}]})
    doc, copied, external = plan_images(panel, Path("."))
    assert external == []
    assert copied == {str(outside.resolve()): "images/outside.png"}
    assert doc.layers[0].source == "images/outside.png", "the exe would look outside itself"


def test_two_pictures_with_the_same_name_do_not_collide(tmp_path):
    a, b = tmp_path / "one", tmp_path / "two"
    a.mkdir(); b.mkdir()
    photo(a / "shot.png"); photo(b / "shot.png")
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"'},
        "layers": [{"type": "image", "id": "x", "at": {"x": 0, "y": 0}, "source": str(a / "shot.png")},
                   {"type": "image", "id": "y", "at": {"x": 0, "y": 0}, "source": str(b / "shot.png")}]})
    doc, copied, _ = plan_images(panel, Path("."))
    assert len(set(copied.values())) == 2, "one picture would have replaced the other"
    assert doc.layers[0].source != doc.layers[1].source


def test_the_same_picture_twice_is_embedded_once(tmp_path):
    one = photo(tmp_path / "shared.png")
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"'},
        "layers": [{"type": "image", "id": "x", "at": {"x": 0, "y": 0}, "source": str(one)},
                   {"type": "image", "id": "y", "at": {"x": 0, "y": 0}, "source": str(one)}]})
    _, copied, _ = plan_images(panel, Path("."))
    assert len(copied) == 1


def test_a_photo_folder_stays_outside_the_exe(tmp_path):
    folder = tmp_path / "album"
    folder.mkdir()
    photo(folder / "a.png")
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"'},
        "layers": [{"type": "image", "id": "i", "at": {"x": 0, "y": 0},
                    "source": str(folder), "interval": 15}]})
    doc, copied, external = plan_images(panel, Path("."))
    assert copied == {} and external == [str(folder)]
    assert doc.layers[0].source == str(folder), "the folder path was rewritten away"
    assert referenced_images(panel) == set()
    assert external_sources(panel) == [str(folder)]


# ----------------------------------------------------------------- push cost

def test_cost_report_matches_what_a_push_would_send():
    """The estimate drives a design decision, so it must count real bytes."""
    import numpy as np

    from app.backend.device.rev_a import FrameStreamer
    from app.backend.render.compositor import Compositor
    from app.backend.sensors import stub

    root = Path(__file__).resolve().parents[1]
    panel = Panel.from_yaml((root / "examples" / "minimal.panel.yaml")
                            .read_text(encoding="utf-8"))

    sent = []

    class Sink:
        def blit_many(self, rects, src):
            n = sum(w * h * 2 + 6 for _, _, w, h in rects)
            sent.append((len(rects), n))
            return n

    from app.backend.api import render

    # The readings the report draws: the stub, plus a value for each bound
    # reading it lacks, such as a Core Temp temperature. With no live readings
    # cached, so the answer does not depend on what another test left there.
    render.clear_live_cache()

    def drawn(phase):
        return stub.fill_missing(stub.snapshot(phase, live_clock=False),
                                 panel.layers, phase, {})

    comp = Compositor(panel, base_dir=root)
    st = FrameStreamer(Sink())
    st.update(comp.frame(drawn(0)))
    for i in range(1, 7):
        st.update(comp.frame(drawn(i)))

    reported = client.post("/api/cost", json={
        "panel": panel.model_dump(mode="json"), "phase": 0, "ticks": 6}).json()

    ticks = sorted(n for _, n in sent[1:])
    assert reported["tick"]["bytes"] == ticks[len(ticks) // 2]
    assert reported["full"]["bytes"] == sent[0][1]
    assert 0 < reported["share_of_full"] < 1


def test_a_glow_costs_more_to_keep_on_screen_than_a_flat_shape():
    """The whole point of the report: blur spreads one change over a wide area."""
    def panel_with(shadow):
        layer = {"type": "text", "id": "v", "at": {"x": 160, "y": 240, "anchor": "center"},
                 "bind": "cpu.percent", "format": "{value:.0f}%", "size": 48,
                 "fill": "#ffffff", "font": "roboto/Roboto-Regular.ttf"}
        if shadow:
            layer["shadow"] = {"blur": 30, "color": "#ff8c00cc"}
        return {"canvas": {"size": '3.5"', "background": "#000000"}, "layers": [layer]}

    flat = client.post("/api/cost", json={"panel": panel_with(False)}).json()
    glow = client.post("/api/cost", json={"panel": panel_with(True)}).json()
    assert glow["tick"]["bytes"] > flat["tick"]["bytes"] * 1.5, \
        f"a 30px glow should cost noticeably more: {flat['tick']} vs {glow['tick']}"


def test_a_slideshow_reports_what_a_picture_change_costs():
    """Sampling a few quiet seconds would call a picture frame free.

    Between pictures a slideshow sends almost nothing; changing picture sends a
    whole frame. Reporting only the quiet part is the kind of true-but-useless
    number that makes someone set a 2 second interval.
    """
    root = Path(__file__).resolve().parents[1]
    panel = Panel.from_yaml((root / "examples" / "frame.panel.yaml")
                            .read_text(encoding="utf-8"))
    got = client.post("/api/cost",
                      json={"panel": panel.model_dump(mode="json"), "ticks": 6}).json()

    assert got["periodic"] is not None, "a slideshow reported no periodic cost"
    assert got["periodic"]["seconds"] == 20
    # A 320x480 frame at 16 bits is 300 KB; the change must be of that order.
    assert got["periodic"]["bytes"] > 250_000, got["periodic"]
    assert got["periodic"]["ms"] > 900, got["periodic"]
    assert got["tick"]["bytes"] < got["periodic"]["bytes"] / 10


def test_a_panel_without_a_slideshow_reports_no_periodic_cost():
    root = Path(__file__).resolve().parents[1]
    panel = Panel.from_yaml((root / "examples" / "minimal.panel.yaml")
                            .read_text(encoding="utf-8"))
    got = client.post("/api/cost", json={"panel": panel.model_dump(mode="json")}).json()
    assert got["periodic"] is None


def test_the_same_panel_costs_the_same_every_time_it_is_asked():
    """It read the wall clock, so a seconds display moved the answer around.

    A figure meant to inform a design decision has to be comparable with
    itself. This also made the test above a coin flip: it replicated the
    compositing locally and compared, and the two runs could straddle a second
    boundary.
    """
    root = Path(__file__).resolve().parents[1]
    panel = Panel.from_yaml((root / "examples" / "demo.panel.yaml")
                            .read_text(encoding="utf-8"))
    body = {"panel": panel.model_dump(mode="json"), "phase": 0, "ticks": 6}
    first = client.post("/api/cost", json=body).json()
    time.sleep(1.2)                       # cross a second boundary on purpose
    second = client.post("/api/cost", json=body).json()

    for key in ("full", "tick", "worst"):
        assert first[key]["bytes"] == second[key]["bytes"], \
            f"{key} bytes moved between two identical requests"
        assert first[key]["rects"] == second[key]["rects"] if "rects" in first[key] else True


def test_a_seconds_clock_still_counts_toward_the_cost():
    """Freezing the clock would have made it reproducible by making it wrong.

    The demo panel shows HH:MM:SS. If the fixed clock stood still, the digits
    would never change across the sampled frames and the panel would look
    cheaper than it is.
    """
    from app.backend.sensors import stub

    a = stub.snapshot(0, live_clock=False).reading("date.hour").text
    b = stub.snapshot(1, live_clock=False).reading("date.hour").text
    assert a != b, "the fixed clock does not advance, so a seconds display costs nothing"
    assert (a, b) == ("13:45:00", "13:45:01"), (a, b)
