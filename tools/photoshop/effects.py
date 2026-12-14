"""The layer effects a spec can ask for: defaults, validation and reach.

Adding an effect is one entry in ``EFFECTS``, a ``jsx/effects/<key>.jsx`` registering its
drawing function, and its readback in ``verify.CHECKERS``.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .fields import (
    BLEND_MODES,
    SpecError,
    color,
    no_unknown,
    number,
    percent,
)

MAX_EFFECT_PIXELS = 30000  # Photoshop's own ceiling for a shadow distance
MAX_STROKE_PIXELS = 250  # Photoshop's own ceiling for a stroke size

DROP_SHADOW_DEFAULTS: dict[str, Any] = {
    "mode": "multiply",
    "color": [0, 0, 0],
    "opacity": 75,
    "angle": 120,
    "distance": 5,
    "size": 5,
    "spread": 0,
    "noise": 0,
    "knockout": True,
}

OUTER_GLOW_DEFAULTS: dict[str, Any] = {
    "mode": "screen",
    "color": [255, 255, 190],
    "opacity": 75,
    "technique": "softer",
    "spread": 0,
    "size": 5,
    "range": 50,
    "noise": 0,
}
TECHNIQUES = ("softer", "precise")

STROKE_DEFAULTS: dict[str, Any] = {
    "mode": "normal",
    "color": [255, 0, 0],
    "opacity": 100,
    "position": "outside",
    "size": 3,
}
STROKE_POSITIONS = ("outside", "inside", "center")


@dataclass(frozen=True)
class Effect:
    """One effect: its spec key, defaults, validator and reach beyond the layer edge.

    ``validate(raw, where, layer_size)`` returns the resolved settings.
    """

    key: str
    defaults: dict[str, Any]
    validate: Callable[[Any, str, list[int]], dict[str, Any]]
    reach: Callable[[dict[str, Any]], int]


def _blend_mode(settings: dict[str, Any], where: str) -> None:
    if not isinstance(settings["mode"], str) or settings["mode"] not in BLEND_MODES:
        raise SpecError(f"{where}: unknown blend mode {settings['mode']!r}")


def _merge(raw: Any, effect: Effect, where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: {effect.key} must be an object")
    no_unknown(raw, set(effect.defaults), f"{where} {effect.key}")
    settings = {**effect.defaults, **raw}
    _blend_mode(settings, where)
    settings["color"] = color(settings["color"], f"{where} {effect.key} color")
    return settings


def _drop_shadow(raw: Any, where: str, layer_size: list[int]) -> dict[str, Any]:
    shadow = _merge(raw, DROP_SHADOW, where)
    for key in ("opacity", "spread", "noise"):
        shadow[key] = percent(shadow[key], f"{where} drop_shadow {key}")
    for key in ("angle", "distance", "size"):
        number(shadow[key], f"{where} drop_shadow {key}")
    if not -360 <= shadow["angle"] <= 360:
        raise SpecError(f"{where}: drop_shadow angle must be within -360 to 360")
    if not all(0 <= shadow[k] <= MAX_EFFECT_PIXELS for k in ("distance", "size")):
        raise SpecError(
            f"{where}: distance and size must be within 0-{MAX_EFFECT_PIXELS}"
        )
    if not isinstance(shadow["knockout"], bool):
        raise SpecError(f"{where}: drop_shadow knockout must be true or false")
    return shadow


def _outer_glow(raw: Any, where: str, layer_size: list[int]) -> dict[str, Any]:
    glow = _merge(raw, OUTER_GLOW, where)
    if glow["technique"] not in TECHNIQUES:
        raise SpecError(
            f"{where}: outer_glow technique must be one of {list(TECHNIQUES)}"
        )
    for key in ("opacity", "spread", "range", "noise"):
        glow[key] = percent(glow[key], f"{where} outer_glow {key}")
    number(glow["size"], f"{where} outer_glow size")
    if not 0 <= glow["size"] <= MAX_EFFECT_PIXELS:
        raise SpecError(f"{where}: size must be within 0-{MAX_EFFECT_PIXELS}")
    return glow


def _stroke(raw: Any, where: str, layer_size: list[int]) -> dict[str, Any]:
    stroke = _merge(raw, STROKE, where)
    if stroke["position"] not in STROKE_POSITIONS:
        raise SpecError(
            f"{where}: stroke position must be one of {list(STROKE_POSITIONS)}"
        )
    stroke["opacity"] = percent(stroke["opacity"], f"{where} stroke opacity")
    number(stroke["size"], f"{where} stroke size")
    if not 1 <= stroke["size"] <= MAX_STROKE_PIXELS:
        raise SpecError(f"{where}: stroke size must be within 1-{MAX_STROKE_PIXELS}")
    depth = {"inside": 1, "center": 0.5}.get(stroke["position"], 0) * stroke["size"]
    if 2 * depth >= min(layer_size):
        raise SpecError(f"{where}: the stroke would cover the whole layer")
    return stroke


def _stroke_reach(stroke: dict[str, Any]) -> int:
    if stroke["position"] == "inside":
        return 0
    return math.ceil(stroke["size"] / (2 if stroke["position"] == "center" else 1))


DROP_SHADOW = Effect(
    "drop_shadow",
    DROP_SHADOW_DEFAULTS,
    _drop_shadow,
    lambda s: math.ceil(s["distance"] + s["size"]),
)
OUTER_GLOW = Effect(
    "outer_glow", OUTER_GLOW_DEFAULTS, _outer_glow, lambda g: math.ceil(g["size"])
)
STROKE = Effect("stroke", STROKE_DEFAULTS, _stroke, _stroke_reach)

EFFECTS: dict[str, Effect] = {e.key: e for e in (DROP_SHADOW, OUTER_GLOW, STROKE)}
