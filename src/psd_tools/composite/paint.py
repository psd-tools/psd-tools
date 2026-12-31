"""Paint and fill operations for compositing."""

import functools
import itertools
import logging
import math
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, TypeVar

import numpy as np

from psd_tools.api import numpy_io
from psd_tools.api.utils import (
    check_pixel_size,
    dimension_limit,
    get_color_channels,
)
from psd_tools.color_convert import (
    cmyk_to_rgb,
    gray_to_cmyk,
    gray_to_rgb,
    hsb_to_rgb,
    lab_to_rgb,
    rgb_to_cmyk,
    rgb_to_grayscale,
    rgb_to_lab,
)
from psd_tools.composite._compat import require_scipy
from psd_tools.composite.utils import is_fill_disabled, path_bounds
from psd_tools.constants import ColorMode, Tag
from psd_tools.psd.descriptor import Descriptor
from psd_tools.terminology import Enum, Key, Klass, Type

if TYPE_CHECKING:
    from psd_tools.api.layers import Layer

logger = logging.getLogger(__name__)


class _UnreadableDescriptor(ValueError):
    """A fill descriptor that cannot be read, as opposed to one over budget."""


# Per pixel, what a gradient fill peaks at: its coordinate grids and ramp
# planes outweigh the float32 colour it returns, and a Perceptual ramp's
# color-space temporaries outweigh those.
GRADIENT_FILL_BYTES = 192


# The modes whose color array is a single channel, so a descriptor color has to
# be reduced to one component to be a legal source for them. Grayscale, bitmap
# and duotone genuinely are one grayscale channel -- duotone's inks live in the
# color mode data section and were never a channel count (#733). Multichannel
# is here for a different reason: its channels are spot inks with no colorimetric relation to RGB, so
# there is no conversion to N of them -- one channel is the honest answer, and
# what a single channel means once widened to N is #722's question -- #749's
# where the single channel is a source, as this one is -- not this function's.
_SINGLE_CHANNEL_MODES = (
    ColorMode.BITMAP,
    ColorMode.GRAYSCALE,
    ColorMode.DUOTONE,
    ColorMode.MULTICHANNEL,
)


def _clamp01(value: float) -> float:
    """Clamp an unconstrained descriptor component to [0, 1], NaN to 0.0 (#757).

    Applied where the untrusted number enters, because ``utils.clip()`` runs
    too late once the color is blended. ``max`` keeps its first argument when
    a comparison with NaN is false, so the bound goes first; do not reverse it.
    """
    return min(1.0, max(0.0, value))


def _lab_to_canvas(lightness: float, a: float, b: float) -> tuple[float, ...]:
    """Encode native CIE L*a*b* into the compositor's Lab color array.

    PIL mode "LAB" stores ``L * 255/100`` with the chroma axes offset by 128, so
    this is a relabelling, not a conversion (#743). Shared by a Lab descriptor
    on a Lab document and by other color classes via
    :py:func:`psd_tools.color_convert.rgb_to_lab` (#752).
    """
    return (
        _clamp01(lightness / 100.0),
        _clamp01((a + 128.0) / 255.0),
        _clamp01((b + 128.0) / 255.0),
    )


def _ink_to_canvas(ink: tuple[float, ...]) -> tuple[float, ...]:
    """Invert an ink-space CMYK tuple into the compositor's canvas convention.

    Ink space has white at all zeros; the canvas stores what is *left*, so 1.0
    is no ink (#747). Only conversions *into* CMYK need this; ``_get_cmyk()``
    already lands in canvas space.
    """
    return tuple(1.0 - v for v in ink)


def _from_rgb(color_mode: ColorMode, rgb: tuple[float, ...]) -> tuple[float, ...]:
    """Convert a canonical RGB triple to *color_mode*'s color array width.

    Every descriptor color class goes through here, so a fill matches the
    document's array width, which ``Compositor._assert_source_fits()`` checks.
    Indexed is three because its stored channel expands through the palette.
    Lab is a real conversion, not a width choice (#752).
    """
    if color_mode == ColorMode.CMYK:
        return _ink_to_canvas(rgb_to_cmyk(*rgb))
    if color_mode == ColorMode.LAB:
        return _lab_to_canvas(*rgb_to_lab(*rgb))
    if color_mode in _SINGLE_CHANNEL_MODES:
        return (rgb_to_grayscale(*rgb),)
    return rgb


def _get_color(color_mode: ColorMode, desc: Descriptor) -> tuple[float, ...]:
    r"""Return color tuple from descriptor.

    Example descriptor::

        Descriptor(b'solidColorLayer'){
            'Clr ': Descriptor(b'CMYC'){
                'Cyn ': 83.04,
                'Mgnt': 74.03,
                'Ylw ': 80.99,
                'Blck': 58.3
                }
            }

        Descriptor(b'solidColorLayer'){
            'Clr ': Descriptor(b'RGBC'){
                'Rd  ': 235.90926200151443,
                'Grn ': 232.29671984910965,
                'Bl  ': 25.424751117825508,
                'Bk  ': 'PANTONE+® Solid Coated\x00',
                'Nm  ': 'PANTONE 395 C\x00',
                'bookID': 3060,
                'bookKey': RawData(value=b'1123SC')
                }
            }
    """

    def _get_int_color(color_desc: Descriptor, keys: tuple) -> tuple[float, ...]:
        return tuple(_clamp01(float(color_desc[key]) / 255.0) for key in keys)

    def _get_rgb(color_mode: ColorMode, color_desc: Descriptor) -> tuple[float, ...]:
        if Key.Red in color_desc:
            rgb = _get_int_color(color_desc, (Key.Red, Key.Green, Key.Blue))
        else:
            # No divisor, unlike ``Rd  ``/``Grn ``/``Bl  ``: these components
            # are the format's own normalized spelling. Nothing under
            # tests/psd_files carries one, so that scale is taken on the
            # format's word rather than measured here -- which is exactly why
            # the clamp matters on this path. If the scale is what it claims,
            # the clamp never fires; if it is not, an unexpected value
            # saturates instead of wrapping to an unrelated colour (#757).
            rgb = tuple(
                _clamp01(float(color_desc[key]))
                for key in (Key.RedFloat, Key.GreenFloat, Key.BlueFloat)
            )
        return _from_rgb(color_mode, rgb)

    def _get_hsb(color_mode: ColorMode, color_desc: Descriptor) -> tuple[float, ...]:
        # ``H   `` is an angle in degrees, so the full turn is 360 and not 300
        # (#754).
        hue = float(color_desc[Key.Hue]) / 360.0
        # Not clamped, unlike the other classes. Hue is cyclic, so 400 deg
        # names a real angle and ``hsb_to_rgb`` wraps it; clamping would turn
        # it into 360. Saturation and brightness are clamped by ``hsb_to_rgb``
        # itself, which is total, so guarding them again here would defend the
        # same two numbers twice (#757).
        saturation = float(color_desc[Key.Saturation]) / 100.0
        brightness = float(color_desc[Key.Brightness]) / 100.0
        return _from_rgb(color_mode, hsb_to_rgb(hue, saturation, brightness))

    def _get_gray(color_mode: ColorMode, x: Descriptor) -> tuple[float, ...]:
        # ``Gry `` is percent *black*, so 0 is white. Inverting it yields a
        # luminance, which is what every helper below takes -- a real
        # conversion, not the canvas-convention flip that ``_ink_to_canvas()``
        # performs.
        gray = _clamp01((100.0 - float(x[Key.Gray])) / 100.0)
        if color_mode == ColorMode.RGB:
            return gray_to_rgb(gray)
        if color_mode == ColorMode.CMYK:
            return _ink_to_canvas(gray_to_cmyk(gray))
        if color_mode == ColorMode.LAB:
            # Not left to widen(): one channel is a legal width, so a grey fill
            # was reaching a Lab canvas as a bare lightness and being widened
            # with a neutral a/b. That put it on the right axis but at the wrong
            # height -- the grey itself rather than its L* -- and disagreed with
            # the same grey written as an RGB descriptor (#752).
            return _from_rgb(color_mode, gray_to_rgb(gray))
        return (gray,)

    def _get_cmyk(color_mode: ColorMode, x: Descriptor) -> tuple[float, ...]:
        # Read as ink -- 0.0 is no ink -- which is both the descriptor's own
        # spelling and ``color_convert``'s documented contract. The compositor's
        # arrays store what is *left*, so only the CMYK branch flips, and it
        # says so by name (#747, #763).
        ink = tuple(
            _clamp01(float(x[key]) / 100.0)
            for key in (Key.Cyan, Key.Magenta, Key.Yellow, Key.Black)
        )
        if color_mode == ColorMode.CMYK:
            return _ink_to_canvas(ink)
        return _from_rgb(color_mode, cmyk_to_rgb(*ink))

    def _get_lab(color_mode: ColorMode, x: Descriptor) -> tuple[float, ...]:
        lightness = float(x[Key.Luminance])
        a = float(x[Key.A])
        b = float(x[Key.B])
        if color_mode == ColorMode.LAB:
            # Straight into the array's own encoding, with no trip through RGB
            # to lose anything on (#743).
            return _lab_to_canvas(lightness, a, b)
        # Everything else is a real conversion, through sRGB: the chroma axes
        # are signed, so neither the raw triple nor ``L`` alone stands in for
        # the colour (the second half of #743).
        return _from_rgb(color_mode, lab_to_rgb(lightness, a, b))

    _COLOR_FUNC = {
        Klass.RGBColor: _get_rgb,
        Klass.Grayscale: _get_gray,
        Klass.CMYKColor: _get_cmyk,
        Klass.LabColor: _get_lab,
        Klass.HSBColor: _get_hsb,
    }
    color_desc = desc.get(Key.Color)
    if not color_desc:
        raise _UnreadableDescriptor(f"Could not find a color descriptor {desc}")
    if (read := _COLOR_FUNC.get(color_desc.classID)) is None:
        raise _UnreadableDescriptor(f"Unknown color class {color_desc.classID!r}")
    return read(color_mode, color_desc)


def create_fill_desc(
    layer: "Layer",
    desc: Descriptor,
    viewport: tuple[int, int, int, int],
    anchor: tuple[int, int, int, int] | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Create a fill image, laid out on ``anchor`` and drawn on ``viewport``."""
    if desc.classID == b"solidColorLayer":
        check_fill_box(layer._psd, viewport)
        return draw_solid_color_fill(viewport, layer._psd.color_mode, desc)
    if desc.classID == b"patternLayer":
        return draw_pattern_fill(viewport, layer._psd, desc, anchor)
    if desc.classID == b"gradientLayer":
        _check_gradient_size(layer, viewport, desc)
        return draw_gradient_fill(viewport, layer._psd.color_mode, desc, anchor)
    return None, None


def check_fill_box(psd: Any, viewport: tuple[int, int, int, int]) -> None:
    """Raise :class:`ValueError` when a solid fill drawn on ``viewport`` is over budget.

    The box is a layer's own, read from the file, so it is bounded like a
    gradient's: by the per-axis limit and the allocation budget.
    """
    width, height = viewport[2] - viewport[0], viewport[3] - viewport[1]
    if width < 1 or height < 1:
        return
    check_pixel_size(
        width,
        height,
        channels=get_color_channels(psd),
        max_alloc_bytes=getattr(psd, "_max_alloc_bytes", None),
        warn=False,
        max_dimension=dimension_limit(psd.version),
    )


def gradient_table_bytes(color_mode: ColorMode, desc: Any) -> int:
    """What the lookup table of *desc*'s ramp takes, whatever it is drawn on."""
    try:
        if _gradient_ramp(color_mode, desc) != _SMOOTH_RAMP:
            return 0
        gradient = desc[Key.Gradient]
        if _enum_of(gradient, Type.GradientForm) != Enum.CustomStops:
            return 0
        stops = gradient.get(Key.Colors, [])
        if len(stops) > _SMOOTH_MAX_STOPS:
            return 0  # Before the locations are copied out.
        X, _ = _collect_stops(stops, lambda stop: None)
    except (AttributeError, KeyError, TypeError, ValueError):
        return 0  # Unreadable; drawing it is what reports that.
    if not _splines(X):
        return 0
    chords = 2 * (len(X) - 1)
    return _smooth_samples(chords) * chords * _SMOOTH_SAMPLE_BYTES


def _splines(X: list[float]) -> bool:
    """Whether a Smooth ramp with stops at *X* is drawn as the spline."""
    return len(X) <= _SMOOTH_MAX_STOPS and bool(np.isfinite(X).all())


def _smooth_samples(chords: int) -> int:
    return max(_SMOOTH_SAMPLES // chords, _SMOOTH_MIN_SAMPLES)


def _check_gradient_size(
    layer: "Layer", viewport: tuple[int, int, int, int], desc: Descriptor
) -> None:
    """Raise :class:`ValueError` when a gradient drawn on ``viewport`` is over budget."""
    width, height = viewport[2] - viewport[0], viewport[3] - viewport[1]
    # Empty output colors no pixel, so it builds no table.
    table = 0
    if width > 0 and height > 0:
        table = gradient_table_bytes(layer._psd.color_mode, desc)
    # An empty axis still builds a ramp along the other, so that one is bounded.
    if width < 1 or height < 1:
        width, height = max(width, height, 0), 1
        if width < 1:
            return
    check_pixel_size(
        width,
        height,
        max_alloc_bytes=layer._psd._max_alloc_bytes,
        estimated_bytes=width * height * GRADIENT_FILL_BYTES + table,
        warn=False,
        max_dimension=dimension_limit(layer._psd.version),
    )


def create_fill(
    layer: "Layer",
    viewport: tuple[int, int, int, int],
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Create a fill image."""
    if is_fill_disabled(layer):
        return None, None
    blocks = layer.tagged_blocks
    if (desc := blocks.get_data(Tag.SOLID_COLOR_SHEET_SETTING)) is not None:
        check_fill_box(layer._psd, viewport)
        return draw_solid_color_fill(viewport, layer._psd.color_mode, desc)
    if (desc := blocks.get_data(Tag.PATTERN_FILL_SETTING)) is not None:
        return draw_pattern_fill(
            viewport, layer._psd, desc, _pattern_anchor(layer, desc)
        )
    if (desc := blocks.get_data(Tag.GRADIENT_FILL_SETTING)) is not None:
        _check_gradient_size(layer, viewport, desc)
        return draw_gradient_fill(
            viewport, layer._psd.color_mode, desc, _gradient_anchor(layer)
        )
    if (desc := blocks.get_data(Tag.VECTOR_STROKE_CONTENT_DATA)) is not None:
        if Key.Color in desc:
            check_fill_box(layer._psd, viewport)
            return draw_solid_color_fill(viewport, layer._psd.color_mode, desc)
        elif Enum.Pattern in desc:
            return draw_pattern_fill(
                viewport, layer._psd, desc, _pattern_anchor(layer, desc)
            )
        elif Key.Gradient in desc:
            _check_gradient_size(layer, viewport, desc)
            return draw_gradient_fill(
                viewport, layer._psd.color_mode, desc, _gradient_anchor(layer)
            )
    return None, None


def _pattern_anchor(
    layer: "Layer",
    desc: Descriptor,
    link: bytes = b"Algn",
    fallback: tuple[float, float] | None = None,
) -> tuple[float, float, float, float] | None:
    """Where the tiling starts, as a zero-size box; ``None`` leaves it to the viewport.

    ``link`` is the key of the flag that ties the tiling to the layer's reference
    point: ``Algn`` on a fill and on a pattern overlay, ``Lnkd`` on a pattern stroke.
    A linked layer with no reference point starts at ``fallback``, or at the viewport
    without one; the phase applies either way.
    """
    try:
        if bool(desc.get(link, True)):
            reference = layer.tagged_blocks.get_data(Tag.REFERENCE_POINT)
            if reference is not None:
                x, y = float(reference[0]), float(reference[1])
            elif fallback is None:
                return None
            else:
                x, y = float(fallback[0]), float(fallback[1])
        else:
            x = y = 0.0
        phase = desc.get(b"phase")
        if isinstance(phase, Descriptor):
            x += float(phase.get(b"Hrzn", 0.0))
            y += float(phase.get(b"Vrtc", 0.0))
    except (TypeError, ValueError, IndexError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y, x, y


_MIN_PATTERN_SCALE = 0.01


def _sample_axis(
    src: np.ndarray,
    axis: int,
    origin: int,
    count: int,
    anchor: float,
    scale: float,
    average: bool = False,
) -> np.ndarray:
    """
    Sample ``src`` tiled along ``axis`` at ``scale``, for ``count`` pixels from ``origin``.

    The tiling starts at ``anchor``. As Photoshop does, average blocks of
    :py:func:`_block_size` texels, counted from the anchor over the repeated
    tile, then read bilinearly between them. ``average`` averages the span each
    pixel covers instead.
    """
    size = src.shape[axis]
    block = 1 if average else _block_size(scale)
    # Blocks need not divide a tile, so they repeat only after several.
    tiles = block // math.gcd(size, block)
    offset = origin - math.fmod(float(anchor), size * scale * tiles)
    at = np.mod((np.arange(count) + offset) / scale, size * tiles)
    shape = [1] * src.ndim
    shape[axis] = -1
    if block == 1 and not average:
        first = np.floor(at)
        weight = (at - first).astype(np.float32).reshape(shape)
        index = first.astype(np.intp)
        low = np.take(src, index % size, axis=axis)
        high = np.take(src, (index + 1) % size, axis=axis)
        return low + (high - low) * weight

    cumulative = np.cumsum(src, axis=axis, dtype=np.float64)
    cumulative = np.concatenate(
        [np.zeros_like(np.take(cumulative, [0], axis=axis)), cumulative], axis=axis
    )
    total = np.take(cumulative, [size], axis=axis)

    def integral(x: np.ndarray) -> np.ndarray:
        whole = np.floor(x / size)
        index = np.minimum(np.floor(x - whole * size).astype(np.intp), size - 1)
        part = (x - whole * size - index).reshape(shape)
        low = np.take(cumulative, index, axis=axis)
        high = np.take(cumulative, index + 1, axis=axis)
        return whole.reshape(shape) * total + low + part * (high - low)

    def mean(x: np.ndarray, span: float) -> np.ndarray:
        return (integral(x + span) - integral(x)) / span

    if average:
        return mean(at, 1.0 / scale).astype(np.float32)
    first = np.floor(at / block)
    weight = (at / block - first).reshape(shape)
    low = mean(first * block, block)
    return (low + (mean((first + 1) * block, block) - low) * weight).astype(np.float32)


def _block_size(scale: float) -> int:
    """Texels Photoshop averages before interpolating: a power of two.

    It brings ``scale`` times the block above one half.
    """
    block = 1
    while scale * block * 2 <= 1.0 + 1e-9:
        block *= 2
    return block


def _prefilter_count(size: int, scale: float) -> int:
    """Samples a ``size`` period keeps once averaged for a ``scale`` of at most one half.

    Rounded up so a period of a few pixels keeps some variation; the tolerance
    stops ``size * (1 / size)`` from rounding up to a second sample.
    """
    return max(1, math.ceil(size * scale - 1e-9))


def _keys(x: np.ndarray, a: float) -> np.ndarray:
    """Keys' cubic convolution kernel."""
    x = np.abs(x)
    near = ((a + 2) * x - (a + 3)) * x * x + 1
    far = a * (((x - 5) * x + 8) * x - 4)
    return np.where(x < 1, near, np.where(x < 2, far, 0.0))


def _smoother(x: np.ndarray) -> np.ndarray:
    """Photoshop's enlarging kernel: :py:func:`_keys` at -1 averaged over a texel."""

    def area(t: np.ndarray) -> np.ndarray:
        u = np.minimum(np.abs(t), 2.0)
        near = ((u / 4 - 2 / 3) * u * u + 1) * u
        far = (((-u / 4 + 5 / 3) * u - 4) * u + 4) * u - 5 / 6
        return np.copysign(np.where(u < 1, near, far), t)

    return area(x + 0.5) - area(x - 0.5)


def _reduce_axis(
    src: np.ndarray,
    axis: int,
    count: int,
    scale: float,
    bounds: tuple[np.ndarray, np.ndarray],
) -> np.ndarray:
    """
    Resample a periodic ``src`` down to ``count`` samples along ``axis``.

    This is Photoshop's reducing filter, which sharpens more the further
    ``scale``, below 1, is from 1, down to 0.5. The result is clipped to ``bounds``.
    """
    size = src.shape[axis]
    # Sized by ``scale``, as ``count`` rounds up and a tiny tile would not be
    # filtered; slightly narrower than the reduction alone would make it.
    stretch = scale * 20 / 21
    centre = (np.arange(count) + 0.5) * size / count - 0.5
    first = np.floor(centre - 2 / stretch).astype(np.intp) + 1
    index = first[:, None] + np.arange(math.ceil(4 / stretch))
    weight = _keys(
        (index - centre[:, None]) * stretch, -1 - 1.6 * (1 - max(scale, 0.5))
    )
    weight /= weight.sum(axis=1, keepdims=True)
    shape = [1] * src.ndim
    shape[axis] = -1
    result = np.zeros(
        (*src.shape[:axis], count, *src.shape[axis + 1 :]), dtype=np.float32
    )
    for tap in range(index.shape[1]):
        texels = np.take(src, index[:, tap] % size, axis=axis)
        texels *= weight[:, tap].astype(np.float32).reshape(shape)
        result += texels
        del texels  # before the next tap is allocated
    return np.clip(result, *bounds, out=result)


def _sample_rotated(
    panel: np.ndarray,
    viewport: tuple[int, int, int, int],
    anchor: tuple[float, float],
    scales: list[float],
    angle: float,
) -> np.ndarray:
    """
    Map pixel centres back into the repeating tile about its phased origin.

    As Photoshop does, shrink the tile before interpolating bilinearly, or
    interpolate with :py:func:`_smoother` to enlarge it.
    """
    # Keep the period exact even when its size in destination pixels is fractional.
    sizes = panel.shape[:2]
    blocks = [_block_size(scale) for scale in scales]
    # The filters overshoot; 32-bit colour outside [0, 1] widens what is kept.
    bounds = (
        (
            np.fmin(np.fmin.reduce(panel, axis=(0, 1)), 0),
            np.fmax(np.fmax.reduce(panel, axis=(0, 1)), 1),
        )
        if any(scale != 1 for scale in scales)
        else (panel, panel)  # unused: at 100% nothing is filtered
    )
    for axis, block in enumerate(blocks):
        if block > 1:
            count = math.ceil(sizes[axis] / block)
            panel = _sample_axis(panel, axis, 0, count, 0, count / sizes[axis], True)
    # Across the tile first: the clip between the passes makes the order show.
    for axis in (1, 0):
        # The box pass rounds its count up, so the block can overstate what is left.
        residual = scales[axis] * sizes[axis] / panel.shape[axis]
        if residual < 1 - 1e-9:
            count = _prefilter_count(sizes[axis], scales[axis])
            panel = _reduce_axis(panel, axis, count, residual, bounds)
    sy, sx = (
        scale * size / count if scale < 1 else scale
        for scale, size, count in zip(scales, sizes, panel.shape[:2], strict=True)
    )
    enlarge = max(scales) > 1

    left, top, right, bottom = viewport
    height, width, channels = panel.shape
    pixels = np.empty((bottom - top, right - left, channels), dtype=np.float32)
    # A quarter turn is exact, so a large anchor does not pick up the rounding
    # error of cos(90 degrees).
    quarter = angle % 90 == 0
    c, s = (
        [(1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)][int(angle // 90) % 4]
        if quarter
        else (math.cos(math.radians(angle)), math.sin(math.radians(angle)))
    )
    # The anchor only moves the tiling by a whole number of periods, so it is
    # reduced per axis, and in tile units, before it meets the pixel coordinates;
    # a sum of two reduced terms in pixels can still overflow at a huge scale.
    period_u, period_v = sx * width, sy * height
    shift_u = (
        math.fmod(c * anchor[0], period_u) / sx
        - math.fmod(s * anchor[1], period_u) / sx
    )
    shift_v = (
        math.fmod(s * anchor[0], period_v) / sy
        + math.fmod(c * anchor[1], period_v) / sy
    )
    # A row at a time keeps the coordinate and interpolation arrays bounded
    # by the width, even for a tall viewport.
    x = np.arange(left, right, dtype=np.float64) + 0.5
    for row, dest in enumerate(pixels):
        y = top + row + 0.5
        u = ((c * x - s * y) / sx - shift_u - 0.5) % width
        v = ((s * x + c * y) / sy - shift_v - 0.5) % height
        i, j = u.astype(np.intp), v.astype(np.intp)
        if enlarge:
            _smooth_row(panel, u - i, v - j, i, j, bounds, dest)
            continue
        dx = (u - i).astype(np.float32)[:, None]
        dy = (v - j).astype(np.float32)[:, None]
        i, j = i % width, j % height
        i1, j1 = (i + 1) % width, (j + 1) % height
        upper = panel[j, i] * (1 - dx) + panel[j, i1] * dx
        lower = panel[j1, i] * (1 - dx) + panel[j1, i1] * dx
        dest[:] = upper + (lower - upper) * dy
    return pixels


def _smooth_row(
    panel: np.ndarray,
    dx: np.ndarray,
    dy: np.ndarray,
    i: np.ndarray,
    j: np.ndarray,
    bounds: tuple[np.ndarray, np.ndarray],
    dest: np.ndarray,
) -> None:
    """Write into ``dest`` the taps of :py:func:`_smoother` around (i + dx, j + dy)."""
    height, width = panel.shape[:2]
    # Its support of five texels starts two or three below, by the half.
    i = i - 2 + (dx > 0.5)
    j = j - 2 + (dy > 0.5)
    dx = dx + 2 - (dx > 0.5)
    dy = dy + 2 - (dy > 0.5)
    columns = [(i + a) % width for a in range(5)]
    across = [_smoother(dx - a).astype(np.float32)[:, None] for a in range(5)]
    dest[:] = 0
    for b in range(5):
        rows = (j + b) % height
        line = np.zeros_like(dest)
        for column, weight in zip(columns, across, strict=True):
            line += panel[rows, column] * weight
        np.clip(line, *bounds, out=line)
        line *= _smoother(dy - b).astype(np.float32)[:, None]
        dest += line
    np.clip(dest, *bounds, out=dest)


def _sample_peak_bytes(panel: np.ndarray, height: int, width: int) -> int:
    """What :py:func:`_sample_axis` holds at its peak over a ``height`` x ``width`` viewport."""
    channels = panel.shape[2]
    pass_pixels = min(panel.shape[0] * width, height * panel.shape[1])
    wide = np.dtype(np.float64).itemsize
    return (
        panel.nbytes
        + panel.size * wide * 2  # the cumulative sums and their padded copy
        + 7 * pass_pixels * channels * wide  # the first pass's integral() temporaries
        + height * width * channels * 4  # the output
        + 7 * height * width * channels * wide  # the second pass's own
        + 16 * (height + width) * wide  # the coordinates and indices along each axis
    )


def _rotated_peak_bytes(
    panel: np.ndarray, scales: list[float], height: int, width: int
) -> int:
    """What :py:func:`_sample_rotated` holds at its peak over a ``height`` x ``width`` viewport."""
    channels = panel.shape[2]
    wide = np.dtype(np.float64).itemsize
    sizes = panel.shape[:2]
    shape = list(sizes)
    held = panel.nbytes  # the caller's panel stays alive throughout
    peak = held
    current = 0  # the shrunk tile so far, apart from the caller's panel
    blocks = [_block_size(scale) for scale in scales]
    for axis, block in enumerate(blocks):
        if block == 1:
            continue
        count = math.ceil(sizes[axis] / block)
        source = shape[0] * shape[1] * channels
        shape[axis] = count
        result = shape[0] * shape[1] * channels
        peak = max(
            peak,
            held
            + current
            + source * wide * 2  # the cumulative sums and their padded copy
            + 7 * result * wide  # integral()'s temporaries
            + result * 4
            + 16 * count * wide,
        )
        current = result * 4
    for axis in (1, 0):
        residual = scales[axis] * sizes[axis] / shape[axis]
        if residual >= 1 - 1e-9:
            continue
        count = _prefilter_count(sizes[axis], scales[axis])
        taps = math.ceil(4 / (residual * 20 / 21))
        shape[axis] = count
        result = shape[0] * shape[1] * channels
        peak = max(
            peak,
            held
            + current
            + 2 * result * 4  # the output and one tap
            + 7 * count * taps * wide,  # indices, weights and the kernel's own
        )
        current = result * 4
    # One row's coordinates, indices and taps.
    if max(scales) > 1:
        row = width * (30 * wide + 3 * channels * 4)
    else:
        row = 12 * width * wide + 12 * width * channels * 4
    final = held + current + height * width * channels * 4 + row
    return max(peak, final)


def draw_solid_color_fill(
    viewport: tuple[int, int, int, int],
    color_mode: ColorMode,
    desc: Descriptor,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Create a solid color fill."""
    fill = _get_color(color_mode, desc)
    height, width = viewport[3] - viewport[1], viewport[2] - viewport[0]
    color = np.full((height, width, len(fill)), fill, dtype=np.float32)
    return color, None


def draw_pattern_fill(
    viewport: tuple[int, int, int, int],
    psd: Any,
    desc: Descriptor,
    anchor: tuple[float, float, float, float] | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    r"""
    Create a pattern fill.

    The tiling starts at the top-left of ``anchor``, which defaults to
    ``viewport``, so a viewport larger than the anchor continues the same tiling.
    The anchor is rounded to whole pixels at 100% scale. A positive angle
    rotates the tiling counterclockwise about that anchor.

    Example descriptor::

        Descriptor(b'patternFill'){
            'enab': True,
            'present': True,
            'showInDialog': True,
            'Md  ': (b'BlnM', b'CBrn'),
            'Opct': 100.0 Percent,
            'Ptrn': Descriptor(b'Ptrn'){
                'Nm  ': 'foo\x00',
                'Idnt': '5e1713ab-e968-4c4c-8855-c8fa2cde8610\x00'
                },
            'Angl': 0.0 Angle,
            'Scl ': 87.0 Percent,
            'Algn': True,
            'phase': Descriptor(b'Pnt '){'Hrzn': 0.0, 'Vrtc': 0.0}
            }

    """
    pattern_id = desc[Enum.Pattern][Key.ID].value.rstrip("\x00")
    pattern = psd._get_pattern(pattern_id)
    if not pattern:
        logger.error("Pattern not found: %s", pattern_id)
        return None, None

    budget = getattr(psd, "_max_alloc_bytes", None)
    panel = numpy_io.get_pattern(pattern, budget)
    assert panel.shape[0] > 0

    height, width = viewport[3] - viewport[1], viewport[2] - viewport[0]
    scale = float(desc.get(Key.Scale, 100.0)) / 100.0
    if not math.isfinite(scale):
        raise _UnreadableDescriptor("Pattern scale is not finite.")
    angle = float(desc.get(Key.Angle, 0.0))
    if not math.isfinite(angle):
        raise _UnreadableDescriptor("Pattern angle is not finite.")
    angle %= 360
    # A rotated tile is never drawn smaller than a pixel; an upright one stops at
    # Photoshop's smallest scale.
    scales = (
        [max(scale, 1.0 / size) for size in panel.shape[:2]]
        if angle
        else [max(scale, _MIN_PATTERN_SCALE)] * 2
    )
    if height <= 0 or width <= 0:
        pixels = np.zeros((max(height, 0), max(width, 0), panel.shape[2]), np.float32)
    else:
        # The limit is on the viewport; the sampling is sized from it, not from the scale.
        peak = (
            _rotated_peak_bytes(panel, scales, height, width)
            if angle
            else _sample_peak_bytes(panel, height, width)
        )
        check_pixel_size(
            width,
            height,
            panel.shape[2],
            budget,
            estimated_bytes=peak,
            warn=False,
            max_dimension=dimension_limit(psd.version),
        )
        anchor_x, anchor_y = (
            (viewport[0], viewport[1]) if anchor is None else (anchor[0], anchor[1])
        )
        if scale == 1.0:
            anchor_x, anchor_y = math.floor(anchor_x + 0.5), math.floor(anchor_y + 0.5)
        panel = panel.astype(np.float32, copy=False)
        if angle:
            pixels = _sample_rotated(
                panel, viewport, (anchor_x, anchor_y), scales, angle
            )
        elif panel.shape[0] * width <= height * panel.shape[1]:
            horizontal = _sample_axis(panel, 1, viewport[0], width, anchor_x, scales[1])
            pixels = _sample_axis(
                horizontal, 0, viewport[1], height, anchor_y, scales[0]
            )
        else:
            vertical = _sample_axis(panel, 0, viewport[1], height, anchor_y, scales[0])
            pixels = _sample_axis(vertical, 1, viewport[0], width, anchor_x, scales[1])
    # Taken from the pattern's own slot layout rather than from its color mode.
    # A mode-keyed count is only ever right by coincidence -- when the mode's
    # constant happens to equal the width this pattern stored -- and
    # multichannel's is 64, the format's maximum, which no pattern can equal.
    # ``shape[2] > channels`` was therefore never true there, the alpha was
    # never split off, and the array reached the canvas one plane too wide and
    # was rejected as inconsistent with it (#741).
    channels = numpy_io.get_pattern_color_channels(pattern)
    color, shape = (
        (pixels[:, :, :channels], pixels[:, :, -1:])
        if pixels.shape[2] > channels
        else (pixels, None)
    )
    # The slot layout is the file's. One plane is widened to the canvas; any
    # other width has to be the canvas's own, which the compositor asserts.
    expected = get_color_channels(psd)
    if color.shape[2] not in (1, expected):
        raise _UnreadableDescriptor(
            f"Pattern {pattern_id!r} has {color.shape[2]} color channels, "
            f"expected 1 or {expected}."
        )
    return color, shape


def _gradient_anchor(layer: "Layer") -> tuple[float, float, float, float]:
    """The box a layer's gradient fill or overlay is laid out on.

    That is a shape's path, and the mask that confines a gradient fill layer:
    ``layer.bbox`` can be larger than either.
    """
    if layer.kind == "shape":
        path = layer.vector_mask
        if path is not None and not path.disabled:
            left, top, right, bottom = path_bounds(layer)
            width, height = layer._psd.width, layer._psd.height
            return (
                _snap_to_pixel(left, width),
                _snap_to_pixel(top, height),
                _snap_to_pixel(right, width),
                _snap_to_pixel(bottom, height),
            )
    elif layer.kind == "gradientfill":
        mask = layer.mask
        if mask is not None and not mask.disabled and mask.background_color == 0:
            left, top, right, bottom = mask.bbox
            if left < right and top < bottom:
                return left, top, right, bottom
    return layer.bbox


@require_scipy
def draw_gradient_overlay(
    layer: "Layer", desc: Descriptor
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Draw a gradient overlay on ``layer.bbox``."""
    _check_gradient_size(layer, layer.bbox, desc)
    return draw_gradient_fill(
        layer.bbox, layer._psd.color_mode, desc, _gradient_anchor(layer)
    )


@require_scipy
def draw_gradient_fill(
    viewport: tuple[int, int, int, int],
    color_mode: ColorMode,
    desc: Descriptor,
    anchor: tuple[float, float, float, float] | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """
    Create a gradient fill image.

    The ramp is laid out across ``anchor``, which defaults to ``viewport``; a
    viewport larger than the anchor continues the ramp past its ends.

    Requires scipy for gradient color interpolation.
    """
    gradient_kind = _enum_of(desc, Key.Type)
    origin, end = _gradient_line(
        viewport if anchor is None else anchor,
        desc,
        centered=gradient_kind != Enum.Linear,
    )
    dx, dy = end[0] - origin[0], end[1] - origin[1]
    # A pixel takes the ramp's value at its top left corner.
    X, Y = np.meshgrid(
        np.arange(viewport[0], viewport[2], dtype=np.float32) - origin[0],
        np.arange(viewport[1], viewport[3], dtype=np.float32) - origin[1],
        sparse=True,
    )
    # How far a pixel is along the line and beside it, in lengths of the line.
    unit = 1.0 / (dx * dx + dy * dy)
    along = X * (dx * unit) + Y * (dy * unit)
    beside = Y * (dx * unit) - X * (dy * unit)
    if gradient_kind == Enum.Linear:
        Z = along
    elif gradient_kind == Enum.Radial:
        Z = np.hypot(along, beside)
    elif gradient_kind == Enum.Angle:
        # Turned onto the line before taking the angle, which is then exactly 0 where the
        # ramp wraps. The center has the angle of the line, measured from the axis.
        Z = np.arctan2(Y * dx - X * dy, X * dx + Y * dy) / (2 * np.pi) % 1.0
        Z[(X == 0) & (Y == 0)] = -math.atan2(dy, dx) / (2 * np.pi) % 1.0
    elif gradient_kind == Enum.Reflected:
        Z = np.abs(along)
    elif gradient_kind == Enum.Diamond:
        Z = _make_diamond_gradient(X, Y, dx, dy)
    else:
        # Unsupported: b'shapeburst', only avail in stroke effect
        logger.warning("Unknown gradient style: %s.", gradient_kind)
        Z = np.full(along.shape, 0.5, dtype=np.float32)

    Z = np.maximum(0.0, np.minimum(1.0, Z))
    if bool(desc.get(Key.Reverse, False)):
        Z = 1.0 - Z

    G, Ga = _make_gradient_color(
        color_mode, desc.get(Key.Gradient), _gradient_ramp(color_mode, desc)
    )
    color = G(Z) if G is not None else None
    shape = np.expand_dims(Ga(Z), 2) if Ga is not None else None
    return color, shape


def _gradient_line(
    box: tuple[float, float, float, float], desc: Descriptor, centered: bool
) -> tuple[tuple[float, float], tuple[float, float]]:
    """The pixels a gradient's ramp starts and ends at, half its line if ``centered``.

    The line crosses the middle of ``box``, moved by the gradient's offset, at its
    angle, and ends where the box does. Photoshop rounds the middle and both ends down
    to whole pixels. A scaled line instead reaches as many whole pixels to either side
    of the middle as fit into the scaled half of the line.
    """
    angle = float(desc.get(Key.Angle, 0))
    scale = float(desc.get(Key.Scale, 100.0)) / 100.0
    offset = desc.get(Key.Offset, {})
    right = float(offset.get(Key.Horizontal, 0)) / 100.0
    down = float(offset.get(Key.Vertical, 0)) / 100.0
    if not all(map(math.isfinite, (*box, angle, scale, right, down))):
        raise _UnreadableDescriptor("A gradient line is not finite")
    # A box with no extent along an axis ramps as a single pixel there.
    width, height = max(box[2] - box[0], 1.0), max(box[3] - box[1], 1.0)
    x, y = box[0] + width * (0.5 + right), box[1] + height * (0.5 + down)
    dx, dy = math.cos(math.radians(angle)), -math.sin(math.radians(angle))
    half = 0.5 / max(abs(dx) / width, abs(dy) / height)
    dx, dy = dx * half, dy * half

    middle = _whole_pixel(x, y)
    start, end = _whole_pixel(x - dx, y - dy), _whole_pixel(x + dx, y + dy)
    if scale != 1.0:
        across = math.trunc(dx * scale + math.copysign(1e-3, dx))
        along = math.trunc(dy * scale + math.copysign(1e-3, dy))
        start = middle[0] - across, middle[1] - along
        end = middle[0] + across, middle[1] + along
    origin = middle if centered else start
    if origin != end:
        return origin, end
    # Rounding leaves no line.
    dx, dy = dx * scale, dy * scale
    return (x, y) if centered else (x - dx, y - dy), (x + dx, y + dy)


def _make_diamond_gradient(
    X: np.ndarray, Y: np.ndarray, dx: float, dy: float
) -> np.ndarray:
    """Generate index map for diamond gradients, with a corner at ``dx``, ``dy``.

    The sides are nearest to the middle at 45 degrees to the gradient's line, at
    points that Photoshop rounds up to whole pixels.
    """
    side_x, side_y = (dx + dy) / 2.0, (dy - dx) / 2.0
    whole_x, whole_y = math.ceil(side_x), math.ceil(side_y)
    if whole_x or whole_y:
        side_x, side_y = whole_x, whole_y
    unit = 1.0 / (side_x * side_x + side_y * side_y)
    side_x, side_y = side_x * unit, side_y * unit
    return np.maximum(np.abs(X * side_x + Y * side_y), np.abs(Y * side_x - X * side_y))


def _whole_pixel(x: float, y: float) -> tuple[int, int]:
    """A point rounded down, but not off a pixel that it misses by a rounding error."""
    return math.floor(x + 1e-3), math.floor(y + 1e-3)


def _snap_to_pixel(value: float, size: int) -> float:
    """A coordinate of a path, on the pixel that it only misses by its precision.

    A path is stored in steps of 2**-24 of the document's ``size``.
    """
    pixel = round(value) if math.isfinite(value) else value
    return pixel if abs(value - pixel) <= size / 2**24 else value


def _enum_of(desc: Descriptor, key: bytes) -> bytes:
    """The enum value under *key*, or ``ValueError`` if it is absent or not an enum."""
    value = desc.get(key)
    if not hasattr(value, "enum"):
        raise _UnreadableDescriptor(f"Missing enum {key!r} in {desc.classID!r}")
    return value.enum


# Smooth is a spline through the stops and segment midpoints, mixed in OKLab. Its
# end tangents are these shares of the end chord, fitted to Photoshop's render.
_SMOOTH_METHOD = b"Smoo"
_SMOOTH_END_POSITION = 0.75
_SMOOTH_END_COLOR = 0.45
# Samples of the spline across the whole ramp, the least one piece of it gets,
# and what building the table peaks at per sample.
_SMOOTH_SAMPLES = 2048
_SMOOTH_MIN_SAMPLES = 16
_SMOOTH_SAMPLE_BYTES = 256
# The table grows with the stops, so a ramp with more of them is left linear.
_SMOOTH_MAX_STOPS = 1024

# How each interpolation method mixes the stops: the color space it works in.
_CLASSIC_METHOD = b"Gcls"
_RAMP_SPACES = {_CLASSIC_METHOD: "srgb", b"Perc": "oklab", b"Lnr ": "linear"}
_Ramp = tuple[str, float]
# Descriptor classes of a fill layer (or shape fill) and of a vector stroke's content.
_FILL_CLASSES = (b"null", b"gradientLayer")
_LINEAR_SRGB_RAMP: _Ramp = ("srgb", 0.0)
_SMOOTH_RAMP: _Ramp = ("smooth", 0.0)


def _gradient_ramp(color_mode: ColorMode, desc: Descriptor) -> _Ramp:
    """The color space a gradient mixes its stops in, and how far its ramp bends.

    The bend is half the smoothness: 0 is a linear ramp and 0.5 a spline through the
    stops. Smooth ignores the smoothness. A descriptor that names no method was
    written before Photoshop did, when every gradient was Classic. A method that is
    not modelled mixes sRGB values linearly. Only RGB is modelled.
    """
    # A fill and a stroke name the method under the long key and an effect overlay
    # under `gs99`; Photoshop ignores `gs99` on a fill or stroke.
    long_key = Key.PaintType in desc or desc.classID in _FILL_CLASSES
    method = desc.get(b"gradientsInterpolationMethod" if long_key else b"gs99")
    enum = _CLASSIC_METHOD if method is None else getattr(method, "enum", None)
    space = _RAMP_SPACES.get(enum) if enum is not None else None
    gradient = desc.get(Key.Gradient)
    if color_mode != ColorMode.RGB or gradient is None:
        return _LINEAR_SRGB_RAMP
    if enum == _SMOOTH_METHOD:
        return _SMOOTH_RAMP
    if space is None:
        return _LINEAR_SRGB_RAMP
    try:
        smoothness = float(gradient.get(b"Intr", 4096)) / 4096.0
    except (TypeError, ValueError):
        return _LINEAR_SRGB_RAMP
    if not math.isfinite(smoothness):
        return _LINEAR_SRGB_RAMP
    return space, min(max(smoothness, 0.0), 1.0) / 2.0


def _srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


_OKLAB_LMS = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
_OKLAB_LAB = np.array(
    [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]
)


def _srgb_to_oklab(c: np.ndarray) -> np.ndarray:
    return np.cbrt(_srgb_to_linear(c) @ _OKLAB_LMS.T) @ _OKLAB_LAB.T


def _oklab_to_srgb(c: np.ndarray) -> np.ndarray:
    lms = (c @ np.linalg.inv(_OKLAB_LAB).T) ** 3
    return _linear_to_srgb(lms @ np.linalg.inv(_OKLAB_LMS).T)


_SPACE_CONVERSIONS: dict[str, tuple[Callable[..., Any], Callable[..., Any]]] = {
    "srgb": (lambda c: c, lambda c: c),
    "linear": (_srgb_to_linear, _linear_to_srgb),
    "oklab": (_srgb_to_oklab, _oklab_to_srgb),
}


def _smooth_interpolation(
    X: list[float], Y: list[np.ndarray]
) -> Callable[[np.ndarray], np.ndarray]:
    """Interpolate RGB stops along the Smooth method's spline.

    Position and OKLab color are both cubic Hermite curves of one parameter, so
    the spline is sampled and looked up by position. The table is built for the
    first pixel to color, so empty output, which no budget checks, costs nothing.
    """

    @functools.cache
    def sample() -> tuple[np.ndarray, np.ndarray]:
        order = np.argsort(X, kind="stable")
        stops = np.column_stack(
            [
                np.asarray(X, dtype=np.float64)[order],
                _srgb_to_oklab(np.asarray(Y, dtype=np.float64)[order]),
            ]
        )
        knots = [stops[0]]
        for before, after in itertools.pairwise(stops):
            if after[0] > before[0]:  # A hard edge is one chord, with no midpoint.
                knots.append((before + after) / 2.0)
            knots.append(after)
        points = np.array(knots)
        chords = np.diff(points, axis=0)

        # Each side of a knot weighs by the square root of the other side's length.
        before, after = chords[:-1].copy(), chords[1:].copy()
        root_before = np.sqrt(before[:, :1])
        root_after = np.sqrt(after[:, :1])
        total = root_before + root_after
        share = np.where(total > 0, root_after / np.where(total > 0, total, 1.0), 0.5)
        # A run of one color pulls no weight and keeps its neighbors level.
        flat_before = np.all(np.abs(before[:, 1:]) < 1e-9, axis=1)
        flat_after = np.all(np.abs(after[:, 1:]) < 1e-9, axis=1)
        before[flat_before] = 0.0
        after[flat_after] = 0.0
        inner = share * before + (1.0 - share) * after
        inner[flat_before | flat_after, 1:] = 0.0
        ends = np.array([_SMOOTH_END_POSITION] + [_SMOOTH_END_COLOR] * 3)
        tangents = np.vstack([chords[0] * ends, inner, chords[-1] * ends])

        t = np.linspace(0.0, 1.0, _smooth_samples(len(chords)))[:, None, None]
        table = (
            (2 * t**3 - 3 * t**2 + 1) * points[:-1]
            + (t**3 - 2 * t**2 + t) * tangents[:-1]
            + (-2 * t**3 + 3 * t**2) * points[1:]
            + (t**3 - t**2) * tangents[1:]
        )
        # Uneven stops can bend the position curve past its knots or back on itself.
        table[..., 0] = np.clip(table[..., 0], points[:-1, 0], points[1:, 0])
        table = table.transpose(1, 0, 2).reshape(-1, points.shape[1])
        positions = np.maximum.accumulate(table[:, 0])
        colors = _oklab_to_srgb(table[:, 1:])
        return positions, colors

    def interpolate(z: np.ndarray) -> np.ndarray:
        z = np.asarray(z, dtype=np.float64)
        if not z.size:
            return np.empty((*z.shape, 3))
        positions, colors = sample()
        return np.stack(
            [np.interp(z, positions, colors[:, i]) for i in range(3)], axis=-1
        )

    return interpolate


def _make_gradient_color(
    color_mode: ColorMode, grad: Descriptor, ramp: _Ramp = _LINEAR_SRGB_RAMP
) -> tuple[Any | None, Any | None]:
    gradient_form = _enum_of(grad, Type.GradientForm)
    if gradient_form == Enum.ColorNoise:
        return _make_noise_gradient_color(color_mode, grad)
    elif gradient_form == Enum.CustomStops:
        return _make_linear_gradient_color(color_mode, grad, ramp)

    logger.error("Unknown gradient form: %s", gradient_form)
    return None, None


_T = TypeVar("_T")


def _collect_stops(
    stops: Sequence[Any], value_fn: Callable[[Any], _T]
) -> tuple[list[float], list[_T]]:
    """Collect gradient stop (location, value) pairs.

    Two stops at one location are a hard edge, so both are kept.
    """
    X: list[float] = []
    Y: list[_T] = []
    for stop in stops:
        X.append(float(stop.get(Key.Location)) / 4096.0)
        Y.append(value_fn(stop))
    if not X:
        raise _UnreadableDescriptor("Gradient has no stops.")
    if len(X) == 1:
        X = [0.0, 1.0]
        Y = [Y[0], Y[0]]
    return X, Y


def _bent_interpolation(
    X: list[float], Y: list[np.ndarray] | list[float], ramp: _Ramp
) -> Callable[[np.ndarray], np.ndarray]:
    """Interpolate between stops in the ramp's space, bent away from straight lines.

    A bend of 0.5 is a spline. Its slope at a stop is the mean of the rises of the two
    segments next to it, whatever their lengths; a hard edge's jump counts as one of
    them, and past an end the ramp counts as flat. A segment never leaves the range of
    its two stops. Between two stops, a bend of 1 is a smoothstep.
    """
    space, bend = ramp
    into, out_of = _SPACE_CONVERSIONS[space]
    # Stable, so stops at one location keep their order across the edge.
    order = np.argsort(X, kind="stable")
    xs = np.asarray(X, dtype=np.float64)[order]
    ys = into(np.asarray(Y, dtype=np.float64)[order])
    rise = np.diff(ys, axis=0)
    around = np.zeros((len(rise) + 2, *ys.shape[1:]))
    around[1:-1] = rise
    # How far the slopes at a segment's two stops lean away from a straight line.
    enter = bend * (around[:-2] - rise)
    leave = bend * (around[2:] - rise)
    # The curve never leaves the range of the two stops of its segment.
    low, high = np.minimum(ys[:-1], ys[1:]), np.maximum(ys[:-1], ys[1:])

    def interpolate(z: np.ndarray) -> np.ndarray:
        z = np.asarray(z, dtype=np.float64)
        index = np.clip(np.searchsorted(xs, z, side="right") - 1, 0, len(xs) - 2)
        span = xs[index + 1] - xs[index]
        u = np.clip((z - xs[index]) / np.where(span > 0, span, 1.0), 0.0, 1.0)
        # Only the last segment can be empty: past a hard edge at the end.
        u = np.where(span > 0, u, z >= xs[index])
        if ys.ndim > 1:
            u = u[..., None]
        mixed = (1.0 - u) * enter[index] - u * leave[index]
        mixed = ys[index] + u * (rise[index] + (1.0 - u) * mixed)
        mixed = np.clip(mixed, low[index], high[index])
        return np.clip(out_of(mixed), 0.0, 1.0)

    return interpolate


def _make_linear_gradient_color(
    color_mode: ColorMode, grad: Descriptor, ramp: _Ramp = _LINEAR_SRGB_RAMP
) -> tuple[Any | None, Any | None]:
    Xc, Yc = _collect_stops(
        grad.get(Key.Colors, []),
        lambda stop: np.array(_get_color(color_mode, stop), dtype=np.float32),
    )
    if ramp == _SMOOTH_RAMP and _splines(Xc):
        G = _smooth_interpolation(Xc, Yc)
    else:
        linear = _LINEAR_SRGB_RAMP if ramp == _SMOOTH_RAMP else ramp
        G = _bent_interpolation(Xc, Yc, linear)
    if Key.Transparency not in grad:
        return G, None

    Xt, Yt = _collect_stops(
        grad.get(Key.Transparency),
        lambda stop: float(stop.get(Key.Opacity)) / 100.0,
    )
    # Classic eases opacity like the color. The curves of the other methods are not
    # modelled, so their opacity mixes linearly.
    space, _ = ramp
    Ga = _bent_interpolation(Xt, Yt, ramp if space == "srgb" else _LINEAR_SRGB_RAMP)
    return G, Ga


def _noise_color_components(table: np.ndarray) -> np.ndarray:
    """The three color columns of a noise gradient's table.

    Narrower is not something any writer here has produced; replicating the
    first column keeps such a file rendering as a grey ramp rather than
    raising on the unpack in :py:func:`_noise_to_canvas`.
    """
    if table.shape[1] >= 3:
        return table[:, :3]
    logger.debug("Noise gradient has %d components, expected 4.", table.shape[1])
    return np.repeat(table[:, :1], 3, axis=1)


def _noise_to_canvas(
    color_mode: ColorMode, space: bytes, table: np.ndarray
) -> np.ndarray:
    """Map a noise gradient's lookup table from *space* into the document's arrays.

    The three colour components of a noise gradient are stored as percentages
    of their own space's normalized encoding rather than as native values:

    - ``RGBC``: ``v / 100`` is the channel, so 50 is 128/255.
    - ``HSBl``: ``v / 100`` is the fraction of a full turn for the hue, and the
      fraction of the axis for saturation and brightness.
    - ``LbCl``: ``v / 100`` is the *byte* of the eight-bit Lab encoding, which
      is the compositor's own Lab array convention. So ``L* = v``, and
      ``a = b = 0`` at 50 rather than at 0. In a Lab document the table needs
      no conversion at all.

    Every one of the three is a colour space independent of the document's
    mode, so the table is three wide whatever the document is (#730).
    """
    if space not in (Enum.RGBColor, Enum.HSBColor, Enum.LabColor):
        # Photoshop offers exactly those three, so anything else is another
        # writer's. Reading it as RGB is what this did for all three before,
        # and a wrong color beats refusing to render.
        logger.debug("Unknown noise gradient color space: %s", space)

    rows: list[tuple[float, ...]] = []
    for row in table:
        c0, c1, c2 = (float(value) for value in row)
        if space == Enum.HSBColor:
            rgb = hsb_to_rgb(c0, c1, c2)
        elif space == Enum.LabColor:
            if color_mode == ColorMode.LAB:
                # Already the destination encoding, so a trip through RGB
                # would only lose the out-of-gamut values on the way.
                rows.append((_clamp01(c0), _clamp01(c1), _clamp01(c2)))
                continue
            rgb = lab_to_rgb(c0 * 100.0, c1 * 255.0 - 128.0, c2 * 255.0 - 128.0)
        else:
            # Clamped for the same reason the descriptor readers are: these
            # components come from ``Mnm ``/``Mxm ``, which are raw file
            # values, so a band at ``Mxm = 150`` leaves [0, 1]. The other two
            # spaces are already covered -- HSB by ``hsb_to_rgb`` and Lab by
            # ``lab_to_rgb`` and ``_clamp01`` above -- which left RGB as the
            # one unguarded noise path (#757).
            rgb = (_clamp01(c0), _clamp01(c1), _clamp01(c2))
        rows.append(_from_rgb(color_mode, rgb))
    return np.array(rows, dtype=np.float32)


def _make_noise_gradient_color(
    color_mode: ColorMode, grad: Descriptor
) -> tuple[Any | None, Any | None]:
    r"""
    Make a noise gradient color.

    TODO: Improve noise gradient quality.

    Example:
        Descriptor(b'Grdn'){
            'Nm  ': 'Custom\x00',
            'GrdF': (b'GrdF', b'ClNs'),
            'ShTr': False,
            'VctC': False,
            'ClrS': (b'ClrS', b'RGBC'),
            'RndS': 3650322,
            'Smth': 2048,
            'Mnm ': [0, 0, 0, 0],
            'Mxm ': [0, 100, 100, 100]
        }
    """
    from scipy import interpolate  # type: ignore[import-untyped]  # noqa: PLC0415
    from scipy.ndimage import (  # type: ignore[import-untyped]  # noqa: PLC0415
        maximum_filter1d,
        uniform_filter1d,
    )

    logger.debug("Noise gradient is not accurate.")
    roughness = grad.get(Key.Smoothness).value / 4096.0  # Larger is sharper.
    maximum = np.array([x.value for x in grad.get(Key.Maximum)], dtype=np.float32)
    minimum = np.array([x.value for x in grad.get(Key.Minimum)], dtype=np.float32)
    seed = grad.get(Key.RandomSeed).value
    rng = np.random.RandomState(seed)
    Y = rng.binomial(1, 0.5, (256, len(maximum))).astype(np.float32)
    size = max(1, int(roughness))
    Y = maximum_filter1d(Y, size, axis=0)
    Y = uniform_filter1d(Y, size * 64, axis=0)
    Y = Y / np.max(Y, axis=0)
    Y = ((maximum - minimum) * Y + minimum) / 100.0
    X = np.linspace(0, 1, 256, dtype=np.float32)
    # Photoshop writes four components for each of its three noise color
    # spaces -- three color and one transparency -- and writes the fourth
    # whether or not ``ShTr`` is set, so the color triple is the leading three
    # either way.
    color_space = grad.get(Key.ColorSpace)
    Yc = _noise_to_canvas(
        color_mode,
        color_space.enum if color_space is not None else Enum.RGBColor,
        _noise_color_components(Y),
    )
    G = interpolate.interp1d(
        X, Yc, axis=0, bounds_error=False, fill_value=(Yc[0], Yc[-1])
    )
    if not grad.get(Key.ShowTransparency):
        return G, None
    # Clamped like the color components, and from the same raw ``Mnm ``/``Mxm ``
    # values (#757).
    Ya = np.clip(Y[:, -1], 0.0, 1.0)
    Ga = interpolate.interp1d(
        X, Ya, axis=0, bounds_error=False, fill_value=(Ya[0], Ya[-1])
    )
    return G, Ga
