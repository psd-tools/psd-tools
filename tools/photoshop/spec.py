"""Load a fixture spec, validate it and lay its cases out on a canvas."""

import copy
import json
import math
import re
from pathlib import Path
from typing import Any

from .effects import (  # noqa: F401  (re-exported)
    DROP_SHADOW_DEFAULTS,
    EFFECTS,
    GRADIENT_METHODS,
    GRADIENT_OVERLAY_DEFAULTS,
    MAX_EFFECT_PIXELS,
    MAX_STROKE_PIXELS,
    OUTER_GLOW_DEFAULTS,
    PATTERNS,
    STROKE_DEFAULTS,
    STROKE_POSITIONS,
    TECHNIQUES,
)
from .fields import (  # noqa: F401  (re-exported)
    BLEND_MODES,
    SpecError,
)
from .fields import color as _color
from .fields import no_unknown as _no_unknown
from .fields import number as _number
from .fields import pair as _pair
from .fields import percent as _percent
from .fields import require as _require

MAX_CANVAS_SIDE = 4096
MAX_BACKDROP_FILLS = 1024

_SPEC_KEYS = {
    "name",
    "photoshop_version",
    "backdrop",
    "canvas",
    "cell",
    "columns",
    "cases",
}
RESERVED_CASE_NAME = "Background"
TWIN_SUFFIX = "-off"
_NAME = re.compile(r"[A-Za-z0-9._-]+")
_CASE_KEYS = {
    "name",
    "size",
    "color",
    "shape",
    "alpha",
    "feather",
    "opacity",
    "fill",
    "twin",
    "position",
    "translate",
    "empty",
    *EFFECTS,
}
_EMPTY_KEYS = {"name", "opacity", "fill", "empty"}
_GROUP_KEYS = {
    "name",
    "origin",
    "blend_mode",
    "opacity",
    "drop_shadow",
    "children",
}
_NO_EFFECTS: dict[str, Any] = {key: None for key in EFFECTS}
GROUP_BLEND_MODES = ("normal", "passThrough")
SHAPES = ("rect", "ellipse")
_CHANNEL_INDEX = {"red": 0, "green": 1, "blue": 2}
# A feathered edge fades out within this many radii of the selection edge.
FEATHER_REACH = 2
MAX_FEATHER = 250


def load(path: Path) -> dict[str, Any]:
    """Read a spec file and return its resolved form."""
    return resolve(json.loads(path.read_text(encoding="utf-8")))


def version_matches(recorded: str, actual: str) -> bool:
    """Return whether ``actual`` is ``recorded`` or a dotted refinement of it."""
    return actual == recorded or actual.startswith(recorded + ".")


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
    cell_w, cell_h = _pair(_require(spec, "cell", list, "spec"), "cell")
    columns = _require(spec, "columns", int, "spec")
    raw_cases = _require(spec, "cases", list, "spec")
    if columns < 1 or not raw_cases:
        raise SpecError("spec needs at least one column and one case")

    slots = sum(1 + (_wants_twin(r)) for r in raw_cases)
    rows = -(-slots // columns)
    width, height = columns * cell_w, rows * cell_h
    if "canvas" in spec:
        canvas_w, canvas_h = _pair(_require(spec, "canvas", list, "spec"), "canvas")
        if canvas_w < width or canvas_h < height:
            raise SpecError(
                f"canvas {canvas_w}x{canvas_h} is smaller than its "
                f"{width}x{height} grid of cells"
            )
        width, height = canvas_w, canvas_h
    if max(width, height) > MAX_CANVAS_SIDE:
        raise SpecError(f"canvas {width}x{height} exceeds {MAX_CANVAS_SIDE}px a side")

    raw_backdrop = spec.get("backdrop", [255, 255, 255])
    backdrop = [] if raw_backdrop is None else _backdrop(raw_backdrop, (width, height))

    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    reserved: set[str] = set()
    for index, raw in enumerate(raw_cases):
        slot = len(cases)
        cell = _cell(slot, columns, cell_w, cell_h)
        if isinstance(raw, dict) and ("children" in raw or "origin" in raw):
            case = _group(raw, index, cell, (cell_w, cell_h))
        else:
            case = _case(raw, index)
            position = case.pop("position")
            size_w, size_h = case["size"]
            reach = _layer_reach(case)
            if case["empty"]:
                case["rect"] = [0, 0, 0, 0]
            elif position is None:
                if size_w + 2 * reach > cell_w or size_h + 2 * reach > cell_h:
                    raise SpecError(
                        f"case {case['name']!r}: size plus effect reach {reach} does "
                        f"not fit the {cell_w}x{cell_h} cell"
                    )
                left = cell[0] + (cell_w - size_w) // 2
                top = cell[1] + (cell_h - size_h) // 2
                case["rect"] = [left, top, left + size_w, top + size_h]
            else:
                left, top = cell[0] + position[0], cell[1] + position[1]
                case["rect"] = [left, top, left + size_w, top + size_h]
                _fits(case["rect"], reach, cell, (cell_w, cell_h), case["name"])
            dx, dy = case.get("translate", [0, 0])
            if (dx, dy) != (0, 0):
                # Drawn where the move starts, so the layer ends in ``rect``.
                left, top, right, bottom = case["rect"]
                case["draw_rect"] = [left - dx, top - dy, right - dx, bottom - dy]
                margin = math.ceil(FEATHER_REACH * case["feather"])
                _fits(case["draw_rect"], margin, cell, (cell_w, cell_h), case["name"])
        group = [case]
        if case["twin"] is not None:
            if not isinstance(raw_backdrop, (list, tuple)):
                raise SpecError(
                    f"case {case['name']!r}: a twin needs a plain-colour backdrop, "
                    "since striped cells would not share a base"
                )
            if (slot + 1) % columns == 0:
                raise SpecError(
                    f"case {case['name']!r}: its twin would wrap onto the next row; "
                    "put the pair in one row"
                )
            case["cell"] = [cell[0], cell[1], cell[0] + cell_w, cell[1] + cell_h]
            twin_cell = _cell(slot + 1, columns, cell_w, cell_h)
            group.append(_twin(case, cell, twin_cell, (cell_w, cell_h)))
            reserved.add(case["twin"])
        for member in group:
            for layer_name in _names(member):
                if layer_name in seen:
                    why = " (reserved by a twin)" if layer_name in reserved else ""
                    raise SpecError(f"duplicate case name {layer_name!r}{why}")
                seen.add(layer_name)
        cases.extend(group)

    return {
        "name": name,
        "photoshop_version": version,
        "canvas": [width, height],
        "backdrop": backdrop,
        "cases": cases,
    }


def _cell(slot: int, columns: int, cell_w: int, cell_h: int) -> list[int]:
    return [(slot % columns) * cell_w, (slot // columns) * cell_h]


def _wants_twin(raw: Any) -> bool:
    return isinstance(raw, dict) and raw.get("twin") is True


def _twin(
    case: dict[str, Any], cell: list[int], twin_cell: list[int], size: tuple[int, int]
) -> dict[str, Any]:
    """Return ``case`` as an effect-free layer in ``twin_cell``, same geometry."""
    dx, dy = twin_cell[0] - cell[0], twin_cell[1] - cell[1]
    left, top, right, bottom = case["rect"]
    return {
        **copy.deepcopy(case),
        "name": case["twin"],
        "twin": None,
        "twin_of": case["name"],
        **_NO_EFFECTS,
        "rect": [left + dx, top + dy, right + dx, bottom + dy],
        "cell": [
            twin_cell[0],
            twin_cell[1],
            twin_cell[0] + size[0],
            twin_cell[1] + size[1],
        ],
    }


def _names(case: dict[str, Any]) -> list[str]:
    return [case["name"], *(c["name"] for c in case.get("children", []))]


def _layer_reach(case: dict[str, Any]) -> int:
    effect = sum(e.reach(case[k]) for k, e in EFFECTS.items() if case[k] is not None)
    return effect + math.ceil(FEATHER_REACH * case["feather"])


def _group(
    raw: dict[str, Any], index: int, cell: list[int], cell_size: tuple[int, int]
) -> dict[str, Any]:
    """Resolve a group of layers placed at ``origin`` within its cell."""
    where = f"case {index}"
    _no_unknown(raw, _GROUP_KEYS, where)
    name = _layer_name(raw, where)
    where = f"group {name!r}"
    mode = raw.get("blend_mode", "normal")
    if not isinstance(mode, str) or mode not in GROUP_BLEND_MODES:
        raise SpecError(f"{where}: blend_mode must be one of {list(GROUP_BLEND_MODES)}")
    origin = _pair(_require(raw, "origin", list, where), f"{where} origin")
    raw_children = _require(raw, "children", list, where)
    if not raw_children:
        raise SpecError(f"{where} needs at least one child")
    shadow = raw.get("drop_shadow")
    children = []
    for child_index, raw_child in enumerate(raw_children):
        child = _case(raw_child, child_index, extra=frozenset({"offset"}), parent=name)
        offset = _pair(_require(raw_child, "offset", list, child["name"]), "offset")
        left = cell[0] + origin[0] + offset[0]
        top = cell[1] + origin[1] + offset[1]
        child["rect"] = [left, top, left + child["size"][0], top + child["size"][1]]
        _fits(child["rect"], _layer_reach(child), cell, cell_size, child["name"])
        children.append(child)
    rect = [
        min(c["rect"][0] for c in children),
        min(c["rect"][1] for c in children),
        max(c["rect"][2] for c in children),
        max(c["rect"][3] for c in children),
    ]
    group = {
        "name": name,
        "kind": "group",
        "empty": False,
        "twin": None,
        "twin_of": None,
        "blend_mode": mode,
        "opacity": _percent(raw.get("opacity", 100), f"{where} opacity"),
        "fill": 100,
        **_NO_EFFECTS,
        "drop_shadow": None
        if shadow is None
        else EFFECTS["drop_shadow"].validate(shadow, where, list(cell_size)),
        "feather": 0,
        "rect": rect,
        "children": children,
    }
    # The group shadow is cast from the children, shadows included.
    reach = _layer_reach(group) + max(_layer_reach(c) for c in children)
    _fits(rect, reach, cell, cell_size, name)
    return group


def _layer_name(raw: dict[str, Any], where: str) -> str:
    name = _require(raw, "name", str, where)
    if name == RESERVED_CASE_NAME:
        raise SpecError(f"{where}: {name!r} is the backdrop layer's name")
    return name


def _fits(
    rect: list[int], reach: int, cell: list[int], size: tuple[int, int], name: str
) -> None:
    left, top, right, bottom = rect
    if (
        left - reach < cell[0]
        or top - reach < cell[1]
        or right + reach > cell[0] + size[0]
        or bottom + reach > cell[1] + size[1]
    ):
        raise SpecError(
            f"{name!r}: {rect} with effect reach {reach} does not fit its "
            f"{size[0]}x{size[1]} cell"
        )


def _case(
    raw: Any, index: int, extra: frozenset[str] = frozenset(), parent: str | None = None
) -> dict[str, Any]:
    where = f"case {index}" if parent is None else f"group {parent!r} child {index}"
    if not isinstance(raw, dict):
        raise SpecError(f"{where} must be an object")
    _no_unknown(raw, _CASE_KEYS | extra, where)
    name = _layer_name(raw, where)
    where = f"case {name!r}"
    if _flag(raw.get("empty", False), f"{where} empty"):
        return _empty(raw, where, parent)
    size = _pair(_require(raw, "size", list, where), f"{where} size")
    if min(size) < 1:
        raise SpecError(f"{where}: size must be positive")
    effects = {
        key: None if raw.get(key) is None else effect.validate(raw[key], where, size)
        for key, effect in EFFECTS.items()
    }
    if parent is not None and "position" in raw:
        raise SpecError(f"{where}: a group child is placed by offset, not position")
    position = raw.get("position")
    if position is not None:
        position = _pair(position, f"{where} position")
    translate = raw.get("translate")
    if translate is not None:
        if parent is not None:
            raise SpecError(f"{where}: a group child cannot be translated")
        translate = _pair(translate, f"{where} translate")
    twin = _flag(raw.get("twin", False), f"{where} twin")
    if translate is not None and twin:
        raise SpecError(f"{where}: a twin cannot be translated")
    if twin and parent is not None:
        raise SpecError(f"{where}: a group child cannot have a twin")
    active = [key for key, value in effects.items() if value is not None]
    if twin and not active:
        raise SpecError(f"{where}: a twin needs an effect to leave out")
    if twin and len(active) > 1:
        raise SpecError(f"{where}: a twin leaves out one effect, found {active}")
    return {
        "name": name,
        "kind": "layer",
        "empty": False,
        "position": position,
        "translate": translate or [0, 0],
        "twin": name + TWIN_SUFFIX if twin else None,
        "twin_of": None,
        "size": size,
        "color": _color(raw.get("color", [255, 255, 0]), f"{where} color"),
        "shape": _shape(raw.get("shape", "rect"), where),
        "alpha": _alpha(raw.get("alpha", 100), where),
        "feather": _feather(raw.get("feather", 0), where),
        "opacity": _percent(raw.get("opacity", 100), f"{where} opacity"),
        "fill": _percent(raw.get("fill", 100), f"{where} fill"),
        **effects,
    }


def _empty(raw: dict[str, Any], where: str, parent: str | None) -> dict[str, Any]:
    """Resolve a layer with no pixels: only its name, opacity and fill apply."""
    if parent is not None:
        raise SpecError(f"{where}: a group child cannot be empty")
    _no_unknown(raw, _EMPTY_KEYS, f"{where} (empty)")
    return {
        "name": raw["name"],
        "kind": "layer",
        "empty": True,
        "position": None,
        "twin": None,
        "twin_of": None,
        "size": [0, 0],
        "color": [0, 0, 0],
        "shape": "rect",
        "alpha": 100,
        "feather": 0,
        "opacity": _percent(raw.get("opacity", 100), f"{where} opacity"),
        "fill": _percent(raw.get("fill", 100), f"{where} fill"),
        **_NO_EFFECTS,
    }


def _flag(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise SpecError(f"{where} must be true or false")
    return value


def _shape(value: Any, where: str) -> str:
    if not isinstance(value, str) or value not in SHAPES:
        raise SpecError(f"{where}: shape must be one of {list(SHAPES)}")
    return value


def _alpha(value: Any, where: str) -> int | float:
    # A fully transparent fill leaves an empty layer; `fill: 0` is the way to hide one.
    if _percent(value, f"{where} alpha") == 0:
        raise SpecError(f"{where}: alpha must be above 0")
    return value


def _feather(value: Any, where: str) -> int | float:
    _number(value, f"{where} feather")
    if not 0 <= value <= MAX_FEATHER:
        raise SpecError(f"{where}: feather must be within 0-{MAX_FEATHER}")
    return value


def _backdrop(raw: Any, canvas: tuple[int, int]) -> list[dict[str, Any]]:
    """Return the backdrop as rectangles to fill.

    A colour is one fill. ``{"base", "x", "y"}`` is stripes: each axis steps one
    channel through ``levels`` evenly spaced values, ``width`` pixels a step.
    """
    if not isinstance(raw, dict):
        return [{"rect": [0, 0, *canvas], "color": _color(raw, "backdrop")}]
    _no_unknown(raw, {"base", "x", "y"}, "backdrop")
    base = _color(raw.get("base", [0, 0, 0]), "backdrop base")
    xs = _stripes(raw.get("x"), "backdrop x", canvas[0])
    ys = _stripes(raw.get("y"), "backdrop y", canvas[1])
    if {x[2] for x in xs[:1]} & {y[2] for y in ys[:1]} - {None}:
        raise SpecError("backdrop x and y must step different channels")
    if len(xs) * len(ys) > MAX_BACKDROP_FILLS:
        raise SpecError(f"backdrop needs more than {MAX_BACKDROP_FILLS} fills")
    fills = []
    for top, bottom, y_channel, y_level in ys:
        for left, right, x_channel, x_level in xs:
            color = list(base)
            if y_channel is not None:
                color[y_channel] = y_level
            if x_channel is not None:
                color[x_channel] = x_level
            fills.append({"rect": [left, top, right, bottom], "color": color})
    return fills


def _stripes(
    raw: Any, where: str, extent: int
) -> list[tuple[int, int, int | None, int]]:
    """Return ``(start, end, channel, level)`` spans covering ``extent``."""
    if raw is None:
        return [(0, extent, None, 0)]
    if not isinstance(raw, dict):
        raise SpecError(f"{where} must be an object")
    _no_unknown(raw, {"channel", "width", "levels"}, where)
    channel = raw.get("channel")
    if not isinstance(channel, str) or channel not in _CHANNEL_INDEX:
        raise SpecError(f"{where}: channel must be one of {sorted(_CHANNEL_INDEX)}")
    width = _require(raw, "width", int, where)
    levels = _require(raw, "levels", int, where)
    if width < 1 or not 2 <= levels <= 256:
        raise SpecError(f"{where}: width must be positive and levels within 2-256")
    if -(-extent // width) > MAX_BACKDROP_FILLS:
        raise SpecError(f"{where}: more than {MAX_BACKDROP_FILLS} bands")
    spans: list[tuple[int, int, int | None, int]] = []
    for start in range(0, extent, width):
        step = min(start // width, levels - 1)
        spans.append(
            (
                start,
                min(start + width, extent),
                _CHANNEL_INDEX[channel],
                round(255 * step / (levels - 1)),
            )
        )
    return spans
