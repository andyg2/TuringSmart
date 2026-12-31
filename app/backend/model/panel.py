"""The panel document: canvas plus an ordered layer stack."""
from __future__ import annotations

from typing import Literal, Optional

import yaml
from pydantic import Field, model_validator

from .layers import Layer
from .style import Base, OptionalFill

# Verified against the reference install's background dimensions.
SIZES: dict[str, tuple[int, int]] = {
    '0.96"': (160, 80),
    '2.1"': (480, 480),
    '3.5"': (480, 320),
    '4.6"': (960, 320),
    '5"': (800, 480),
    '5.2"': (1280, 720),
    '8"': (1280, 800),
    '8.8"': (1920, 480),
}


class Meta(Base):
    name: str = "Untitled"
    author: str = ""
    description: str = ""


class Canvas(Base):
    size: Optional[str] = Field(default=None, description='one of SIZES, e.g. 3.5"')
    orientation: Literal["portrait", "landscape"] = "portrait"
    # The largest Turing screen is 1920 wide. A 100000x100000 canvas would ask
    # Skia for 40 GB.
    width: Optional[int] = Field(default=None, gt=0, le=4096)
    dither: bool = Field(
        default=True,
        description="Ordered dither on the way to 16-bit. Helps gradients and "
                    "glows; makes no difference to photographs, which already "
                    "carry their own texture.")
    height: Optional[int] = Field(default=None, gt=0, le=4096)
    background: OptionalFill = "#000000"

    @model_validator(mode="after")
    def _check(self) -> "Canvas":
        if self.size is None and (self.width is None or self.height is None):
            raise ValueError("canvas needs either size, or both width and height")
        if self.size is not None and self.size not in SIZES:
            raise ValueError(f"unknown size {self.size!r}; known: {', '.join(SIZES)}")
        return self

    def resolve(self) -> tuple[int, int]:
        """Pixel dimensions, taking orientation into account."""
        if self.width is not None and self.height is not None:
            return self.width, self.height
        landscape_w, landscape_h = SIZES[self.size]
        long_side, short_side = max(landscape_w, landscape_h), min(landscape_w, landscape_h)
        if self.orientation == "landscape":
            return long_side, short_side
        return short_side, long_side


class Panel(Base):
    turingsmart: int = Field(default=1, description="format version")
    meta: Meta = Meta()
    canvas: Canvas
    layers: list[Layer] = Field(default_factory=list, max_length=1000)

    @classmethod
    def from_yaml(cls, text: str) -> "Panel":
        return cls.model_validate(yaml.safe_load(text))

    def to_yaml(self) -> str:
        data = self.model_dump(mode="json", exclude_defaults=True)
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)

    def bound_paths(self) -> set[str]:
        """Every reading some part of the panel shows, wherever it is bound."""
        found: set[str] = set()

        def walk(node) -> None:
            if isinstance(node, dict):
                bind = node.get("bind")
                if isinstance(bind, str) and bind:
                    found.add(bind)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(self.model_dump(mode="json"))
        return found
