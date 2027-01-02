"""The bundled panels, checked as a set.

An example is the first thing someone opens, and a broken one teaches the
format wrong. These are cheap checks for the ways an example goes bad without
anyone noticing: a sensor renamed out from under it, a layer pushed off the
canvas, two layers sharing an id.
"""
from __future__ import annotations

import re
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


SOURCE_PATH = re.compile(r"^/[a-z]+[0-9]+/.+")


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_every_binding_names_a_real_sensor(path: Path, known_sensors: set[str]):
    """A renamed sensor leaves the layer reading zero, which looks like a flat
    reading rather than a mistake.

    Two kinds of name are real. A reading this machine takes for itself, like
    cpu.percent, is in the stub. A reading that comes from a source someone
    sets up is named by that source under its own number,
    /weather1/temperature_2m, and cannot be in the stub: there is no honest
    value to invent for a town nobody has chosen yet.
    """
    from app.backend.sensors import timers

    panel = load(path)
    # A panel's own timers are a third kind: made by the panel from the clock.
    own = {p for t in panel.timers for p in timers.paths(t)}
    bad = {l.bind for l in panel.layers
           if getattr(l, "bind", None)
           and l.bind not in known_sensors
           and l.bind not in own
           and not SOURCE_PATH.match(l.bind)}
    assert not bad, f"{path.name} binds sensors that do not exist: {sorted(bad)}"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_a_source_binding_names_one_source(path: Path):
    """/weather1/... says which weather source, so a panel can show three
    towns. A bare /weather/... would be ambiguous the moment there are two."""
    for layer in load(path).layers:
        bind = getattr(layer, "bind", None)
        if bind and bind.startswith("/"):
            assert SOURCE_PATH.match(bind), (
                f"{path.name}: {bind} does not name a numbered source")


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


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_every_source_reading_previews_with_a_plausible_sample(path: Path):
    """With nothing connected an example must still read as a real panel.

    It previewed with an invented number everywhere, so the Inbox message box
    showed 49.8892552. Every source reading an example watches, whether a
    layer binds it or only a rule, a condition or the page chooser does, needs
    a sample, and a word needs a word.
    """
    from app.backend.sensors.samples import sample_for

    panel = load(path)
    missing = sorted(p for p in panel.bound_paths()
                     if p.startswith("/") and sample_for(p) is None)
    assert not missing, f"{path.name} has no sample for {missing}"


def test_a_word_previews_as_a_word():
    from app.backend.api.render import _preview

    panel = load(ROOT / "examples" / "inbox.panel.yaml")
    snap = _preview(panel, 3.0, live_clock=False)
    message = snap.reading("/telegram1/last_text")
    assert message.text and "parcel" in message.text


def test_a_rule_only_reading_is_filled_in_the_preview():
    """A status tile has no binding, only a rule. Unfilled, it read 0 and every
    tile previewed red."""
    from app.backend.api.render import _preview

    panel = load(ROOT / "examples" / "statuswall.panel.yaml")
    snap = _preview(panel, 3.0, live_clock=False)
    assert snap.reading("/check1/web/up").value == 1
    assert snap.reading("/check1/nas/up").value == 0


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_every_picture_an_example_names_is_shipped(path: Path):
    """Overlook named library/portrait.jpg, which was never in the repo, so it
    opened with "missing portrait.jpg" across the middle for everyone."""
    panel = load(path)
    for layer in panel.layers:
        source = getattr(layer, "source", "")
        if layer.type == "image" and source and not getattr(layer, "slideshow", None):
            assert (path.parent / source).exists(), f"{path.name}: {layer.id} needs {source}"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_every_example_has_a_category(path: Path):
    """The gallery filters by category, and an example with none can only be
    found by scrolling past a hundred others."""
    assert load(path).meta.category, f"{path.name} has no meta.category"


def test_the_gallery_is_told_each_examples_category():
    from app.backend.api.render import list_examples

    listed = {e["file"]: e for e in list_examples()["examples"]}
    assert listed["welcome.panel.yaml"]["category"] == "Network"
    assert all(e["category"] for e in listed.values() if "error" not in e)


def test_every_spec_source_has_an_example():
    """Each source's own example is the quickest way to see what it offers."""
    from app.backend.sensors import specs

    have = {p.name for p in EXAMPLES}
    covered_elsewhere = {"guest-wifi": "welcome.panel.yaml"}
    missing = sorted(i for i in specs.all_specs()
                     if f"source-{i}.panel.yaml" not in have
                     and covered_elsewhere.get(i) not in have)
    assert not missing, f"no example panel for: {missing}"

