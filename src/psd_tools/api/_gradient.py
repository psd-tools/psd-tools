"""Gradient descriptors as :py:class:`~psd_tools.api.paint.Gradient`."""

from __future__ import annotations

import copy
import math
from typing import Any

from psd_tools.api._descriptor import get_descriptor, get_scalar, set_scalar, set_text
from psd_tools.api._paint import blank_color, read_color, write_color
from psd_tools.api.paint import ColorStop, Gradient, OpacityStop, StopKind
from psd_tools.constants import ColorMode
from psd_tools.psd.descriptor import (
    Descriptor,
    Double,
    Enumerated,
    Integer,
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
    value outside its range is limited, the stops are sorted by location, the
    first and last are moved to 0 and 1, and a stop of an unknown kind is a user stop.
    """
    grad = get_descriptor(data, b"Grad")
    if grad is None or _is_noise(grad):
        return None
    color_stops, opacity_stops = _stops(grad, b"Clrs"), _stops(grad, b"Trns")
    if color_stops is None or opacity_stops is None:
        return None
    if len(color_stops) < 2 or len(opacity_stops) < 2:
        return None
    ends = (0.0, 1.0)
    try:
        colors, opacities = [], []
        for i, stop in enumerate(color_stops):
            kind = _kind(stop)
            color = read_color(stop) if kind == "user" else None
            if kind == "user" and color is None:
                return None
            at = ends[0] if i == 0 else ends[1] if i == len(color_stops) - 1 else None
            colors.append(
                ColorStop(
                    _location(stop) if at is None else at, color, _midpoint(stop), kind
                )
            )
        for i, stop in enumerate(opacity_stops):
            at = ends[0] if i == 0 else ends[1] if i == len(opacity_stops) - 1 else None
            opacity = _unit(get_scalar(stop, b"Opct", float, 100.0) / 100.0)
            opacities.append(
                OpacityStop(
                    _location(stop) if at is None else at, opacity, _midpoint(stop)
                )
            )
        name = grad.get(b"Nm  ")
        return Gradient(
            colors,
            opacities,
            _unit(get_scalar(grad, b"Intr", float, _SCALE) / _SCALE),
            name.value.rstrip("\x00") if isinstance(name, StringElement) else "",
        )
    except (TypeError, ValueError):
        return None


def _put_integer(stop: Descriptor, key: bytes, stored: int, default: int) -> None:
    if key in stop:
        if get_scalar(stop, key, int, None) != stored:
            set_scalar(stop, key, stored, int)
    elif stored != default:
        stop[key] = Integer(stored)


def _put_float(
    data: Descriptor, key: bytes, stored: float, default: float, same: bool
) -> None:
    if key in data:
        if not same:
            set_scalar(data, key, stored, float)
    elif stored != default:
        data[key] = (
            UnitFloat(stored, Unit.Percent) if key == b"Opct" else Double(stored)
        )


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
    stops end up in location order. A colour is written as :py:func:`~psd_tools.api._paint.write_color`
    does, and a user stop that holds none gets one of the document's class. Call it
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
    color_stops, opacity_stops = _stops(grad, b"Clrs"), _stops(grad, b"Trns")
    if not color_stops or not opacity_stops:
        raise ValueError("The layer has no gradient stops to update")
    colors = _stage_stops(color_stops, len(value.colors))
    opacities = _stage_stops(opacity_stops, len(value.opacities or ()))
    for stop, item in zip(colors, value.colors, strict=True):
        _put_integer(stop, b"Lctn", round(item.location * _SCALE), 0)
        _put_integer(stop, b"Mdpn", round(item.midpoint * 100.0), 50)
        current = stop.get(b"Type")
        if not isinstance(current, Enumerated):
            stop[b"Type"] = Enumerated(b"Clry", _CODES[item.kind])
        elif _kind(stop) != item.kind:
            current.enum = _CODES[item.kind]
        if item.color is None:
            continue
        if not isinstance(stop.get(Key.Color), Descriptor):
            stop[Key.Color] = blank_color(color_mode)
        write_color(color_mode, stop, item.color, frames=1)
    for stop, level in zip(opacities, value.opacities or (), strict=True):
        _put_integer(stop, b"Lctn", round(level.location * _SCALE), 0)
        _put_integer(stop, b"Mdpn", round(level.midpoint * 100.0), 50)
        read = _unit(get_scalar(stop, b"Opct", float, 100.0) / 100.0)
        _put_float(stop, b"Opct", level.opacity * 100.0, 100.0, read == level.opacity)
    stored = _unit(get_scalar(grad, b"Intr", float, _SCALE) / _SCALE)
    scalars = copy.deepcopy(grad)
    _put_float(
        scalars, b"Intr", value.smoothness * _SCALE, _SCALE, stored == value.smoothness
    )
    if isinstance(scalars.get(b"Nm  "), StringElement):
        set_text(scalars, b"Nm  ", value.name)
    elif value.name:
        scalars[b"Nm  "] = String(value.name + "\x00")
    grad[b"Clrs"][:] = colors
    grad[b"Trns"][:] = opacities
    for key in (b"Intr", b"Nm  "):
        if key not in scalars:
            continue
        if key in grad:
            grad[key].value = scalars[key].value
        else:
            grad[key] = scalars[key]
