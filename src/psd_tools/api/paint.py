"""Value types for colour, gradient and pattern.

A :py:class:`Color` is an immutable tuple of channels tagged with its colour space.
A :py:class:`Gradient` is colour stops and opacity stops with 0 to 1 positions.
A :py:class:`PatternRef` names a pattern record of the document.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from numbers import Real
from typing import Any, ClassVar, Literal, Self

from psd_tools.color_convert import (
    cmyk_to_rgb,
    gray_to_rgb,
    hsb_to_rgb,
    lab_to_rgb,
    rgb_to_cmyk,
    rgb_to_grayscale,
    rgb_to_hsb,
    rgb_to_lab,
)

__all__ = [
    "Book",
    "Color",
    "ColorStop",
    "Gradient",
    "OpacityStop",
    "PatternRef",
    "Space",
    "StopKind",
]

Space = Literal["rgb", "cmyk", "gray", "lab", "hsb"]
StopKind = Literal["user", "foreground", "background"]


@dataclass(frozen=True)
class Book:
    """Swatch book entry that names a spot colour."""

    book: str
    """Name of the swatch book."""
    name: str
    """Name of the colour in the book."""
    id: int
    """Numeric id of the book."""
    key: bytes
    """Key of the colour in the book."""

    def __post_init__(self) -> None:
        for label, value in (("book", self.book), ("name", self.name)):
            if not isinstance(value, str):
                raise TypeError(f"Book {label} must be str, not {value!r}")
            try:
                value.encode("utf-16-be")
            except UnicodeEncodeError:
                raise ValueError(f"Book {label} cannot be encoded as UTF-16") from None
        if isinstance(self.id, bool) or not isinstance(self.id, int):
            raise TypeError(f"Book id must be int, not {self.id!r}")
        if not -(2**31) <= self.id < 2**31:
            raise ValueError("The book id does not fit a 32-bit integer")
        if not isinstance(self.key, bytes):
            raise TypeError(f"Book key must be bytes, not {self.key!r}")


@dataclass(frozen=True)
class PatternRef:
    """Reference to a pattern record of the document, by name and id."""

    name: str
    """Display name of the pattern."""
    id: str
    """Identifier a layer uses to find the pattern."""

    def __post_init__(self) -> None:
        for label, value in (("name", self.name), ("id", self.id)):
            if not isinstance(value, str):
                raise TypeError(f"Pattern {label} must be str, not {value!r}")
            try:
                value.encode("utf-16-be")
            except UnicodeEncodeError:
                raise ValueError(
                    f"Pattern {label} cannot be encoded as UTF-16"
                ) from None


class Color(tuple):
    r"""
    Immutable colour: a tuple of float channels and the :py:attr:`space` they are in.

    Channel units by space:

    - ``rgb``: red, green, blue, each 0 to 1.
    - ``cmyk``: cyan, magenta, yellow, black as ink amount, each 0 to 1; 0 is no ink.
    - ``gray``: luminance 0 to 1; 1 is white.
    - ``lab``: L* 0 to 100, then a and b signed, nominally -128 to 127.
    - ``hsb``: hue in degrees 0 to 360, then saturation and brightness 0 to 1.

    A colour compares equal to the plain tuple of its channels, and to another
    colour of the same space and book. It has no alpha;
    opacity is a separate property wherever Photoshop has one.

    Conversion with :py:meth:`to` uses fixed formulas with no ICC profile, so
    the result can differ from Photoshop's, which follows the document's colour
    settings, and a round trip is not exact.
    """

    space: Space
    """Colour space of the channels."""
    book: Book | None
    """Swatch book entry when the colour is a spot colour, else `None`."""

    _LENGTHS: ClassVar[dict[str, int]] = {
        "rgb": 3,
        "cmyk": 4,
        "gray": 1,
        "lab": 3,
        "hsb": 3,
    }

    def __new__(
        cls, channels: Iterable[float], space: Space, book: Book | None = None
    ) -> Self:
        """Build a colour from *channels* in *space*; prefer the named constructors."""
        length = cls._LENGTHS.get(space)
        if length is None:
            raise ValueError(f"Unknown color space {space!r}")
        if isinstance(channels, (str, bytes)):
            raise TypeError(f"Cannot read {channels!r} as color channels")
        values: list[float] = []
        for item in channels:
            if isinstance(item, bool) or not isinstance(item, Real):
                raise TypeError(f"Cannot use {item!r} as a color channel")
            try:
                values.append(float(item))
            except OverflowError:
                raise ValueError("A color channel must be finite") from None
        if len(values) != length:
            raise ValueError(f"A {space} color needs {length} channels")
        if not all(v - v == 0 for v in values):
            raise ValueError("A color channel must be finite")
        if book is not None and not isinstance(book, Book):
            raise TypeError(f"Cannot use {book!r} as a swatch book entry")
        self = super().__new__(cls, values)
        object.__setattr__(self, "space", space)
        object.__setattr__(self, "book", book)
        return self

    @classmethod
    def rgb(cls, r: float, g: float, b: float) -> Self:
        """RGB colour, each channel 0 to 1."""
        return cls((r, g, b), "rgb")

    @classmethod
    def from_8bit(cls, r: int, g: int, b: int) -> Self:
        """RGB colour from channels 0 to 255."""
        return cls((r / 255.0, g / 255.0, b / 255.0), "rgb")

    @classmethod
    def cmyk(cls, c: float, m: float, y: float, k: float) -> Self:
        """CMYK colour as ink amounts, each 0 to 1."""
        return cls((c, m, y, k), "cmyk")

    @classmethod
    def gray(cls, value: float) -> Self:
        """Grey colour as luminance 0 to 1, where 1 is white."""
        return cls((value,), "gray")

    @classmethod
    def lab(cls, lightness: float, a: float, b: float) -> Self:
        """CIE L*a*b* colour in native units: L 0 to 100, a and b signed."""
        return cls((lightness, a, b), "lab")

    @classmethod
    def hsb(cls, hue: float, saturation: float, brightness: float) -> Self:
        """HSB colour: hue in degrees, saturation and brightness 0 to 1."""
        return cls((hue, saturation, brightness), "hsb")

    def to(self, space: Space) -> Color:
        """Return the colour in *space*; a conversion drops its :py:attr:`book`."""
        if space == self.space:
            return self
        if space not in self._LENGTHS:
            raise ValueError(f"Unknown color space {space!r}")
        rgb = tuple(min(1.0, max(0.0, v)) for v in _to_rgb(self))
        return _from_rgb(space, (rgb[0], rgb[1], rgb[2]))

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Color) and (
            other.space != self.space or other.book != self.book
        ):
            return False
        return tuple.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other

    __hash__ = tuple.__hash__

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("A Color is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("A Color is immutable")

    def __getnewargs__(self) -> tuple[Any, ...]:  # type: ignore[override]
        return (tuple(self), self.space, self.book)

    def __repr__(self) -> str:
        channels = ", ".join(repr(v) for v in self)
        return f"Color.{self.space}({channels})"


def _to_rgb(color: Color) -> tuple[float, float, float]:
    match color.space:
        case "rgb":
            return (color[0], color[1], color[2])
        case "cmyk":
            ink = tuple(min(1.0, max(0.0, v)) for v in color)
            return cmyk_to_rgb(ink[0], ink[1], ink[2], ink[3])
        case "gray":
            return gray_to_rgb(color[0])
        case "lab":
            return lab_to_rgb(*color)
        case _:
            return hsb_to_rgb(color[0] / 360.0, color[1], color[2])


def _from_rgb(space: str, rgb: tuple[float, float, float]) -> Color:
    match space:
        case "rgb":
            return Color(rgb, "rgb")
        case "cmyk":
            return Color(rgb_to_cmyk(*rgb), "cmyk")
        case "gray":
            return Color((rgb_to_grayscale(*rgb),), "gray")
        case "lab":
            return Color(rgb_to_lab(*rgb), "lab")
        case _:
            hue, saturation, brightness = rgb_to_hsb(*rgb)
            return Color((hue * 360.0, saturation, brightness), "hsb")


def _fraction(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{label} must be a number, not {value!r}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{label} must be between 0 and 1, not {value!r}") from None
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{label} must be between 0 and 1, not {value!r}")
    return number


@dataclass(frozen=True)
class ColorStop:
    """Colour of a gradient at one location."""

    location: float
    """Position along the gradient, 0 to 1."""
    color: Color | None
    """Colour at the stop; `None` for a foreground or background stop."""
    midpoint: float = 0.5
    """Where the blend towards the next stop is half done, 0 to 1 of the segment."""
    kind: StopKind = "user"
    """``user`` for the stored colour, or the ``foreground`` or ``background`` colour."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", _fraction(self.location, "A location"))
        object.__setattr__(self, "midpoint", _fraction(self.midpoint, "A midpoint"))
        if self.kind not in ("user", "foreground", "background"):
            raise ValueError(f"Unknown stop kind {self.kind!r}")
        if self.color is not None and not isinstance(self.color, Color):
            raise TypeError(f"A stop color must be a Color, not {self.color!r}")
        if (self.color is None) != (self.kind != "user"):
            raise ValueError("Only a user stop has a color, and it needs one")


@dataclass(frozen=True)
class OpacityStop:
    """Opacity of a gradient at one location."""

    location: float
    """Position along the gradient, 0 to 1."""
    opacity: float
    """Opacity at the stop, 0 to 1."""
    midpoint: float = 0.5
    """Where the blend towards the next stop is half done, 0 to 1 of the segment."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", _fraction(self.location, "A location"))
        object.__setattr__(self, "opacity", _fraction(self.opacity, "An opacity"))
        object.__setattr__(self, "midpoint", _fraction(self.midpoint, "A midpoint"))


def _check_stops(stops: tuple[Any, ...], kind: type, label: str) -> None:
    if len(stops) < 2:
        raise ValueError(f"A gradient needs at least two {label} stops")
    if not all(isinstance(s, kind) for s in stops):
        raise TypeError(f"Every {label} stop must be a {kind.__name__}")
    if any(b.location < a.location for a, b in itertools.pairwise(stops)):
        raise ValueError(f"The {label} stops must be sorted by location")
    if stops[0].location != 0.0 or stops[-1].location != 1.0:
        raise ValueError(f"The {label} stops must start at 0 and end at 1")


@dataclass(frozen=True)
class Gradient:
    """
    Colour stops and opacity stops of a gradient.

    The two lists are separate, as in the file. Stops are sorted by location, equal
    locations make a hard edge, and the first and last are at 0 and 1. A file stores
    a location in 1/4096 steps and a midpoint in whole percent, so values read back
    from a written gradient are rounded to those. Photoshop's limits on the number
    of stops and on a midpoint are not checked. How the colours are interpolated
    belongs to the layer, not to the gradient.
    """

    colors: Sequence[ColorStop]
    """Colour stops, at least two."""
    opacities: Sequence[OpacityStop] | None = None
    """Opacity stops, at least two; give `None` for fully opaque, which reads back as two stops."""
    smoothness: float = 1.0
    """Smoothness of the ramp, 0 to 1."""
    name: str = ""
    """Display name of the gradient."""

    def __post_init__(self) -> None:
        if isinstance(self.colors, (str, bytes)) or isinstance(
            self.opacities, (str, bytes)
        ):
            raise TypeError("Gradient stops must be a list of stops")
        colors = tuple(self.colors)
        opacities = (
            (OpacityStop(0.0, 1.0), OpacityStop(1.0, 1.0))
            if self.opacities is None
            else tuple(self.opacities)
        )
        _check_stops(colors, ColorStop, "color")
        _check_stops(opacities, OpacityStop, "opacity")
        object.__setattr__(self, "colors", colors)
        object.__setattr__(self, "opacities", opacities)
        object.__setattr__(self, "smoothness", _fraction(self.smoothness, "Smoothness"))
        if not isinstance(self.name, str):
            raise TypeError(f"A gradient name must be str, not {self.name!r}")
        try:
            self.name.encode("utf-16-be")
        except UnicodeEncodeError:
            raise ValueError("A gradient name cannot be encoded as UTF-16") from None

    @classmethod
    def from_colors(cls, colors: Iterable[Color], name: str = "") -> Self:
        """Opaque gradient with *colors* spaced evenly from 0 to 1."""
        items = list(colors)
        if len(items) < 2:
            raise ValueError("A gradient needs at least two colors")
        last = len(items) - 1
        return cls([ColorStop(i / last, c) for i, c in enumerate(items)], name=name)
