"""Colour descriptors as plain document-mode tuples, shared by the fill layers."""

from __future__ import annotations

from collections.abc import Mapping
from numbers import Real
from typing import Any

from psd_tools.api._descriptor import clamp, is_finite, set_scalar
from psd_tools.constants import ColorMode
from psd_tools.psd.descriptor import BooleanElement, Descriptor, IntegerElement
from psd_tools.terminology import Key, Klass

_UNIT = (0.0, 1.0)
_SPOT_KEYS = (b"Bk  ", b"Nm  ", b"bookID", b"bookKey")

# Descriptor class, document mode and the keys a native write fills in order.
_NATIVE: dict[tuple[bytes, ColorMode], tuple[Any, ...]] = {
    (Klass.RGBColor, ColorMode.RGB): (Key.Red, Key.Green, Key.Blue),
    (Klass.CMYKColor, ColorMode.CMYK): (Key.Cyan, Key.Magenta, Key.Yellow, Key.Black),
    (Klass.Grayscale, ColorMode.GRAYSCALE): (Key.Gray,),
    (Klass.LabColor, ColorMode.LAB): (Key.Luminance, Key.A, Key.B),
}
_RGB_FLOAT_KEYS = (Key.RedFloat, Key.GreenFloat, Key.BlueFloat)


def read_color(color_mode: ColorMode, data: Descriptor | None) -> tuple | None:
    """Read the colour in ``data[b"Clr "]`` as the document's colour channels.

    Values are 0 to 1 and a CMYK value counts the ink left, as
    ``PSDImage.background_color`` does. Returns ``None`` when there is no
    readable colour.
    """
    from psd_tools.composite.paint import _get_color  # noqa: PLC0415

    if data is None:
        return None
    try:
        return tuple(_get_color(color_mode, data))
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None


def _native_values(klass: bytes, value: tuple) -> tuple[float, ...]:
    if klass == Klass.CMYKColor:
        return tuple((1.0 - v) * 100.0 for v in value)
    if klass == Klass.Grayscale:
        return ((1.0 - value[0]) * 100.0,)
    if klass == Klass.LabColor:
        return (value[0] * 100.0, value[1] * 255.0 - 128.0, value[2] * 255.0 - 128.0)
    return tuple(v * 255.0 for v in value)


def write_color(color_mode: ColorMode, data: Descriptor | None, value: Any) -> None:
    """Write *value* into the colour descriptor at ``data[b"Clr "]`` in place.

    Call it straight from the setter: the clamp warning points at the setter's
    caller. A value outside 0 to 1 is limited with a ``UserWarning``. The colour
    keeps its class, so a document mode that class cannot hold raises
    ``ValueError``, as does a missing colour or a value of the wrong length or
    type. A spot colour's book keys are removed, as the swatch no longer names
    the colour. Nothing is written when an error is raised.
    """
    color = None if data is None else data.get(Key.Color)
    if not isinstance(color, Descriptor):
        raise ValueError("The layer has no color")
    keys = _NATIVE.get((color.classID, color_mode))
    if keys is None:
        raise ValueError(
            f"Cannot write a color of class {color.classID!r} in {color_mode.name}"
        )
    if keys[0] == Key.Red and Key.Red not in color:
        keys = _RGB_FLOAT_KEYS
    if isinstance(value, (str, bytes, set, frozenset, Mapping)) or not hasattr(
        value, "__len__"
    ):
        raise TypeError(f"Cannot write {value!r} as a color")
    if len(value) != len(keys):
        raise ValueError(f"A {color_mode.name} color needs {len(keys)} values")
    for item in value:
        if isinstance(item, bool) or not isinstance(item, Real):
            raise TypeError(f"Cannot write {item!r} as a color value")
        if not is_finite(item):
            raise ValueError(f"Cannot write {item!r} as a color value")
    limited = []
    for item in value:  # a loop, not a generator: clamp's warning counts frames
        limited.append(clamp(item, _UNIT, "color"))
    values = tuple(limited)
    if values == read_color(color_mode, data):
        return
    native = (
        values if keys == _RGB_FLOAT_KEYS else _native_values(color.classID, values)
    )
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
