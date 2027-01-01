"""Tests for the exact-coverage path rasterizer.

The oracle throughout is the area the path actually covers, which for these
shapes is known in closed form. That is the whole point of #844: aggdraw
answers more than the area on every side, and nothing local can tell real
antialiasing from fabricated antialiasing.
"""

from itertools import pairwise

import numpy as np
import pytest

from psd_tools.composite import scanline


def _rectangle(
    left: float, top: float, right: float, bottom: float
) -> list[tuple[float, float]]:
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


def test_a_pixel_aligned_path_has_no_fringe() -> None:
    """#844's own reproduction: integer vertices, so every pixel is 0 or 1.

    A rasterizer that fabricates antialiasing reports partial coverage in the
    column either side of this square and in the row above and below it, on a
    path where no pixel is partly covered at all.
    """
    coverage = scanline.fill_coverage([_rectangle(2, 2, 14, 14)], 16, 16)

    assert set(np.unique(coverage)) == {0.0, 1.0}
    assert coverage.sum() == 144.0
    assert np.array_equal(coverage[8], np.array([0, 0] + [1] * 12 + [0, 0], np.float32))
    assert np.array_equal(coverage[:, 8], coverage[8])


def test_a_row_right_of_the_path_has_exactly_no_coverage() -> None:
    """Prefix-sum cancellation leaves no positive value beyond the path's edge."""
    coverage = scanline.fill_coverage([_rectangle(4, 3, 26, 25)], 40, 40)

    assert not coverage[:, 26:].any()
    assert not coverage[:, :4].any()


@pytest.mark.parametrize(
    ("polylines", "area"),
    [
        # A rectangle 12.4 wide and 12 tall, on neither axis of the grid.
        ([_rectangle(2.3, 2.0, 14.7, 14.0)], 12.4 * 12.0),
        # Half of a 10x10 square.
        ([[(2.0, 2.0), (12.0, 2.0), (2.0, 12.0)]], 50.0),
        # A sliver a tenth of a pixel wide, wholly inside one column.
        ([_rectangle(8.3, 2.0, 8.4, 12.0)], 0.1 * 10.0),
        # Two lobes of a bow tie, which meet at a point and do not overlap.
        ([[(2.0, 2.0), (12.0, 12.0), (12.0, 2.0), (2.0, 12.0)]], 50.0),
    ],
)
def test_coverage_is_the_area_the_path_covers(polylines: list, area: float) -> None:
    coverage = scanline.fill_coverage(polylines, 16, 16)
    assert coverage.sum() == pytest.approx(area, abs=1e-5)


def test_a_curved_path_covers_its_own_area() -> None:
    """A circle, whose area is known and whose every edge pixel is partial."""
    angle = np.linspace(0, 2 * np.pi, 4096, endpoint=False)
    circle = np.stack([8 + 5 * np.cos(angle), 8 + 5 * np.sin(angle)], axis=1)

    coverage = scanline.fill_coverage([circle], 16, 16)

    # The 4096-gon is inscribed, so it is short of the circle by its own
    # chord deficit and no more.
    assert coverage.sum() == pytest.approx(np.pi * 25, abs=1e-3)


def test_a_path_covers_the_same_pixels_wherever_it_sits_on_the_grid() -> None:
    """Moving a path by a whole pixel moves its coverage by a whole pixel.

    A property pin rather than a regression pin: aggdraw satisfies this one
    too for a whole-pixel shift of explicit coordinates, and what
    ``test_vector.py`` compares to a quantization step is the drift that
    creeps in through coordinates scaled by the document size, one layer up.
    What this holds is that nothing in the accumulation itself depends on
    where on the grid the path sits -- the answer is an area, and an area
    does not move.
    """
    here = scanline.fill_coverage([_rectangle(2.37, 3.11, 11.42, 12.88)], 24, 24)
    there = scanline.fill_coverage([_rectangle(3.37, 4.11, 12.42, 13.88)], 24, 24)

    assert here[:-1, :-1] == pytest.approx(there[1:, 1:], abs=1e-6)
    assert here.sum() > 80, "the shape is not on the canvas"


def test_a_subpath_inside_another_cuts_a_hole_whichever_way_it_winds() -> None:
    """The even-odd rule, which is the one PSD uses.

    A region enclosed twice is outside again, so which way the inner subpath
    turns makes no difference -- that is what separates even-odd from
    non-zero, where winding the inner one the same way as the outer would
    swallow it and fill the square solid.

    Photoshop was asked. Two nested rectangles were forged into one component
    of a real layer, once wound alike and once against, and Photoshop 2026
    rasterized *both* to the same ring: 3000 of the 4200 pixels its outer
    rectangle covers, with the 1200 of the inner one empty. See
    :py:func:`test_vector.test_photoshop_reads_a_combined_path_even_odd`.
    """
    outer = _rectangle(2, 2, 14, 14)
    inner = _rectangle(5, 5, 11, 11)

    for label, second in (("against", list(reversed(inner))), ("alike", inner)):
        coverage = scanline.fill_coverage([outer, second], 16, 16)
        assert coverage.sum() == 144.0 - 36.0, label
        assert coverage[8, 8] == 0.0, label

    # A third ring inside the hole is enclosed three times, so it is inside
    # again -- the alternation the rule is named for.
    deeper = scanline.fill_coverage([outer, inner, _rectangle(7, 7, 9, 9)], 16, 16)
    assert deeper.sum() == 144.0 - 36.0 + 4.0
    assert deeper[8, 8] == 1.0


def test_overlapping_contours_inside_one_pixel_follow_even_odd() -> None:
    """Multiple windings inside one pixel cancel or combine under even-odd (#858)."""
    subpixel = _rectangle(0.1, 0.1, 0.4, 0.9)
    assert scanline.fill_coverage([subpixel], 1, 1)[0, 0] == pytest.approx(0.24)
    # Drawn twice in either winding order, the enclosed region is outside.
    assert scanline.fill_coverage([subpixel, subpixel], 1, 1)[0, 0] == 0.0
    assert (
        scanline.fill_coverage([subpixel, list(reversed(subpixel))], 1, 1)[0, 0] == 0.0
    )

    # Two sub-pixel contours of opposite winding inside one pixel must not cancel
    # in the mean: both regions are wound once and remain covered.
    left = _rectangle(0.1, 0.1, 0.4, 0.4)
    right = list(reversed(_rectangle(0.6, 0.6, 0.9, 0.9)))
    assert scanline.fill_coverage([left, right], 1, 1)[0, 0] == pytest.approx(0.18)

    # Overlap across a row where interior columns contain no segments of their own.
    wide_a = _rectangle(0.1, 0.1, 10.6, 0.9)
    wide_b = _rectangle(0.2, 0.2, 10.8, 0.8)
    coverage = scanline.fill_coverage([wide_a, wide_b], 12, 1)
    assert coverage[0, 5] == pytest.approx(0.2)
    assert coverage.sum() == pytest.approx(10.5 * 0.8 + 10.6 * 0.6 - 2 * 10.4 * 0.6)


def test_self_intersecting_mid_pixel_bow_tie_is_exact() -> None:
    """A self-crossing inside a pixel splits coverage at the intersection (#858)."""
    vertical = [(2.5, 2.5), (12.5, 12.5), (12.5, 2.5), (2.5, 12.5)]
    horizontal = [(2.5, 2.5), (12.5, 2.5), (2.5, 12.5), (12.5, 12.5)]
    for bow_tie in (vertical, horizontal):
        coverage = scanline.fill_coverage([bow_tie], 16, 16)
        assert coverage.sum() == pytest.approx(50.0, abs=1e-5)
        assert coverage[7, 7] == pytest.approx(0.5, abs=1e-5)

    # Wide overlapping bow ties spanning many columns in a single row.
    wide_pair = [
        [(1.0, 0.1), (200.0, 0.9), (200.0, 0.1), (1.0, 0.9)],
        [(1.5, 0.1), (199.5, 0.9), (199.5, 0.1), (1.5, 0.9)],
    ]
    wide_cov = scanline.fill_coverage(wide_pair, 202, 1)
    banded = scanline.fill_coverage.__globals__
    saved = banded["_BAND_PIECES"]
    banded["_BAND_PIECES"] = 16
    try:
        assert scanline.fill_coverage(wide_pair, 202, 1) == pytest.approx(
            wide_cov, abs=1e-6
        )
    finally:
        banded["_BAND_PIECES"] = saved
    assert wide_cov[0, 100] == pytest.approx(0.0, abs=1e-4)
    expected_wide = 2 * (
        0.5 * 0.5 * (0.8 + 0.8 * 99.0 / 99.5) + 0.5 * 99.0 * (0.4 / 99.5)
    )
    assert wide_cov.sum() == pytest.approx(expected_wide, abs=1e-5)


def test_overlapping_discs_match_symmetric_difference_area() -> None:
    """Curved overlapping contours preserve exact even-odd area (#858)."""
    angle = np.linspace(0, 2 * np.pi, 512, endpoint=False)
    disc_a = np.stack([8 + 5 * np.cos(angle), 8 + 5 * np.sin(angle)], axis=1)
    disc_b = np.stack([11.3 + 5 * np.cos(angle), 8.3 + 5 * np.sin(angle)], axis=1)
    coverage = scanline.fill_coverage([disc_a, disc_b], 20, 20)

    distance = np.hypot(3.3, 0.3)
    overlap = 2 * 25 * np.arccos(distance / 10) - 0.5 * distance * np.sqrt(
        100 - distance**2
    )
    expected = 2 * (np.pi * 25 - overlap)
    assert coverage.sum() == pytest.approx(expected, abs=0.05)

    banded = scanline.fill_coverage.__globals__
    saved = (banded["_BAND_CELLS"], banded["_BAND_PIECES"])
    banded["_BAND_CELLS"], banded["_BAND_PIECES"] = 23 * 2, 3
    try:
        assert scanline.fill_coverage([disc_a, disc_b], 20, 20) == pytest.approx(
            coverage, abs=1e-6
        )
    finally:
        banded["_BAND_CELLS"], banded["_BAND_PIECES"] = saved


def _reference(polylines: list, width: int, height: int) -> np.ndarray:
    """Even-odd coverage from one cut of the whole path into slabs.

    It is slow, exact and shares no code with the module. A slab ends at every
    height where an edge ends, where the lines of two edges meet or where a row
    of pixels does, so the edges inside it keep their order in x, and every
    second gap between them is covered.
    """
    points = [np.asarray(p, dtype=float) for p in polylines]
    a = np.concatenate(points)
    b = np.concatenate([np.roll(p, -1, axis=0) for p in points])
    a, b = a[a[:, 1] != b[:, 1]], b[a[:, 1] != b[:, 1]]
    y0, y1 = np.sort([a[:, 1], b[:, 1]], axis=0)
    slope = (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
    at_zero = a[:, 0] - slope * a[:, 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        meet = np.subtract.outer(at_zero, at_zero) / np.subtract.outer(slope, slope)
    cuts = np.concatenate([y0, y1, -meet[np.isfinite(meet)], np.arange(height + 1)])
    cuts = np.unique(cuts[(cuts >= 0) & (cuts <= height)])

    coverage = np.zeros((height, width))
    column = np.arange(width + 1.0)
    for top, bottom in pairwise(cuts):
        middle = 0.5 * (top + bottom)
        here = (y0 < middle) & (middle < y1)
        x = np.sort(np.outer([top, bottom], slope[here]) + at_zero[here], axis=0)
        low, high = x[:, np.argsort(x.sum(axis=0)), None]
        # What lies right of each edge and left of each column, on average.
        partial = (np.clip(column, low, high) - low) ** 2
        right = partial / (2 * np.maximum(high - low, 1e-300))
        right += np.maximum(column - high, 0.0)
        sign = 1.0 - 2.0 * (np.arange(len(low)) % 2)
        coverage[int(top)] += (bottom - top) * np.diff(sign @ right)
    return coverage


def test_random_paths_match_the_reference() -> None:
    """Several contours in a few pixels, on and off the grid (#858)."""
    rng = np.random.default_rng(858)
    for case in range(300):
        width, height = rng.integers(1, 7, 2)
        polylines = []
        for _ in range(rng.integers(1, 4)):
            points = rng.uniform(-1, 1 + max(width, height), (rng.integers(3, 8), 2))
            if case % 3:
                # Whole and half coordinates, so that edges and vertices meet.
                points = np.round(points * (case % 3)) / (case % 3)
            polylines.append(points)
        if case % 5 == 0:
            polylines.append(polylines[0][::-1])
        coverage = scanline.fill_coverage(polylines, width, height)
        expected = _reference(polylines, width, height)
        assert coverage == pytest.approx(expected, abs=1e-6), f"case {case}"


def test_a_crowded_pixel_is_sampled() -> None:
    """A limit on the slabs of a pixel bounds the work for a crafted path."""
    rng = np.random.default_rng(858)
    # Many crossings, and many edges that run through all of a pixel.
    tangle = [rng.uniform(0, 3, (200, 2))]
    steep = rng.uniform(0, 1, (70, 4))
    hatch = [np.stack([x, [-1.0, 3.0, 3.0, -1.0]], axis=1) for x in steep]
    for polylines, width, height in ((tangle, 3, 3), (hatch, 1, 2)):
        coverage = scanline.fill_coverage(polylines, width, height)
        expected = _reference(polylines, width, height)
        assert coverage == pytest.approx(expected, abs=0.01)
        assert coverage != pytest.approx(expected, abs=1e-6), "nothing was sampled"


def test_thin_strips_in_one_pixel_keep_their_area() -> None:
    """A pixel with many edges is still exact if few of them share a height.

    The strips lie on the middles of equal slabs. A pixel that is read only
    there is either full of strips or empty.
    """
    for count in (8, 64, 1000):
        for turn in (1, -1):
            strips = [
                _rectangle(0.1, (j + 0.49) / count, 0.9, (j + 0.51) / count)[:: turn**j]
                for j in range(count)
            ]
            coverage = scanline.fill_coverage(strips, 1, 1)
            assert coverage[0, 0] == pytest.approx(0.016, abs=1e-6)


def test_a_grid_of_shapes_in_one_pixel_keeps_its_area() -> None:
    """A regular pattern has no height in common with the ones that are read."""
    side = (np.arange(32) + 0.1) / 32
    squares = [_rectangle(x, y, x + 0.7 / 32, y + 0.7 / 32) for x in side for y in side]
    # Wound alike, the mean winding tells the area.
    alike = scanline.fill_coverage(squares, 1, 1)
    assert alike[0, 0] == pytest.approx(0.49, abs=1e-6)
    in_turn = [s[:: (-1) ** (i + i // 32)] for i, s in enumerate(squares)]
    coverage = scanline.fill_coverage(in_turn, 1, 1)
    assert coverage[0, 0] == pytest.approx(0.49, abs=0.005)


def test_stacked_shapes_in_one_pixel_cancel() -> None:
    """Too many to search for crossings, and thinner than the heights sampled."""
    thin = _rectangle(0.1, 1 / 1024, 0.9, 11 / 1024)
    assert scanline.fill_coverage([thin] * 128, 1, 1)[0, 0] == 0.0


def test_a_pattern_that_beats_with_the_sampled_heights_keeps_its_area() -> None:
    """Rows and columns that cross, spaced near a step of the sampled heights."""
    rows = [_rectangle(0, (j + 0.001) / 49, 1, (j + 0.501) / 49) for j in range(49)]
    columns = [_rectangle((i + 0.001) / 64, 0, (i + 0.021) / 64, 1) for i in range(64)]
    coverage = scanline.fill_coverage(rows + columns, 1, 1)
    # Half the height in rows, and 0.02 of the width in columns, less the overlap.
    assert coverage[0, 0] == pytest.approx(0.5 + 0.02 - 2 * 0.5 * 0.02, abs=1e-6)


def test_slanted_stripes_that_fit_the_regular_cuts_keep_their_area() -> None:
    """Crossing stripes whose period in height is that of the cuts."""
    period, lean = 2 * 0.1 / 128, 0.1
    stripes = []
    for i in range(int((1 - lean) / period)):
        x, width = i * period, period / 2
        for top, bottom in ((x, x + lean), (x + lean, x)):
            stripes.append(
                np.array([[top, 0], [top + width, 0], [bottom + width, 1], [bottom, 1]])
            )
    # Two half-covering families under even-odd, apart from the slanted ends.
    coverage = scanline.fill_coverage(stripes, 1, 1)
    assert coverage[0, 0] == pytest.approx(0.475, abs=0.01)


def test_crossings_are_looked_for_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pairs of many pixels are not all held at once."""
    pairs: list[int] = []
    crossings = scanline._crossings

    def spy(q0: np.ndarray, q1: np.ndarray, later: np.ndarray) -> np.ndarray:
        pairs.append(int(later.sum()))
        return crossings(q0, q1, later)

    monkeypatch.setattr(scanline, "_crossings", spy)
    corner = np.arange(100)[:, None, None] * [1, 0]
    contours = corner + np.random.default_rng(858).uniform(0, 1, (100, 40, 2))
    whole = scanline.fill_coverage(list(contours), 100, 1)
    monkeypatch.setattr(scanline, "_BAND_PIECES", max(pairs) // 10)
    pairs.clear()
    assert scanline.fill_coverage(list(contours), 100, 1) == pytest.approx(
        whole, abs=1e-6
    )
    assert max(pairs) <= scanline._BAND_PIECES


def test_segments_left_of_a_tile_are_not_split_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Segments wholly left of a tile carry their winding without re-splitting (#1436)."""
    left_shapes = [_rectangle(-5.0, 0.1, -4.0, 0.9) for _ in range(40)]
    spanning = [_rectangle(-2.0, 0.0, 20.0, 1.0)]
    interior = [[(1.0, 0.1), (18.0, 0.9), (18.0, 0.1), (1.0, 0.9)]]
    polylines = left_shapes + spanning + interior
    expected = scanline.fill_coverage(polylines, 24, 1)

    split_lengths: list[int] = []
    orig_split = scanline._split

    def spy_split(
        p0: np.ndarray, p1: np.ndarray, axis: int, lo: float, hi: float
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if axis == 0:
            split_lengths.append(len(p0))
        return orig_split(p0, p1, axis, lo, hi)

    monkeypatch.setattr(scanline, "_BAND_PIECES", 8)
    monkeypatch.setattr(scanline, "_split", spy_split)
    actual = scanline.fill_coverage(polylines, 24, 1)

    assert actual == pytest.approx(expected, abs=1e-6)
    assert len(split_lengths) > 1
    assert max(split_lengths) <= 10


def test_empty_tile_keeps_carried_winding(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tile with no segments of its own still receives the carried winding (#1436)."""
    shape = [_rectangle(-5.0, 0.0, 12.0, 1.0)]
    expected = scanline.fill_coverage(shape, 16, 1)

    monkeypatch.setattr(scanline, "_BAND_PIECES", 2)
    actual = scanline.fill_coverage(shape, 16, 1)

    assert actual == pytest.approx(expected, abs=1e-6)
    assert actual[0, :12] == pytest.approx(1.0, abs=1e-6)
    assert actual[0, 12:] == pytest.approx(0.0, abs=1e-6)


def test_oversized_single_slab_is_subdivided(monkeypatch: pytest.MonkeyPatch) -> None:
    """A single slab with more than _BAND_PIECES active pieces uses _read_slab (#1436)."""
    stripes = [_rectangle(i / 40.0, 0.0, (i + 0.5) / 40.0, 1.0) for i in range(40)]
    # Add a shape extending off the left edge so odd_s == 1 is exercised too.
    left_cover = [_rectangle(-1.0, 0.0, 0.25, 1.0)]
    orig_read_slab = scanline._read_slab
    called: list[int] = []

    def spy_read_slab(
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
        called.append(budget)
        return orig_read_slab(s, first, last, x0, y0, x1, y1, y_at, odd_s, budget)

    for name, shapes in (("even", stripes), ("odd", stripes + left_cover)):
        with monkeypatch.context() as mp:
            expected = scanline.fill_coverage(shapes, 1, 1)
            called.clear()
            mp.setattr(scanline, "_BAND_PIECES", 16)
            mp.setattr(scanline, "_read_slab", spy_read_slab)
            actual = scanline.fill_coverage(shapes, 1, 1)

        assert actual == pytest.approx(expected, abs=1e-6), name
        assert called == [16], name


@pytest.mark.parametrize("budget", [1, 2, 5, 100])
@pytest.mark.parametrize("odd_s", [0, 1])
def test_read_slab_handles_duplicates_and_adjacent_floats(
    budget: int, odd_s: int
) -> None:
    """_read_slab matches exact alternating sum across degenerate x distributions."""
    base = 0.5
    xs_vals = np.array(
        [
            0.0,
            0.0,
            0.25,
            base,
            base,
            base,
            np.nextafter(base, 1.0),
            np.nextafter(base, 1.0),
            1.0,
        ]
    )
    n = len(xs_vals)
    x0 = xs_vals.copy()
    x1 = xs_vals.copy()
    y0 = np.zeros(n)
    y1 = np.ones(n)
    first = np.zeros(n, dtype=np.int64)
    last = np.ones(n, dtype=np.int64)

    w_delta, s_delta = scanline._read_slab(
        0, first, last, x0, y0, x1, y1, 0.5, odd_s, budget
    )
    expected_w = float(np.sum(1.0 - xs_vals))
    signed = 1.0 - np.sort(xs_vals)
    signed[1::2] *= -1.0
    expected_s = float(signed.sum()) * (1 - 2 * odd_s)
    assert w_delta == pytest.approx(expected_w, abs=1e-12)
    assert s_delta == pytest.approx(expected_s, abs=1e-12)


def test_only_a_pixel_that_needs_it_is_read_on_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The accumulation serves all the others, which is what keeps a path fast.

    A contour that does not come close to another one or to itself needs no
    such pixel. The one it starts in is read anyway, because two ends meet
    there.
    """
    read: list[int] = []
    even_odd = scanline._even_odd

    def spy(*args: np.ndarray) -> np.ndarray:
        read.append(len(args[-1]))
        return even_odd(*args)

    monkeypatch.setattr(scanline, "_even_odd", spy)
    angle = np.linspace(0, 2 * np.pi, 128, endpoint=False)
    circle = np.stack([np.cos(angle), np.sin(angle)], axis=1)
    ring = [50.3 + 40 * circle, 50.3 + 20 * circle[::-1]]
    beside = [_rectangle(9.5, 9.5, 40.5, 90.5), _rectangle(50.5, 9.5, 90.5, 90.5)]
    crossing = [40.3 + 30 * circle, 60.3 + 30 * circle]
    for polylines, most in ((ring, 2), (beside, 2), (crossing, 6)):
        read.clear()
        scanline.fill_coverage(polylines, 100, 100)
        assert sum(read) <= most


def test_a_nearly_horizontal_edge_does_not_overflow() -> None:
    """The slope of an edge that rises by next to nothing is not finite."""
    sliver = [(0.2, 0.0), (0.8, 5e-324), (0.5, 0.7)]
    with np.errstate(divide="raise", over="raise", invalid="raise"):
        once = scanline.fill_coverage([sliver], 1, 1)
        twice = scanline.fill_coverage([sliver, sliver], 1, 1)
    assert once[0, 0] == pytest.approx(0.21)
    assert twice[0, 0] == 0.0


@pytest.mark.parametrize(
    ("polyline", "area"),
    [
        (_rectangle(-5, -5, 21, 21), 256.0),  # over every edge at once
        (_rectangle(-5, -5, 8, 21), 8 * 16.0),  # off the left
        (_rectangle(8, -5, 21, 21), 8 * 16.0),  # off the right
        (_rectangle(-5, 8, 21, 21), 16 * 8.0),  # off the bottom
        (_rectangle(-1e5, -1e5, 1e5, 1e5), 256.0),  # far enough to be absurd
        (_rectangle(-30, -30, -20, -20), 0.0),  # wholly outside
    ],
)
def test_a_path_off_the_canvas_covers_what_is_on_it(
    polyline: list, area: float
) -> None:
    """Coverage is clipped to the canvas, not the path.

    The far case also pins that the work is bounded: cuts are made only at
    the grid lines the canvas has, so a path a hundred thousand pixels wide
    costs what one the size of the canvas costs.
    """
    assert scanline.fill_coverage([polyline], 16, 16).sum() == pytest.approx(area)


def test_a_contour_carrying_a_coordinate_that_is_not_a_number_is_dropped() -> None:
    """Whole, not segment by segment.

    A contour is closed implicitly, so dropping one segment of it leaves the
    rest open, and an open contour under signed-area accumulation leaks its
    winding across every row it touches rather than closing on itself.
    """
    square = _rectangle(2, 2, 14, 14)
    for bad in (np.nan, np.inf, -np.inf):
        broken = [(bad, 0.0), (3.0, 0.0), (3.0, 3.0)]
        coverage = scanline.fill_coverage([square, broken], 16, 16)
        assert np.isfinite(coverage).all(), bad
        assert coverage.sum() == 144.0, bad


@pytest.mark.parametrize(("width", "height"), [(0, 16), (16, 0), (0, 0), (-1, 16)])
def test_a_viewport_with_no_pixels_rasterizes_to_no_pixels(
    width: int, height: int
) -> None:
    coverage = scanline.fill_coverage([_rectangle(2, 2, 14, 14)], width, height)
    assert coverage.shape == (max(height, 0), max(width, 0))


@pytest.mark.parametrize(
    "polylines", [[], [[(3.0, 3.0)]], [[(2.0, 2.0), (8.0, 2.0), (2.0, 2.0)]]]
)
def test_a_path_with_no_area_draws_nothing(polylines: list) -> None:
    """No contour, a single point, and a contour that doubles back on itself."""
    assert scanline.fill_coverage(polylines, 16, 16).sum() == 0.0


def test_the_bands_the_canvas_is_summed_in_do_not_show() -> None:
    """Rows are split and accumulated a band at a time, to bound peak memory.

    A band boundary is a seam in the implementation and must not be one in
    the answer, so the same path is rasterized whole and one row at a time.
    """
    angle = np.linspace(0, 2 * np.pi, 512, endpoint=False)
    circle = np.stack([32 + 28 * np.cos(angle), 32 + 28 * np.sin(angle)], axis=1)
    diagonal = [(-10.0, -10.0), (70.0, 5.0), (5.0, 70.0)]

    whole = scanline.fill_coverage([circle, diagonal], 64, 64)

    for cells, pieces in ((67 * 1, 1), (67 * 7, 1 << 20), (1 << 22, 3)):
        banded = scanline.fill_coverage.__globals__
        saved = (banded["_BAND_CELLS"], banded["_BAND_PIECES"])
        banded["_BAND_CELLS"], banded["_BAND_PIECES"] = cells, pieces
        try:
            assert scanline.fill_coverage([circle, diagonal], 64, 64) == pytest.approx(
                whole, abs=1e-6
            ), f"a seam at {cells} cells / {pieces} pieces"
        finally:
            banded["_BAND_CELLS"], banded["_BAND_PIECES"] = saved


def test_a_straight_edge_is_not_subdivided() -> None:
    """PSD stores a straight edge as a cubic with both handles on the anchors.

    The second-difference bound alone reads that as maximally curved -- it is
    a degenerate parametrization, not a bend -- and would spend hundreds of
    points on a line. Most of the corpus is straight edges.
    """
    start = np.array([[0.0, 0.0]])
    end = np.array([[512.0, 0.0]])

    assert len(scanline.flatten_cubics(start, start, end, end)) == 1
    # A handle far enough off the chord to matter is still subdivided.
    bent = np.array([[256.0, 40.0]])
    assert len(scanline.flatten_cubics(start, bent, bent, end)) > 50


def test_a_handle_past_the_end_point_is_not_a_straight_line() -> None:
    """Flatness is distance from the *chord*, not from the line through it.

    Both handles here sit on that line, so every distance measures zero, but
    they reach a hundred pixels past the end point and the curve runs out
    along the line and back -- taken as one chord, an excursion far outside
    the flatness bound.
    """
    start, end = np.array([[0.0, 1.0]]), np.array([[1.0, 1.0]])
    far = np.array([[100.0, 1.0]])

    assert len(scanline.flatten_cubics(start, far, far, end)) > 50
    # Nudged off the line the excursion no longer cancels in signed area, so
    # a collinearity shortcut loses the coverage outright.
    polyline = scanline.flatten_cubics(
        start, np.array([[100.0, 1.002]]), np.array([[100.0, 0.998]]), end
    )
    assert scanline.fill_coverage([polyline], 110, 4).sum() > 0.05

    # A straight edge as PSD stores one -- handles on the anchors -- is still
    # taken in a single step, however long it is.
    assert len(scanline.flatten_cubics(start, start, end, end)) == 1


def test_a_curve_that_returns_to_its_own_start_is_not_a_straight_line() -> None:
    """The chord of a loop has no length, and a length is what the bound is.

    Both handles measure zero against a chord of zero length however far off
    they reach, so a collinearity short-circuit reads this teardrop as
    straight and flattens it to the single point it starts and ends on, and
    every square pixel of its coverage with it.
    """
    start = np.array([[5.0, 5.0]])
    polyline = scanline.flatten_cubics(
        start, np.array([[17.0, 13.0]]), np.array([[-7.0, 13.0]]), start
    )

    assert len(polyline) > 50
    assert scanline.fill_coverage([polyline], 24, 24).sum() == pytest.approx(
        28.8, abs=0.05
    )


def test_a_flattened_curve_stays_within_the_flatness_bound() -> None:
    """The polyline never strays further from its curve than it promises."""
    rng = np.random.default_rng(844)
    for _ in range(60):
        knots = rng.uniform(-60, 60, (4, 1, 2))
        polyline = scanline.flatten_cubics(*knots)
        t = np.linspace(0, 1, 2001)[:, None]
        s = 1 - t
        curve = (
            s**3 * knots[0]
            + 3 * s**2 * t * knots[1]
            + 3 * s * t**2 * knots[2]
            + t**3 * knots[3]
        )
        polyline = np.concatenate([polyline, knots[3]])
        nearest = np.full(len(curve), np.inf)
        for a, b in pairwise(polyline):
            along = b - a
            length = max(float(along @ along), 1e-300)
            where = np.clip(((curve - a) @ along) / length, 0, 1)[:, None]
            nearest = np.minimum(
                nearest, np.linalg.norm(curve - (a + where * along), axis=1)
            )
        assert nearest.max() <= scanline._FLATNESS
