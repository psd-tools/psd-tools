import io
import logging
from collections.abc import Callable
from typing import Any, Literal

import numpy as np
import pytest

from psd_tools.api import adjustments
from psd_tools.api.layers import ADJUSTMENT_COLOR_MODES, AdjustmentLayer
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite.adjustments import (
    _legacy_brightnesscontrast_lut,
    apply_blackandwhite,
    apply_curves,
    apply_exposure,
    apply_huesaturation,
    apply_levels,
    apply_posterize,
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
