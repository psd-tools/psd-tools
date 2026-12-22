"""Bounding boxes a layer and its effects can paint on.

Used to cull layers outside a viewport and to size a group's canvas.
"""

import logging
import math
from typing import cast

from psd_tools.api.effects import DropShadow, OuterGlow, Stroke
from psd_tools.api.layers import Artboard, FillLayer, GroupMixin, Layer
from psd_tools.api.utils import dimension_limit
from psd_tools.composite import feather, masks, utils, vector
from psd_tools.composite.effects import drop_shadow_bbox, stroke_bbox
from psd_tools.constants import GlowTechnique, StrokeAlignment, Tag
from psd_tools.terminology import Key

logger = logging.getLogger(__name__)


def path_bbox(layer: Layer) -> tuple[int, int, int, int]:
    """The box of the layer's vector mask in document pixels.

    ``layer.bbox`` follows the layer record, which can be wider than the path.
    A layer without a path to measure keeps ``layer.bbox``.
    """
    mask = layer.vector_mask if layer.has_vector_mask() else None
    if mask is None or not any(len(path) for path in mask.paths):
        return layer.bbox
    left, top, right, bottom = mask.bbox
    width, height = layer._psd.width, layer._psd.height
    try:
        return (
            round(left * width),
            round(top * height),
            round(right * width),
            round(bottom * height),
        )
    except (OverflowError, ValueError):
        return layer.bbox


# An outer stroke is drawn as a pen of twice its width, so a mitre reaches
# ``vector._MITER_REACH`` widths from the path, one of which the stroke's reach has.
_MITER_EXTRA = vector._MITER_REACH - 1.0


def vector_stroke_reach(layer: Layer) -> tuple[int, int, int, int]:
    """``layer.bbox`` grown by the width of a centred or outer vector stroke.

    An inner stroke stays inside the path. A width that cannot be read leaves
    the box as it is, since this runs for every layer the cull visits.
    """
    bbox = layer.bbox
    stroke = layer.stroke if layer.has_vector_mask() else None
    if (
        stroke is None
        or not stroke.enabled
        or stroke.line_alignment is StrokeAlignment.INNER
    ):
        return bbox
    try:
        width = max(math.ceil(vector.stroke_width_px(stroke.low_level)), 0)
    except (OverflowError, ValueError, TypeError):
        return bbox
    return utils.grow(bbox, width)


def stroke_reach(layer: Layer) -> tuple[int, int, int, int]:
    """``layer.bbox`` grown to every box its strokes are drawn on.

    A stroke is one of the two effects that reach outside the layer, and
    :py:func:`shadow_reach` measures the other: the three overlays draw on
    ``layer.bbox`` and are pasted from it, and glow, satin and bevel are not
    implemented. :py:func:`effect_reach` is the two together, and is what the
    callers ask.

    ``find("stroke")`` rather than a descriptor walk, so this stays in lockstep
    with the loop in :py:meth:`Compositor._add_stroke_effects` that actually
    draws them: both skip a disabled effect and both skip every effect when the
    layer's master switch is off.

    Two callers ask it for different reasons: :py:func:`paint_bbox`, how wide
    a canvas a group has to composite its children on (#808), and
    :py:meth:`Compositor._accepts`, whether a layer paints inside the viewport
    at all (#815). The second reaches every non-group layer the cull visits,
    not just a group's children, so the degradation has to stay total -- and
    total per effect, not for the whole loop: an effect whose box cannot be
    read is skipped rather than taken as a verdict on the layer, so a stroke
    beside it still grows the box. That leaves the box wider than what gets
    drawn, never narrower, since ``_add_stroke_effects`` calls
    ``stroke_bbox()`` on the same descriptor, drops the same effect, and can
    only drop one more over the paint this never reads. Wider is the safe
    direction for both callers: it costs a group canvas nobody draws on, where
    narrower clips a stroke or culls a layer that has one (#826).
    """
    bbox = layer.bbox
    if utils.is_empty(bbox):
        return bbox
    bbox = vector_stroke_reach(layer)
    for effect in utils.readable(layer, Stroke):
        try:
            bbox = utils.union_bbox(
                bbox,
                stroke_bbox(
                    layer.bbox,
                    effect.low_level,
                    layer._psd._max_alloc_bytes,
                    max_dimension=dimension_limit(layer._psd.version),
                    color_mode=layer._psd.color_mode,
                ),
            )
        except utils.UNREADABLE as error:
            logger.debug("Cannot measure a stroke effect of %s: %s", layer, error)
    return bbox


def cast_bbox(
    layer: Layer,
    memo: "ContentBBoxes | None" = None,
    feathered: bool = True,
) -> tuple[int, int, int, int]:
    """The box a layer's silhouette can cover, which is what casts its shadow.

    A layer's own box, except for a group: its silhouette is its composited
    contents, effects included, and a child's stroke or shadow runs past the
    group's box, which is the union of its children's own. The group's
    content box is every box those contents paint on (#808). A vector stroke
    that is drawn from the path casts too, so it grows the box of an object,
    out to where an outer stroke's mitred corners can reach. A solid fill's box
    grows by its mask's feather when ``feathered``, which is only so when that
    blur is drawn.
    """
    if layer.is_group():
        return content_bbox(layer, memo)
    bbox = vector_stroke_reach(layer)
    if feathered:
        bbox = utils.union_bbox(bbox, feather_reach(layer))
    stroke = layer.stroke if layer.has_vector_mask() else None
    if (
        stroke is not None
        and stroke.enabled
        and stroke.line_alignment is StrokeAlignment.OUTER
    ):
        try:
            extra = math.ceil(vector.stroke_width_px(stroke.low_level) * _MITER_EXTRA)
        except (OverflowError, ValueError, TypeError):
            return bbox
        extra = max(extra, 0)
        return utils.grow(bbox, extra)
    return bbox


def shadow_source(
    cast_from: tuple[int, int, int, int],
    distance: float,
    size: float,
    casts_past_canvas: bool,
) -> tuple[int, int, int, int]:
    """The box a drop shadow is cast from, grown where a fill casts past the canvas."""
    if not casts_past_canvas:
        return cast_from
    return utils.grow(cast_from, math.ceil(abs(distance) + max(size, 0.0)) + 2)


def is_solid_glow(effect: OuterGlow) -> bool:
    """Whether a glow is painted a solid colour, the only fill drawn for one."""
    return effect.low_level.get(Key.Color) is not None


def shadow_reach(
    layer: Layer, memo: "ContentBBoxes | None" = None
) -> tuple[int, int, int, int]:
    """``layer.bbox`` grown to every box its drop shadows are drawn on.

    The shadow's half of :py:func:`effect_reach`, measured the way
    :py:func:`stroke_reach` measures a stroke and degrading the same way: an
    effect whose box cannot be read is skipped, which leaves the box wider
    than what gets drawn and never narrower, because
    :py:meth:`Compositor._apply_drop_shadows` calls ``drop_shadow_bbox()`` on
    the same box and values and drops the same effect.

    The box is grown from :py:func:`cast_bbox`, not from ``layer.bbox``, so a
    group's shadow is measured from everything the group casts it from. The
    group's own shadow list is read first, so a group with no shadow never
    measures its contents here.
    """
    bbox = layer.bbox
    if utils.is_empty(bbox):
        return bbox
    shadows = utils.readable(layer, DropShadow) + [
        glow for glow in utils.readable(layer, OuterGlow) if is_solid_glow(glow)
    ]
    if not shadows:
        return bbox
    # Drawn from the narrow box where the feather is not rendered, so a shadow
    # the wide box cannot afford is still measured.
    past_canvas = masks.fill_casts_past_canvas(layer)
    cast_boxes = dict.fromkeys(
        (cast_bbox(layer, memo), cast_bbox(layer, memo, feathered=False))
    )
    for effect in shadows:
        shadow = cast(DropShadow | OuterGlow, effect)
        glow = isinstance(shadow, OuterGlow)
        distance = 0.0 if glow else cast(DropShadow, shadow).distance
        angle = 0.0 if glow else shadow.angle
        for cast_from in cast_boxes:
            try:
                bbox = utils.union_bbox(
                    bbox,
                    drop_shadow_bbox(
                        shadow_source(cast_from, distance, shadow.size, past_canvas),
                        distance,
                        angle,
                        shadow.size,
                        max_dimension=dimension_limit(layer._psd.version),
                        distance_field=isinstance(shadow, OuterGlow)
                        and shadow.glow_type == GlowTechnique.PRECISE_MATTE,
                    ),
                )
                break
            except utils.UNREADABLE as error:
                logger.debug("Cannot measure a drop shadow of %s: %s", layer, error)
    return bbox


def feather_reach(layer: Layer) -> tuple[int, int, int, int]:
    """``layer.bbox`` grown by the feather of a solid fill's mask.

    Wider than what is drawn when the mask is a real channel the compositor
    leaves unblurred, which is the safe direction for a cull or a group canvas.
    """
    bbox = layer.bbox
    mask = layer.mask
    if (
        not isinstance(layer, FillLayer)
        or layer.kind != "solidcolorfill"
        or layer.vector_mask is not None
        or mask is None
        or mask.disabled
        or mask.parameters is None
        or utils.is_empty(bbox)
    ):
        return bbox
    return feather.grown_viewport(
        bbox, feather.feather_radius(mask.parameters.user_mask_feather)
    )


def effect_reach(
    layer: Layer, memo: "ContentBBoxes | None" = None
) -> tuple[int, int, int, int]:
    """``layer.bbox`` grown to every box its effects are drawn on.

    Both callers need the whole outward reach, for the reasons
    :py:func:`stroke_reach` gives: a group canvas that clips a child's
    shadow loses it as surely as one that clips its stroke, and a layer whose
    own box has cleared the viewport can still cast a shadow back into it.
    """
    return utils.union_bbox(
        utils.union_bbox(stroke_reach(layer), shadow_reach(layer, memo)),
        feather_reach(layer),
    )


ContentBBoxes = dict[int, tuple[int, int, int, int]]


def clips_beyond_bbox(layer: Layer) -> bool:
    """Whether the layer's clips can paint outside its own box."""
    return (
        layer.kind == "pixel"
        and layer.tagged_blocks.get_data(Tag.TRANSPARENCY_SHAPES_LAYER, 1) == 0
        and layer.tagged_blocks.get_data(Tag.BLEND_CLIPPING_ELEMENTS) == 0
        and bool(layer.clip_layers)
    )


def paint_bbox(layer: Layer, memo: ContentBBoxes) -> tuple[int, int, int, int]:
    """Every box ``layer`` and everything inside it can put paint on."""
    bbox = effect_reach(layer, memo)
    if layer.is_group():
        bbox = utils.union_bbox(bbox, content_bbox(layer, memo))
    elif clips_beyond_bbox(layer):
        for clip in layer.clip_layers:
            if clip.is_visible():
                bbox = utils.union_bbox(bbox, paint_bbox(clip, memo))
    return bbox


def content_bbox(
    group: Layer, memo: ContentBBoxes | None = None
) -> tuple[int, int, int, int]:
    """The box an isolated group has to composite its contents on.

    ``Group.bbox`` is the union of its children's own bounding boxes and
    excludes effect coverage, so a child's outset or centered stroke reaches
    past its own box and therefore past the group's. Compositing the group on
    that box clips the stroke away with no viewport the caller could widen to
    get it back (#808).

    An ``Artboard`` stops the descent. Its ``bbox`` is the artboard rectangle
    rather than a union of its children -- the children routinely run past it
    -- and intersecting with it is how the artboard clip is implemented here.
    Growing it to fit a child would paint into the gap between two artboards,
    which Photoshop's own render leaves empty.

    The children counted are the ones ``Group.extract_bbox()`` counts, so the
    box can only grow and never move. Clipping children are normally bounded
    by the base layer they clip to, except when :py:func:`clips_beyond_bbox`
    holds, in which case :py:func:`paint_bbox` counts their extents through
    the base child.

    Visibility is read the way ``Group.bbox`` reads it and not the way
    ``layer_filter`` does, so a child the filter excludes is measured here, as
    ``extract_bbox()`` measures it for the group's own box; the two stay
    consistent rather than one being narrowed alone.
    """
    bbox = group.bbox
    if isinstance(group, Artboard):
        return bbox
    if memo is None:
        memo = {}
    elif id(group) in memo:
        return memo[id(group)]
    for child in cast(GroupMixin, group):
        if not child.is_visible() or child.clipping:
            continue
        bbox = utils.union_bbox(bbox, paint_bbox(child, memo))
    memo[id(group)] = bbox
    return bbox
