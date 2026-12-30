"""Panel format model."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.backend.model.panel import SIZES, Panel
from app.backend.model.style import GradientFill, SolidFill


def _panel(**canvas) -> Panel:
    return Panel.model_validate({"canvas": {**canvas}, "layers": []})


@pytest.mark.parametrize("size", list(SIZES))
def test_orientation_swaps_axes(size):
    land = _panel(size=size, orientation="landscape").canvas.resolve()
    port = _panel(size=size, orientation="portrait").canvas.resolve()
    assert land == (max(land), min(land)) or land[0] == land[1]
    assert port == (min(land), max(land))


def test_explicit_dimensions_win():
    assert _panel(width=123, height=45).canvas.resolve() == (123, 45)


def test_canvas_requires_size_or_dimensions():
    with pytest.raises(ValidationError, match="size, or both width and height"):
        _panel()


def test_unknown_size_is_rejected():
    with pytest.raises(ValidationError, match="unknown size"):
        _panel(size='4.2"')


def test_bare_colour_string_becomes_a_solid_fill():
    p = _panel(size='3.5"', background="#ff8c00")
    assert isinstance(p.canvas.background, SolidFill)
    assert p.canvas.background.color == "#ff8c00"


def test_bare_colour_works_for_optional_fills_too():
    """Optional[Fill] used to drop the coercion and reject plain colours."""
    panel = Panel.model_validate({
        "canvas": {"size": '3.5"'},
        "layers": [
            {"id": "b", "type": "bar", "bind": "cpu.percent",
             "at": {"x": 0, "y": 0}, "size": {"w": 10, "h": 2},
             "track": "#222222", "fill": "#ff8c00"},
            {"id": "r", "type": "radial", "bind": "cpu.percent",
             "at": {"x": 5, "y": 5}, "radius": 4, "thickness": 1,
             "track": "#222222"},
        ],
    })
    assert isinstance(panel.layers[0].track, SolidFill)
    assert isinstance(panel.layers[1].track, SolidFill)


def test_gradient_fill_parses():
    p = _panel(size='3.5"', background={
        "type": "sweep", "stops": [{"at": 0, "color": "#000"}, {"at": 1, "color": "#fff"}]})
    assert isinstance(p.canvas.background, GradientFill)


def test_gradient_needs_two_stops():
    with pytest.raises(ValidationError):
        _panel(size='3.5"', background={"type": "linear", "stops": [{"at": 0, "color": "#000"}]})


def test_bad_colour_rejected():
    with pytest.raises(ValidationError):
        _panel(size='3.5"', background="not-a-colour")


def test_bound_fraction_clamps():
    panel = Panel.model_validate({"canvas": {"size": '3.5"'}, "layers": [
        {"id": "b", "type": "bar", "bind": "cpu.percent", "at": {"x": 0, "y": 0},
         "size": {"w": 10, "h": 2}, "min": 20, "max": 80}]})
    bar = panel.layers[0]
    assert bar.fraction(0) == 0.0
    assert bar.fraction(100) == 1.0
    assert bar.fraction(50) == pytest.approx(0.5)


def test_anchor_resolution():
    from app.backend.model.geometry import At
    assert At(x=100, y=100, anchor="top-left").top_left(40, 20) == (100, 100)
    assert At(x=100, y=100, anchor="center").top_left(40, 20) == (80, 90)
    assert At(x=100, y=100, anchor="bottom-right").top_left(40, 20) == (60, 80)


def test_roundtrip_through_yaml():
    src = Panel.model_validate({"canvas": {"size": '3.5"', "orientation": "portrait"},
                                "layers": [{"id": "t", "type": "text", "at": {"x": 1, "y": 2},
                                            "text": "hi"}]})
    assert Panel.from_yaml(src.to_yaml()).model_dump() == src.model_dump()


def test_unknown_key_is_rejected():
    """extra=forbid catches typos in hand-written panels early."""
    with pytest.raises(ValidationError):
        Panel.model_validate({"canvas": {"size": '3.5"', "colour": "#fff"}, "layers": []})
