"""Vector shapes and path operations for compositing."""

import logging
from collections.abc import Generator
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image

from psd_tools.api.utils import check_pixel_size, dimension_limit
from psd_tools.composite import scanline
from psd_tools.composite._compat import require_aggdraw
from psd_tools.constants import StrokeAlignment
from psd_tools.psd.vector import Knot, _pixel_coordinate
from psd_tools.terminology import Unit

if TYPE_CHECKING:
    from psd_tools.api.layers import Layer

logger = logging.getLogger(__name__)


_POINTS_PER_INCH = 72.0


def stroke_width_px(desc: Any) -> float:
    """A stroke descriptor's line width in pixels, 1.0 if it records none.

    A width in points is scaled by the stroke's own ``strokeStyleResolution``
    (pixels per inch); any other unit is taken as pixels already.
    """
    raw = desc.get("strokeStyleLineWidth", 1.0)
    width = float(raw)
    if getattr(raw, "unit", None) is Unit.Points:
        resolution = float(desc.get("strokeStyleResolution", _POINTS_PER_INCH))
        width *= resolution / _POINTS_PER_INCH
    return width


def draw_vector_mask(
    layer: "Layer", viewport: tuple[int, int, int, int] | None = None
) -> np.ndarray:
    """
    Draw a vector mask.

    ``viewport`` is the region to rasterize onto, defaulting to the document
    canvas. A stroke effect asks for the box it draws on instead, which may
    reach outside the canvas: the path is placed in document coordinates
    either way, so what falls outside the canvas is real coverage rather than
    something to be clipped away (#804).

    The coverage is the area of the path inside each pixel, computed by
    :py:mod:`psd_tools.composite.scanline`. Filling needs no aggdraw.
    """
    return _draw_path(layer, brush={"color": 255}, viewport=viewport)


# The two positions that put the stroke to one side of the path. A stroke that
# names neither -- the third position, something no version of Photoshop wrote,
# or nothing at all -- is drawn centred, the only position not biased in or out.
_SIDED = (StrokeAlignment.INNER, StrokeAlignment.OUTER)
# What separates a pixel the path really does clip from one the fill
# rasterizer only rounded onto; see where it is used, in ``draw_stroke``.
_ROUNDING = 1e-9
# The same, for a pixel the path covers whole: the rasterizer reports one a
# float32 step or two short of 1.0, which an exact test calls outside.
_FULL_ROUNDING = 1e-5
# How far the pen reaches from the path it follows, in half-widths. A right-angle
# corner is mitred out to sqrt(2); a sharper one reaches further and is cut here.
_MITER_REACH = 1.5
# Per padded pixel, what ``_silhouette_distance`` peaks at: two float64 distance
# fields and the one they are merged into, with scipy's own temporaries, over
# the fill and its masks.
_NEAR_SILHOUETTE_BYTES = 48
# Per viewport pixel, the stroke colour the caller still holds (RGBA float32).
_RETAINED_COLOR_BYTES = 16
# Per viewport pixel, what ``draw_stroke`` holds while it repairs a band: the
# outline and the fill (float32 each), the gate, and the inside mask.
_STROKE_LIVE_BYTES = 13
# Slack on a distance to the silhouette, measured from a pixel-resolution edge.
_BOUNDARY_MARGIN = 1.0
_RIDGE_DROP = 0.5


@require_aggdraw
def draw_stroke(
    layer: "Layer",
    viewport: tuple[int, int, int, int] | None = None,
    path: np.ndarray | None = None,
) -> np.ndarray:
    """
    Draw a stroke.

    ``viewport`` is the region to rasterize onto, defaulting to the document
    canvas. The compositor asks for the box it is compositing on, which need
    not start at the origin and may reach outside the canvas: the path is
    placed in document coordinates either way, so the stroke lands where the
    fill it outlines already is, and the part of it that falls off the canvas
    is real coverage rather than something to be clipped away (#807).

    ``path`` is the layer's :py:func:`draw_vector_mask` on ``viewport``, for a
    caller that has it already.

    A stroke sits on the side of the path its ``strokeStyleLineAlignment``
    names. A pen is only ever drawn centred on the line it follows, so an
    inner or an outer stroke is drawn at twice the width and clipped to one
    side -- the same workaround SVG and CSS use, neither being able to state
    an alignment either (#854).

    The pen is one outline filled by the even-odd rule, so where the shape is
    thinner than the doubled width it overlaps itself and cancels. An inner
    stroke is therefore also painted solid wherever the distance to the
    boundary is within the width (#890); an outer stroke is not.

    The pen follows each input path, so it is kept to the neighbourhood of the
    combined shape's boundary, which is where Photoshop strokes (#889).

    Requires aggdraw, which draws the pen. Only a stroke does; a fill is
    rasterized by :py:mod:`psd_tools.composite.scanline`.
    """
    if layer.stroke is None:
        raise ValueError("Layer stroke is required to draw a stroke.")
    desc = layer.stroke.low_level
    # _CAP = {
    #     'strokeStyleButtCap': 0,
    #     'strokeStyleSquareCap': 1,
    #     'strokeStyleRoundCap': 2,
    # }
    # _JOIN = {
    #     'strokeStyleMiterJoin': 0,
    #     'strokeStyleRoundJoin': 2,
    #     'strokeStyleBevelJoin': 3,
    # }
    width = stroke_width_px(desc)
    # linejoin = desc.get('strokeStyleLineJoinType', None)
    # linejoin = linejoin.enum if linejoin else 'strokeStyleMiterJoin'
    # linecap = desc.get('strokeStyleLineCapType', None)
    # linecap = linecap.enum if linecap else 'strokeStyleButtCap'
    # miterlimit = desc.get('strokeStyleMiterLimit', 100.0) / 100.
    # aggdraw >= 1.3.12 will support additional params.
    alignment = layer.stroke.line_alignment
    sided = alignment in _SIDED
    pen: dict[str, int | float] = {
        "color": 255,
        "width": 2.0 * width if sided else width,
        # 'linejoin': _JOIN.get(linejoin, 0),
        # 'linecap': _CAP.get(linecap, 0),
        # 'miterlimit': miterlimit,
    }
    inner = alignment is StrokeAlignment.INNER
    radius = float(pen["width"]) / 2.0 * _MITER_REACH
    near = _near_silhouette(layer, radius, viewport)
    outline = _draw_path(layer, pen=pen, viewport=viewport, near=near)
    if not sided:
        return outline

    # Which side of the path a pixel is on, not how much of it the fill
    # covers: the shape's antialiased edge is already in the layer alpha the
    # stroke is composited onto, and multiplying by coverage here would count
    # it a second time. A pixel the path only clips still counts as inside it,
    # and as outside it too -- the band runs up to the boundary from either
    # side, and that pixel is where the boundary is.
    #
    # Sided above the fill rasterizer's own rounding rather than above zero,
    # since it reports a trace of coverage on pixels whole pixels away from
    # the path and an exact comparison would hand one of those the full width
    # of the pen. ``_ROUNDING`` sits in the gap between that trace and the
    # smallest coverage a path really does state.
    fill = draw_vector_mask(layer, viewport) if path is None else path
    inside = fill > _ROUNDING if inner else fill < 1.0 - _FULL_ROUNDING
    if inner:
        outline = _solid_inner_band(layer, outline, width, viewport, near)
    return outline * inside


def can_bury_arcs(layer: "Layer") -> bool:
    """Whether a stroke of ``layer`` is gated: one closed subpath has no other to bury it."""
    assert layer.vector_mask is not None
    return sum(1 for subpath in layer.vector_mask.paths if subpath.is_closed()) >= 2


def _near_silhouette(
    layer: "Layer", radius: float, viewport: tuple[int, int, int, int] | None
) -> np.ndarray | None:
    """
    Pixels within ``radius`` of the boundary of the shape the paths combine to.

    Keeping the pen to this neighbourhood drops the arcs one path buries inside
    another (#889). ``None`` when there is nothing to bury or no scipy, which
    leaves every arc stroked.
    """
    if not can_bury_arcs(layer):
        return None
    distance = _silhouette_distance(layer, radius, viewport)
    if distance is None:
        return None
    return (distance <= radius + _BOUNDARY_MARGIN).astype(np.float32)[:, :, None]


def _solid_inner_band(
    layer: "Layer",
    outline: np.ndarray,
    width: float,
    viewport: tuple[int, int, int, int] | None,
    near: np.ndarray | None = None,
) -> np.ndarray:
    """
    Make solid, in place, every ``outline`` pixel wholly within ``width`` of the boundary.

    The doubled pen cancels itself where the shape is thinner than it (#890);
    the pen keeps the band's own edge. Nothing outside the layer's box is
    inside the shape, so only that part of the viewport is measured. The fill
    closes an open subpath that the pen leaves open, so only closed subpaths
    state a boundary to repair. The repair stays within ``near``, the gate that
    drops the arcs a path buries (#889).
    """
    if viewport is None:
        viewport = layer._psd.viewbox
    left, top, right, bottom = layer.bbox
    box = (
        max(viewport[0], left),
        max(viewport[1], top),
        min(viewport[2], right),
        min(viewport[3], bottom),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return outline
    held = (
        (viewport[2] - viewport[0])
        * (viewport[3] - viewport[1])
        * (_RETAINED_COLOR_BYTES + _STROKE_LIVE_BYTES)
    )
    # One pixel more on every side, for the neighbours of an edge pixel.
    halo = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
    try:
        distance = _silhouette_distance(layer, width, halo, held, closed_only=True)
    except ValueError:
        # The repair is optional, so a budget it cannot fit leaves the pen alone.
        return outline
    if distance is None:
        return outline
    # A pixel whose centre is ``d`` from the nearest outside centre spans
    # depths ``d - 1`` to ``d``, so the band covers all of it up to ``d == width``
    # and a falling share beyond. On a ridge, where opposing boundaries meet,
    # each neighbour a full step shallower contributes the straight share.
    # A smaller drop along a curved boundary contributes less.
    d = distance[1:-1, 1:-1]
    # A weak maximum is a slanted corner, not a ridge, and keeps the pen's coverage.
    gap = d - _RIDGE_DROP
    # Reused scratch buffers keep the peak near that of the straight share.
    ridge_share = np.full_like(d, -1.0)
    fronts = np.empty_like(d)
    back = np.empty_like(d)
    ridge = np.empty(d.shape, dtype=bool)
    other = np.empty(d.shape, dtype=bool)
    for first, second in (
        (distance[:-2, 1:-1], distance[2:, 1:-1]),
        (distance[1:-1, :-2], distance[1:-1, 2:]),
    ):
        np.greater_equal(gap, first, out=ridge)
        np.greater_equal(gap, second, out=other)
        ridge &= other
        np.subtract(width, first, out=fronts)
        np.clip(fronts, 0.0, 1.0, out=fronts)
        np.subtract(width, second, out=back)
        np.clip(back, 0.0, 1.0, out=back)
        fronts += back
        np.maximum(ridge_share, fronts, out=ridge_share, where=ridge)
    del gap, back, ridge, other
    share = np.subtract(width + 1.0, d, out=fronts)
    np.copyto(share, ridge_share, where=ridge_share >= 0)
    del ridge_share
    solid = np.clip(share, 0.0, 1.0, out=share)[:, :, None]
    if near is not None:
        solid = (
            solid
            * near[
                box[1] - viewport[1] : box[3] - viewport[1],
                box[0] - viewport[0] : box[2] - viewport[0],
            ]
        )
    rows = slice(box[1] - viewport[1], box[3] - viewport[1])
    cols = slice(box[0] - viewport[0], box[2] - viewport[0])
    outline[rows, cols] = np.maximum(outline[rows, cols], solid)
    return outline


def _silhouette_distance(
    layer: "Layer",
    radius: float,
    viewport: tuple[int, int, int, int] | None,
    held_bytes: int | None = None,
    closed_only: bool = False,
) -> np.ndarray | None:
    """
    Distance from each viewport pixel to the boundary of the combined shape.

    Photoshop strokes that silhouette, but a pen follows each input path, so an
    arc one path buries inside another would be stroked too (#889). Only
    distances within ``radius`` are reliable. ``None`` when the shape is empty
    or there is no scipy; ``inf`` throughout when the shape covers the viewport.
    ``held_bytes`` is what the caller holds meanwhile, by default the colour of
    each viewport pixel. ``closed_only`` leaves out the open subpaths, whose
    implicit closing edge the fill would otherwise take for a boundary.

    A pixel is inside at any coverage, so a component thinner than a pixel still
    has a boundary; the margin on ``radius`` absorbs the fringe it adds.
    """
    try:
        from scipy.ndimage import (  # type: ignore[import-untyped]  # noqa: PLC0415
            distance_transform_edt,
        )
    except ImportError:
        return None

    if viewport is None:
        viewport = layer._psd.viewbox
    # A boundary just outside the viewport still bounds the band inside it, but
    # none lies beyond the layer's own box, so a wide stroke need not look further.
    reach = int(np.ceil(radius + _BOUNDARY_MARGIN))
    left, top, right, bottom = layer.bbox
    padded = (
        max(viewport[0] - reach, min(viewport[0], left - 1)),
        max(viewport[1] - reach, min(viewport[1], top - 1)),
        min(viewport[2] + reach, max(viewport[2], right + 1)),
        min(viewport[3] + reach, max(viewport[3], bottom + 1)),
    )
    width, height = padded[2] - padded[0], padded[3] - padded[1]
    if held_bytes is None:
        held_bytes = (
            (viewport[2] - viewport[0])
            * (viewport[3] - viewport[1])
            * _RETAINED_COLOR_BYTES
        )
    check_pixel_size(
        width,
        height,
        1,
        layer._psd._max_alloc_bytes,
        estimated_bytes=width * height * _NEAR_SILHOUETTE_BYTES + held_bytes,
        warn=False,
        max_dimension=dimension_limit(layer._psd.version),
    )
    mask = (
        _draw_path(layer, brush={"color": 255}, viewport=padded, closed_only=True)
        if closed_only
        else draw_vector_mask(layer, padded)
    )
    inside = mask[:, :, 0] > _FULL_ROUNDING
    # ``distance_transform_edt`` measures to a phantom feature off the array
    # corner when there is no zero to measure to. An empty mask states no boundary
    # to follow; one that is covered throughout has none in reach.
    if not inside.any():
        return None
    if inside.all():
        return np.full((viewport[3] - viewport[1], viewport[2] - viewport[0]), np.inf)
    distance = np.where(
        inside, distance_transform_edt(inside), distance_transform_edt(~inside)
    )
    return distance[
        viewport[1] - padded[1] : distance.shape[0] - (padded[3] - viewport[3]),
        viewport[0] - padded[0] : distance.shape[1] - (padded[2] - viewport[2]),
    ]


def _draw_path(
    layer: "Layer",
    brush: dict[str, int | float] | None = None,
    pen: dict[str, int | float] | None = None,
    viewport: tuple[int, int, int, int] | None = None,
    near: np.ndarray | None = None,
    closed_only: bool = False,
) -> np.ndarray:
    """
    Rasterize a layer's vector mask, filled by ``brush`` and outlined by ``pen``.

    ``near`` limits the outline of a closed subpath to where it is nonzero; see
    :py:func:`_near_silhouette`. ``closed_only`` fills the closed subpaths alone.

    A mask with an initial fill rule and no path of its own reveals all, so
    the plane starts out covered -- but only for a brush. The seed describes a
    *fill*, and a pen over zero paths has no outline to draw, so seeding it
    would cover the whole viewport with a stroke that has no shape (#823). The
    ``first and brush`` fill-rule inversions below are gated for the same
    reason.

    A brush is filled by :py:mod:`psd_tools.composite.scanline` and needs no
    aggdraw; only a pen does.
    """
    if layer.vector_mask is None:
        raise ValueError("Layer does not have a vector mask.")
    if viewport is None:
        viewport = layer._psd.viewbox
    width, height = viewport[2] - viewport[0], viewport[3] - viewport[1]
    doc_size = (layer._psd.width, layer._psd.height)
    color = 0
    if (
        brush
        and layer.vector_mask.initial_fill_rule
        and len(layer.vector_mask.paths) == 0
    ):
        color = 1
    mask = np.full((height, width, 1), color, dtype=np.float32)

    # Group merged path components.
    paths: list[list] = []
    for subpath in layer.vector_mask.paths:
        # -1 merges into the previous component; a leading one has none.
        if subpath.operation == -1 and paths:
            paths[-1].append(subpath)
        else:
            paths.append([subpath])

    # Apply shape operation.
    first = True
    for subpath_list in paths:
        # A component with no closed subpath has nothing to fill, and its
        # operation must not run on the empty plane.
        if closed_only and not any(x.is_closed() for x in subpath_list):
            continue
        plane = _draw_subpath(
            subpath_list, viewport, doc_size, brush, pen, near, closed_only
        )
        assert mask.shape == (height, width, 1)
        assert plane.shape == mask.shape

        op = subpath_list[0].operation
        if op == -1:  # A leading merge has nothing to merge into; take it as a union.
            op = 1
        if op == 0:  # Exclude = Union - Intersect.
            mask = mask + plane - 2 * mask * plane
        elif op == 1:  # Union (Combine).
            mask = mask + plane - mask * plane
        elif op == 2:  # Subtract.
            if first and brush:
                mask = 1 - mask
            mask = np.maximum(0, mask - plane)
        elif op == 3:  # Intersect.
            if first and brush:
                mask = 1 - mask
            mask = mask * plane
        first = False

    return np.minimum(1, np.maximum(0, mask))


def _draw_subpath(
    subpath_list: list,
    viewport: tuple[int, int, int, int],
    doc_size: tuple[int, int],
    brush: dict[str, int | float] | None,
    pen: dict[str, int | float] | None,
    near: np.ndarray | None = None,
    closed_only: bool = False,
) -> np.ndarray:
    """
    Rasterize one merged path component, filled by ``brush``, outlined by ``pen``.

    The two are drawn by different machinery and composited the way aggdraw
    composited them when it drew both: an outline paints over the fill it
    already laid down.
    """
    width, height = viewport[2] - viewport[0], viewport[3] - viewport[1]
    # Counted once here rather than in each of the two below, which would
    # report the same empty subpath twice over when both are asked for.
    drawable = []
    for subpath in subpath_list:
        count = sum(isinstance(x, Knot) for x in subpath)
        if count <= 1:
            logger.warning("not enough knots: %d", count)
        else:
            drawable.append(subpath)

    plane = np.zeros((height, width, 1), dtype=np.float32)
    if brush:
        filled = [x for x in drawable if x.is_closed()] if closed_only else drawable
        if filled:
            plane = _fill_subpath(filled, viewport, doc_size)
    if pen:
        closed = [subpath for subpath in drawable if subpath.is_closed()]
        outline = plane * 0
        if closed:
            outline = _stroke_subpath(closed, viewport, doc_size, pen)
            if near is not None:
                outline = outline * near
        # An open subpath bounds no area, so it has no silhouette to follow.
        opened = [subpath for subpath in drawable if not subpath.is_closed()]
        if opened:
            outline = np.maximum(
                outline, _stroke_subpath(opened, viewport, doc_size, pen)
            )
        plane = plane + outline - plane * outline
    return plane


def _fill_subpath(
    subpath_list: list,
    viewport: tuple[int, int, int, int],
    doc_size: tuple[int, int],
) -> np.ndarray:
    """
    Area of the path inside each pixel of ``viewport``.

    The subpaths of one merged component are rasterized together rather than
    one at a time. They are a single path, filled by the even-odd rule -- the
    one PSD uses -- so a subpath inside another cuts a hole in it whichever
    way it winds. Drawn separately and unioned, that hole is filled in (#844).
    """
    origin = np.array([viewport[0], viewport[1]], dtype=np.float64)
    polylines = [
        _flatten_subpath(subpath, *doc_size) - origin for subpath in subpath_list
    ]
    coverage = scanline.fill_coverage(
        polylines, viewport[2] - viewport[0], viewport[3] - viewport[1]
    )
    return np.expand_dims(coverage, 2)


def _point_in_pixels(
    point: tuple[float, float], width: int, height: int
) -> tuple[float, float]:
    """Convert a (y, x) knot to (x, y) for both fill and stroke."""
    return _pixel_coordinate(point[1], width), _pixel_coordinate(point[0], height)


def _flatten_subpath(subpath, width: int, height: int) -> np.ndarray:
    """
    Polyline through one subpath, in document coordinates, x first.

    Knot coordinates are fractions of the document, so they are always scaled
    by the document size; the caller shifts the result onto its viewport.

    An open subpath keeps its last anchor, which no curve of its own ends on.
    A closed one does not: its last curve returns to the first anchor, which
    the contour already starts from.
    """
    knots = [x for x in subpath if isinstance(x, Knot)]
    closed = subpath.is_closed()
    pairs = list(
        zip(knots, knots[1:] + knots[:1], strict=True) if closed else pairwise(knots)
    )

    def scaled(points) -> np.ndarray:
        return np.array(
            [_point_in_pixels(p, width, height) for p in points], dtype=np.float64
        )

    polyline = scanline.flatten_cubics(
        scaled([a.anchor for a, _ in pairs]),
        scaled([a.leaving for a, _ in pairs]),
        scaled([b.preceding for _, b in pairs]),
        scaled([b.anchor for _, b in pairs]),
    )
    if closed:
        return polyline
    return np.concatenate([polyline, scaled([knots[-1].anchor])])


@require_aggdraw
def _stroke_subpath(
    subpath_list: list,
    viewport: tuple[int, int, int, int],
    doc_size: tuple[int, int],
    pen: dict[str, int | float],
) -> np.ndarray:
    """
    Rasterize the outline of a path with aggdraw.

    A pen is exact -- a line of width w covers exactly w -- so the quarter
    pixel aggdraw adds to a *fill* (#844) is not a reason to leave it, and its
    joins and caps are work of their own.

    Knot coordinates are fractions of the document, so the symbol is always
    built against the document size and then translated by minus the viewport
    origin -- a viewport that starts outside the canvas shifts the path
    *into* the plane, which is what keeps the part of it that lies off the
    canvas from being drawn past the edge.
    """
    import aggdraw  # noqa: PLC0415

    width, height = viewport[2] - viewport[0], viewport[3] - viewport[1]
    mask = Image.new("L", (width, height), 0)
    draw = aggdraw.Draw(mask)
    stroke = aggdraw.Pen(**pen)
    for subpath in subpath_list:
        path = " ".join(map(str, _generate_symbol(subpath, *doc_size)))
        symbol = aggdraw.Symbol(path)
        draw.symbol((-viewport[0], -viewport[1]), symbol, stroke, None)
    draw.flush()
    del draw
    return np.expand_dims(np.array(mask).astype(np.float32) / 255.0, 2)


def _generate_symbol(
    path,
    width: int,
    height: int,
    command: str = "C",
) -> Generator[str | float, None, None]:
    """Sequence generator for SVG path."""
    knots = [x for x in path if isinstance(x, Knot)]
    if len(knots) == 0:
        return

    # Initial point.
    yield "M"
    yield from _point_in_pixels(knots[0].anchor, width, height)
    yield command

    # Closed path or open path
    points = (
        zip(knots, knots[1:] + knots[:1], strict=True)
        if path.is_closed()
        else pairwise(knots)
    )

    # Rest of the points.
    for p1, p2 in points:
        yield from _point_in_pixels(p1.leaving, width, height)
        yield from _point_in_pixels(p2.preceding, width, height)
        yield from _point_in_pixels(p2.anchor, width, height)

    if path.is_closed():
        yield "Z"
