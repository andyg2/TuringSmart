"""The bundled panels, checked as a set.

An example is the first thing someone opens, and a broken one teaches the
format wrong. These are cheap checks for the ways an example goes bad without
anyone noticing: a sensor renamed out from under it, a layer pushed off the
canvas, two layers sharing an id.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.backend.model.panel import Panel
from app.backend.sensors import stub

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = sorted((ROOT / "examples").glob("*.panel.yaml"))


def load(path: Path) -> Panel:
    return Panel.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def known_sensors() -> set[str]:
    return set(stub.snapshot(0.0, live_clock=False).paths())


def test_there_are_examples():
    assert len(EXAMPLES) >= 10, "the gallery got thin"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_an_example_loads(path: Path):
    panel = load(path)
    assert panel.layers, "an example with no layers teaches nothing"
    assert panel.meta.name, "an example with no name is unopenable from the gallery"
    assert panel.meta.description, "the gallery shows the description"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_every_binding_names_a_real_sensor(path: Path, known_sensors: set[str]):
    """A renamed sensor leaves the layer reading zero, which looks like a flat
    reading rather than a mistake."""
    panel = load(path)
    bad = {l.bind for l in panel.layers
           if getattr(l, "bind", None) and l.bind not in known_sensors}
    assert not bad, f"{path.name} binds sensors that do not exist: {sorted(bad)}"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_layer_ids_are_unique(path: Path):
    """Duplicated ids load fine and then make the editor select the wrong one."""
    ids = [l.id for l in load(path).layers]
    dupes = {i for i in ids if ids.count(i) > 1}
    assert not dupes, f"{path.name} repeats layer ids: {sorted(dupes)}"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_nothing_is_rendered_off_the_panel(path: Path):
    """A layer past the bottom edge is invisible on the glass but still costs
    time to draw, and reads as a missing reading rather than a misplaced one."""
    from app.backend.render.compositor import Compositor

    panel = load(path)
    comp = Compositor(panel, base_dir=ROOT / "examples")
    bounds = comp.bounds(stub.snapshot(7.0, live_clock=False))
    w, h = comp.width, comp.height
    off = [b for b in bounds
           if b["visible"] and (b["y"] > h - 2 or b["x"] > w - 2
                                or b["y"] + b["h"] < 2 or b["x"] + b["w"] < 2)]
    assert not off, (f"{path.name} draws off the {w}x{h} panel: "
                     f"{[(b['id'], round(b['x']), round(b['y'])) for b in off]}")


def test_the_examples_cover_every_sensor(known_sensors: set[str]):
    """Each reading should appear on at least one example, so there is always
    somewhere to look to see what it does and how it is usually formatted."""
    used: set[str] = set()
    for path in EXAMPLES:
        used |= {l.bind for l in load(path).layers if getattr(l, "bind", None)}
    missing = known_sensors - used
    assert not missing, f"no example shows: {sorted(missing)}"
