"""Facts about a layer's masks that decide how they are read and drawn.

``forced`` is whether the layer's masks are redrawn from their vectors, and
``redraws`` whether its pixels are, as the compositor settles them per layer.
"""

from collections.abc import Callable

import numpy as np

from psd_tools.api import numpy_io
from psd_tools.api.layers import FillLayer, Layer, ShapeLayer
from psd_tools.api.utils import check_pixel_size, dimension_limit
from psd_tools.composite import feather, utils


def feathers(layer: Layer, forced: bool) -> tuple[float, float]:
    """The user and vector mask feather this layer renders, ``0.0`` for none.

    The real user mask channel is read as it stands, as is the stored
    channel of a mask rendered from a vector mask: neither is blurred here.
    """
    mask = layer.mask
    if (
        mask is None
        or mask.disabled
        or mask.parameters is None
        or (mask.has_real() and not forced)
    ):
        return 0.0, 0.0
    user = feather.feather_radius(mask.parameters.user_mask_feather)
    vector_feather = feather.feather_radius(mask.parameters.vector_mask_feather)
    if mask.flags.user_mask_from_render and layer.vector_mask is not None:
        user = 0.0
    return user, vector_feather


def repeats_shape(layer: Layer, redraws: bool, forced: bool) -> bool:
    """Whether the mask is the stored shape channel again, pixel for pixel.

    Applying it would square the layer's edge coverage (#885). Only shape
    and fill layers qualify: elsewhere the mask is a user's, even one made
    from the layer's transparency.
    """
    mask = layer.mask
    if (
        mask is None
        or not isinstance(layer, (ShapeLayer, FillLayer))
        or redraws
        or mask.real_flags is not None
        or mask.bbox != layer.bbox
        or any(feathers(layer, forced))
    ):
        return False
    if mask.parameters and any(
        d not in (None, 255)
        for d in (
            mask.parameters.user_mask_density,
            mask.parameters.vector_mask_density,
        )
    ):
        return False
    stored = layer.numpy("mask", real_mask=True)
    if stored is None:
        return False
    # The mask stays live through the shape read, so it is charged to it.
    numpy_io.check_shape_read(layer, numpy_io._backing_bytes(stored))
    shape = layer.numpy("shape")
    return (
        shape is not None
        and shape.shape == stored.shape
        and bool(np.array_equal(shape, stored))
    )


def fill_reaches_feather(layer: Layer, forced: bool) -> bool:
    """Whether a solid fill is to cover what its feathered mask bleeds onto.

    The stored box of a solid fill is only as large as the mask it was made
    with, and the fill itself has no edge: a mask blurred past that box
    shows the colour there. Other fills lay their geometry out across
    their box, so they keep it.
    """
    return (
        isinstance(layer, FillLayer)
        and layer.kind == "solidcolorfill"
        and layer.vector_mask is None
        and not utils.is_fill_disabled(layer)
        and feathers(layer, forced)[0] > 0.0
    )


def fill_casts_past_canvas(layer: Layer) -> bool:
    """Whether a solid fill's shadow is cast from beyond the canvas edge.

    A fill has no edge of its own, so a layer box that meets the canvas
    does not end there: what its mask leaves covered past the canvas,
    which is the mask's background, is shifted onto the canvas edge by the
    shadow's offset.
    """
    if (
        not isinstance(layer, FillLayer)
        or layer.kind != "solidcolorfill"
        or layer.vector_mask is not None
        or utils.is_fill_disabled(layer)
        or layer.mask is None
        or layer.mask.disabled
        or layer.mask.background_color <= 0
    ):
        return False
    canvas = utils.document_box(layer)
    return utils.intersect(canvas, layer.bbox) == canvas


def feather_domain(layer: Layer) -> tuple[int, int, int, int] | None:
    """The canvas, for a mask that meets it; its edge pixel continues past it."""
    assert layer.mask is not None
    canvas = utils.document_box(layer)
    if utils.intersect(canvas, layer.mask.bbox) == (0, 0, 0, 0):
        return None
    return canvas


def stored_geometry(layer: Layer) -> tuple[tuple[int, int, int, int], float]:
    """The box and background of the stored user mask channel, not the real one."""
    assert layer.mask is not None
    data = layer.mask.low_level
    return (data.left, data.top, data.right, data.bottom), (
        data.background_color / 255.0
    )


def feather_check(layer: Layer) -> Callable[[int, int], None]:
    """The allocation guard for a feather blur's working arrays."""

    def check(columns: int, rows: int) -> None:
        check_pixel_size(
            columns,
            rows,
            1,
            layer._psd._max_alloc_bytes,
            estimated_bytes=columns * rows * feather.BLUR_BYTES,
            warn=False,
            max_dimension=dimension_limit(layer._psd.version),
        )

    return check
