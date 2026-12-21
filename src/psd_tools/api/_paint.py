"""Colour descriptors as :py:class:`~psd_tools.api.paint.Color`, shared by the fill layers."""

from __future__ import annotations

from collections.abc import Mapping
from numbers import Real
from typing import Any

from psd_tools.api._descriptor import clamp, set_scalar
from psd_tools.api.paint import Book, Color, Space
from psd_tools.color_convert import _clamp
from psd_tools.constants import ColorMode
from psd_tools.psd.descriptor import (
    BooleanElement,
    Descriptor,
    Double,
    Integer,
    IntegerElement,
    RawData,
    String,
)
from psd_tools.terminology import Key, Klass

_SPOT_KEYS = (b"Bk  ", b"Nm  ", b"bookID", b"bookKey")

# Descriptor class, document mode and the keys a native write fills in order.
_NATIVE: dict[tuple[bytes, ColorMode], tuple[Any, ...]] = {
    (Klass.RGBColor, ColorMode.RGB): (Key.Red, Key.Green, Key.Blue),
    (Klass.CMYKColor, ColorMode.CMYK): (Key.Cyan, Key.Magenta, Key.Yellow, Key.Black),
    (Klass.Grayscale, ColorMode.GRAYSCALE): (Key.Gray,),
    (Klass.LabColor, ColorMode.LAB): (Key.Luminance, Key.A, Key.B),
}
_RGB_FLOAT_KEYS = (Key.RedFloat, Key.GreenFloat, Key.BlueFloat)
_SPACES: dict[bytes, Space] = {
    Klass.RGBColor: "rgb",
    Klass.CMYKColor: "cmyk",
    Klass.Grayscale: "gray",
    Klass.LabColor: "lab",
    Klass.HSBColor: "hsb",
}
_MODE_SPACES: dict[ColorMode, Space] = {
    ColorMode.RGB: "rgb",
    ColorMode.CMYK: "cmyk",
    ColorMode.GRAYSCALE: "gray",
    ColorMode.LAB: "lab",
}
_UNIT = (0.0, 1.0)
_LAB_BOUNDS = ((0.0, 100.0), (-128.0, 127.0), (-128.0, 127.0))


def _text(element: Any) -> str | None:
    value = getattr(element, "value", None)
    return value.rstrip("\x00") if isinstance(value, str) else None


def _read_book(color: Descriptor) -> Book | None:
    book, name = _text(color.get(b"Bk  ")), _text(color.get(b"Nm  "))
    number, key = color.get(b"bookID"), color.get(b"bookKey")
    if book is None or name is None:
        return None
    if not isinstance(getattr(number, "value", None), int) or not isinstance(
        getattr(key, "value", None), bytes
    ):
        return None
    try:
        return Book(book, name, number.value, key.value)
    except (TypeError, ValueError):
        return None


def read_color(data: Descriptor | None) -> Color | None:
    """Read the colour in ``data[b"Clr "]`` in the colour class it is stored in.

    Returns ``None`` when there is no readable colour.
    """
    color = None if data is None else data.get(Key.Color)
    if not isinstance(color, Descriptor):
        return None
    space = _SPACES.get(color.classID)
    try:
        if space == "rgb":
            rgb_keys = (Key.Red, Key.Green, Key.Blue)
            if Key.Red in color:
                keys, scale = rgb_keys, 255.0
            else:
                keys, scale = _RGB_FLOAT_KEYS, 1.0
            channels = [_clamp(float(color[k]) / scale, 0.0, 1.0) for k in keys]
        elif space == "cmyk":
            ink = (Key.Cyan, Key.Magenta, Key.Yellow, Key.Black)
            channels = [_clamp(float(color[k]) / 100.0, 0.0, 1.0) for k in ink]
        elif space == "gray":
            channels = [_clamp((100.0 - float(color[Key.Gray])) / 100.0, 0.0, 1.0)]
        elif space == "lab":
            raw = (float(color[k]) for k in (Key.Luminance, Key.A, Key.B))
            channels = [_clamp(v, *b) for v, b in zip(raw, _LAB_BOUNDS, strict=True)]
        elif space == "hsb":
            channels = [
                float(color[Key.Hue]) % 360.0,
                _clamp(float(color[Key.Saturation]) / 100.0, 0.0, 1.0),
                _clamp(float(color[Key.Brightness]) / 100.0, 0.0, 1.0),
            ]
        else:
            return None
        return Color(channels, space or "rgb", _read_book(color))
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None


def blank_color(color_mode: ColorMode) -> Descriptor:
    """Return a zeroed colour descriptor of the class *color_mode* stores."""
    for (klass, mode), keys in _NATIVE.items():
        if mode == color_mode:
            color = Descriptor(classID=klass)
            for key in keys:
                color[key] = Double(0.0)
            return color
    raise ValueError(f"Cannot write a color in {color_mode.name}")


def _native_values(space: Space, value: Color) -> tuple[float, ...]:
    if space == "cmyk":
        return tuple(v * 100.0 for v in value)
    if space == "gray":
        return ((1.0 - value[0]) * 100.0,)
    if space == "lab":
        return tuple(value)
    return tuple(v * 255.0 for v in value)


def _as_color(color_mode: ColorMode, value: Any) -> Color:
    if isinstance(value, Color):
        return value
    if isinstance(value, (str, bytes, set, frozenset, Mapping)) or not hasattr(
        value, "__len__"
    ):
        raise TypeError(f"Cannot write {value!r} as a color")
    return Color(value, _MODE_SPACES[color_mode])


def write_color(
    color_mode: ColorMode, data: Descriptor | None, value: Any, frames: int = 0
) -> None:
    """Write *value* into the colour descriptor at ``data[b"Clr "]`` in place.

    Call it straight from the setter: the clamp warning points at the setter's
    caller. A :py:class:`~psd_tools.api.paint.Color` in any space is converted to
    the stored class, and a plain tuple is read in the document's space. A value
    outside the range of its space is limited with a ``UserWarning``. The colour
    keeps its class, so a document mode that class cannot hold raises
    ``ValueError``, as does a missing colour or a value of the wrong length or
    type. A spot colour's book keys are removed unless *value* carries a
    :py:class:`~psd_tools.api.paint.Book`. Nothing is written when an error is
    raised. *frames* counts the helper frames between the setter and this call.
    """
    color = None if data is None else data.get(Key.Color)
    if not isinstance(color, Descriptor):
        raise ValueError("The layer has no color")
    keys = _NATIVE.get((color.classID, color_mode))
    if keys is None:
        raise ValueError(
            f"Cannot write a color of class {color.classID!r} in {color_mode.name}"
        )
    space = _MODE_SPACES[color_mode]
    if keys[0] == Key.Red and Key.Red not in color:
        keys = _RGB_FLOAT_KEYS
    source = _as_color(color_mode, value)
    converted = source.to(space)
    if space == "lab":
        limited = []  # a loop, not a generator: clamp's warning counts frames
        for item, bounds in zip(converted, _LAB_BOUNDS, strict=True):
            limited.append(clamp(item, bounds, "color", frames))
    else:
        limited = []
        for item in converted:
            limited.append(clamp(item, _UNIT, "color", frames))
    values = Color(limited, space, source.book)
    current = read_color(data)
    if (
        current is not None
        and tuple(values) == tuple(current)
        and (not isinstance(value, Color) or values.book == current.book)
    ):
        return
    native = tuple(values) if keys == _RGB_FLOAT_KEYS else _native_values(space, values)
    for key in keys:
        element = color.get(key)
        if isinstance(element, (BooleanElement, IntegerElement)) or not isinstance(
            getattr(element, "value", None), Real
        ):
            raise ValueError(f"The color has no float value at {key!r}")
    for key, number in zip(keys, native, strict=True):
        set_scalar(color, key, number, float)
    for key in _SPOT_KEYS:
        color.pop(key, None)
    if values.book is not None:
        color[b"Bk  "] = String(values.book.book + "\x00")
        color[b"Nm  "] = String(values.book.name + "\x00")
        color[b"bookID"] = Integer(values.book.id)
        color[b"bookKey"] = RawData(values.book.key)
