"""Layer types for the TuringSmart panel format.

Every layer is positioned by an anchored point. Layers that bind to a sensor
carry a `bind` path (see app.backend.sensors) plus a value range.
"""
from __future__ import annotations

from typing import Annotated, Literal, Optional, Union

from pydantic import AfterValidator, Field, field_validator

from ..safety import format_problem, is_remote_path, relative_inside
from .geometry import At, Size
from .style import Base, Color, Fill, OptionalFill, Shadow, Stroke

# Ceilings. Each is far beyond any real panel, and each stops a panel file
# from someone else asking for gigabytes: a million-segment dial or a
# billion-point history hangs the editor and the built app alike.
MAX_TEXT_SIZE = 1000
MAX_SEGMENTS = 720
MAX_HISTORY = 3600
MAX_LENGTH = 10000        # radii, thicknesses and the like, in pixels


def _font_path(v: str) -> str:
    # Fonts come only from the bundled font folder. A path out of it would let
    # a panel read, or a build copy, any file on the machine.
    if not relative_inside(v) or not v.lower().endswith((".ttf", ".otf")):
        raise ValueError(f"{v!r} is not a font in the font folder")
    return v


def _format(v: str) -> str:
    problem = format_problem(v)
    if problem:
        raise ValueError(problem)
    return v


def _image_source(v: str) -> str:
    # A local file or folder only. A share such as \\host\pics is contacted
    # as soon as the panel is drawn, and Windows offers the login's password
    # hash to it, so opening someone else's panel must not do that.
    if is_remote_path(v):
        raise ValueError("a picture must be on this machine, not on a network share or a web address")
    return v


FontPath = Annotated[str, AfterValidator(_font_path)]
FormatSpec = Annotated[str, AfterValidator(_format)]
BindPath = Annotated[str, Field(max_length=300)]


class LayerBase(Base):
    # NOTE: each subclass declares `type` WITHOUT a default. It is the union's
    # discriminator, and a defaulted field is omitted by exclude_defaults when
    # saving, producing a panel that cannot be loaded back.
    id: str = Field(min_length=1)
    visible: bool = True
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)


class Bound(Base):
    """Mixin fields for anything driven by a sensor reading."""
    bind: str = Field(max_length=300, description="sensor path, e.g. cpu.percent")
    min: float = 0.0
    max: float = 100.0

    def fraction(self, value: float) -> float:
        if self.max == self.min:
            return 0.0
        return max(0.0, min(1.0, (value - self.min) / (self.max - self.min)))


class TextSpec(Base):
    """Text drawn inside another layer, e.g. the value in a radial's middle."""
    font: FontPath = "jetbrains-mono/JetBrainsMono-Bold.ttf"
    size: float = Field(default=20, gt=0, le=MAX_TEXT_SIZE)
    fill: Fill = "#ffffff"
    format: FormatSpec = "{value:.0f}"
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
    source: Annotated[str, AfterValidator(_image_source)] = Field(
        max_length=1000, description="an image file, or a folder of them")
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
    text: Optional[str] = Field(default=None, max_length=2000,
                                description="static text; ignored when bind is set")
    bind: Optional[BindPath] = None
    format: FormatSpec = "{value}"
    font: FontPath = "jetbrains-mono/JetBrainsMono-Bold.ttf"
    size: float = Field(default=20, gt=0, le=MAX_TEXT_SIZE)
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
    radius: float = Field(gt=0, le=MAX_LENGTH)
    thickness: float = Field(gt=0, le=MAX_LENGTH)
    start: float = Field(default=120.0, description="degrees, 0 = 3 o'clock, clockwise")
    sweep: float = Field(default=300.0, description="degrees of arc")
    segments: int = Field(default=0, ge=0, le=MAX_SEGMENTS, description="0 means a continuous arc")
    gap: float = Field(default=0.0, ge=0.0, le=360.0, description="degrees between segments")
    cap: Literal["butt", "round", "square"] = "butt"
    track: OptionalFill = "#2d3442"
    fill: Fill = "#ff8c00"
    shadow: Optional[Shadow] = None
    text: Optional[TextSpec] = None


class LineGraphLayer(LayerBase, Bound):
    type: Literal["linegraph"]
    at: At
    size: Size
    history: int = Field(default=60, ge=2, le=MAX_HISTORY)
    autoscale: bool = False
    stroke: Stroke = Stroke(width=2, fill="#50c8ff", cap="round", join="round")
    under: OptionalFill = Field(default=None, description="fill beneath the line")
    baseline: Optional[Color] = None


Layer = Annotated[
    Union[RectLayer, ImageLayer, TextLayer, BarLayer, RadialLayer, LineGraphLayer],
    Field(discriminator="type"),
]
