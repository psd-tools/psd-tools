"""Exact-coverage rasterization of filled paths.

The fill of a vector path is rasterized here rather than by aggdraw, which
offsets filled geometry outward by a quarter pixel with a miter contour before
it rasterizes, and so reports a quarter pixel of coverage on every side that
is not there (#844). A stroke is still drawn by aggdraw: its pen is exact -- a
line of width w covers exactly w -- and its joins and caps are work of their
own.

The scheme is the signed-area accumulation used by font rasterizers. Every
segment is cut where it crosses a pixel boundary, so each piece lies in one
cell; a piece rising ``dy`` at mean abscissa ``x`` covers ``dy * (1 - x)`` of
its own cell and the whole of ``dy`` for every cell to its right. Accumulating
both parts and running a prefix sum along each row gives the signed area of
the path in every pixel, exactly -- no sampling, and the same answer wherever
on the grid the path happens to sit.

Coverage is read under the **even-odd** rule, which is the one PSD uses: a
region enclosed an even number of times is outside. The prefix sum gives the
winding number, and folding it into ``[0, 1]`` rather than clamping it there
is what makes the rule even-odd rather than non-zero. The two differ only
where a pixel is wound more than once -- which Photoshop does not author for
itself, since it cuts a hole by reversing the subpath that makes it, but
which a file from elsewhere can carry, and which Photoshop renders as a hole
either way (see ``tests/psd_files/path-operations/nested-subpath-winding``).

Where a single pixel holds more than two windings, or two that differ by more
than one -- a contour crossing itself inside it, or two contours overlapping
within it -- a prefix sum is not enough, because it carries the area-weighted
mean winding of the pixel and not the distribution it came from (#858). Such a
pixel is read on its own, from the pieces inside it: it is cut into slabs at
every height where a piece starts, ends or crosses another, and each slab is
read from left to right. An ordinary path has few of those pixels, so it costs
about what the accumulation alone does.
"""

import numpy as np

# Accumulator cells, and segment pieces, held at once. Rows are split and
# summed a band at a time, and the pieces of a band are cut into columns a
# span at a time, so these bound peak working memory whatever the canvas is
# and however far the path wanders across it. The result array is separate,
# and is the size the caller asked for.
_BAND_CELLS = 1 << 22
_BAND_PIECES = 1 << 19

# Slabs that a pixel is cut into at most. One that would take more, or that more
# than half as many pieces run through, is sampled at ``_SAMPLES`` heights. That
# keeps the work linear in the pieces, whatever a file draws into one pixel, and
# is off by about 0.01 at most.
_MAX_SLABS = 256
_SAMPLES = 64

# Flatness of the polyline that stands in for a cubic, in pixels. A chord that
# strays this far from its curve moves the coverage of the pixel it crosses by
# as much, so the bound is set below the 1/255 a channel can hold.
_FLATNESS = 0.002

# Ceiling on the steps one cubic is cut into, for a knot pair whose control
# points sit far enough out to ask for more than its visible arc could use.
_MAX_STEPS = 1000

# Coverage at or below this is float cancellation in the prefix sum, not area;
# a distance field reads any positive value as a pixel on the path's edge.
_RESIDUE = 1e-9


def _cuts(
    c0: np.ndarray, c1: np.ndarray, lo: float, hi: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where, and how often, each segment crosses an integer in ``[lo, hi]``.

    Outside that range the pixel a piece lands in is clamped or dropped
    anyway, so cutting there would multiply the pieces without changing the
    coverage -- which is also what keeps a path with far-off coordinates from
    exploding: a segment is monotone, so it can cross the range at most
    ``hi - lo`` times however large its coordinates are.
    """
    first = np.maximum(np.ceil(np.minimum(c0, c1)), lo)
    last = np.minimum(np.floor(np.maximum(c0, c1)), hi)
    counts = np.maximum(0.0, last - first + 1.0).astype(np.int64)
    counts[c0 == c1] = 0
    return first, last, counts


def _chunks(sizes: np.ndarray, budget: int) -> list[tuple[int, int]]:
    """Split a run of items into spans whose ``sizes`` sum to about ``budget``.

    One span whenever the whole run fits, which is the ordinary case.
    """
    running = np.cumsum(sizes)
    if not len(running) or running[-1] <= budget:
        return [(0, len(sizes))]
    spans, start = [], 0
    while start < len(sizes):
        base = running[start - 1] if start else 0
        stop = max(
            int(np.searchsorted(running, base + budget, side="right")), start + 1
        )
        spans.append((start, stop))
        start = stop
    return spans


def _split(
    p0: np.ndarray, p1: np.ndarray, axis: int, lo: float, hi: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Cut every segment where coordinate ``axis`` crosses an integer.

    Returns both ends of every piece and the segment it belongs to. Pieces
    that meet share the exact point, and a cut lies exactly on its integer.
    """
    c0, c1 = p0[:, axis], p1[:, axis]
    first, last, cuts = _cuts(c0, c1, lo, hi)

    owner = np.repeat(np.arange(len(p0)), cuts)
    rank = np.arange(len(owner)) - (np.cumsum(cuts) - cuts)[owner]
    # The cut coordinates ascend, so a descending segment takes them in
    # reverse to keep the points sorted along it.
    descending = c1[owner] < c0[owner]
    crossed = np.where(descending, last[owner] - rank, first[owner] + rank)
    t = (crossed - c0[owner]) / (c1[owner] - c0[owner])
    cut = p0[owner] + t[:, None] * (p1 - p0)[owner]
    cut[:, axis] = crossed

    # Every segment lists its two ends with its cuts between them.
    size = cuts + 2
    at = np.cumsum(size) - size
    points = np.empty((int(size.sum()), 2))
    points[at], points[at + size - 1] = p0, p1
    points[at[owner] + 1 + rank] = cut
    starts, ends = np.ones((2, len(points)), dtype=bool)
    starts[at + size - 1] = ends[at] = False
    return points[starts], points[ends], np.repeat(np.arange(len(p0)), cuts + 1)


def _spread(first: np.ndarray, count: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """List ``count`` numbers from ``first`` on for every item, after the item."""
    item = np.repeat(np.arange(len(count)), count)
    return item, np.arange(len(item)) + (first - np.cumsum(count) + count)[item]


def _crossings(
    x0: np.ndarray, y0: np.ndarray, x1: np.ndarray, y1: np.ndarray
) -> np.ndarray:
    """Heights at which two pieces cross inside both."""
    # Sorted by their upper ends, the pieces that can cross one are those from
    # the next up to the last that starts above its lower end.
    order = np.argsort(np.minimum(y0, y1))
    x0, y0, x1, y1 = x0[order], y0[order], x1[order], y1[order]
    dx, dy, top, bottom = x1 - x0, y1 - y0, np.minimum(y0, y1), np.maximum(y0, y1)
    after = np.arange(len(top)) + 1
    later = np.maximum(np.searchsorted(top, bottom) - after, 0)
    heights = [np.zeros(0)]
    for start, stop in _chunks(later, _BAND_PIECES):
        i, j = _spread(after[start:stop], later[start:stop])
        i += start
        gap_x, gap_y = x0[j] - x0[i], y0[j] - y0[i]
        area = dx[i] * dy[j] - dy[i] * dx[j]
        sign, size = np.sign(area), np.abs(area)
        along = sign * (gap_x * dy[j] - gap_y * dx[j])
        across = sign * (gap_x * dy[i] - gap_y * dx[i])
        # Compared before the division, which a tiny ``size`` would overflow.
        cross = (along > 0) & (along < size) & (across > 0) & (across < size)
        i, j, t = i[cross], j[cross], along[cross] / size[cross]
        # Rounding must not carry a crossing out of its pixel.
        heights.append(np.clip(y0[i] + t * dy[i], top[j], bottom[i]))
    return np.concatenate(heights)


def _tangled(cell: np.ndarray, q0: np.ndarray, q1: np.ndarray) -> np.ndarray:
    """Pixels whose mean winding may not be enough to tell their coverage.

    The pieces come in order along the contours, and those of one pixel that
    continue each other form a run. A run that never turns back in height, or
    that is a single corner, cannot cross itself. A pixel with nothing but one
    such run holds one winding on either side of it, and those differ by one,
    so its mean is enough. Every other pixel is reported.
    """
    follows = np.zeros(len(cell), dtype=bool)
    follows[1:] = (cell[1:] == cell[:-1]) & (q0[1:] == q1[:-1]).all(axis=1)
    start = np.flatnonzero(~follows)
    rise = q1[:, 1] - q0[:, 1]
    turns = (np.minimum.reduceat(rise, start) < 0) & (
        np.maximum.reduceat(rise, start) > 0
    )
    corner = np.diff(start, append=len(cell)) <= 2
    pixels, runs = np.unique(cell[start], return_counts=True)
    return np.union1d(pixels[runs > 1], cell[start[turns & ~corner]])


def _even_odd(
    pixel: np.ndarray, q0: np.ndarray, q1: np.ndarray, mean: np.ndarray
) -> np.ndarray:
    """Even-odd coverage of single pixels, from all the pieces inside each.

    ``mean`` holds the area-weighted winding of every pixel and ``pixel`` the
    index into it for every piece, in ascending order. The pixels are stacked
    into one column, so a piece of pixel ``k`` lies between the heights ``k``
    and ``k + 1`` and between 0 and 1 in x.

    The column is cut into slabs at every height where a piece starts, ends or
    crosses another. Within a slab the pieces keep their order in x, and each
    of them turns inside to outside or back, so the coverage is the
    alternating sum of the distances to the right edge. It is linear in the
    height, and its value at the middle is exact. A crowded pixel is cut into
    ``_SAMPLES`` slabs of equal height, which samples it.
    """
    n = len(mean)
    x0, y0, x1, y1 = q0[:, 0], q0[:, 1], q1[:, 0], q1[:, 1]
    dx, dy = x1 - x0, y1 - y0
    crowded = 2 * np.bincount(pixel, minlength=n) > _MAX_SLABS
    few = ~crowded[pixel]
    crossed = _crossings(x0[few], y0[few], x1[few], y1[few])
    cuts = np.unique(np.concatenate([np.arange(n + 1.0), y0, y1, crossed]))
    crowded |= np.diff(np.searchsorted(cuts, np.arange(n + 1))) > _MAX_SLABS
    if crowded.any():
        whole = np.floor(cuts)
        drop = (cuts > whole) & crowded[np.minimum(whole, n - 1).astype(np.int64)]
        steps = np.arange(1, _SAMPLES) / _SAMPLES
        even = np.add.outer(np.flatnonzero(crowded), steps)
        cuts = np.union1d(cuts[~drop], even)
    # Rounding must not put the middle of a thin slab onto its lower end.
    middle = np.minimum(0.5 * (cuts[1:] + cuts[:-1]), np.nextafter(cuts[1:], 0.0))
    owner, height = np.floor(middle).astype(np.int64), np.diff(cuts)

    # The winding on the left edge of a pixel is a whole number that changes
    # where a contour passes that edge. What the pieces inside do not account
    # for in the mean is its value at the top.
    enters, leaves = x0 == 0, x1 == 0
    inside = dy * (1.0 - (0.5 * (x0 + x1)).clip(0.0, 1.0))
    passes = leaves * (pixel + 1 - y1) - enters * (pixel + 1 - y0)
    edge = np.rint(mean - np.bincount(pixel, weights=inside + passes, minlength=n))
    size, bounds = len(middle), np.searchsorted(cuts, np.arange(n + 1))
    change = np.zeros(size)
    for passed, y, turn in ((enters, y0, -1), (leaves, y1, 1)):
        slab = np.searchsorted(middle, y[passed])
        slab = slab[slab < bounds[pixel[passed] + 1]]
        change += turn * np.bincount(slab, minlength=size)
    change = np.append(0, np.cumsum(change))
    odd = (edge[owner] + change[1:] - change[bounds[owner]]).astype(np.int64) & 1
    share = odd.astype(np.float64)

    # Every piece crosses the slabs from ``first`` up to, not including, ``last``.
    first = np.searchsorted(middle, np.minimum(y0, y1))
    last = np.searchsorted(middle, np.maximum(y0, y1))
    active = np.bincount(first, minlength=size + 1)
    active = np.cumsum(active - np.bincount(last, minlength=size + 1))[:size]
    for start, stop in _chunks(active, _BAND_PIECES):
        low, high = np.maximum(first, start), np.minimum(last, stop)
        k, slab = _spread(low - start, np.maximum(high - low, 0))
        t = (middle[start:stop][slab] - y0[k]) / dy[k]
        x = (x0[k] + t * dx[k]).clip(0.0, 1.0)
        # Sorted by slab and x at once, as one number.
        x = np.sort(slab + 0.5 * x)
        slab, rank = _spread(np.zeros(stop - start, dtype=np.int64), active[start:stop])
        sign = 1 - 2 * ((odd[start:stop][slab] + rank) & 1)
        share[start:stop] += np.bincount(
            slab, weights=sign * (1.0 - 2.0 * (x - slab)), minlength=stop - start
        )
    return np.bincount(owner, weights=share * height, minlength=n)


def _fill_tile(
    p0: np.ndarray, p1: np.ndarray, left: int, top: int, right: int, bottom: int
) -> np.ndarray:
    """Coverage of the pixels in one tile by segments that are cut into rows."""
    here = np.minimum(p0[:, 0], p1[:, 0]) < right
    p0, p1 = p0[here], p1[here]
    row = np.floor(np.minimum(p0[:, 1], p1[:, 1]))
    q0, q1, owner = _split(p0, p1, 0, left, right)
    row = row[owner]

    # A piece left of the tile still turns every pixel of its row. Column -1
    # is where it is kept; one to the right lands past the last column and
    # falls out of the slice below.
    width = right - left
    col = np.clip(np.floor(np.minimum(q0[:, 0], q1[:, 0])), left - 1, right)
    share = np.clip(0.5 * (q0[:, 0] + q1[:, 0]) - col, 0.0, 1.0)
    rise = q1[:, 1] - q0[:, 1]

    stride = width + 3
    cells = (bottom - top) * stride
    cell = ((row - top) * stride + (col - left + 1)).astype(np.int64)
    acc = np.zeros(cells)
    acc += np.bincount(cell, weights=rise * (1.0 - share), minlength=cells)
    acc += np.bincount(cell + 1, weights=rise * share, minlength=cells)
    rows = acc.reshape(bottom - top, stride)
    np.cumsum(rows, axis=1, out=rows)

    visible = (col >= left) & (col < right)
    tangled = np.zeros(0, dtype=np.int64)
    if visible.any():
        tangled = _tangled(cell[visible], q0[visible], q1[visible])
    if len(tangled):
        inside = np.flatnonzero(np.isin(cell, tangled))
        inside = inside[np.argsort(cell[inside], kind="stable")]
        pixel = np.searchsorted(tangled, cell[inside])
        corner = np.stack([col[inside], row[inside] - pixel], axis=1)
        starts, ends = q0[inside] - corner, q1[inside] - corner
        for point in (starts, ends):
            # Rounding can put a cut just outside of its row.
            np.clip(point[:, 1], pixel, pixel + 1, out=point[:, 1])
        exact = _even_odd(pixel, starts, ends, acc[tangled])

    # Even-odd: a pixel wound twice is outside again, so the winding is folded
    # into [0, 1] rather than clamped there. Clamping is the non-zero rule,
    # and Photoshop does not use it -- see the module docstring.
    np.abs(rows, out=rows)
    np.mod(rows, 2.0, out=rows)
    np.subtract(1.0, np.abs(rows - 1.0), out=rows)
    if len(tangled):
        acc[tangled] = exact
    rows[rows <= _RESIDUE] = 0.0
    return rows[:, 1 : width + 1]


def fill_coverage(polylines: list, width: int, height: int) -> np.ndarray:
    """Area of ``polylines`` inside each pixel, under the even-odd rule.

    Each polyline is an ``(n, 2)`` array of ``(x, y)`` vertices and is closed
    implicitly. Together they describe one path: a subpath wound against its
    neighbour is a hole, which is how Photoshop reads a combined path.
    """
    coverage = np.zeros((max(height, 0), max(width, 0)), dtype=np.float32)
    if width <= 0 or height <= 0:
        return coverage

    # A vertex that is not a number indexes nothing, and cutting against it
    # would overflow the piece counts. Such a contour is dropped whole rather
    # than by the segment: dropped by the segment it would be left open, and
    # an open contour leaks its winding across the rest of every row it
    # touches instead of closing on itself.
    contours = [np.asarray(points, dtype=np.float64) for points in polylines]
    contours = [c for c in contours if len(c) >= 2 and np.isfinite(c).all()]
    if not contours:
        return coverage
    p0 = np.concatenate(contours)
    p1 = np.concatenate([np.roll(c, -1, axis=0) for c in contours])

    stride = width + 3
    band = max(1, min(_BAND_CELLS // stride, _BAND_PIECES // len(p0)))
    highest = np.minimum(p0[:, 1], p1[:, 1])
    lowest = np.maximum(p0[:, 1], p1[:, 1])

    for top in range(0, height, band):
        bottom = min(top + band, height)
        reaches = (lowest > top) & (highest < bottom)
        if not reaches.any():
            continue
        rows0, rows1, _ = _split(p0[reaches], p1[reaches], 1, top, bottom)
        row = np.floor(np.minimum(rows0[:, 1], rows1[:, 1]))
        first = np.minimum(rows0[:, 0], rows1[:, 0])
        inside = (row >= top) & (row < bottom) & (first < width)
        if not inside.any():
            continue
        rows0, rows1, first = rows0[inside], rows1[inside], first[inside]

        # Cutting those at every column they cross multiplies them again, by
        # as much as the width of the canvas for a single piece that spans
        # it. Banding the rows does not bound that, so the second cut is
        # taken a span of columns at a time, each span sized from the pieces
        # it is about to make.
        last = np.maximum(rows0[:, 0], rows1[:, 0])
        opens = np.clip(np.floor(first), 0, width).astype(np.int64)
        closes = np.clip(np.floor(last) + 1, 0, width).astype(np.int64)
        pieces = np.bincount(opens, minlength=width + 1)
        pieces -= np.bincount(closes, minlength=width + 1)
        for left, right in _chunks(np.cumsum(pieces)[:width], _BAND_PIECES):
            coverage[top:bottom, left:right] = _fill_tile(
                rows0, rows1, left, top, right, bottom
            )
    return coverage


def flatten_cubics(
    p0: np.ndarray, c0: np.ndarray, c1: np.ndarray, p1: np.ndarray
) -> np.ndarray:
    """Replace a run of cubic segments by a polyline through all of them.

    Each curve is cut into as many equal steps in ``t`` as its own curvature
    asks for: subdivided uniformly into ``n`` steps a cubic stays within
    ``3 * m / (4 * n**2)`` of the curve, where ``m`` is the larger of the two
    second differences of its control points, so ``n`` follows from
    ``_FLATNESS``. Above ``_MAX_STEPS`` that bound is best-effort: a curve
    whose handles reach thousands of pixels away is cut into a thousand steps
    and no more. The second difference is measured as a length; taken per
    axis instead it understates the curvature of a diagonal bend by as much
    as a factor of root two, and the chord strays past the bound with it.

    A curve whose control points lie on its own chord is already a straight
    line and takes one step, however long it is. PSD stores a straight edge as
    a cubic with both handles on the anchors, so that is the common case,
    and the second difference alone would spend hundreds of points on it.

    The end point of each curve is left to the next one, which starts there;
    the caller supplies the last one, or closes the contour onto the first.
    """
    chord = p1 - p0
    span = np.linalg.norm(chord, axis=1)

    # Distance of each handle from the chord. Within the frame where the chord
    # is an axis a cubic reaches at most 3/4 of the larger of the two.
    length = np.where(span > 0, span, 1.0)

    def across(handle: np.ndarray) -> np.ndarray:
        offset = handle - p0
        return np.abs(chord[:, 0] * offset[:, 1] - chord[:, 1] * offset[:, 0]) / length

    def along(handle: np.ndarray) -> np.ndarray:
        offset = handle - p0
        return (chord[:, 0] * offset[:, 0] + chord[:, 1] * offset[:, 1]) / length**2

    away = np.maximum(across(c0), across(c1))
    # Distance from the supporting line is not enough. A handle that lies on
    # that line but past an end point sends the curve out along it and back,
    # which is not a chord however flat it measures; requiring both handles
    # to fall between the end points puts the curve in their convex hull.
    between = (
        (along(c0) >= 0.0)
        & (along(c0) <= 1.0)
        & (along(c1) >= 0.0)
        & (along(c1) <= 1.0)
    )
    # A chord of no length is not a straight curve either: both handles
    # measure zero against it however far off they reach, so the loop a cubic
    # makes when it comes back to its own start would be discarded.
    straight = (0.75 * away <= _FLATNESS) & (span > 0) & between

    second = np.maximum(
        np.linalg.norm(p0 - 2 * c0 + c1, axis=1),
        np.linalg.norm(c0 - 2 * c1 + p1, axis=1),
    )
    steps = np.ceil(np.sqrt(0.75 * second / _FLATNESS))
    steps = np.where(straight, 1.0, steps)
    steps = np.clip(steps, 1, _MAX_STEPS).astype(np.int64)

    curve = np.repeat(np.arange(len(p0)), steps)
    rank = np.arange(int(steps.sum())) - np.repeat(np.cumsum(steps) - steps, steps)
    t = (rank / steps[curve])[:, None]
    s = 1.0 - t
    return (
        s * s * s * p0[curve]
        + 3 * s * s * t * c0[curve]
        + 3 * s * t * t * c1[curve]
        + t * t * t * p1[curve]
    )
