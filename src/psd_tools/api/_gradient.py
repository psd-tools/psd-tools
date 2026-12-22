"""Gradient descriptors as :py:class:`~psd_tools.api.paint.Gradient`."""

from __future__ import annotations

import copy
import math
from typing import Any

import attrs

from psd_tools.api._descriptor import get_descriptor, get_scalar, set_scalar, set_text
from psd_tools.api._paint import blank_color, read_color, write_color
from psd_tools.api.paint import ColorStop, Gradient, OpacityStop, StopKind
from psd_tools.constants import ColorMode, GradientType
from psd_tools.psd.descriptor import (
    Descriptor,
    Double,
    Enumerated,
    Integer,
    IntegerElement,
    List,
    String,
    StringElement,
    UnitFloat,
)
from psd_tools.terminology import Enum, Key, Unit

_KINDS: dict[bytes, StopKind] = {
    Enum.UserStop: "user",
    Enum.ForegroundColor: "foreground",
    Enum.BackgroundColor: "background",
}
_CODES = {kind: code for code, kind in _KINDS.items()}
_SCALE = 4096.0
_SHAPES = ("Linear", "Radial", "Angle", "Reflected", "Diamond")
# A fill layer's key; effects use `gs99`, which Photoshop ignores here.
_METHOD_KEY = b"gradientsInterpolationMethod"
_METHODS = {
    "Classic": b"Gcls",
    "Perceptual": b"Perc",
    "Linear": b"Lnr ",
    "Smooth": b"Smoo",
}


def _unit(value: float) -> float:
    return min(1.0, max(0.0, value)) if math.isfinite(value) else 0.0


def _location(stop: Descriptor) -> float:
    return _unit(get_scalar(stop, b"Lctn", float, 0.0) / _SCALE)


def _midpoint(stop: Descriptor) -> float:
    return _unit(get_scalar(stop, b"Mdpn", float, 50.0) / 100.0)


def _stops(grad: Descriptor, key: bytes) -> list[Descriptor] | None:
    """Return the stop descriptors under *key*, sorted by location as the value is."""
    stops = grad.get(key)
    if not isinstance(stops, List) or not all(isinstance(s, Descriptor) for s in stops):
        return None
    return sorted(stops, key=_location)


def _is_noise(grad: Descriptor) -> bool:
    return getattr(grad.get(b"GrdF"), "enum", None) == Enum.ColorNoise


def _kind(stop: Descriptor) -> StopKind:
    return _KINDS.get(getattr(stop.get(b"Type"), "enum", b""), "user")


def read_gradient(data: Descriptor | None) -> Gradient | None:
    """Read the gradient in ``data[b"Grad"]``.

    Returns ``None`` for a noise gradient or one with no readable stop lists. A
    value outside its range is limited, the stops are sorted by location, and a stop
    of an unknown kind is a user stop.
    """
    grad = get_descriptor(data, b"Grad")
    if grad is None or _is_noise(grad):
        return None
    color_stops, opacity_stops = _stops(grad, b"Clrs"), _stops(grad, b"Trns")
    if color_stops is None or opacity_stops is None:
        return None
    try:
        colors = []
        for stop in color_stops:
            kind = _kind(stop)
            color = read_color(stop) if kind == "user" else None
            if kind == "user" and color is None:
                return None
            colors.append(ColorStop(_location(stop), color, _midpoint(stop), kind))
        opacities = [
            OpacityStop(
                _location(stop),
                _unit(get_scalar(stop, b"Opct", float, 100.0) / 100.0),
                _midpoint(stop),
            )
            for stop in opacity_stops
        ]
        name = grad.get(b"Nm  ")
        return Gradient(
            colors,
            opacities,
            _unit(get_scalar(grad, b"Intr", float, _SCALE) / _SCALE),
            name.value.rstrip("\x00") if isinstance(name, StringElement) else "",
        )
    except (TypeError, ValueError):
        return None


def _put(
    data: Descriptor,
    key: bytes,
    wanted: float,
    read: float,
    scale: float,
    default: float,
    make: Any,
    quantize: bool = False,
) -> None:
    """Store the fraction *wanted* at *key* unless the element already reads as it.

    A key the file leaves out is added only for a non-default value.
    """
    if wanted == read:
        return
    stored = wanted * scale
    if quantize:
        stored = round(stored)
    raw = data.get(key)
    if raw is None:
        if stored != default:
            data[key] = make(stored)
    else:
        set_scalar(data, key, stored, int if isinstance(raw, IntegerElement) else float)


def _put_position(stop: Descriptor, location: float, midpoint: float) -> None:
    _put(stop, b"Lctn", location, _location(stop), _SCALE, 0, Integer, True)
    _put(stop, b"Mdpn", midpoint, _midpoint(stop), 100.0, 50, Integer, True)


def _stage_stops(source: list[Descriptor], count: int) -> list[Descriptor]:
    """Copy the first *count* stops, extending by copies of the last one."""
    staged = [copy.deepcopy(s) for s in source[:count]]
    while len(staged) < count:
        staged.append(copy.deepcopy(staged[-1]))
    return staged


def write_gradient(color_mode: ColorMode, data: Descriptor | None, value: Any) -> None:
    """Write *value* into the gradient at ``data[b"Grad"]`` in place.

    Stops pair with the stored ones in location order. A stop that survives keeps
    its unknown keys and element types, an added stop is copied from the one before
    it, a removed stop is dropped, a value the stop already reads as is left untouched,
    and a key the file leaves out is added only for a non-default value. The stored
    stops end up in location order. A colour is written as :py:func:`~psd_tools.api._paint.write_color` does, and a user stop that holds none gets one of the document's class. Call it
    straight from the setter, as ``write_color`` asks. Raises ``TypeError`` for a
    value that is not a :py:class:`~psd_tools.api.paint.Gradient` and ``ValueError``
    for a layer with no custom gradient to update or a colour the document cannot
    hold. Nothing is written when an error is raised.
    """
    if not isinstance(value, Gradient):
        raise TypeError(f"Cannot write {value!r} as a gradient")
    grad = get_descriptor(data, b"Grad")
    if grad is None or _is_noise(grad):
        raise ValueError("The layer has no custom gradient to update")
    if value == read_gradient(data):
        return
    color_stops, opacity_stops = _stops(grad, b"Clrs"), _stops(grad, b"Trns")
    if not color_stops or not opacity_stops:
        raise ValueError("The layer has no gradient stops to update")
    wanted = value.opacities or ()
    colors = _stage_stops(color_stops, len(value.colors))
    opacities = _stage_stops(opacity_stops, len(wanted))
    name = grad.get(b"Nm  ")
    if name is not None and not isinstance(name, StringElement) and value.name:
        raise ValueError("The gradient's name is not text")
    for stop, item in zip(colors, value.colors, strict=True):
        _put_position(stop, item.location, item.midpoint)
        if _kind(stop) != item.kind:
            current = stop.get(b"Type")
            if isinstance(current, Enumerated):
                current.enum = _CODES[item.kind]
            else:
                stop[b"Type"] = Enumerated(b"Clry", _CODES[item.kind])
        if item.color is None:
            continue
        if not isinstance(stop.get(Key.Color), Descriptor):
            stop[Key.Color] = blank_color(color_mode)
        write_color(color_mode, stop, item.color, frames=1)
    for stop, level in zip(opacities, wanted, strict=True):
        _put_position(stop, level.location, level.midpoint)
        read = _unit(get_scalar(stop, b"Opct", float, 100.0) / 100.0)
        _put(stop, b"Opct", level.opacity, read, 100.0, 100.0, _percent)
    scalars = copy.deepcopy(grad)
    read = _unit(get_scalar(grad, b"Intr", float, _SCALE) / _SCALE)
    _put(scalars, b"Intr", value.smoothness, read, _SCALE, _SCALE, Double)
    if isinstance(name, StringElement):
        set_text(scalars, b"Nm  ", value.name)
    elif value.name:
        scalars[b"Nm  "] = String(value.name + "\x00")
    grad[b"Clrs"][:] = _commit(color_stops, colors)
    grad[b"Trns"][:] = _commit(opacity_stops, opacities)
    for key in (b"Intr", b"Nm  "):
        if key in scalars:
            grad[key] = _sync(grad[key], scalars[key]) if key in grad else scalars[key]


def _commit(stored: list[Descriptor], staged: list[Descriptor]) -> list[Descriptor]:
    """Return the stop list: stored stops brought up to date, then the added ones."""
    kept = [_sync(old, new) for old, new in zip(stored, staged, strict=False)]
    return kept + staged[len(kept) :]


def _sync(target: Any, source: Any) -> Any:
    """Make *target* equal *source* in place where their types allow.

    Returns the object to keep: *target*, or *source* where *target* cannot be
    updated in place.
    """
    if type(target) is not type(source):
        return source
    if isinstance(target, Descriptor):
        target.classID = source.classID
        target.name = source.name
        for key in [k for k in target if k not in source]:
            del target[key]
        for key, item in source.items():
            target[key] = _sync(target[key], item) if key in target else item
    elif isinstance(target, List):
        if len(target) != len(source):
            return source
        target[:] = [_sync(a, b) for a, b in zip(target, source, strict=True)]
    elif attrs.has(type(target)):
        for field in attrs.fields(type(target)):
            setattr(target, field.name, getattr(source, field.name))
    else:
        return source
    return target


def _percent(stored: float) -> UnitFloat:
    return UnitFloat(stored, Unit.Percent)


def write_gradient_kind(data: Descriptor | None, value: Any) -> None:
    """Write the gradient kind at ``data[b"Type"]``.

    *value* is ``Linear``, ``Radial``, ``Angle``, ``Reflected`` or ``Diamond``. An
    existing element keeps its OSType and an absent one is added. Raises ``TypeError``
    for a non-``str``, and ``ValueError`` for any other name, a layer with no
    settings or a ``Type`` that is not an enumeration. Nothing is written then.
    """
    if not isinstance(value, str):
        raise TypeError(f"Cannot write {value!r} as a gradient kind")
    if value not in _SHAPES:
        raise ValueError(
            f"A gradient kind is one of {', '.join(_SHAPES)}, not {value!r}"
        )
    if data is None:
        raise ValueError("The layer has no settings")
    code = GradientType[value.upper()].value
    current = data.get(b"Type")
    if current is None:
        data[b"Type"] = Enumerated(b"GrdT", code)
    elif isinstance(current, Enumerated):
        current.enum = code
    else:
        raise ValueError("The layer's gradient kind is not an enumeration")


def read_interpolation_method(data: Descriptor | None) -> str | None:
    """Read the interpolation method, or `None` if absent or not a known one."""
    current = None if data is None else data.get(_METHOD_KEY)
    code = getattr(current, "enum", None)
    return next((name for name, value in _METHODS.items() if value == code), None)


def write_interpolation_method(data: Descriptor | None, value: Any) -> None:
    """Write the interpolation method of a gradient fill layer.

    *value* is ``Classic``, ``Perceptual``, ``Linear`` or ``Smooth``. An existing
    element keeps its OSType and an absent one is added. Raises ``TypeError`` for a
    non-``str``, and ``ValueError`` for any other name, a layer with no settings or
    a stored method that is not an enumeration. Nothing is written then.
    """
    if not isinstance(value, str):
        raise TypeError(f"Cannot write {value!r} as an interpolation method")
    if value not in _METHODS:
        raise ValueError(
            f"An interpolation method is one of {', '.join(_METHODS)}, not {value!r}"
        )
    if data is None:
        raise ValueError("The layer has no settings")
    current = data.get(_METHOD_KEY)
    if current is None:
        data[_METHOD_KEY] = Enumerated(
            b"gradientInterpolationMethodType", _METHODS[value]
        )
    elif isinstance(current, Enumerated):
        current.enum = _METHODS[value]
    else:
        raise ValueError("The layer's interpolation method is not an enumeration")
