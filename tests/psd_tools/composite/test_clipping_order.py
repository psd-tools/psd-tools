"""Clipping fixtures: Copyright (c) 2026 PSD fixture contributors.

The repository's MIT LICENSE applies to these self-authored fixtures.
"""

import copy
import io
from typing import Any, Literal

import numpy as np
import pytest
from PIL import Image

from psd_tools.api.effects import ColorOverlay, Satin

pytest.importorskip("aggdraw")
pytest.importorskip("scipy")

from psd_tools.api.layers import Artboard, Group, PixelLayer
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite import reach
from psd_tools.composite.composite import (
    _OVERLAY_DRAWS,
    Compositor,
    _clips_after_overlay,
)
from psd_tools.constants import BlendMode, Tag
from psd_tools.psd.descriptor import Bool, Descriptor, Double, List
from psd_tools.terminology import Key

from ..utils import full_name

pytestmark = pytest.mark.parametrize("force", [False, True])


@pytest.fixture
def psd() -> PSDImage:
    return PSDImage.open(full_name("clipping-order/clipping-interior-independent.psd"))


def render(psd: PSDImage, force: bool) -> np.ndarray:
    image = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert image is not None
    return np.asarray(image.convert("RGBA"))


def assert_existing_order(psd: PSDImage, force: bool) -> None:
    actual = render(psd, force)
    psd[0].tagged_blocks.set_data(Tag.BLEND_INTERIOR_ELEMENTS, 0)
    np.testing.assert_array_equal(actual, render(psd, force))


@pytest.mark.parametrize(
    "filename",
    [
        "clipping-independent.psd",
        "clipping-grouped.psd",
        "clipping-interior-independent.psd",
        "clipping-interior-grouped.psd",
        "clipping-overlay-disabled.psd",
        "clipping-color-overlay-half.psd",
        "clipping-color-overlay-multiply.psd",
        "clipping-gradient-overlay.psd",
        "clipping-gradient-overlay-half.psd",
    ],
)
def test_photoshop_clipping_order(filename: str, force: bool) -> None:
    psd = PSDImage.open(full_name("clipping-order/" + filename))
    # These merged previews contain the independently exported Photoshop pixels.
    expected = psd.topil(apply_icc=False)
    assert expected is not None
    np.testing.assert_array_equal(render(psd, force), expected.convert("RGBA"))


@pytest.mark.parametrize(
    "case",
    [
        "normal",
        "half",
        "multiply",
        "screen",
        "dodge",
        "mask",
        "maskhalf-clear",
        "maskhalf-half",
        "maskhalf-multiply",
        "small",
        "opacity",
        "fill",
        "basemultiply",
        "flag1",
    ],
)
def test_photoshop_independent_clips_without_transparency_shapes(
    case: str, force: bool
) -> None:
    psd = PSDImage.open(
        full_name(f"clipping-order/clipping-independent-no-shapes-{case}.psd")
    )
    expected = psd.topil(apply_icc=False)
    assert expected is not None
    np.testing.assert_allclose(
        render(psd, force).astype(float),
        np.asarray(expected.convert("RGBA"), dtype=float),
        atol=1,
    )


@pytest.mark.parametrize("viewport", [(0, 0, 4, 4), (0, 0, 32, 4), (2, 20, 5, 31)])
def test_independent_clips_without_transparency_shapes_in_cropped_render(
    viewport: tuple[int, int, int, int], force: bool
) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    left, top, right, bottom = viewport
    cropped = psd.composite(
        viewport=viewport, ignore_preview=True, force=force, apply_icc=False
    )
    assert cropped is not None
    np.testing.assert_array_equal(
        np.asarray(cropped.convert("RGBA")),
        render(psd, force)[top:bottom, left:right],
    )


def test_grouped_clips_keep_the_viewport_cull(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    psd[1].tagged_blocks.set_data(Tag.BLEND_CLIPPING_ELEMENTS, 1)
    compositor = Compositor(
        (0, 0, 4, 4), np.zeros((4, 4, 3)), np.zeros((4, 4, 1)), force=force
    )
    assert not compositor._accepts(psd[1], False)


@pytest.mark.parametrize(
    "filename",
    [
        "smart-overlay-10.psd",
        "smart-complex-no-adjustment.psd",
        "smart-complex-invert.psd",
        "smart-partial-both.psd",
    ],
)
def test_photoshop_smart_object_clipping(filename: str, force: bool) -> None:
    psd = PSDImage.open(full_name("clipping-order/" + filename))
    reference = (
        Image.open(full_name("clipping-order/smart-partial-both.png"))
        if filename == "smart-partial-both.psd"
        else psd.topil(apply_icc=False)
    )
    assert reference is not None
    expected = np.asarray(reference.convert("RGBA"), dtype=float)
    actual = render(psd, force).astype(float)
    np.testing.assert_array_equal(actual[:, :, 3], expected[:, :, 3])
    alpha = expected[:, :, 3:4] / 255
    np.testing.assert_allclose(
        actual[:, :, :3] * alpha, expected[:, :, :3] * alpha, atol=1
    )


def test_photoshop_clipping_with_glows_and_shadow(force: bool) -> None:
    psd = PSDImage.open(full_name("clipping-order/smart-complex-four-10.psd"))
    expected = np.asarray(
        Image.open(full_name("clipping-order/smart-complex-four-10.png")).convert(
            "RGBA"
        ),
        dtype=float,
    )
    actual = render(psd, force).astype(float)
    # The interior isolates ordering from the undrawn inner shadow and glow at
    # the edge; Vibrance is also undrawn, so this is not a whole-image
    # fidelity assertion.
    np.testing.assert_allclose(actual[16:48, 16:48], expected[16:48, 16:48], atol=5)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("effect_id", [b"IrSh", b"IrGl", b"OrGl", b"ebbl", b"ChFX"])
def test_undrawn_effects_do_not_change_clipping_order(
    psd: PSDImage, force: bool, index: int, effect_id: bytes
) -> None:
    expected = render(psd, force)
    data = copy.deepcopy(
        psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    )
    if index == 1:
        del data[b"SoFi"]
    effect = Descriptor(classID=effect_id)
    effect[b"present"] = effect[Key.Enabled] = Bool(True)
    data[b"extra"] = effect
    psd[index].tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, data)
    assert any(item.low_level.classID == effect_id for item in psd[index].effects)
    np.testing.assert_array_equal(render(psd, force), expected)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("effect_id", [b"FrFX", b"DrSh"])
def test_other_rendered_effects_keep_existing_order(
    psd: PSDImage, force: bool, index: int, effect_id: bytes
) -> None:
    del force
    data = copy.deepcopy(
        psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    )
    if index == 1:
        del data[b"SoFi"]
    effect = Descriptor(classID=effect_id)
    effect[b"present"] = effect[Key.Enabled] = Bool(True)
    data[b"extra"] = effect
    psd[index].tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, data)
    assert not _clips_after_overlay(psd[0], psd[0].clip_layers)


def test_registered_overlay_changes_clipping_eligibility(
    psd: PSDImage, force: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    del force
    data = psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    effect = Descriptor(classID=b"ChFX")
    effect[b"present"] = effect[Key.Enabled] = Bool(True)
    data[b"extra"] = effect
    assert _clips_after_overlay(psd[0], psd[0].clip_layers)
    monkeypatch.setitem(_OVERLAY_DRAWS, Satin, _OVERLAY_DRAWS[ColorOverlay])  # type: ignore[index, misc]
    assert not _clips_after_overlay(psd[0], psd[0].clip_layers)


@pytest.mark.parametrize(
    "tag", [Tag.BLEND_INTERIOR_ELEMENTS, Tag.BLEND_CLIPPING_ELEMENTS]
)
@pytest.mark.parametrize("value", [None, 2])
def test_explicit_flags(
    psd: PSDImage, force: bool, tag: Tag, value: int | None
) -> None:
    if value is None:
        del psd[0].tagged_blocks[tag]
    else:
        psd[0].tagged_blocks.set_data(tag, value)
    assert_existing_order(psd, force)


@pytest.mark.parametrize("master", [False, True])
def test_disabled_effects(psd: PSDImage, force: bool, master: bool) -> None:
    expected = render(psd, force)
    data = psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    (data if master else data[b"SoFi"])[
        b"masterFXSwitch" if master else Key.Enabled
    ] = Bool(False)
    np.testing.assert_array_equal(render(psd, force), expected)


def test_disabled_overlay_skips_shape_scan(
    psd: PSDImage, force: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    del force
    data = psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    data[b"SoFi"][Key.Enabled] = Bool(False)
    calls: list[PixelLayer] = []
    original = PixelLayer.numpy

    def tracked_numpy(
        layer: PixelLayer, channel: str | None = None, real_mask: bool = True
    ) -> np.ndarray | None:
        if channel == "shape":
            calls.append(layer)
        return original(layer, channel, real_mask)

    monkeypatch.setattr(PixelLayer, "numpy", tracked_numpy)
    assert not _clips_after_overlay(psd[0], psd[0].clip_layers)
    assert calls == []


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "property,value",
    [("opacity", 128), ("fill_opacity", 128), ("blend_mode", BlendMode.MULTIPLY)],
)
def test_blending_options(
    psd: PSDImage, force: bool, index: int, property: str, value: int | BlendMode
) -> None:
    expected = render(psd, force).astype(float)
    setattr(psd[index], property, value)
    if index == 1 and property == "opacity":
        expected[8:56, 8:56, :3] = (
            expected[8:56, 8:56, :3] * 128 + np.array([192, 48, 48]) * 127
        ) / 255
        np.testing.assert_allclose(render(psd, force), expected, atol=1)
    elif index == 1 and property == "blend_mode":
        expected[8:56, 8:56, :3] *= np.array([192, 48, 48]) / 255
        np.testing.assert_allclose(render(psd, force), expected, atol=1)
    else:
        assert_existing_order(psd, force)


@pytest.mark.parametrize(
    "blend_mode", [BlendMode.SCREEN, BlendMode.HUE, BlendMode.COLOR_DODGE]
)
@pytest.mark.parametrize("base_alpha", [128, 255])
def test_clip_blend_uses_styled_base_color(
    psd: PSDImage, force: bool, blend_mode: BlendMode, base_alpha: int
) -> None:
    base = psd[0]
    replacement = PixelLayer.frompil(
        Image.new("RGBA", base.size, (32, 64, 128, base_alpha)), psd, left=8, top=8
    )
    replacement.tagged_blocks.update(copy.deepcopy(base.tagged_blocks))
    psd.remove(replacement)
    psd[0] = replacement
    pixels = psd[1].topil()
    assert pixels is not None
    pixels.putalpha(128)
    clip = PixelLayer.frompil(pixels, psd, left=8, top=8)
    psd.remove(clip)
    psd[1] = clip
    clip.clipping = True
    clip.blend_mode = blend_mode
    clip.opacity = 161
    clip.create_mask(Image.new("L", clip.size, 128))
    clip.tagged_blocks.set_data(Tag.TRANSPARENCY_SHAPES_LAYER, 0)
    record = psd.low_level.tobytes()
    actual = render(psd, force)
    assert psd.low_level.tobytes() == record

    # An opaque Normal overlay replaces paint, not the base's coverage.
    flat = PixelLayer.frompil(
        Image.new("RGBA", replacement.size, (192, 48, 48, base_alpha)),
        psd,
        left=8,
        top=8,
    )
    psd.remove(flat)
    psd[0] = flat
    np.testing.assert_array_equal(actual, render(psd, force))


@pytest.mark.parametrize("blend_mode", [BlendMode.DISSOLVE, BlendMode.PASS_THROUGH])
def test_non_color_clip_blends_keep_existing_order(
    psd: PSDImage, force: bool, blend_mode: BlendMode
) -> None:
    psd[1].blend_mode = blend_mode
    assert_existing_order(psd, force)


@pytest.mark.parametrize("index", [0, 1])
def test_masks(psd: PSDImage, force: bool, index: int) -> None:
    expected = render(psd, force).astype(float)
    psd[index].create_mask(Image.new("L", psd[index].size, 128))
    if index == 1:
        expected[8:56, 8:56, :3] = (
            expected[8:56, 8:56, :3] * 128 + np.array([192, 48, 48]) * 127
        ) / 255
        np.testing.assert_allclose(render(psd, force), expected, atol=1)
    else:
        assert_existing_order(psd, force)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "tag,value",
    [(Tag.KNOCKOUT_SETTING, 1), (Tag.CHANNEL_BLENDING_RESTRICTIONS_SETTING, [0])],
)
def test_advanced_blending(
    psd: PSDImage, force: bool, index: int, tag: Tag, value: int | list[int]
) -> None:
    psd[index].tagged_blocks.set_data(tag, value)
    assert_existing_order(psd, force)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("channel", [False, True])
def test_blend_if(psd: PSDImage, force: bool, index: int, channel: bool) -> None:
    ranges = psd[index].low_level.blending_ranges
    target = ranges.channel_ranges[0] if channel else ranges.composite_ranges
    target[0] = (0, 32768)
    assert_existing_order(psd, force)


@pytest.mark.parametrize(
    "filename",
    [
        "clipping-color-overlay-half.psd",
        "clipping-color-overlay-multiply.psd",
        "clipping-gradient-overlay.psd",
        "clipping-gradient-overlay-half.psd",
    ],
)
def test_overlay_order_differs_from_effect_last(filename: str, force: bool) -> None:
    psd = PSDImage.open(full_name("clipping-order/" + filename))
    assert _clips_after_overlay(psd[1], psd[1].clip_layers)
    actual = render(psd, force)
    psd[1].tagged_blocks.set_data(Tag.BLEND_INTERIOR_ELEMENTS, 0)
    assert not np.array_equal(actual, render(psd, force))


@pytest.mark.parametrize(
    "filename",
    [
        "clipping-independent-multiply-base-screen-clip.psd",
        "clipping-independent-multiply-base-soft-edge.psd",
        "clipping-independent-multiply-base-half-opacity.psd",
    ],
)
def test_photoshop_clipped_layers_group_option(filename: str, force: bool) -> None:
    psd = PSDImage.open(full_name("clipping-order/" + filename))
    expected = psd.topil(apply_icc=False)
    assert expected is not None
    # Rounding of a 50% alpha or a Screen blend can differ by one level.
    np.testing.assert_allclose(
        render(psd, force), np.asarray(expected.convert("RGBA")), atol=1
    )


@pytest.mark.parametrize(
    "filename",
    [
        "clipping-independent-multiply-base.psd",
        "clipping-grouped-multiply-base.psd",
    ],
)
def test_exact_clipped_layers_group_option(filename: str, force: bool) -> None:
    psd = PSDImage.open(full_name("clipping-order/" + filename))
    expected = psd.topil(apply_icc=False)
    assert expected is not None
    np.testing.assert_array_equal(render(psd, force), expected.convert("RGBA"))


def test_group_option_changes_a_non_normal_base(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-multiply-base.psd")
    )
    independent = render(psd, force)
    psd[1].tagged_blocks.set_data(Tag.BLEND_CLIPPING_ELEMENTS, 1)
    assert not np.array_equal(independent, render(psd, force))


def test_translucent_clip_blends_with_styled_base(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-multiply-translucent-clip.psd")
    )
    expected = psd.topil(apply_icc=False)
    assert expected is not None
    # The two round a 50% opacity to different bytes.
    np.testing.assert_allclose(
        render(psd, force), np.asarray(expected.convert("RGBA")), atol=1
    )


@pytest.mark.parametrize("index", [0, 1])
def test_additional_effects(psd: PSDImage, force: bool, index: int) -> None:
    data = psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    if index == 0:
        data[b"solidFillMulti"] = List([data[b"SoFi"], copy.deepcopy(data[b"SoFi"])])
        del data[b"SoFi"]
    else:
        psd[1].tagged_blocks.set_data(
            Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, copy.deepcopy(data)
        )
    assert_existing_order(psd, force)


@pytest.mark.parametrize("key", [Key.Mode, Key.Opacity, Key.Color])
def test_overlay_defaults(psd: PSDImage, force: bool, key: Key) -> None:
    expected = render(psd, force)
    del psd[0].effects[0].low_level[key]
    np.testing.assert_array_equal(render(psd, force), expected)


@pytest.mark.parametrize("index", [0, 1])
def test_ignored_effects(psd: PSDImage, force: bool, index: int) -> None:
    expected = render(psd, force)
    data = copy.deepcopy(
        psd[0].tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    )
    if index == 1:
        data[b"masterFXSwitch"] = Bool(False)
    other = Descriptor(classID=b"unknown")
    other[b"present"] = other[Key.Enabled] = Bool(True)
    data[b"extra"] = other
    psd[index].tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, data)
    np.testing.assert_array_equal(render(psd, force), expected)


@pytest.mark.parametrize("blend_mode", [BlendMode.NORMAL, BlendMode.PASS_THROUGH])
def test_grouped_pair(psd: PSDImage, force: bool, blend_mode: BlendMode) -> None:
    expected = render(psd, force)
    group = Group.new(psd)
    group.blend_mode = blend_mode
    group.extend(list(psd)[:2])
    np.testing.assert_array_equal(render(psd, force), expected)


def test_multiple_clips(psd: PSDImage, force: bool) -> None:
    expected = render(psd, force).copy()
    clip = PixelLayer.frompil(Image.new("RGB", (16, 16), "blue"), psd, left=16, top=16)
    clip.clipping = True
    expected[16:32, 16:32] = [0, 0, 255, 255]
    np.testing.assert_array_equal(render(psd, force), expected)


@pytest.mark.parametrize("mode", ["RGB", "L", "CMYK", "LAB"])
@pytest.mark.parametrize("depth", [8, 16, 32])
def test_pixel_formats(
    psd: PSDImage, force: bool, mode: str, depth: Literal[8, 16, 32]
) -> None:
    document = PSDImage.new(mode, (8, 8), depth=depth)
    base = PixelLayer.frompil(Image.new(mode, (4, 4), 32), document, left=2, top=2)
    clip = PixelLayer.frompil(Image.new(mode, (2, 2), 96), document, left=3, top=3)
    clip.clipping = True
    clipped = render(document, force)
    for tag in (
        Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
        Tag.BLEND_INTERIOR_ELEMENTS,
        Tag.BLEND_CLIPPING_ELEMENTS,
    ):
        base.tagged_blocks[tag] = copy.deepcopy(psd[0].tagged_blocks[tag])
    clip.visible = False
    expected = render(document, force).copy()
    clip.visible = True
    expected[3:5, 3:5] = clipped[3:5, 3:5]
    np.testing.assert_array_equal(render(document, force), expected)


@pytest.mark.parametrize("index", [0, 1])
def test_partial_alpha(psd: PSDImage, force: bool, index: int) -> None:
    expected = render(psd, force).astype(float)
    original = psd[index]
    image = original.topil()
    assert image is not None
    image.putalpha(128)
    layer = PixelLayer.frompil(image, psd, left=8, top=8)
    layer.tagged_blocks.update(copy.deepcopy(original.tagged_blocks))
    psd.remove(layer)
    psd[index] = layer
    layer.clipping = index == 1
    if index == 0:
        expected[8:56, 8:56, 3] = 128
    else:
        expected[8:56, 8:56, :3] = (
            expected[8:56, 8:56, :3] * 128 + np.array([192, 48, 48]) * 127
        ) / 255
    np.testing.assert_allclose(render(psd, force), expected, atol=1)


def test_filter_and_hidden_clip(psd: PSDImage, force: bool) -> None:
    expected = render(psd, force)
    psd[1].visible = False
    np.testing.assert_array_equal(
        render(psd, force)[8:56, 8:56], np.broadcast_to([192, 48, 48, 255], (48, 48, 4))
    )
    image = psd.composite(
        ignore_preview=True,
        force=force,
        apply_icc=False,
        layer_filter=lambda layer: True,
    )
    assert image is not None
    np.testing.assert_array_equal(image.convert("RGBA"), expected)


@pytest.mark.parametrize("ignored_by", ["visibility", "filter", "viewport"])
def test_ignored_incompatible_clip(psd: PSDImage, force: bool, ignored_by: str) -> None:
    expected = render(psd, force)
    offset = 64 if ignored_by == "viewport" else 8
    ignored = PixelLayer.frompil(
        Image.new("RGB", (48, 48), "blue"), psd, left=offset, top=offset
    )
    ignored.clipping = True
    ignored.opacity = 128
    if ignored_by == "visibility":
        ignored.visible = False

    if ignored_by == "filter":
        image = psd.composite(
            ignore_preview=True,
            force=force,
            apply_icc=False,
            layer_filter=lambda layer: layer is not ignored,
        )
        assert image is not None
        actual = np.asarray(image.convert("RGBA"))
    else:
        actual = render(psd, force)
    np.testing.assert_array_equal(actual, expected)


def test_clipping_guard_does_not_decode_shape(
    psd: PSDImage, force: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    del force
    original = PixelLayer.numpy

    def tracked_numpy(
        layer: PixelLayer, channel: str | None = None, real_mask: bool = True
    ) -> np.ndarray | None:
        assert channel != "shape"
        return original(layer, channel, real_mask)

    monkeypatch.setattr(PixelLayer, "numpy", tracked_numpy)
    assert _clips_after_overlay(psd[0], psd[0].clip_layers)


def test_group_option_ignores_hidden_clips(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-multiply-base.psd")
    )
    psd[2].visible = False
    hidden = render(psd, force)
    psd[1].tagged_blocks.set_data(Tag.BLEND_CLIPPING_ELEMENTS, 1)
    np.testing.assert_array_equal(hidden, render(psd, force))


@pytest.mark.parametrize(
    ("effect_id", "independent"), [(b"FrFX", False), (b"SoFi", False), (b"IrSh", True)]
)
def test_group_option_keeps_stroke_and_overlay_bases_on_previous_order(
    force: bool, effect_id: bytes, independent: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-multiply-base.psd")
    )
    effect = Descriptor(classID=effect_id)
    effect[b"present"] = effect[Key.Enabled] = Bool(True)
    data = Descriptor(classID=b"null")
    data[b"masterFXSwitch"] = Bool(True)
    data[effect_id] = effect
    psd[1].tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, data)
    reached: list[bool] = []
    original = Compositor._composite_with_independent_clips

    def spy(self: Compositor, *args: Any) -> None:
        reached.append(True)
        original(self, *args)

    monkeypatch.setattr(Compositor, "_composite_with_independent_clips", spy)
    render(psd, force)
    assert bool(reached) == independent


@pytest.mark.parametrize("blend_mode", [BlendMode.PASS_THROUGH, BlendMode.NORMAL])
@pytest.mark.parametrize(
    "case", ["small", "normal", "half", "mask", "opacity", "flag1"]
)
def test_isolated_group_independent_clips_without_transparency_shapes(
    case: str, blend_mode: BlendMode, force: bool
) -> None:
    psd = PSDImage.open(
        full_name(f"clipping-order/clipping-independent-no-shapes-{case}.psd")
    )
    expected = render(psd, force)
    # Wrap base and clip(s) (everything above the bottom background layer) in a group.
    base_and_clips = list(psd)[1:]
    base_bbox = base_and_clips[0].bbox
    group = psd.create_group(base_and_clips, name="wrap", blend_mode=blend_mode)
    assert group.bbox == base_bbox
    np.testing.assert_allclose(
        render(psd, force).astype(float), expected.astype(float), atol=1
    )


def test_isolated_group_clips_beyond_small_base_without_backdrop(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    # Remove the background layer so the isolated group composites over transparency.
    psd.remove(psd[0])
    expected = render(psd, force)
    base, clip = psd[0], psd[1]
    assert base.bbox != clip.bbox
    group = psd.create_group([base, clip], name="isolated", blend_mode=BlendMode.NORMAL)
    assert group.bbox == base.bbox
    assert reach.content_bbox(group) == clip.bbox
    np.testing.assert_array_equal(render(psd, force), expected)


def test_nested_isolated_groups_keep_clips_beyond_small_base(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    expected = render(psd, force)
    base_and_clips = list(psd)[1:]
    inner = psd.create_group(base_and_clips, name="inner", blend_mode=BlendMode.NORMAL)
    outer = psd.create_group([inner], name="outer", blend_mode=BlendMode.NORMAL)
    assert outer.bbox == base_and_clips[0].bbox
    np.testing.assert_allclose(
        render(psd, force).astype(float), expected.astype(float), atol=1
    )


def test_artboard_clips_isolated_group_with_clips_beyond_small_base(
    force: bool,
) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    psd.remove(psd[0])
    full = render(psd, force)
    base, clip = psd[0], psd[1]
    inner = psd.create_group([base, clip], name="inner", blend_mode=BlendMode.NORMAL)
    wrapper = psd.create_group([inner], name="board", blend_mode=BlendMode.NORMAL)
    rect = Descriptor(classID=b"FRct")
    rect[b"Left"] = Double(4.0)
    rect[b"Top "] = Double(4.0)
    rect[b"Rght"] = Double(28.0)
    rect[b"Btom"] = Double(28.0)
    ab_data = Descriptor(classID=b"artb")
    ab_data[b"artboardRect"] = rect
    wrapper.tagged_blocks.set_data(Tag.ARTBOARD_DATA1, ab_data)
    artboard = Artboard._move(wrapper)
    assert reach.content_bbox(artboard) == (4, 4, 28, 28)
    actual = render(psd, force)
    # Inside the artboard (including outside the small base), the clip paints normally.
    np.testing.assert_array_equal(actual[4:28, 4:28], full[4:28, 4:28])
    # Outside the artboard stays transparent.
    assert not actual[:4, :, 3].any()
    assert not actual[28:, :, 3].any()
    assert not actual[:, :4, 3].any()
    assert not actual[:, 28:, 3].any()


def test_isolated_group_small_base_mask_limits_clips(force: bool) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    psd.remove(psd[0])
    base, clip = psd[0], psd[1]
    mask = np.zeros((psd.height, psd.width), dtype=np.uint8)
    mask[:, : psd.width // 2] = 255
    base.create_mask(Image.fromarray(mask, mode="L"), top=0, left=0)
    expected = render(psd, force)
    group = psd.create_group([base, clip], name="masked", blend_mode=BlendMode.NORMAL)
    assert group.bbox == base.bbox
    actual = render(psd, force)
    np.testing.assert_array_equal(actual, expected)
    # Left half paints even outside the small base; right half is masked out.
    assert actual[0, 0, 3] == 255
    assert not actual[:, psd.width // 2 :, 3].any()


def test_paint_bbox_clips_beyond_bbox_controls(force: bool) -> None:
    del force
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    base, clip = psd[1], psd[2]
    assert reach.clips_beyond_bbox(base)
    assert reach.paint_bbox(base, {}) == clip.bbox

    # Hidden clips do not widen paint_bbox.
    clip.visible = False
    assert reach.paint_bbox(base, {}) == base.bbox
    clip.visible = True

    # Grouped clips do not widen paint_bbox.
    base.tagged_blocks.set_data(Tag.BLEND_CLIPPING_ELEMENTS, 1)
    assert not reach.clips_beyond_bbox(base)
    assert reach.paint_bbox(base, {}) == base.bbox
    base.tagged_blocks.set_data(Tag.BLEND_CLIPPING_ELEMENTS, 0)

    # Transparency Shapes Layer on does not widen paint_bbox.
    base.tagged_blocks.set_data(Tag.TRANSPARENCY_SHAPES_LAYER, 1)
    assert not reach.clips_beyond_bbox(base)
    assert reach.paint_bbox(base, {}) == base.bbox


def test_isolated_group_adjustment_reaches_clips_beyond_small_base(
    force: bool,
) -> None:
    psd = PSDImage.open(
        full_name("clipping-order/clipping-independent-no-shapes-small.psd")
    )
    psd.remove(psd[0])
    base, clip = psd[0], psd[1]
    group = psd.create_group([base, clip], name="isolated", blend_mode=BlendMode.NORMAL)
    # A fill below 100% isolates the adjustment, which then follows the group's shape.
    group.tagged_blocks.set_data(Tag.BLEND_FILL_OPACITY, 128)
    invert = group.create_pixel_layer(
        Image.new("RGBA", psd.size, (0, 0, 0, 255)), name="invert", top=0, left=0
    )
    invert.tagged_blocks.set_data(Tag.INVERT)
    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    psd = PSDImage.open(buffer)
    reopened = psd[0]
    assert isinstance(reopened, Group)
    reopened_invert = reopened[-1]
    assert reopened_invert.kind == "invert"

    inverted = render(psd, force)
    reopened_invert.visible = False
    plain = render(psd, force)
    left, top, right, bottom = base.bbox
    assert not (left <= 1 < right and top <= 1 < bottom)
    for y, x in [((top + bottom) // 2, (left + right) // 2), (1, 1)]:
        assert plain[y, x, 0] != 127
        np.testing.assert_allclose(
            inverted[y, x, :3].astype(int), 255 - plain[y, x, :3].astype(int), atol=1
        )
