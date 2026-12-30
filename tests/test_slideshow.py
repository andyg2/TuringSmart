"""Picture frame: a folder of photos advancing on its own."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from app.backend.model.panel import Panel
from app.backend.render.compositor import (Compositor, current_picture, is_dynamic,
                                           pictures_for)
from app.backend.sensors.base import Snapshot


@pytest.fixture
def photos(tmp_path):
    folder = tmp_path / "shots"
    folder.mkdir()
    for i, colour in enumerate([(200, 30, 30), (30, 200, 30), (30, 30, 200)]):
        Image.new("RGB", (80, 60), colour).save(folder / f"{i}.png")
    (folder / "notes.txt").write_text("not a picture", encoding="utf-8")
    (folder / "clip.webm").write_bytes(b"not a picture either")
    return folder


def layer(folder: Path, **kw):
    body = {"type": "image", "id": "p", "at": {"x": 0, "y": 0},
            "size": {"w": 40, "h": 40}, "source": str(folder), **kw}
    return Panel.model_validate({"canvas": {"size": '3.5"'}, "layers": [body]}).layers[0]


def test_only_pictures_are_listed(photos):
    found = pictures_for(layer(photos), Path("."))
    assert len(found) == 3, f"non-images were included: {found}"
    assert all(p.endswith(".png") for p in found)


def test_a_single_file_source_still_works(photos):
    one = layer(photos / "0.png")
    assert pictures_for(one, Path(".")) == (str(photos / "0.png"),)


def test_slideshow_advances_on_the_clock(photos):
    L = layer(photos, interval=10)
    seen = [Path(current_picture(L, Snapshot(at=t), Path("."))).name
            for t in (0, 5, 10, 21, 30)]
    assert seen == ["0.png", "0.png", "1.png", "2.png", "0.png"]


def test_zero_interval_holds_the_first_picture(photos):
    L = layer(photos, interval=0)
    names = {Path(current_picture(L, Snapshot(at=t), Path("."))).name for t in range(0, 60, 7)}
    assert names == {"0.png"}


def test_shuffle_is_stable_across_restarts(photos):
    """A restart must not replay the pictures you just watched."""
    L = layer(photos, interval=5, order="shuffle")
    first = [current_picture(L, Snapshot(at=t), Path(".")) for t in range(0, 30, 5)]
    again = [current_picture(L, Snapshot(at=t), Path(".")) for t in range(0, 30, 5)]
    assert first == again
    assert len(set(first)) == 3, "shuffle should still visit every picture"


def test_slideshow_counts_as_dynamic(photos):
    """Otherwise it gets baked into the static base and freezes."""
    assert is_dynamic(layer(photos, interval=10)) is True
    assert is_dynamic(layer(photos / "0.png")) is False


def test_focus_changes_which_part_survives_the_crop(photos, tmp_path):
    """A landscape photo on a portrait panel: focus decides what is kept."""
    wide = tmp_path / "wide.png"
    img = Image.new("RGB", (200, 50), (0, 0, 0))
    for x in range(200):
        img.putpixel((x, 25), (255, 0, 0) if x < 100 else (0, 0, 255))
    img.save(wide)

    def render(fx):
        panel = Panel.model_validate({
            "canvas": {"size": '3.5"', "background": "#000000"},
            "layers": [{"type": "image", "id": "p", "at": {"x": 0, "y": 0},
                        "size": {"w": 40, "h": 40}, "source": str(wide),
                        "fit": "cover", "focus": [fx, 0.5]}]})
        return Compositor(panel, base_dir=tmp_path).frame(Snapshot())

    left = render(0.0).crop((0, 0, 40, 40)).convert("RGB")
    right = render(1.0).crop((0, 0, 40, 40)).convert("RGB")
    assert left.getdata() != right.getdata(), "focus had no effect on the crop"


def test_a_missing_folder_draws_a_placeholder(tmp_path):
    """A picture frame whose folder has gone must not kill the display."""
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"', "background": "#000000"},
        "layers": [{"type": "image", "id": "p", "at": {"x": 0, "y": 0},
                    "size": {"w": 200, "h": 150},
                    "source": str(tmp_path / "nope"), "interval": 5}]})
    img = Compositor(panel, base_dir=tmp_path).frame(Snapshot())

    import numpy as np
    a = np.asarray(img.convert("RGB"), np.int16)
    inside = a[10:140, 10:190]
    outside = a[300:400, 10:190]
    assert inside.max() > 40, "nothing was drawn where the picture should be"
    assert outside.max() < 20, "the placeholder spilled outside the layer"
    # Rendered in red, so it reads as a fault rather than as a design choice.
    assert inside[:, :, 0].mean() > inside[:, :, 2].mean() + 3


@pytest.mark.parametrize("focus", [[-0.1, 0.5], [0.5, 1.2]])
def test_focus_must_be_in_range(photos, focus):
    with pytest.raises(ValueError, match="between 0 and 1"):
        layer(photos, focus=focus)


def test_a_folder_source_is_not_embedded_in_the_exe(photos):
    """Embedding a holiday folder would make the exe enormous."""
    from app.backend.export.builder import external_sources, referenced_images
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"'},
        "layers": [{"type": "image", "id": "p", "at": {"x": 0, "y": 0},
                    "size": {"w": 40, "h": 40}, "source": str(photos), "interval": 9}]})
    assert referenced_images(panel) == set()
    assert external_sources(panel) == [str(photos)]
