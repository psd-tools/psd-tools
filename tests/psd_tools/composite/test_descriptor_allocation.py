"""Allocations a descriptor's size grows are checked before they are made."""

import io
import logging
import math
import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from psd_tools.api import numpy_io, utils
from psd_tools.api.adjustments import GradientFill
from psd_tools.api.effects import Stroke
from psd_tools.api.layers import Layer
from psd_tools.api.psd_image import PSDImage
from psd_tools.api.utils import dimension_limit
from psd_tools.composite import effects, paint
from psd_tools.composite.paint import draw_pattern_fill
from psd_tools.composite.reach import stroke_reach
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Descriptor, Double, Enumerated, UnitFloat
from psd_tools.terminology import Enum, Key

from ..utils import full_name

# Far past the per-axis limit however the value is spent.
HUGE = 1e9
GROWN = "descriptor value grows"


def _pattern() -> tuple[PSDImage, Descriptor, tuple[int, ...]]:
    psd = PSDImage.open(full_name("layers-minimal/pattern-fill.psd"))
    desc = psd[0].tagged_blocks.get_data(Tag.PATTERN_FILL_SETTING)
    pattern = psd._get_pattern(desc[b"Ptrn"][Key.ID].value.rstrip("\x00"))
    assert pattern is not None
    return psd, desc, numpy_io.get_pattern(pattern).shape


def _panel(psd: PSDImage, desc: Descriptor) -> np.ndarray:
    pattern = psd._get_pattern(desc[b"Ptrn"][Key.ID].value.rstrip("\x00"))
    assert pattern is not None
    return numpy_io.get_pattern(pattern)


@pytest.mark.parametrize("scale", [float("inf"), float("nan")])
def test_a_non_finite_pattern_scale_is_rejected(scale: float) -> None:
    psd, desc, _ = _pattern()
    desc[b"Scl "] = Double(scale)
    with pytest.raises(ValueError, match="not finite"):
        draw_pattern_fill(psd.viewbox, psd, desc)


@pytest.mark.parametrize("angle", [float("inf"), float("nan")])
def test_a_non_finite_pattern_angle_is_rejected(angle: float) -> None:
    psd, desc, _ = _pattern()
    desc[Key.Angle] = Double(angle)
    with pytest.raises(ValueError, match="not finite"):
        draw_pattern_fill(psd.viewbox, psd, desc)


def test_a_rotated_pattern_averages_the_whole_tile_at_minimum_scale() -> None:
    psd, desc, _ = _pattern()
    panel = _panel(psd, desc)
    desc[Key.Scale] = Double(0)
    desc[Key.Angle] = Double(30)
    color, shape = draw_pattern_fill((-3, -1, 6, 7), psd, desc)
    assert color is not None
    drawn = np.concatenate([color, shape], axis=2) if shape is not None else color
    average = panel.mean(axis=(0, 1), dtype=np.float64)
    np.testing.assert_allclose(drawn, np.broadcast_to(average, drawn.shape), atol=1e-6)


def test_a_rotated_odd_tile_at_half_scale_keeps_its_stripes_and_brightness() -> None:
    stripes = np.zeros((3, 3, 1), dtype=np.float32)
    stripes[:, 0] = 1.0  # varies along x
    viewport = (0, 0, 12, 12)
    upright = paint._sample_rotated(stripes, viewport, (0, 0), [0.5, 0.5], 0)
    turned = paint._sample_rotated(stripes, viewport, (0, 0), [0.5, 0.5], 90)
    assert np.ptp(upright, axis=1).max() > np.ptp(upright, axis=0).max()
    assert np.ptp(turned, axis=0).max() > np.ptp(turned, axis=1).max()
    for drawn in (upright, turned):
        assert drawn.mean() == pytest.approx(stripes.mean(), abs=0.05)


def test_a_tile_averaged_to_two_thirds_is_averaged_not_interpolated() -> None:
    ramp = np.array([[[0.0], [1.0], [0.0]]], dtype=np.float32)
    kept = paint._sample_axis(ramp, 1, 0, 2, 0, 2 / 3, True)
    assert np.allclose(kept[0, :, 0], [1 / 3, 1 / 3])
    assert kept.mean() == pytest.approx(ramp.mean())


def test_a_large_quarter_turn_anchor_moves_the_tiling_by_its_remainder() -> None:
    tile = np.arange(12, dtype=np.float32).reshape(3, 4, 1)
    viewport = (0, 0, 9, 8)
    huge = 1e20
    drawn = paint._sample_rotated(tile, viewport, (huge, 0), [1.0, 1.0], 90)
    assert drawn.std(axis=0).max() > 0
    # At a quarter turn the x anchor moves the tiling along the tile's height.
    same = paint._sample_rotated(
        tile, viewport, (math.fmod(huge, 3), 0), [1.0, 1.0], 90
    )
    np.testing.assert_allclose(drawn, same, atol=1e-4)


def test_a_finite_anchor_past_the_float_range_does_not_make_nan() -> None:
    tile = np.arange(6, dtype=np.float32).reshape(2, 3, 1)
    # At 45 degrees the two terms add to more than the largest float.
    drawn = paint._sample_rotated(
        tile, (0, 0, 5, 5), (1.7e308, -1.7e308), [1.0, 1.0], 45
    )
    assert np.isfinite(drawn).all()


def test_a_huge_scale_and_anchor_do_not_make_nan() -> None:
    # The period, 128 rows at this scale, is past the largest float.
    tile = np.arange(512, dtype=np.float32).reshape(128, 4, 1)
    anchor = (1.7e308, 1.7e308)
    drawn = paint._sample_rotated(tile, (0, 0, 6, 5), anchor, [1.7e306, 1.7e306], 30)
    assert np.isfinite(drawn).all()


def test_a_prefilter_keeps_one_sample_for_a_whole_period_at_minimum_scale() -> None:
    for size in (1, 3, 7, 4096):
        assert paint._prefilter_count(size, 1.0 / size) == 1


def test_the_rotated_estimate_follows_the_prefilter_not_a_tile_sized_viewport() -> None:
    tile = np.empty((4096, 4096, 3), dtype=np.float32)
    minimum = 1.0 / 4096
    assert paint._rotated_peak_bytes(tile, [minimum, minimum], 1, 1) < 2**30
    assert paint._rotated_peak_bytes(tile, [minimum, minimum], 1, 1) < (
        paint._sample_peak_bytes(tile, 4096, 4096)
    )


@pytest.mark.parametrize("percent", [HUGE, 0.0, -50.0])
def test_a_pattern_scale_does_not_size_the_allocation(percent: float) -> None:
    """The viewport is sampled from the panel, so the scale only moves the samples."""
    psd, desc, _ = _pattern()
    desc[b"Scl "] = Double(percent)
    color, _ = draw_pattern_fill((0, 0, 40, 30), psd, desc)
    assert color is not None and color.shape[:2] == (30, 40)
    assert np.isfinite(color).all()


def test_a_pattern_is_sampled_bilinearly_above_half_size() -> None:
    """A two-pixel ramp doubled is the ramp read between its pixels, wrapping."""
    ramp = np.array([[[0.0], [1.0]]], dtype=np.float32)
    wide = paint._sample_axis(ramp, 1, 0, 4, 0, 2.0)
    assert wide.shape == (1, 4, 1) and wide.dtype == np.float32
    assert np.allclose(wide[0, :, 0], [0.0, 0.5, 1.0, 0.5])
    tall = paint._sample_axis(ramp.transpose(1, 0, 2), 0, 0, 4, 0, 2.0)
    assert np.allclose(tall[:, 0, 0], [0.0, 0.5, 1.0, 0.5])


def test_a_pattern_is_box_averaged_at_or_below_half_size() -> None:
    ramp = np.arange(4, dtype=np.float32)[None, :, None]
    halved = paint._sample_axis(ramp, 1, 0, 2, 0, 0.5)
    assert np.allclose(halved[0, :, 0], [0.5, 2.5])
    whole = paint._sample_axis(ramp, 1, 0, 1, 0, 0.25)
    assert np.allclose(whole[0, :, 0], [1.5])


def test_a_sampled_pattern_starts_at_its_anchor() -> None:
    ramp = np.arange(4, dtype=np.float32)[None, :, None]
    sampled = paint._sample_axis(ramp, 1, 10, 6, 7, 1.0)
    assert np.allclose(sampled[0, :, 0], [3, 0, 1, 2, 3, 0])


def test_a_sampled_pattern_keeps_its_channels_apart() -> None:
    panel = np.zeros((2, 2, 3), dtype=np.float32)
    panel[..., 1] = 0.5
    panel[..., 2] = 1.0
    for scale in (3.0, 0.4):
        out = paint._sample_axis(
            paint._sample_axis(panel, 1, 0, 5, 0, scale), 0, 0, 5, 0, scale
        )
        assert out.shape == (5, 5, 3)
        assert np.allclose(out.reshape(-1, 3), [0.0, 0.5, 1.0], atol=1e-6)


@pytest.mark.parametrize("percent", [30.0, 50.0, 170.0])
@pytest.mark.parametrize("angle", [0, 30])
def test_the_sampling_estimate_covers_its_traced_peak(
    percent: float, angle: int
) -> None:
    psd, desc, _ = _pattern()
    desc[b"Scl "] = Double(percent)
    desc[Key.Angle] = Double(angle)
    panel = _panel(psd, desc)
    viewport = (0, 0, 1200, 1000)
    tracemalloc.start()
    try:
        draw_pattern_fill(viewport, psd, desc)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if angle:
        scale = percent / 100
        scales = [max(scale, 1.0 / size) for size in panel.shape[:2]]
        assert peak <= paint._rotated_peak_bytes(panel, scales, 1000, 1200)
    else:
        assert peak <= paint._sample_peak_bytes(panel, 1000, 1200)


@pytest.mark.parametrize("scale", [0.4, 0.75, 0.999, 2.0])
@pytest.mark.parametrize("height, width", [(1, 20000), (256, 256)])
def test_the_rotated_estimate_covers_its_resampling(
    scale: float, height: int, width: int
) -> None:
    """One wide row holds the taps; a small viewport, the shrunk tile."""
    tile = np.zeros((512, 512, 4), dtype=np.float32)
    scales = [scale, scale]
    tracemalloc.start()
    try:
        paint._sample_rotated(tile, (0, 0, width, height), (0, 0), scales, 30)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The tile is already held when the trace starts.
    assert peak + tile.nbytes <= paint._rotated_peak_bytes(tile, scales, height, width)


def test_the_sampled_pattern_is_checked_at_the_viewport() -> None:
    psd, desc, _ = _pattern()
    panel = _panel(psd, desc)
    viewport = (0, 0, 2000, 2000)
    peak = paint._sample_peak_bytes(panel, 2000, 2000)

    psd._max_alloc_bytes = peak
    draw_pattern_fill(viewport, psd, desc)
    psd._max_alloc_bytes = peak - 1
    with pytest.raises(ValueError, match="over the configured budget"):
        draw_pattern_fill(viewport, psd, desc)


def test_an_empty_pattern_viewport_is_not_rejected() -> None:
    psd, desc, _ = _pattern()
    # Room for the pattern's own decode, none for any tiling.
    psd._max_alloc_bytes = 1 << 20
    color, _ = draw_pattern_fill((0, 0, 0, 0), psd, desc)
    assert color is not None and color.size == 0


def _stroke_desc(size: float) -> tuple[PSDImage, Layer, Descriptor]:
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    (effect,) = layer.effects.of_type(Stroke, active=True)
    effect.low_level[Key.SizeKey] = Double(size)
    return psd, layer, effect.low_level


@pytest.mark.parametrize("size", [251.0, 1e5, HUGE, 1e300])
def test_a_stroke_size_past_photoshops_limit_is_drawn_at_the_limit(
    size: float,
) -> None:
    _, layer, desc = _stroke_desc(effects._MAX_STROKE_SIZE)
    limit = effects.stroke_bbox(layer.bbox, desc)
    desc[Key.SizeKey] = Double(size)
    assert effects.stroke_bbox(layer.bbox, desc) == limit


@pytest.mark.parametrize("size", [float("inf"), float("nan")])
def test_a_non_finite_stroke_size_is_rejected(size: float) -> None:
    _, layer, desc = _stroke_desc(size)
    with pytest.raises(ValueError, match="not finite"):
        effects.stroke_bbox(layer.bbox, desc)


def test_a_forged_stroke_size_renders_as_the_limit() -> None:
    limit, _, _ = _stroke_desc(effects._MAX_STROKE_SIZE)
    forged, _, _ = _stroke_desc(HUGE)
    assert np.array_equal(
        np.asarray(limit.composite(ignore_preview=True).convert("RGBA")),
        np.asarray(forged.composite(ignore_preview=True).convert("RGBA")),
    )


def test_the_stroke_box_is_checked_at_its_peak_per_pixel() -> None:
    _, layer, desc = _stroke_desc(50.0)
    grown = effects.stroke_bbox(layer.bbox, desc)
    peak = (grown[2] - grown[0]) * (grown[3] - grown[1]) * effects._STROKE_BYTES

    assert effects.stroke_bbox(layer.bbox, desc, peak) == grown
    with pytest.raises(ValueError, match="over the configured budget"):
        effects.stroke_bbox(layer.bbox, desc, peak - 1)


def test_a_gradient_stroke_box_is_checked_at_the_gradient_peak() -> None:
    _, layer, desc = _stroke_desc(50.0)
    desc[Key.PaintType] = Enumerated(typeID=b"FrFl", enum=Enum.GradientFill)
    grown = effects.stroke_bbox(layer.bbox, desc)
    peak = (grown[2] - grown[0]) * (grown[3] - grown[1]) * paint.GRADIENT_FILL_BYTES

    assert effects.stroke_bbox(layer.bbox, desc, peak) == grown
    with pytest.raises(ValueError, match="over the configured budget"):
        effects.stroke_bbox(layer.bbox, desc, peak - 1)


def test_an_empty_stroke_box_is_returned_untouched() -> None:
    _, _, desc = _stroke_desc(HUGE)
    assert effects.stroke_bbox((5, 5, 5, 9), desc, 1) == (5, 5, 5, 9)


def test_a_stroke_over_budget_is_dropped_from_the_reach_and_the_render(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Both callers read the failed box as an unreadable stroke."""
    psd, layer, _ = _stroke_desc(HUGE)
    psd._max_alloc_bytes = 1_000_000
    with caplog.at_level(logging.DEBUG, logger="psd_tools.composite.reach"):
        assert stroke_reach(layer) == layer.bbox
        forged = np.asarray(psd.composite(ignore_preview=True).convert("RGBA"))
    assert any("Cannot measure a stroke effect" in r.message for r in caplog.records)

    off = PSDImage.open(full_name("effects/outside-stroke.psd"))
    for effect in off[0].effects.of_type(Stroke, active=True):
        effect.low_level[Key.Enabled] = False
    plain = np.asarray(off.composite(ignore_preview=True).convert("RGBA"))
    assert np.array_equal(forged, plain)


def _vector_stroke() -> tuple[PSDImage, Layer, Descriptor]:
    psd = PSDImage.open(full_name("effects/stroke-composite.psd"))
    layer = next(x for x in psd.descendants() if x.name == "Plain")
    assert layer.stroke is not None and layer.has_vector_mask()
    return psd, layer, layer.stroke.low_level


@pytest.mark.parametrize(
    ("width", "message"), [(HUGE, GROWN), (float("inf"), "not finite")]
)
def test_a_forged_vector_stroke_width_is_rejected_without_a_budget(
    width: float, message: str
) -> None:
    psd, _, desc = _vector_stroke()
    unit = desc[b"strokeStyleLineWidth"].unit
    desc[b"strokeStyleLineWidth"] = UnitFloat(value=width, unit=unit)
    with pytest.raises(ValueError, match=message):
        psd.composite(force=True, ignore_preview=True)


def test_the_vector_stroke_fill_is_checked_at_the_grown_box() -> None:
    psd, layer, desc = _vector_stroke()
    unit = desc[b"strokeStyleLineWidth"].unit
    width = 200
    desc[b"strokeStyleLineWidth"] = UnitFloat(value=float(width), unit=unit)
    left, top, right, bottom = layer.bbox
    fill = (right - left + 2 * width) * (bottom - top + 2 * width) * 3 * 4

    psd._max_alloc_bytes = fill
    psd.composite(force=True, ignore_preview=True)
    psd._max_alloc_bytes = fill - 1
    with pytest.raises(ValueError, match="over the configured budget"):
        psd.composite(force=True, ignore_preview=True)


def test_the_vector_stroke_fill_is_bounded_by_the_larger_of_viewport_and_layer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd, layer, desc = _vector_stroke()
    unit = desc[b"strokeStyleLineWidth"].unit
    width = 300
    desc[b"strokeStyleLineWidth"] = UnitFloat(value=float(width), unit=unit)
    left, top, right, bottom = layer.bbox
    grown = (right - left + 2 * width) * (bottom - top + 2 * width)
    viewport = psd.width * psd.height
    assert grown > 4 * max(viewport, (right - left) * (bottom - top))

    monkeypatch.setattr(utils, "GROWTH_FLOOR_PIXELS", grown)
    psd.composite(force=True, ignore_preview=True)
    monkeypatch.setattr(utils, "GROWTH_FLOOR_PIXELS", grown - 1)
    with pytest.raises(ValueError, match=GROWN):
        psd.composite(force=True, ignore_preview=True)


def test_a_denormal_stroke_size_still_grows_the_box_by_a_pixel_and_its_edge() -> None:
    _, layer, desc = _stroke_desc(5e-324)
    left, top, right, bottom = layer.bbox
    assert effects.stroke_bbox(layer.bbox, desc) == (
        left - 2,
        top - 2,
        right + 2,
        bottom + 2,
    )


def test_tile_rounding_past_the_axis_limit_is_not_rejected() -> None:
    """The limit is on the viewport, not on the tile that covers it."""
    psd, desc, shape = _pattern()
    desc[b"Scl "] = Double(100.0)
    width = 29999
    assert -(-width // shape[1]) * shape[1] > 30000
    color, _ = draw_pattern_fill((0, 0, width, 1), psd, desc)
    assert color is not None and color.shape[:2] == (1, width)


def test_a_gradient_vector_stroke_fill_is_checked_at_its_own_peak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd, layer, desc = _vector_stroke()
    monkeypatch.setattr(desc[b"strokeStyleContent"], "classID", b"gradientLayer")
    monkeypatch.setattr(
        paint,
        "create_fill_desc",
        lambda layer, desc, viewport, anchor=None: (
            np.zeros((viewport[3] - viewport[1], viewport[2] - viewport[0], 3)),
            None,
        ),
    )
    left, top, right, bottom = layer.bbox
    grow = 2 * int(desc[b"strokeStyleLineWidth"].value)
    peak = (right - left + grow) * (bottom - top + grow) * paint.GRADIENT_FILL_BYTES

    psd._max_alloc_bytes = peak
    psd.composite(force=True, ignore_preview=True)
    psd._max_alloc_bytes = peak - 1
    with pytest.raises(ValueError, match="over the configured budget"):
        psd.composite(force=True, ignore_preview=True)


def test_an_inset_stroke_size_does_not_grow_the_distance_search_past_the_canvas() -> (
    None
):
    """The search offsets stop at the canvas edge, whatever the stroke's size."""
    psd, _, desc = _stroke_desc(1e5)
    desc[Key.Style] = Enumerated(typeID=b"FStl", enum=Enum.InsetFrame)
    rows, cols = np.mgrid[:18, :18]
    disc = np.clip(8.0 - np.hypot(rows - 8.5, cols - 8.5) + 0.5, 0.0, 1.0)
    assert ((disc > 0) & (disc < 1)).any(), "an antialiased edge to search from"
    shape = disc.astype(np.float32)[:, :, None]

    tracemalloc.start()
    try:
        effects.draw_stroke_effect_split((0, 0, 18, 18), shape, desc, psd)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 10_000_000


def test_a_forged_pattern_record_is_rejected_by_the_fill() -> None:
    """The fill hands its budget to the decode, which sizes from the record."""
    psd, desc, _ = _pattern()
    pattern = psd._get_pattern(desc[b"Ptrn"][Key.ID].value.rstrip("\x00"))
    assert pattern is not None
    for c in pattern.data.channels:
        if c.is_written:
            c.rectangle = (0, 0, 20000, 20000)
            c.data = b"\x00" * 40000
    pattern.data.rectangle = (0, 0, 20000, 20000)
    psd._max_alloc_bytes = 1 << 28
    with pytest.raises(ValueError, match="over the configured budget"):
        draw_pattern_fill(psd.viewbox, psd, desc)


@pytest.mark.parametrize("percent", [50.0, 170.0])
@pytest.mark.parametrize("viewport", [(0, 0, 30000, 1), (0, 0, 1, 30000)])
def test_the_sampling_estimate_covers_a_thin_viewport_of_a_tiny_panel(
    monkeypatch: pytest.MonkeyPatch, percent: float, viewport: tuple[int, int, int, int]
) -> None:
    """Along a long axis the coordinate arrays outweigh the pixels."""
    psd, desc, _ = _pattern()
    desc[b"Scl "] = Double(percent)
    panel = np.arange(4, dtype=np.float32).reshape(2, 2, 1)
    monkeypatch.setattr(numpy_io, "get_pattern", lambda pattern, budget=None: panel)
    tracemalloc.start()
    try:
        draw_pattern_fill(viewport, psd, desc)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    height, width = viewport[3] - viewport[1], viewport[2] - viewport[0]
    assert peak <= paint._sample_peak_bytes(panel, height, width)


@pytest.mark.parametrize("viewport", [(0, 0, 0, 10**8), (0, 0, 10**8, 0)])
def test_a_viewport_with_one_empty_axis_allocates_nothing_along_the_other(
    viewport: tuple[int, int, int, int],
) -> None:
    psd, desc, _ = _pattern()
    tracemalloc.start()
    try:
        color, _ = draw_pattern_fill(viewport, psd, desc)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert color is not None and color.size == 0
    assert color.shape == (viewport[3], viewport[2], color.shape[2])
    assert peak < 1_000_000


def test_a_gradient_fill_is_checked_at_its_layer_box() -> None:
    psd = PSDImage.open(full_name("layers-minimal/gradient-fill.psd"))
    layer = psd[0]
    fill = layer.width * layer.height * paint.GRADIENT_FILL_BYTES

    psd._max_alloc_bytes = fill
    layer.composite(force=True)
    psd._max_alloc_bytes = fill - 1
    with pytest.raises(ValueError, match="over the configured budget"):
        layer.composite(force=True)


def test_a_gradient_fill_wider_than_the_format_allows_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(full_name("layers-minimal/gradient-fill.psd"))
    layer = psd[0]
    monkeypatch.setattr(
        type(layer), "bbox", property(lambda _: (-(2**30), 0, 2**30, 4))
    )
    with pytest.raises(ValueError, match="per axis"):
        layer.composite(force=True)


def test_a_vertical_gradient_overlay_is_checked_at_its_layer_box() -> None:
    psd = PSDImage.open(full_name("gradient-geometry/pixel-90-base.psd"))
    layer = psd[0]
    desc = next(iter(layer.effects)).low_level
    assert paint._vertical_overlay_geometry(layer, desc) is not None
    fill = layer.width * layer.height * paint.GRADIENT_FILL_BYTES

    psd._max_alloc_bytes = fill
    paint.draw_gradient_overlay(layer, desc)
    psd._max_alloc_bytes = fill - 1
    with pytest.raises(ValueError, match="over the configured budget"):
        paint.draw_gradient_overlay(layer, desc)


@pytest.mark.parametrize("viewport", [(0, 0, 10**8, 0), (0, 0, 0, 10**8)])
def test_a_gradient_viewport_with_one_empty_axis_is_bounded_along_the_other(
    viewport: tuple[int, int, int, int],
) -> None:
    psd = PSDImage.open(full_name("layers-minimal/gradient-fill.psd"))
    with pytest.raises(ValueError, match="per axis"):
        paint._check_gradient_size(psd[0], viewport, Descriptor(classID=b"null"))
    paint._check_gradient_size(psd[0], (0, 0, 0, 0), Descriptor(classID=b"null"))


def test_a_stroke_gradient_on_a_one_pixel_high_box_is_bounded_along_its_width() -> None:
    psd = PSDImage.open(full_name("stroke.psd"))
    layer = next(x for x in psd if x.name == "Shape 1")
    assert layer.stroke is not None
    content = layer.stroke.low_level[b"strokeStyleContent"]
    assert content.classID == b"gradientLayer"
    with pytest.raises(ValueError, match="per axis"):
        paint.create_fill_desc(layer, content, (0, 0, 10**8, 0))


def test_a_lab_gradient_fill_with_a_forged_box_is_rejected_at_once() -> None:
    """One byte of the layer record makes the box far taller than the format allows (#1124)."""
    data = bytearray(Path(full_name("colormodes/4x4_16bit_lab.psd")).read_bytes())
    data[17536] = 57
    psd = PSDImage.open(io.BytesIO(bytes(data)))
    layer = next(x for x in psd.descendants() if isinstance(x, GradientFill))
    assert layer.height > dimension_limit(psd.version)
    with pytest.raises(ValueError, match="per axis"):
        psd.composite(force=True)
