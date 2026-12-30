"""Layer types for the TuringSmart panel format.

Every layer is positioned by an anchored point. Layers that bind to a sensor
carry a `bind` path (see app.backend.sensors) plus a value range.
"""
from __future__ import annotations

from typing import Annotated, Literal, Optional, Union

from pydantic import Field, field_validator

from .geometry import At, Size
from .style import Base, Color, Fill, OptionalFill, Shadow, Stroke


class LayerBase(Base):
    # NOTE: each subclass declares `type` WITHOUT a default. It is the union's
    # discriminator, and a defaulted field is omitted by exclude_defaults when
    # saving, producing a panel that cannot be loaded back.
    id: str = Field(min_length=1)
    visible: bool = True
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)


class Bound(Base):
    """Mixin fields for anything driven by a sensor reading."""
    bind: str = Field(description="sensor path, e.g. cpu.percent")
    min: float = 0.0
    max: float = 100.0

    def fraction(self, value: float) -> float:
        if self.max == self.min:
            return 0.0
        return max(0.0, min(1.0, (value - self.min) / (self.max - self.min)))


class TextSpec(Base):
    """Text drawn inside another layer, e.g. the value in a radial's middle."""
    font: str = "jetbrains-mono/JetBrainsMono-Bold.ttf"
    size: float = Field(default=20, gt=0)
    fill: Fill = "#ffffff"
    format: str = "{value:.0f}"
    offset: tuple[float, float] = (0.0, 0.0)


class RectLayer(LayerBase):
    type: Literal["rect"]
    at: At
    size: Size
    radius: float = Field(default=0.0, ge=0.0)
    fill: OptionalFill = None
    stroke: Optional[Stroke] = None
    shadow: Optional[Shadow] = None


class Adjust(Base):
    """Darkroom controls for an image layer.

    Applied after fitting, so blur and vignette are in output pixels and do not
    change when the source photo is swapped for one of a different size.
    """

    blur: float = Field(default=0.0, ge=0.0, le=200.0,
                        description="gaussian blur radius in pixels")
    brightness: float = Field(default=1.0, ge=0.0, le=3.0)
    contrast: float = Field(default=1.0, ge=0.0, le=3.0)
    saturation: float = Field(default=1.0, ge=0.0, le=3.0,
                              description="0 is greyscale")
    vignette: float = Field(default=0.0, ge=0.0, le=1.0,
                            description="darkening toward the corners")
    tint: Optional[Color] = Field(
        default=None,
        description="colour laid over the image; use an alpha such as #0b1020aa")

    def is_identity(self) -> bool:
        """True when nothing would change, so the work can be skipped."""
        return (self.blur == 0 and self.brightness == 1 and self.contrast == 1
                and self.saturation == 1 and self.vignette == 0 and self.tint is None)

    def key(self) -> tuple:
        """Hashable form, for the render cache."""
        return (self.blur, self.brightness, self.contrast, self.saturation,
                self.vignette, self.tint)


class ImageLayer(LayerBase):
    """A picture, or a slideshow of them.

    `source` is either one image file or a folder. A folder turns the layer
    into a picture frame: it advances every `interval` seconds.
    """

    type: Literal["image"]
    at: At
    source: str = Field(description="an image file, or a folder of them")
    size: Optional[Size] = None
    fit: Literal["cover", "contain", "stretch", "none"] = "cover"
    radius: float = Field(default=0.0, ge=0.0)
    interval: float = Field(
        default=0.0, ge=0.0,
        description="seconds per picture when source is a folder; 0 holds the first")
    order: Literal["sequential", "shuffle"] = "sequential"
    focus: tuple[float, float] = Field(
        default=(0.5, 0.5),
        description="where to crop toward when fitting, 0-1 in each axis. "
                    "(0.5, 0.3) keeps faces in frame on a portrait panel.")
    background: OptionalFill = Field(
        default=None, description="fills the letterbox when fit is contain")
    adjust: Adjust = Field(default_factory=Adjust)

    @field_validator("focus")
    @classmethod
    def _in_range(cls, v: tuple[float, float]) -> tuple[float, float]:
        if not all(0.0 <= c <= 1.0 for c in v):
            raise ValueError("focus coordinates must be between 0 and 1")
        return v


class TextLayer(LayerBase):
    type: Literal["text"]
    at: At
    text: Optional[str] = Field(default=None, description="static text; ignored when bind is set")
    bind: Optional[str] = None
    format: str = "{value}"
    font: str = "jetbrains-mono/JetBrainsMono-Bold.ttf"
    size: float = Field(default=20, gt=0)
    fill: Fill = "#ffffff"
    align: Literal["left", "center", "right"] = "left"
    shadow: Optional[Shadow] = None


class BarLayer(LayerBase, Bound):
    type: Literal["bar"]
    at: At
    size: Size
    direction: Literal["right", "left", "up", "down"] = "right"
    radius: float = Field(default=0.0, ge=0.0)
    track: OptionalFill = None
    fill: Fill = "#ff8c00"
    shadow: Optional[Shadow] = None


class RadialLayer(LayerBase, Bound):
    type: Literal["radial"]
    at: At = Field(description="the arc centre; anchor is ignored and treated as center")
    radius: float = Field(gt=0)
    thickness: float = Field(gt=0)
    start: float = Field(default=120.0, description="degrees, 0 = 3 o'clock, clockwise")
    sweep: float = Field(default=300.0, description="degrees of arc")
    segments: int = Field(default=0, ge=0, description="0 means a continuous arc")
    gap: float = Field(default=0.0, ge=0.0, description="degrees between segments")
    cap: Literal["butt", "round", "square"] = "butt"
    track: OptionalFill = "#2d3442"
    fill: Fill = "#ff8c00"
    shadow: Optional[Shadow] = None
    text: Optional[TextSpec] = None


class LineGraphLayer(LayerBase, Bound):
    type: Literal["linegraph"]
    at: At
    size: Size
    history: int = Field(default=60, ge=2)
    autoscale: bool = False
    stroke: Stroke = Stroke(width=2, fill="#50c8ff", cap="round", join="round")
    under: OptionalFill = Field(default=None, description="fill beneath the line")
    baseline: Optional[Color] = None


Layer = Annotated[
    Union[RectLayer, ImageLayer, TextLayer, BarLayer, RadialLayer, LineGraphLayer],
    Field(discriminator="type"),
]
