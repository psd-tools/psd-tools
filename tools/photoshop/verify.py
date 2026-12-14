"""Read an authored PSD back and diff it against its resolved spec."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from psd_tools import PSDImage
from psd_tools.api.effects import DropShadow, OuterGlow, Stroke
from psd_tools.constants import (
    BlendMode,
    GlowTechnique,
    StrokeFillType,
    StrokePosition,
)

from .effects import EFFECTS

BLEND_MODE_BY_ID = {
    "normal": BlendMode.NORMAL,
    "dissolve": BlendMode.DISSOLVE,
    "darken": BlendMode.DARKEN,
    "multiply": BlendMode.MULTIPLY,
    "colorBurn": BlendMode.COLOR_BURN,
    "linearBurn": BlendMode.LINEAR_BURN,
    "darkerColor": BlendMode.DARKER_COLOR,
    "lighten": BlendMode.LIGHTEN,
    "screen": BlendMode.SCREEN,
    "colorDodge": BlendMode.COLOR_DODGE,
    "linearDodge": BlendMode.LINEAR_DODGE,
    "lighterColor": BlendMode.LIGHTER_COLOR,
    "overlay": BlendMode.OVERLAY,
    "softLight": BlendMode.SOFT_LIGHT,
    "hardLight": BlendMode.HARD_LIGHT,
    "vividLight": BlendMode.VIVID_LIGHT,
    "linearLight": BlendMode.LINEAR_LIGHT,
    "pinLight": BlendMode.PIN_LIGHT,
    "hardMix": BlendMode.HARD_MIX,
    "difference": BlendMode.DIFFERENCE,
    "exclusion": BlendMode.EXCLUSION,
    "blendSubtraction": BlendMode.SUBTRACT,
    "blendDivide": BlendMode.DIVIDE,
    "hue": BlendMode.HUE,
    "saturation": BlendMode.SATURATION,
    "color": BlendMode.COLOR,
    "luminosity": BlendMode.LUMINOSITY,
}
GLOW_TECHNIQUE_BY_ID = {
    "softer": GlowTechnique.SOFT_MATTE,
    "precise": GlowTechnique.PRECISE_MATTE,
}
STROKE_POSITION_BY_ID = {
    "outside": StrokePosition.OUTSIDE,
    "inside": StrokePosition.INSIDE,
    "center": StrokePosition.CENTER,
}
_CHANNELS = (b"Rd  ", b"Grn ", b"Bl  ")
_TOLERANCE = 1e-3
_BYTE = 1  # a percent that lands between two bytes rounds either way


def verify(path: Path, resolved: dict[str, Any]) -> list[str]:
    """Return one message per way the PSD at ``path`` departs from ``resolved``."""
    psd = PSDImage.open(path)
    problems: list[str] = []
    canvas = list(resolved["canvas"])
    if [psd.width, psd.height] != canvas:
        problems.append(f"canvas is {psd.width}x{psd.height}, expected {canvas}")

    backdrop = _backdrop_layer(psd, resolved)
    layers = [layer for layer in psd.descendants() if layer is not backdrop]
    cases = [c for top in resolved["cases"] for c in [top, *top.get("children", [])]]
    expected = [c["name"] for c in cases]
    if sorted(layer.name for layer in layers) != sorted(expected):
        problems.append(
            f"layers are {sorted(layer.name for layer in layers)}, "
            f"expected {sorted(expected)}"
        )
    by_name = {layer.name: layer for layer in layers}
    for case in cases:
        layer = by_name.get(case["name"])
        if layer is not None:
            problems += _case(layer, case)
    return problems + _backdrop(psd, resolved)


def _backdrop_layer(psd: PSDImage, resolved: dict[str, Any]) -> Any:
    """Return the background layer: the bottom-most one, none for a transparent spec."""
    # Not found by name: a localized Photoshop names it in its own language ("背景").
    return next(iter(psd), None) if resolved["backdrop"] else None


def _backdrop(psd: PSDImage, resolved: dict[str, Any]) -> list[str]:
    """Compare the background layer's pixels with the spec's backdrop fills."""
    if not resolved["backdrop"]:
        return []
    layer = _backdrop_layer(psd, resolved)
    pixels = None if layer is None else layer.numpy()
    if pixels is None:
        return ["the backdrop layer is missing or empty"]
    width, height = resolved["canvas"]
    want = np.zeros((height, width, 3), dtype=np.int32)
    for fill in resolved["backdrop"]:
        left, top, right, bottom = fill["rect"]
        want[top:bottom, left:right] = fill["color"]
    got = np.rint(pixels[..., :3] * 255).astype(np.int32)
    if got.shape != want.shape:
        return [f"backdrop is {got.shape[1]}x{got.shape[0]}, expected {width}x{height}"]
    wrong = int((got != want).any(axis=-1).sum())
    return [f"backdrop: {wrong} pixels differ from the spec"] if wrong else []


def _case(layer: Any, case: dict[str, Any]) -> list[str]:
    where = case["name"]
    problems: list[str] = []
    if case["kind"] == "group":
        problems += _group(where, layer, case)
    else:
        if layer.is_group():
            problems.append(f"{where}: expected a layer, found a group")
        problems += _extent(where, layer, case)
    _expect(problems, where, "opacity", layer.opacity, _byte(case["opacity"]), _BYTE)
    _expect(
        problems, where, "fill opacity", layer.fill_opacity, _byte(case["fill"]), _BYTE
    )

    effects = list(layer.effects)
    if effects and not layer.effects.enabled:
        problems.append(f"{where}: the master effects switch is off")
    wanted = {key: case[key] for key in CHECKERS if case[key] is not None}
    found = sorted(type(e).__name__ for e in effects)
    expected = sorted(CHECKERS[key][0].__name__ for key in wanted)
    if found != expected:
        problems.append(f"{where}: expected effects {expected}, found {found}")
        return problems
    for key, settings in wanted.items():
        kind, check = CHECKERS[key]
        effect = next(e for e in effects if isinstance(e, kind))
        problems += check(where, effect, settings)
    return problems


def _group(where: str, layer: Any, case: dict[str, Any]) -> list[str]:
    """Check a group's bounds, blend mode and children (bottom to top)."""
    if not layer.is_group():
        return [f"{where}: expected a group, found a {layer.kind} layer"]
    problems: list[str] = []
    _expect(problems, where, "bbox", list(layer.bbox), case["rect"])
    want = (
        BlendMode.PASS_THROUGH
        if case["blend_mode"] == "passThrough"
        else BlendMode.NORMAL
    )
    _expect(problems, where, "blend mode", layer.blend_mode, want)
    _expect(
        problems,
        where,
        "children",
        [child.name for child in layer],
        [child["name"] for child in case["children"]],
    )
    return problems


def _extent(where: str, layer: Any, case: dict[str, Any]) -> list[str]:
    """Check the layer's bounds, and for an unfeathered one its pixel alpha."""
    problems: list[str] = []
    if case["empty"]:
        _expect(problems, where, "bbox", list(layer.bbox), [0, 0, 0, 0])
        return problems
    left, top, right, bottom = case["rect"]
    if case["feather"] == 0:
        if case["shape"] == "rect":
            _expect(problems, where, "bbox", list(layer.bbox), case["rect"])
        pixels = layer.numpy()
        alpha = None if pixels is None else float(pixels[..., 3].max())
        _expect(
            problems,
            where,
            "pixel alpha",
            alpha,
            _byte(case["alpha"]) / 255,
            _BYTE / 255,
        )
        if case["shape"] == "rect":
            return problems
    # A feathered or curved edge reaches past the rectangle, centred on it.
    bleft, btop, bright, bbottom = layer.bbox
    centred = (
        abs(bleft + bright - left - right) <= 1
        and abs(btop + bbottom - top - bottom) <= 1
    )
    # An inscribed polygon's tips are anti-aliased, so each edge may fall a pixel short.
    near = all(abs(a - b) <= 1 for a, b in zip(layer.bbox, case["rect"], strict=True))
    spills = bleft < left and btop < top and bright > right and bbottom > bottom
    if not (centred and (spills if case["feather"] > 0 else near)):
        problems.append(
            f"{where}: bbox {list(layer.bbox)} does not match the "
            f"{case['shape']} in {case['rect']} with feather {case['feather']}"
        )
    if case["shape"] == "ellipse" and _corners_are_filled(layer):
        problems.append(f"{where}: the layer's corners are as opaque as its centre")
    return problems


def _corners_are_filled(layer: Any) -> bool:
    """Whether the layer's bounding-box corners are opaque, as a rectangle's are."""
    pixels = layer.numpy()
    if pixels is None:
        return True
    alpha = pixels[..., 3]
    corners = (alpha[0, 0], alpha[0, -1], alpha[-1, 0], alpha[-1, -1])
    return bool(max(corners) > 0.5 * alpha.max())


def _drop_shadow(where: str, effect: DropShadow, shadow: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} drop shadow"
    _expect(problems, prefix, "enabled", effect.enabled, True)
    _expect(
        problems, prefix, "mode", effect.blend_mode, BLEND_MODE_BY_ID[shadow["mode"]]
    )
    _expect(problems, prefix, "global light", effect.use_global_light, False)
    _expect(problems, prefix, "knockout", effect.layer_knocks_out, shadow["knockout"])
    for field, actual in (
        ("opacity", effect.opacity),
        ("angle", effect.angle),
        ("distance", effect.distance),
        ("size", effect.size),
        ("spread", effect.choke),
        ("noise", effect.noise),
    ):
        _expect(problems, prefix, field, actual, shadow[field])
    color = [float(effect.color.get(channel)) for channel in _CHANNELS]
    _expect(problems, prefix, "color", color, shadow["color"])
    return problems


def _outer_glow(where: str, effect: OuterGlow, glow: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} outer glow"
    _expect(problems, prefix, "enabled", effect.enabled, True)
    _expect(problems, prefix, "mode", effect.blend_mode, BLEND_MODE_BY_ID[glow["mode"]])
    _expect(
        problems,
        prefix,
        "technique",
        effect.glow_type,
        GLOW_TECHNIQUE_BY_ID[glow["technique"]],
    )
    for field, actual, key in (
        ("opacity", effect.opacity, "opacity"),
        ("size", effect.size, "size"),
        ("spread", effect.choke, "spread"),
        ("range", effect.quality_range, "range"),
        ("noise", effect.noise, "noise"),
    ):
        _expect(problems, prefix, field, actual, glow[key])
    # Neither is a spec key: the authoring script pins both.
    _expect(problems, prefix, "jitter", effect.quality_jitter, 0)
    _expect(problems, prefix, "anti-aliased", effect.anti_aliased, False)
    color = [float(effect.color.get(channel)) for channel in _CHANNELS]
    _expect(problems, prefix, "color", color, glow["color"])
    return problems


def _stroke(where: str, effect: Stroke, stroke: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} stroke"
    _expect(problems, prefix, "enabled", effect.enabled, True)
    _expect(
        problems, prefix, "mode", effect.blend_mode, BLEND_MODE_BY_ID[stroke["mode"]]
    )
    _expect(
        problems,
        prefix,
        "position",
        effect.position,
        STROKE_POSITION_BY_ID[stroke["position"]],
    )
    _expect(problems, prefix, "fill type", effect.fill_type, StrokeFillType.SOLID_COLOR)
    _expect(problems, prefix, "opacity", effect.opacity, stroke["opacity"])
    _expect(problems, prefix, "size", effect.size, stroke["size"])
    color = [float(effect.color.get(channel)) for channel in _CHANNELS]
    _expect(problems, prefix, "color", color, stroke["color"])
    return problems


CHECKERS: dict[str, tuple[type, Callable[[str, Any, dict[str, Any]], list[str]]]] = {
    "drop_shadow": (DropShadow, _drop_shadow),
    "outer_glow": (OuterGlow, _outer_glow),
    "stroke": (Stroke, _stroke),
}
assert set(CHECKERS) == set(EFFECTS), "every effect needs a readback"


def _byte(percent: float) -> int:
    return round(percent * 255 / 100)


def _expect(
    problems: list[str],
    where: str,
    field: str,
    actual: Any,
    want: Any,
    tolerance: float = _TOLERANCE,
) -> None:
    if isinstance(want, list):
        same = (
            isinstance(actual, list)
            and len(actual) == len(want)
            and all(_close(a, w, tolerance) for a, w in zip(actual, want, strict=True))
        )
    else:
        same = _close(actual, want, tolerance)
    if not same:
        problems.append(f"{where}: {field} is {actual!r}, expected {want!r}")


def _close(actual: Any, want: Any, tolerance: float) -> bool:
    numeric = (int, float)
    if (
        isinstance(actual, numeric)
        and isinstance(want, numeric)
        and not isinstance(actual, bool)
        and not isinstance(want, bool)
    ):
        return abs(actual - want) <= tolerance
    return bool(actual == want)
