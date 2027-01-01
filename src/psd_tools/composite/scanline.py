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

# Work that may go into one pixel, counted as the pieces met in all of its slabs:
# this much, a little more for every piece, and what it takes to read the pixel at
# ``_HEIGHTS`` heights. Where testing the pairs that could cross would cost more,
# the pixel is not searched for crossings but cut at ``_HEIGHTS`` regular heights as
# well, and its limit is raised to pay for them. A pixel still over its limit is only
# read at ``_HEIGHTS`` heights, which keeps the work linear in the pieces, whatever
# a file draws into it. There is one height in every slab of equal size, at steps of
# the golden ratio inside it. A regular pattern can still keep in time with them.
_PIXEL_WORK = 4096
_PIECE_WORK = 8
_HEIGHTS = 128
_READ_AT = np.arange(_HEIGHTS) * 0.5 * (5**0.5 - 1) % 1
_READ_AT = (np.arange(_HEIGHTS) + _READ_AT) / _HEIGHTS

# Pairs of pieces tested for a crossing in one pixel, which bounds the memory.
_MAX_PAIRS = 1 << 19

# Windings that differ by less are the same.
_SAME = 1e-6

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


def _crossings(q0: np.ndarray, q1: np.ndarray, later: np.ndarray) -> np.ndarray:
    """Heights at which two pieces cross inside both.

    The pieces are sorted by their upper ends, so one can only cross the
    ``later`` pieces that follow it and start above its lower end.
    """
    i, j = _spread(np.arange(1, len(later) + 1), later)
    gap_x, gap_y = (q0[j] - q0[i]).T
    dx_i, dy_i = (q1[i] - q0[i]).T
    dx_j, dy_j = (q1[j] - q0[j]).T
    area = dx_i * dy_j - dy_i * dx_j
    sign, size = np.sign(area), np.abs(area)
    along = sign * (gap_x * dy_j - gap_y * dx_j)
    across = sign * (gap_x * dy_i - gap_y * dx_i)
    # Compared before the division, which a tiny ``size`` would overflow.
    cross = (along > 0) & (along < size) & (across > 0) & (across < size)
    i, j, t = i[cross], j[cross], along[cross] / size[cross]
    # Rounding must not carry a crossing out of its pixel.
    top = np.minimum(q0[j, 1], q1[j, 1])
    bottom = np.maximum(q0[i, 1], q1[i, 1])
    return np.clip(q0[i, 1] + t * dy_i[cross], top, bottom)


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
    index into it for every piece. The pixels are stacked into one column, so
    a piece of pixel ``k`` lies between the heights ``k`` and ``k + 1`` and
    between 0 and 1 in x. The pieces are sorted by pixel and by upper end.
    """
    n = len(mean)
    top, bottom = np.minimum(q0[:, 1], q1[:, 1]), np.maximum(q0[:, 1], q1[:, 1])
    # Only pieces that share a height can cross, and to test two of them takes
    # about as much work as to read both.
    later = np.searchsorted(top, bottom) - np.arange(1, len(top) + 1)
    np.maximum(later, 0, out=later)
    count = np.bincount(pixel, minlength=n)
    pairs = np.bincount(pixel, weights=later, minlength=n)
    heights = _HEIGHTS * np.bincount(pixel, weights=bottom - top, minlength=n)
    limit = heights + _PIXEL_WORK + _PIECE_WORK * count
    searched = (2 * pairs + count <= limit) & (pairs <= _MAX_PAIRS)
    later[~searched[pixel]] = 0
    pairs[~searched] = 0
    limit[~searched] += (heights + count)[~searched]

    coverage = np.empty(n)
    for start, stop in _chunks(count + pairs, _BAND_PIECES):
        part = slice(*np.searchsorted(pixel, (start, stop)))
        q0[part, 1] -= start
        q1[part, 1] -= start
        coverage[start:stop] = _read(
            pixel[part] - start,
            q0[part],
            q1[part],
            _crossings(q0[part], q1[part], later[part]),
            searched[start:stop],
            limit[start:stop],
            mean[start:stop],
        )
    return coverage


def _read_slab(
    s: int,
    first: np.ndarray,
    last: np.ndarray,
    x0: np.ndarray,
    y0: np.ndarray,
    x1: np.ndarray,
    y1: np.ndarray,
    y_at: float,
    odd_s: int,
    budget: int,
) -> tuple[float, float]:
    """Accumulate winding and coverage deltas for one slab within ``budget`` pieces."""
    pieces = np.flatnonzero((first <= s) & (last > s))
    if not len(pieces):
        return 0.0, 0.0

    def eval_batch(
        idx: np.ndarray, lo: float, hi: float, hi_closed: bool
    ) -> np.ndarray:
        rise = y1[idx] - y0[idx]
        t = (y_at - y0[idx]) / rise
        xs = (x0[idx] + t * (x1[idx] - x0[idx])).clip(0.0, 1.0)
        return xs[(xs >= lo) & (xs <= hi if hi_closed else xs < hi)]

    wound_delta = 0.0
    for a in range(0, len(pieces), budget):
        idx = pieces[a : a + budget]
        rise = y1[idx] - y0[idx]
        t = (y_at - y0[idx]) / rise
        xs = (x0[idx] + t * (x1[idx] - x0[idx])).clip(0.0, 1.0)
        wound_delta += float(np.sum(np.sign(rise) * (1.0 - xs)))

    share_delta = 0.0
    parity = odd_s & 1
    stack: list[tuple[float, float, bool]] = [(0.0, 1.0, True)]
    while stack:
        lo, hi, hi_closed = stack.pop()
        count = 0
        xmin = 1.0
        xmax = 0.0
        for a in range(0, len(pieces), budget):
            xs = eval_batch(pieces[a : a + budget], lo, hi, hi_closed)
            c = len(xs)
            if c:
                count += c
                bmin = float(xs.min())
                bmax = float(xs.max())
                if bmin < xmin:
                    xmin = bmin
                if bmax > xmax:
                    xmax = bmax
        if count == 0:
            continue
        if xmin == xmax:
            if count & 1:
                share_delta += (1.0 - xmin) * (1 - 2 * parity)
            parity ^= count & 1
            continue
        if count <= budget:
            vals = np.empty(count)
            pos = 0
            for a in range(0, len(pieces), budget):
                xs = eval_batch(pieces[a : a + budget], lo, hi, hi_closed)
                c = len(xs)
                if c:
                    vals[pos : pos + c] = xs
                    pos += c
            vals.sort()
            signed = 1.0 - vals
            signed[1::2] *= -1.0
            share_delta += float(signed.sum()) * (1 - 2 * parity)
            parity ^= count & 1
            continue
        mid = 0.5 * (xmin + xmax)
        if mid == xmin or mid == xmax:
            c_lo = 0
            c_hi = 0
            for a in range(0, len(pieces), budget):
                xs = eval_batch(pieces[a : a + budget], lo, hi, hi_closed)
                c_lo += int(np.count_nonzero(xs == xmin))
                c_hi += int(np.count_nonzero(xs == xmax))
            if c_lo & 1:
                share_delta += (1.0 - xmin) * (1 - 2 * parity)
            parity ^= c_lo & 1
            if c_hi & 1:
                share_delta += (1.0 - xmax) * (1 - 2 * parity)
            parity ^= c_hi & 1
            continue
        stack.append((mid, xmax, True))
        stack.append((xmin, mid, False))

    return wound_delta, share_delta


def _read(
    pixel: np.ndarray,
    q0: np.ndarray,
    q1: np.ndarray,
    crossed: np.ndarray,
    searched: np.ndarray,
    limit: np.ndarray,
    mean: np.ndarray,
) -> np.ndarray:
    """Coverage of stacked pixels, read slab by slab.

    The column is cut into slabs at every height where a piece starts, ends or
    crosses another. Within a slab the pieces keep their order in x, and each
    of them turns inside to outside or back, so the coverage is the
    alternating sum of the distances to the right edge. It is linear in the
    height, and its value at the middle is exact. A pixel that was not
    ``searched`` for crossings is cut at regular heights too, and its slabs are
    read at the height of ``_READ_AT`` where they hold one. One that would take
    more work than its ``limit`` is read at ``_HEIGHTS`` heights only.
    """
    n = len(mean)
    x0, y0, x1, y1 = q0[:, 0], q0[:, 1], q1[:, 0], q1[:, 1]
    top, bottom = np.minimum(y0, y1), np.maximum(y0, y1)
    crowded = np.zeros(n, dtype=bool)
    even = np.arange(1, _HEIGHTS) / _HEIGHTS
    regular = np.add.outer(np.flatnonzero(~searched), even).ravel()
    cuts = np.unique(np.concatenate([np.arange(n + 1.0), y0, y1, crossed, regular]))
    while True:
        if crowded.any():
            whole = np.floor(cuts)
            drop = (cuts > whole) & crowded[np.minimum(whole, n - 1).astype(np.int64)]
            stacked = np.add.outer(np.flatnonzero(crowded), even)
            cuts = np.union1d(cuts[~drop], stacked)
        # Rounding must not put the middle of a thin slab onto its lower end.
        at = np.minimum(0.5 * (cuts[1:] + cuts[:-1]), np.nextafter(cuts[1:], 0.0))
        owner = np.floor(at).astype(np.int64)
        at[crowded[owner]] = np.add.outer(np.flatnonzero(crowded), _READ_AT).ravel()
        # Without its crossings a slab is not linear, and reading at even steps
        # would keep in time with a regular pattern.
        loose = np.flatnonzero(~searched[owner] & ~crowded[owner])
        step = ((at[loose] - owner[loose]) * _HEIGHTS).astype(np.int64)
        height = owner[loose] + _READ_AT[np.minimum(step, _HEIGHTS - 1)]
        inside = (height > cuts[loose]) & (height < cuts[loose + 1])
        at[loose[inside]] = height[inside]
        # Every piece crosses the slabs from ``first`` up to, not including, ``last``.
        first, last = np.searchsorted(at, top), np.searchsorted(at, bottom)
        work = np.bincount(pixel, weights=last - first, minlength=n)
        if (crowded | (work <= limit)).all():
            break
        crowded |= work > limit
    del top, bottom, regular

    # The winding on the left edge of a pixel is a whole number that changes
    # where a contour passes that edge. What the pieces inside do not account
    # for in the mean is its value at the top.
    enters, leaves = x0 == 0, x1 == 0
    inside = (y1 - y0) * (1.0 - (0.5 * (x0 + x1)).clip(0.0, 1.0))
    inside += leaves * (pixel + 1 - y1) - enters * (pixel + 1 - y0)
    edge = np.rint(mean - np.bincount(pixel, weights=inside, minlength=n))
    size, bounds = len(at), np.searchsorted(cuts, np.arange(n + 1))
    change = np.zeros(size)
    for passed, y, turn in ((enters, y0, -1), (leaves, y1, 1)):
        slab = np.searchsorted(at, y[passed])
        slab = slab[slab < bounds[pixel[passed] + 1]]
        change += turn * np.bincount(slab, minlength=size)
    change = np.append(0, np.cumsum(change))
    wound = edge[owner] + change[1:] - change[bounds[owner]]
    odd = wound.astype(np.int64) & 1
    share = odd.astype(np.float64)
    del enters, leaves, inside, change

    active = np.bincount(first, minlength=size + 1)
    active = np.cumsum(active - np.bincount(last, minlength=size + 1))[:size]
    for start, stop in _chunks(active, _BAND_PIECES):
        if stop - start == 1 and active[start] > _BAND_PIECES:
            w_delta, s_delta = _read_slab(
                start,
                first,
                last,
                x0,
                y0,
                x1,
                y1,
                float(at[start]),
                int(odd[start]),
                _BAND_PIECES,
            )
            wound[start] += w_delta
            share[start] += s_delta
            continue
        low, high = np.maximum(first, start), np.minimum(last, stop)
        k, slab = _spread(low - start, np.maximum(high - low, 0))
        rise = y1[k] - y0[k]
        t = (at[start:stop][slab] - y0[k]) / rise
        x = (x0[k] + t * (x1[k] - x0[k])).clip(0.0, 1.0)
        wound[start:stop] += np.bincount(
            slab, weights=np.sign(rise) * (1.0 - x), minlength=stop - start
        )
        # Sorted by slab and x at once, as one number.
        x = np.sort(slab + 0.5 * x)
        # Every other distance to the right edge counts with a minus.
        x = 1.0 - 2.0 * (x - np.floor(x))
        x[1::2] *= -1.0
        ends = np.append(0, np.cumsum(active[start:stop]))
        total = np.diff(np.append(0.0, np.cumsum(x))[ends])
        share[start:stop] += total * (1 - 2 * ((odd[start:stop] + ends[:-1]) & 1))

    # Where every height shows the same two neighbouring windings, the mean is
    # enough after all. It is exact for shapes side by side, however many.
    whole = bounds[:-1]
    low = np.floor(np.minimum.reduceat(wound, whole) + _SAME)
    high = np.ceil(np.maximum.reduceat(wound, whole) - _SAME)
    mixed = np.maximum.reduceat(np.abs(_fold(wound) - share), whole) > _SAME
    mixed |= high - low > 1
    share = np.bincount(owner, weights=share * np.diff(cuts), minlength=n)
    return np.where(mixed, share, _fold(mean.copy()))


def _fold(winding: np.ndarray) -> np.ndarray:
    """Even-odd coverage where only two neighbouring windings meet, in place.

    A pixel wound twice is outside again, so the winding is folded into
    ``[0, 1]`` rather than clamped there. Clamping is the non-zero rule, and
    Photoshop does not use it -- see the module docstring.
    """
    np.abs(winding, out=winding)
    np.mod(winding, 2.0, out=winding)
    return np.subtract(1.0, np.abs(winding - 1.0), out=winding)


def _accumulate(
    p0: np.ndarray,
    p1: np.ndarray,
    left: int,
    top: int,
    right: int,
    bottom: int,
    carry: np.ndarray | None = None,
) -> tuple[np.ndarray, ...]:
    """Winding of the pixels in one tile by segments that are cut into rows.

    Also returns the tangled pixels and their pieces, as :py:func:`_even_odd`
    takes them.
    """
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
    if carry is not None:
        rows[:, 0] += carry
    np.cumsum(rows, axis=1, out=rows)

    visible = (col >= left) & (col < right)
    tangled = np.zeros(0, dtype=np.int64)
    if visible.any():
        tangled = _tangled(cell[visible], q0[visible], q1[visible])
    inside = np.flatnonzero(np.isin(cell, tangled))
    upper = np.minimum(q0[inside, 1], q1[inside, 1])
    inside = inside[np.lexsort((upper, cell[inside]))]
    pixel = np.searchsorted(tangled, cell[inside])
    corner = np.stack([col[inside], row[inside] - pixel], axis=1)
    starts, ends = q0[inside] - corner, q1[inside] - corner
    for point in (starts, ends):
        # Rounding can put a cut just outside of its row.
        np.clip(point[:, 1], pixel, pixel + 1, out=point[:, 1])
    return rows, tangled, pixel, starts, ends


def _fill_tile(
    p0: np.ndarray,
    p1: np.ndarray,
    left: int,
    top: int,
    right: int,
    bottom: int,
    carry: np.ndarray | None = None,
) -> np.ndarray:
    """Coverage of the pixels in one tile by segments that are cut into rows."""
    rows, tangled, pixel, q0, q1 = _accumulate(p0, p1, left, top, right, bottom, carry)
    if len(tangled):
        exact = _even_odd(pixel, q0, q1, rows.ravel()[tangled])
    _fold(rows)
    if len(tangled):
        rows.ravel()[tangled] = exact
    rows[rows <= _RESIDUE] = 0.0
    return rows[:, 1:-2]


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
        carry = np.zeros(bottom - top)
        for left, right in _chunks(np.cumsum(pieces)[:width], _BAND_PIECES):
            behind = last < left
            if behind.any():
                row_idx = (
                    np.floor(np.minimum(rows0[behind, 1], rows1[behind, 1])).astype(
                        np.int64
                    )
                    - top
                )
                carry += np.bincount(
                    row_idx,
                    weights=rows1[behind, 1] - rows0[behind, 1],
                    minlength=bottom - top,
                )
                keep = ~behind
                rows0, rows1 = rows0[keep], rows1[keep]
                first, last = first[keep], last[keep]
            coverage[top:bottom, left:right] = _fill_tile(
                rows0, rows1, left, top, right, bottom, carry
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
