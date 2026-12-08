import logging
import math
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, cast

import numpy as np
import pytest
import scipy.ndimage  # type: ignore[import-untyped]
import scipy.spatial  # type: ignore[import-untyped]
from PIL import Image

from psd_tools.api.mask import Mask
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite import composite, effects, paint, vector
from psd_tools.composite.composite import (
    Compositor,
    _is_shape_layer,
)
from psd_tools.composite.effects import (
    _BANDS,
    _distance_band,
    _grow,
    _signed_distance,
    stroke_bbox,
)
from psd_tools.composite.reach import stroke_reach
from psd_tools.composite.utils import readable
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Descriptor, Double, Enumerated, List
from psd_tools.terminology import Enum, Key, Klass

from ..utils import full_name
from .test_composite import _canvas, _mse, check_composite_quality

logger = logging.getLogger(__name__)


def test_stroke_effects_render_to_the_preview() -> None:
    """``stroke-effects.psd``'s stroke-bearing layers are shapes and pixels.

    Most covered pixels are at partial alpha, so it is a fixture about soft
    alpha before it is one about strokes.
    """
    check_composite_quality("effects/stroke-effects.psd", threshold=0.01)


@pytest.mark.parametrize(
    "name",
    ["Shape Rectangle", "Shape OutsetFrame", "Shape InsetFrame", "Shape CenterFrame"],
)
def test_a_shape_layers_stroke_leaves_its_faded_interior_alone(name: str) -> None:
    """A fill that fades inside the path is not stroked through (#886).

    These shapes are stored with an alpha ramp across the interior, and a
    stroke traced from that coverage paints across it at ``1 - alpha``.
    Photoshop strokes the path, so the layer is held to the preview over its
    own stroke box.
    """
    psd = PSDImage.open(full_name("effects/stroke-effects.psd"))
    layer = next(sub for sub in psd.descendants() if sub.name == name)
    reference = psd.numpy()
    color, _, alpha = composite(psd)
    result = np.concatenate((color, alpha), axis=2)

    x0, y0, x1, y1 = stroke_reach(layer)
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, psd.width), min(y1, psd.height)
    error = _mse(reference[y0:y1, x0:x1], result[y0:y1, x0:x1])
    assert error <= 2e-3, f"{name}: {error:.3e}"


@pytest.mark.parametrize(
    "filename",
    [
        "effects/shape-stroke-raster-mask.psd",
        "effects/shape-stroke-raster-mask-density.psd",
    ],
)
def test_a_masked_shape_layers_stroke_is_cut_by_its_raster_mask(
    filename: str,
) -> None:
    """The stroke of a shape layer that also has a raster mask (#886).

    Both are ``stroke-effects.psd``'s ``Shape Rectangle`` -- a fill that fades
    across the path -- on a 40x40 canvas, with a raster mask that reveals
    everything right of ``x = 12`` and so cuts the stroke ring and the interior
    in two. The second sets the mask's density to 50%. Photoshop's preview is
    the reference: the path interior takes the mask's coverage, and the ring is
    neither left whole nor faded with the fill.
    """
    psd = PSDImage.open(full_name(filename))
    layer = next(sub for sub in psd.descendants() if sub.has_mask())
    assert layer.has_vector_mask() and layer.mask is not None
    check_composite_quality(filename, threshold=1e-4)
    # The cut is a hard edge the stroke has to reach, in pixels.
    assert layer.mask.bbox[0] == 12


@pytest.mark.parametrize("force", [False, True])
def test_a_forced_outside_stroke_is_as_wide_as_the_stroke(force: bool) -> None:
    """The outside stroke ends ``size`` px past the path's right edge (#953)."""
    psd = PSDImage.open(full_name("effects/shape-stroke-raster-mask.psd"))
    layer = next(sub for sub in psd.descendants() if sub.has_mask())
    effect = next(iter(readable(layer, "stroke")))
    size = int(effect.descriptor[b"Sz  "].value)
    assert layer.vector_mask is not None
    right = round(layer.vector_mask.bbox[2] * psd.width)

    color, _, _ = composite(psd, force=force)
    background = color[14, psd.width - 1, 0]
    row = color[14, right + size : right + size + 6, 0]
    assert np.allclose(row, background, atol=1e-3)


def test_a_shape_layer_without_a_stroke_does_not_rasterize_its_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The path is only read for a layer that has a stroke to trace (#886)."""
    psd = PSDImage.open(full_name("blend-modes/color-burn.psd"))
    layers = [sub for sub in psd.descendants() if _is_shape_layer(sub)]
    assert layers and not any(readable(sub, "stroke") for sub in layers)

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("path rasterized for a layer with no stroke")

    monkeypatch.setattr(Compositor, "_path_interior", staticmethod(refuse))
    composite(psd)


def test_a_traced_shape_reads_its_interior_from_the_path_and_its_edge_from_pixels() -> (
    None
):
    """``_path_interior()`` swaps only the pixels the path covers whole (#886).

    ``Shape Ellipse`` is stored with a fading alpha and an antialiased edge.
    The trace on the canvas and the wider re-read through a viewport too small
    to hold the layer are two routes to the same coverage, and have to agree.
    """
    psd = PSDImage.open(full_name("effects/stroke-effects.psd"))
    layer = next(sub for sub in psd.descendants() if sub.name == "Shape Ellipse")
    stored = layer.numpy("shape")
    assert stored is not None
    middle = (layer.height // 2, layer.width // 2, 0)
    assert 0.0 < stored[middle] < 1.0

    whole = _canvas(psd)
    source = whole._resolve_source(layer, layer.clip_layers)
    shape = whole._path_interior(
        layer, whole._viewport, source.shape_mask, source.shape
    )
    traced = whole._trace_shape(layer, layer.bbox, shape, traces_mask=False)
    assert traced.shape == stored.shape
    assert traced[middle] == 1.0
    # Where the path is not whole, Photoshop's own coverage stands.
    path = vector.draw_vector_mask(layer, layer.bbox)
    edge = (path > 0.0) & (path < 1.0 - 1e-5)
    assert edge.any()
    assert np.array_equal(traced[edge], stored[edge])

    x0, y0, x1, y1 = layer.left + 4, layer.top + 4, layer.right - 4, layer.bottom - 4
    narrow = Compositor(
        (x0, y0, x1, y1),
        np.ones((y1 - y0, x1 - x0, 3), dtype=np.float32),
        np.zeros((y1 - y0, x1 - x0, 1), dtype=np.float32),
    )
    reread = narrow._trace_shape(
        layer,
        layer.bbox,
        narrow._resolve_source(layer, layer.clip_layers).shape,
        traces_mask=False,
    )
    assert np.array_equal(reread, traced)


def test_a_partly_antialiased_shape_keeps_its_stroke_close() -> None:
    """``shape-fx2.psd`` is a polygon with a 4 px inset stroke (#799).

    Partial alpha lies along the antialiased polygon edges, so it tells the
    coverage reading from the iso-contour one. Its *fill opacity is zero*, so
    the effect alone covers it, and its alpha is Photoshop's own (#846).

    The threshold is tighter than the 0.01 used elsewhere, to separate the two
    boundary readings.
    """
    check_composite_quality("effects/shape-fx2.psd", threshold=2e-4)


@pytest.mark.parametrize("force", [False, True])
def test_stroke_traces_the_layer_where_it_runs_off_the_canvas(force: bool) -> None:
    """A stroke follows the layer's edge, not the edge of the canvas (#804).

    ``stroke-effect-transparent-shape.psd`` is a 32x32 document holding one
    shape layer with bbox ``(-2, -2, 34, 34)``, a path running ``(-1, -1)`` to
    ``(33, 33)`` and a 4 px inset stroke, so the rectangle's left edge is a
    pixel off-canvas. A stroke traced from coverage clipped to the
    compositor's own viewport finds that pixel zero-filled, and lands the ring
    on ``0..3`` measured from the canvas edge instead of on ``-1..2`` measured
    from the layer's.

    Both force modes, because they reach the coverage by different routes:
    the stored alpha channel, and the vector mask redrawn from the path. They
    agree to the last bit, because a redrawn mask is the area the path covers
    and this path's vertices are all integers, so there is nothing for the two
    routes to disagree about (#844).
    """
    psd = PSDImage.open(full_name("effects/stroke-effect-transparent-shape.psd"))
    result = composite(psd, force=force)[0]

    # Three columns of stroke and then the layer's green interior. The pixels
    # rather than the error alone: at 4 px wide the ring is off by one column,
    # which a whole-image bound only registers as "smaller".
    stroke, interior = result[16, 1], result[16, 3]
    assert np.allclose(stroke, result[16, 0], atol=1 / 255.0)
    assert not np.allclose(stroke, interior, atol=1 / 255.0)
    assert np.allclose(interior, result[16, 4], atol=1 / 255.0)

    # Both force modes meet this identically, orders of magnitude under it.
    assert _mse(psd.numpy(), result) <= 1e-9


def test_stroke_ignores_a_viewport_narrower_than_the_layer() -> None:
    """Asking for less of a layer must not move its stroke (#804).

    No off-canvas geometry needed: a viewport that cuts through the layer
    zero-fills the rest of the coverage the same way, so a stroke traced from
    that copy runs down the cut as if the square ended there. The wide render
    is the reference because it is the one the fixture's own test already pins
    to Photoshop.
    """
    psd = PSDImage.open(full_name("effects/center-stroke-sizes.psd"))
    layer = next(sub for sub in psd if sub.name == "Size 7")
    assert layer.bbox == (144, 16, 160, 32)

    wide = composite(layer, viewport=(140, 12, 164, 36), as_layer=True)
    cut = composite(layer, viewport=(140, 12, 152, 36), as_layer=True)
    for name, w, c in zip(("color", "shape", "alpha"), wide, cut, strict=True):
        assert np.array_equal(c, w[:, :12]), name


def test_double_stroke_effects() -> None:
    """Two stroke effects on one layer render close to Photoshop (#798)."""
    check_composite_quality("effects/double-stroke-effects.psd", threshold=0.01)


@pytest.mark.parametrize(
    ("filename",),
    [
        ("effects/shape-fx.psd",),
    ],
)
def test_effects_disabled(filename: str) -> None:
    check_composite_quality(filename, threshold=0.01)


def test_outside_stroke_reaches_outside_bbox() -> None:
    """An outset stroke is drawn outside the layer it outlines (#792).

    ``outside-stroke.psd`` is a 16x16 pixel square whose content fills its
    bounding box exactly, with a 3 px outset stroke -- so the entire stroke
    falls outside the box, and drawing it on the box alone loses all of it.
    The alpha bounds are asserted rather than only the error, because a stroke
    dropped in full and a stroke merely mis-shaded both raise the error while
    only the former moves the bounds.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    assert psd[0].bbox == (8, 8, 24, 24)
    # Photoshop's own preview of this file, i.e. the 3 px stroke on every side.
    expected = (5, 5, 27, 27)
    preview = psd.topil()
    assert preview is not None
    assert preview.getchannel("A").getbbox() == expected
    composited = psd.composite(ignore_preview=True)
    assert composited is not None
    assert composited.getchannel("A").getbbox() == expected
    check_composite_quality("effects/outside-stroke.psd", threshold=0.01)


def test_outside_stroke_fills_expanded_viewport() -> None:
    """An explicitly widened viewport receives the stroke, not just padding.

    This is the shape the report took: a stroke drawn on the layer's bounding
    box whatever room the viewport offers turns the extra room into
    transparent margin and nothing else.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    left, top, right, bottom = layer.bbox
    padding = 3
    image = layer.composite(
        viewport=(left - padding, top - padding, right + padding, bottom + padding)
    )
    assert image is not None
    assert image.size == (22, 22)
    assert image.getchannel("A").getbbox() == (0, 0, 22, 22)


# How far a centered stroke of each nominal size reaches outside the layer, read
# off Photoshop's own render of ``center-stroke-sizes.psd``. The progression is
# ceil(size / 2), which is what makes it a formula rather than one measurement:
# an implementation that truncated instead reached 1 px for every odd size.
_CENTERED_REACH = {1: 1, 2: 1, 3: 2, 5: 3, 7: 4}

# How far around a square to look when measuring its stroke. Wide enough that
# no stroke here fills it -- _outward_reach() asserts that, because a window
# the coverage touches reports a lower bound rather than a measurement.
_PAD = 12


def _outward_reach(
    alpha: np.ndarray, bbox: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """How far non-zero alpha extends past ``bbox``, per side.

    Measured in absolute coordinates within a window ``_PAD`` px around
    ``bbox``. The window is clamped to the canvas, since a negative slice bound
    would otherwise index from the far edge and quietly measure another square.
    """
    left, top, right, bottom = bbox
    height, width = alpha.shape
    x0, y0 = max(left - _PAD, 0), max(top - _PAD, 0)
    x1, y1 = min(right + _PAD, width), min(bottom + _PAD, height)
    assert (left - x0, top - y0, x1 - right, y1 - bottom) == (_PAD,) * 4, (
        f"{bbox} sits within {_PAD} px of the canvas edge, so the window that "
        f"measures it is clipped and the reach it reports is a lower bound"
    )

    ys, xs = np.nonzero(alpha[y0:y1, x0:x1])
    assert len(xs), f"no coverage at all within {_PAD} px of {bbox}"
    reach = (
        left - (x0 + int(xs.min())),
        top - (y0 + int(ys.min())),
        (x0 + int(xs.max()) + 1) - right,
        (y0 + int(ys.max()) + 1) - bottom,
    )
    assert max(reach) < _PAD, (
        f"coverage reaches the edge of the measuring window around {bbox}, so "
        f"{reach} is a lower bound rather than the real reach"
    )
    return reach


def test_centered_stroke_reach_matches_photoshop() -> None:
    """A centered stroke straddles the layer edge as far as Photoshop's (#792).

    ``center-stroke-sizes.psd`` holds five squares carrying centered strokes of
    1, 2, 3, 5 and 7 px. Every side of every square is checked against the same
    measurement taken from Photoshop's own render of the file, so this pins the
    whole progression rather than a single size: a truncated dilation radius
    is correct at the small widths and wrong at the larger odd ones.
    """
    psd = PSDImage.open(full_name("effects/center-stroke-sizes.psd"))
    preview = psd.topil()
    composited = psd.composite(ignore_preview=True)
    assert preview is not None and composited is not None
    reference = np.asarray(preview.convert("RGBA"), dtype=np.uint8)[:, :, 3]
    result = np.asarray(composited.convert("RGBA"), dtype=np.uint8)[:, :, 3]

    measured = {}
    for layer in psd:
        strokes = list(layer.effects.find("stroke"))
        if not strokes:  # The empty layer the document was created with.
            continue
        # Effects.find() is typed as the base _Effect; ``size`` lives on the
        # concrete Stroke class it actually returns.
        size = int(getattr(strokes[0], "size"))
        expected = _outward_reach(reference, layer.bbox)
        assert expected == (_CENTERED_REACH[size],) * 4, (
            f"Photoshop's own render of the {size} px stroke moved"
        )
        assert _outward_reach(result, layer.bbox) == expected, (
            f"{size} px centered stroke does not reach as far as Photoshop's"
        )
        measured[size] = expected[0]
    assert measured == _CENTERED_REACH

    check_composite_quality("effects/center-stroke-sizes.psd", threshold=0.01)


# How deep an inset stroke of each nominal size reaches into the layer, read
# off Photoshop's own render of ``inset-stroke-sizes.psd``. The progression is
# the size itself, unrounded: the ring is exactly as many pixels thick as the
# stroke asks for, which is what makes the anchor a measurement rather than a
# fit. An anchor half a pixel out lands the ring on a fractional coverage
# instead, and one a whole pixel out changes every number in the table.
_INSET_DEPTH = {1: 1, 2: 2, 3: 3, 5: 5, 7: 7}


def _inward_depth(
    stroke: np.ndarray, bbox: tuple[int, int, int, int]
) -> tuple[int, ...]:
    """How far solid stroke runs inward from each side of ``bbox``.

    Measured along the middle row and column, so the count is the thickness of
    one side of the ring rather than anything about its corners.
    """
    left, top, right, bottom = bbox
    row, column = stroke[(top + bottom) // 2], stroke[:, (left + right) // 2]

    def run(values: np.ndarray) -> int:
        outside = np.flatnonzero(~values)
        return int(outside[0]) if len(outside) else len(values)

    return (
        run(row[left:right]),
        run(column[top:bottom]),
        run(row[left:right][::-1]),
        run(column[top:bottom][::-1]),
    )


def test_inset_stroke_depth_matches_photoshop() -> None:
    """An inset stroke reaches as far into the layer as Photoshop's (#799).

    ``inset-stroke-sizes.psd`` sweeps inset sizes the way
    ``center-stroke-sizes.psd`` sweeps centered ones: five 16x16 squares
    carrying inset strokes of 1, 2, 3, 5 and 7 px. It is the fixture that
    settles where Photoshop anchors an inset stroke, which #799 opened
    undecided -- the other hard-edged inset in the corpus measures a *clipped*
    layer, which makes the anchor look a pixel out.

    The whole progression is pinned rather than one size, because the
    candidate anchors differ from this one by a constant: half a pixel out
    and every ring picks up a fractional edge, a pixel out and every ring is
    the wrong thickness. Each of those four shifts fails this test.

    It pins the anchor and not the primitive, though: a dilation's blob
    crosses this threshold at the same depth for all five sizes. What
    separates the two is :py:func:`test_hard_edged_stroke_matches_photoshop`,
    which reads every pixel rather than the depth of one run.
    """
    psd = PSDImage.open(full_name("effects/inset-stroke-sizes.psd"))
    preview = psd.topil(apply_icc=False)
    composited = psd.composite(ignore_preview=True, apply_icc=False)
    assert preview is not None and composited is not None
    # The stroke is the only red in the file, the squares under it being blue.
    reference = np.asarray(preview.convert("RGB"), dtype=np.int16)[:, :, 0] > 128
    result = np.asarray(composited.convert("RGB"), dtype=np.int16)[:, :, 0] > 128

    measured = {}
    for layer in psd:
        strokes = list(layer.effects.find("stroke"))
        if not strokes:  # The empty layer the document was created with.
            continue
        # Effects.find() is typed as the base _Effect; ``size`` lives on the
        # concrete Stroke class it actually returns.
        size = int(getattr(strokes[0], "size"))
        # The square fills its bounding box, so the layer has no uncovered
        # pixel of its own to measure an edge against, and an inset stroke
        # vanishes entirely unless stroke_bbox() grants it one.
        coverage = layer.numpy("shape")
        assert coverage is not None and bool((coverage == 1.0).all()), (
            f"the {size} px square no longer covers its own bounding box, so "
            f"it no longer exercises the missing boundary pixel"
        )
        expected = _inward_depth(reference, layer.bbox)
        assert expected == (_INSET_DEPTH[size],) * 4, (
            f"Photoshop's own render of the {size} px stroke moved"
        )
        assert _inward_depth(result, layer.bbox) == expected, (
            f"{size} px inset stroke does not reach as deep as Photoshop's"
        )
        measured[size] = expected[0]
    assert measured == _INSET_DEPTH


def test_second_stroke_traces_the_layer() -> None:
    """Every stroke effect outlines the layer, not the stroke before it (#798).

    ``double-stroke-effects.psd`` is one rectangle carrying a red outset stroke
    and a blue inset stroke -- the only layer in the corpus with more than one.
    Tracing the second stroke from the first one's mask insets the red ring
    rather than the layer, which both leaves the blue ring unpainted and
    paints over the red one. Both rings are read off Photoshop's own render
    and both are checked, since the defect moves each of them for a different
    reason.
    """
    psd = PSDImage.open(full_name("effects/double-stroke-effects.psd"))
    # ICC is off on both sides: the fixture carries a profile, and the ring
    # pixel counts below are a calibration this test asserts exactly, so they
    # should not move with the installed color management library.
    preview = psd.topil(apply_icc=False)
    composited = psd.composite(ignore_preview=True, apply_icc=False)
    assert preview is not None and composited is not None
    reference = np.asarray(preview.convert("RGB"), dtype=np.int16)
    result = np.asarray(composited.convert("RGB"), dtype=np.int16)

    outset = (reference[:, :, 0] > 128) & (reference[:, :, 2] < 128)
    inset = (reference[:, :, 2] > 128) & (reference[:, :, 0] < 128)
    assert (int(outset.sum()), int(inset.sum())) == (104, 96), (
        "Photoshop's own render of the two rings moved, so the pixels this "
        "test measures are no longer the ones it was calibrated against"
    )

    # Far from both a painted ring and a painted-over one: the gap this
    # separates is the whole ring, not a shading tweak.
    floor = 192
    assert int(result[:, :, 0][outset].min()) >= floor, (
        "the outset stroke is painted over, which is what happens when the "
        "inset stroke traces it instead of the layer"
    )
    assert int(result[:, :, 2][inset].min()) >= floor, (
        "the inset stroke is missing from the layer's inner edge, which is "
        "where it lands only when it traces the layer"
    )


@pytest.mark.parametrize(
    ("filename",),
    [
        ("effects/outside-stroke.psd",),
        ("effects/center-stroke-sizes.psd",),
        ("effects/inset-stroke-sizes.psd",),
        ("effects/double-stroke-effects.psd",),
    ],
)
def test_hard_edged_stroke_matches_photoshop(filename: str) -> None:
    """A stroke on a hard-edged mask lands where Photoshop puts it (#799).

    Every file holds squares with no partial alpha, so the boundary the stroke is
    measured from is a fact, not a modelling choice. Straight runs match
    Photoshop exactly, since a ramp linear in distance is the exact area of a
    pixel cut by a straight edge. Only the corner arcs, where the ramp
    approximates a curved cut, differ, hence a bound rather than equality; the
    bound is tighter than the 0.01 used elsewhere. The inset files have no arcs
    (an inset of a convex polygon is a polygon) and match exactly.
    """
    check_composite_quality(filename, threshold=1e-4)


def test_a_feathered_mask_takes_the_stroke_over_its_whole_ramp() -> None:
    """Photoshop's answer to #799's fourth item, rendered.

    ``feathered-stroke.psd`` is six 16x16 squares whose layer mask is a linear
    alpha ramp, carrying outset, inset and centered strokes at two sizes. It
    exists because nothing in the corpus could tell two boundary definitions
    apart: on a hard-edged mask the 0.5 iso-contour and the coverage reading
    name the same line, and every stroke fixture the corpus had was hard.

    The ramp columns are what separates them. Photoshop's stroke fades
    monotonically across the ramp because every pixel of it states where the
    boundary falls within itself; the iso-contour reading puts a ``size`` px
    band somewhere in the middle and leaves both ends bare, which shows up
    here as a profile that is not even monotone.

    The profile is asserted against Photoshop's own render to within a
    quantization step, which is what compositing the effect into the layer
    rather than onto the finished backdrop buys (#846); the test below states
    the arithmetic the values come from.
    """
    psd = PSDImage.open(full_name("effects/feathered-stroke.psd"))
    reference = psd.numpy()[..., :3]
    result = composite(psd)[0]

    layer = next(sub for sub in psd if sub.name == "Outset 3")
    x0, y = layer.bbox[0], (layer.bbox[1] + layer.bbox[3]) // 2
    ramp = result[y, x0 : x0 + 6, 1]
    assert np.all(np.diff(ramp) > 0), (
        f"the stroke does not fade across the ramp: {ramp}"
    )
    assert np.allclose(ramp, reference[y, x0 : x0 + 6, 1], atol=1 / 255.0)

    # Tight enough to separate the coverage reading from the iso-contour one.
    check_composite_quality("effects/feathered-stroke.psd", threshold=2e-4)


def _channel(layer: Any, name: str) -> np.ndarray:
    """``layer.numpy(name)``, asserted present so the arithmetic can index it."""
    channel = layer.numpy(name)
    assert channel is not None, f"{layer.name!r} has no {name}"
    return channel


def _stroke_paint(psd: PSDImage, layer: Any) -> np.ndarray:
    """The colour the layer's one stroke effect paints, from its descriptor."""
    effect = next(iter(layer.effects.find("stroke")))
    color, _ = paint.draw_solid_color_fill(
        (0, 0, 1, 1), psd.color_mode, effect.descriptor
    )
    assert color is not None
    return color[0, 0]


@pytest.mark.parametrize("name", ["Outset", "Inset", "Center"])
@pytest.mark.parametrize("size", [3, 6])
def test_a_stroke_is_composited_into_the_layer_not_onto_the_backdrop(
    name: str, size: int
) -> None:
    """#846's table, as the arithmetic it is a table of.

    Solving ``feathered-stroke.psd``'s render for the weights of the three
    colours a pixel of it can be made from -- the layer's fill ``L``, the
    stroke's paint ``S`` and the background ``B`` -- gives, across the ramp
    where the layer's own coverage is ``alpha``:

    ===========  =========  ==========  ==============
    position     w(L)       w(S)        w(B)
    ===========  =========  ==========  ==============
    outset       ``alpha``  ``1-alpha`` 0
    inset        0          ``alpha``   ``1 - alpha``
    centered     0          1           0
    ===========  =========  ==========  ==============

    An outset stroke is opaque across the whole of the layer's soft skirt and
    the layer sits *over* it; an inset one is opaque too and knocks the layer
    out from under itself, leaving the layer's own alpha as the group's; a
    centered one is the two together. There is no ``B`` term in the first two
    for any stroke position, which painting the effect onto the finished
    composite cannot reproduce: that gives
    ``t*S + (1 - t)*(alpha*L + (1 - alpha)*B)``.

    Both renders are checked against the closed form -- Photoshop's and
    psd-tools' -- because the two agreeing is not the point. Agreeing on
    *this* is what says the effect went into the layer.

    The centered rows are a control rather than a witness: there the stroke
    is opaque over the whole ramp, so ``t`` is 1 and the ``B`` term painting
    onto the finished composite leaves behind is multiplied away. Only the
    other four tell the two orders apart.
    """
    psd = PSDImage.open(full_name("effects/feathered-stroke.psd"))
    reference = psd.numpy()[..., :3]
    result = composite(psd)[0]

    layer = next(sub for sub in psd if sub.name == f"{name} {size}")
    background = _channel(psd[0], "color")[0, 0]
    fill = _channel(layer, "color")[0, 0]
    stroke = _stroke_paint(psd, layer)

    # The ramp columns, which is where the layer's coverage is partial. The
    # mask is what carries it; the layer's own raster is opaque over its box.
    y = (layer.bbox[1] + layer.bbox[3]) // 2
    x0 = layer.bbox[0]
    mask_bbox = cast(Mask, layer.mask).bbox
    mask = _channel(layer, "mask")
    start = x0 - mask_bbox[0]
    alpha = mask[y - mask_bbox[1], start : start + 6, 0]
    assert np.all(np.diff(alpha) > 0) and alpha[-1] < 1.0, alpha
    alpha = alpha[:, None]

    if name == "Outset":
        expected = alpha * fill + (1.0 - alpha) * stroke
    elif name == "Inset":
        expected = alpha * stroke + (1.0 - alpha) * background
    else:
        expected = np.tile(stroke, (len(alpha), 1))

    # A quantization step: the preview is 8-bit, and the closed form is not.
    assert np.allclose(reference[y, x0 : x0 + 6], expected, atol=1 / 255.0)
    assert np.allclose(result[y, x0 : x0 + 6], expected, atol=1 / 255.0)


@pytest.mark.parametrize(
    ("name", "before"),
    [
        ("Raster Rectangle", 9.4e-3),
        ("Raster Ellipse", 6.4e-3),
        ("Raster OutsetFrame", 4.8e-3),
        ("Raster InsetFrame", 4.0e-2),
    ],
)
def test_a_soft_edged_pixel_layer_renders_its_stroke_to_the_preview(
    name: str, before: float
) -> None:
    """The same rule, per layer, on a fixture that was never authored for it.

    ``stroke-effects.psd``'s four soft-edged *pixel* layers are 90-92% partial
    alpha, so the ``B`` term a backdrop-composited effect leaves behind is on
    almost every pixel of them, and each carries a stroke of a different
    position (#846). Each is measured over its own stroke box against
    Photoshop's preview, and held to two orders under the ``before`` score
    that parametrizes it.

    Per layer rather than over the document, because the document's own score
    is dominated by its *shape* layers, which are wrong for an unrelated
    reason. A whole-image bound
    could not separate four improved layers from noise.
    """
    psd = PSDImage.open(full_name("effects/stroke-effects.psd"))
    layer = next(sub for sub in psd.descendants() if sub.name == name)
    reference = psd.numpy()
    color, _, alpha = composite(psd)
    result = np.concatenate((color, alpha), axis=2)

    # Clamped: a stroke reaches past the canvas, and a negative index would
    # wrap the slice round to the far side of it.
    x0, y0, x1, y1 = stroke_reach(layer)
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, psd.width), min(y1, psd.height)
    error = _mse(reference[y0:y1, x0:x1], result[y0:y1, x0:x1])
    assert error <= 2e-5, f"{name}: {error:.3e}"
    assert error < before / 100.0


def test_an_antialiased_edge_is_stroked_from_its_own_coverage() -> None:
    """One partial pixel moves the whole stroke, by exactly its coverage (#799).

    ``antialiased-stroke-edge.psd`` is six opaque 16x16 squares whose first and
    last columns carry a single antialiased pixel, at 25%, 50% and 75%. That
    pixel is the only thing that differs between the three, so where the
    stroke's far edge lands is a direct readout of how the boundary was
    located: from coverage it moves with it, and from the 0.5 iso-contour it
    snaps to the pixel edge and two of the three come out identical.

    The far edge rather than the whole square, because that one pixel is what
    the fixture exists to move: reading the iso-contour instead leaves the
    outer two indistinguishable and the middle one a whole pixel of stroke
    short.
    """
    psd = PSDImage.open(full_name("effects/antialiased-stroke-edge.psd"))
    reference = psd.numpy()[..., :3]
    result = composite(psd)[0]

    fringes = []
    for layer in psd:
        if not layer.name.startswith("Outset"):
            continue
        x1, y = layer.bbox[2], (layer.bbox[1] + layer.bbox[3]) // 2
        assert result[y, x1 + 2, 0] == pytest.approx(
            reference[y, x1 + 2, 0], abs=2 / 255.0
        ), layer.name
        fringes.append(float(result[y, x1 + 2, 0]))
    # Monotone in the coverage, which is the property the iso-contour loses.
    assert np.all(np.diff(fringes) < 0), fringes

    # A whole-image bound is the weaker half of this test, which is why the
    # pixels above are asserted at all.
    check_composite_quality("effects/antialiased-stroke-edge.psd", threshold=2e-4)


def test_distance_band_covers_its_width_on_a_pixel_boundary() -> None:
    """A stroke of width *w* covers *w* pixels of coverage, fractional *w* too.

    A dilation pen built from ``disk(r)`` with an integer ``r`` cannot do
    this: a 3 px centered stroke reaches 1 px or 2 px per side and never the
    1.5 it asks for, whichever of the two is rounded to (#796). A band in a
    distance field has no such step, and this pins the property that makes it
    worth having.

    The boundary here falls exactly on a pixel edge, which is the case the
    identity holds for. Where it cuts through a pixel instead, that pixel is
    reseeded from its own coverage and the reseeding does not re-propagate, so
    the field stops being 1-Lipschitz just where the band sits and the total
    drifts by up to half a pixel. That is a property of the primitive as #799
    specifies it, and squaring it away is that issue's fourth tracking item.
    """
    # A single hard vertical edge, covered on the left and empty on the right.
    alpha = np.zeros((1, 12), dtype=np.float32)
    alpha[:, :6] = 1.0
    distance = _signed_distance(alpha)
    # Pixel centres sit half a pixel off the boundary, and the sign says which
    # side: this is the measurement everything below is derived from.
    assert distance[0].tolist() == [
        -5.5,
        -4.5,
        -3.5,
        -2.5,
        -1.5,
        -0.5,
        0.5,
        1.5,
        2.5,
        3.5,
        4.5,
        5.5,
    ]

    for width in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        outset = float(_distance_band(distance, 0.0, width).sum())
        assert outset == pytest.approx(width), f"outset stroke of {width} px"
        inset = float(_distance_band(distance, -width, 0.0).sum())
        assert inset == pytest.approx(width), f"inset stroke of {width} px"
        centered = float(_distance_band(distance, -width / 2.0, width / 2.0).sum())
        assert centered == pytest.approx(width), f"centered stroke of {width} px"


def test_centered_band_straddles_the_edge_evenly() -> None:
    """A centered stroke puts half its width on each side of the boundary.

    Asserted separately from the total width above, because a band anchored to
    one side would still total the right coverage while sitting entirely in the
    layer -- which is what an inset stroke is, not a centered one.
    """
    alpha = np.zeros((1, 12), dtype=np.float32)
    alpha[:, :6] = 1.0
    distance = _signed_distance(alpha)
    band = _distance_band(distance, -1.5, 1.5)[0]
    assert float(band[:6].sum()) == pytest.approx(1.5), "coverage inside the layer"
    assert float(band[6:].sum()) == pytest.approx(1.5), "coverage outside the layer"


def _stroke_descriptor(style: bytes, size: float) -> Descriptor:
    """The two keys :py:func:`draw_stroke_effect` reads to place a stroke."""
    color = Descriptor(classID=Klass.RGBColor.value)
    color[Key.Red] = Double(255.0)
    color[Key.Green] = Double(0.0)
    color[Key.Blue] = Double(0.0)
    desc = Descriptor(classID=b"FrFX")
    desc[Key.Style] = Enumerated(typeID=b"FStl", enum=style)
    desc[Key.SizeKey] = Double(size)
    desc[Key.PaintType] = Enumerated(typeID=b"FrFl", enum=Enum.SolidColor)
    desc[Key.Color] = color
    return desc


@pytest.mark.parametrize(
    "style",
    [Enum.OutsetFrame, Enum.InsetFrame, Enum.CenteredFrame, b"nope"],
    ids=["outset", "inset", "centered", "unrecognised"],
)
@pytest.mark.parametrize("size", [0.0, -1.0], ids=["zero", "negative"])
def test_a_stroke_of_no_width_draws_nothing(style: bytes, size: float) -> None:
    """A stroke sized 0 is invisible, not an exception (#805 review).

    Photoshop's own UI will not author one, but ``Stroke.size`` defaults to 0.0
    at the API level and a descriptor can carry it, so both primitives have to
    survive it, and neither does so without a guard. The dilation's pen is
    ``disk(-1)``, which comes back empty and makes the rank filter it feeds
    assert; the band's limits collapse to a point, and it paints a quarter of
    a pixel wherever the boundary falls exactly on a pixel centre.

    Both halves are covered here -- the hard-edged square for the pen, the
    half-covered pixel for the band -- because each path only fails on one of
    them, and a square alone lets the band through.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    square = np.zeros((9, 9, 1), dtype=np.float32)
    square[3:6, 3:6] = 1.0
    # An exactly half-covered pixel sits at distance 0, which is where the
    # collapsed band leaks; the square has no pixel there at all.
    straddled = np.zeros((1, 8, 1), dtype=np.float32)
    straddled[:, :4] = 1.0
    straddled[:, 4] = 0.5

    for shape, viewport in ((square, (0, 0, 9, 9)), (straddled, (0, 0, 8, 1))):
        _, mask = effects.draw_stroke_effect(
            viewport, shape, _stroke_descriptor(style, size), psd
        )
        assert float(mask.sum()) == 0.0, f"{style!r} stroke of {size} px painted"


@pytest.mark.parametrize(
    ("style", "inside"),
    [(Enum.OutsetFrame, 0.0), (Enum.InsetFrame, 1.0), (Enum.CenteredFrame, 0.5)],
    ids=["outset", "inset", "centered"],
)
def test_the_split_band_accounts_for_the_whole_stroke(
    style: bytes, inside: float
) -> None:
    """The two halves are the band divided, never the band changed (#846).

    Where a stroke goes depends on which side of the layer's boundary it falls
    -- inside it paints over the layer, outside it paints beside -- so the
    band comes back split. It is split as a *share*, so what the two sum to is
    exactly what :py:func:`draw_stroke_effect` draws: drawing the halves
    separately would not, because :py:func:`_distance_band` multiplies the two
    edges' ramps, which is the area of a pixel cut by a straight edge only
    while the band is a pixel wide or more, and halving the band halves both.

    Which side each pixel's share lands on is asserted per pixel and not only
    in the total, since a 1 px centered band on this input divides evenly and
    a total alone cannot tell the two halves apart -- nor from a band halved
    outright.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    # A wider layer than band, so there are pixels on both sides that the band
    # reaches and that state a side of their own.
    covered = 5
    straddled = np.zeros((1, 12, 1), dtype=np.float32)
    straddled[:, :covered] = 1.0
    straddled[:, covered] = 0.5
    viewport = (0, 0, 12, 1)
    desc = _stroke_descriptor(style, 3.0)

    _, whole = effects.draw_stroke_effect(viewport, straddled, desc, psd)
    _, coverage, within = effects.draw_stroke_effect_split(
        viewport, straddled, desc, psd
    )
    assert np.array_equal(coverage, whole)
    assert np.all(within <= coverage + 1e-6)
    assert float(within.sum()) == pytest.approx(inside * whole.sum())

    # Inside the layer the band is the layer's own side of the boundary, and
    # past the pixel the boundary cuts it is the other side's.
    deep, beyond = within[0, : covered - 1, 0], within[0, covered + 1 :, 0]
    assert np.allclose(deep, coverage[0, : covered - 1, 0] if inside else 0.0)
    assert np.allclose(beyond, coverage[0, covered + 1 :, 0] if inside == 1 else 0.0)
    assert float(coverage.sum()) > 0.0


def test_inset_band_sits_wholly_inside_the_layer() -> None:
    """An inset stroke puts all of its width on the layer's side of the edge.

    The counterpart of the centered assertion above. Both name their limits
    outright, so what they pin is the primitive -- all three positions are one
    band and only the anchor tells them apart -- and not which limits
    :py:func:`draw_stroke_effect` picks, which the fixtures cover. Asserted
    apart from the total width, because an anchor a pixel out still totals the
    right coverage while hanging off the edge of the layer.
    """
    alpha = np.zeros((1, 12), dtype=np.float32)
    alpha[:, :6] = 1.0
    distance = _signed_distance(alpha)
    band = _distance_band(distance, -3.0, 0.0)[0]
    assert float(band[:6].sum()) == pytest.approx(3.0), "coverage inside the layer"
    assert float(band[6:].sum()) == 0.0, "coverage outside the layer"


@pytest.mark.parametrize("size", [1.0, 2.0, 3.0, 7.0])
def test_stroke_bbox_grants_the_inset_the_pixel_it_measures_from(size: float) -> None:
    """An inset stroke needs canvas too, for the edge rather than the stroke.

    A layer whose pixels fill its bounding box -- a filled rectangle, which is
    what ``inset-stroke-sizes.psd`` is made of -- offers the band no uncovered
    pixel to locate a boundary against, and ``_signed_distance`` correctly
    reports the whole box as boundaryless. The stroke then vanishes outright,
    which is the inset twin of the outset clipping in #792. One pixel is
    both necessary and enough: the distance to the nearest uncovered pixel does
    not change once the first ring of them is there.
    """
    desc = _stroke_descriptor(Enum.InsetFrame, size)
    bbox = (10, 10, 30, 30)
    assert stroke_bbox(bbox, desc) == (9, 9, 31, 31)

    filled = np.ones((bbox[3] - bbox[1], bbox[2] - bbox[0]), dtype=np.float32)
    assert float(_distance_band(_signed_distance(filled), -size, 0.0).sum()) == 0.0

    granted = np.zeros((filled.shape[0] + 2, filled.shape[1] + 2), dtype=np.float32)
    granted[1:-1, 1:-1] = filled
    band = _distance_band(_signed_distance(granted), -size, 0.0)
    # The ring of a 20x20 square: the whole square once the stroke is wide
    # enough to close over the middle, and four sides of ``size`` px until then.
    expected = 20**2 - max(20 - 2 * size, 0) ** 2
    assert float(band.sum()) == pytest.approx(expected)
    assert float(band[0].sum()) == 0.0, "the stroke spilled onto the granted pixel"


@pytest.mark.parametrize("size", [0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 7.0, 7.5, 10.0])
def test_band_fits_the_canvas_stroke_bbox_asks_for(size: float) -> None:
    """The band never reaches past the margin :py:func:`stroke_bbox` grants.

    That margin is what keeps an outset or centered stroke from being clipped
    to the layer's own bounding box (#792). On a hard-edged mask the band
    reaches exactly one pixel less than the margin at every size, so equality
    is asserted rather than a bound.

    The expected margin is written out per style rather than read back out of
    ``_BANDS``, which is the table the band itself comes from: deriving both
    sides from it lets this pass with the outset band widened to twice its
    size, or with :py:func:`stroke_bbox` returning its argument untouched.
    """
    expected = {
        Enum.OutsetFrame: math.ceil(size) + 1,
        Enum.CenteredFrame: math.ceil(size / 2.0) + 1,
        Enum.InsetFrame: 1,
    }
    pad = 40
    alpha = np.zeros((2 * pad + 20, 2 * pad + 20), dtype=np.float32)
    alpha[pad : pad + 20, pad : pad + 20] = 1.0
    distance = _signed_distance(alpha)

    for style, margin in expected.items():
        bbox = stroke_bbox((0, 0, 20, 20), _stroke_descriptor(style, size))
        assert bbox == (-margin, -margin, 20 + margin, 20 + margin), style

        lo, hi = _BANDS[style]
        band = _distance_band(distance, lo * size, hi * size)
        ys, xs = np.nonzero(band)
        # All four sides, not just the horizontal pair: the mask is square, so
        # a band that reached unevenly would otherwise go unnoticed.
        reach = max(
            pad - int(xs.min()),
            int(xs.max()) + 1 - (pad + 20),
            pad - int(ys.min()),
            int(ys.max()) + 1 - (pad + 20),
        )
        assert reach == margin - 1, (
            f"{style!r} stroke of {size} px reaches {reach} px outside the "
            f"layer, against the {margin} px stroke_bbox() reserves for it"
        )


@pytest.mark.parametrize("alpha", [0.0, 1.0], ids=["transparent", "opaque"])
def test_a_mask_with_no_coverage_to_read_draws_no_stroke(alpha: float) -> None:
    """A stroke needs a boundary to trace, and a flat 0 or 1 mask has none (#799).

    ``distance_transform_edt`` is undefined on an input with no zeros: rather
    than refusing, it reports distances to a phantom feature off the array
    corner, and a band built on those paints a wedge of full-coverage stroke
    into the corner of the canvas. Nothing in the fixture corpus has a
    boundaryless mask, so no rendering comparison can catch this and only this
    test does.

    Only 0 and 1 qualify. A mask flat at some *partial* value is boundaryless
    in the 0.5 iso-contour's terms but not in coverage's: every one of its
    pixels states where the boundary falls within itself, which is what the
    test below pins.
    """
    flat = np.full((9, 9), alpha, dtype=np.float32)
    distance = _signed_distance(flat)
    # Uniformly infinitely far from a boundary that is not there.
    assert not np.isfinite(distance).any()
    for limits in ((0.0, 3.0), (-1.5, 1.5)):
        band = _distance_band(distance, *limits)
        assert float(band.sum()) == 0.0, f"stroke painted on a flat {alpha} mask"


@pytest.mark.parametrize("alpha", [0.3, 0.9], ids=["below-half", "above-half"])
def test_a_flat_partial_mask_is_stroked_at_its_own_coverage(alpha: float) -> None:
    """A mask flat at a partial value is half-covered everywhere (#799).

    Photoshop reads a stroke's boundary off coverage, so a pixel at 0.3 says
    the boundary runs 0.3 of the way into it wherever that pixel sits -- and a
    mask that says so everywhere gets an outset stroke of ``1 - alpha`` over
    all of it, with nothing left over to fall off. That is not an artefact of
    the uniform case: ``feathered-stroke.psd``'s ramps reach ``1 - alpha``
    across their whole width, and the Photoshop-authored plateau reaches it
    16 px from any edge.

    Uniformity is the property worth asserting either way. The phantom-feature
    failure the test above guards against shows up as a wedge, which a single
    summed total would hide.
    """
    flat = np.full((9, 9), alpha, dtype=np.float32)
    distance = _signed_distance(flat)
    assert np.allclose(distance, 0.5 - alpha)
    outset = _distance_band(distance, 0.0, 3.0)
    assert np.allclose(outset, 1.0 - alpha)
    inset = _distance_band(distance, -3.0, 0.0)
    assert np.allclose(inset, alpha)


def test_a_feathered_mask_is_stroked_across_its_whole_ramp() -> None:
    """A wide alpha ramp takes a stroke over all of it, not a band inside it.

    Photoshop was asked (#799 item 4), with masks whose alpha is a linear ramp
    of a known width: it reads the boundary off *coverage*, so every pixel of
    a 32 px ramp is within half a pixel of the boundary it states, and a
    stroke of any size covers the lot. An outset stroke comes out at
    ``1 - alpha`` there and an inset one at ``alpha``, whatever its size --
    the size only says how far past the ramp the stroke reaches.

    This is the reverse of the 0.5 iso-contour, which puts a ``size`` px band
    in the middle of the ramp and leaves the rest of it bare. Nothing in the
    corpus tells the two apart, which is why item 4 called for fixtures of
    its own; ``feathered-stroke.psd`` is the rendered half of this.
    """
    # Strictly inside 0 and 1: a pixel at either is fully covered or not
    # covered, and states nothing about where a boundary falls within it.
    ramp = np.tile(np.linspace(0.99, 0.01, 32, dtype=np.float32), (4, 1))
    distance = _signed_distance(ramp)
    assert np.allclose(distance, 0.5 - ramp)

    for size in (1.0, 3.0, 7.0):
        outset = _distance_band(distance, 0.0, size)
        assert np.allclose(outset, 1.0 - ramp), f"outset stroke of {size} px"
        inset = _distance_band(distance, -size, 0.0)
        assert np.allclose(inset, ramp), f"inset stroke of {size} px"


def test_a_hard_step_keeps_the_pixel_edge_it_has_no_coverage_for() -> None:
    """Where a mask steps 0 -> 1 there is no partial pixel to read (#799).

    Reading the boundary off coverage says nothing about an edge that has no
    coverage to read, and a mask can carry both: a shape antialiased along one
    side and butted against its own bounding box along another. The step keeps
    the pixel-edge boundary the Euclidean field gives it, which is what makes
    reading coverage a no-op on every hard-edged fixture in the corpus.
    """
    alpha = np.zeros((4, 16), dtype=np.float32)
    alpha[:, 2:8] = 1.0  # a hard step at x=2, an antialiased edge at x=8
    alpha[:, 8] = 0.25
    distance = _signed_distance(alpha)
    # The step keeps the pixel edge: half a pixel out on each side of x=2.
    assert distance[0, 0] == pytest.approx(1.5)
    assert distance[0, 1] == pytest.approx(0.5)
    assert distance[0, 2] == pytest.approx(-0.5)
    assert distance[0, 3] == pytest.approx(-1.5)
    # The antialiased pixel states a quarter of the way into itself, and its
    # neighbours measure from there rather than from the pixel edge x=8 -- the
    # quarter pixel the two readings differ by is what moves the whole stroke.
    assert distance[0, 7] == pytest.approx(-0.75)
    assert distance[0, 8] == pytest.approx(0.25)
    assert distance[0, 9] == pytest.approx(1.25)
    # Column 5 is the same distance from the step and from the antialiased
    # pixel, and the coverage reading wins the tie. Asserted because turning
    # ``distance <= to_hard`` into ``<`` moves it to -2.5 and nothing else in
    # the file notices.
    assert distance[0, 5] == pytest.approx(-2.75)


def test_the_nearest_pixel_is_not_the_nearest_boundary() -> None:
    """A pixel measures from the closest boundary, not the closest seed (#799).

    Each partial pixel states a boundary up to half a pixel either side of its
    own centre, so a pixel one further away can state one a whole pixel
    nearer. Taking the nearest *pixel*'s word for it hands the answer to
    whichever of two equidistant ones ``distance_transform_edt`` happens to
    return, which is not a choice the mask makes: mirror the mask and the
    stroke moves.

    The numbers are Photoshop's. This row was authored as a layer mask and
    rendered with a 1 px outset stroke, and its mirror image separately; the
    two renders are identical to the bit, and the coverage they give is the
    band over exactly this field. On the middle pixel Photoshop puts 0.9
    coverage, where reading the nearest pixel puts 0.1.
    """
    row = np.zeros((1, 5), dtype=np.float32)
    row[0, 1], row[0, 3] = 0.1, 0.9
    distance = _signed_distance(row)
    assert distance[0].tolist() == pytest.approx([1.4, 0.4, 0.6, -0.4, 0.6])
    # The middle pixel is one away from both, and 0.9 - 0.5 = 0.4 out from the
    # left one against 0.5 - 0.9 = -0.4 out from the right one.
    assert distance[0, 2] == pytest.approx(0.6)
    assert np.allclose(distance, np.flip(_signed_distance(np.flip(row, 1)), 1))


def test_a_stroke_does_not_depend_on_which_way_the_mask_faces() -> None:
    """Mirroring a mask mirrors its stroke, on a fixture rather than a row.

    ``stroke-effects.psd``'s ellipses are 90% partial alpha, which is what it
    takes for two partial pixels to be equidistant from a third often enough
    to see: choosing the boundary by nearest pixel rather than by distance
    moves this layer's stroke when the mask is flipped.
    Equality rather than a bound, because solving for the nearest boundary
    leaves nothing to break a tie over: every stroke-bearing layer in the
    corpus is now exactly symmetric, in all three positions, on both axes.
    """
    psd = PSDImage.open(full_name("effects/stroke-effects.psd"))
    layer = next(sub for sub in psd.descendants() if sub.name == "Shape Ellipse")
    shape = layer.numpy("shape")
    assert shape is not None
    alpha = shape[..., 0].astype(np.float32)
    assert ((alpha > 0) & (alpha < 1)).mean() > 0.5, "the fixture stopped being soft"

    # Scattered partial pixels of very different coverage, which is what it
    # takes to make the nearest pixel and the nearest boundary disagree in two
    # dimensions at once. Re-measuring against the neighbours narrows the gap
    # and leaves it open; solving for the boundary closes it.
    scattered = np.zeros((5, 5), dtype=np.float32)
    scattered[2, 4], scattered[3, 3] = 0.01, 0.80
    scattered[4, 1], scattered[4, 2] = 0.99, 0.20

    for mask in (alpha, scattered):
        for limits in ((0.0, 3.0), (-3.0, 0.0), (-1.5, 1.5)):
            reach = max(abs(limits[0]), abs(limits[1])) + 1.0
            band = _distance_band(_signed_distance(mask, reach), *limits)
            for axis in (0, 1):
                turned = _signed_distance(np.flip(mask, axis), reach)
                flipped = _distance_band(turned, *limits)
                assert np.array_equal(band, np.flip(flipped, axis)), (limits, axis)


def test_a_mask_does_not_meet_itself_around_the_array_edge() -> None:
    """The first row is not the last row's neighbour (#799 review).

    :py:func:`_grow` marks the hard 0-to-1 steps, and rolling rather than
    slicing makes a layer flush against one side of its viewport a neighbour
    of the transparency against the other -- which puts a phantom boundary
    between them and measures the whole stroke from it. Nothing in the corpus
    reaches that, because :py:func:`stroke_bbox` grants a pixel of clear
    border on every side, so it takes a test of its own.
    """
    mask = np.zeros((1, 6), dtype=bool)
    mask[0, 5] = True
    assert _grow(mask)[0].tolist() == [False, False, False, False, True, True]

    opaque = np.zeros((4, 6), dtype=np.float32)
    opaque[:, 0] = 1.0  # opaque against one edge, clear against the other
    distance = _signed_distance(opaque)
    # Measured from the step at column 1, not from a boundary wrapped around.
    assert distance[0].tolist() == [-0.5, 0.5, 1.5, 2.5, 3.5, 4.5]


def _antialiased_disc(size: int, radius: float) -> np.ndarray:
    """A disc centred on a ``size`` square, its edge antialiased over a pixel."""
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    distance = np.hypot(y - size / 2, x - size / 2)
    return np.clip(radius - distance + 0.5, 0, 1).astype(np.float32)


def _full_search(
    alpha: np.ndarray, partial: np.ndarray, near: np.ndarray, radius: float
) -> np.ndarray:
    """``_nearest_boundary`` the long way: every offset within ``radius``.

    The float32 lengths are rounded before the cutoff, and a seed's cost is
    rounded again when ``near`` is added, which is the arithmetic the k-d tree
    search has to reproduce rather than approximate.
    """
    height, width = alpha.shape
    field = np.where(partial, near, np.where(alpha >= 1, -np.inf, np.inf)).astype(
        np.float32
    )
    rows, cols = np.nonzero(~partial)
    reach = int(min(math.ceil(radius), max(height, width)))
    outward = np.full(rows.shape, np.inf, dtype=np.float32)
    inward = np.full(rows.shape, -np.inf, dtype=np.float32)
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            length = np.float32(math.hypot(dy, dx))
            if length > radius:
                continue
            r, c = rows + dy, cols + dx
            valid = (r >= 0) & (r < height) & (c >= 0) & (c < width)
            hit = np.zeros(rows.shape, dtype=bool)
            hit[valid] = partial[r[valid], c[valid]]
            stated = np.zeros(rows.shape, dtype=np.float32)
            stated[hit] = near[r[hit], c[hit]]
            outward = np.where(hit, np.minimum(outward, stated + length), outward)
            inward = np.where(hit, np.maximum(inward, stated - length), inward)
    # Only pixels whose nearest seed is in reach are answered for.
    within = scipy.ndimage.distance_transform_edt(~partial) <= radius
    solid = alpha[rows, cols] >= 1
    stated = np.where(solid, inward, outward)
    keep = within[rows, cols]
    field[rows[keep], cols[keep]] = stated[keep]
    return field


def _soft_masks() -> list[tuple[str, np.ndarray]]:
    rng = np.random.default_rng(897)
    masks: list[tuple[str, np.ndarray]] = []
    for index in range(24):
        height, width = (int(v) for v in rng.integers(1, 22, 2))
        noise, level, step = rng.random((3, height, width))
        kind = index % 6
        if kind == 0:
            alpha = noise
        elif kind == 1:
            alpha = np.where(noise < 0.15, level, step < 0.5)
        elif kind == 2:
            alpha = np.where(noise < 0.04, level, 0.0)
        elif kind == 3:
            alpha = np.where(noise < 0.04, level, 1.0)
        elif kind == 4:
            extreme = np.array([1e-9, 1 - 1e-7, 0.5, 0.25, 0.75])
            alpha = np.where(noise < 0.3, extreme[(level * 5).astype(int)], step < 0.5)
        else:
            parity = np.add.outer(np.arange(height), np.arange(width)) % 2
            alpha = np.where(parity == 0, level, 0.0)
        masks.append((f"{kind}-{index}", alpha.astype(np.float32)))
    single = np.zeros((9, 11), dtype=np.float32)
    single[4, 5] = 0.3
    masks.append(("single", single))
    masks.append(("flat", np.full((7, 7), 0.5, dtype=np.float32)))
    return [(name, a) for name, a in masks if ((a > 0) & (a < 1)).any()]


@pytest.mark.parametrize(
    "radius", [0.5, 1.0, math.sqrt(2), 2.0, math.sqrt(5), 5.0, 5.5, 9.3]
)
def test_the_nearest_boundary_matches_a_search_of_every_offset(radius: float) -> None:
    """Reach edges, hypot-exact radii and masks of every density agree bitwise.

    A radius sitting on a hypot (``sqrt(2)``, ``5.0``) is where a float32
    length and its float64 query disagree about whether a seed is in reach,
    and a radius under 1 reaches no seed at all.
    """
    for name, alpha in _soft_masks():
        partial = (alpha > 0) & (alpha < 1)
        near = (0.5 - alpha).astype(np.float32)
        expected = _full_search(alpha, partial, near, radius)
        found = effects._nearest_boundary(alpha, partial, near, radius)
        assert np.array_equal(found, expected), (name, radius)


_REAL_TREE = scipy.spatial.cKDTree


class _CountingTree:
    """``cKDTree`` that keeps what each query returned, patched in by a test."""

    returned: ClassVar[list[int]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._tree = _REAL_TREE(*args, **kwargs)

    def query_ball_point(self, *args: Any, **kwargs: Any) -> Any:
        found = self._tree.query_ball_point(*args, **kwargs)
        self.returned.append(sum(len(hits) for hits in found))
        return found


def test_the_search_is_bounded_by_the_seeds_in_reach(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wide stroke on a small shape evaluates a seed annulus, not the reach (#897).

    The candidates per pixel are the seeds in an annulus one pixel wide, not
    the ``(2 * reach + 1) ** 2`` offsets around it, and a batch never holds
    more than :py:data:`effects._BATCH_CANDIDATES` of them.
    """
    monkeypatch.setattr(_CountingTree, "returned", [])
    monkeypatch.setattr(scipy.spatial, "cKDTree", _CountingTree)
    monkeypatch.setattr(effects, "_BATCH_CANDIDATES", 5000)
    reach = 100.0
    disc = _antialiased_disc(300, 100.0)
    partial = (disc > 0) & (disc < 1)
    near = (0.5 - disc).astype(np.float32)

    field = effects._nearest_boundary(disc, partial, near, reach)

    returned = _CountingTree.returned
    assert len(returned) > 1, "the tree was never queried in batches"
    assert max(returned) <= 5000
    # Each pixel's annulus is at most 12 * (reach + 2) lattice points.
    answered = np.count_nonzero(np.isfinite(field) & ~partial)
    assert answered > 0
    assert sum(returned) <= answered * 12 * (reach + 2)


@pytest.mark.parametrize("batch", [1, 7, 4096])
def test_a_batch_boundary_does_not_change_the_field(
    monkeypatch: pytest.MonkeyPatch, batch: int
) -> None:
    disc = _antialiased_disc(40, 15.0)
    partial = (disc > 0) & (disc < 1)
    near = (0.5 - disc).astype(np.float32)
    whole = effects._nearest_boundary(disc, partial, near, 9.0)
    monkeypatch.setattr(effects, "_BATCH_CANDIDATES", batch)
    assert np.array_equal(effects._nearest_boundary(disc, partial, near, 9.0), whole)


def test_a_large_canvas_is_still_cut_into_bounded_batches() -> None:
    """Pixels far from any seed do not swallow the batches of those after them.

    A running sum in float32 stops growing once it passes the size of its
    increments times 2**24, and every pixel after that would fall in one batch.
    Millions of pixels at the widest reach, then many near a seed, is how a
    large canvas gets there.
    """
    far, near = 4_000_000, 1_000_000
    queried = np.r_[np.full(far, 251.0), np.full(near, 1.0)]

    bounds = effects._batch_bounds(queried)

    assert bounds[0] == 0 and bounds[-1] == queried.size
    estimate = np.add.reduceat(12.0 * (queried + 2.0), bounds[:-1])
    # A batch holds the cap plus the pixel that crossed it.
    assert estimate.max() <= effects._BATCH_CANDIDATES + 12.0 * (251.0 + 2.0)
    assert len(bounds) - 1 > far * 12 * 253 // effects._BATCH_CANDIDATES


def test_a_feathered_mask_is_searched_exactly() -> None:
    """Every pixel of the layer a seed, with the widest spread of weights."""
    rng = np.random.default_rng(1)
    alpha = np.zeros((40, 40), dtype=np.float32)
    alpha[10:30, 10:30] = rng.random((20, 20), dtype=np.float32)
    partial = (alpha > 0) & (alpha < 1)
    near = (0.5 - alpha).astype(np.float32)
    expected = _full_search(alpha, partial, near, 30.0)
    found = effects._nearest_boundary(alpha, partial, near, 30.0)
    assert np.array_equal(found, expected)


def test_every_stroke_position_draws() -> None:
    """The unrecognised position draws as a band too (#802, #799).

    The other three have fixtures of their own above; this is the one with no
    other cover.
    """
    check_composite_quality("effects/outside-stroke.psd", threshold=1e-4)
    check_composite_quality("effects/center-stroke-sizes.psd", threshold=1e-4)
    check_composite_quality("effects/inset-stroke-sizes.psd", threshold=1e-4)

    shape = np.zeros((8, 8, 1), dtype=np.float32)
    shape[2:6, 2:6] = 1.0
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    omitted = _stroke_descriptor(b"nope", 2.0)
    del omitted[Key.Style]
    for desc in (_stroke_descriptor(b"nope", 2.0), omitted):
        _, mask = effects.draw_stroke_effect((0, 0, 8, 8), shape, desc, psd)
        assert mask.sum() > 0, "an unrecognised position drew nothing"


def test_a_stroke_asks_for_scipy_by_name_when_it_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one package a stroke still needs has to say so itself.

    Asserted because the obvious way to guard the band is ``@require_scipy``,
    whose message tells the reader to install scipy for *gradient fills* --
    accurate about the package and misleading about why.
    """
    monkeypatch.setattr(effects, "HAS_SCIPY", False)
    with pytest.raises(ImportError, match="Stroke effects require: scipy"):
        check_composite_quality("effects/outside-stroke.psd", threshold=1.0)


def _rendered(
    filename: str,
    kind: str = "stroke",
    mutate: Callable[[Descriptor], None] | None = None,
    *,
    nth: int | None = None,
) -> np.ndarray:
    """``filename`` composited after ``mutate`` has broken its effects.

    ``nth`` selects one effect per layer, counted over the enabled effects of
    that kind in the order the compositor draws them. The fixtures below that
    use it carry their effects on a single layer, so it names one effect in
    the document.
    """
    psd = PSDImage.open(full_name(filename))
    for layer in psd.descendants():
        for index, effect in enumerate(list(layer.effects.find(kind))):
            if mutate is not None and (nth is None or index == nth):
                mutate(effect.descriptor)
    return np.asarray(psd.composite(ignore_preview=True).convert("RGBA"))


def _disable(desc: Descriptor) -> None:
    desc[Key.Enabled] = False


# Every way an effect descriptor can defeat the reads that draw it, short of
# the ones the drawing reads past. The first is the stroke's own width,
# the other two are the paint's, which ``stroke_reach()`` never looks at at
# all -- so hardening the measurement cannot catch them.
_UNDRAWABLE = {
    "size": lambda desc: desc.__setitem__(Key.SizeKey, "wide"),
    "infinite-size": lambda desc: desc.__setitem__(Key.SizeKey, Double(float("inf"))),
    "no-color": lambda desc: desc.pop(Key.Color),
    "color-class": lambda desc: setattr(desc[Key.Color], "classID", b"XXXX"),
}


@pytest.mark.parametrize("defect", sorted(_UNDRAWABLE), ids=sorted(_UNDRAWABLE))
def test_an_unreadable_stroke_is_dropped_and_the_document_still_renders(
    defect: str,
) -> None:
    """A descriptor that cannot be read costs its effect, not the render.

    Two of these are the stroke's own width and reach the guard that measures
    it: a size that will not parse (``ValueError`` from ``float()``) and one
    that parses but cannot be a margin (``OverflowError`` from ``math.ceil``,
    which validating the *type* does not catch). The other two
    are the paint's and reach the guard that draws it -- a missing colour
    descriptor, and a colour class that is none of the five -- which
    ``stroke_reach()`` never reads at all, so hardening the measurement
    cannot find them (#826).

    Asserted against the same document with the stroke switched off, not
    merely against "it did not raise": a stroke drawn at some invented width
    or in some invented colour would pass that weaker test.
    """
    assert np.array_equal(
        _rendered("effects/outside-stroke.psd", mutate=_UNDRAWABLE[defect]),
        _rendered("effects/outside-stroke.psd", mutate=_disable),
    )


@pytest.mark.parametrize(
    ("key", "type_id", "filename"),
    [
        (Key.Style, b"FStl", "effects/inset-stroke-sizes.psd"),
        (Key.PaintType, b"FrFl", "effects/outside-stroke.psd"),
    ],
    ids=["position", "paint"],
)
@pytest.mark.parametrize(
    "defect", ["absent", "wrong-type"], ids=["absent", "wrong-type"]
)
def test_an_unreadable_stroke_enum_draws_as_an_unrecognised_one(
    key: bytes, type_id: bytes, filename: str, defect: str
) -> None:
    """An enum the descriptor does not state joins the ones it states wrongly.

    Both enums a stroke is drawn from -- its position and its paint type --
    already answer for a value neither table names: the outset band for one, a
    white fill for the other. A key that is missing or holds a ``Double``
    cannot be told apart from a key naming something nobody implements, so it
    costs nothing to let them share that answer, and it buys a stroke that
    draws instead of an ``AttributeError`` out of ``desc.get(...).enum``
    (#826).

    Pinned against the unrecognised value at both ends -- not blank, and not
    what the fixture itself states -- because "it drew something" would pass
    for a missing key that had quietly become inset, or red. Which is why the
    position case reads a fixture stating *inset*: an unrecognised position is
    drawn as an outset band (#799), so pinning it against an outset fixture
    would assert nothing.
    """
    mutate: Callable[[Descriptor], None] = (
        (lambda desc: desc.pop(key))
        if defect == "absent"
        else (lambda desc: desc.__setitem__(key, Double(1.0)))
    )
    unrecognised = _rendered(
        filename,
        mutate=lambda desc: desc.__setitem__(
            key, Enumerated(typeID=type_id, enum=b"nope")
        ),
    )
    assert np.array_equal(_rendered(filename, mutate=mutate), unrecognised)
    assert not np.array_equal(unrecognised, _rendered(filename, mutate=_disable)), (
        "the fixture has to draw something for this to pin anything"
    )
    assert not np.array_equal(unrecognised, _rendered(filename)), (
        "an unreadable enum quietly became the one the fixture states"
    )


def test_an_unrecognised_stroke_position_draws_as_an_outset_one() -> None:
    """The widest of the three (#799).

    Outset rather than either of the others because :py:func:`stroke_bbox`
    reserves the outset reach for a position it cannot read, so this is the
    one choice that cannot be clipped by the canvas it is handed.
    """
    outset = _rendered(
        "effects/inset-stroke-sizes.psd",
        mutate=lambda desc: desc.__setitem__(
            Key.Style, Enumerated(typeID=b"FStl", enum=Enum.OutsetFrame)
        ),
    )
    unrecognised = _rendered(
        "effects/inset-stroke-sizes.psd",
        mutate=lambda desc: desc.__setitem__(
            Key.Style, Enumerated(typeID=b"FStl", enum=b"nope")
        ),
    )
    assert np.array_equal(unrecognised, outset)
    # Not vacuous: the fixture states inset, so both renders had to move.
    assert not np.array_equal(outset, _rendered("effects/inset-stroke-sizes.psd"))


def test_an_unrecognised_stroke_position_says_so_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Drawing it as outset leaves nothing in the pixels to notice it by.

    An outset band is the right thing to draw for a position that cannot be
    read, and it is byte-identical to a stated one, so the only place left to
    say a position was not understood is the log.
    """
    shape = np.zeros((8, 8, 1), dtype=np.float32)
    shape[2:6, 2:6] = 1.0
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    with caplog.at_level(logging.DEBUG, logger="psd_tools.composite.effects"):
        effects.draw_stroke_effect(
            (0, 0, 8, 8), shape, _stroke_descriptor(b"nope", 2.0), psd
        )
    assert any("nope" in record.message for record in caplog.records), caplog.text

    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="psd_tools.composite.effects"):
        effects.draw_stroke_effect(
            (0, 0, 8, 8), shape, _stroke_descriptor(Enum.OutsetFrame, 2.0), psd
        )
    assert not any("Unrecognised" in record.message for record in caplog.records)


def test_an_unreadable_stroke_leaves_the_other_stroke_on_the_layer() -> None:
    """One bad descriptor costs one effect, not every effect on the layer.

    ``double-stroke-effects.psd`` carries two strokes on one layer (#798),
    which is what tells a guard around each effect apart from a guard around
    the loop: both render identically unless the second stroke survives the
    first one being unreadable.
    """
    both_off = _rendered("effects/double-stroke-effects.psd", mutate=_disable)
    first_off = _rendered("effects/double-stroke-effects.psd", mutate=_disable, nth=0)
    first_broken = _rendered(
        "effects/double-stroke-effects.psd", mutate=_UNDRAWABLE["no-color"], nth=0
    )
    assert not np.array_equal(first_off, both_off), "the second stroke draws nothing"
    assert np.array_equal(first_broken, first_off)


def test_a_gradient_that_cannot_be_scaled_is_dropped_not_raised() -> None:
    """A descriptor read that survives and then divides by what it read.

    ``draw_gradient_fill()`` scales its coordinate grid by ``Key.Scale``, so a
    gradient overlay scaled to 0 raises ``ZeroDivisionError`` -- a value that
    parses, passes every type check, and still cannot be used. Photoshop's own
    UI floors the scale at 10%, which is why this needs forging, and it is the
    reason the guards catch what a descriptor's *arithmetic* raises and not
    only what reading it raises (#826).
    """
    assert np.array_equal(
        _rendered(
            "clipping-mask2.psd",
            kind="gradientoverlay",
            mutate=lambda desc: desc.__setitem__(Key.Scale, Double(0.0)),
        ),
        _rendered("clipping-mask2.psd", kind="gradientoverlay", mutate=_disable),
    )


def test_an_unreadable_overlay_is_dropped_and_the_document_still_renders() -> None:
    """The overlays read a descriptor to draw too, and raise the same way.

    ``_add_overlay()`` reaches the same ``paint._get_color()`` the stroke
    does, with no measurement in front of it to degrade first, so a colour
    overlay missing its colour takes ``stroke-composite.psd`` down outright
    unless the effect is skipped.
    The rule is the effect's, not the stroke's: an effect whose descriptor
    cannot be read is skipped (#826).
    """
    assert np.array_equal(
        _rendered(
            "effects/stroke-composite.psd",
            kind="coloroverlay",
            mutate=_UNDRAWABLE["no-color"],
        ),
        _rendered("effects/stroke-composite.psd", kind="coloroverlay", mutate=_disable),
    )


@pytest.mark.parametrize("force", [False, True])
def test_a_group_stroke_traces_the_group_past_the_canvas(force: bool) -> None:
    """A stroke on a group follows the group, not the viewport edge (#808).

    ``group-stroke-off-canvas.psd`` is a 96x32 document with two groups, each
    carrying a 4 px inset stroke on the *group*:

    ``Clipped`` holds an L -- a blue ``Arm`` and a green ``Leg`` -- shifted so
    the group sits at ``(-12, 4, 12, 28)``, 12 px off the left edge, and its
    stroke box ``(-13, 3, 13, 29)`` escapes the canvas. Only the ``Arm``
    crosses ``x = 0``, so the coverage in the escaping strip stops at
    ``y = 14`` and the boundary running through that strip is horizontal.

    That geometry is what separates three answers, at two rows:

    - row 8 runs through the ``Arm``, where the group continues past the canvas
      and so has no boundary. Tracing the compositor's own clipped copy, whose
      coverage stops dead at ``x = 0``, paints a band there that Photoshop
      does not.
    - row 20 runs below the ``Arm``, where only the ``Leg`` is, and the group's
      left boundary really is at ``x = 0``. Treating everything outside the
      viewport as covered -- the cheap way to make row 8 pass -- erases this
      band instead.

    ``Inside`` is the control: its stroke box ``(35, 7, 61, 25)`` stays within
    the canvas, so it takes the early return and must not move at all.
    """
    check_composite_quality("effects/group-stroke-off-canvas.psd", 1e-4, force)

    psd = PSDImage.open(full_name("effects/group-stroke-off-canvas.psd"))
    image = psd.composite(ignore_preview=True, force=force)
    assert image is not None
    rgb = np.asarray(image.convert("RGB"))

    blue, red, green = (0, 0, 255), (255, 0, 0), (0, 180, 0)
    assert [tuple(pixel) for pixel in rgb[8, 0:4]] == [blue] * 4, (
        "the group runs past the canvas here, so there is no edge to stroke"
    )
    assert [tuple(pixel) for pixel in rgb[20, 0:4]] == [red] * 4, (
        "but here the group really does end at x = 0, and the band belongs"
    )
    assert tuple(rgb[20, 4]) == green

    # The control third, byte for byte against Photoshop's own render.
    preview = psd.topil()
    assert preview is not None
    assert np.array_equal(
        rgb[:, 32:64], np.asarray(preview.convert("RGB"))[:, 32:64]
    ), "a contained stroke box must still take the early return"


@pytest.mark.parametrize("force", [False, True])
def test_an_isolated_group_keeps_a_child_stroke_that_reaches_past_it(
    force: bool,
) -> None:
    """A group composites on what its children paint, not on their bboxes (#808).

    ``group-clips-child-stroke.psd`` is a 96x32 document holding three 16x16
    squares, each carrying a 3 px red stroke effect and each alone in a group
    of its own: an outset stroke under a Normal group, a centered one under a
    Normal group, and an outset one under a Pass Through group.

    ``Group.bbox`` is the union of its children's own bounding boxes and
    excludes effect coverage, so compositing an isolated group on that box
    alone clips an outset stroke away entirely -- it lies wholly outside the
    square -- and a centered one by its outer half. The pass-through group is
    the control, its viewport being the document's, and its ring is the outset
    ring translated by +64 in x, which distinguishes a ring restored in full
    from one merely brought back mis-shaded.

    Every stroke box sits inside the canvas on all four sides, so the fixture
    measures the group clip and not the canvas clip #804 is about.
    """
    check_composite_quality("effects/group-clips-child-stroke.psd", 1e-4, force)

    psd = PSDImage.open(full_name("effects/group-clips-child-stroke.psd"))
    image = psd.composite(ignore_preview=True, force=force)
    assert image is not None
    rgb = np.asarray(image.convert("RGB"))
    outset, centered, passthrough = rgb[:, 0:32], rgb[:, 32:64], rgb[:, 64:96]

    assert np.array_equal(outset, passthrough), "the isolated ring is the control's"
    # Three columns of stroke outside the square, then its blue interior. The
    # pixels rather than the error alone: a whole-image bound reads a dropped
    # ring and a ring one column short as the same kind of "smaller".
    assert [tuple(pixel) for pixel in outset[16, 5:9]] == [(255, 0, 0)] * 3 + [
        (0, 0, 255)
    ]
    assert tuple(outset[16, 4]) == (255, 255, 255)
    # A centered stroke straddles the edge instead of sitting outside it, so
    # only half of it is at risk and the group clip takes exactly that half:
    # one full column and one half column beyond the square, where an outset
    # stroke of the same size puts three full ones. It is the case that
    # separates a whole fix from a half one.
    assert tuple(centered[16, 7]) == (255, 0, 0)
    assert tuple(centered[16, 6]) == (255, 127, 127)
    assert tuple(centered[16, 5]) == (255, 255, 255)


def _unreadable_block(filename: str) -> np.ndarray:
    """``filename`` composited with every effects block replaced by raw bytes.

    What ``TaggedBlock.read()`` leaves behind for a block it could not parse,
    which ``Effects.__init__`` meets before any guard in this module can see
    it (#828).
    """
    psd = PSDImage.open(full_name(filename))
    for layer in psd.descendants():
        for tag in (
            Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
            Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V0,
            Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V1,
        ):
            if tag in layer.tagged_blocks:
                layer.tagged_blocks[tag].data = b"garbagebytes"
    return np.asarray(psd.composite(ignore_preview=True).convert("RGBA"))


def _with_unknown_class(filename: str, key: bytes, index: int = 0) -> np.ndarray:
    """``filename`` composited with one effect's class forged unknown.

    Not ``_rendered()``: that reaches its effect through
    ``layer.effects.find()``, which is exactly what cannot see an effect whose
    class has no handler. This goes at the descriptor the effects block holds.
    """
    psd = PSDImage.open(full_name(filename))
    for layer in psd.descendants():
        data = layer.effects._data
        if data is None or key not in data:
            continue
        item = data[key]
        item = item[index] if isinstance(item, List) else item
        item.classID = b"XXXX"
    return np.asarray(psd.composite(ignore_preview=True).convert("RGBA"))


def test_an_unknown_effect_class_is_dropped_and_the_document_still_renders() -> None:
    """An effect class with no handler costs its effect, not the render (#828).

    Rejecting it in ``Effects`` costs the whole document, since the compositor
    formats every layer it visits through ``Layer.__repr__``, which asks
    ``has_effects()`` -- at any log level, logging disabled included.

    Asserted against the same document with that one stroke switched off, and
    against the other stroke still drawing, for the reason
    ``test_an_unreadable_stroke_leaves_the_other_stroke_on_the_layer`` gives:
    both strokes vanishing would pass a test that only asked whether the
    render raised.
    """
    both_off = _rendered("effects/double-stroke-effects.psd", mutate=_disable)
    first_off = _rendered("effects/double-stroke-effects.psd", mutate=_disable, nth=0)
    first_unknown = _with_unknown_class(
        "effects/double-stroke-effects.psd", b"frameFXMulti", index=0
    )
    assert not np.array_equal(first_off, both_off), "the second stroke draws nothing"
    assert np.array_equal(first_unknown, first_off)


def test_an_effects_block_that_did_not_parse_renders_as_no_effects() -> None:
    """The layer keeps its pixels and loses its effects, not the document.

    Asserted against the same document with the effects switched off rather
    than against "it did not raise", which is what tells a block read as no
    effects apart from one read as some invented effect -- and the fixture's
    stroke has to draw for the second assertion to mean anything (#828).
    """
    both_off = _rendered("effects/double-stroke-effects.psd", mutate=_disable)
    assert np.array_equal(
        _unreadable_block("effects/double-stroke-effects.psd"), both_off
    )
    assert not np.array_equal(both_off, _rendered("effects/double-stroke-effects.psd"))


def test_mark_updated_refreshes_a_preview_the_api_could_not_see(
    tmp_path: Path,
) -> None:
    """The harm #831 measured: a saved file disagreeing with its own layers.

    ``composite()`` hands back the stored preview while the document thinks
    it is unedited, and ``save()`` writes that preview out. An effect colour
    changed through ``descriptor`` sets no flag, so both keep answering from
    before the edit until ``mark_updated()`` says otherwise.
    """

    # Everything is read back in one mode: the preview is RGB and a render
    # of it is RGBA, so raw arrays would differ by shape alone and every
    # assertion below would pass without looking at a pixel.
    def pixels(image: Image.Image) -> np.ndarray:
        return np.asarray(image.convert("RGB"))

    psd = PSDImage.open(full_name("layer_effects.psd"))
    stale = pixels(psd.composite())
    stored = psd.topil()
    assert stored is not None
    assert np.array_equal(stale, pixels(stored)), (
        "the fixture has to be answering from its stored preview"
    )

    psd[6].effects[0].descriptor[Key.Color][Key.Red] = Double(255.0)
    assert np.array_equal(pixels(psd.composite()), stale), (
        "an edit through the escape hatch is invisible to the document"
    )

    psd.mark_updated()
    fresh = pixels(psd.composite())
    assert not np.array_equal(fresh, stale), "still answering from the preview"
    untouched = pixels(
        PSDImage.open(full_name("layer_effects.psd")).composite(ignore_preview=True)
    )
    assert not np.array_equal(fresh, untouched), (
        "the re-render has to show the edit, not merely differ from a preview"
    )

    out = tmp_path / "marked.psd"
    psd.save(out)
    saved = PSDImage.open(out).topil()
    assert saved is not None
    # Within one step, not equal: `composite_pil()` truncates its float array
    # to bytes and the preview writer rounds it, so the two quantizations of
    # the same render disagree by an LSB. A whole step is far below the change
    # being looked for, which saturates the channel it moves.
    assert np.abs(pixels(saved).astype(int) - fresh.astype(int)).max() <= 1, (
        "save() has to write the preview it just regenerated"
    )


def test_the_render_path_does_not_trip_its_own_deprecation() -> None:
    """#831 step 6: the compositor reads no deprecated ``value``.

    Rendering this fixture reaches all four sites that read it -- the stroke
    reach the cull measures, the overlay fill, and the stroke's own box and
    draw. Filtering on the message rather than on ``DeprecationWarning``
    keeps a warning from somewhere else in the stack out of it.
    """
    psd = PSDImage.open(full_name("layer_effects.psd"))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        psd.composite(ignore_preview=True)

    assert not [w for w in caught if "'value' is deprecated" in str(w.message)]
