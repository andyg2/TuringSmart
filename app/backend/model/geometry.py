"""Placement helpers shared by every layer type."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from .style import Base

Anchor = Literal[
    "top-left", "top", "top-right",
    "left", "center", "right",
    "bottom-left", "bottom", "bottom-right",
]

_FACTORS: dict[str, tuple[float, float]] = {
    "top-left": (0.0, 0.0), "top": (0.5, 0.0), "top-right": (1.0, 0.0),
    "left": (0.0, 0.5), "center": (0.5, 0.5), "right": (1.0, 0.5),
    "bottom-left": (0.0, 1.0), "bottom": (0.5, 1.0), "bottom-right": (1.0, 1.0),
}


class At(Base):
    x: float
    y: float
    anchor: Anchor = "top-left"

    def top_left(self, w: float, h: float) -> tuple[float, float]:
        """Resolve this anchored position to a top-left corner for a w x h box."""
        fx, fy = _FACTORS[self.anchor]
        return self.x - w * fx, self.y - h * fy


class Size(Base):
    w: float = Field(gt=0, le=10000)
    h: float = Field(gt=0, le=10000)
