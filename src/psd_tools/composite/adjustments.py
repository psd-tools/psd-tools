"""Adjustment layer operations for the compositor."""

import functools
import logging
import struct
from collections.abc import Callable
from typing import Literal, TypeVar, cast

import numpy as np
from numpy.typing import NDArray

from psd_tools.api.adjustments import (
    BlackAndWhite,
    BrightnessContrast,
    ChannelMixer,
    ColorLookup,
    Curves,
    Exposure,
    HueSaturation,
    Invert,
    Levels,
    Posterize,
    SelectiveColor,
    Threshold,
)
from psd_tools.api.layers import Layer
from psd_tools.composite._compat import require_scipy
from psd_tools.composite.blend import (
    _lum,
    _set_lum,
    hsl2hsv,
    hsl2rgb,
    hsv2hsl,
    rgb2hsl,
)
from psd_tools.constants import ColorMode

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable)

# Float32 constants used throughout adjustments.
_0 = np.float32(0.0)
_HALF = np.float32(0.5)
_1 = np.float32(1.0)
_100 = np.float32(100.0)
_255 = np.float32(255.0)
_360 = np.float32(360.0)

# Small epsilon to prevent division by zero in adjustment calculations.
_FLOAT_EPSILON = np.float32(1e-9)

# Contrast cubic spline control points (Photoshop empirical values, 0–255 scale).
# Inner midpoints move ±_CONTRAST_INNER_DELTA per unit of contrast.
_CONTRAST_CONTROL_X = np.array([0.0, 63.0, 191.0, 255.0], dtype=np.float32) / _255
_CONTRAST_INNER_DELTA = np.float32(25.0 / 255.0)

# Level the legacy brightness and contrast line pivots on (0–255 scale).
# Only mean 127 with lab False is verified; neither property is read here.
_LEGACY_PIVOT = np.float32(127.0) / _255

# Brightness polynomial coefficients (reverse-engineered from Photoshop).
# See: https://www.desmos.com/calculator/4fg6glxzqj
_BRIGHTNESS_POLY_A = (
    np.float32(1.65),
    np.float32(-1.0),
    np.float32(1.96),
    np.float32(1.0),
    np.float32(1.0),
)
_BRIGHTNESS_POLY_R = (
    np.float32(0.35),
    np.float32(10.0),
    np.float32(0.4),
    np.float32(4.0),
    np.float32(1.25),
)

# ICC profile gamma approximations for the exposure adjustment.
# Dot Gray 20% (Photoshop default grayscale profile) ≈ 1.75.
# sRGB (simplified power-law approximation) ≈ 2.2.
_GRAY_COLOR_GAMMA = np.float32(1.75)
_SRGB_COLOR_GAMMA = np.float32(2.2)

# Gamma values lower and upper bounds.
_GAMMA_LOWER = np.float32(0.01)
_GAMMA_UPPER = np.float32(9.99)

# LUT of the f(x,y) function that blends two color range saturation vectors x, y to a new saturation vector.
# Uses empirical values tested using the regular grid (-100, -90, ... , 90, 100)^2.
# See: https://colab.research.google.com/drive/1CGU4kxaVgv01vAMdNKbdTlLAhhQeOEOy?usp=sharing
# fmt: off
_SATURATION_RANGE_INTERPOLATION_GRID = np.array([
    [100,100,100,100,100,100,100,100,100,100,100,100,100,100,100,100,100,100,100,100,100],
    [100, 94, 92, 91, 91, 90, 90, 90, 90, 90, 90, 89, 89, 89, 89, 89, 89, 89, 88, 88, 88],
    [100, 92, 89, 86, 84, 83, 82, 81, 81, 80, 80, 79, 79, 78, 78, 77, 77, 76, 76, 75, 74],
    [100, 91, 86, 82, 79, 77, 74, 73, 71, 70, 70, 68, 67, 66, 65, 64, 62, 61, 59, 58, 56],
    [100, 91, 84, 79, 75, 71, 68, 65, 63, 61, 60, 58, 56, 54, 52, 49, 47, 44, 41, 36, 32],
    [100, 90, 83, 77, 71, 66, 62, 59, 55, 52, 50, 47, 44, 41, 37, 33, 28, 22, 17,  9, -1],
    [100, 90, 82, 74, 68, 62, 57, 52, 47, 43, 40, 36, 31, 26, 21, 13,  5, -5,-15,-25,-35],
    [100, 90, 81, 73, 65, 59, 52, 46, 39, 35, 30, 24, 19, 11,  2, -8,-18,-28,-38,-48,-58],
    [100, 90, 81, 71, 63, 55, 47, 39, 33, 26, 20, 13,  4, -6,-16,-26,-36,-46,-56,-66,-76],
    [100, 90, 80, 70, 61, 52, 43, 35, 26, 17, 10,  1, -9,-19,-29,-39,-49,-59,-69,-79,-89],
    [100, 90, 80, 70, 60, 50, 40, 30, 20, 10,  0,-10,-20,-30,-40,-49,-60,-70,-80,-90,-100],
    [100, 89, 79, 68, 58, 47, 36, 24, 13,  1,-10,-19,-30,-40,-50,-60,-70,-79,-89,-99,-100],
    [100, 89, 79, 67, 56, 44, 31, 19,  4, -9,-20,-30,-40,-50,-60,-70,-79,-90,-99,-100,-100],
    [100, 89, 78, 66, 54, 41, 26, 11, -6,-19,-30,-40,-50,-59,-70,-79,-89,-99,-100,-100,-100],
    [100, 89, 78, 65, 52, 37, 21,  2,-16,-29,-40,-50,-60,-70,-79,-90,-99,-100,-100,-100,-100],
    [100, 89, 77, 64, 49, 33, 13, -8,-26,-39,-49,-60,-70,-79,-90,-99,-100,-100,-100,-100,-100],
    [100, 89, 77, 62, 47, 28,  5,-18,-36,-49,-60,-70,-79,-89,-99,-100,-100,-100,-100,-100,-100],
    [100, 89, 76, 61, 44, 22, -5,-28,-46,-59,-70,-79,-90,-99,-100,-100,-100,-100,-100,-100,-100],
    [100, 88, 76, 59, 41, 17,-15,-38,-56,-69,-80,-89,-99,-100,-100,-100,-100,-100,-100,-100,-100],
    [100, 88, 75, 58, 36,  9,-25,-48,-66,-79,-90,-99,-100,-100,-100,-100,-100,-100,-100,-100,-100],
    [100, 88, 74, 56, 32, -1,-35,-58,-76,-89,-100,-100,-100,-100,-100,-100,-100,-100,-100,-100,-100],
], dtype=np.float32)[::-1,::-1] / _100
# fmt: on

# Offset used by threshold adjustments to compensate values on 16 bits.
_THRESHOLD_OFFSET = 1 / _255


def _preserve_alpha(func: F) -> F:
    """
    Decorator to apply adjustments only on color channels, leaving the alpha channel intact.

    If `n_channels == color_channels + 1`, the last channel is assumed to be alpha.
    If `n_channels == color_channels`, it is assumed no alpha channel exists.
    In any other case, a value error is raised.

    Raises:
        ValueError: If the number of channels of the image doesn't align with the colormode attribute.
    """

    @functools.wraps(func)
    def wrapper(img: np.ndarray, colormode: ColorMode, *args, **kwargs):
        color_channels = ColorMode.channels(colormode)
        n_channels = img.shape[2]

        if not (n_channels == color_channels or n_channels == color_channels + 1):
            raise ValueError("Channel count does not match colormode.")

        if n_channels > color_channels:
            color = img[..., :color_channels]
            alpha = img[..., color_channels:]

            out = func(color, colormode, *args, **kwargs)
            if out.shape[2] != color_channels:
                raise ValueError(
                    f"Adjustment function returned {out.shape[2]} channels, "
                    f"expected {color_channels}."
                )
            return np.concatenate([out, alpha], axis=2)

        return func(img, colormode, *args, **kwargs)

    return wrapper  # type: ignore[return-value]


def _get_lut_size(layer: Layer) -> int:
    bits = layer._psd.depth
    lut_size = min(2**bits, 65536)
    logger.debug("Lut size: %s", lut_size)
    return lut_size


@functools.lru_cache(maxsize=2)
def _lut_domain(lut_size: int) -> NDArray[np.float32]:
    """
    Return the normalized domain [0, 1] used for LUT interpolation.

    Gives `lut_size` evenly spaced samples. Cached per size.
    """
    return np.linspace(_0, _1, lut_size, dtype=np.float32)


def _apply_luts(
    luts: dict[int, NDArray[np.float32]], img: np.ndarray, colormode: ColorMode
) -> NDArray[np.float32]:
    if img.ndim != 3:
        raise ValueError(f"Expected 3D array (H, W, C), got ndim={img.ndim}.")
    out = img.astype(np.float32, copy=True)
    n_channels = ColorMode.channels(colormode)
    channels = range(1, n_channels + 1)

    # individual adjustments get applied independently of each other, then the master lut its applied if exists
    for channel_id in channels:
        if channel_id in luts:
            lut = luts[channel_id]
            out[:, :, channel_id - 1] = _apply_lut(img[:, :, channel_id - 1], lut)

    if colormode != ColorMode.GRAYSCALE and 0 in luts:
        out = _apply_lut(out, luts[0])

    return out


def _apply_lut(values: np.ndarray, lut: np.ndarray) -> NDArray[np.float32]:
    lut_size = int(lut.shape[0])

    if lut_size <= 2**16:
        depth = lut_size - 1
        values = np.floor(values * depth) / depth

    xp = _lut_domain(lut_size)
    return np.interp(values, xp, lut).astype(np.float32, copy=False)


def _get_luminance(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
) -> np.ndarray:
    if colormode == ColorMode.RGB:
        return _lum(img)
    elif colormode == ColorMode.GRAYSCALE:
        return img[..., 0:1]
    else:  # CMYK requires accurate luminance conversion
        return img


@require_scipy
@_preserve_alpha
def apply_brightnesscontrast(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: BrightnessContrast,
) -> np.ndarray:
    """
    Apply a brightness & contrast adjustment to an image.

    Requires scipy for cubic spline interpolation.
    """
    from scipy import interpolate  # type: ignore[import-untyped]  # noqa: PLC0415

    use_legacy: bool = layer.use_legacy
    b: np.float32 = layer.brightness / np.float32(150.0)
    c: np.float32 = layer.contrast / _100

    lut_size = _get_lut_size(layer)
    t = _lut_domain(lut_size)
    channel_id = 1 if colormode == ColorMode.GRAYSCALE else 0

    if use_legacy:
        lut = _legacy_brightnesscontrast_lut(layer.brightness, layer.contrast, t)
        return _apply_luts({channel_id: lut}, img, colormode)

    # contrast
    x = _CONTRAST_CONTROL_X
    y = np.array(
        [_0, x[1] - c * _CONTRAST_INNER_DELTA, x[2] + c * _CONTRAST_INNER_DELTA, _1],
        dtype=np.float32,
    )
    contrast_spline = interpolate.CubicSpline(x, y, bc_type="natural")(t).astype(
        np.float32, copy=False
    )

    # brightness
    brightness_spline = _get_brightness_spline(brightness_value=b, t=t)

    # a parametric transformation rotates the brightness spline function 45° degrees
    x_rotated = t - brightness_spline
    y_rotated = contrast_spline + brightness_spline

    lut = np.interp(t, x_rotated, y_rotated)
    lut = lut.astype(np.float32, copy=False).clip(_0, _1)

    return _apply_luts({channel_id: lut}, img, colormode)


def _legacy_brightnesscontrast_lut(
    brightness: int, contrast: int, t: NDArray[np.float32]
) -> NDArray[np.float32]:
    """
    Return Photoshop's legacy brightness and contrast, a line through mid-gray.

    Brightness shifts by that many of 255 levels. A positive contrast then
    steepens the line by ``100 / (100 - contrast)``, so 100 is a threshold; a
    negative contrast flattens it by ``(100 + contrast) / 100`` before the shift.
    """
    shift = np.float32(brightness) / _255
    if contrast > 0:
        slope = _100 / max(_100 - np.float32(contrast), _FLOAT_EPSILON)
        lut = (t + shift - _LEGACY_PIVOT) * slope + _LEGACY_PIVOT
    else:
        slope = (_100 + np.float32(contrast)) / _100
        lut = (t - _LEGACY_PIVOT) * slope + _LEGACY_PIVOT + shift
    return lut.clip(_0, _1).astype(np.float32, copy=False)


# TODO: improve brightness function accuracy
# the non-legacy adjustment was determined using reverse engineering and tuning parameters, it can be improved
# check brightness curve: https://www.desmos.com/calculator/4fg6glxzqj
def _get_brightness_spline(
    brightness_value: np.float32, t: NDArray[np.float32]
) -> NDArray[np.float32]:
    a1, a2, a3, a4, a5 = _BRIGHTNESS_POLY_A
    r1, r2, r3, r4, r5 = _BRIGHTNESS_POLY_R

    b_abs = cast(np.float32, np.abs(brightness_value))

    h = _HALF * (
        b_abs
        * (_brightnesscontrast_pol(a1, t, r1) + _brightnesscontrast_pol(a2, t, r2))
        + (_1 - b_abs)
        * (_brightnesscontrast_pol(a3, t, r3) + _brightnesscontrast_pol(a4, t, r4))
        + _brightnesscontrast_pol(a5, t, r5)
    ).astype(np.float32, copy=False)

    return cast(
        NDArray[np.float32],
        brightness_value * t * (_1 - t) * h,
    )


def _brightnesscontrast_pol(
    a: np.float32, x: NDArray[np.float32], r: np.float32
) -> NDArray[np.float32]:
    return np.float32(a) * np.power(x, r, dtype=np.float32)


@_preserve_alpha
def apply_levels(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: Levels,
) -> np.ndarray:
    """Apply a levels adjustment to an image."""
    levels_data = layer._data
    if not levels_data:
        return img

    lut_size = _get_lut_size(layer)
    t = _lut_domain(lut_size)

    luts: dict[int, NDArray[np.float32]] = {}

    for channel_id, channel_data in enumerate(levels_data):
        in_black = np.float32(channel_data.input_floor) / _255
        in_white = np.float32(channel_data.input_ceiling) / _255
        gamma = min(
            max(_GAMMA_LOWER, np.float32(channel_data.gamma / _100)), _GAMMA_UPPER
        )  # photoshop clamps gamma values into [0.01, 9.99]
        out_black = np.float32(channel_data.output_floor) / _255
        out_white = np.float32(channel_data.output_ceiling) / _255

        # input adjustments
        scale = (
            (in_white - in_black) if abs(in_white - in_black) > _FLOAT_EPSILON else _1
        )
        out = (t - in_black) / scale
        np.clip(out, _0, _1, out=out)

        # gamma midtone adjustment
        out = np.power(out, _1 / gamma, dtype=np.float32)
        np.clip(out, _0, _1, out=out)

        # output adjustments
        lut = out * (out_white - out_black) + out_black
        luts[channel_id] = lut.clip(_0, _1)

    return _apply_luts(luts, img, colormode)


@require_scipy
@_preserve_alpha
def apply_curves(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: Curves,
) -> np.ndarray:
    """
    Apply a curves adjustment to an image.

    Requires scipy for cubic spline interpolation.
    """
    from scipy import interpolate  # type: ignore[import-untyped]  # noqa: PLC0415

    info_dict = layer.points
    if info_dict is None:
        return img

    lut_size = _get_lut_size(layer)
    t = _lut_domain(lut_size)

    luts: dict[int, NDArray[np.float32]] = {}

    for channel_id, points in info_dict.items():
        if len(points) < 2:
            continue

        x = np.array([p[0] for p in points], dtype=np.float32) / _255
        y = np.array([p[1] for p in points], dtype=np.float32) / _255

        cs = interpolate.CubicSpline(x, y, bc_type="natural")

        x_min, x_max = x[0], x[-1]
        t_clamped = np.clip(t, x_min, x_max)

        lut = cs(t_clamped).astype(np.float32, copy=False).clip(_0, _1)
        luts[channel_id] = lut

    return _apply_luts(luts, img, colormode)


@_preserve_alpha
def apply_exposure(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: Exposure,
) -> np.ndarray:
    """Apply an exposure adjustment to an image."""
    if colormode == ColorMode.CMYK:
        logger.debug("Exposure doesn't support CMYK in Photoshop.")
        return img

    if layer.exposure is None or layer.exposure_offset is None or layer.gamma is None:
        return img

    exposure = np.float32(layer.exposure)
    offset = np.float32(layer.exposure_offset)
    gamma = min(
        max(_GAMMA_LOWER, np.float32(layer.gamma)), _GAMMA_UPPER
    )  # photoshop clamps gamma values into [0.01, 9.99]

    lut_size = _get_lut_size(layer)
    values = _lut_domain(lut_size)

    # color_gamma approximates the TRC of the ICC profile used.
    # Defaults to 2.2 for sRGB (RGB) and 1.75 for Dot Gray 20% (grayscale).
    # TODO: generalize for all ICC profiles.
    color_gamma = (
        _GRAY_COLOR_GAMMA if colormode == ColorMode.GRAYSCALE else _SRGB_COLOR_GAMMA
    )

    lut = cast(
        NDArray[np.float32], np.power(values, color_gamma, dtype=np.float32)
    )  # image is converted to linear color space first

    # exposure operates in linear space
    lut *= np.float32(np.exp2(exposure))
    lut = (lut + offset).clip(_0, _1)
    lut **= _1 / gamma

    # convert back to original space using inverse TRC approximation
    lut **= (_1 / color_gamma).clip(_0, _1)

    channel_id = 1 if colormode == ColorMode.GRAYSCALE else 0

    return _apply_luts({channel_id: lut}, img, colormode)


@require_scipy
@_preserve_alpha
def apply_huesaturation(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: HueSaturation,
) -> np.ndarray:
    """Apply a hue/saturation adjustment to an image."""
    if colormode == ColorMode.GRAYSCALE:
        logger.debug("Hue/Saturation doesn't support grayscale in Photoshop.")
        return img

    # CMYK requires accurate luminance conversion
    if colormode == ColorMode.CMYK:
        logger.info("Hue/Saturation isn't currently supported for CMYK.")
        return img

    data = layer._data
    if data is None:
        return img
    items, colorization, master = data.items, data.colorization, data.master

    if data.enable:
        hsl_colorize_tuple = _normalize_hsl(colorization)
        return (
            _huesaturation_colorize(img, hsl_colorize_tuple)
            if hsl_colorize_tuple != (_0, _0, _0)
            else img
        )

    color_ranges = [
        (hue_range, _normalize_hsl(hsl_tuple))
        for hue_range, hsl_tuple in items
        if hsl_tuple != (_0, _0, _0)
    ]
    hsl_master_tuple = _normalize_hsl(master)
    return (
        _huesaturation(img, color_ranges, hsl_master_tuple)
        if color_ranges or hsl_master_tuple != (_0, _0, _0)
        else img
    )


def _normalize_hsl(
    color: tuple[int, int, int],
) -> tuple[np.float32, np.float32, np.float32]:
    hue, saturation, lightness = color
    return hue / _360, saturation / _100, lightness / _100


def _huesaturation_colorize(
    img: np.ndarray, hsl_colorize_tuple: tuple[np.float32, np.float32, np.float32]
) -> np.ndarray:
    hue, saturation, lightness = hsl_colorize_tuple
    hue = hue % _1

    hsl = rgb2hsl(img)

    hsl[..., 0:1] = hue
    hsl[..., 1:2] = saturation
    hsl[..., 2:3] = _apply_lightness(hsl[..., 2:3], lightness)

    return hsl2rgb(hsl)


def _huesaturation(
    img: np.ndarray,
    color_ranges: list[
        tuple[tuple[int, int, int, int], tuple[np.float32, np.float32, np.float32]]
    ],
    master_tuple: tuple[np.float32, np.float32, np.float32],
) -> np.ndarray:
    # master lightness is applied before converting to hsl
    master_hue, master_saturation, master_lightness = master_tuple
    img = _apply_lightness(img, master_lightness)

    hsl = rgb2hsl(img)
    colorrange_hue, colorrange_saturation, colorrange_lightness = (
        _get_colorrange_hsl_values(hsl, color_ranges)
    )

    # color range lightness is applied in HSV space
    hsl = hsl2hsv(hsl)
    saturation_channel, value_channel = hsl[..., 1:2], hsl[..., 2:3]

    hsl[..., 2:3] = np.where(
        colorrange_lightness >= 0,
        value_channel,
        value_channel * (_1 + colorrange_lightness * saturation_channel),
    ).clip(_0, _1)
    hsl[..., 1:2] = _correct_saturation(colorrange_lightness, saturation_channel)

    # hue and saturation are applied in HSL space
    # master and color range hues are applied simultaneously
    # master saturation is applied first, then color range saturation follows
    hsl = hsv2hsl(hsl)
    hsl[..., 0:1] = (hsl[..., 0:1] + colorrange_hue + master_hue) % _1
    hsl[..., 1:2] = _apply_saturation(
        _apply_saturation(hsl[..., 1:2], master_saturation), colorrange_saturation
    )

    return hsl2rgb(hsl).astype(np.float32, copy=False)


def _apply_lightness(img: np.ndarray, lightness: np.float32) -> np.ndarray:
    if lightness > 0:
        return (img * (_1 - lightness) + lightness).clip(_0, _1)
    if lightness < 0:
        return (img * (_1 + lightness)).clip(_0, _1)
    return img


# TODO: improve saturation algorithm accuracy when saturation nears 1.0
def _apply_saturation(
    img: np.ndarray, saturation: np.float32 | NDArray[np.float32]
) -> NDArray[np.float32]:
    out = np.where(
        saturation > 0,
        img / (_1 - saturation + np.float32(1e-2)),
        img * (_1 + saturation),
    )
    np.clip(out, _0, _1, out=out)
    return out


def _correct_saturation(
    colorrange_lightness: np.ndarray, saturation_channel: np.ndarray
) -> NDArray[np.float32]:
    """Correct saturation values when colorrange lightness is applied to the hsl image."""
    div = _1 / (saturation_channel + np.float32(1e-3))
    out = np.where(
        colorrange_lightness >= 0,
        saturation_channel * (_1 - colorrange_lightness),
        _1 + (div - _1) / (np.abs(colorrange_lightness) - div + np.float32(1e-3)),
    )
    np.clip(out, _0, _1, out=out)
    return out


# TODO: find exact mapping to avoid interpolation
@functools.lru_cache(maxsize=1)
def _get_huesaturation_interpolator():
    from scipy.interpolate import (  # type: ignore[import-untyped]  # noqa: PLC0415
        RegularGridInterpolator,
    )

    axis = np.linspace(-_1, _1, 21, dtype=np.float32)
    return RegularGridInterpolator(
        (axis, axis),
        _SATURATION_RANGE_INTERPOLATION_GRID,
        method="linear",
    )


def _get_colorrange_hsl_values(
    hsl_img: np.ndarray,
    color_ranges: list[
        tuple[tuple[int, int, int, int], tuple[np.float32, np.float32, np.float32]]
    ],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute per-pixel hue, saturation, and lightness values derived from color ranges."""
    base_hue = hsl_img[..., 0:1]

    colorrange_hue = np.zeros_like(base_hue)
    colorrange_saturation = np.zeros_like(base_hue)
    colorrange_lightness = np.zeros_like(base_hue)

    interpolator = _get_huesaturation_interpolator()
    points = np.empty((*colorrange_saturation.shape, 2), dtype=np.float32)

    # construction of the hue, saturation and lightness color range vectors depends on loop order
    for color_range_tuple, (hue, saturation, lightness) in color_ranges:
        range_mask = _get_huesaturation_range_mask(base_hue, color_range_tuple)

        colorrange_hue += hue * range_mask
        colorrange_lightness += lightness * range_mask
        np.clip(colorrange_lightness, -_1, _1, out=colorrange_lightness)

        saturation_contribution = saturation * (
            (
                _1
                - np.power(
                    _1 - range_mask,
                    np.float32(1.5)
                    / (_1 - saturation ** np.float32(4.0) + np.float32(5e-2)),
                    dtype=np.float32,
                )
            )
            if saturation > 0
            else range_mask
        )
        # saturation values get mapped using a 3D surface
        points[..., 0] = colorrange_saturation
        points[..., 1] = saturation_contribution
        colorrange_saturation = interpolator(points.clip(-_1, _1)).astype(
            np.float32, copy=False
        )

    return colorrange_hue, colorrange_saturation, colorrange_lightness


def _get_huesaturation_range_mask(
    hue: np.ndarray, color_range: tuple[int, int, int, int]
) -> NDArray[np.float32]:
    """
    Compute a trapezoidal hue mask for a Hue/Saturation adjustment.

    The range is defined by four hue control points (in degrees):
    BL (bottom-left), TL (top-left), TR (top-right), BR (bottom-right).

    The resulting mask:
    - is 0.0 outside [BL, BR]
    - rises linearly from 0.0->1.0 in [BL, TL]
    - is flat (1.0) in [TL, TR]
    - falls linearly from 1.0->0.0 in [TR, BR]
    """
    BL, TL, TR, BR = cast(
        tuple[np.float32, np.float32, np.float32, np.float32],
        np.array(color_range, dtype=np.float32) / _360,
    )

    # hue is treated circularly (mod 360)
    centered_hue = (hue - BL) % _1
    left_supp = (TL - BL) % _1
    center_supp = (TR - BL) % _1
    right_supp = (BR - BL) % _1

    # values are 0.0 outside the trapezoid support
    mask = np.zeros_like(centered_hue)

    center = (centered_hue >= left_supp) & (centered_hue <= center_supp)
    mask[center] = _1

    left = (centered_hue >= _0) & (centered_hue < left_supp)
    mask[left] = np.divide(
        centered_hue[left],
        left_supp,
        out=np.zeros_like(centered_hue[left]),
        where=left_supp > _FLOAT_EPSILON,
    )

    right = (centered_hue > center_supp) & (centered_hue <= right_supp)
    mask[right] = np.divide(
        right_supp - centered_hue[right],
        right_supp - center_supp,
        out=np.zeros_like(centered_hue[right]),
        where=(right_supp - center_supp) > _FLOAT_EPSILON,
    )

    return mask.astype(np.float32, copy=False)


@_preserve_alpha
def apply_invert(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: Invert,
) -> np.ndarray:
    """Apply an invert adjustment to an image."""
    return _1 - img


@_preserve_alpha
def apply_blackandwhite(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: BlackAndWhite,
) -> np.ndarray:
    """Apply a black and white adjustment to an image."""
    if colormode != ColorMode.RGB:
        return img

    # Slider order follows the hue circle: red, yellow, green, cyan, blue, magenta.
    sliders = (
        np.array(
            [
                layer.red,
                layer.yellow,
                layer.green,
                layer.cyan,
                layer.blue,
                layer.magenta,
            ],
            dtype=np.float32,
        )
        / _100
    )

    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    top = np.max(img, axis=2)
    bottom = np.min(img, axis=2)
    span = top - bottom
    safe = np.where(span > 0, span, _1)

    # Position on the hue circle in sextants, 0 at red and 1 at yellow.
    hue = np.where(
        top == r,
        ((g - b) / safe) % 6,
        np.where(top == g, (b - r) / safe + 2, (r - g) / safe + 4),
    )
    sextant = np.floor(hue)
    fraction = (hue - sextant).astype(np.float32)
    index = sextant.astype(np.intp) % 6
    weight = sliders[index] * (_1 - fraction) + sliders[(index + 1) % 6] * fraction

    # Weights are not limited to the dialog range; only the result is.
    grey = np.clip(bottom + span * weight, _0, _1)[..., np.newaxis]

    if layer.use_tint:
        tint = layer.tint_color
        if tint is not None:
            color = np.array(
                [tint.get(key, 0.0) for key in (b"Rd  ", b"Grn ", b"Bl  ")],
                dtype=np.float32,
            )
            return _set_lum((color / _255).reshape(1, 1, 3), grey)

    return np.repeat(grey, 3, axis=2)


@_preserve_alpha
def apply_channelmixer(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: ChannelMixer,
) -> np.ndarray:
    """Apply a channel mixer adjustment to an image."""
    if colormode not in (ColorMode.CMYK, ColorMode.RGB):
        return img

    channels = ColorMode.channels(colormode)
    coefficients = layer.coefficients
    rows = 1 if layer.monochrome else channels
    if coefficients is None or len(coefficients) < rows:
        return img

    matrix = np.array(coefficients[:rows], dtype=np.float32) / _100
    # Photoshop mixes amounts of ink, which CMYK images store inverted.
    source = _1 - img if colormode == ColorMode.CMYK else img
    out = np.clip(source @ matrix[:, :channels].T + matrix[:, -1], _0, _1)

    if colormode == ColorMode.RGB:
        return np.repeat(out, 3, axis=2) if layer.monochrome else out
    if layer.monochrome:
        # The grey goes to black ink alone.
        out = np.concatenate([np.zeros_like(img[..., :3]), out], axis=2)
    return _1 - out


@_preserve_alpha
def apply_selectivecolor(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: SelectiveColor,
) -> np.ndarray:
    """Apply a selective color adjustment to an image."""
    if colormode not in (ColorMode.CMYK, ColorMode.RGB):
        return img

    corrections = layer.corrections
    if not corrections or not any(any(v) for v in corrections.values()):
        return img

    # CMYK images store ink inverted; K darkens all three colors when picking ranges.
    rgb = img[..., :3] * img[..., 3:] if colormode == ColorMode.CMYK else img
    weights = _selective_color_weights(rgb)
    ink = _1 - img
    change = np.zeros_like(img)
    for name, values in corrections.items():
        if not any(values):
            continue
        amount = np.array(values, dtype=np.float32) / _100
        if colormode == ColorMode.RGB:
            # Black goes on top of each of cyan, magenta and yellow.
            amount = amount[:3] + amount[3] * (_1 + amount[:3])
        # Relative scales the ink already there, absolute adds to it.
        delta = amount * ink if layer.method == 0 else amount
        # Each range is limited on its own, before its weight.
        change += np.clip(delta, -ink, _1 - ink) * weights[name]

    return _1 - np.clip(ink + change, _0, _1)


def _selective_color_weights(rgb: np.ndarray) -> dict[str, np.ndarray]:
    """How strongly each pixel belongs to each selective color range."""
    r, g, b = rgb[..., 0:1], rgb[..., 1:2], rgb[..., 2:3]
    low, mid, high = np.split(np.sort(rgb, axis=2), 3, axis=2)
    primary, secondary = high - mid, mid - low
    return {
        "reds": np.where(r == high, primary, _0),
        "yellows": np.where(b == low, secondary, _0),
        "greens": np.where(g == high, primary, _0),
        "cyans": np.where(r == low, secondary, _0),
        "blues": np.where(b == high, primary, _0),
        "magentas": np.where(g == low, secondary, _0),
        "whites": np.maximum(low * 2 - _1, _0),
        "neutrals": _1 - (np.abs(high - _HALF) + np.abs(low - _HALF)),
        "blacks": np.maximum(_1 - high * 2, _0),
    }


@_preserve_alpha
def apply_posterize(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: Posterize,
) -> np.ndarray:
    """Apply a posterize adjustment to an image."""
    if layer.posterize is None:
        return img

    lut_size = _get_lut_size(layer)
    # layer.posterize is a 1–255 integer from the PSD spec. The [2, 255] clamp is
    # intentional: PS minimum is 2. This range is correct for both 8-bit and 16-bit
    # because correction_factor below compensates for bit depth — the level count
    # itself does not change with bit depth. Do not widen the upper bound.
    levels = max(2, min(layer.posterize, 255))
    correction_factor = (
        (lut_size - _1) / lut_size
    )  # including this factor makes the output more accurate, on 8 bits and 16 bits

    out = np.floor(correction_factor * img * levels) / (levels - _1)
    return out


@_preserve_alpha
def apply_threshold(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: Threshold,
) -> np.ndarray:
    """Apply a threshold adjustment to an image."""
    # CMYK requires accurate luminance conversion
    if colormode == ColorMode.CMYK:
        logger.info("Threshold isn't currently supported for CMYK.")
        return img

    if layer.threshold is None:
        return img

    lut_size = _get_lut_size(layer)

    correction_factor = (lut_size - _1) / lut_size
    bit_factor = (lut_size - 1) / _255  # constant used to compensate values on 16 bits
    threshold = (layer.threshold - _THRESHOLD_OFFSET) * correction_factor * bit_factor

    luminance = np.round(_get_luminance(img, colormode) * (lut_size - 1))
    filtered = (luminance > threshold).astype(np.float32, copy=False)

    if colormode == ColorMode.RGB:
        out = np.repeat(filtered, 3, axis=2)
        return out

    return filtered


# --- Color lookup -----------------------------------------------------------

_ICC_HEADER = 128
_MAB = b"mAB "
_LINK_CHUNK = 1 << 18  # pixels per interpolation pass, to bound temporaries


def _sampled_curve(table: np.ndarray) -> Callable[[np.ndarray], np.ndarray]:
    """A ``curv`` element: identity when empty, a gamma when one entry, else a table."""
    if len(table) == 0:
        return lambda x: x
    if len(table) == 1:
        gamma = np.float32(table[0] * 65535.0 / 256.0)
        return lambda x: np.power(x, gamma)
    grid = np.linspace(0.0, 1.0, len(table), dtype=np.float32)
    return lambda x: np.interp(x, grid, table).astype(np.float32)


def _parametric_curve(
    function: int, values: tuple[float, ...]
) -> Callable[[np.ndarray], np.ndarray]:
    """A ``para`` element of function type 0 to 4."""
    g, a, b, c, d, e, f = (
        np.float64(v) for v in (*values, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)[:7]
    )

    def curve(x: np.ndarray) -> np.ndarray:
        x = x.astype(np.float64)
        with np.errstate(all="ignore"):
            if function == 0:
                y = np.power(x, g)
            elif function == 1:
                y = np.where(x >= -b / a, np.power(a * x + b, g), 0.0)
            elif function == 2:
                y = np.where(x >= -b / a, np.power(a * x + b, g) + c, c)
            elif function == 3:
                y = np.where(x >= d, np.power(a * x + b, g), c * x)
            else:
                y = np.where(x >= d, np.power(a * x + b, g) + e, c * x + f)
        # Curves map [0, 1] to [0, 1]; keep an extreme parameter from reaching inf.
        y = np.nan_to_num(y, nan=0.0, posinf=1.0, neginf=0.0)
        return np.clip(y, 0.0, 1.0).astype(np.float32)

    return curve


def _icc_curve(data: bytes | memoryview, offset: int) -> tuple[Callable, int]:
    """Parse a ``curv`` or ``para`` element; return its function and padded size."""
    kind = data[offset : offset + 4]
    if kind == b"curv":
        (count,) = struct.unpack_from(">I", data, offset + 8)
        table = np.frombuffer(data, ">u2", count, offset + 12).astype(np.float32)
        return _sampled_curve(table / np.float32(65535.0)), (12 + 2 * count + 3) & ~3
    if kind == b"para":
        (function,) = struct.unpack_from(">H", data, offset + 8)
        count = (1, 3, 4, 5, 7)[function]
        raw = struct.unpack_from(f">{count}i", data, offset + 12)
        values = tuple(v / 65536.0 for v in raw)
        return _parametric_curve(function, values), 12 + 4 * count
    raise ValueError(f"unsupported curve {kind!r}")


def _icc_curves(
    data: bytes | memoryview, offset: int, count: int = 3
) -> list[Callable]:
    curves = []
    for _ in range(count):
        fn, size = _icc_curve(data, offset)
        curves.append(fn)
        offset += size
    return curves


def _parse_device_link(raw: bytes) -> Callable[[np.ndarray], np.ndarray] | None:
    """Build the RGB to RGB function of a profile's ``A2B0`` lutAToB element.

    Returns `None` for a profile this renderer cannot evaluate.
    """
    if raw[12:24] != b"linkRGB RGB ":
        return None
    profile = memoryview(raw)
    try:
        (count,) = struct.unpack_from(">I", profile, _ICC_HEADER)
        for i in range(count):
            sig, off, size = struct.unpack_from(
                ">4sII", profile, _ICC_HEADER + 4 + 12 * i
            )
            if sig == b"A2B0":
                break
        else:
            return None
        if off + size > len(profile):
            return None
        profile, off = profile[off : off + size], 0
        if profile[off : off + 4] != _MAB or profile[off + 8 : off + 10] != b"\x03\x03":
            return None
        off_b, off_matrix, off_m, off_clut, off_a = struct.unpack_from(
            ">5I", profile, off + 12
        )
        stages = [o for o in (off_b, off_matrix, off_m, off_clut, off_a) if o]
        if len(set(stages)) != len(stages):
            return None  # overlapping stages would decode one block several times
        curves_a = _icc_curves(profile, off + off_a) if off_a else None
        curves_m = _icc_curves(profile, off + off_m) if off_m else None
        curves_b = _icc_curves(profile, off + off_b) if off_b else None
        matrix = None
        if off_matrix:
            values = np.array(
                struct.unpack_from(">12i", profile, off + off_matrix), np.float32
            )
            matrix = (values / 65536.0).reshape(4, 3)
        clut = None
        if off_clut:
            base = off + off_clut
            grid = tuple(profile[base : base + 3])
            width = profile[base + 16]
            if min(grid) < 1 or width not in (1, 2):
                return None
            size = int(np.prod(grid)) * 3
            dtype, scale = (">u2", 65535.0) if width == 2 else ("u1", 255.0)
            table = np.frombuffer(profile, dtype, size, base + 20)
            clut = (table.astype(np.float32) / np.float32(scale)).reshape(*grid, 3)
    except (struct.error, ValueError, IndexError):
        return None

    def curve(x: np.ndarray, curves: list[Callable]) -> np.ndarray:
        # A curve is defined on [0, 1]; a matrix can leave it.
        x = np.clip(x, _0, _1)
        return np.stack([f(x[..., i]) for i, f in enumerate(curves)], axis=-1)

    def apply_chunk(x: np.ndarray) -> np.ndarray:
        x = np.nan_to_num(x)
        if curves_a:
            x = curve(x, curves_a)
        if clut is not None:
            x = _tetrahedral(clut, x)
        if curves_m:
            x = curve(x, curves_m)
        if matrix is not None:
            x = x @ matrix[:3].T + matrix[3]
        if curves_b:
            x = curve(x, curves_b)
        return np.clip(np.nan_to_num(x), _0, _1).astype(np.float32, copy=False)

    def apply(img: np.ndarray) -> np.ndarray:
        flat = img.reshape(-1, 3)
        out = np.empty(flat.shape, dtype=np.float32)
        for start in range(0, len(flat), _LINK_CHUNK):
            out[start : start + _LINK_CHUNK] = apply_chunk(
                flat[start : start + _LINK_CHUNK]
            )
        return out.reshape(img.shape)

    return apply


def _tetrahedral(clut: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Interpolate *x* (last axis of 3 values in [0, 1]) in a 3D table."""
    top = np.array(clut.shape[:3], dtype=np.float32) - _1
    pos = np.clip(x, _0, _1) * top
    base = np.minimum(np.floor(pos), np.maximum(top - _1, _0)).astype(np.intp)
    frac = pos - base.astype(np.float32)
    order = np.argsort(-frac, axis=-1)
    ranked = np.take_along_axis(frac, order, axis=-1)
    last = np.array(clut.shape[:3]) - 1

    def vertex(offset: np.ndarray) -> np.ndarray:
        corner = np.minimum(base + offset, last)
        return clut[corner[..., 0], corner[..., 1], corner[..., 2]]

    offset = np.zeros_like(base)
    out = (_1 - ranked[..., :1]) * vertex(offset)
    for step in range(3):
        np.put_along_axis(offset, order[..., step : step + 1], 1, axis=-1)
        following = ranked[..., step + 1 : step + 2] if step < 2 else _0
        out += (ranked[..., step : step + 1] - following) * vertex(offset)
    return out


@_preserve_alpha
def apply_colorlookup(
    img: np.ndarray,
    colormode: Literal[ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB],
    layer: ColorLookup,
) -> np.ndarray:
    """Apply a color lookup adjustment to an image.

    Photoshop renders from the device-link profile stored with the layer; a layer
    without one is the identity.
    """
    raw = layer._profile
    if raw is None:
        return img
    link = _parse_device_link(raw)
    if link is None:
        logger.info("Color lookup profile is not supported.")
        return img
    return link(img)


"""Adjustment function table."""
AdjustmentFn = Callable[..., np.ndarray]
ADJUSTMENT_FUNC: dict[str, AdjustmentFn] = {
    "brightnesscontrast": apply_brightnesscontrast,
    "levels": apply_levels,
    "curves": apply_curves,
    "exposure": apply_exposure,
    "huesaturation": apply_huesaturation,
    "invert": apply_invert,
    "blackandwhite": apply_blackandwhite,
    "channelmixer": apply_channelmixer,
    "selectivecolor": apply_selectivecolor,
    "posterize": apply_posterize,
    "threshold": apply_threshold,
    "colorlookup": apply_colorlookup,
}
