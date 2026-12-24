"""Read an authored PSD back and diff it against its resolved spec."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from psd_tools import PSDImage
from psd_tools.constants import BlendMode, Tag
from psd_tools.psd.descriptor import List

from .effects import EFFECTS, GRADIENT_METHODS

# Photoshop spells some modes two ways, so each mode accepts every spelling.
BLEND_MODE_ENUMS: dict[str, frozenset[bytes]] = {
    "normal": frozenset({b"normal", b"Nrml"}),
    "dissolve": frozenset({b"dissolve", b"Dslv"}),
    "darken": frozenset({b"darken", b"Drkn"}),
    "multiply": frozenset({b"multiply", b"Mltp"}),
    "colorBurn": frozenset({b"colorBurn", b"CBrn"}),
    "linearBurn": frozenset({b"linearBurn"}),
    "darkerColor": frozenset({b"darkerColor"}),
    "lighten": frozenset({b"lighten", b"Lghn"}),
    "screen": frozenset({b"screen", b"Scrn"}),
    "colorDodge": frozenset({b"colorDodge", b"CDdg"}),
    "linearDodge": frozenset({b"linearDodge"}),
    "lighterColor": frozenset({b"lighterColor"}),
    "overlay": frozenset({b"overlay", b"Ovrl"}),
    "softLight": frozenset({b"softLight", b"SftL"}),
    "hardLight": frozenset({b"hardLight", b"HrdL"}),
    "vividLight": frozenset({b"vividLight"}),
    "linearLight": frozenset({b"linearLight"}),
    "pinLight": frozenset({b"pinLight"}),
    "hardMix": frozenset({b"hardMix"}),
    "difference": frozenset({b"difference", b"Dfrn"}),
    "exclusion": frozenset({b"exclusion", b"Xclu"}),
    "blendSubtraction": frozenset({b"blendSubtraction"}),
    "blendDivide": frozenset({b"blendDivide"}),
    "hue": frozenset({b"hue", b"H   "}),
    "saturation": frozenset({b"saturation", b"Strt"}),
    "color": frozenset({b"color", b"Clr "}),
    "luminosity": frozenset({b"luminosity", b"Lmns"}),
}
GLOW_TECHNIQUE_ENUMS = {"softer": b"SfBL", "precise": b"PrBL"}
STROKE_POSITION_ENUMS = {"outside": b"OutF", "inside": b"InsF", "center": b"CtrF"}
STROKE_FILL_ENUMS = {"color": b"SClr", "gradient": b"GrFl", "pattern": b"Ptrn"}
GRADIENT_END = 4096  # Photoshop's stop location scale
GRADIENT_STYLE_ENUMS = {
    "linear": b"Lnr ",
    "radial": b"Rdl ",
    "angle": b"Angl",
    "reflected": b"Rflc",
    "diamond": b"Dmnd",
}
# Each key is the name Photoshop writes in the effects descriptor, not a library constant.
EFFECT_NAMES = {
    b"DrSh": "drop_shadow",
    b"dropShadowMulti": "drop_shadow",
    b"OrGl": "outer_glow",
    b"FrFX": "stroke",
    b"frameFXMulti": "stroke",
    b"GrFl": "gradient_overlay",
    b"gradientFillMulti": "gradient_overlay",
    b"patternFill": "pattern_overlay",
}
EFFECT_TAGS = (
    Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
    Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V0,
    Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V1,
)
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

    descriptor = _effects_descriptor(layer)
    enabled = _enabled_effects(descriptor)
    if enabled and _bool(descriptor, b"masterFXSwitch") is False:
        problems.append(f"{where}: the master effects switch is off")
    wanted = [key for key in CHECKERS if case[key] is not None]
    found = sorted(name for name, _ in enabled)
    if found != sorted(wanted):
        problems.append(f"{where}: expected effects {sorted(wanted)}, found {found}")
        return problems
    by_name = dict(enabled)
    for key in wanted:
        problems += CHECKERS[key](where, by_name[key], case[key])
    return problems


def _effects_descriptor(layer: Any) -> Any:
    """Return the layer's effects descriptor, read as stored; empty when it has none."""
    blocks = layer.low_level.tagged_blocks
    for tag in EFFECT_TAGS:
        data = blocks.get_data(tag) if tag in blocks else None
        if data is not None:
            return data
    return {}


def _enabled_effects(descriptor: Any) -> list[tuple[str, Any]]:
    """Return ``(name, settings)`` for every effect switched on, in any slot."""
    found = []
    for key, value in descriptor.items():
        for item in value if isinstance(value, (list, List)) else [value]:
            if hasattr(item, "get") and _bool(item, b"enab"):
                found.append(
                    (EFFECT_NAMES.get(key, key.decode("latin-1").strip()), item)
                )
    return found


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


def _drop_shadow(where: str, effect: Any, shadow: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} drop shadow"
    _mode(problems, prefix, effect, shadow["mode"])
    _expect(problems, prefix, "global light", _bool(effect, b"uglg"), False)
    _expect(
        problems,
        prefix,
        "knockout",
        _bool(effect, b"layerConceals"),
        shadow["knockout"],
    )
    for field, key in (
        ("opacity", b"Opct"),
        ("angle", b"lagl"),
        ("distance", b"Dstn"),
        ("size", b"blur"),
        ("spread", b"Ckmt"),
        ("noise", b"Nose"),
    ):
        _expect(problems, prefix, field, _float(effect, key), shadow[field])
    _expect(problems, prefix, "color", _color(effect), shadow["color"])
    return problems


def _outer_glow(where: str, effect: Any, glow: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} outer glow"
    _mode(problems, prefix, effect, glow["mode"])
    _enum(
        problems,
        prefix,
        "technique",
        effect,
        b"GlwT",
        {GLOW_TECHNIQUE_ENUMS[glow["technique"]]},
    )
    for field, key in (
        ("opacity", b"Opct"),
        ("size", b"blur"),
        ("spread", b"Ckmt"),
        ("range", b"Inpr"),
        ("noise", b"Nose"),
    ):
        _expect(problems, prefix, field, _float(effect, key), glow[field])
    # Neither is a spec key: the authoring script pins both.
    _expect(problems, prefix, "jitter", _float(effect, b"ShdN"), 0)
    _expect(problems, prefix, "anti-aliased", _bool(effect, b"AntA"), False)
    _expect(problems, prefix, "color", _color(effect), glow["color"])
    return problems


def _stroke(where: str, effect: Any, stroke: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} stroke"
    _mode(problems, prefix, effect, stroke["mode"])
    _enum(
        problems,
        prefix,
        "position",
        effect,
        b"Styl",
        {STROKE_POSITION_ENUMS[stroke["position"]]},
    )
    fill = stroke["fill"]
    _enum(problems, prefix, "fill type", effect, b"PntT", {STROKE_FILL_ENUMS[fill]})
    _expect(problems, prefix, "opacity", _float(effect, b"Opct"), stroke["opacity"])
    _expect(problems, prefix, "size", _float(effect, b"Sz  "), stroke["size"])
    _expect(problems, prefix, "overprint", _bool(effect, b"overprint"), False)
    if fill == "color":
        _expect(problems, prefix, "color", _color(effect), stroke["color"])
        return problems
    _expect(problems, prefix, "scale", _float(effect, b"Scl "), stroke["scale"])
    align = b"Lnkd" if fill == "pattern" else b"Algn"
    _expect(problems, prefix, "align", _bool(effect, align), stroke["align"])
    if fill == "pattern":
        pattern = effect.get(b"Ptrn")
        want = stroke["pattern"]
        _expect(problems, prefix, "pattern name", _text(pattern, b"Nm  "), want["name"])
        _expect(problems, prefix, "pattern id", _text(pattern, b"Idnt"), want["id"])
        return problems
    _gradient(problems, prefix, effect, stroke, b"gradientsInterpolationMethod")
    return problems


def _gradient_overlay(where: str, effect: Any, overlay: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} gradient overlay"
    _mode(problems, prefix, effect, overlay["mode"])
    _expect(problems, prefix, "opacity", _float(effect, b"Opct"), overlay["opacity"])
    _expect(problems, prefix, "scale", _float(effect, b"Scl "), overlay["scale"])
    _expect(problems, prefix, "align", _bool(effect, b"Algn"), overlay["align"])
    offset = effect.get(b"Ofst")
    got = None if offset is None else [_float(offset, b"Hrzn"), _float(offset, b"Vrtc")]
    _expect(problems, prefix, "offset", got, [float(v) for v in overlay["offset"]])
    _gradient(problems, prefix, effect, overlay, b"gs99")
    return problems


def _pattern_overlay(where: str, effect: Any, overlay: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    prefix = f"{where} pattern overlay"
    _mode(problems, prefix, effect, overlay["mode"])
    for field, key in (("opacity", b"Opct"), ("scale", b"Scl "), ("angle", b"Angl")):
        _expect(problems, prefix, field, _float(effect, key), overlay[field])
    _expect(problems, prefix, "align", _bool(effect, b"Algn"), overlay["align"])
    pattern = effect.get(b"Ptrn")
    want = overlay["pattern"]
    _expect(problems, prefix, "pattern name", _text(pattern, b"Nm  "), want["name"])
    _expect(problems, prefix, "pattern id", _text(pattern, b"Idnt"), want["id"])
    phase = effect.get(b"phase")
    got = None if phase is None else [_float(phase, b"Hrzn"), _float(phase, b"Vrtc")]
    _expect(problems, prefix, "phase", got, [float(v) for v in overlay["phase"]])
    return problems


def _gradient(
    problems: list[str],
    prefix: str,
    effect: Any,
    settings: dict[str, Any],
    method_key: bytes,
) -> None:
    """Read back the gradient keys an effect with a gradient shares."""
    _enum(
        problems,
        prefix,
        "gradient style",
        effect,
        b"Type",
        {GRADIENT_STYLE_ENUMS[settings["gradient_style"]]},
    )
    if settings["gradient_method"] is not None:
        method = GRADIENT_METHODS[settings["gradient_method"]].encode("latin-1")
        _enum(
            problems,
            prefix,
            "gradient method",
            effect,
            method_key,
            {method},
        )
    _expect(problems, prefix, "angle", _float(effect, b"Angl"), settings["angle"])
    _expect(problems, prefix, "reverse", _bool(effect, b"Rvrs"), settings["reverse"])
    _expect(problems, prefix, "dither", _bool(effect, b"Dthr"), False)
    gradient = effect.get(b"Grad")
    _expect(
        problems,
        prefix,
        "gradient smoothness",
        None if gradient is None else _float(gradient, b"Intr"),
        settings["gradient_smoothness"] / 100 * GRADIENT_END,
    )
    # Photoshop stores mid-range channels a few millionths off.
    colors = [
        [_rounded(x) for x in _color(stop)] for stop in _stops_of(gradient, b"Clrs")
    ]
    _expect(problems, prefix, "gradient colors", colors, settings["gradient_colors"])
    # The authoring script pins even midpoints and an opaque ramp.
    for field, key, stop_key, want in (
        (
            "colour stop locations",
            b"Clrs",
            b"Lctn",
            [int(x / 100 * GRADIENT_END + 0.5) for x in settings["gradient_locations"]],
        ),
        ("colour stop midpoints", b"Clrs", b"Mdpn", [50] * len(colors)),
        ("opacity stop locations", b"Trns", b"Lctn", [0, GRADIENT_END]),
        ("opacity stop midpoints", b"Trns", b"Mdpn", [50, 50]),
        ("opacity stops", b"Trns", b"Opct", [100, 100]),
    ):
        _expect(problems, prefix, field, _stops(gradient, key, stop_key), want)


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def _text(settings: Any, key: bytes) -> str | None:
    value = None if settings is None else settings.get(key)
    return None if value is None else str(getattr(value, "value", value)).rstrip("\x00")


def _stops_of(gradient: Any, key: bytes) -> list[Any]:
    return [] if gradient is None else gradient.get(key) or []


def _stops(gradient: Any, key: bytes, field: bytes) -> list[Any]:
    """Return ``field`` of each stop in the gradient's ``key`` list."""
    return [stop.get(field) for stop in _stops_of(gradient, key)]


def _bool(settings: Any, key: bytes) -> bool | None:
    value = settings.get(key)
    return None if value is None else bool(value)


def _float(settings: Any, key: bytes) -> float | None:
    value = settings.get(key)
    return None if value is None else float(value)


def _color(settings: Any) -> list[float | None]:
    color = settings.get(b"Clr ")
    return [None if color is None else _float(color, c) for c in _CHANNELS]


def _enum(
    problems: list[str],
    prefix: str,
    field: str,
    settings: Any,
    key: bytes,
    accepted: set[bytes] | frozenset[bytes],
) -> None:
    value = getattr(settings.get(key), "enum", None)
    if value not in accepted:
        problems.append(
            f"{prefix}: {field} is {value!r}, expected one of {sorted(accepted)}"
        )


def _mode(problems: list[str], prefix: str, settings: Any, mode: str) -> None:
    _enum(problems, prefix, "mode", settings, b"Md  ", BLEND_MODE_ENUMS[mode])


CHECKERS: dict[str, Callable[[str, Any, dict[str, Any]], list[str]]] = {
    "drop_shadow": _drop_shadow,
    "outer_glow": _outer_glow,
    "stroke": _stroke,
    "gradient_overlay": _gradient_overlay,
    "pattern_overlay": _pattern_overlay,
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
