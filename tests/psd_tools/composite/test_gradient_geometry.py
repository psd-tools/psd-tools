"""Independent Photoshop controls for the line a gradient runs along."""

# Gradient fixtures: Copyright (c) 2026 PSD fixture contributors, MIT License.
import functools
import sys

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.api.effects import GradientOverlay
from psd_tools.api.layers import Layer
from psd_tools.composite import composite, paint
from psd_tools.composite.utils import path_bounds
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Bool, Descriptor, Double, Enumerated

from ..utils import full_name

pytest.importorskip("scipy")
CASES = [
    "pixel-90-base",
    "pixel-90-odd",
    "pixel-90-shift",
    "pixel-90-fractional-offset-integer-endpoints",
    "shape--90-scale150-shift",
    "shape--90-odd",
    "pixel-90-alpha-color",
    "shape-90-alpha-color",
    "pixel-90-multistop",
]


def _render(
    doc: PSDImage,
    force: bool,
    viewport: tuple[int, int, int, int] | None = None,
) -> np.ndarray:
    image = doc.composite(
        color=0.0, viewport=viewport, force=force, ignore_preview=True, apply_icc=False
    )
    return np.asarray(image.convert("RGBA"))


def _visible(image: np.ndarray, background: int) -> np.ndarray:
    alpha = image[..., 3:4].astype(float) / 255
    return image[..., :3] * alpha + background * (1 - alpha)


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("force", [False, True])
def test_vertical_overlay_matches_photoshop(
    name: str, force: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = PSDImage.open(full_name(f"gradient-geometry/{name}.psd"))
    preview = doc.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGBA"))
    desc = next(iter(doc[0].effects)).low_level
    encoded = desc.tobytes()
    actual = _render(doc, force)
    visible = (actual[..., 3] > 0) | (reference[..., 3] > 0)
    for background in (0, 255):
        error = abs(_visible(actual, background) - _visible(reference, background))[
            visible
        ]
        assert error.mean() <= 0.6
        # Integer shape bounds can retain a one-level rasterized alpha difference.
        assert error.max() <= 2.00001

    monkeypatch.setitem(
        sys.modules["psd_tools.composite.composite"]._OVERLAY_DRAWS,
        GradientOverlay,
        lambda layer, descriptor, channels: paint.draw_gradient_fill(
            layer.bbox, layer._psd.color_mode, descriptor
        ),
    )
    np.testing.assert_array_equal(_render(doc, force)[..., 3], actual[..., 3])
    assert desc.tobytes() == encoded


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("name", ["pixel-90-shift", "shape--90-scale150-shift"])
def test_viewport_keeps_layer_gradient_anchor(name: str, force: bool) -> None:
    doc = PSDImage.open(full_name(f"gradient-geometry/{name}.psd"))
    full = _render(doc, force)
    crop = (50, 55, 100, 72)
    np.testing.assert_array_equal(
        _render(doc, force, crop), full[crop[1] : crop[3], crop[0] : crop[2]]
    )
    expanded = _render(doc, force, (-5, -7, doc.width + 5, doc.height + 7))
    np.testing.assert_array_equal(expanded[7 : 7 + doc.height, 5 : 5 + doc.width], full)


@pytest.mark.parametrize("angle", [90, -90])
@pytest.mark.parametrize("reverse", [False, True])
def test_vertical_overlay_uses_pixel_coordinates(angle: int, reverse: bool) -> None:
    doc = PSDImage.open(full_name("gradient-geometry/pixel-90-shift.psd"))
    layer = doc[0]
    desc = next(iter(layer.effects)).low_level
    desc[b"Angl"] = Double(angle)
    desc[b"Rvrs"] = Bool(reverse)
    color, _ = paint.draw_gradient_overlay(layer, desc)
    assert color is not None
    height = layer.height
    start = layer.top - height / 4
    expected = np.clip((np.arange(layer.top, layer.bottom) - start) / height, 0, 1)
    if (angle == 90) != reverse:
        expected = 1 - expected
    np.testing.assert_allclose(color[:, layer.width // 2, 0], expected, atol=1e-6)


@pytest.mark.parametrize("force", [False, True])
def test_smooth_vertical_overlay_matches_photoshop(force: bool) -> None:
    doc = PSDImage.open(full_name("gradient-geometry/shape-90-smooth.psd"))
    preview = doc.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGBA"), dtype=float)
    actual = _render(doc, force).astype(float)
    visible = (actual[..., 3] > 0) | (reference[..., 3] > 0)
    error = abs(actual[..., :3] - reference[..., :3])[visible]
    assert error.mean() <= 0.6
    assert error.max() <= 2
    # Check vector rasterization separately from gradient color interpolation.
    assert abs(actual[..., 3] - reference[..., 3]).max() <= 1


def _shape_overlay() -> tuple[PSDImage, Layer, Descriptor]:
    doc = PSDImage.open(full_name("gradient-geometry/shape--90-odd.psd"))
    layer = doc[0]
    return doc, layer, next(iter(layer.effects)).low_level


def _set_path_rows(layer: Layer, rows: tuple[float, float], height: int) -> None:
    """Rewrite the path's y coordinates as 8.24 fractions of `height` rows."""
    top, bottom = (np.floor(row / height * 2**24) / 2**24 for row in rows)
    mask = layer.vector_mask
    assert mask is not None
    assert mask.low_level.path is not None
    knots = mask.low_level.path[2]
    for knot, y in zip(knots, (top, top, bottom, bottom), strict=False):
        knot.anchor = (y, knot.anchor[1])
        knot.preceding = (y, knot.preceding[1])
        knot.leaving = (y, knot.leaving[1])


def test_a_shape_gradient_is_laid_out_on_its_path() -> None:
    _, layer, _ = _shape_overlay()
    assert layer.bbox == (30, 20, 95, 39)
    assert paint._gradient_anchor(layer) == pytest.approx((31, 21, 94, 38), abs=1e-4)


def test_disabled_vector_mask_keeps_layer_bbox() -> None:
    _, layer, _ = _shape_overlay()
    assert layer.vector_mask is not None
    layer.vector_mask.low_level.flags |= 4
    assert paint._gradient_anchor(layer) == layer.bbox


def test_empty_vector_mask_keeps_layer_bbox() -> None:
    _, layer, _ = _shape_overlay()
    mask = layer.vector_mask
    assert mask is not None
    assert mask.low_level.path is not None
    del mask.low_level.path[2]
    mask._build()
    assert not any(len(path) for path in mask.paths)
    assert paint._gradient_anchor(layer) == layer.bbox


def test_pixel_layer_vector_mask_keeps_layer_bbox() -> None:
    _, shape, _ = _shape_overlay()
    layer = PSDImage.open(full_name("gradient-geometry/pixel-90-base.psd"))[0]
    layer._vector_mask = shape.vector_mask
    assert paint._gradient_anchor(layer) == layer.bbox


def test_a_gradient_fill_is_laid_out_on_the_mask_that_confines_it() -> None:
    doc = PSDImage.open(full_name("gradient-fill.psd"))
    layer = next(x for x in doc if x.kind == "gradientfill")
    assert layer.bbox == (0, 0, 100, 150)
    assert layer.mask is not None
    assert paint._gradient_anchor(layer) == layer.mask.bbox == (44, 6, 60, 100)
    layer.mask.disabled = True
    assert paint._gradient_anchor(layer) == layer.bbox


def test_a_mask_that_reveals_by_default_does_not_confine_a_gradient_fill() -> None:
    doc = PSDImage.open(full_name("colormodes/4x4_8bit_rgb.psd"))
    layer = next(x for x in doc if x.kind == "gradientfill")
    assert layer.mask is not None and layer.mask.background_color == 255
    assert paint._gradient_anchor(layer) == layer.bbox


@pytest.mark.parametrize("height", [10000, 30000, 300000])
def test_path_precision_does_not_move_a_gradient(height: int) -> None:
    doc, layer, desc = _shape_overlay()
    doc.low_level.header.height = height
    _set_path_rows(layer, (49, 80), height)
    assert path_bounds(layer)[1] < 49
    anchor = paint._gradient_anchor(layer)
    assert (anchor[1], anchor[3]) == (49, 80)
    start, end = paint._gradient_line(anchor, desc, centered=False)
    assert (start[1], end[1]) == (49, 80)


def test_a_path_between_pixels_is_not_moved() -> None:
    doc, layer, _ = _shape_overlay()
    doc.low_level.header.height = 10000
    _set_path_rows(layer, (49.25, 79.5), 10000)
    assert paint._gradient_anchor(layer)[1::2] == pytest.approx((49.25, 79.5), abs=1e-3)


@functools.cache
def _renders(filename: str) -> tuple[np.ndarray, np.ndarray]:
    """Photoshop's preview and our own, with every gradient read as Classic.

    The files name no interpolation method, which Photoshop draws as Classic.
    """
    pytest.importorskip("aggdraw")
    doc = PSDImage.open(full_name(filename))
    for layer in doc.descendants():
        fill = layer.tagged_blocks.get_data(Tag.GRADIENT_FILL_SETTING)
        overlays = [x.low_level for x in layer.effects.of_type(GradientOverlay)]
        for desc in (fill, *overlays):
            if desc is not None:
                for key in (b"gradientsInterpolationMethod", b"gs99"):
                    desc[key] = Enumerated(enum=b"Gcls")
    drawn, _, _ = composite(doc, force=True)
    return doc.numpy("color") * 255, drawn * 255


STYLES = ("linear", "radial", "angle", "reflected", "diamond")
# Three rows of 32x32 boxes: 30 degrees, 60 reversed, and -60 at half the scale.
STYLE_ROWS = {"30": 0, "60-reversed": 50, "-60-scale50": 100}
LINES = [
    pytest.param(
        "gradient-styles.psd",
        (32 * column + 1, top + 1, 32 * column + 31, top + 31),
        id=f"{style}-{row}",
    )
    for row, top in STYLE_ROWS.items()
    for column, style in enumerate(STYLES)
] + [
    pytest.param("gradient-sizes.psd", (1, 1, 63, 63), id="square-10"),
    pytest.param("gradient-sizes.psd", (1, 74, 63, 104), id="wide-10"),
    pytest.param("gradient-sizes.psd", (74, 1, 104, 63), id="tall-10"),
    pytest.param("layer_comps.psd", (68, 75, 73, 81), id="fractional-path-135-scale60"),
    pytest.param("gradient-fill.psd", (50, 12, 54, 94), id="masked-fill"),
]


@pytest.mark.parametrize(("filename", "region"), LINES)
def test_a_gradient_line_matches_photoshop(
    filename: str, region: tuple[int, int, int, int]
) -> None:
    left, top, right, bottom = region
    reference, drawn = (x[top:bottom, left:right] for x in _renders(filename))
    # Some of the previews are dithered.
    assert np.abs(drawn - reference).max() <= 1.1


SCALED_LINES = (
    "31x11-123-scale75",
    "19x13--27-scale60",
    "19x13--27-scale60-offset",
    "27x21--71-scale75",
    "27x21--71-scale75-offset",
    "39x27--117-scale60",
    "39x27--117-scale60-offset",
    "31x11-123-scale100-offset",
    "scale-radial",
    "scale-angle",
    "scale-reflected",
    "scale-diamond",
    "scale-offset-radial",
    "scale-offset-reflected",
    "scale-offset-angle",
    "scale-offset-diamond",
    "offset-radial",
    "offset-angle",
    "offset-reflected",
    "offset-diamond",
)


@pytest.mark.parametrize("name", SCALED_LINES)
def test_a_scaled_or_moved_line_matches_photoshop(name: str) -> None:
    reference, drawn = _renders("effects/gradient-scaled-lines.psd")
    doc = PSDImage.open(full_name("effects/gradient-scaled-lines.psd"))
    layer = next(x for x in doc if x.name == name)
    area = np.s_[layer.top : layer.bottom, layer.left : layer.right]
    assert np.abs(drawn[area] - reference[area]).max() <= 1.1


@pytest.mark.parametrize(
    "name", ["overlay-30", "overlay-45", "overlay-135", "overlay-m135"]
)
def test_a_gradient_overlay_on_a_wide_box_matches_photoshop(name: str) -> None:
    reference, drawn = _renders("effects/gradient-angle-box.psd")
    doc = PSDImage.open(full_name("effects/gradient-angle-box.psd"))
    layer = next(x for x in doc if x.name == name)
    area = np.s_[layer.top : layer.bottom, layer.left : layer.right]
    assert np.abs(drawn[area] - reference[area]).max() <= 1.1


@pytest.mark.parametrize(
    "name", ["stroke-out-90", "stroke-in-90", "stroke-center-90", "stroke-out-30"]
)
def test_a_gradient_stroke_at_an_angle_matches_photoshop(name: str) -> None:
    reference, drawn = _renders("effects/gradient-angle-box.psd")
    doc = PSDImage.open(full_name("effects/gradient-angle-box.psd"))
    layer = next(x for x in doc if x.name == name)
    error = np.abs(drawn - reference)
    # The corners are left out: a stroke covers them differently with any paint.
    reach = 9
    across = np.s_[layer.top - reach : layer.bottom + reach, layer.left : layer.right]
    down = np.s_[layer.top : layer.bottom, layer.left - reach : layer.right + reach]
    assert max(error[across].max(), error[down].max()) <= 1.1


@pytest.mark.parametrize("toward", [-4, 4])
def test_the_last_bit_of_arctan2_does_not_move_the_wrap_of_an_angle_gradient(
    toward: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bit depends on the CPU, and some pixels lie exactly where the ramp wraps."""
    arctan2 = np.arctan2
    monkeypatch.setattr(
        np, "arctan2", lambda y, x: np.nextafter(arctan2(y, x), np.float32(toward))
    )
    reference, drawn = _renders.__wrapped__("gradient-styles.psd")
    left = 32 * STYLES.index("angle")
    for top in STYLE_ROWS.values():
        cell = np.s_[top + 1 : top + 31, left + 1 : left + 31]
        assert np.abs(drawn[cell] - reference[cell]).max() <= 1.1


@pytest.mark.parametrize("centered", [False, True])
def test_a_line_shorter_than_a_pixel_is_not_rounded_away(centered: bool) -> None:
    desc = Descriptor(classID=b"Grdn")
    desc[b"Scl "] = Double(1)
    start, end = paint._gradient_line((0, 0, 9, 9), desc, centered)
    assert start == pytest.approx((4.5 if centered else 4.455, 4.5))
    assert end == pytest.approx((4.545, 4.5))


def test_a_diamond_smaller_than_a_pixel_is_not_rounded_away() -> None:
    offsets = np.array([[-1.0, 0.0, 1.0]])
    ramp = paint._make_diamond_gradient(offsets, np.zeros((1, 1)), 0, -1)
    np.testing.assert_allclose(ramp, [[1.0, 0.0, 1.0]])
