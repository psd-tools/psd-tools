"""A gradient mixes its stops in its method's color space, bent by its smoothness."""

import json
import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.composite import paint
from psd_tools.composite.effects import stroke_bbox
from psd_tools.constants import ColorMode
from psd_tools.psd.descriptor import Descriptor, Double, Enumerated, Integer
from psd_tools.terminology import Enum, Key, Klass, Type

from ..utils import full_name

CELLS = [
    "default",
    "classic",
    "perceptual",
    "linear",
    "smooth",
    "classic-smoothness-0",
    "perceptual-smoothness-50",
]
CELL_HEIGHT = 120
# Mid-band of the top edge, up to its rounded corners.
BAND_ROW = 34
BAND_COLUMNS = slice(30, 90)
# Levels. The wrong interpolation is off by 15 or more.
MAX_ERROR = 1


@pytest.fixture(scope="module")
def fixture() -> tuple[np.ndarray, np.ndarray]:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("effects/stroke-gradient-methods.psd"))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    drawn = psd.composite(force=True, apply_icc=False)
    return (
        np.asarray(preview.convert("RGB"), float),
        np.asarray(drawn.convert("RGB"), float),
    )


@pytest.mark.parametrize("name", CELLS)
def test_a_stroke_ramp_matches_photoshop(
    fixture: tuple[np.ndarray, np.ndarray], name: str
) -> None:
    reference, drawn = fixture
    row = CELLS.index(name) * CELL_HEIGHT + BAND_ROW
    error = np.abs(drawn[row, BAND_COLUMNS] - reference[row, BAND_COLUMNS])
    assert error.max() <= MAX_ERROR


def _desc(
    method: bytes | None, smoothness: float = 4096.0, key: bytes = b"gs99"
) -> Descriptor:
    desc = Descriptor(classID=b"Strk")
    desc[b"Grad"] = Descriptor(classID=b"Grdn")
    desc[b"Grad"][b"Intr"] = Double(smoothness)
    if method is not None:
        desc[key] = Enumerated(enum=method)
    return desc


@pytest.mark.parametrize(
    ("method", "smoothness", "expected"),
    [
        (b"Gcls", 4096, ("srgb", 0.5)),
        (b"Gcls", 0, ("srgb", 0.0)),
        (b"Gcls", 2048, ("srgb", 0.25)),
        (b"Perc", 4096, ("oklab", 0.5)),
        (b"Lnr ", 4096, ("linear", 0.5)),
        (b"Smoo", 4096, paint._SMOOTH_RAMP),
        (b"Smoo", 0, paint._SMOOTH_RAMP),
        # No method is a file older than the key.
        (None, 4096, ("srgb", 0.5)),
        (None, 0, ("srgb", 0.0)),
        (b"Shpe", 4096, paint._LINEAR_SRGB_RAMP),
    ],
)
def test_a_ramp_follows_the_method_and_smoothness(
    method: bytes | None, smoothness: float, expected: tuple[str, float]
) -> None:
    assert paint._gradient_ramp(ColorMode.RGB, _desc(method, smoothness)) == expected


def test_a_ramp_outside_rgb_is_left_alone() -> None:
    ramp = paint._gradient_ramp(ColorMode.CMYK, _desc(b"Perc"))
    assert ramp == paint._LINEAR_SRGB_RAMP


@pytest.mark.parametrize("smoothness", [float("nan"), float("inf")])
def test_a_smoothness_that_is_not_finite_is_left_linear(smoothness: float) -> None:
    ramp = paint._gradient_ramp(ColorMode.RGB, _desc(b"Perc", smoothness))
    assert ramp == paint._LINEAR_SRGB_RAMP


def test_a_stroke_names_its_method_under_the_long_key() -> None:
    long_key = b"gradientsInterpolationMethod"
    stroke = _desc(b"Perc", key=long_key)
    stroke[Key.PaintType] = Enumerated(enum=b"GrFl")
    assert paint._gradient_ramp(ColorMode.RGB, stroke) == ("oklab", 0.5)

    ignored = _desc(b"Perc")
    ignored[Key.PaintType] = Enumerated(enum=b"GrFl")
    assert paint._gradient_ramp(ColorMode.RGB, ignored) == ("srgb", 0.5)
    # An overlay has no paint type, and its method is under `gs99`.
    overlay = _desc(b"Perc", key=long_key)
    overlay.classID = b"GrFl"
    assert paint._gradient_ramp(ColorMode.RGB, overlay) == ("srgb", 0.5)


@pytest.mark.parametrize("class_id", [b"null", b"gradientLayer"])
def test_a_fill_names_its_method_under_the_long_key(class_id: bytes) -> None:
    fill = _desc(b"Perc", key=b"gradientsInterpolationMethod")
    fill.classID = class_id
    assert paint._gradient_ramp(ColorMode.RGB, fill) == ("oklab", 0.5)

    ignored = _desc(b"Perc")
    ignored.classID = class_id
    assert paint._gradient_ramp(ColorMode.RGB, ignored) == ("srgb", 0.5)


# Bands top to bottom: four fill layers by method, Classic without smoothness, and
# a shape whose inside stroke, set to Perceptual, covers it.
FILL_BANDS = [
    "classic",
    "classic-0",
    "perceptual",
    "linear",
    "smooth",
    "vector-stroke",
]
FILL_BAND_HEIGHT = 16


@pytest.fixture(scope="module")
def fills() -> tuple[np.ndarray, np.ndarray]:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("gradients/fill-gradient-methods.psd"))
    assert [layer.name for layer in psd][-len(FILL_BANDS) :] == FILL_BANDS
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    drawn = psd.composite(force=True, apply_icc=False)
    return (
        np.asarray(preview.convert("RGB"), float),
        np.asarray(drawn.convert("RGB"), float),
    )


@pytest.mark.parametrize("name", FILL_BANDS)
def test_a_fill_ramp_matches_photoshop(
    fills: tuple[np.ndarray, np.ndarray], name: str
) -> None:
    reference, drawn = fills
    top = FILL_BANDS.index(name) * FILL_BAND_HEIGHT
    band = slice(top, top + FILL_BAND_HEIGHT)
    assert np.abs(drawn[band] - reference[band]).max() <= MAX_ERROR


@pytest.mark.parametrize("name", ["gradient-linear", "gradient-radial"])
def test_a_ramp_goes_around_a_stroke_as_in_photoshop(name: str) -> None:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("effects/stroke-fills.psd"))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGB"), float)
    drawn = np.asarray(psd.composite(force=True, apply_icc=False).convert("RGB"), float)
    left, top, right, bottom = next(x for x in psd if x.name == name).bbox
    # The four straight sides of the 12 px stroke, short of its corners.
    for side in (
        (slice(top - 12, top), slice(left, right)),
        (slice(bottom, bottom + 12), slice(left, right)),
        (slice(top, bottom), slice(left - 12, left)),
        (slice(top, bottom), slice(right, right + 12)),
    ):
        assert np.abs(drawn[side] - reference[side]).max() <= MAX_ERROR


BOX_CASES = (
    "odd-linear",
    "odd-angle",
    "odd-radial",
    "odd-reflected",
    "odd-diamond",
    "inside-linear",
    "inside-linear-180",
    "center-linear",
    "inside-angle",
    "outside-angle",
    "inside-linear-90",
    "inside-radial",
)


@pytest.mark.parametrize("name", BOX_CASES)
def test_a_ramp_is_placed_on_its_box_as_in_photoshop(name: str) -> None:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("effects/gradient-ramp-box.psd"))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGB"), float)
    drawn = np.asarray(psd.composite(force=True, apply_icc=False).convert("RGB"), float)
    layer = next(x for x in psd if x.name == name)
    left, top, right, bottom = layer.bbox
    # The straight sides of a stroke, short of its corners; an overlay whole.
    areas = [(slice(top, bottom), slice(left, right))]
    if name.startswith(("inside", "center", "outside")):
        desc = next(iter(layer.effects)).low_level
        size = int(desc[b"Sz  "].value)
        style = name.split("-")[0]
        outer = {"inside": 0, "center": size // 2, "outside": size}[style]
        inner = size - outer
        across = slice(left + inner, right - inner)
        down = slice(top + inner, bottom - inner)
        areas = [
            (slice(top - outer, top + inner), across),
            (slice(bottom - inner, bottom + outer), across),
            (down, slice(left - outer, left + inner)),
            (down, slice(right - inner, right + outer)),
        ]
    for area in areas:
        assert np.abs(drawn[area] - reference[area]).max() <= 1


@pytest.mark.parametrize("style", [b"Rdl ", b"Rflc"])
def test_a_ramp_on_a_one_pixel_high_box_matches_photoshop(style: bytes) -> None:
    pytest.importorskip("scipy")
    colors = [_color_stop(0, (0, 0, 0)), _color_stop(4096, (255, 255, 255))]
    desc = Descriptor(classID=b"null")
    desc[Key.Gradient] = Descriptor(classID=b"Grdn")
    desc[Key.Gradient][Type.GradientForm] = Enumerated(enum=Enum.CustomStops)
    desc[Key.Gradient][Key.Colors] = colors
    desc[Key.Gradient][Key.Transparency] = [_opacity_stop(0, 100)]
    # Without smoothness, so that the ramp is linear.
    desc[Key.Gradient][b"Intr"] = Double(0)
    desc[Key.Type] = Enumerated(typeID=b"GrdT", enum=style)
    color, _ = paint.draw_gradient_fill((0, 0, 9, 1), ColorMode.RGB, desc)
    assert color is not None
    # Black at the centre and white half a box, rounded up, away from it.
    expected = np.abs(np.arange(9) - 4) / 5
    np.testing.assert_allclose(color[0, :, 0], expected, atol=1 / 255)


@pytest.mark.parametrize("method", [b"Gcls", b"Perc", b"Lnr ", b"Smoo"])
def test_every_ramp_is_budgeted_for_its_peak(method: bytes) -> None:
    pytest.importorskip("scipy")
    psd = PSDImage.open(full_name("effects/stroke-gradient-methods.psd"))
    desc = next(
        e.low_level
        for layer in psd.descendants()
        for e in layer.effects
        if layer.name == "classic"
    )
    desc[b"gradientsInterpolationMethod"] = Enumerated(enum=method)
    side = 400
    tracemalloc.start()
    paint.draw_gradient_fill((0, 0, side, side), ColorMode.RGB, desc)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak <= side * side * paint.GRADIENT_FILL_BYTES


OVERLAY_CELLS = [
    "classic",
    "perceptual",
    "linear",
    "perceptual-smoothness-50",
    "linear-smoothness-0",
    "default",
]
OVERLAY_ROW = 60
OVERLAY_COLUMNS = slice(40, 80)


@pytest.mark.parametrize("name", OVERLAY_CELLS)
def test_an_overlay_ramp_matches_photoshop(name: str) -> None:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("effects/gradient-overlay-methods.psd"))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGB"), float)
    drawn = np.asarray(psd.composite(force=True, apply_icc=False).convert("RGB"), float)
    row = OVERLAY_CELLS.index(name) * CELL_HEIGHT + OVERLAY_ROW
    error = np.abs(drawn[row, OVERLAY_COLUMNS] - reference[row, OVERLAY_COLUMNS])
    assert error.max() <= MAX_ERROR


def _color_stop(location: int, rgb: tuple[float, float, float]) -> Descriptor:
    stop = Descriptor(classID=b"Clrt")
    stop[Key.Color] = Descriptor(classID=Klass.RGBColor)
    for key, value in zip((Key.Red, Key.Green, Key.Blue), rgb, strict=True):
        stop[Key.Color][key] = Double(value)
    stop[Key.Location] = Integer(location)
    stop[Key.Midpoint] = Integer(50)
    return stop


def _opacity_stop(location: int, opacity: float) -> Descriptor:
    stop = Descriptor(classID=b"TrnS")
    stop[Key.Opacity] = Double(opacity)
    stop[Key.Location] = Integer(location)
    stop[Key.Midpoint] = Integer(50)
    return stop


RED = (255.0, 0.0, 0.0)
BLUE = (0.0, 0.0, 255.0)
RED_DRAWN = [1.0, 0.0, 0.0]
BLUE_DRAWN = [0.0, 0.0, 1.0]


@pytest.mark.parametrize(
    "ramp", [paint._LINEAR_SRGB_RAMP, ("srgb", 0.5), ("oklab", 0.5)]
)
def test_co_located_stops_keep_their_hard_edge(ramp: tuple[str, float]) -> None:
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [
        _color_stop(0, RED),
        _color_stop(2048, RED),
        _color_stop(2048, BLUE),
        _color_stop(4096, BLUE),
    ]
    grad[Key.Transparency] = [
        _opacity_stop(0, 100.0),
        _opacity_stop(2048, 100.0),
        _opacity_stop(2048, 0.0),
        _opacity_stop(4096, 0.0),
    ]
    color, alpha = paint._make_linear_gradient_color(ColorMode.RGB, grad, ramp)
    assert color is not None and alpha is not None
    z = np.array([0.0, 0.25, 0.49, 0.5, 0.75, 1.0])
    np.testing.assert_allclose(color(z), [RED_DRAWN] * 3 + [BLUE_DRAWN] * 3, atol=1e-6)
    np.testing.assert_allclose(alpha(z), [1, 1, 1, 0, 0, 0], atol=1e-6)


@pytest.mark.parametrize("bend", [0.0, 0.25, 0.5])
def test_classic_opacity_bends_like_the_color(bend: float) -> None:
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [_color_stop(0, RED), _color_stop(4096, RED)]
    grad[Key.Transparency] = [_opacity_stop(0, 100.0), _opacity_stop(4096, 20.0)]
    _, alpha = paint._make_linear_gradient_color(ColorMode.RGB, grad, ("srgb", bend))
    assert alpha is not None
    z = np.linspace(0.0, 1.0, 9)
    along = (1 - bend) * z + bend * z * z * (3 - 2 * z)
    np.testing.assert_allclose(alpha(z), 1.0 - 0.8 * along, atol=1e-6)


def test_classic_smoothness_follows_uneven_stops_as_in_photoshop() -> None:
    white, dark = (255.0,) * 3, (25.5,) * 3
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [
        _color_stop(0, white),
        _color_stop(1024, dark),
        _color_stop(4096, white),
    ]
    grad[Key.Transparency] = [
        _opacity_stop(0, 100.0),
        _opacity_stop(1024, 10.0),
        _opacity_stop(4096, 100.0),
    ]
    color, alpha = paint._make_linear_gradient_color(ColorMode.RGB, grad, ("srgb", 0.5))
    assert color is not None and alpha is not None
    z = np.array([32, 64, 128, 192]) / 256
    # Photoshop's levels in these columns, the same for the color and the opacity (#1388).
    photoshop = [126, 26, 77, 178]
    np.testing.assert_allclose(color(z)[:, 0] * 255, photoshop, atol=MAX_ERROR)
    np.testing.assert_allclose(alpha(z) * 255, photoshop, atol=MAX_ERROR)


def _stop_cases() -> list[str]:
    spec = (
        Path(__file__).parents[3] / "tools/photoshop/specs/gradient-overlay-stops.json"
    )
    return [case["name"] for case in json.loads(spec.read_text())["cases"]]


@pytest.mark.parametrize("name", _stop_cases())
def test_a_ramp_through_several_stops_matches_photoshop(name: str) -> None:
    """Stops unevenly spaced, at a hard edge and beside a flat segment (#1388)."""
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("effects/gradient-overlay-stops.psd"))
    preview = psd.topil(apply_icc=False)
    drawn = psd.composite(force=True, apply_icc=False)
    assert preview is not None and drawn is not None
    left, top, right, bottom = next(sub for sub in psd if sub.name == name).bbox
    box = (left, (top + bottom) // 2, right, (top + bottom) // 2 + 1)
    reference = np.asarray(preview.crop(box).convert("RGB"), float)
    error = np.abs(np.asarray(drawn.crop(box).convert("RGB"), float) - reference)
    assert error.max() <= MAX_ERROR


def test_classic_smoothness_across_three_stops_matches_photoshop() -> None:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("colorprofiles/north_america_newspaper.psd"))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGB"), float)
    drawn = np.asarray(psd.composite(force=True, apply_icc=False).convert("RGB"), float)
    assert np.abs(drawn - reference).max() <= MAX_ERROR


@pytest.mark.parametrize(
    ("filename", "region"),
    [
        ("effects/inner-stroke-transparent-gradient.psd", np.s_[:, :]),
        ("effects/shape-stroke-raster-mask.psd", np.s_[4:24, 12:26]),
    ],
)
def test_an_opacity_ramp_matches_photoshop(
    filename: str, region: tuple[slice, slice]
) -> None:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name(filename))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGB"), float)
    drawn = np.asarray(psd.composite(force=True, apply_icc=False).convert("RGB"), float)
    assert np.abs(drawn[region] - reference[region]).max() <= MAX_ERROR


def test_a_hard_edge_at_the_end_holds_the_last_stop_past_it() -> None:
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [
        _color_stop(0, RED),
        _color_stop(4096, RED),
        _color_stop(4096, BLUE),
    ]
    color, _ = paint._make_linear_gradient_color(ColorMode.RGB, grad)
    assert color is not None
    z = np.array([0.5, 1.0, 1.5])
    np.testing.assert_allclose(color(z), [RED_DRAWN, BLUE_DRAWN, BLUE_DRAWN], atol=1e-6)


# Each case of the Smooth fixture and the levels it may be off by. Past two stops
# at even spacing the fit loosens at a saturated corner or a hard edge.
SMOOTH_CASES = {
    "two": 1,
    "two-smoothness-0": 1,
    "colors": 1,
    "low": 1,
    "zigzag": 1,
    "uneven": 2,
    "late": 1,
    "flat": 2,
    "three-colors": 12,
    "hard-edge": 20,
}
SMOOTH_ROW_HEIGHT = 12


@pytest.fixture(scope="module")
def smooth() -> tuple[PSDImage, np.ndarray, np.ndarray]:
    pytest.importorskip("scipy")
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("effects/gradient-overlay-smooth.psd"))
    preview = psd.topil(apply_icc=False)
    assert preview is not None
    drawn = psd.composite(force=True, apply_icc=False)
    return (
        psd,
        np.asarray(preview.convert("RGB"), float),
        np.asarray(drawn.convert("RGB"), float),
    )


@pytest.mark.parametrize("name", list(SMOOTH_CASES))
def test_a_smooth_ramp_matches_photoshop(
    smooth: tuple[PSDImage, np.ndarray, np.ndarray], name: str
) -> None:
    psd, reference, composited = smooth
    layer = next(layer for layer in psd if layer.name == name)
    desc = next(iter(layer.effects)).low_level
    color, _ = paint.draw_gradient_fill(layer.bbox, ColorMode.RGB, desc)
    assert color is not None
    row = list(SMOOTH_CASES).index(name) * SMOOTH_ROW_HEIGHT + SMOOTH_ROW_HEIGHT // 2
    columns = slice(layer.left, layer.right)
    # The ramp alone, and as the compositor draws it on the layer.
    for drawn in (color[color.shape[0] // 2] * 255, composited[row, columns]):
        assert np.abs(drawn - reference[row, columns]).max() <= SMOOTH_CASES[name]


@pytest.mark.parametrize(
    "locations", [(0, 0), (2048, 2048), (0, 1, 4096), (0, 4095, 4096), (0, 0, 0)]
)
def test_a_smooth_ramp_survives_crowded_stops(locations: tuple[int, ...]) -> None:
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [
        _color_stop(x, RED if i % 2 else BLUE) for i, x in enumerate(locations)
    ]
    color, _ = paint._make_linear_gradient_color(
        ColorMode.RGB, grad, paint._SMOOTH_RAMP
    )
    assert color is not None
    drawn = color(np.linspace(-0.5, 1.5, 101))
    assert np.isfinite(drawn).all()
    assert drawn.min() >= 0.0 and drawn.max() <= 1.0
    # A stop with a location to itself keeps its color there.
    for i, x in enumerate(locations):
        if locations.count(x) == 1:
            expected = RED_DRAWN if i % 2 else BLUE_DRAWN
            np.testing.assert_allclose(color(x / 4096), expected, atol=1e-3)


def test_a_smooth_ramp_keeps_a_hard_edge() -> None:
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [
        _color_stop(0, RED),
        _color_stop(2048, RED),
        _color_stop(2048, BLUE),
        _color_stop(4096, BLUE),
    ]
    color, _ = paint._make_linear_gradient_color(
        ColorMode.RGB, grad, paint._SMOOTH_RAMP
    )
    assert color is not None
    z = np.array([0.0, 0.25, 0.499, 0.5, 0.75, 1.0])
    np.testing.assert_allclose(color(z), [RED_DRAWN] * 3 + [BLUE_DRAWN] * 3, atol=1e-3)


@pytest.mark.parametrize(
    "locations",
    [[0.0, float("nan"), 4096.0], [0.0, float("inf")], list(range(1025))],
)
def test_a_smooth_ramp_it_cannot_spline_is_left_linear(
    locations: list[float],
) -> None:
    grad = Descriptor(classID=b"Grdn")
    grad[Key.Colors] = [_color_stop(0, RED) for _ in locations]
    for stop, location in zip(grad[Key.Colors], locations, strict=True):
        stop[Key.Location] = Double(location)
    color, _ = paint._make_linear_gradient_color(
        ColorMode.RGB, grad, paint._SMOOTH_RAMP
    )
    assert color is not None
    assert color.__qualname__.startswith("_bent_interpolation")


@pytest.mark.parametrize("stops", [2, 3, 1024])
def test_a_smooth_table_is_budgeted_for_its_peak(stops: int) -> None:
    desc = _desc(b"Smoo")
    desc[b"Grad"][Type.GradientForm] = Enumerated(enum=Enum.CustomStops)
    desc[b"Grad"][Key.Colors] = [
        _color_stop(round(4096 * i / (stops - 1)), RED if i % 2 else BLUE)
        for i in range(stops)
    ]
    X = np.linspace(0.0, 1.0, stops).tolist()
    Y = [np.full(3, i % 2, np.float32) for i in range(stops)]
    tracemalloc.start()
    paint._smooth_interpolation(X, Y)(np.zeros(1))
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak <= paint.gradient_table_bytes(ColorMode.RGB, desc)


@pytest.mark.parametrize("method", [b"Gcls", b"Smoo"])
def test_a_small_smooth_fill_counts_its_table_against_the_budget(
    method: bytes,
) -> None:
    psd = PSDImage.open(full_name("effects/gradient-overlay-smooth.psd"))
    layer = next(layer for layer in psd if layer.name == "two")
    desc = next(iter(layer.effects)).low_level
    desc[b"gs99"] = Enumerated(enum=method)
    viewport = (0, 0, 4, 4)
    psd._psd._max_alloc_bytes = 4 * 4 * paint.GRADIENT_FILL_BYTES
    if method == b"Gcls":
        paint._check_gradient_size(layer, viewport, desc)
        return
    with pytest.raises(ValueError):
        paint._check_gradient_size(layer, viewport, desc)


@pytest.mark.parametrize(
    ("color_mode", "form", "location"),
    [
        (ColorMode.CMYK, Enum.CustomStops, 4096.0),
        (ColorMode.RGB, Enum.ColorNoise, 4096.0),
        (ColorMode.RGB, Enum.CustomStops, float("nan")),
    ],
)
def test_a_ramp_with_no_spline_is_charged_no_table(
    color_mode: ColorMode, form: bytes, location: float
) -> None:
    desc = _desc(b"Smoo")
    desc[b"Grad"][Type.GradientForm] = Enumerated(enum=form)
    stops = [_color_stop(0, RED), _color_stop(4096, BLUE)]
    stops[1][Key.Location] = Double(location)
    desc[b"Grad"][Key.Colors] = stops
    assert paint.gradient_table_bytes(color_mode, desc) == 0


def test_empty_output_builds_no_smooth_table(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(c: np.ndarray) -> np.ndarray:
        raise AssertionError("the table was built")

    color = paint._smooth_interpolation([0.0, 1.0], [np.zeros(3), np.ones(3)])
    monkeypatch.setattr(paint, "_oklab_to_srgb", refuse)
    assert color(np.zeros((0, 0))).shape == (0, 0, 3)
    with pytest.raises(AssertionError, match="the table was built"):
        color(np.zeros(1))


def _smooth_desc(stops: int = 2) -> Descriptor:
    desc = _desc(b"Smoo")
    desc[b"Grad"][Type.GradientForm] = Enumerated(enum=Enum.CustomStops)
    desc[b"Grad"][Key.Colors] = [
        _color_stop(round(4096 * i / (stops - 1)), RED) for i in range(stops)
    ]
    return desc


@pytest.mark.parametrize("viewport", [(0, 0, 4, 0), (0, 0, 0, 4)])
def test_an_empty_smooth_fill_is_charged_no_table(
    viewport: tuple[int, int, int, int],
) -> None:
    psd = PSDImage.open(full_name("effects/gradient-overlay-smooth.psd"))
    psd._psd._max_alloc_bytes = 4 * paint.GRADIENT_FILL_BYTES
    paint._check_gradient_size(psd[0], viewport, _smooth_desc())


def test_an_over_limit_ramp_is_not_read_to_be_measured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*args: object) -> None:
        raise AssertionError("the stops were copied")

    desc = _smooth_desc(paint._SMOOTH_MAX_STOPS + 1)
    monkeypatch.setattr(paint, "_collect_stops", refuse)
    assert paint.gradient_table_bytes(ColorMode.RGB, desc) == 0


@pytest.mark.parametrize("color_mode", [ColorMode.RGB, ColorMode.CMYK])
def test_a_smooth_stroke_effect_counts_its_table_against_the_budget(
    color_mode: ColorMode,
) -> None:
    pytest.importorskip("scipy")
    bbox = (0, 0, 4, 4)
    desc = _smooth_desc()
    desc[Key.PaintType] = Enumerated(enum=Enum.GradientFill)
    desc[b"gradientsInterpolationMethod"] = Enumerated(enum=b"Smoo")
    desc[Key.SizeKey] = Double(1.0)
    desc[Key.Style] = Enumerated(enum=Enum.OutsetFrame)
    left, top, right, bottom = stroke_bbox(bbox, desc, color_mode=color_mode)
    pixels = (right - left) * (bottom - top) * paint.GRADIENT_FILL_BYTES
    table = paint.gradient_table_bytes(color_mode, desc)
    assert bool(table) == (color_mode == ColorMode.RGB)
    stroke_bbox(bbox, desc, pixels + table, color_mode=color_mode)
    with pytest.raises(ValueError, match="over the configured budget"):
        stroke_bbox(bbox, desc, pixels + table - 1, color_mode=color_mode)
