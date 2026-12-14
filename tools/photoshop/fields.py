"""Field validators shared by the spec and its effects."""

from __future__ import annotations

import math
from typing import Any


class SpecError(ValueError):
    """The spec is malformed or cannot be authored safely."""


# ExtendScript stringIDs of the blend modes.
BLEND_MODES = frozenset(
    {
        "normal",
        "dissolve",
        "darken",
        "multiply",
        "colorBurn",
        "linearBurn",
        "darkerColor",
        "lighten",
        "screen",
        "colorDodge",
        "linearDodge",
        "lighterColor",
        "overlay",
        "softLight",
        "hardLight",
        "vividLight",
        "linearLight",
        "pinLight",
        "hardMix",
        "difference",
        "exclusion",
        "blendSubtraction",
        "blendDivide",
        "hue",
        "saturation",
        "color",
        "luminosity",
    }
)


def no_unknown(obj: dict[str, Any], allowed: set[str], where: str) -> None:
    """Reject keys outside ``allowed``."""
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise SpecError(f"{where}: unknown keys {unknown}")


def require(obj: dict[str, Any], key: str, kind: type, where: str) -> Any:
    """Return ``obj[key]``, which must be a ``kind`` and not a bool."""
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, kind):
        raise SpecError(f"{where}: {key!r} must be {kind.__name__}")
    return value


def pair(value: Any, where: str) -> list[int]:
    """Return ``value`` as a pair of integers."""
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    ):
        raise SpecError(f"{where} must be a pair of integers")
    return list(value)


def color(value: Any, where: str) -> list[int]:
    """Return ``value`` as ``[r, g, b]`` of 0-255 integers."""
    if (
        not isinstance(value, list)
        or len(value) != 3
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        or not all(0 <= v <= 255 for v in value)
    ):
        raise SpecError(f"{where} must be [r, g, b] of 0-255 integers")
    return list(value)


def number(value: Any, where: str) -> None:
    """Require a finite int or float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError(f"{where} must be a number")
    # An int is finite however large; `isfinite` would convert it to float first.
    if isinstance(value, float) and not math.isfinite(value):
        raise SpecError(f"{where} must be finite")


def percent(value: Any, where: str) -> int | float:
    """Require a number within 0-100 and return it."""
    number(value, where)
    if not 0 <= value <= 100:
        raise SpecError(f"{where} must be within 0-100")
    return value
