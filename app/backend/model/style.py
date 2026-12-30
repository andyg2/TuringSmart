"""Style primitives for the TuringSmart panel format.

Colours are hex with optional alpha. Fills accept either a bare colour string
(the common case, so YAML stays readable) or a gradient object.
"""
from __future__ import annotations

import re
from typing import Annotated, Literal, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

Color = Annotated[str, Field(pattern=_HEX.pattern, description="#rgb, #rgba, #rrggbb or #rrggbbaa")]


def parse_color(value: str) -> tuple[int, int, int, int]:
    """Return (r, g, b, a) with each channel 0-255."""
    if not _HEX.match(value):
        raise ValueError(f"not a hex colour: {value!r}")
    h = value[1:]
    if len(h) in (3, 4):  # shorthand: expand each nibble
        h = "".join(c * 2 for c in h)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    a = int(h[6:8], 16) if len(h) == 8 else 255
    return r, g, b, a


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Stop(Base):
    at: float = Field(ge=0.0, le=1.0)
    color: Color


class SolidFill(Base):
    type: Literal["solid"] = "solid"
    color: Color


class GradientFill(Base):
    type: Literal["linear", "radial", "sweep"]
    stops: list[Stop] = Field(min_length=2)
    # linear: direction in degrees, 0 = left to right, 90 = top to bottom
    angle: float = 0.0
    # radial and sweep: centre as a fraction of the shape's bounds, default middle
    center: tuple[float, float] = (0.5, 0.5)


def _coerce_fill(v: object) -> object:
    """Allow `fill: "#ff8c00"` as shorthand for a solid fill."""
    if isinstance(v, str):
        return {"type": "solid", "color": v}
    return v


Fill = Annotated[
    Union[SolidFill, GradientFill],
    BeforeValidator(_coerce_fill),
    Field(discriminator="type"),
]


class Stroke(Base):
    width: float = Field(gt=0)
    fill: Fill
    cap: Literal["butt", "round", "square"] = "butt"
    join: Literal["miter", "round", "bevel"] = "miter"


class Shadow(Base):
    blur: float = Field(gt=0)
    color: Color = "#000000a0"
    dx: float = 0.0
    dy: float = 0.0
