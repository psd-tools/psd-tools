"""Load a fixture spec, validate it and lay its cases out on a canvas."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_CANVAS_SIDE = 4096
MAX_EFFECT_PIXELS = 30000  # Photoshop's own ceiling for a shadow distance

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

_SPEC_KEYS = {"name", "photoshop_version", "backdrop", "cell", "columns", "cases"}
RESERVED_CASE_NAME = "Background"
_NAME = re.compile(r"[A-Za-z0-9._-]+")
_CASE_KEYS = {"name", "size", "color", "opacity", "fill", "drop_shadow"}


class SpecError(ValueError):
    """The spec is malformed or cannot be authored safely."""


def load(path: Path) -> dict[str, Any]:
    """Read a spec file and return its resolved form."""
    return resolve(json.loads(path.read_text(encoding="utf-8")))


def resolve(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate ``spec`` and return it with defaults filled and positions computed.

    The returned layout is final: the Photoshop side only draws what it says.
    """
    if not isinstance(spec, dict):
        raise SpecError("spec must be a JSON object")
    _no_unknown(spec, _SPEC_KEYS, "spec")
    name = _require(spec, "name", str, "spec")
    if not _NAME.fullmatch(name) or name.startswith("."):
        raise SpecError(f"spec name {name!r} must be a plain file name")
    version = spec.get("photoshop_version")
    if version is not None and not isinstance(version, str):
        raise SpecError("photoshop_version must be a string")
    backdrop = _color(spec.get("backdrop", [255, 255, 255]), "backdrop")
    cell_w, cell_h = _pair(_require(spec, "cell", list, "spec"), "cell")
    columns = _require(spec, "columns", int, "spec")
    raw_cases = _require(spec, "cases", list, "spec")
    if columns < 1 or not raw_cases:
        raise SpecError("spec needs at least one column and one case")

    rows = -(-len(raw_cases) // columns)
    width, height = columns * cell_w, rows * cell_h
    if max(width, height) > MAX_CANVAS_SIDE:
        raise SpecError(f"canvas {width}x{height} exceeds {MAX_CANVAS_SIDE}px a side")

    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_cases):
        case = _case(raw, index)
        if case["name"] in seen:
            raise SpecError(f"duplicate case name {case['name']!r}")
        seen.add(case["name"])
        size_w, size_h = case["size"]
        reach = _reach(case["drop_shadow"])
        if size_w + 2 * reach > cell_w or size_h + 2 * reach > cell_h:
            raise SpecError(
                f"case {case['name']!r}: size plus effect reach {reach} does not fit "
                f"the {cell_w}x{cell_h} cell"
            )
        col, row = index % columns, index // columns
        left = col * cell_w + (cell_w - size_w) // 2
        top = row * cell_h + (cell_h - size_h) // 2
        case["rect"] = [left, top, left + size_w, top + size_h]
        cases.append(case)

    return {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "photoshop_version": version,
        "canvas": [width, height],
        "backdrop": backdrop,
        "cases": cases,
    }


def _case(raw: Any, index: int) -> dict[str, Any]:
    where = f"case {index}"
    if not isinstance(raw, dict):
        raise SpecError(f"{where} must be an object")
    _no_unknown(raw, _CASE_KEYS, where)
    name = _require(raw, "name", str, where)
    if name == RESERVED_CASE_NAME:
        raise SpecError(f"{where}: {name!r} is the backdrop layer's name")
    where = f"case {name!r}"
    size = _pair(_require(raw, "size", list, where), f"{where} size")
    if min(size) < 1:
        raise SpecError(f"{where}: size must be positive")
    shadow = raw.get("drop_shadow")
    return {
        "name": name,
        "size": size,
        "color": _color(raw.get("color", [255, 255, 0]), f"{where} color"),
        "opacity": _percent(raw.get("opacity", 100), f"{where} opacity"),
        "fill": _percent(raw.get("fill", 100), f"{where} fill"),
        "drop_shadow": None if shadow is None else _drop_shadow(shadow, where),
    }


def _drop_shadow(raw: Any, where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: drop_shadow must be an object")
    _no_unknown(raw, set(DROP_SHADOW_DEFAULTS), f"{where} drop_shadow")
    shadow = {**DROP_SHADOW_DEFAULTS, **raw}
    if not isinstance(shadow["mode"], str) or shadow["mode"] not in BLEND_MODES:
        raise SpecError(f"{where}: unknown blend mode {shadow['mode']!r}")
    shadow["color"] = _color(shadow["color"], f"{where} drop_shadow color")
    for key in ("opacity", "spread", "noise"):
        shadow[key] = _percent(shadow[key], f"{where} drop_shadow {key}")
    for key in ("angle", "distance", "size"):
        _number(shadow[key], f"{where} drop_shadow {key}")
    if not -360 <= shadow["angle"] <= 360:
        raise SpecError(f"{where}: drop_shadow angle must be within -360 to 360")
    if not all(0 <= shadow[k] <= MAX_EFFECT_PIXELS for k in ("distance", "size")):
        raise SpecError(
            f"{where}: distance and size must be within 0-{MAX_EFFECT_PIXELS}"
        )
    if not isinstance(shadow["knockout"], bool):
        raise SpecError(f"{where}: drop_shadow knockout must be true or false")
    return shadow


def _reach(shadow: dict[str, Any] | None) -> int:
    """Pixels an effect can reach beyond the layer's edge."""
    if shadow is None:
        return 0
    return math.ceil(shadow["distance"] + shadow["size"])


def _no_unknown(obj: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise SpecError(f"{where}: unknown keys {unknown}")


def _require(obj: dict[str, Any], key: str, kind: type, where: str) -> Any:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, kind):
        raise SpecError(f"{where}: {key!r} must be {kind.__name__}")
    return value


def _pair(value: Any, where: str) -> list[int]:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    ):
        raise SpecError(f"{where} must be a pair of integers")
    return list(value)


def _color(value: Any, where: str) -> list[int]:
    if (
        not isinstance(value, list)
        or len(value) != 3
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        or not all(0 <= v <= 255 for v in value)
    ):
        raise SpecError(f"{where} must be [r, g, b] of 0-255 integers")
    return list(value)


def _number(value: Any, where: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError(f"{where} must be a number")
    # An int is finite however large; `isfinite` would convert it to float first.
    if isinstance(value, float) and not math.isfinite(value):
        raise SpecError(f"{where} must be finite")


def _percent(value: Any, where: str) -> int | float:
    _number(value, where)
    if not 0 <= value <= 100:
        raise SpecError(f"{where} must be within 0-100")
    return value
