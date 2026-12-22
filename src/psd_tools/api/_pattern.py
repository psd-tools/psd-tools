"""Pattern fill settings as plain values, shared by the fill layers."""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable
from decimal import Decimal
from numbers import Real
from typing import Any

from psd_tools.api._descriptor import get_descriptor, set_scalar, set_text
from psd_tools.api.paint import PatternRef
from psd_tools.psd.descriptor import (
    Bool,
    Descriptor,
    Double,
    StringElement,
    UnitFloat,
)
from psd_tools.terminology import Unit

_PHASE = b"phase"


def read_pattern(data: Descriptor | None) -> PatternRef | None:
    """Read ``data[b"Ptrn"]``, or ``None`` when there is no readable reference."""
    ref = get_descriptor(data, b"Ptrn")
    name, ident = (None if ref is None else ref.get(k) for k in (b"Nm  ", b"Idnt"))
    if not isinstance(name, StringElement) or not isinstance(ident, StringElement):
        return None
    try:
        return PatternRef(name.value.rstrip("\x00"), ident.value.rstrip("\x00"))
    except (TypeError, ValueError):
        return None


def write_pattern(
    known: Iterable[PatternRef], data: Descriptor | None, value: Any
) -> None:
    """Point ``data[b"Ptrn"]`` at *value*, naming it as the document does.

    Raises ``TypeError`` for a non-``PatternRef`` and ``ValueError`` for an id not in
    *known* or a layer with no pattern reference to update. Nothing is written then.
    """
    if not isinstance(value, PatternRef):
        raise TypeError(f"Cannot write {value!r} as a pattern")
    record = next((r for r in known if r.id == value.id), None)
    if record is None:
        raise ValueError(f"The document has no pattern with id {value.id!r}")
    ref = get_descriptor(data, b"Ptrn")
    if ref is None or not all(
        isinstance(ref.get(k), StringElement) for k in (b"Nm  ", b"Idnt")
    ):
        raise ValueError("The layer has no pattern to update")
    set_text(ref, b"Nm  ", record.name)
    set_text(ref, b"Idnt", record.id)


def _number(value: Any, label: str) -> float:
    if not isinstance(value, Real) or isinstance(value, bool):
        raise TypeError(f"Cannot write {value!r} as {label}")
    try:
        number = float(value)
    except OverflowError:  # an integer past binary64
        number = float("inf")
    if not math.isfinite(number):
        raise ValueError(f"Cannot write {value!r} as {label}")
    return number


def _require(data: Descriptor | None) -> Descriptor:
    if data is None:
        raise ValueError("The layer has no settings")
    return data


def _put(
    data: Descriptor, key: bytes, stored: float, unit: Unit, default: float | None
) -> None:
    if key in data:
        set_scalar(data, key, stored, float)
    elif stored != default:  # Photoshop leaves a default out
        data[key] = UnitFloat(stored, unit)


def write_scale(data: Descriptor | None, value: Any) -> None:
    """Write a scale given as a fraction above zero, stored as percent."""
    number = _number(value, "a scale")
    if number <= 0:
        raise ValueError(f"A scale must be above zero, not {value!r}")
    percent = _number(float(Decimal(repr(number)) * 100), "a scale")
    _put(_require(data), b"Scl ", percent, Unit.Percent, 100.0)


def write_angle(
    data: Descriptor | None, value: Any, default: float | None = 0.0
) -> None:
    """Write an angle in degrees.

    An absent key is left out when the angle equals *default*, and always added
    when *default* is ``None``.
    """
    _put(_require(data), b"Angl", _number(value, "an angle"), Unit.Angle, default)


def write_linked(data: Descriptor | None, value: Any) -> None:
    """Write whether the tiling follows the layer, as ``Algn``."""
    if not isinstance(value, bool):
        raise TypeError(f"Cannot write {value!r} as a bool")
    data = _require(data)
    if b"Algn" in data:
        set_scalar(data, b"Algn", value, bool)
    elif not value:  # Photoshop leaves the default, True, out
        data[b"Algn"] = Bool(False)


def write_phase(data: Descriptor | None, value: Any) -> None:
    """Write the tiling offset in pixels as ``(horizontal, vertical)``."""
    if (
        isinstance(value, (str, bytes))
        or not hasattr(value, "__len__")
        or len(value) != 2
    ):
        raise TypeError(f"Cannot write {value!r} as a phase")
    horizontal, vertical = (_number(v, "a phase") for v in value)
    data = _require(data)
    phase = data.get(_PHASE)
    if phase is None:
        if horizontal or vertical:
            created = Descriptor(classID=b"Pnt ")
            created[b"Hrzn"] = Double(horizontal)
            created[b"Vrtc"] = Double(vertical)
            data[_PHASE] = created
        return
    if not isinstance(phase, Descriptor):
        raise ValueError("The layer's phase is not a descriptor")
    wanted = ((b"Hrzn", horizontal), (b"Vrtc", vertical))
    staged = copy.deepcopy(phase)  # a bad second element must not leave the first moved
    for key, number in wanted:
        if key in staged:
            set_scalar(staged, key, number, float)
    for key, number in wanted:
        if key in phase:
            set_scalar(phase, key, number, float)
        else:
            phase[key] = Double(number)
