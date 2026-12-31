# mypy: disable-error-code="assignment"
"""
Layer effects rendering.

This module implements rendering for Photoshop layer effects (also known as
layer styles). Effects are non-destructive visual enhancements applied to layers
such as strokes, shadows, glows, and overlays.

**Note**: Gradient fills, drop shadows and outer glows require scipy. Install it with::

    pip install 'psd-tools[composite]'

Currently supported effects:

- **Stroke**: Outline around layer shape or pixels

  - Supports solid color, gradient, and pattern fills
  - Position: inside, outside, or centered
  - Limited compared to Photoshop's full implementation

- **Drop shadow**: The layer's silhouette, spread, blurred and offset, painted
  behind the layer

  - Solid color; honors distance, angle (including global light), size,
    spread, opacity, blend mode and "layer knocks out drop shadow"
  - The blur is a gaussian approximation of Photoshop's own, and contour and
    noise are not applied, so a soft shadow's falloff can differ

- **Outer glow**: a drop shadow with no offset, painted behind the layer and
  knocked out under it

  - Solid color, Softer or Precise; honors size, spread, range, opacity and
    blend mode. Gradient glows, contour and noise are not drawn

Not drawn: inner shadow, inner glow, satin, bevel and emboss.

The main function :py:func:`draw_stroke_effect` handles stroke rendering by:

1. Extracting the layer's alpha channel or shape mask
2. Placing the stroke relative to that shape according to its size and position
3. Filling the stroke region with the specified paint (solid color, gradient, pattern)
4. Returning the rendered stroke as a NumPy array

:py:func:`draw_stroke_effect_split` is the same stroke with its coverage
divided at the layer's boundary, which is what the compositor takes: the two
sides of that boundary are composited differently. Compositing is the only
caller that needs the division, so the undivided spelling above stays.

Implementation notes:

- Effects are image-based rather than vector-based, which may differ from Photoshop
- A shape layer's stroke follows its path interior but traces the stored coverage
  at the path's edge
- Some effect parameters may not be fully supported
- Complex effect combinations may not render identically to Photoshop

Example usage (internal)::

    from psd_tools.composite.effects import draw_stroke_effect

    # Called during layer compositing
    viewport = (0, 0, 100, 100)  # Region to render
    shape = layer_alpha_channel    # NumPy array
    desc = stroke_descriptor       # Effect parameters

    color, alpha = draw_stroke_effect(viewport, shape, desc, psd)

The effects system integrates with the main compositing pipeline and is
automatically applied when rendering layers that have effects enabled.
"""

import logging
import math
from typing import TYPE_CHECKING

import numpy as np

from psd_tools.api.utils import AllocBudget, check_pixel_size
from psd_tools.composite import paint, utils
from psd_tools.composite._compat import HAS_SCIPY
from psd_tools.composite.utils import divide
from psd_tools.constants import ColorMode
from psd_tools.psd.descriptor import Descriptor
from psd_tools.terminology import Enum, Key

if TYPE_CHECKING:
    from psd_tools.api.protocols import PSDProtocol

logger = logging.getLogger(__name__)

# Where each style puts its band, in multiples of the stroke's nominal size,
# measured from the layer's edge and positive outward. One table because the
# outer limit is also how far the stroke reaches past the layer, which is the
# canvas :py:func:`stroke_bbox` has to reserve for it: stating the two apart
# would let a change to one shave the outside of every stroke of that style,
# or reserve canvas nobody draws on.
#
# Only the inset style stays within the layer. It still gets the fixed pixel
# stroke_bbox() adds on top, which is not room for the stroke but room for the
# edge it is measured from.
_BANDS: dict[bytes, tuple[float, float]] = {
    Enum.OutsetFrame: (0.0, 1.0),
    Enum.CenteredFrame: (-0.5, 0.5),
    Enum.InsetFrame: (-1.0, 0.0),
}
# A style no descriptor Photoshop wrote can hold is drawn, and measured, as an
# outset one -- the widest of the three, so nothing it draws is clipped by the
# canvas reserved for it, and the position Photoshop itself defaults to.
_UNRECOGNISED = _BANDS[Enum.OutsetFrame]

# The widest stroke Photoshop writes; a larger size can only be a forged one.
_MAX_STROKE_SIZE = 250.0

# The largest drop shadow size Photoshop offers.
_MAX_SHADOW_SIZE = 250.0

# What a shadow canvas costs per pixel at its peak: the silhouette, the blurred
# and the shifted copies, and the coverage pasted from it. Spread adds
# distance transforms, so it is budgeted as a stroke.
_SHADOW_BYTES = 32

# What a stroke canvas costs per pixel at its peak, with headroom.
_STROKE_BYTES = 128

# The moves Photoshop measures a stroke in, as ``(row, column, length)``:
# straight, diagonal and the knight's move of a chess piece. The distance is the
# shortest run of them, so it is a straight line's along those directions and a
# little longer between them.
_MOVES = (
    (0, 1, 1.0),
    (1, 0, 1.0),
    (1, 1, math.sqrt(2.0)),
    (1, -1, math.sqrt(2.0)),
    (1, 2, math.sqrt(5.0)),
    (1, -2, math.sqrt(5.0)),
    (2, 1, math.sqrt(5.0)),
    (2, -1, math.sqrt(5.0)),
)

# The least side of the squares a stroke is measured in. Working on a square that
# fits the processor's cache is faster, and one with no edge in it is skipped.
_STROKE_TILE = 256


def _enum(desc: Descriptor, key: bytes) -> bytes:
    """The enum ``key`` names, or ``b""`` if the descriptor does not carry one.

    A missing or non-``Enumerated`` value joins the unrecognised enums the
    callers already handle, instead of raising ``AttributeError`` (#826).
    ``b""`` rather than None so it takes that fallback without a branch; no real
    enum collides with it, being four bytes.
    """
    return getattr(desc.get(key), "enum", b"")


def _stroke_size(desc: Descriptor) -> float:
    """The descriptor's stroke size, held to what Photoshop can write."""
    size = float(desc.get(Key.SizeKey, 1.0))
    if not math.isfinite(size):
        raise ValueError("Stroke size is not finite.")
    return min(size, _MAX_STROKE_SIZE)


def stroke_bbox(
    bbox: tuple[int, int, int, int],
    desc: Descriptor,
    max_alloc_bytes: AllocBudget | None = None,
    max_dimension: int | None = None,
    color_mode: ColorMode = ColorMode.RGB,
) -> tuple[int, int, int, int]:
    """The canvas :py:func:`draw_stroke_effect` needs to draw a stroke on.

    The stroke is drawn outward from the layer's edge, so an outset or
    centered one lands partly outside ``bbox``. Drawing it on ``bbox`` itself
    has no room for that part and silently discards it -- for a layer whose
    pixels fill its bounding box, that is the whole stroke (#792). Growing the
    box by the stroke's outward reach gives it somewhere to land.

    An inset stroke lands wholly inside the layer and needs no room, but it is
    still measured from the layer's edge, and on that same layer the edge is
    not in the picture either: every pixel of ``bbox`` is covered, so there is
    nothing to locate a boundary against and no stroke is drawn at all. The
    fixed pixel every style gets on top of its reach is what puts the edge back
    in view (#799).

    An empty ``bbox`` is returned untouched: there is no edge to trace, and
    growing it would place a stroke around the origin.

    A style the descriptor does not state, or states as something other than
    an enum, is measured as the unrecognised style it cannot be told apart
    from -- an outset one, which :py:func:`draw_stroke_effect` then draws it
    as -- rather than raising out of a composite (#826).

    A size above what Photoshop writes is drawn at that limit. Raises
    :class:`ValueError` when the size is not finite or the grown box is over
    the per-axis limit or ``max_alloc_bytes``, which the callers read as an
    unreadable stroke.
    """
    if utils.is_empty(bbox):
        return bbox
    limits = _BANDS.get(_enum(desc, Key.Style), _UNRECOGNISED)
    reach = limits[1]
    # ceil() because a fractional stroke still covers the pixel it falls in.
    # The +1 is the uncovered pixel the edge is measured against.
    size = _stroke_size(desc)
    margin = math.ceil(size * reach) + 1
    grown = (bbox[0] - margin, bbox[1] - margin, bbox[2] + margin, bbox[3] + margin)
    # The size is the file's, so the box it grows is checked before anything is
    # allocated on it. A box that fails is an unreadable stroke to both callers.
    if grown[0] < grown[2] and grown[1] < grown[3]:
        # A gradient paint peaks above the distance field it is drawn under.
        per_pixel = _STROKE_BYTES
        table = 0
        if _enum(desc, Key.PaintType) == Enum.GradientFill:
            per_pixel = max(per_pixel, paint.GRADIENT_FILL_BYTES)
            table = paint.gradient_table_bytes(color_mode, desc)
        width, height = grown[2] - grown[0], grown[3] - grown[1]
        check_pixel_size(
            width,
            height,
            max_alloc_bytes=max_alloc_bytes,
            max_dimension=max_dimension,
            estimated_bytes=width * height * per_pixel + table,
            warn=False,
        )
    return grown


def _nearest(cost: np.ndarray, reach: float) -> None:
    """Lower each ``cost`` to the least ``cost[p]`` plus the distance to ``p``.

    In place, and exact for every ``p`` within ``reach``. A shortest run takes at
    most two kinds of :py:data:`_MOVES`, in either order, and stays in the box
    between its ends. So taking the kinds one after another finds it, each in
    strides that double.
    """
    height, width = cost.shape
    reach = min(reach, height + width)
    buffer = np.empty_like(cost)
    for dy, dx, length in _MOVES:
        left, stride = int(reach / length), 1
        while left > 0:
            count = min(stride, left)
            down, across = count * dy, count * abs(dx)
            if down >= height or across >= width:
                break
            near, far = slice(across, None), slice(width - across)
            if dx < 0:
                near, far = far, near
            here, there = cost[down:, near], cost[: height - down, far]
            moved = buffer[: height - down, : width - across]
            np.add(there, count * length, out=moved)
            np.minimum(here, moved, out=here)
            np.add(here, count * length, out=moved)
            np.minimum(there, moved, out=there)
            left -= count
            stride *= 2


def _signed_distance(
    alpha: np.ndarray, lo: float = -math.inf, hi: float = math.inf
) -> np.ndarray:
    """Distance from each pixel to the mask boundary, negative inside.

    Photoshop reads that boundary off the mask's **coverage**, not off its 0.5
    iso-contour: a pixel at ``alpha`` states that the boundary runs
    ``0.5 - alpha`` from its own centre, and its neighbours measure outward
    from there. That covers a hard edge too, where an opaque pixel puts the
    boundary half a pixel out. On a *feathered* one the two readings diverge
    without limit: a 16 px alpha ramp runs 8 px from the iso-contour at either
    end and half a pixel from the boundary everywhere, so a stroke of any size
    covers all of it. ``effects/feathered-stroke.psd`` and
    ``effects/antialiased-stroke-edge.psd`` are the fixtures this is measured
    against (#799).

    A clear pixel takes the nearest *boundary*, which is not the nearest pixel
    stating one: the offsets span a pixel, so a pixel one further away can win.
    An opaque pixel does the same from the other side.

    The distance is Photoshop's too, which is not the Euclidean one: see
    :py:data:`_MOVES`. The two agree along a straight edge and part around a
    corner (#1240).

    Only the band from ``lo`` to ``hi`` is measured. A pixel outside it gets some
    distance that is outside it too, infinite where no boundary is in reach. A
    mask that is flat at 0 or 1 has no boundary at all, which leaves every band
    empty. A mask flat at a *partial* value is not one of these -- every pixel of
    it states a boundary, so it takes a stroke over all of it.
    """
    height, width = alpha.shape
    distance = np.empty(alpha.shape, dtype=np.float32)
    # A square is measured with the pixels around it that can state a boundary in
    # the band: those less than a pixel past it, as they are at most half a pixel
    # nearer than their centres and the band's ramp is half a pixel more.
    halo = min(math.ceil(min(max(-lo, hi), height + width)), max(height, width))
    side = max(_STROKE_TILE, 4 * halo)
    for top in range(0, height, side):
        for left in range(0, width, side):
            y, x = max(top - halo, 0), max(left - halo, 0)
            part = alpha[y : top + side + halo, x : left + side + halo]
            distance[top : top + side, left : left + side] = _tile_distance(
                part, lo, hi
            )[top - y : top - y + side, left - x : left - x + side]
    return distance


def _tile_distance(alpha: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """:py:func:`_signed_distance` of a mask small enough to take in one go."""
    if alpha.max() <= 0:
        return np.full(alpha.shape, np.inf, dtype=np.float32)
    if alpha.min() >= 1:
        return np.full(alpha.shape, -np.inf, dtype=np.float32)
    near = (0.5 - alpha).astype(np.float32)
    outward = np.where(alpha > 0, near, np.float32(np.inf))
    # Only clear pixels read the outward field, and only opaque ones the inward.
    if hi > 0 and alpha.min() <= 0:
        _nearest(outward, hi + 1.0)
    inward = np.where(alpha < 1, -near, np.float32(np.inf))
    if lo < 0 and alpha.max() >= 1:
        _nearest(inward, 1.0 - lo)
    # A pixel with coverage of its own states its own boundary.
    return np.where(alpha <= 0, outward, np.where(alpha >= 1, -inward, near))


def _distance_band(distance: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Coverage of the band between ``lo`` and ``hi``, antialiased.

    A distance field has unit gradient, so a linear ramp across one pixel is the
    exact area of a pixel cut by a straight edge, and a fractional width is not
    quantized. Where the band's edge curves, the ramp only approximates it.
    """
    return np.clip(hi - distance + 0.5, 0, 1) * np.clip(distance - lo + 0.5, 0, 1)


def draw_stroke_effect(
    viewport: tuple[int, int, int, int],
    shape: np.ndarray,
    desc: Descriptor,
    psd: "PSDProtocol",
) -> tuple[np.ndarray, np.ndarray]:
    """The stroke's paint and the coverage it puts it on."""
    color, coverage, _ = draw_stroke_effect_split(viewport, shape, desc, psd)
    return color, coverage


def draw_stroke_effect_split(
    viewport: tuple[int, int, int, int],
    shape: np.ndarray,
    desc: Descriptor,
    psd: "PSDProtocol",
    anchor: tuple[float, float, float, float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """:py:func:`draw_stroke_effect`, with the coverage split at the boundary.

    A pattern stroke starts its tiling at ``anchor``, or at the viewport's
    top-left without one.

    The third array is the part of the band that falls *inside* the layer,
    which is what the band's two halves are composited differently: the inside
    paints over the layer and knocks out what it covers, the rest paints beside
    it (#846). An inset band is wholly inside and an outset one wholly outside;
    only a centered stroke has both.

    The split is a share of the band rather than two bands drawn separately, so
    the two always sum to what :py:func:`draw_stroke_effect` returns. Drawn
    separately they would not: ``_distance_band`` multiplies the two
    edges' ramps, which is the area of a pixel cut by a straight edge only
    while the band is at least a pixel wide, and halving a band halves both
    halves' widths.

    The two can be views of one array, since an inset band is the whole of the
    coverage; both are read and neither is written to.
    """
    logger.debug("Stroke effect has limited support")
    height, width = viewport[3] - viewport[1], viewport[2] - viewport[0]
    if not isinstance(shape, np.ndarray):
        shape = np.full((height, width, 1), shape, dtype=np.float32)

    paint_type = _enum(desc, Key.PaintType)
    if paint_type == Enum.SolidColor:
        color, _ = paint.draw_solid_color_fill(viewport, psd.color_mode, desc)
        if color is None:
            color = np.ones((height, width, 1))
    elif paint_type == Enum.Pattern:
        color, _ = paint.draw_pattern_fill(viewport, psd, desc, anchor)
        if color is None:
            color = np.ones((height, width, 1))
    elif paint_type == Enum.GradientFill:
        # The ramp spans the stroke, not the pixel stroke_bbox() adds around it,
        # except that an inside stroke's ramp takes that pixel in.
        spare = 0 if _enum(desc, Key.Style) == Enum.InsetFrame else 1
        left, top, right, bottom = viewport
        box = (left + spare, top + spare, right - spare, bottom - spare)
        color, _ = paint.draw_gradient_fill(viewport, psd.color_mode, desc, box)
        if color is None:
            color = np.ones((height, width, 1))
    else:
        logger.warning("No fill specification found.")
        color = np.ones((height, width, 1))

    # Note: current implementation is purely image-based.
    # For layers with path objects, this should be based on drawing.

    style = _enum(desc, Key.Style)
    size = _stroke_size(desc)

    # A stroke of no width draws nothing, and the band has to be told so: it
    # would otherwise paint a quarter of a pixel wherever the boundary falls
    # exactly on a pixel centre. Photoshop will not author a 0 px stroke, but
    # a descriptor can carry one.
    if size <= 0.0:
        return (
            color,
            np.zeros((height, width, 1), dtype=np.float32),
            np.zeros((height, width, 1), dtype=np.float32),
        )

    # A stroke is a band in the layer's signed distance field, which is exact
    # on a hard-edged mask and needs no pen to quantize the radius to a whole
    # pixel. All three positions are the same band read off a different
    # anchor, inset included: Photoshop measures it from the same boundary as
    # the other two (#799). Nor does an inset band need clamping to the layer to stay inside
    # it: on a pixel the boundary cuts, the band already comes out equal to
    # that pixel's own coverage, feathered masks included.
    #
    # A position the descriptor states as something else, or does not state at
    # all, takes the outset band (#799). That leaves it indistinguishable from
    # a stated outset stroke, which is why it says so in the log rather than
    # only in the canvas stroke_bbox() reserved for it.
    limits = _BANDS.get(style)
    if limits is None:
        logger.debug("Unrecognised stroke position %r; drawing it as outset", style)
        limits = _UNRECOGNISED
    lo, hi = limits[0] * size, limits[1] * size
    distance = _signed_distance(shape[:, :, 0], lo, hi)
    coverage = _distance_band(distance, lo, hi)
    if hi <= 0.0:
        inside = coverage
    elif lo >= 0.0:
        inside = np.zeros_like(coverage)
    else:
        within = _distance_band(distance, lo, 0.0)
        beyond = _distance_band(distance, 0.0, hi)
        inside = coverage * divide(within, within + beyond, fill=0.0)
    return color, np.expand_dims(coverage, 2), np.expand_dims(inside, 2)


# How wide a gaussian stands in for the blur Photoshop gives a drop shadow of a
# given size. Photoshop's blur is its own, so this is fitted against the drop
# shadows its preview renders in the fixture corpus, not derived.
_SHADOW_SIGMA_PER_SIZE = 0.45

# The narrowest glow range drawn, in percent, which keeps the gain finite.
_MIN_GLOW_RANGE = 1.0

# How steeply spread stretches the coverage of a silhouette before growing it,
# so that a faint feathered tail counts as nearly solid. Photoshop's is not
# known; this is fitted against the feathered cells of the spread fixture.
_SPREAD_GAIN = 128.0

# How many coverage levels spread grows a silhouette at, at most. A silhouette
# with no more distinct coverages than this is grown at each of them, so none
# is rounded to another; one with more, an antialiased or feathered one, is
# grown at this many of its own, spaced evenly between its lowest and highest.
_SPREAD_LEVELS = 16

# Distance-transform pixels spread may spend on one silhouette, so the levels
# fall with the canvas and a large layer costs no more than a small one. The
# floor keeps a coverage's grown fringe within one level interval,
# 1 / (_SPREAD_MIN_LEVELS - 1) of the range, of a full grey dilation's.
_SPREAD_PIXELS = 1 << 24
_SPREAD_MIN_LEVELS = 8


def _shadow_offset(distance: float, angle: float) -> tuple[float, float]:
    """How far a shadow is cast, as ``(dx, dy)`` in image coordinates.

    ``angle`` is where the light comes *from*, counter-clockwise from the
    positive x axis, so the shadow falls the opposite way; image rows run
    down, which is why a light at 90 degrees casts the shadow down.

    Rounded to a millionth of a pixel so that a light straight overhead or
    level casts exactly along the axis: ``cos(90)`` is 6e-17 rather than 0,
    and a canvas measured off that would take an extra column on one side
    at some positions and not at others.
    """
    theta = math.radians(angle)
    return (
        round(-distance * math.cos(theta), 6),
        round(distance * math.sin(theta), 6),
    )


def _shadow_margin(size: float) -> int:
    """How far past a silhouette its shadow's canvas runs, before the offset."""
    return math.ceil(min(max(size, 0.0), _MAX_SHADOW_SIZE)) + 2


def drop_shadow_move(
    distance: float,
    angle: float,
    size: float,
    viewport: tuple[int, int, int, int],
) -> tuple[int, int]:
    """The whole pixels between where a silhouette is read and its shadow lands.

    ``(0, 0)`` while the viewport and the viewport moved back against the
    offset, each grown by the shadow's margin, meet: one canvas holds both.
    Once they are apart, the offset's whole pixels, so that
    :py:func:`drop_shadow_bbox` sizes a canvas around the second alone and
    the result of :py:func:`draw_drop_shadow` belongs on that canvas moved by
    this much.
    """
    dx, dy = _shadow_offset(distance, angle)
    margin = _shadow_margin(size)
    left, top, right, bottom = viewport
    if abs(dx) <= right - left + 2 * margin and abs(dy) <= bottom - top + 2 * margin:
        return (0, 0)
    return (math.floor(dx), math.floor(dy))


def drop_shadow_bbox(
    bbox: tuple[int, int, int, int],
    distance: float,
    angle: float,
    size: float,
    viewport: tuple[int, int, int, int] | None = None,
    spread: float = 0.0,
    max_alloc_bytes: AllocBudget | None = None,
    max_dimension: int | None = None,
    distance_field: bool = False,
) -> tuple[int, int, int, int]:
    """The canvas :py:func:`draw_drop_shadow` needs to draw a shadow on.

    ``bbox`` grown by the shadow's size on every side and by its offset on
    the side it is cast to. It is the box the silhouette is read on, before
    it is moved, so it has to hold that too. The two pixels added on top are
    the antialiased fringe spread leaves, and the one the offset's
    interpolation can spill into.

    With a ``viewport``, the box is cut to the part that can reach it: the
    viewport and the viewport moved back against the offset, grown by the same
    margin. Nothing outside lands in the viewport, so a huge size or distance
    does not allocate a canvas for it. Where those two are apart, as
    :py:func:`drop_shadow_move` tells, the box is cut to the second alone, so
    the gap between them takes no canvas either. The result may be empty. Raises
    :class:`ValueError` when that canvas is over the per-axis limit or
    ``max_alloc_bytes``, which the caller reads as an unreadable shadow.

    An empty ``bbox`` is returned untouched, as :py:func:`stroke_bbox` does:
    there is no silhouette to cast.
    """
    if utils.is_empty(bbox):
        return bbox
    dx, dy = _shadow_offset(distance, angle)
    margin = _shadow_margin(size)
    grown = (
        math.floor(bbox[0] + min(dx, 0.0)) - margin,
        math.floor(bbox[1] + min(dy, 0.0)) - margin,
        math.ceil(bbox[2] + max(dx, 0.0)) + margin,
        math.ceil(bbox[3] + max(dy, 0.0)) + margin,
    )
    if viewport is None:
        return grown
    left, top, right, bottom = viewport
    # One box holds the viewport and the viewport moved back against the offset
    # while they meet, and the moved one alone once they are apart.
    if drop_shadow_move(distance, angle, size, viewport) == (0, 0):
        low_x, low_y = max(dx, 0.0), max(dy, 0.0)
        high_x, high_y = min(dx, 0.0), min(dy, 0.0)
    else:
        low_x = high_x = dx
        low_y = high_y = dy
    reach = (
        math.floor(left - low_x) - margin,
        math.floor(top - low_y) - margin,
        math.ceil(right - high_x) + margin,
        math.ceil(bottom - high_y) + margin,
    )
    clipped = (
        max(grown[0], reach[0]),
        max(grown[1], reach[1]),
        min(grown[2], reach[2]),
        min(grown[3], reach[3]),
    )
    if utils.is_empty(clipped):
        return (0, 0, 0, 0)
    width, height = clipped[2] - clipped[0], clipped[3] - clipped[1]
    per_pixel = (
        _STROKE_BYTES
        if distance_field or (spread > 0.0 and size > 0.0)
        else _SHADOW_BYTES
    )
    check_pixel_size(
        width,
        height,
        max_alloc_bytes=max_alloc_bytes,
        max_dimension=max_dimension,
        estimated_bytes=width * height * per_pixel,
        warn=False,
    )
    return clipped


def _spread(alpha: np.ndarray, grow: float) -> np.ndarray:
    """``alpha`` grown by ``grow`` pixels, keeping the coverage it grows.

    A grey dilation by a disc: every pixel takes the highest coverage within
    ``grow`` of it, so a half-covered silhouette grows into a half-covered
    matte rather than an opaque one. It is taken a coverage level at a time,
    each level a binary silhouette grown along its distance transform with
    the edge antialiased, and the levels summed, each weighted by the step
    in coverage it stands for. Growing the one silhouette ``alpha >= 0.5``
    instead stepped from nothing to opaque across that threshold.

    The levels are the silhouette's own coverages: all of them when it has
    few, which rounds none and costs a binary silhouette a single transform.
    With more, they are the lowest of its coverages at or above each of that
    many evenly spaced values between its lowest and highest (fewer on a large
    canvas, to bound the time), so a coverage
    grows at a level less than one space below it, and the grown fringe is
    never more than a space under a full grey dilation's. The spacing
    follows wherever the coverage lies: a feather that never passes 5% is
    grown in steps of a fifteenth of 5%.
    """
    from scipy.ndimage import distance_transform_edt  # type: ignore[import-untyped]  # noqa: PLC0415

    budget = min(
        _SPREAD_LEVELS, max(_SPREAD_MIN_LEVELS, _SPREAD_PIXELS // max(alpha.size, 1))
    )
    levels = np.unique(alpha[alpha > 0.0])
    if levels.size > budget:
        spaced = np.linspace(levels[0], levels[-1], budget)
        picks = np.searchsorted(levels, spaced, side="left")
        levels = np.unique(levels[np.minimum(picks, levels.size - 1)])
    grown = np.zeros(alpha.shape, dtype=np.float32)
    reach = grown
    previous: np.ndarray | None = None
    below = 0.0
    for level in levels:
        inside = alpha >= level
        if not inside.any():
            break  # The levels only shrink from here.
        # Consecutive levels no pixel falls between are one silhouette, and
        # share its transform.
        if previous is None or not np.array_equal(inside, previous):
            if inside.all():
                reach = np.ones(alpha.shape, dtype=np.float32)
            else:
                # Half a pixel past the centre of the nearest pixel inside.
                # Euclidean, unlike a stroke's distance.
                outside = distance_transform_edt(~inside).astype(np.float32)
                reach = np.clip(grow + 1.0 - outside, 0.0, 1.0)
            previous = inside
        grown += (float(level) - below) * reach
        below = float(level)
    return np.maximum(alpha, grown)


def draw_drop_shadow(
    viewport: tuple[int, int, int, int],
    shape: np.ndarray,
    *,
    distance: float,
    angle: float,
    size: float,
    spread: float,
    moved: tuple[int, int] = (0, 0),
) -> np.ndarray:
    """The coverage a drop shadow casts from ``shape``, on ``viewport``.

    ``shape`` is the layer's silhouette on the same canvas, which
    :py:func:`drop_shadow_bbox` sizes. The result is ``(height, width, 1)``;
    the caller tints it, knocks the layer out of it and composites it.
    ``moved``, from :py:func:`drop_shadow_move`, is the part of the offset the
    caller applies by placing the result that far from ``shape``'s canvas.

    ``spread`` is a percentage of ``size``, which is how Photoshop's dialog
    states it, even though the descriptor labels the value in pixels. It
    *grows* the silhouette before the blur, and the blur takes what is left
    of ``size``, so a shadow turns hard-edged at 100%. Coverage is stretched
    steeply first, so a feathered edge spreads from where it is faintest.
    (The same key shrinks the silhouette of an inner shadow, where the dialog
    calls it choke.)

    The blur is cut off at that remaining radius, rounded to a whole pixel,
    so the shadow reaches at most a pixel or two past ``size`` from the
    silhouette, and the canvas :py:func:`drop_shadow_bbox` asks for holds all
    of it; a gaussian left to its default reach runs on past both. Both
    filters treat what lies past the canvas as empty, since nothing outside
    it casts a shadow. The default for a blur is to reflect the edge instead,
    which doubles back any coverage that reaches it.

    A parameter that is not finite raises ``ValueError``: NaN passes through
    every step here without complaint, and one NaN in the coverage spreads to
    the whole canvas it is composited on.
    """
    if not HAS_SCIPY:
        raise ImportError(
            "Drop shadow effects require: scipy\n\n"
            "Install with:\n"
            "    pip install 'psd-tools[composite]'\n"
            "Or:\n"
            "    pip install scipy"
        )
    from scipy import ndimage  # type: ignore[import-untyped]  # noqa: PLC0415

    if not all(math.isfinite(value) for value in (distance, angle, size, spread)):
        raise ValueError(
            "Drop shadow parameters must be finite: distance=%r angle=%r "
            "size=%r spread=%r" % (distance, angle, size, spread)
        )
    alpha = shape[:, :, 0].astype(np.float32)
    size = min(max(float(size), 0.0), _MAX_SHADOW_SIZE)
    grow = size * min(max(float(spread), 0.0), 100.0) / 100.0
    if grow > 0.0 and alpha.any():
        alpha = _spread(np.minimum(alpha * _SPREAD_GAIN, 1.0), grow)
    radius = size - grow
    sigma = radius * _SHADOW_SIGMA_PER_SIZE
    if sigma > 1e-3:
        alpha = ndimage.gaussian_filter(
            alpha, sigma, mode="constant", cval=0.0, truncate=radius / sigma
        )
    dx, dy = _shadow_offset(distance, angle)
    dx, dy = dx - moved[0], dy - moved[1]
    if dx or dy:
        alpha = ndimage.shift(alpha, (dy, dx), order=1, mode="constant", cval=0.0)
    return np.clip(alpha, 0.0, 1.0)[:, :, None]


def _precise_glow(shape: np.ndarray, size: float, spread: float) -> np.ndarray:
    """Half the coverage of a Precise glow: a linear ramp over the distance."""
    if not HAS_SCIPY:
        raise ImportError(
            "Outer glow effects require: scipy\n\n"
            "Install with:\n"
            "    pip install 'psd-tools[composite]'"
        )
    from scipy.ndimage import distance_transform_edt  # type: ignore[import-untyped]  # noqa: PLC0415

    if not all(math.isfinite(value) for value in (size, spread)):
        raise ValueError(
            "Outer glow parameters must be finite: size=%r spread=%r" % (size, spread)
        )
    size = min(max(float(size), 0.0), _MAX_SHADOW_SIZE)
    grow = size * min(max(float(spread), 0.0), 100.0) / 100.0
    touched = shape[:, :, 0] > 0.0
    if not touched.any():
        return np.zeros(shape.shape, dtype=np.float32)
    distance = distance_transform_edt(~touched).astype(np.float32)
    ramp = 1.0 - np.maximum(distance - grow, 0.0) / (size - grow + 1.0)
    return (np.clip(ramp, 0.0, 1.0) * np.float32(0.5))[:, :, None]


def draw_outer_glow(
    viewport: tuple[int, int, int, int],
    shape: np.ndarray,
    *,
    size: float,
    spread: float,
    range_: float = 50.0,
    precise: bool = False,
) -> np.ndarray:
    """The coverage an outer glow casts around ``shape``, on ``viewport``.

    A glow is a shadow with no offset whose blur is scaled by ``100 / range_``,
    so the default range of 50% doubles it and a narrower range saturates it
    closer to the silhouette. ``size`` and ``spread`` mean what they do in
    :py:func:`draw_drop_shadow`, and the canvas :py:func:`drop_shadow_bbox`
    sizes for a shadow with no distance holds the glow. The caller tints it and
    knocks the layer out of it.

    ``precise`` is the Precise technique: the coverage falls off linearly with
    the distance from the nearest pixel the layer touches, over what ``spread``
    leaves of ``size``, where the default Softer technique blurs. Size the
    canvas with ``distance_field=True``.

    A parameter that is not finite raises ``ValueError``.
    """
    if not math.isfinite(range_):
        raise ValueError("Outer glow range must be finite: range=%r" % range_)
    if precise:
        coverage = _precise_glow(shape, size, spread)
    else:
        coverage = draw_drop_shadow(
            viewport, shape, distance=0.0, angle=0.0, size=size, spread=spread
        )
    gain = 100.0 / min(max(float(range_), _MIN_GLOW_RANGE), 100.0)
    return np.minimum(coverage * np.float32(gain), np.float32(1.0))
