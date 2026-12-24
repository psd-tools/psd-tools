"""The layer effects a spec can ask for: defaults, validation and reach.

Adding an effect is one entry in ``EFFECTS``, a ``jsx/effects/<key>.jsx`` registering its
drawing function, and its readback in ``verify.CHECKERS``.
"""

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
    "fill": "color",
    "gradient_colors": [[0, 0, 0], [255, 255, 255]],
    "gradient_locations": None,
    "gradient_style": "linear",
    "gradient_method": None,
    "gradient_smoothness": 100,
    "angle": 90,
    "pattern": "Tree Tile 4",
    "scale": 100,
    "reverse": False,
    "align": True,
}
GRADIENT_OVERLAY_DEFAULTS: dict[str, Any] = {
    "mode": "normal",
    "opacity": 100,
    "gradient_colors": [[0, 0, 0], [255, 255, 255]],
    "gradient_locations": None,
    "gradient_style": "linear",
    "gradient_method": None,
    "gradient_smoothness": 100,
    "angle": 90,
    "scale": 100,
    "offset": [0, 0],
    "reverse": False,
    "align": True,
}
PATTERN_OVERLAY_DEFAULTS: dict[str, Any] = {
    "mode": "normal",
    "opacity": 100,
    "pattern": "Tree Tile 4",
    "scale": 100,
    "angle": 0,
    "align": True,
    "phase": [0, 0],
}
STROKE_POSITIONS = ("outside", "inside", "center")
STROKE_FILLS = ("color", "gradient", "pattern")
GRADIENT_STYLES = ("linear", "radial", "angle", "reflected", "diamond")
# The interpolation method's char ID; None leaves the key out and Photoshop picks its own.
GRADIENT_METHODS = {
    "classic": "Gcls",
    "perceptual": "Perc",
    "linear": "Lnr ",
    "smooth": "Smoo",
}
MAX_SCALE_PERCENT = 400
# Presets of Photoshop's default pattern set, loaded in every install. Photoshop applies
# a pattern only by its preset id, and ignores an id that is not loaded.
PATTERNS: dict[str, str] = {
    "Tree Tile 4": "92150a0d-bc3e-9349-adc8-869fb042a4b0",
    "Grass": "f3197738-af2e-5748-9633-71e608de3a81",
}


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
    if "color" in settings:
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
    _stroke_fill(stroke, where)
    number(stroke["size"], f"{where} stroke size")
    if not 1 <= stroke["size"] <= MAX_STROKE_PIXELS:
        raise SpecError(f"{where}: stroke size must be within 1-{MAX_STROKE_PIXELS}")
    depth = {"inside": 1, "center": 0.5}.get(stroke["position"], 0) * stroke["size"]
    if 2 * depth >= min(layer_size):
        raise SpecError(f"{where}: the stroke would cover the whole layer")
    return stroke


def _stroke_fill(stroke: dict[str, Any], where: str) -> None:
    for key, allowed in (("fill", STROKE_FILLS), ("pattern", tuple(PATTERNS))):
        if key == "pattern" and isinstance(stroke[key], dict):
            stroke[key] = stroke[key].get("name")
        if stroke[key] not in allowed:
            raise SpecError(f"{where}: stroke {key} must be one of {list(allowed)}")
    stroke["pattern"] = {"name": stroke["pattern"], "id": PATTERNS[stroke["pattern"]]}
    _gradient_fields(stroke, where, "stroke")
    number(stroke["scale"], f"{where} stroke scale")
    if not 10 <= stroke["scale"] <= MAX_SCALE_PERCENT:
        raise SpecError(f"{where}: stroke scale must be within 10-{MAX_SCALE_PERCENT}")
    for key in ("reverse", "align"):
        if not isinstance(stroke[key], bool):
            raise SpecError(f"{where}: stroke {key} must be true or false")


def _gradient_fields(settings: dict[str, Any], where: str, label: str) -> None:
    """Validate the gradient keys an effect with a gradient shares."""
    if settings["gradient_style"] not in GRADIENT_STYLES:
        raise SpecError(
            f"{where}: {label} gradient_style must be one of {list(GRADIENT_STYLES)}"
        )
    if settings["gradient_method"] not in (None, *GRADIENT_METHODS):
        raise SpecError(
            f"{where}: {label} gradient_method must be null or one of "
            f"{list(GRADIENT_METHODS)}"
        )
    number(settings["gradient_smoothness"], f"{where} {label} gradient_smoothness")
    if not 0 <= settings["gradient_smoothness"] <= 100:
        raise SpecError(f"{where}: {label} gradient_smoothness must be within 0-100")
    colors = settings["gradient_colors"]
    if not isinstance(colors, list) or len(colors) < 2:
        raise SpecError(f"{where}: {label} gradient_colors must be two or more colours")
    settings["gradient_colors"] = [
        color(c, f"{where} {label} gradient_colors") for c in colors
    ]
    locations = settings["gradient_locations"]
    if locations is None:
        last = len(colors) - 1
        locations = [100 * i / last for i in range(len(colors))]
    if not isinstance(locations, list) or len(locations) != len(colors):
        raise SpecError(f"{where}: {label} gradient_locations must give one per colour")
    for value in locations:
        number(value, f"{where} {label} gradient_locations")
    if locations != sorted(locations) or locations[0] < 0 or locations[-1] > 100:
        raise SpecError(f"{where}: {label} gradient_locations must rise within 0-100")
    settings["gradient_locations"] = locations
    number(settings["angle"], f"{where} {label} angle")
    if not -180 <= settings["angle"] <= 180:
        raise SpecError(f"{where}: {label} angle must be within -180 to 180")


def _gradient_overlay(raw: Any, where: str, layer_size: list[int]) -> dict[str, Any]:
    overlay = _merge(raw, GRADIENT_OVERLAY, where)
    overlay["opacity"] = percent(
        overlay["opacity"], f"{where} gradient_overlay opacity"
    )
    _gradient_fields(overlay, where, "gradient_overlay")
    number(overlay["scale"], f"{where} gradient_overlay scale")
    if not 10 <= overlay["scale"] <= MAX_SCALE_PERCENT:
        raise SpecError(
            f"{where}: gradient_overlay scale must be within 10-{MAX_SCALE_PERCENT}"
        )
    for key in ("reverse", "align"):
        if not isinstance(overlay[key], bool):
            raise SpecError(f"{where}: gradient_overlay {key} must be true or false")
    offset = overlay["offset"]
    if not isinstance(offset, list) or len(offset) != 2:
        raise SpecError(f"{where}: gradient_overlay offset must be [x, y]")
    for value in offset:
        number(value, f"{where} gradient_overlay offset")
    overlay["offset"] = list(offset)  # not the shared default's list
    return overlay


def _pattern_overlay(raw: Any, where: str, layer_size: list[int]) -> dict[str, Any]:
    overlay = _merge(raw, PATTERN_OVERLAY, where)
    overlay["opacity"] = percent(overlay["opacity"], f"{where} pattern_overlay opacity")
    if not isinstance(overlay["pattern"], str) or overlay["pattern"] not in PATTERNS:
        raise SpecError(
            f"{where}: pattern_overlay pattern must be one of {list(PATTERNS)}"
        )
    overlay["pattern"] = {
        "name": overlay["pattern"],
        "id": PATTERNS[overlay["pattern"]],
    }
    for key in ("scale", "angle"):
        number(overlay[key], f"{where} pattern_overlay {key}")
    if not 1 <= overlay["scale"] <= MAX_SCALE_PERCENT:
        raise SpecError(
            f"{where}: pattern_overlay scale must be within 1-{MAX_SCALE_PERCENT}"
        )
    if not -180 <= overlay["angle"] <= 180:
        raise SpecError(f"{where}: pattern_overlay angle must be within -180 to 180")
    if not isinstance(overlay["align"], bool):
        raise SpecError(f"{where}: pattern_overlay align must be true or false")
    phase = overlay["phase"]
    if not isinstance(phase, list) or len(phase) != 2:
        raise SpecError(f"{where}: pattern_overlay phase must be [x, y]")
    for value in phase:
        number(value, f"{where} pattern_overlay phase")
    overlay["phase"] = list(phase)  # not the shared default's list
    return overlay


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
GRADIENT_OVERLAY = Effect(
    "gradient_overlay", GRADIENT_OVERLAY_DEFAULTS, _gradient_overlay, lambda g: 0
)
PATTERN_OVERLAY = Effect(
    "pattern_overlay", PATTERN_OVERLAY_DEFAULTS, _pattern_overlay, lambda p: 0
)

EFFECTS: dict[str, Effect] = {
    e.key: e
    for e in (DROP_SHADOW, OUTER_GLOW, STROKE, GRADIENT_OVERLAY, PATTERN_OVERLAY)
}
