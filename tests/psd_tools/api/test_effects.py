import logging
from collections.abc import Iterator
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from psd_tools.api import effects
from psd_tools.api.effects import Effects
from psd_tools.api.layers import Layer
from psd_tools.api.psd_image import PSDImage
from psd_tools.constants import (
    BevelDirection,
    BevelStyle,
    BevelTechnique,
    BlendMode,
    GlowSource,
    GlowTechnique,
    GradientType,
    StrokeFillType,
    StrokePosition,
    Tag,
)
from psd_tools.psd.descriptor import Bool, Descriptor, List, String, UnitFloat
from psd_tools.psd.image_resources import ImageResources
from psd_tools.terminology import Enum, Key, Unit

from ..utils import full_name

logger = logging.getLogger(__name__)


@pytest.fixture
def fixture() -> Iterator[PSDImage]:
    yield PSDImage.open(full_name("layer_effects.psd"))


def test_effects(fixture: PSDImage) -> None:
    assert isinstance(fixture[0].effects, effects.Effects)
    assert isinstance(fixture[0].effects.scale, float)
    assert fixture[0].effects.enabled is True
    for layer in fixture:
        assert layer.__repr__()
    for effect in fixture[0].effects:
        assert effect.enabled is True


def test_bevel(fixture: PSDImage) -> None:
    effect = fixture[1].effects[0]
    assert isinstance(effect, effects.BevelEmboss)
    assert not hasattr(effect, "blend_mode")
    assert effect.altitude == 30.0
    assert effect.angle == 90.0
    assert effect.anti_aliased is False
    assert effect.bevel_style == Enum.InnerBevel
    assert effect.bevel_type == Enum.SoftMatte
    assert effect.contour
    assert effect.depth == 100.0
    assert effect.direction == Enum.StampIn
    assert effect.enabled is True
    assert effect.highlight_color
    assert effect.highlight_mode is BlendMode.SCREEN
    assert effect.highlight_opacity == 50.0
    assert effect.shadow_color
    assert effect.shadow_mode is BlendMode.MULTIPLY
    assert effect.shadow_opacity == 50.0
    assert effect.size == 41.0
    assert effect.soften == 0.0
    assert effect.use_global_light is True
    assert effect.use_shape is False
    assert effect.use_texture is False


def test_bevel_global_light() -> None:
    # Global light is (-170, 40) in this file, the stored local light (120, 30).
    psd = PSDImage.open(full_name("layer_params.psd"))
    (effect,) = [
        e
        for layer in psd.descendants()
        for e in layer.effects
        if isinstance(e, effects.BevelEmboss) and e.use_global_light
    ]
    assert (effect.angle, effect.altitude) == (-170, 40.0)


def test_bevel_local_light() -> None:
    psd = PSDImage.open(full_name("layer_params.psd"))
    effect = next(
        e
        for layer in psd.descendants()
        for e in layer.effects
        if isinstance(e, effects.BevelEmboss)
    )
    effect.low_level[Key.UseGlobalAngle] = Bool(False)
    effect.low_level[Key.LocalLightingAltitude] = UnitFloat(70.0, Unit.Angle)
    assert (effect.angle, effect.altitude) == (120, 70.0)


def test_emboss(fixture: PSDImage) -> None:
    effect = fixture[2].effects[0]
    assert isinstance(effect, effects.BevelEmboss)
    assert not hasattr(effect, "blend_mode")
    assert effect.altitude == 30.0
    assert effect.angle == 90.0
    assert effect.anti_aliased is False
    assert effect.bevel_style == Enum.Emboss
    assert effect.bevel_type == Enum.SoftMatte
    assert effect.contour
    assert effect.depth == 100.0
    assert effect.direction == Enum.StampIn
    assert effect.enabled is True
    assert effect.highlight_color
    assert effect.highlight_mode is BlendMode.SCREEN
    assert effect.highlight_opacity == 50.0
    assert effect.shadow_color
    assert effect.shadow_mode is BlendMode.MULTIPLY
    assert effect.shadow_opacity == 50.0
    assert effect.size == 41.0
    assert effect.soften == 0.0
    assert effect.use_global_light is True
    assert effect.use_shape is False
    assert effect.use_texture is False


def test_outer_glow(fixture: PSDImage) -> None:
    effect = fixture[3].effects[0]
    assert isinstance(effect, effects.OuterGlow)
    assert effect.anti_aliased is False
    assert effect.blend_mode is BlendMode.SCREEN
    assert effect.choke == 0.0
    assert effect.color
    assert effect.contour
    assert effect.glow_type == Enum.SoftMatte
    assert effect.type is None  # a glow inherits the gradient mixin
    assert effect.noise == 0.0
    assert effect.opacity == 35.0
    assert effect.quality_jitter == 0.0
    assert effect.quality_range == 50.0
    assert effect.size == 41.0
    assert effect.spread == 0.0
    assert effect.gradient is None


@pytest.mark.parametrize(
    "name, spread", [("softer-spread", 50.0), ("precise-spread", 25.0)]
)
def test_outer_glow_spread_is_the_choke_not_the_jitter(
    name: str, spread: float
) -> None:
    psd = PSDImage.open(full_name(f"effects/outer-glow-{name}.psd"))
    effect = next(layer for layer in psd if layer.name == "obj").effects[0]
    assert isinstance(effect, effects.OuterGlow)
    assert effect.quality_jitter == 0.0
    assert effect.spread == spread
    assert effect.choke == spread


def test_inner_glow(fixture: PSDImage) -> None:
    effect = fixture[4].effects[0]
    assert isinstance(effect, effects.InnerGlow)
    assert effect.anti_aliased is False
    assert effect.blend_mode is BlendMode.SCREEN
    assert effect.choke == 0.0
    assert effect.color
    assert effect.contour
    assert effect.glow_source == Enum.EdgeGlow
    assert effect.glow_type == Enum.SoftMatte
    assert effect.type is None  # a glow inherits the gradient mixin
    assert effect.noise == 0.0
    assert effect.opacity == 46.0
    assert effect.quality_jitter == 0.0
    assert effect.quality_range == 50.0
    assert effect.size == 18.0
    assert effect.gradient is None


def test_inner_shadow(fixture: PSDImage) -> None:
    effect = fixture[5].effects[0]
    assert isinstance(effect, effects.InnerShadow)
    assert effect.angle == 90.0
    assert effect.anti_aliased is False
    assert effect.blend_mode is BlendMode.MULTIPLY
    assert effect.choke == 0.0
    assert effect.color
    assert effect.contour
    assert effect.distance == 18.0
    assert effect.noise == 0.0
    assert effect.opacity == 35.0
    assert effect.size == 41.0
    assert effect.use_global_light is True


def test_color_overlay(fixture: PSDImage) -> None:
    effect = fixture[6].effects[0]
    assert isinstance(effect, effects.ColorOverlay)
    assert effect.blend_mode is BlendMode.NORMAL
    assert effect.color
    assert effect.opacity == 100.0


def test_drop_shadow(fixture: PSDImage) -> None:
    effect = fixture[7].effects[0]
    assert isinstance(effect, effects.DropShadow)
    assert effect.angle == 90.0
    assert effect.anti_aliased is False
    assert effect.blend_mode is BlendMode.MULTIPLY
    assert effect.choke == 0.0
    assert effect.color
    assert effect.contour
    assert effect.layer_knocks_out is True
    assert effect.distance == 18.0
    assert effect.noise == 0.0
    assert effect.opacity == 35.0
    assert effect.size == 41.0
    assert effect.use_global_light is True


def test_gradient_overlay(fixture: PSDImage) -> None:
    effect = fixture[8].effects[0]
    assert isinstance(effect, effects.GradientOverlay)
    assert effect.aligned is True
    assert effect.angle == 87.0
    assert effect.blend_mode is BlendMode.NORMAL
    assert effect.dithered is False
    assert effect.gradient
    assert effect.offset
    assert effect.opacity == 100.0
    assert effect.reversed is False
    assert effect.scale == 100.0
    assert effect.type == Enum.Linear


def test_pattern_overlay(fixture: PSDImage) -> None:
    effect = fixture[9].effects[0]
    assert isinstance(effect, effects.PatternOverlay)
    assert effect.aligned is True
    assert effect.linked is True
    assert effect.blend_mode is BlendMode.NORMAL
    assert effect.opacity == 100.0
    assert effect.pattern
    assert effect.phase
    assert effect.scale == 100.0


def test_pattern_overlay_linked_reads_algn_while_stroke_keeps_lnkd() -> None:
    psd = PSDImage.open(full_name("effects/pattern-overlay-rotation.psd"))
    overlays = [
        (layer.name, layer.effects.pattern_overlay)
        for layer in psd
        if layer.name.startswith("overlay-")
    ]
    assert overlays
    for name, overlay in overlays:
        assert overlay is not None
        expected = "unlinked" not in name
        assert overlay.linked is expected
        assert overlay.aligned is expected

    overlay = overlays[0][1]
    assert overlay is not None
    overlay.low_level.pop(b"Algn", None)
    assert overlay.aligned is True
    assert overlay.linked is True

    stroke_psd = PSDImage.open(full_name("effects/stroke-effects.psd"))
    pattern_layer = next(
        layer for layer in stroke_psd.descendants() if layer.name == "Pattern"
    )
    stroke = pattern_layer.effects.strokes[0]
    assert stroke.linked is True
    stroke.low_level[b"Lnkd"] = Bool(False)
    assert stroke.linked is False


def test_stroke(fixture: PSDImage) -> None:
    effect = fixture[10].effects[0]
    assert isinstance(effect, effects.Stroke)
    assert effect.blend_mode is BlendMode.NORMAL
    assert effect.fill_type == Enum.SolidColor
    assert effect.opacity == 100.0
    assert effect.overprint is False
    assert effect.position == Enum.OutsetFrame
    assert effect.size == 6.0
    assert effect.color
    assert effect.gradient is None
    assert effect.pattern is None
    # One class covers all three fill shapes, so a solid-colour stroke is
    # asked about a gradient it does not have, and answers None rather than a
    # gradient type.
    assert effect.type is None


@pytest.mark.parametrize(
    "single_key, multi_key, name",
    [
        (b"DrSh", b"dropShadowMulti", "DropShadow"),
        (b"IrSh", b"innerShadowMulti", "InnerShadow"),
        (b"SoFi", b"solidFillMulti", "ColorOverlay"),
        (b"GrFl", b"gradientFillMulti", "GradientOverlay"),
        (b"FrFX", b"frameFXMulti", "Stroke"),
    ],
)
def test_multi_effects_replace_single_effects(
    single_key: bytes, multi_key: bytes, name: str
) -> None:
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    data = _effects_block(layer)
    assert data is not None
    data.clear()
    data[b"masterFXSwitch"] = Bool(True)
    single = Descriptor(classID=single_key)
    single[Key.Enabled] = Bool(True)
    single[b"present"] = Bool(True)
    single[Key.Opacity] = UnitFloat(100, Unit.Percent)
    data[single_key] = single
    view = layer.effects
    assert [effect.low_level for effect in view] == [single]

    first, second, absent, unflagged = (deepcopy(single) for _ in range(4))
    first[Key.Opacity] = UnitFloat(20, Unit.Percent)
    second[Key.Opacity] = UnitFloat(40, Unit.Percent)
    second[Key.Enabled] = Bool(False)
    absent[b"present"] = absent[Key.Enabled] = Bool(False)
    unflagged[Key.Opacity] = UnitFloat(60, Unit.Percent)
    unflagged[b"present"] = Bool(False)
    multiple = List()
    multiple.extend([first, second, absent, unflagged])
    data[multi_key] = multiple
    raw = data.tobytes()
    kind = getattr(effects, name)

    assert [effect.name for effect in view] == [name, name, name]
    assert [effect.low_level for effect in view] == [first, second, unflagged]
    assert [effect.opacity for effect in view.of_type(kind, active=True)] == [20, 60]
    unfiltered = view.of_type(kind)
    assert [effect.opacity for effect in unfiltered] == [20, 40, 60]
    assert layer.has_effects(name=name)
    assert data.tobytes() == raw

    output = BytesIO()
    psd.low_level.write(output)
    output.seek(0)
    restored = PSDImage.open(output)[0]
    block = _effects_block(restored)
    assert block is not None
    assert block.tobytes() == raw
    assert single_key in block and multi_key in block
    assert [effect.opacity for effect in restored.effects] == [20, 40, 60]

    # Descriptor order does not change which representation wins.
    del data[single_key]
    assert [effect.low_level for effect in view] == [first, second, unflagged]
    data[single_key] = single
    assert [effect.low_level for effect in view] == [first, second, unflagged]

    multiple[:] = [second]
    assert len(view) == 1
    assert not layer.has_effects(name=name)
    assert layer.has_effects(name=name, enabled=False)
    multiple[:] = [absent]
    assert len(view) == 0
    assert not layer.has_effects(enabled=False)
    multiple[:] = []
    assert len(view) == 0
    assert not layer.has_effects(enabled=False)
    del data[multi_key]
    assert [effect.low_level for effect in view] == [single]


def test_multi_precedence_preserves_unrelated_and_malformed_effects() -> None:
    layer = PSDImage.open(full_name("effects/outside-stroke.psd"))[0]
    data = _effects_block(layer)
    assert data is not None
    data.clear()
    stroke, shadow, glow, unknown = (
        Descriptor(classID=class_id)
        for class_id in (b"FrFX", b"DrSh", b"OrGl", b"XXXX")
    )
    for entry in (stroke, shadow, glow, unknown):
        entry[b"present"] = Bool(True)
    data[b"FrFX"] = stroke
    data[b"DrSh"] = shadow
    data[b"OrGl"] = glow
    multiple = List()
    multiple.extend([unknown, String("unreadable"), stroke])
    data[b"frameFXMulti"] = multiple
    data[b"dropShadowMulti"] = String("not a list")
    raw = data.tobytes()

    assert [effect.name for effect in layer.effects] == [
        "DropShadow",
        "OuterGlow",
        "Stroke",
    ]
    assert data.tobytes() == raw
    multiple.pop()
    assert [effect.low_level for effect in layer.effects] == [shadow, glow]
    del data[b"frameFXMulti"]
    multiple[:] = [stroke]
    data[b"unknownMulti"] = multiple
    assert [effect.name for effect in layer.effects] == [
        "Stroke",
        "DropShadow",
        "OuterGlow",
        "Stroke",
    ]


def test_satin(fixture: PSDImage) -> None:
    effect = fixture[11].effects[1]
    assert isinstance(effect, effects.Satin)
    assert effect.angle == -60.0
    assert effect.anti_aliased is True
    assert effect.blend_mode is BlendMode.MULTIPLY
    assert effect.color
    assert effect.contour
    assert effect.distance == 20.0
    assert effect.inverted is True
    assert effect.opacity == 50.0
    assert effect.size == 35.0


def _forge_unknown_class(layer: Layer, key: bytes, index: int = 0) -> None:
    """Give one of ``layer``'s effects a class psd-tools has no handler for.

    Nothing ships like this: Photoshop writes only classes ``_TYPES`` holds,
    so reaching the branch means forging it.

    No ``del layer._effects`` afterwards: :py:attr:`Layer.effects` is a live
    view, so callers see the forged class on their next access. A snapshot
    would be a list built before the forgery.
    """
    item = layer.effects.low_level[key]  # type: ignore[index]
    item = item[index] if isinstance(item, List) else item
    item.classID = b"XXXX"


def test_an_unknown_effect_class_is_skipped_rather_than_rejected() -> None:
    """A class with no handler here costs its effect, not every caller (#828).

    Rejecting it would make `layer.effects` raise, and `has_effects()` with
    it, and `Layer.__repr__` through that -- so a file carrying one could not
    be printed, displayed in a notebook, or composited at any log level. It is
    skipped instead, like an effect the Photoshop UI does not show.

    The descriptor it came out of is still readable, which is why the master
    switch and the scale are asserted too: only the one effect is dropped.
    """
    psd = PSDImage.open(full_name("layer_effects.psd"))
    layer = psd[10]
    assert [effect.name for effect in layer.effects] == ["Stroke"]
    scale = layer.effects.scale

    _forge_unknown_class(layer, b"FrFX")

    assert list(layer.effects) == []
    assert layer.has_effects() is False
    assert " effects" not in repr(layer)
    assert layer.effects.enabled is True
    assert layer.effects.scale == scale


def test_an_unknown_effect_class_costs_only_its_own_effect() -> None:
    """One unknown class does not take the layer's other effects with it.

    ``double-stroke-effects.psd`` carries two enabled strokes in one
    ``frameFXMulti`` list (#798), so it tells skipping the item apart from
    abandoning the layer: only if the ``continue`` sits inside the per-item
    loop does the second stroke survive the first having no handler.
    """
    psd = PSDImage.open(full_name("effects/double-stroke-effects.psd"))
    layer = psd[1]
    assert [effect.name for effect in layer.effects] == ["Stroke", "Stroke"]

    _forge_unknown_class(layer, b"frameFXMulti", index=0)

    assert [effect.name for effect in layer.effects] == ["Stroke"]
    assert layer.has_effects() is True
    assert layer.has_effects(name="Stroke") is True
    assert " effects" in repr(layer)


def test_an_effects_block_that_did_not_parse_reads_as_no_effects() -> None:
    """The other way listing a layer's effects can fail before it begins (#828).

    ``TaggedBlock.read()`` keeps the raw bytes of a block it could not parse,
    so ``self._data`` can be ``bytes``, and reading those as a descriptor
    raises -- with the bytes forged here, ``IndexError``. Unlike an unknown
    effect class this needs no forged class name, only an effects descriptor
    that will not read, so it is the more reachable of the two.

    Which exception comes out depends on the bytes, and that is the point:
    ``IndexError`` is not in the compositor's ``_UNREADABLE``, so for this
    content the guards #826 added cannot see it.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    assert layer.has_effects()

    for tag in (
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V0,
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V1,
    ):
        if tag in layer.tagged_blocks:
            layer.tagged_blocks[tag].data = b"garbagebytes"

    assert list(layer.effects) == []
    assert len(layer.effects) == 0
    assert layer.effects.enabled is False
    assert layer.effects.scale == 100.0
    assert layer.has_effects() is False
    assert " effects" not in repr(layer)


def _effects_block(layer: Layer) -> Descriptor | None:
    """The layer's effects descriptor straight out of the low-level structure.

    The route :py:meth:`Layer.has_effects` documents in place of an API for
    block presence, so the tests below can say "the block is still there"
    without going through the proxy that is under test.
    """
    for tag in (
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V0,
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V1,
    ):
        if tag in layer.tagged_blocks:
            data = layer.tagged_blocks.get_data(tag)
            return data if isinstance(data, Descriptor) else None
    return None


def test_a_block_listing_nothing_is_not_effects() -> None:
    """``has_effects(enabled=False)`` follows the fx list, not the block (#830).

    ``KnockoutGroup`` carries an effects block whose entries are all neither
    present nor enabled -- Photoshop writes the block when the first effect is
    attached and leaves it once the last is removed.
    """
    psd = PSDImage.open(full_name("transparency/knockout-deep-normal.psd"))
    layer = psd[2]
    assert layer.name == "KnockoutGroup"

    block = _effects_block(layer)
    assert block is not None
    assert bool(block.get(b"masterFXSwitch")) is True
    entries = [
        entry
        for key in block
        for entry in (block[key] if isinstance(block[key], List) else [block[key]])
        if isinstance(entry, Descriptor)
    ]
    assert entries
    assert [bool(entry.get(Key.Enabled)) for entry in entries] == [False] * len(entries)
    assert [bool(entry.get(b"present")) for entry in entries] == [False] * len(entries)

    assert len(layer.effects) == 0
    assert layer.has_effects() is False
    assert layer.has_effects(enabled=False) is False
    # The named form asks the fx list too, not the block.
    assert layer.has_effects(enabled=False, name="DropShadow") is False
    assert layer.has_effects(enabled=False, name="BevelEmboss") is False


def test_an_enabled_effect_is_listed_whether_or_not_it_is_present() -> None:
    """Photoshop draws an effect by ``enab`` alone (#1149).

    ``Фигура 1`` is Photoshop-written with a drop shadow and a bevel that are
    ``present=False`` and ``enab=True``.
    """
    layer = PSDImage.open(full_name("layer_comps.psd"))[1]
    block = _effects_block(layer)
    assert block is not None
    entries = [block[key] for key in block if isinstance(block[key], Descriptor)]
    assert [bool(entry.get(b"present")) for entry in entries] == [False, False]

    assert [effect.name for effect in layer.effects] == ["DropShadow", "BevelEmboss"]
    assert layer.has_effects() is True


def test_malformed_flags_list_no_effect() -> None:
    """The fx list and ``Effect.present`` read a flag the same way."""
    layer = PSDImage.open(full_name("effects/outside-stroke.psd"))[0]
    block = _effects_block(layer)
    assert block is not None
    entries = [block[key] for key in block if isinstance(block[key], Descriptor)]
    assert len(layer.effects) > 0

    for entry in entries:
        entry[b"present"] = entry[Key.Enabled] = String("y")  # type: ignore[assignment]

    assert len(layer.effects) == 0


def test_effects_follows_a_block_attached_after_it_was_read() -> None:
    """The additive half of the live view: a block set later is seen.

    A proxy that snapshotted the layer's effects would put this out of reach
    without ``del layer._effects``, and would be masked by any caller that
    sets its block before anything reads ``layer.effects``.

    ``view`` is taken, and read, while the layer still has no block, and is
    asserted on alongside every fresh ``layer.effects``. Without it the test
    would pass on the de-memoisation alone -- a proxy that still froze its
    own descriptor would go unnoticed, since each access hands back a new one.
    """
    psd = PSDImage.open(full_name("layer_comps.psd"))
    layer = psd[3]
    assert _effects_block(layer) is None
    view = layer.effects
    assert len(view) == 0
    assert view.enabled is False

    overlay = Descriptor(classID=b"SoFi")
    overlay[Key.Enabled] = Bool(True)
    overlay[b"present"] = Bool(True)
    block = Descriptor(classID=b"null")
    block[b"masterFXSwitch"] = Bool(True)
    block[b"solidFill"] = overlay
    layer.tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, block)

    assert [effect.name for effect in layer.effects] == ["ColorOverlay"]
    assert [effect.name for effect in view] == ["ColorOverlay"]
    assert layer.effects.enabled is True
    assert view.enabled is True
    assert layer.has_effects() is True
    assert layer.has_effects(name="ColorOverlay") is True
    assert view.color_overlays

    # And the structural flags too, which a snapshot would freeze along with
    # the list. ``set_data`` stores a ``DescriptorBlock2`` of its own, so these
    # go at what the layer now holds rather than at what was handed to it.
    stored = _effects_block(layer)
    assert stored is not None
    stored[b"masterFXSwitch"] = Bool(False)
    assert layer.effects.enabled is False
    assert view.enabled is False
    assert layer.has_effects() is False
    # Switching the master off greys the fx list out; it does not empty it.
    assert layer.has_effects(enabled=False) is True
    assert len(view) == 1
    stored[b"solidFill"][b"present"] = Bool(False)  # type: ignore[index]
    stored[b"solidFill"][Key.Enabled] = Bool(False)  # type: ignore[index]
    assert layer.has_effects(enabled=False) is False
    assert len(view) == 0


def test_items_hands_out_a_list_that_cannot_write_back() -> None:
    """``items`` is not the internal list, so a caller cannot empty it.

    Held as one proxy throughout: re-reading ``layer.effects`` would pass on
    the de-memoisation alone, and the point here is the list.
    """
    effects = PSDImage.open(full_name("layer_effects.psd"))[10].effects
    assert [effect.name for effect in effects.items] == ["Stroke"]

    effects.items.clear()

    assert len(effects) == 1
    assert [effect.name for effect in effects.items] == ["Stroke"]


def test_an_absent_reporting_enum_is_not_fabricated() -> None:
    """The reporting-only enums answer None instead of inventing a default.

    Only ``type`` reaches the absent case on a real file; most corpus effects
    that expose it never write the key. The other keys are written by every
    file there is, so taking the key away is the only way to ask them the
    question at all.
    """
    psd = PSDImage.open(full_name("layer_effects.psd"))

    stroke = psd[10].effects[0]
    assert isinstance(stroke, effects.Stroke)
    assert stroke.position == Enum.OutsetFrame
    assert stroke.fill_type == Enum.SolidColor
    del stroke.low_level[Key.Style]
    del stroke.low_level[Key.PaintType]
    assert stroke.position is None
    assert stroke.fill_type is None

    glow = psd[3].effects[0]
    assert isinstance(glow, effects.OuterGlow)
    assert glow.glow_type == Enum.SoftMatte
    del glow.low_level[Key.GlowTechnique]
    assert glow.glow_type is None

    inner = psd[4].effects[0]
    assert isinstance(inner, effects.InnerGlow)
    assert inner.glow_source == Enum.EdgeGlow
    del inner.low_level[Key.InnerGlowSource]
    assert inner.glow_source is None

    bevel = psd[1].effects[0]
    assert isinstance(bevel, effects.BevelEmboss)
    assert bevel.bevel_type == Enum.SoftMatte
    assert bevel.bevel_style == Enum.InnerBevel
    assert bevel.direction == Enum.StampIn
    del bevel.low_level[Key.BevelTechnique]
    del bevel.low_level[Key.BevelStyle]
    del bevel.low_level[Key.BevelDirection]
    assert bevel.bevel_type is None
    assert bevel.bevel_style is None
    assert bevel.direction is None
    # The blend modes are not in this set: an absent one really does mean
    # Normal, which is why #831 keeps their defaults along with opacity's.
    assert bevel.highlight_mode is BlendMode.SCREEN
    assert bevel.shadow_mode is BlendMode.MULTIPLY


def test_the_documented_edit_recipe_survives_a_save(tmp_path: Path) -> None:
    """The module docstring's editing recipe, run exactly as it is written.

    It is the one workflow this module sanctions, and the failure it guards
    against is invisible short of a save: a unit given as raw bytes reads
    back correctly and only raises in ``write()``.
    """
    psd = PSDImage.open(full_name("layer_effects.psd"))
    psd[6].effects[0].low_level[Key.Opacity] = UnitFloat(50.0, Unit.Percent)
    psd.mark_updated()

    out = tmp_path / "edited.psd"
    psd.save(out)

    assert PSDImage.open(out)[6].effects[0].opacity == 50.0


def test_scale_answers_where_there_is_no_block() -> None:
    """``scale`` answers on the same guard ``enabled`` answers False on.

    Reading the fx list's scale off a layer that has no fx list is not an
    error the caller can do anything with, and the two properties disagreeing
    about the same ``self._data is None`` would give the proxy two contracts.
    100.0 is also what a block that omits the key answers, so a layer with a
    block and one without agree.
    """
    psd = PSDImage.open(full_name("hidden-groups.psd"))
    # Selected on block presence, not on ``has_effects()``, which asks what the
    # fx list shows: a different question from the ``self._data is None`` guard
    # this test is about (#845).
    plain = next(
        layer
        for layer in psd.descendants()
        if _effects_block(layer) is None
        and not any(tag in layer.tagged_blocks for tag in effects._EFFECTS_TAGS)
    )

    assert plain.effects.enabled is False
    assert plain.effects.scale == 100.0


def test_an_unreadable_effect_value_degrades_to_the_default() -> None:
    descriptor = Descriptor(
        items={Key.Blur: String("x"), b"useShape": String("y")}  # type: ignore[arg-type]
    )
    effect = effects.BevelEmboss(descriptor, ImageResources())

    assert effect.soften == 0.0
    assert effect.size == 0.0
    assert effect.use_shape is False


def test_effect_enums_are_members_that_still_equal_the_raw_code() -> None:
    psd = PSDImage.open(full_name("layer_effects.psd"))
    stroke = psd[10].effects[0]
    assert isinstance(stroke, effects.Stroke)
    assert stroke.position is StrokePosition.OUTSIDE
    assert stroke.fill_type is StrokeFillType.SOLID_COLOR
    assert stroke.position == b"OutF"
    assert {b"OutF": 1}[stroke.position] == 1
    glow = psd[3].effects[0]
    assert isinstance(glow, effects.OuterGlow)
    assert glow.glow_type is GlowTechnique.SOFT_MATTE
    inner = psd[4].effects[0]
    assert isinstance(inner, effects.InnerGlow)
    assert inner.glow_source is GlowSource.EDGE
    bevel = psd[1].effects[0]
    assert isinstance(bevel, effects.BevelEmboss)
    assert bevel.bevel_type is BevelTechnique.SOFT_MATTE
    assert bevel.bevel_style is BevelStyle.INNER_BEVEL
    assert bevel.direction is BevelDirection.STAMP_IN
    gradients = [
        e
        for layer in psd
        for e in layer.effects
        if isinstance(e, effects.GradientOverlay)
    ]
    assert gradients[0].type is GradientType.LINEAR


@pytest.mark.parametrize(
    "index, effect_cls, prop, key",
    [
        (10, effects.Stroke, "position", Key.Style),
        (10, effects.Stroke, "fill_type", Key.PaintType),
        (3, effects.OuterGlow, "glow_type", Key.GlowTechnique),
        (4, effects.InnerGlow, "glow_source", Key.InnerGlowSource),
        (1, effects.BevelEmboss, "bevel_type", Key.BevelTechnique),
        (1, effects.BevelEmboss, "bevel_style", Key.BevelStyle),
        (1, effects.BevelEmboss, "direction", Key.BevelDirection),
    ],
)
def test_an_unrecognised_effect_enum_reads_as_none(
    caplog: pytest.LogCaptureFixture,
    index: int,
    effect_cls: type,
    prop: str,
    key: Key,
) -> None:
    effect = PSDImage.open(full_name("layer_effects.psd"))[index].effects[0]
    assert isinstance(effect, effect_cls)
    assert getattr(effect, prop) is not None
    effect.low_level[key].enum = b"nope"
    with caplog.at_level(logging.DEBUG, logger="psd_tools.api._descriptor"):
        assert getattr(effect, prop) is None
    assert "Cannot read" in caplog.text


_NOT_IN_TERMINOLOGY = (GradientType.SHAPE_BURST, BevelStyle.STROKE_EMBOSS)


@pytest.mark.parametrize(
    "enum_cls",
    [
        BevelDirection,
        BevelStyle,
        BevelTechnique,
        GlowSource,
        GlowTechnique,
        GradientType,
        StrokeFillType,
        StrokePosition,
    ],
)
def test_effect_enum_codes_match_the_terminology(enum_cls: Any) -> None:
    for member in enum_cls:
        if member in _NOT_IN_TERMINOLOGY:
            continue
        assert Enum(member.value)


@pytest.mark.parametrize(
    "layer_name, effect_cls, expected",
    [
        (
            "bevel-stroke-emboss",
            effects.BevelEmboss,
            {"bevel_style": BevelStyle.STROKE_EMBOSS},
        ),
        (
            "bevel-pillow-precise",
            effects.BevelEmboss,
            {
                "bevel_style": BevelStyle.PILLOW_EMBOSS,
                "bevel_type": BevelTechnique.PRECISE_MATTE,
                "direction": BevelDirection.STAMP_OUT,
            },
        ),
        (
            "bevel-outer-slope",
            effects.BevelEmboss,
            {
                "bevel_style": BevelStyle.OUTER_BEVEL,
                "bevel_type": BevelTechnique.SLOPE_LIMIT_MATTE,
            },
        ),
        (
            "inner-glow-center-precise",
            effects.InnerGlow,
            {
                "glow_type": GlowTechnique.PRECISE_MATTE,
                "glow_source": GlowSource.CENTER,
            },
        ),
        ("stroke-shapeburst", effects.Stroke, {"type": GradientType.SHAPE_BURST}),
        ("stroke-radial", effects.Stroke, {"type": GradientType.RADIAL}),
        ("stroke-angle", effects.Stroke, {"type": GradientType.ANGLE}),
        ("stroke-diamond", effects.Stroke, {"type": GradientType.DIAMOND}),
        ("stroke-reflected", effects.Stroke, {"type": GradientType.REFLECTED}),
    ],
)
def test_effect_enums_read_the_codes_photoshop_writes(
    layer_name: str, effect_cls: type, expected: dict[str, Any]
) -> None:
    psd = PSDImage.open(full_name("effects/effect-enums.psd"))
    layer = next(layer for layer in psd if layer.name == layer_name)
    effect = next(e for e in layer.effects if isinstance(e, effect_cls))
    for prop, member in expected.items():
        assert getattr(effect, prop) is member


_PHOTOSHOP_EFFECT_BLEND_MODES = {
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


@pytest.mark.parametrize("code, expected", _PHOTOSHOP_EFFECT_BLEND_MODES.items())
def test_effect_blend_mode_reads_the_code_photoshop_writes(
    code: str, expected: BlendMode
) -> None:
    psd = PSDImage.open(full_name("effects/blend-modes.psd"))
    layer = next(layer for layer in psd if layer.name == f"shadow-{code}")
    effect = next(e for e in layer.effects if isinstance(e, effects.DropShadow))
    assert effect.low_level[Key.Mode].enum == code.encode()
    assert effect.blend_mode is expected


def test_bevel_blend_modes_read_the_codes_photoshop_writes() -> None:
    psd = PSDImage.open(full_name("effects/blend-modes.psd"))
    layer = next(layer for layer in psd if layer.name == "bevel-modes")
    bevel = next(e for e in layer.effects if isinstance(e, effects.BevelEmboss))
    assert bevel.highlight_mode is BlendMode.COLOR_DODGE
    assert bevel.shadow_mode is BlendMode.COLOR_BURN


def test_effect_blend_mode_reads_the_terminology_code_older_files_write() -> None:
    psd = PSDImage.open(full_name("layer_effects.psd"))
    modes = {
        e.blend_mode
        for layer in psd.descendants()
        for e in layer.effects
        if isinstance(e, effects.DropShadow)
    }
    assert BlendMode.MULTIPLY in modes


@pytest.mark.parametrize(
    "layer_name, effect_cls, getter, key",
    [
        ("shadow-multiply", effects.DropShadow, "blend_mode", Key.Mode),
        ("bevel-modes", effects.BevelEmboss, "highlight_mode", Key.HighlightMode),
        ("bevel-modes", effects.BevelEmboss, "shadow_mode", Key.ShadowMode),
    ],
)
def test_an_unrecognised_effect_blend_mode_reads_as_normal(
    layer_name: str,
    effect_cls: type,
    getter: str,
    key: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    psd = PSDImage.open(full_name("effects/blend-modes.psd"))
    layer = next(layer for layer in psd if layer.name == layer_name)
    effect = next(e for e in layer.effects if isinstance(e, effect_cls))
    effect.low_level[key].enum = b"nope"
    with caplog.at_level("DEBUG", logger="psd_tools.api._descriptor"):
        assert getattr(effect, getter) is BlendMode.NORMAL
    assert "Cannot read" in caplog.text


def test_photoshop_writes_every_blend_mode_but_pass_through() -> None:
    assert set(_PHOTOSHOP_EFFECT_BLEND_MODES.values()) == set(BlendMode) - {
        BlendMode.PASS_THROUGH
    }


def test_clearing_present_does_not_change_the_render() -> None:
    """The compositor draws an enabled effect whatever ``present`` says (#1149)."""
    pytest.importorskip("aggdraw")
    pytest.importorskip("scipy")
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    expected = psd.composite(force=True)
    block = _effects_block(layer)
    assert block is not None
    for key in block:
        entries = block[key] if isinstance(block[key], List) else [block[key]]
        for entry in entries:
            if isinstance(entry, Descriptor):
                entry[b"present"] = Bool(False)

    assert len(layer.effects) > 0
    assert psd.composite(force=True).tobytes() == expected.tobytes()


def _stacked_view(master: bool) -> Effects:
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    data = _effects_block(layer)
    assert data is not None
    data.clear()
    data[b"masterFXSwitch"] = Bool(master)
    entries = List()
    for opacity, enabled in ((20, True), (40, False), (60, True)):
        entry = Descriptor(classID=b"FrFX")
        entry[Key.Enabled] = Bool(enabled)
        entry[b"present"] = Bool(True)
        entry[Key.Opacity] = UnitFloat(opacity, Unit.Percent)
        entries.append(entry)
    data[b"frameFXMulti"] = entries
    shadow = Descriptor(classID=b"DrSh")
    shadow[Key.Enabled] = Bool(True)
    data[b"DrSh"] = shadow
    bevel = Descriptor(classID=b"ebbl")
    bevel[Key.Enabled] = Bool(True)
    data[b"ebbl"] = bevel
    return layer.effects


def test_typed_accessors_list_every_listed_effect() -> None:
    view = _stacked_view(master=True)
    assert [s.opacity for s in view.strokes] == [20, 40, 60]
    assert all(isinstance(s, effects.Stroke) for s in view.strokes)
    assert len(view.drop_shadows) == 1
    assert view.color_overlays == []
    assert isinstance(view.bevel_emboss, effects.BevelEmboss)
    assert view.outer_glow is None
    assert view.satin is None


def test_of_type_and_active_follow_master_switch() -> None:
    on = _stacked_view(master=True)
    assert [s.opacity for s in on.of_type(effects.Stroke, active=True)] == [20, 60]
    assert len(on.active) == 4
    assert [s.low_level for s in on.of_type(effects.Stroke)] == [
        s.low_level for s in on.strokes
    ]

    off = _stacked_view(master=False)
    assert off.active == []
    assert off.of_type(effects.Stroke, active=True) == []
    assert len(off.strokes) == 3


def test_of_type_accepts_a_base_class() -> None:
    view = _stacked_view(master=True)
    assert len(view.of_type(effects._Effect)) == 5


def test_single_slot_accessor_reads_the_listed_effect() -> None:
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    view = psd[0].effects
    assert view.satin is None
    assert view.strokes


def test_find_is_deprecated_and_matches_of_type() -> None:
    view = _stacked_view(master=True)
    with pytest.warns(DeprecationWarning, match="find"):
        found = list(view.find("stroke"))
    assert [e.low_level for e in found] == [
        e.low_level for e in view.of_type(effects.Stroke, active=True)
    ]
    with pytest.warns(DeprecationWarning):
        assert len(list(view.find("stroke", enabled=False))) == 3
    with pytest.warns(DeprecationWarning):
        assert list(view.find("nonsense")) == []


@pytest.mark.parametrize(
    "key, attr, cls",
    [
        (b"IrGl", "inner_glow", "InnerGlow"),
        (b"OrGl", "outer_glow", "OuterGlow"),
        (b"patternFill", "pattern_overlay", "PatternOverlay"),
        (b"ChFX", "satin", "Satin"),
        (b"ebbl", "bevel_emboss", "BevelEmboss"),
    ],
)
def test_single_slot_accessor_returns_its_own_kind(
    key: bytes, attr: str, cls: str
) -> None:
    layer = PSDImage.open(full_name("effects/outside-stroke.psd"))[0]
    view = layer.effects
    data = _effects_block(layer)
    assert data is not None
    entry = Descriptor(classID=key)
    entry[Key.Enabled] = Bool(True)
    data[key] = entry
    assert type(getattr(view, attr)).__name__ == cls


@pytest.mark.parametrize(
    "index, key, name",
    [(8, b"Algn", "aligned"), (9, b"Algn", "aligned"), (10, b"Lnkd", "linked")],
)
def test_absent_alignment_key_reads_true(
    fixture: PSDImage, index: int, key: bytes, name: str
) -> None:
    effect = fixture[index].effects[0]
    effect.low_level.pop(key, None)
    assert getattr(effect, name) is True
