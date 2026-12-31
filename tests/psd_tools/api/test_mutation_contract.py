"""Every public mutator keeps the document's derived state coherent (#1230).

An edit through the high-level API must mark the stored preview stale when it
changes rendered pixels, and must leave every cached bounding box equal to a
fresh computation. Both are hand-called from each mutator, so these tests
enumerate the mutators rather than trust the author of the next one.

``Effects`` holds no reference to the document, cannot mark it and is out of scope.
The adjustment and fill wrappers are audited like the layer classes.

Two layers of guard:

- Coverage: every public setter and method on the layer, document, mask and
  vector-mask classes must be classified below. A new one fails until it is.
- Behaviour: each mutator runs against a fixture; the preview flag and the bbox
  caches are checked afterwards.
"""

import copy
import inspect
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from PIL import Image

from psd_tools.api import adjustments as adjustments_module
from psd_tools.api import layers as layers_module
from psd_tools.api import mask as mask_module
from psd_tools.api import psd_image as psd_image_module
from psd_tools.api import shape as shape_module
from psd_tools.api.layers import (
    Group,
    GroupMixin,
    PixelLayer,
    ShapeLayer,
)
from psd_tools.api.paint import Color, Gradient, PatternRef
from psd_tools.api.psd_image import PSDImage
from psd_tools.constants import (
    BlendMode,
    CompatibilityMode,
    ProtectedFlags,
    SheetColorType,
    Tag,
)
from psd_tools.psd.vector import InitialFillRule

from ..utils import full_name

Act = Callable[[PSDImage], Any]
Setup = Callable[[PSDImage], None]

_MASKS = "masks.psd"
_ARTBOARDS = "artboard-duplicate.psd"
_ADJUSTMENTS = "fill_adjustments.psd"

_CLASSES = [
    layers_module.Layer,
    layers_module.GroupMixin,
    layers_module.Group,
    layers_module.Artboard,
    layers_module.PixelLayer,
    layers_module.ShapeLayer,
    layers_module.SmartObjectLayer,
    layers_module.TypeLayer,
    layers_module.AdjustmentLayer,
    layers_module.FillLayer,
    psd_image_module.PSDImage,
    mask_module.Mask,
    shape_module.VectorMask,
    *(
        kls
        for kls in vars(adjustments_module).values()
        if inspect.isclass(kls)
        and kls.__module__ == adjustments_module.__name__
        and issubclass(kls, (layers_module.AdjustmentLayer, layers_module.FillLayer))
    ),
]


def _pick(root: GroupMixin, path: str) -> Any:
    node: Any = root
    for name in path.split("/"):
        node = next(child for child in node if child.name == name)
    return node


def _image() -> Image.Image:
    return Image.new("RGBA", (8, 6), (255, 0, 0, 255))


def _array() -> np.ndarray:
    return np.ones((6, 8, 4), dtype=np.float32)


def _gray() -> np.ndarray:
    return np.full((6, 8), 0.5, dtype=np.float32)


def _colorize(psd: PSDImage) -> None:
    """Switch colorization on, then edit it, so the edit shows in the render."""
    layer: Any = psd[9]
    layer.enable_colorization = True
    layer.colorization = (10, 50, 30)


def _hide_footer(psd: PSDImage) -> None:
    """Hide a group without marking the document, so its descendants hold stale-able boxes."""
    _pick(psd, "Footer").low_level.flags.visible = False


def _clip_group(psd: PSDImage) -> None:
    """Clip a group; Photoshop compatibility mode refuses, so leave it."""
    psd._compatibility_mode = CompatibilityMode.CLIP_STUDIO_PAINT
    _pick(psd, "Footer").clipping = True


# Mutators, keyed ``DefiningClass.member``. ``True`` means the edit changes
# rendered pixels, so the preview must go stale; ``False`` means it must not.
# Each entry lists one callable per distinct code path worth running.
# ``reference_point`` and ``sheet_color`` mark the preview although no pixel
# changes; they are pinned as they behave.
_ADJUSTMENT_EDITS: dict[str, tuple[int, dict[str, Any]]] = {
    "BlackAndWhite": (
        11,
        {
            "red": 50,
            "yellow": 50,
            "green": 50,
            "cyan": 50,
            "blue": 50,
            "magenta": 50,
            "use_tint": True,
            "preset_kind": 2,
            "preset_file_name": "preset",
        },
    ),
    "BrightnessContrast": (4, {"brightness": 20, "contrast": 20, "lab": True}),
    "ColorBalance": (
        10,
        {
            "shadows": (5, 6, 7),
            "midtones": (5, 6, 7),
            "highlights": (5, 6, 7),
            "luminosity": False,
        },
    ),
    "ChannelMixer": (13, {"monochrome": True, "coefficients": [[1] * 5] * 4}),
    "SelectiveColor": (
        18,
        {"method": 1, "corrections": {"reds": (1, 2, 3, 4), "blacks": (5, 6, 7, 8)}},
    ),
    "PhotoFilter": (12, {"density": 60, "luminosity": False}),
    "GradientMap": (
        19,
        {
            "reversed": True,
            "dithered": True,
            "gradient_name": "x",
            "interpolation": 0.5,
            "random_seed": 7,
            "show_transparency": True,
            "use_vector_color": False,
            "roughness": 100,
        },
    ),
}


def _repattern(psd: Any) -> None:
    """Add a second pattern record to the document and point the layer at it."""
    records = psd.tagged_blocks.get_data(Tag.PATTERNS1)
    clone = copy.deepcopy(records[0])
    clone.pattern_id = "00000000-1111-2222-3333-444444444444"
    clone.name = "Other"
    records.append(clone)
    psd[2].pattern = PatternRef(clone.name, clone.pattern_id)


_SCENARIOS: dict[str, tuple[bool, list[tuple[Any, ...]]]] = {
    "Layer.name": (
        False,
        [
            (
                "leaf",
                lambda p: setattr(_pick(p, "Footer/Social/email"), "name", "x"),
                _MASKS,
            )
        ],
    ),
    "Layer.visible": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(_pick(p, "Footer/Social/email"), "visible", False),
                _MASKS,
            ),
            ("group", lambda p: setattr(_pick(p, "Footer"), "visible", False), _MASKS),
        ],
    ),
    "Layer.opacity": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(_pick(p, "Rounded Rectangle 3"), "opacity", 10),
                _MASKS,
            )
        ],
    ),
    "Layer.blend_mode": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(
                    _pick(p, "Rounded Rectangle 3"), "blend_mode", BlendMode.MULTIPLY
                ),
                _MASKS,
            )
        ],
    ),
    "Layer.left": (
        True,
        [
            (
                "pixel",
                lambda p: setattr(_pick(p, "Artboard 1/pixel"), "left", 60),
                _ARTBOARDS,
            ),
            (
                "type",
                lambda p: setattr(_pick(p, "Header/sign in"), "left", 1000),
                _MASKS,
            ),
        ],
    ),
    "Layer.top": (
        True,
        [
            (
                "pixel",
                lambda p: setattr(_pick(p, "Artboard 1/pixel"), "top", 60),
                _ARTBOARDS,
            ),
            (
                "type",
                lambda p: setattr(_pick(p, "Header/sign in"), "top", -500),
                _MASKS,
            ),
        ],
    ),
    "Layer.offset": (
        True,
        [
            (
                "pixel",
                lambda p: setattr(_pick(p, "Artboard 1/pixel"), "offset", (60, 60)),
                _ARTBOARDS,
            ),
            (
                "type",
                lambda p: setattr(_pick(p, "Header/sign in"), "offset", (1000, -500)),
                _MASKS,
            ),
        ],
    ),
    "Layer.clipping": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(_pick(p, "Footer/Social/email"), "clipping", True),
                _MASKS,
            )
        ],
    ),
    "Layer.fill_opacity": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(_pick(p, "Rounded Rectangle 3"), "fill_opacity", 10),
                _MASKS,
            )
        ],
    ),
    "Layer.reference_point": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(
                    _pick(p, "Rounded Rectangle 3"), "reference_point", (0.5, 0.5)
                ),
                _MASKS,
            )
        ],
    ),
    "Layer.sheet_color": (
        True,
        [
            (
                "leaf",
                lambda p: setattr(
                    _pick(p, "Rounded Rectangle 3"), "sheet_color", SheetColorType.RED
                ),
                _MASKS,
            )
        ],
    ),
    "Layer.create_mask": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Header/sign in").create_mask(_image().convert("L")),
                _MASKS,
            )
        ],
    ),
    "Layer.create_mask_from_array": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Header/sign in").create_mask_from_array(_gray()),
                _MASKS,
            )
        ],
    ),
    "Layer.remove_mask": (
        True,
        [("leaf", lambda p: _pick(p, "Footer/Social/email").remove_mask(), _MASKS)],
    ),
    "Layer.update_mask": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Footer/Social/email").update_mask(
                    _image().convert("L")
                ),
                _MASKS,
            )
        ],
    ),
    "Layer.update_mask_from_array": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Footer/Social/email").update_mask_from_array(
                    _gray()
                ),
                _MASKS,
            )
        ],
    ),
    "Layer.lock": (
        False,
        [
            (
                "leaf",
                lambda p: _pick(p, "Rounded Rectangle 3").lock(ProtectedFlags.COMPLETE),
                _MASKS,
            )
        ],
    ),
    "Layer.unlock": (
        False,
        [("leaf", lambda p: _pick(p, "Rounded Rectangle 3").unlock(), _MASKS)],
    ),
    "Layer.duplicate": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Footer/Social/email").duplicate(offset=(100, 0)),
                _MASKS,
            ),
            ("group", lambda p: _pick(p, "Footer").duplicate(offset=(10, 10)), _MASKS),
        ],
    ),
    "Layer.copy_to": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Footer/Social/email").copy_to(_pick(p, "Header")),
                _MASKS,
            )
        ],
    ),
    "Layer.move_to": (
        True,
        [
            (
                "leaf",
                lambda p: _pick(p, "Footer/Social/email").move_to(_pick(p, "Header")),
                _MASKS,
            ),
            (
                "group",
                lambda p: _pick(p, "Footer/Social").move_to(_pick(p, "Header")),
                _MASKS,
            ),
        ],
    ),
    "Layer.move_up": (
        True,
        [("leaf", lambda p: _pick(p, "Footer/Social/twitter").move_up(), _MASKS)],
    ),
    "Layer.move_down": (
        True,
        [("leaf", lambda p: _pick(p, "Footer/Social/twitter").move_down(), _MASKS)],
    ),
    "GroupMixin.__setitem__": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Header").__setitem__(
                    0, _pick(p, "Footer/Social/email")
                ),
                _MASKS,
            ),
            (
                "document",
                lambda p: p.__setitem__(0, _pick(p, "Footer/Social/email")),
                _MASKS,
            ),
        ],
    ),
    "GroupMixin.__delitem__": (
        True,
        [
            ("leaf", lambda p: _pick(p, "Footer/Social").__delitem__(0), _MASKS),
            (
                "hidden group",
                lambda p: _pick(p, "Footer").__delitem__(4),
                _MASKS,
                _hide_footer,
            ),
            ("document", lambda p: p.__delitem__(2), _MASKS),
        ],
    ),
    "GroupMixin.create_pixel_layer": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Footer/Social").create_pixel_layer(
                    _image(), top=2000
                ),
                _MASKS,
            ),
            ("document", lambda p: p.create_pixel_layer(_image(), top=2000), _MASKS),
        ],
    ),
    "GroupMixin.create_pixel_layer_from_array": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Footer/Social").create_pixel_layer_from_array(
                    _array(), top=2000
                ),
                _MASKS,
            )
        ],
    ),
    "GroupMixin.create_group": (
        True,
        [
            ("empty", lambda p: _pick(p, "Footer").create_group(name="g"), _MASKS),
            (
                "adopting",
                lambda p: _pick(p, "Footer").create_group(
                    [_pick(p, "Footer/Social/email")], name="g"
                ),
                _MASKS,
            ),
        ],
    ),
    "GroupMixin.append": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Header").append(_pick(p, "Footer/Social/email")),
                _MASKS,
            )
        ],
    ),
    "GroupMixin.extend": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Header").extend([_pick(p, "Footer/Social/email")]),
                _MASKS,
            )
        ],
    ),
    "GroupMixin.insert": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Header").insert(0, _pick(p, "Footer/Social/email")),
                _MASKS,
            )
        ],
    ),
    "GroupMixin.remove": (
        True,
        [
            (
                "group",
                lambda p: _pick(p, "Footer/Social").remove(
                    _pick(p, "Footer/Social/email")
                ),
                _MASKS,
            )
        ],
    ),
    "GroupMixin.pop": (
        True,
        [
            ("leaf", lambda p: _pick(p, "Footer/Social").pop(), _MASKS),
            ("hidden group", lambda p: _pick(p, "Footer").pop(), _MASKS, _hide_footer),
        ],
    ),
    "GroupMixin.clear": (
        True,
        [
            ("leaf", lambda p: _pick(p, "Footer/Social").clear(), _MASKS),
            (
                "hidden group",
                lambda p: _pick(p, "Footer").clear(),
                _MASKS,
                _hide_footer,
            ),
        ],
    ),
    "Group.blend_mode": (
        True,
        [
            (
                "group",
                lambda p: setattr(_pick(p, "Footer"), "blend_mode", BlendMode.MULTIPLY),
                _MASKS,
            )
        ],
    ),
    "Group.clipping": (
        True,
        [("group", _clip_group, _MASKS)],
    ),
    "Group.open_folder": (
        False,
        [
            (
                "group",
                lambda p: setattr(_pick(p, "Footer"), "open_folder", False),
                _MASKS,
            )
        ],
    ),
    "Group.new": (
        True,
        [("group", lambda p: Group.new(_pick(p, "Footer"), name="g"), _MASKS)],
    ),
    "PixelLayer.frompil": (
        True,
        [
            (
                "group",
                lambda p: PixelLayer.frompil(_image(), _pick(p, "Footer"), top=2000),
                _MASKS,
            )
        ],
    ),
    "PixelLayer.fromarray": (
        True,
        [
            (
                "group",
                lambda p: PixelLayer.fromarray(_array(), _pick(p, "Footer"), top=2000),
                _MASKS,
            )
        ],
    ),
    "PSDImage.compatibility_mode": (
        True,
        [
            (
                "document",
                lambda p: setattr(p, "compatibility_mode", CompatibilityMode.GIMP),
                _MASKS,
            )
        ],
    ),
    "PSDImage.background_color": (
        True,
        [("document", lambda p: setattr(p, "background_color", 0.5), _MASKS)],
    ),
    "PSDImage.max_alloc_bytes": (
        False,
        [("document", lambda p: setattr(p, "max_alloc_bytes", 1 << 30), _MASKS)],
    ),
    "Exposure.exposure": (
        True,
        [("adjustment", lambda p: setattr(p[7], "exposure", 1.5), _ADJUSTMENTS)],
    ),
    "Exposure.exposure_offset": (
        True,
        [
            (
                "adjustment",
                lambda p: setattr(p[7], "exposure_offset", 0.25),
                _ADJUSTMENTS,
            )
        ],
    ),
    "Exposure.gamma": (
        True,
        [("adjustment", lambda p: setattr(p[7], "gamma", 1.25), _ADJUSTMENTS)],
    ),
    "Curves.points": (
        True,
        [
            (
                "adjustment",
                lambda p: setattr(p[6], "points", {0: [(0, 0), (90, 40), (255, 255)]}),
                _ADJUSTMENTS,
            )
        ],
    ),
    "Levels.levels": (
        True,
        [
            (
                "adjustment",
                lambda p: setattr(p[5], "levels", {0: {"input_floor": 9}}),
                _ADJUSTMENTS,
            )
        ],
    ),
    "HueSaturation.master": (
        True,
        [("adjustment", lambda p: setattr(p[9], "master", (10, 20, 30)), _ADJUSTMENTS)],
    ),
    "HueSaturation.colorization": (
        True,
        [
            (
                "adjustment",
                _colorize,
                _ADJUSTMENTS,
            )
        ],
    ),
    "HueSaturation.enable_colorization": (
        True,
        [
            (
                "adjustment",
                lambda p: setattr(p[9], "enable_colorization", True),
                _ADJUSTMENTS,
            )
        ],
    ),
    "HueSaturation.ranges": (
        True,
        [
            (
                "adjustment",
                lambda p: setattr(
                    p[9], "ranges", [((315, 345, 15, 45), (0, 80, 0))] * 6
                ),
                _ADJUSTMENTS,
            )
        ],
    ),
    "Posterize.posterize": (
        True,
        [("adjustment", lambda p: setattr(p[16], "posterize", 9), _ADJUSTMENTS)],
    ),
    "Threshold.threshold": (
        True,
        [("adjustment", lambda p: setattr(p[17], "threshold", 9), _ADJUSTMENTS)],
    ),
    "Vibrance.vibrance": (
        False,
        [("adjustment", lambda p: setattr(p[8], "vibrance", 40), _ADJUSTMENTS)],
    ),
    "Vibrance.saturation": (
        False,
        [("adjustment", lambda p: setattr(p[8], "saturation", 40), _ADJUSTMENTS)],
    ),
    "ColorLookup.dither": (
        False,
        [
            (
                "adjustment",
                lambda p: setattr(p[1], "dither", False),
                "adjustments/colorlookup_look.psd",
            )
        ],
    ),
    "SolidColorFill.color": (
        True,
        [
            (
                "fill",
                lambda p: setattr(p[1], "color", (0.0, 1.0, 0.0)),
                "adjustments/solidcolorfill_rgb.psd",
            )
        ],
    ),
    **{
        f"PatternFill.{name}": (
            True,
            [
                (
                    "fill",
                    lambda p, n=name, v=value: setattr(p[2], n, v),
                    "layers/pattern-fill-settings.psd",
                )
            ],
        )
        for name, value in (
            ("scale", 2.0),
            ("angle", 90.0),
            ("linked", True),
            ("phase", (1.0, 2.0)),
        )
    },
    "GradientFill.gradient": (
        True,
        [
            (
                "fill",
                lambda p: setattr(
                    p[0],
                    "gradient",
                    Gradient.from_colors([Color.rgb(0, 0, 1), Color.rgb(0, 1, 0)]),
                ),
                "layers/gradient-fill.psd",
            )
        ],
    ),
    **{
        f"GradientFill.{name}": (
            True,
            [
                (
                    "fill",
                    lambda p, n=name, v=value: setattr(p[0], n, v),
                    "layers/gradient-fill.psd",
                )
            ],
        )
        for name, value in (
            ("angle", 45.0),
            ("gradient_kind", "Radial"),
            ("interpolation_method", "Perceptual"),
        )
    },
    "PatternFill.pattern": (
        True,
        [("fill", _repattern, "layers/pattern-fill-settings.psd")],
    ),
    **{
        f"{cls}.{name}": (
            cls
            in (
                "BrightnessContrast",
                "BlackAndWhite",
                "ChannelMixer",
                "SelectiveColor",
            ),
            [
                (
                    "adjustment",
                    lambda p, i=index, n=name, v=value: setattr(p[i], n, v),
                    _ADJUSTMENTS,
                )
            ],
        )
        for cls, (index, edits) in _ADJUSTMENT_EDITS.items()
        for name, value in edits.items()
    },
    "PSDImage.mark_updated": (True, [("document", lambda p: p.mark_updated(), _MASKS)]),
    "Mask.disabled": (
        True,
        [
            (
                "mask",
                lambda p: setattr(
                    _pick(p, "Footer/Social/email").mask, "disabled", True
                ),
                _MASKS,
            )
        ],
    ),
}

# Setters that refuse the edit. The document must stay as it was.
_UNSUPPORTED: dict[str, tuple[Act, str]] = {
    "Group.left": (lambda p: setattr(_pick(p, "Footer/Social"), "left", 100), _MASKS),
    "Group.top": (lambda p: setattr(_pick(p, "Footer/Social"), "top", 100), _MASKS),
    "Artboard.left": (
        lambda p: setattr(_pick(p, "Artboard 1"), "left", 20),
        _ARTBOARDS,
    ),
    "Artboard.top": (lambda p: setattr(_pick(p, "Artboard 1"), "top", 20), _ARTBOARDS),
    "ShapeLayer.left": (
        lambda p: setattr(_pick(p, "Footer/Social/email"), "left", 430),
        _MASKS,
    ),
    "ShapeLayer.top": (
        lambda p: setattr(_pick(p, "Footer/Social/email"), "top", 990),
        _MASKS,
    ),
}

# Public members that do not edit the in-memory document: readers, renderers,
# queries, and constructors that build a document of their own.
_NOT_MUTATORS = {
    "Layer._record",
    "Mask._data",
    "VectorMask._data",
    "PSDImage._record",
    "Layer.is_visible",
    "Layer.next_sibling",
    "Layer.previous_sibling",
    "Layer.is_group",
    "Layer.has_pixels",
    "Layer.has_mask",
    "Layer.has_vector_mask",
    "Layer.has_origination",
    "Layer.has_stroke",
    "Layer.topil",
    "Layer.toarray",
    "Layer.numpy",
    "Layer.composite",
    "Layer.has_clip_layers",
    "Layer.has_effects",
    "GroupMixin.index",
    "GroupMixin.count",
    "GroupMixin.is_visible",
    "GroupMixin.is_group",
    "GroupMixin.descendants",
    "GroupMixin.find",
    "GroupMixin.findall",
    "Group.is_group",
    "Group.composite",
    "Group.extract_bbox",
    "Artboard.composite",
    "PSDImage.new",
    "PSDImage.frompil",
    "PSDImage.fromarray",
    "PSDImage.open",
    "PSDImage.save",
    "PSDImage.topil",
    "PSDImage.toarray",
    "PSDImage.numpy",
    "PSDImage.composite",
    "PSDImage.is_updated",
    "PSDImage.has_preview",
    "PSDImage.has_thumbnail",
    "PSDImage.thumbnail",
    "Mask.has_real",
    "Mask.topil",
}


# Setters off the layer tree, exercised by their own tests below.
# A runtime setting, not document content: it does not count as an edit.
_UNCOUNTED = {"PSDImage.max_alloc_bytes"}
_OWN_TESTS = {"VectorMask.initial_fill_rule"}


def _is_audited_method(name: str, value: object) -> bool:
    if not (
        isinstance(value, (classmethod, staticmethod)) or inspect.isfunction(value)
    ):
        return False
    return not name.startswith("_") or name in ("__setitem__", "__delitem__")


def _members() -> set[str]:
    """Return every public setter and method defined on the audited classes."""
    found: set[str] = set()
    for kls in _CLASSES:
        for name, value in vars(kls).items():
            setter = isinstance(value, property) and value.fset is not None
            if setter or _is_audited_method(name, value):
                found.add(f"{kls.__name__}.{name}")
    return found


def _nodes(psd: PSDImage) -> list[Any]:
    return [psd, *psd.descendants()]


def _prime(psd: PSDImage) -> list[Any]:
    nodes = _nodes(psd)
    for node in nodes:
        node.bbox
        if node is not psd:
            node.mask
    return nodes


def _mask_state(mask: Any) -> Any:
    return None if mask is None else (mask.bbox, mask.disabled)


def _mask_views(psd: PSDImage) -> dict[int, tuple[Any, Any]]:
    """Return each layer's memoised mask state beside a freshly built one."""
    views = {}
    for node in psd.descendants():
        fresh = mask_module.Mask(node) if node.has_mask() else None
        views[id(node)] = (_mask_state(node.mask), _mask_state(fresh))
    return views


def _cached_and_fresh(
    psd: PSDImage, before: list[Any]
) -> tuple[dict[int, Any], dict[int, Any]]:
    """Return each node's boxes as cached, then as recomputed from scratch.

    A layer detached by the edit is audited too: it keeps the boxes it cached
    under its old ancestors.
    """
    nodes = _nodes(psd)
    kept = {id(node) for node in nodes}
    nodes += [node for node in before if id(node) not in kept]
    cached = {id(node): node.bbox for node in nodes}
    for node in nodes:
        if isinstance(node, (GroupMixin, ShapeLayer)):
            node._bbox = None
    fresh = {id(node): node.bbox for node in nodes}
    return cached, fresh


def test_every_public_mutator_is_classified() -> None:
    classified = set(_SCENARIOS) | set(_UNSUPPORTED) | _NOT_MUTATORS | _OWN_TESTS
    members = _members()
    unclassified = sorted(members - classified)
    assert not unclassified, (
        f"Classify {unclassified} in _SCENARIOS (it edits the document) or "
        "_UNSUPPORTED (it refuses), or _NOT_MUTATORS (it does not edit)."
    )
    stale = sorted(classified - members)
    assert not stale, f"No such public setter or method any more: {stale}"
    assert len(classified) == (
        len(_SCENARIOS) + len(_UNSUPPORTED) + len(_NOT_MUTATORS) + len(_OWN_TESTS)
    )


_CASES = [
    pytest.param(key, visual, label, act, fixture, *rest, id=f"{key}[{label}]")
    for key, (visual, scenarios) in _SCENARIOS.items()
    for label, act, fixture, *rest in (
        (*scenario, None) if len(scenario) == 3 else scenario for scenario in scenarios
    )
]


@pytest.mark.parametrize("key, visual, label, act, fixture, setup", _CASES)
def test_mutator_keeps_derived_state_coherent(
    key: str, visual: bool, label: str, act: Act, fixture: str, setup: Setup | None
) -> None:
    psd = PSDImage.open(full_name(fixture))
    if setup is not None:
        setup(psd)
    assert not psd.is_updated()
    before = _prime(psd)
    revision = psd.revision

    act(psd)

    assert psd.revision > revision or key in _UNCOUNTED
    assert psd.is_updated() is visual
    assert all(memo == fresh for memo, fresh in _mask_views(psd).values())
    cached, fresh = _cached_and_fresh(psd, before)
    assert cached == fresh


@pytest.mark.parametrize("key", sorted(_UNSUPPORTED))
def test_unsupported_setter_leaves_the_document_untouched(key: str) -> None:
    act, fixture = _UNSUPPORTED[key]
    psd = PSDImage.open(full_name(fixture))
    before = _prime(psd)
    records = psd.low_level.tobytes()
    boxes = [node.bbox for node in before]

    with pytest.raises(NotImplementedError):
        act(psd)

    assert _nodes(psd) == before
    assert psd.low_level.tobytes() == records
    assert [node.bbox for node in before] == boxes
    assert not psd.is_updated()
    cached, fresh = _cached_and_fresh(psd, before)
    assert cached == fresh


@pytest.mark.parametrize("fixture", [_MASKS, _ARTBOARDS])
def test_opening_a_document_leaves_no_stale_bbox(fixture: str) -> None:
    psd = PSDImage.open(full_name(fixture))
    cached, fresh = _cached_and_fresh(psd, _nodes(psd))
    assert cached == fresh


@pytest.mark.parametrize(
    "member",
    [
        "visible",
        "opacity",
        "blend_mode",
        "left",
        "top",
        "clipping",
        "fill_opacity",
        "reference_point",
        "sheet_color",
    ],
)
def test_assigning_the_current_value_leaves_the_preview_fresh(member: str) -> None:
    psd = PSDImage.open(full_name(_MASKS))
    layer = next(node for node in psd.descendants() if not node.is_group())
    current = getattr(layer, member)
    if member == "reference_point":
        current = list(current)

    setattr(layer, member, current)

    assert not psd.is_updated()


_CHANGED_VALUES: dict[str, Callable[[Any], Any]] = {
    "visible": lambda layer: not layer.visible,
    "opacity": lambda layer: 255 - layer.opacity if layer.opacity != 127 else 0,
    "blend_mode": lambda layer: (
        BlendMode.NORMAL if layer.blend_mode != BlendMode.NORMAL else BlendMode.MULTIPLY
    ),
    "left": lambda layer: layer.left + 3,
    "top": lambda layer: layer.top + 3,
    "clipping": lambda layer: not layer.clipping,
    "fill_opacity": lambda layer: 0 if layer.fill_opacity else 128,
    "reference_point": lambda layer: [layer.reference_point[0] + 1.0, 0.0],
    "sheet_color": lambda layer: (
        SheetColorType.RED
        if layer.sheet_color != SheetColorType.RED
        else SheetColorType.BLUE
    ),
}


@pytest.mark.parametrize("member", sorted(_CHANGED_VALUES))
def test_assigning_a_new_value_marks_the_preview_and_keeps_boxes_coherent(
    member: str,
) -> None:
    psd = PSDImage.open(full_name(_MASKS))
    layer = next(node for node in psd.descendants() if not node.is_group())
    before = _prime(psd)

    setattr(layer, member, _CHANGED_VALUES[member](layer))

    assert psd.is_updated()
    cached, fresh = _cached_and_fresh(psd, before)
    assert cached == fresh


def _vector_layer(psd: PSDImage) -> Any:
    return next(node for node in psd.descendants() if node.has_vector_mask())


def test_vector_mask_fill_rule_marks_the_preview_only_on_a_change() -> None:
    psd = PSDImage.open(full_name("stroke.psd"))
    mask = _vector_layer(psd).vector_mask

    mask.initial_fill_rule = mask.initial_fill_rule
    assert not psd.is_updated()

    mask.initial_fill_rule = 1 - mask.initial_fill_rule
    assert psd.is_updated()


def test_vector_mask_fill_rule_raises_before_marking() -> None:
    psd = PSDImage.open(full_name("stroke.psd"))
    mask = _vector_layer(psd).vector_mask

    with pytest.raises(ValueError):
        mask.initial_fill_rule = 2  # type: ignore[assignment]
    assert not psd.is_updated()


def test_vector_mask_fill_rule_is_created_when_the_path_has_none() -> None:
    psd = PSDImage.open(full_name("stroke.psd"))
    layer = _vector_layer(psd)
    path = layer.vector_mask.low_level.path
    path[:] = [x for x in path if not isinstance(x, InitialFillRule)]
    del layer._vector_mask
    mask = layer.vector_mask

    mask.initial_fill_rule = 1

    assert mask.initial_fill_rule == 1
    assert psd.is_updated()
    assert sum(isinstance(x, InitialFillRule) for x in mask.low_level.path) == 1
    assert layer.vector_mask.initial_fill_rule == 1
