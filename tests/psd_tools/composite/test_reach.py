"""Bounding boxes a layer and its effects can paint on."""

import importlib
import logging
from typing import Any, cast

import numpy as np
import pytest

from psd_tools.api.layers import (
    Layer,
)
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite import composite, reach, utils
from psd_tools.composite.reach import (
    cast_bbox,
    content_bbox,
    shadow_reach,
    stroke_reach,
    vector_stroke_reach,
)
from psd_tools.constants import (
    BlendMode,
    Tag,
)
from psd_tools.terminology import Key

from ..utils import all_files, full_name

composite_module = importlib.import_module("psd_tools.composite.composite")


def test_an_unmeasurable_stroke_falls_back_to_the_layer_box(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A descriptor ``stroke_reach()`` cannot read must not break the cull.

    #808 reaches the fallback only while measuring a group's children, but the
    cull runs it for every non-group layer of every document, so a descriptor
    that trips it reaches far more composites. A non-numeric ``Key.SizeKey``
    is the ``ValueError`` arm -- ``stroke_bbox()`` does ``float()`` on whatever
    it finds -- and it is the one defect no amount of tolerance can read past:
    there is no defensible width to invent for a stroke that does not state
    one (#826).

    The layer then culls on its own box: degraded to the unwidened decision
    rather than raising.

    The composite that keeps the layer degrades the same way rather than
    raising, which is #826's half: an effect nobody can read is dropped and
    the document it sits on still renders.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    broken = list(layer.effects.find("stroke"))
    assert broken, "the fixture carries the stroke this test breaks"
    for effect in broken:
        effect.descriptor[Key.SizeKey] = "wide"

    with caplog.at_level(logging.DEBUG, logger="psd_tools.composite.reach"):
        assert stroke_reach(layer) == layer.bbox, "measurement gave up"
    assert any(
        "Cannot measure a stroke effect" in record.message for record in caplog.records
    ), "the box matching bbox has to be the fallback, not an unmeasured layer"
    # The viewport the reach would have saved the layer on: culled instead of
    # raising, which is what the composite did before the cull consulted it.
    narrow = psd.composite(viewport=(0, 0, 8, 32), ignore_preview=True)
    assert not np.asarray(narrow.convert("RGBA"))[..., 3].any()

    # The whole document, where the layer is not culled: what comes out is
    # the same document with that stroke switched off -- the effect dropped,
    # and nothing else with it.
    whole = np.asarray(psd.composite(ignore_preview=True).convert("RGBA"))
    off = PSDImage.open(full_name("effects/outside-stroke.psd"))
    for effect in off[0].effects.find("stroke"):
        effect.descriptor[Key.Enabled] = False
    assert whole[..., 3].any(), "the layer went with its unreadable stroke"
    assert np.array_equal(
        whole, np.asarray(off.composite(ignore_preview=True).convert("RGBA"))
    ), "the unreadable stroke left something behind"


def test_one_unmeasurable_stroke_keeps_the_reach_of_the_other() -> None:
    """A descriptor that cannot be measured costs its own box, not the layer's.

    A fallback around the whole loop would send the measurement back to
    ``layer.bbox`` for any effect that raised, discarding what the effects
    before it contributed. ``double-stroke-effects.psd`` is the fixture that
    tells the two apart (#798) -- its layer carries a 1 px outset and a 1 px
    inset stroke, which grow the box by different amounts -- so breaking the
    wider one leaves the narrower one's box behind rather than the layer's.

    Keeping it matters in the direction the box is used: over-measuring costs
    a group some canvas nobody draws on, while under-measuring clips a stroke
    or culls a layer that has one (#826).
    """
    psd = PSDImage.open(full_name("effects/double-stroke-effects.psd"))
    layer = psd[1]
    outset, inset = list(layer.effects.find("stroke"))
    assert stroke_reach(layer) == (0, -1, 32, 31), "both strokes measured"

    outset.descriptor[Key.SizeKey] = "wide"
    assert stroke_reach(layer) == (1, 0, 31, 30), "the inset stroke's own box"
    inset.descriptor[Key.SizeKey] = "wide"
    assert stroke_reach(layer) == vector_stroke_reach(layer), "nothing left to measure"


def _grouped(psd: PSDImage, layer_list: Any, name: str) -> Any:
    """An isolated group holding ``layer_list``.

    ``Normal`` rather than the ``create_group()`` default of pass-through:
    every caller here is measuring what an *isolated* group does to its
    contents' reach, which is the branch a pass-through group skips.
    """
    return psd.create_group(layer_list, name=name, blend_mode=BlendMode.NORMAL)


def test_an_isolated_group_composites_on_its_contents_reach() -> None:
    """A group's viewport counts its children's effects, not just their boxes.

    ``Group.bbox`` is the union of its children's own bounding boxes, and a
    child's outset or centered stroke reaches past its own box and therefore
    past the group's (#808). The union has to be taken over every descendant
    and through nested groups: a stroke three levels down still paints on the
    outermost isolated group's canvas.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    assert layer.bbox == (8, 8, 24, 24)
    inner = _grouped(psd, [layer], "Inner")
    outer = _grouped(psd, [inner], "Outer")

    assert outer.bbox == (8, 8, 24, 24), "the box the group used to composite on"
    assert content_bbox(outer) == (4, 4, 28, 28), "the 3 px outset stroke, two deep"


def test_content_bbox_counts_a_nested_groups_own_stroke() -> None:
    """A group child reaches outside its box the same way a layer does.

    An isolated parent has to hold the stroke box of a group *inside* it, not
    just the boxes of that group's contents. Without that, the parent hands
    the nested group a viewport ending at the group's own edge, and its stroke
    paints fewer pixels than the identical group at the document root, where
    the two should agree. It does not make a stroke on a group *correct* --
    that is #808's other item, still open wherever the stroke box escapes the
    viewport being composited on.

    No fixture in the corpus puts a stroke effect on a group, so the effect
    block is copied onto one from a layer that has it. Authoring that document
    belongs with the fix for the root case.

    The borrowed stroke is size 7 while the layer inside carries size 1, so the
    group's own reach is the binding one: a helper that descended into the
    group without measuring the group would land on the layer's smaller box and
    look right.
    """
    psd = PSDImage.open(full_name("effects/center-stroke-sizes.psd"))
    layer = next(sub for sub in psd if sub.name == "Size 1")
    wider = next(sub for sub in psd if sub.name == "Size 7")
    effects = wider.tagged_blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO)
    inner = _grouped(psd, [layer], "Inner")
    outer = _grouped(psd, [inner], "Outer")
    inner.tagged_blocks.set_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO, effects)

    assert stroke_reach(layer) == (14, 14, 34, 34), "the layer's own size 1"
    assert stroke_reach(inner) == (11, 11, 37, 37), "the group's borrowed size 7"
    assert outer.bbox == (16, 16, 32, 32)
    assert content_bbox(outer) == (11, 11, 37, 37)


def test_content_bbox_spans_every_child_not_just_one() -> None:
    """Both ends of the union move, so neither end can come from one child.

    ``center-stroke-sizes.psd``'s squares carry centered strokes of different
    sizes, so the leftmost and the rightmost grow the box by different amounts
    -- 2 px and 5 px. A helper that stopped at the first or the last child
    would get one end right and the other wrong.
    """
    psd = PSDImage.open(full_name("effects/center-stroke-sizes.psd"))
    first = next(layer for layer in psd if layer.name == "Size 1")
    last = next(layer for layer in psd if layer.name == "Size 7")
    assert (first.bbox, last.bbox) == ((16, 16, 32, 32), (144, 16, 160, 32))
    group = _grouped(psd, [first, last], "Both")

    assert group.bbox == (16, 16, 160, 32)
    assert content_bbox(group) == (14, 11, 165, 37)


def test_content_bbox_ignores_a_hidden_or_clipping_child() -> None:
    """The union counts the children ``Group.bbox`` counts, and no others.

    A hidden child is not composited at all. A clipping child is, but only
    through :py:meth:`Compositor._apply_clip_layers`, which keeps its color and
    discards its coverage -- so it cannot paint outside the layer it clips to,
    and that layer is a non-clipping child already counted.
    """
    for hide, clip in ((True, False), (False, True)):
        psd = PSDImage.open(full_name("effects/center-stroke-sizes.psd"))
        base = next(layer for layer in psd if layer.name == "Size 1")
        other = next(layer for layer in psd if layer.name == "Size 7")
        group = _grouped(psd, [base, other], "Both")
        other.visible = not hide
        other.clipping = clip

        assert group.bbox == (16, 16, 32, 32), (hide, clip)
        assert content_bbox(group) == (14, 14, 34, 34), (hide, clip)


def test_content_bbox_is_not_dragged_to_the_origin_by_an_empty_child() -> None:
    """A visible child with no bounding box contributes nothing, not a corner.

    ``center-stroke-sizes.psd`` ships an empty pixel layer -- visible,
    non-clipping, bbox ``(0, 0, 0, 0)`` -- alongside its squares. Folding that
    into the union as though it were a box at the origin would pull the group's
    left and top edges to the canvas corner, and composite it on a viewport far
    larger than anything inside it.
    """
    psd = PSDImage.open(full_name("effects/center-stroke-sizes.psd"))
    empty = next(layer for layer in psd if layer.name == "Layer 1")
    stroked = next(layer for layer in psd if layer.name == "Size 7")
    assert empty.bbox == (0, 0, 0, 0)
    assert empty.is_visible() and not empty.clipping
    group = _grouped(psd, [empty, stroked], "Both")

    assert group.bbox == (144, 16, 160, 32)
    assert content_bbox(group) == (139, 11, 165, 37)


def test_content_bbox_of_a_group_whose_children_are_all_hidden() -> None:
    """An empty group still composites on an empty viewport, as it always has.

    ``utils.union_bbox`` treats ``(0, 0, 0, 0)`` as "nothing here" rather than
    as a box at the origin, so an empty group does not acquire one.
    """
    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    layer = psd[0]
    group = _grouped(psd, [layer], "Empty")
    layer.visible = False

    assert group.bbox == (0, 0, 0, 0)
    assert content_bbox(group) == (0, 0, 0, 0)


def test_group_contents_are_measured_once_per_composite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The effect-aware box is memoized for the pass, not rebuilt per level.

    Without the memo the outermost group measures the whole subtree, then
    compositing descends and every group inside measures its own subtree over
    again: O(nodes x depth), and exactly ``d(d + 1) / 2`` down a chain of
    isolated groups, so depth 8 costs 36 measurements instead of 8.

    The 8 is the seven *inner* groups plus the one leaf layer, not the eight
    groups: ``_get_group()`` asks ``content_bbox()`` about the outermost group
    directly, and only the children it descends to go through
    ``paint_bbox()``.

    ``paint_bbox()`` is the probe rather than the ``stroke_reach()`` inside
    it, because the memo under test is ``content_bbox()``'s and
    ``content_bbox()`` is ``paint_bbox()``'s only caller. ``stroke_reach()``
    has a second one -- the viewport cull calls it per layer (#815) -- so
    counting it would fold the cull's calls into a number that is meant to
    measure the memo alone.

    Counted rather than timed, because the wall-clock difference is noise at
    any depth a real document reaches, and a timing assertion would be flaky
    without measuring anything the call count does not.
    """
    calls = []
    real = reach.paint_bbox

    def counting(layer: Layer, memo: Any) -> tuple[int, int, int, int]:
        calls.append(layer)
        return cast(tuple[int, int, int, int], real(layer, memo))

    monkeypatch.setattr(reach, "paint_bbox", counting)

    psd = PSDImage.open(full_name("effects/outside-stroke.psd"))
    node: Any = psd[0]
    for index in range(8):
        node = _grouped(psd, [node], "G%d" % index)

    composite(psd)
    assert [layer.name for layer in calls] == [
        "G6",
        "G5",
        "G4",
        "G3",
        "G2",
        "G1",
        "G0",
        "Rect",
    ], "each measured once, rather than once per level enclosing it"


def test_a_group_canvas_makes_room_for_a_child_shadow() -> None:
    """A group's content box counts the shadows its children cast.

    It is the canvas an isolated group composites its children on (#808).
    ``masks.psb``'s header band casts a 100 px shadow past the group that
    holds it, which the group's own box, a union of its children's boxes,
    does not reach.
    """
    psd = PSDImage.open(full_name("masks.psb"))
    header = next(layer for layer in psd if layer.name == "Header")
    band = next(layer for layer in psd.descendants() if layer.name == "Rectangle 2")
    assert band.parent is header
    reach = shadow_reach(band)
    assert reach[3] > header.bbox[3]
    assert content_bbox(header)[3] >= reach[3]


def test_the_cast_box_reaches_an_outer_strokes_mitred_corner() -> None:
    """A mitre reaches 1.5 widths from the path, and the box has to hold it."""
    psd = PSDImage.open(full_name("effects/drop-shadow-stroke-outer.psd"))
    layer = next(x for x in psd.descendants() if x.kind == "shape")
    assert layer.stroke is not None
    width = layer.stroke.line_width
    left, top, right, bottom = layer.bbox
    reach = int(np.ceil(1.5 * width))
    assert cast_bbox(layer) == (
        left - reach,
        top - reach,
        right + reach,
        bottom + reach,
    )


# A fill layer's shadow is drawn from the box grown by a margin where it is cast
# past the canvas edge (#1156), which ``shadow_reach`` does not add.
_SHADOW_PAST_CANVAS = pytest.mark.xfail(
    strict=True, reason="a shadow cast past the canvas is drawn beyond its reach"
)


_UNDECODABLE = pytest.mark.skip(reason="the fixture's own pixels do not decode")


def _mark(filename: str) -> Any:
    if "mask-fill-canvas-edge-shadow" in filename:
        return pytest.param(filename, marks=_SHADOW_PAST_CANVAS)
    if filename.endswith("group-divider-blend-mode.psd"):
        return pytest.param(filename, marks=_UNDECODABLE)
    return filename


def _drawn_boxes_inside_reach(
    monkeypatch: pytest.MonkeyPatch, psd: PSDImage
) -> list[tuple[str, str, tuple[int, int, int, int]]]:
    """Render ``psd`` and each layer with an effect; the drawn boxes beyond reach.

    Spies on the two measurements an effect is drawn on, ``_read_drop_shadow()``
    for a shadow and ``stroke_bbox()`` for a stroke, and keeps those that
    ``effect_reach()`` does not hold.
    """
    drawn: list[tuple[str, Layer, tuple[int, int, int, int]]] = []
    stroking: list[Layer] = []
    read_shadow = composite_module.Compositor._read_drop_shadow
    measure_stroke = composite_module.stroke_bbox

    def spy_shadow(self: Any, layer: Layer, *args: Any, **kwargs: Any) -> Any:
        spec = read_shadow(self, layer, *args, **kwargs)
        if spec is not None:
            drawn.append(("shadow", layer, spec.bbox))
        return spec

    def spy_stroke(*args: Any, **kwargs: Any) -> Any:
        box = measure_stroke(*args, **kwargs)
        drawn.append(("stroke", stroking[-1], box))
        return box

    def spying_on(name: str) -> Any:
        method = getattr(composite_module.Compositor, name)

        def wrapper(self: Any, layer: Layer, *args: Any, **kwargs: Any) -> Any:
            stroking.append(layer)
            try:
                return method(self, layer, *args, **kwargs)
            finally:
                stroking.pop()

        return wrapper

    monkeypatch.setattr(composite_module.Compositor, "_read_drop_shadow", spy_shadow)
    monkeypatch.setattr(composite_module, "stroke_bbox", spy_stroke)
    for name in ("_add_stroke_effects", "_stroke_effect_cut"):
        monkeypatch.setattr(composite_module.Compositor, name, spying_on(name))

    targets: list[Any] = [psd] + [
        layer
        for layer in psd.descendants()
        if layer.has_effects(name="dropshadow") or layer.has_effects(name="stroke")
    ]
    beyond = []
    for target in targets:
        for force in (False, True):
            drawn.clear()
            if target is psd:
                psd.composite(force=force, ignore_preview=True)
            else:
                target.composite(force=force)
            for kind, layer, box in drawn:
                held = utils.union_bbox(reach.effect_reach(layer), box)
                if not utils.is_empty(box) and held != reach.effect_reach(layer):
                    beyond.append((kind, layer.name, box))
    return beyond


@pytest.mark.parametrize(
    "filename",
    [_mark(f) for f in sorted(all_files())],
)
def test_an_effect_is_drawn_inside_its_reach(
    monkeypatch: pytest.MonkeyPatch, filename: str
) -> None:
    """Every box an effect is drawn on lies inside ``effect_reach()``.

    The cull and a group's canvas both trust that reach, so a stroke or shadow
    drawn beyond it is clipped or culled with its layer.
    """
    psd = PSDImage.open(filename)
    assert _drawn_boxes_inside_reach(monkeypatch, psd) == []
