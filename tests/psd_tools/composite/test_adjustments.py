import io
import logging
import struct
from collections.abc import Callable
from typing import Any, Literal

import numpy as np
import pytest

from psd_tools.api import adjustments
from psd_tools.api.layers import ADJUSTMENT_COLOR_MODES, AdjustmentLayer
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite.adjustments import (
    _legacy_brightnesscontrast_lut,
    _parse_device_link,
    apply_blackandwhite,
    apply_channelmixer,
    apply_colorlookup,
    apply_curves,
    apply_exposure,
    apply_huesaturation,
    apply_levels,
    apply_posterize,
    apply_selectivecolor,
    apply_threshold,
)
from psd_tools.constants import BlendMode, ColorMode, Tag
from psd_tools.psd.adjustments import Curves as CurvesData
from psd_tools.psd.adjustments import HueSaturation as HueSaturationData

from ..utils import full_name
from .test_composite import (
    check_composite_quality,
    check_icc_composite_quality,
    composite_error,
)

logger = logging.getLogger(__name__)

# Tolerances used for MSE computation over test images (shape (200, 200, C), values in [0,1])

LOOSE = 5e-4  # tolerance for approximate adjustment algorithms which can be improved (e.g. brightness/contrast)
ACCURATE = 5e-5  # tolerance for accurate adjustment algorithms (e.g. curves)
STRICT = 5e-6  # tolerance for precise adjustment algorithms (e.g. threshold)


# Brightness & Contrast
brightnesscontrast_tests = {
    "brightnesscontrast": LOOSE,
    "brightnesscontrast_legacy": ACCURATE,
}
brightnesscontrast_colorspaces = ["rgb", "cmyk", "grayscale"]


@pytest.mark.parametrize("name", brightnesscontrast_tests.keys())
@pytest.mark.parametrize("colormode", brightnesscontrast_colorspaces)
def test_brightnesscontrast_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, brightnesscontrast_tests[name])


@pytest.mark.parametrize("name", brightnesscontrast_tests.keys())
@pytest.mark.parametrize("colormode", brightnesscontrast_colorspaces)
def test_brightnesscontrast_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, brightnesscontrast_tests[name], False)


def _patch_data(monkeypatch: pytest.MonkeyPatch, layer: Any, value: Any) -> None:
    """Make *layer* read *value* as its settings block, for this test only."""
    monkeypatch.setattr(type(layer), "_data", property(lambda self: value))


def test_legacy_brightnesscontrast_at_full_contrast_is_a_threshold() -> None:
    t = np.linspace(0, 1, 256, dtype=np.float32)
    lut = _legacy_brightnesscontrast_lut(0, 100, t)
    assert np.isfinite(lut).all()
    assert (lut[:127] == 0).all()
    assert (lut[128:] == 1).all()


# Levels
levels_tests = {
    "levels": ACCURATE,
}
levels_colorspaces = ["rgb", "cmyk", "grayscale"]


@pytest.mark.parametrize("name", levels_tests.keys())
@pytest.mark.parametrize("colormode", levels_colorspaces)
def test_levels_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, levels_tests[name])


@pytest.mark.parametrize("name", levels_tests.keys())
@pytest.mark.parametrize("colormode", levels_colorspaces)
def test_levels_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, levels_tests[name], False)


# Curves
curves_tests = {
    "curves": ACCURATE,
}
curves_colorspaces = ["rgb", "cmyk", "grayscale"]


@pytest.mark.parametrize("name", curves_tests.keys())
@pytest.mark.parametrize("colormode", curves_colorspaces)
def test_curves_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, curves_tests[name])


@pytest.mark.parametrize("name", curves_tests.keys())
@pytest.mark.parametrize("colormode", curves_colorspaces)
def test_curves_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, curves_tests[name], False)


def test_curves_without_extra_records_leaves_the_image_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    layer = PSDImage.open(full_name("fill_adjustments.psd"))[6]
    assert isinstance(layer, adjustments.Curves)
    _patch_data(monkeypatch, layer, CurvesData(version=4))
    image = np.zeros((2, 2, 3), dtype=np.float32)
    assert apply_curves(image, ColorMode.RGB, layer) is image


@pytest.mark.parametrize(
    "index, apply",
    [
        (5, apply_levels),
        (7, apply_exposure),
        (9, apply_huesaturation),
        (16, apply_posterize),
        (17, apply_threshold),
    ],
)
def test_an_absent_adjustment_block_leaves_the_image_alone(
    monkeypatch: pytest.MonkeyPatch, index: int, apply: Callable[..., np.ndarray]
) -> None:
    layer = PSDImage.open(full_name("fill_adjustments.psd"))[index]
    _patch_data(monkeypatch, layer, None)
    image = np.zeros((2, 2, 3), dtype=np.float32)
    assert apply(image, ColorMode.RGB, layer) is image


def test_an_absent_adjustment_block_leaves_the_composite_alone_under_multiply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(full_name("fill_adjustments.psd"))
    layer = psd[5]
    assert isinstance(layer, adjustments.Levels)
    layer.visible = False
    expected = psd.composite(force=True)
    layer.visible = True
    layer.blend_mode = BlendMode.MULTIPLY
    _patch_data(monkeypatch, layer, None)
    assert psd.composite(force=True).tobytes() == expected.tobytes()


def test_a_neutral_adjustment_still_blends_under_multiply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(full_name("fill_adjustments.psd"))
    layer = psd[9]
    assert isinstance(layer, adjustments.HueSaturation)
    layer.visible = False
    hidden = psd.composite(force=True)
    layer.visible = True
    layer.blend_mode = BlendMode.MULTIPLY
    neutral = HueSaturationData(enable=0, colorization=(0, 0, 0), master=(0, 0, 0))
    _patch_data(monkeypatch, layer, neutral)
    assert psd.composite(force=True).tobytes() != hidden.tobytes()


# Black & White
# Photoshop cannot author the adjustment in CMYK or grayscale, so only RGB is covered.
blackandwhite_tests = {
    "blackandwhite_rgb": STRICT,
    "blackandwhite_out_of_range_rgb": STRICT,
    "blackandwhite_16bits_rgb": STRICT,
    # The tint is a Color blend of the grey, which Photoshop only approximates.
    "blackandwhite_tint_rgb": ACCURATE,
}


@pytest.mark.parametrize("name", blackandwhite_tests.keys())
def test_blackandwhite_composite_matches_the_stored_preview(name: str) -> None:
    psd = PSDImage.open(full_name(f"adjustments/{name}.psd"))
    composite_error(psd, blackandwhite_tests[name], force=True)


def test_blackandwhite_out_of_range_sliders_are_stored_unclamped() -> None:
    psd = PSDImage.open(full_name("adjustments/blackandwhite_out_of_range_rgb.psd"))
    layer = next(x for x in psd if isinstance(x, adjustments.BlackAndWhite))
    assert (layer.red, layer.yellow, layer.blue, layer.magenta) == (
        -300,
        400,
        500,
        -400,
    )


@pytest.mark.parametrize("colormode", [ColorMode.CMYK, ColorMode.GRAYSCALE])
def test_blackandwhite_leaves_other_color_modes_alone(
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE],
) -> None:
    layer = PSDImage.open(full_name("adjustments/blackandwhite_rgb.psd"))[-1]
    assert isinstance(layer, adjustments.BlackAndWhite)
    image = np.full((2, 2, ColorMode.channels(colormode)), 0.5, dtype=np.float32)
    assert apply_blackandwhite(image, colormode, layer) is image


# Channel Mixer
@pytest.mark.parametrize("colormode", ["rgb", "cmyk"])
def test_channelmixer_composite_matches_the_stored_preview(colormode: str) -> None:
    psd = PSDImage.open(full_name(f"adjustments/channelmixer_{colormode}.psd"))
    composite_error(psd, STRICT, force=True)


def _channelmixer(
    colormode: str, coefficients: list[list[int]], monochrome: bool = False
) -> adjustments.ChannelMixer:
    psd = PSDImage.open(full_name(f"adjustments/channelmixer_{colormode}.psd"))
    layer = next(x for x in psd if isinstance(x, adjustments.ChannelMixer))
    layer.coefficients = coefficients
    layer.monochrome = monochrome
    return layer


def test_channelmixer_rows_are_output_channels() -> None:
    layer = _channelmixer(
        "rgb", [[0, 50, 0, 0, 10], [0, 0, 100, 0, 0], [100, 100, 100, 0, -50], [0] * 5]
    )
    image = np.array([[[0.2, 0.4, 0.6]]], dtype=np.float32)
    out = apply_channelmixer(image, ColorMode.RGB, layer)
    assert out[0, 0] == pytest.approx([0.3, 0.6, 0.7], abs=1e-6)


def test_channelmixer_mixes_ink_in_cmyk() -> None:
    layer = _channelmixer(
        "cmyk",
        [[0, 50, 0, 0, 10], [0, 0, 100, 0, 0], [0, 0, 0, 100, 0], [100, 0, 0, 0, 0]],
    )
    ink = np.array([[[0.2, 0.4, 0.6, 0.8]]], dtype=np.float32)
    out = 1 - apply_channelmixer(1 - ink, ColorMode.CMYK, layer)
    assert out[0, 0] == pytest.approx([0.3, 0.6, 0.8, 0.2], abs=1e-6)


@pytest.mark.parametrize(
    ("colormode", "expected"),
    [("rgb", [0.35, 0.35, 0.35]), ("cmyk", [0.0, 0.0, 0.0, 0.35])],
)
def test_channelmixer_monochrome_reads_the_first_row(
    colormode: str, expected: list[float]
) -> None:
    layer = _channelmixer(
        colormode, [[50, 25, 0, 0, 15], *[[100] * 5] * 3], monochrome=True
    )
    values = np.array([[[0.2, 0.4, 0.6, 0.8][: len(expected)]]], dtype=np.float32)
    if colormode == "cmyk":
        out = 1 - apply_channelmixer(1 - values, ColorMode.CMYK, layer)
    else:
        out = apply_channelmixer(values, ColorMode.RGB, layer)
    assert out[0, 0] == pytest.approx(expected, abs=1e-6)


def test_channelmixer_limits_each_output_channel() -> None:
    layer = _channelmixer(
        "rgb", [[200, 0, 0, 0, 0], [0, -200, 0, 0, 100], [0, 0, 100, 0, 0], [0] * 5]
    )
    image = np.array([[[0.8, 0.9, 0.6]]], dtype=np.float32)
    out = apply_channelmixer(image, ColorMode.RGB, layer)
    assert out[0, 0] == pytest.approx([1.0, 0.0, 0.6], abs=1e-6)


def test_channelmixer_keeps_alpha() -> None:
    layer = _channelmixer("rgb", [[0, 0, 0, 0, 100]] * 4)
    image = np.full((1, 1, 4), 0.25, dtype=np.float32)
    out = apply_channelmixer(image, ColorMode.RGB, layer)
    assert out[0, 0].tolist() == [1.0, 1.0, 1.0, 0.25]


def test_channelmixer_leaves_grayscale_alone() -> None:
    layer = _channelmixer("rgb", [[0] * 5] * 4)
    image = np.full((2, 2, 1), 0.5, dtype=np.float32)
    assert apply_channelmixer(image, ColorMode.GRAYSCALE, layer) is image


# Selective Color
@pytest.mark.parametrize("colormode", ["rgb", "cmyk"])
def test_selectivecolor_composite_matches_the_stored_preview(colormode: str) -> None:
    psd = PSDImage.open(full_name(f"adjustments/selectivecolor_{colormode}.psd"))
    composite_error(psd, STRICT, force=True)


_NO_CORRECTION = (0, 0, 0, 0)
_SELECTIVE_NAMES = (
    "reds",
    "yellows",
    "greens",
    "cyans",
    "blues",
    "magentas",
    "whites",
    "neutrals",
    "blacks",
)


def _selectivecolor(
    corrections: dict[str, tuple[int, int, int, int]],
    method: int = 1,
    colormode: str = "rgb",
) -> adjustments.SelectiveColor:
    psd = PSDImage.open(full_name(f"adjustments/selectivecolor_{colormode}.psd"))
    layer = next(x for x in psd if isinstance(x, adjustments.SelectiveColor))
    layer.corrections = {
        **dict.fromkeys(_SELECTIVE_NAMES, _NO_CORRECTION),
        **corrections,
    }
    layer.method = method
    return layer


def _selective_rgb(
    pixel: list[float], layer: adjustments.SelectiveColor
) -> list[float]:
    image = np.array([[pixel]], dtype=np.float32)
    return apply_selectivecolor(image, ColorMode.RGB, layer)[0, 0].tolist()


@pytest.mark.parametrize(
    ("name", "pixel", "weight"),
    [
        ("reds", [0.8, 0.4, 0.2], 0.4),
        ("yellows", [0.8, 0.6, 0.2], 0.4),
        ("greens", [0.4, 0.8, 0.2], 0.4),
        ("cyans", [0.2, 0.6, 0.8], 0.4),
        ("blues", [0.2, 0.4, 0.8], 0.4),
        ("magentas", [0.8, 0.2, 0.6], 0.4),
        ("whites", [0.9, 0.8, 0.7], 0.4),
        ("neutrals", [0.8, 0.6, 0.3], 0.5),
        ("blacks", [0.3, 0.2, 0.1], 0.4),
    ],
)
def test_selectivecolor_ranges(name: str, pixel: list[float], weight: float) -> None:
    layer = _selectivecolor({name: (10, 0, 0, 0)})
    expected = [pixel[0] - 0.1 * weight, *pixel[1:]]
    assert _selective_rgb(pixel, layer) == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize(
    "name", ["reds", "yellows", "greens", "cyans", "blues", "magentas"]
)
def test_selectivecolor_color_ranges_skip_grays(name: str) -> None:
    layer = _selectivecolor({name: (50, 50, 50, 50)})
    assert _selective_rgb([0.4, 0.4, 0.4], layer) == pytest.approx([0.4] * 3)


@pytest.mark.parametrize(
    ("method", "expected"),
    # Ink is (0.2, 0.6, 0.8) and the reds weight is 0.4.
    [(0, [0.76, 0.328, 0.168]), (1, [0.6, 0.28, 0.16])],
)
def test_selectivecolor_relative_and_absolute(
    method: int, expected: list[float]
) -> None:
    layer = _selectivecolor({"reds": (50, 30, 10, 0)}, method)
    out = _selective_rgb([0.8, 0.4, 0.2], layer)
    assert out == pytest.approx(expected, abs=1e-6)


def test_selectivecolor_black_compounds_with_each_color_in_rgb() -> None:
    layer = _selectivecolor({"reds": (50, 0, -50, 20)})
    # (1 + color) * (1 + black) - 1 gives 0.8, 0.2 and -0.4.
    out = _selective_rgb([0.8, 0.4, 0.2], layer)
    assert out == pytest.approx([0.48, 0.32, 0.36], abs=1e-6)


def test_selectivecolor_limits_each_range_before_weighting_it() -> None:
    # The red channel holds no more than 0.8 extra ink, taken at the weight 0.4.
    layer = _selectivecolor({"reds": (100, 0, 0, 100)})
    out = _selective_rgb([0.8, 0.4, 0.2], layer)
    assert out == pytest.approx([0.48, 0.24, 0.12], abs=1e-6)


def test_selectivecolor_sums_ranges_from_the_input_pixel() -> None:
    layer = _selectivecolor({"reds": (50, 0, 0, 0), "neutrals": (0, 50, 0, 0)})
    # Both weights are 0.4; reds must not change the weight neutrals sees.
    out = _selective_rgb([0.8, 0.4, 0.2], layer)
    assert out == pytest.approx([0.6, 0.24, 0.2], abs=1e-6)


@pytest.mark.parametrize(
    ("method", "expected"),
    [(0, [0.3, 0.4, 0.6, 0.1]), (1, [0.7, 0.4, 0.6, 0.0])],
)
def test_selectivecolor_adjusts_each_plate_in_cmyk(
    method: int, expected: list[float]
) -> None:
    layer = _selectivecolor({"neutrals": (50, 0, 0, -50)}, method, "cmyk")
    ink = np.array([[[0.2, 0.4, 0.6, 0.2]]], dtype=np.float32)
    # The pixel reads as (0.64, 0.48, 0.32), a neutrals weight of 0.68.
    out = 1 - apply_selectivecolor(1 - ink, ColorMode.CMYK, layer)
    change = (np.array(expected) - ink[0, 0]) * 0.68
    assert out[0, 0] == pytest.approx(ink[0, 0] + change, abs=1e-6)


def test_selectivecolor_takes_black_ink_as_black_in_cmyk() -> None:
    layer = _selectivecolor(
        {"blacks": (0, 0, 0, -50), "whites": (50, 50, 50, 0)}, colormode="cmyk"
    )
    ink = np.array([[[0.0, 0.0, 0.0, 1.0]]], dtype=np.float32)
    out = 1 - apply_selectivecolor(1 - ink, ColorMode.CMYK, layer)
    assert out[0, 0] == pytest.approx([0.0, 0.0, 0.0, 0.5], abs=1e-6)


@pytest.mark.parametrize("colormode", [ColorMode.RGB, ColorMode.CMYK])
@pytest.mark.parametrize("method", [0, 1])
def test_selectivecolor_without_corrections_is_identity(
    colormode: Literal[ColorMode.CMYK, ColorMode.RGB], method: int
) -> None:
    layer = _selectivecolor({}, method)
    image = np.random.default_rng(0).random(
        (4, 4, ColorMode.channels(colormode)), dtype=np.float32
    )
    assert apply_selectivecolor(image, colormode, layer) is image


def test_selectivecolor_keeps_alpha() -> None:
    layer = _selectivecolor({"neutrals": (100, 100, 100, 0)})
    image = np.full((1, 1, 4), 0.5, dtype=np.float32)
    out = apply_selectivecolor(image, ColorMode.RGB, layer)
    assert out[0, 0].tolist() == [0.0, 0.0, 0.0, 0.5]


def test_selectivecolor_leaves_grayscale_alone() -> None:
    layer = _selectivecolor({"neutrals": (100, 100, 100, 100)})
    image = np.full((2, 2, 1), 0.5, dtype=np.float32)
    assert apply_selectivecolor(image, ColorMode.GRAYSCALE, layer) is image


def test_selectivecolor_with_missing_records() -> None:
    layer = _selectivecolor({"reds": (10, 0, 0, 0)})
    # Record 0 is unused, so this keeps reds alone.
    del layer._data.data[2:]
    out = _selective_rgb([0.8, 0.4, 0.2], layer)
    assert out == pytest.approx([0.76, 0.4, 0.2], abs=1e-6)
    del layer._data.data[:]
    image = np.full((1, 1, 3), 0.5, dtype=np.float32)
    assert apply_selectivecolor(image, ColorMode.RGB, layer) is image


def test_selectivecolor_without_a_block_is_identity() -> None:
    layer = _selectivecolor({})
    del layer.tagged_blocks[Tag.SELECTIVE_COLOR]
    image = np.full((1, 1, 3), 0.5, dtype=np.float32)
    assert apply_selectivecolor(image, ColorMode.RGB, layer) is image


# Exposure
exposure_tests = {
    "exposure": ACCURATE,
}
exposure_colorspaces = ["rgb", "grayscale"]


@pytest.mark.parametrize("name", exposure_tests.keys())
@pytest.mark.parametrize("colormode", exposure_colorspaces)
def test_exposure_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, exposure_tests[name])


@pytest.mark.parametrize("name", exposure_tests.keys())
@pytest.mark.parametrize("colormode", exposure_colorspaces)
def test_exposure_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, exposure_tests[name], False)


# Hue/Saturation
huesaturation_tests = {
    "huesaturation": LOOSE,  # lower accuracy is due to how _apply_saturation works
    "huesaturation_saturation": ACCURATE,  # test saturation in isolation
    "huesaturation_lightness": ACCURATE,  # test lightness in isolation
    "huesaturation_colorize": ACCURATE,
}
huesaturation_colorspaces = ["rgb"]  # CMYK not implemented


@pytest.mark.parametrize("name", huesaturation_tests.keys())
@pytest.mark.parametrize("colormode", huesaturation_colorspaces)
def test_huesaturation_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, huesaturation_tests[name])


@pytest.mark.parametrize("name", huesaturation_tests.keys())
@pytest.mark.parametrize("colormode", huesaturation_colorspaces)
def test_huesaturation_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, huesaturation_tests[name], False)


# Invert
invert_tests = {
    "invert": ACCURATE,
}
invert_colorspaces = ["rgb", "cmyk", "grayscale"]


@pytest.mark.parametrize("name", invert_tests.keys())
@pytest.mark.parametrize("colormode", invert_colorspaces)
def test_invert_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, invert_tests[name])


@pytest.mark.parametrize("name", invert_tests.keys())
@pytest.mark.parametrize("colormode", invert_colorspaces)
def test_invert_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, invert_tests[name], False)


# Posterize
posterize_tests = {
    "posterize": ACCURATE,
    "posterize_16bits": ACCURATE,
}
posterize_colorspaces = ["rgb", "cmyk", "grayscale"]


@pytest.mark.parametrize("name", posterize_tests.keys())
@pytest.mark.parametrize("colormode", posterize_colorspaces)
def test_posterize_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, posterize_tests[name])


@pytest.mark.parametrize("name", posterize_tests.keys())
@pytest.mark.parametrize("colormode", posterize_colorspaces)
def test_posterize_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, posterize_tests[name], False)


# Threshold
threshold_tests = {
    "threshold": STRICT,
    "threshold_16bits": STRICT,
}
threshold_colorspaces = ["rgb", "grayscale"]  # CMYK not implemented


@pytest.mark.parametrize("name", threshold_tests.keys())
@pytest.mark.parametrize("colormode", threshold_colorspaces)
def test_threshold_composite_icc(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}"
    check_icc_composite_quality(filename, threshold_tests[name])


@pytest.mark.parametrize("name", threshold_tests.keys())
@pytest.mark.parametrize("colormode", threshold_colorspaces)
def test_threshold_composite_error(name: str, colormode: str) -> None:
    filename = f"adjustments/{name}_{colormode}.psd"
    check_composite_quality(filename, threshold_tests[name], False)


# Nested composition
@pytest.mark.parametrize("number", ["1", "2", "3", "4", "5"])
def test_adjustment_nested_composition(number) -> None:
    filename = f"adjustments/adjustment_nested_composition_{number}"
    check_icc_composite_quality(filename, 0.0005)
    check_composite_quality(f"{filename}.psd", 0.0005, False)


# Clipping
def test_adjustment_clipping() -> None:
    filename = "adjustments/adjustment_clipping"
    check_icc_composite_quality(filename, 0.0005)
    check_composite_quality(f"{filename}.psd", 0.0005, False)


RGB, CMYK, GRAY = ColorMode.RGB, ColorMode.CMYK, ColorMode.GRAYSCALE

# Modes in which Photoshop offers the adjustment; classes absent here accept every
# mode the compositor handles.
ADJUSTMENT_MODES = {
    adjustments.Exposure: {GRAY, RGB},
    adjustments.Vibrance: {RGB},
    adjustments.HueSaturation: {CMYK, RGB},
    adjustments.ColorBalance: {CMYK, RGB},
    adjustments.BlackAndWhite: {RGB},
    adjustments.PhotoFilter: {CMYK, RGB},
    adjustments.ChannelMixer: {CMYK, RGB},
    adjustments.ColorLookup: {RGB},
    adjustments.SelectiveColor: {CMYK, RGB},
}
ALL_ADJUSTMENTS = [
    cls
    for cls in vars(adjustments).values()
    if isinstance(cls, type)
    and issubclass(cls, AdjustmentLayer)
    and cls.__module__ == adjustments.__name__
]


@pytest.mark.parametrize("cls", ALL_ADJUSTMENTS, ids=lambda cls: cls.__name__)
def test_adjustment_color_modes(cls: type[AdjustmentLayer]) -> None:
    expected = ADJUSTMENT_MODES.get(cls, set(ADJUSTMENT_COLOR_MODES))
    assert set(cls._color_modes) == expected


def _forge(base: str, donor: str, old_tag: Tag, new_tag: Tag) -> PSDImage:
    """Swap the adjustment of ``base`` for the ``new_tag`` block of ``donor``."""
    donor_psd = PSDImage.open(full_name(f"adjustments/{donor}"))
    donor_layer = next(
        layer for layer in donor_psd.descendants() if isinstance(layer, AdjustmentLayer)
    )
    donor_block = donor_layer.tagged_blocks[new_tag]

    psd = PSDImage.open(full_name(f"adjustments/{base}"))
    for layer in psd.descendants():
        if isinstance(layer, AdjustmentLayer):
            del layer.tagged_blocks[old_tag]
            layer.tagged_blocks[new_tag] = donor_block
            layer.blend_mode = BlendMode.MULTIPLY

    buf = io.BytesIO()
    psd.save(buf)
    buf.seek(0)
    return PSDImage.open(buf)


@pytest.mark.parametrize(
    "base, donor, old_tag, new_tag, kind",
    [
        ("posterize_cmyk", "exposure_rgb", Tag.POSTERIZE, Tag.EXPOSURE, "exposure"),
        (
            "posterize_grayscale",
            "huesaturation_rgb",
            Tag.POSTERIZE,
            Tag.HUE_SATURATION,
            "huesaturation",
        ),
    ],
)
def test_unsupported_color_mode_is_skipped_before_blend(
    base: str, donor: str, old_tag: Tag, new_tag: Tag, kind: str
) -> None:
    psd = _forge(f"{base}.psd", f"{donor}.psd", old_tag, new_tag)
    layers = [
        layer
        for layer in psd.descendants()
        if isinstance(layer, AdjustmentLayer) and layer.kind == kind
    ]
    assert layers
    assert not any(layer._drawable() for layer in layers)

    shown = np.asarray(psd.composite(force=True))
    for layer in layers:
        layer.visible = False
    hidden = np.asarray(psd.composite(force=True))
    assert np.array_equal(shown, hidden)


def test_unsupported_color_mode_edit_keeps_preview() -> None:
    psd = _forge("posterize_cmyk.psd", "exposure_rgb.psd", Tag.POSTERIZE, Tag.EXPOSURE)
    for layer in psd.descendants():
        if isinstance(layer, adjustments.Exposure):
            layer.exposure = 1.5
    assert not psd.is_updated()


# Color Lookup
# Photoshop applies it in RGB only. Dither is a one-level noise that is not drawn.
colorlookup_tests = {
    "colorlookup_rgb": ACCURATE,
    "colorlookup_16bits_rgb": ACCURATE,
}


@pytest.mark.parametrize("name", colorlookup_tests.keys())
def test_colorlookup_composite_matches_the_stored_preview(name: str) -> None:
    psd = PSDImage.open(full_name(f"adjustments/{name}.psd"))
    composite_error(psd, colorlookup_tests[name], force=True)


def _device_link(
    clut: np.ndarray,
    curves: bytes = b"",
    width: int = 2,
    matrix: bytes = b"",
    b_curves: bytes = b"",
    m_curves: bytes = b"",
) -> bytes:
    """An RGB link profile whose ``A2B0`` is a lutAToB of A curves, CLUT, matrix, B curves."""
    grid = clut.shape[0]
    if width == 2:
        table = np.round(clut * 65535).astype(">u2").tobytes()
    else:
        table = np.round(clut * 255).astype("u1").tobytes()
    clut_block = bytes([grid] * 3 + [0] * 13) + bytes([width, 0, 0, 0]) + table
    clut_block += b"\0" * (-len(clut_block) % 4)
    head = 32
    b_off = head if b_curves else 0
    m_off = head + len(b_curves) if matrix else 0
    mc_off = head + len(b_curves) + len(matrix) if m_curves else 0
    after = len(b_curves) + len(matrix) + len(m_curves)
    a_off = head + after if curves else 0
    c_off = head + after + len(curves)
    element = (
        b"mAB \0\0\0\0\x03\x03\0\0"
        + struct.pack(">5I", b_off, m_off, mc_off, c_off, a_off)
        + b_curves
        + matrix
        + m_curves
        + curves
        + clut_block
    )
    tag_at = 128 + 4 + 12
    header = bytearray(128)
    header[12:24] = b"linkRGB RGB "
    return (
        bytes(header)
        + struct.pack(">I", 1)
        + struct.pack(">4sII", b"A2B0", tag_at, len(element))
        + element
    )


def _identity_clut(grid: int) -> np.ndarray:
    axis = np.linspace(0, 1, grid)
    return np.stack(np.meshgrid(axis, axis, axis, indexing="ij"), axis=-1)


def test_colorlookup_reproduces_a_linear_table_exactly() -> None:
    clut = _identity_clut(3) * np.array([0.5, 1.0, 0.25])
    link = _parse_device_link(_device_link(clut))
    assert link is not None
    rng = np.random.default_rng(0)
    img = rng.random((6, 5, 3)).astype(np.float32)
    np.testing.assert_allclose(link(img), img * np.array([0.5, 1.0, 0.25]), atol=2e-5)


def test_colorlookup_reads_a_one_byte_table_and_a_gamma_curve() -> None:
    gamma = struct.pack(">4sIIH", b"curv", 0, 1, 2 * 256) + b"\0\0"
    link = _parse_device_link(
        _device_link(_identity_clut(2), curves=gamma * 3, width=1)
    )
    assert link is not None
    out = link(np.full((1, 1, 3), 0.5, dtype=np.float32))
    np.testing.assert_allclose(out, 0.25, atol=2e-3)


@pytest.mark.parametrize(
    "profile", [b"", bytes(200), _device_link(_identity_clut(2))[:150]]
)
def test_colorlookup_ignores_a_profile_it_cannot_read(profile: bytes) -> None:
    assert _parse_device_link(profile) is None


def test_colorlookup_without_a_profile_is_the_identity() -> None:
    psd = PSDImage.open(full_name("fill_adjustments.psd"))
    layer = next(x for x in psd.descendants() if isinstance(x, adjustments.ColorLookup))
    img = np.random.default_rng(1).random((4, 4, 4)).astype(np.float32)
    out = apply_colorlookup(img, ColorMode.RGB, layer)
    np.testing.assert_array_equal(out, img)


def test_colorlookup_reads_a_parametric_curve() -> None:
    gamma_two = struct.pack(">4sIHHi", b"para", 0, 0, 0, 2 * 65536)
    link = _parse_device_link(_device_link(_identity_clut(2), curves=gamma_two * 3))
    assert link is not None
    out = link(np.full((1, 1, 3), 0.5, dtype=np.float32))
    np.testing.assert_allclose(out, 0.25, atol=1e-4)


def test_colorlookup_interpolates_tetrahedrally_across_channels() -> None:
    clut = _identity_clut(2).copy()
    clut[..., 1] = clut[..., 0] * clut[..., 2]  # green is driven by red and blue
    link = _parse_device_link(_device_link(clut))
    assert link is not None
    out = link(np.array([[[0.5, 0.0, 0.25]]], dtype=np.float32))
    # Corners (0,0,0), (1,0,0), (1,0,1) weigh 0.5, 0.25 and 0.25.
    np.testing.assert_allclose(out[0, 0], [0.5, 0.25, 0.25], atol=2e-5)


@pytest.mark.parametrize("a", [0, 2 * 65536])
@pytest.mark.parametrize("function", [1, 2])
def test_colorlookup_survives_a_degenerate_parametric_curve(
    function: int, a: int
) -> None:
    values = [2 * 65536, a, 0, 0][: 3 if function == 1 else 4]
    curve = struct.pack(">4sIHH", b"para", 0, function, 0)
    curve += struct.pack(f">{len(values)}i", *values)
    link = _parse_device_link(_device_link(_identity_clut(2), curves=curve * 3))
    assert link is not None
    assert np.isfinite(link(np.full((1, 1, 3), 0.5, dtype=np.float32))).all()


def test_colorlookup_treats_nan_as_zero() -> None:
    link = _parse_device_link(_device_link(_identity_clut(2)))
    assert link is not None
    out = link(np.array([[[np.nan, 1.0, 0.0]]], dtype=np.float32))
    np.testing.assert_allclose(out[0, 0], [0.0, 1.0, 0.0], atol=2e-5)


@pytest.mark.parametrize(("offset", "value"), [(0, 0), (16, 4)])
def test_colorlookup_ignores_an_empty_grid_or_unknown_precision(
    offset: int, value: int
) -> None:
    profile = bytearray(_device_link(_identity_clut(2)))
    clut = 128 + 16 + 32
    profile[clut + offset] = value
    assert _parse_device_link(bytes(profile)) is None


def test_colorlookup_limits_a_curve_input_to_its_domain() -> None:
    gamma_two = struct.pack(">4sIHH", b"para", 0, 0, 0) + struct.pack(">i", 2 * 65536)
    # A matrix that subtracts 0.5, so the B curve sees negative values.
    matrix = struct.pack(">12i", 65536, 0, 0, 0, 65536, 0, 0, 0, 65536, *[-32768] * 3)
    link = _parse_device_link(
        _device_link(_identity_clut(2), matrix=matrix, b_curves=gamma_two * 3)
    )
    assert link is not None
    out = link(np.array([[[0.0, 0.5, 1.0]]], dtype=np.float32))
    np.testing.assert_allclose(out[0, 0], [0.0, 0.0, 0.25], atol=2e-5)


def test_colorlookup_rejects_a_profile_that_is_not_an_rgb_link() -> None:
    profile = bytearray(_device_link(_identity_clut(2)))
    profile[12:24] = b"prtrRGB Lab "
    assert _parse_device_link(bytes(profile)) is None


def test_colorlookup_rejects_a_tag_that_runs_past_its_extent() -> None:
    profile = bytearray(_device_link(_identity_clut(2)))
    tag_size = 128 + 4 + 8
    # Declare a size too short to hold the table the element points at.
    struct.pack_into(">I", profile, tag_size, 40)
    assert _parse_device_link(bytes(profile)) is None


def test_colorlookup_chunks_give_the_same_pixels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clut = _identity_clut(3) ** 2
    link = _parse_device_link(_device_link(clut))
    assert link is not None
    img = np.random.default_rng(2).random((7, 9, 3)).astype(np.float32)
    whole = link(img)
    monkeypatch.setattr("psd_tools.composite.adjustments._LINK_CHUNK", 5)
    np.testing.assert_array_equal(link(img), whole)


def test_a_lookup_profile_the_compositor_cannot_read_is_not_drawn() -> None:
    psd = PSDImage.open(full_name("adjustments/colorlookup_rgb.psd"))
    layer = next(x for x in psd.descendants() if isinstance(x, adjustments.ColorLookup))
    assert layer._drawable()
    layer._data[b"profile"].value = b"not a profile"
    assert not layer._drawable()


def test_colorlookup_keeps_an_extreme_parametric_curve_finite() -> None:
    values = struct.pack(">3i", 255 * 65536, 1000 * 65536, 0)
    curve = struct.pack(">4sIHH", b"para", 0, 1, 0) + values
    # 1000 ** 255 overflows; its zero off-diagonal matrix terms must not make NaN.
    identity = struct.pack(">12i", 65536, 0, 0, 0, 65536, 0, 0, 0, 65536, 0, 0, 0)
    link = _parse_device_link(
        _device_link(_identity_clut(2), matrix=identity, m_curves=curve * 3)
    )
    assert link is not None
    out = link(np.full((1, 1, 3), 1.0, dtype=np.float32))
    np.testing.assert_allclose(out[0, 0], 1.0)


def test_colorlookup_rejects_stages_that_share_a_block() -> None:
    profile = bytearray(_device_link(_identity_clut(2), curves=b"\0" * 0))
    element = 128 + 16
    # Point the A curves at the CLUT block the helper wrote.
    clut_off = struct.unpack_from(">I", profile, element + 12 + 12)[0]
    struct.pack_into(">I", profile, element + 12 + 16, clut_off)
    assert _parse_device_link(bytes(profile)) is None
