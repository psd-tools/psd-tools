"""Utility functions for composite operations."""

import logging
from collections.abc import Iterator
from typing import Any, Protocol, cast, overload

import numpy as np
from numpy.typing import NDArray

from psd_tools.api.effects import _kind_by_name
from psd_tools.api.layers import Layer
from psd_tools.constants import BlendMode, Tag
from psd_tools.psd.descriptor import Descriptor

logger = logging.getLogger(__name__)

# A divisor or a fill is usually a canvas, but ``draw_stroke_effect()``
# normalizes by a NumPy scalar and every caller may pass a plain float.
_Scalable = NDArray[np.floating] | np.floating[Any] | float


def divide(
    a: NDArray[np.floating],
    b: _Scalable,
    fill: _Scalable = 1.0,
) -> NDArray[np.floating]:
    """Divide ``a`` by ``b``, substituting ``fill`` where ``b`` is not positive.

    Every divisor in the compositor is an alpha or a coverage, so a zero one
    means "nothing here" rather than an arithmetic accident, and the quotient
    is undefined at exactly those pixels. What belongs there instead is the
    caller's to say: un-premultiplying a color wants a color to fall back to,
    while a ratio of two alphas wants an opacity. The default 1.0 reads as
    white in normalized color space and as fully opaque in alpha, which is what
    every caller that does not pass ``fill`` relies on.

    ``fill`` may be a full canvas as well as a scalar, so a caller can fall
    back per pixel to something it already has in hand.

    Skipping those pixels via ``where=`` also avoids computing an invalid
    quotient only to overwrite it -- the divisor is never negative here, so
    ``b > 0`` and "b is nonzero" are the same test.
    """
    out = np.full(
        np.broadcast_shapes(np.shape(a), np.shape(b)),
        fill,
        dtype=np.result_type(a, b),
    )
    return np.divide(a, b, out=out, where=np.asarray(b) > 0)


def is_empty(bbox: tuple[int, int, int, int]) -> bool:
    """Whether a ``(left, top, right, bottom)`` box covers no pixel."""
    return bbox[0] >= bbox[2] or bbox[1] >= bbox[3]


def grow(bbox: tuple[int, int, int, int], by: int) -> tuple[int, int, int, int]:
    """The box grown by ``by`` pixels on every side."""
    return (bbox[0] - by, bbox[1] - by, bbox[2] + by, bbox[3] + by)


def document_box(layer: Layer) -> tuple[int, int, int, int]:
    """The canvas of the layer's document, as a box at the origin."""
    return (0, 0, layer._psd.width, layer._psd.height)


def intersect(
    a: tuple[int, int, int, int], b: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """Calculate intersection of two bounding boxes."""
    inter = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    if is_empty(inter):
        return (0, 0, 0, 0)
    return inter


def union_bbox(
    a: tuple[int, int, int, int], b: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """The smallest bounding box containing both, ignoring an empty one.

    The bounding-box twin of :py:func:`intersect`, and unrelated to
    :py:func:`union`, which is the generalized union of two *coverages*.

    An empty box means "nothing here" rather than a box at the origin, so it
    contributes nothing: growing a real box to reach ``(0, 0, 0, 0)`` would
    drag it to the top-left corner of the canvas.
    """
    if is_empty(a):
        return b
    if is_empty(b):
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def is_fill_disabled(layer: Layer) -> bool:
    """Check if a shape layer's fill is switched off, whichever tag holds it."""
    stroke = layer.tagged_blocks.get_data(Tag.VECTOR_STROKE_DATA)
    return bool(stroke) and getattr(stroke.get("fillEnabled"), "value", True) is False


def has_fill(layer: Layer) -> bool:
    """Check if layer has fill settings."""
    FILL_TAGS = (
        Tag.SOLID_COLOR_SHEET_SETTING,
        Tag.PATTERN_FILL_SETTING,
        Tag.GRADIENT_FILL_SETTING,
        Tag.VECTOR_STROKE_CONTENT_DATA,
    )
    return any(tag in layer.tagged_blocks for tag in FILL_TAGS)


def has_unparsed_fill(layer: Layer) -> bool:
    """Check if a fill block is present but failed to parse, so it reads as missing."""
    blocks = layer.tagged_blocks
    return any(
        tag in blocks and blocks.get_data(tag) is None
        for tag in (
            Tag.SOLID_COLOR_SHEET_SETTING,
            Tag.PATTERN_FILL_SETTING,
            Tag.GRADIENT_FILL_SETTING,
            Tag.VECTOR_STROKE_CONTENT_DATA,
        )
    )


@overload
def union(backdrop: float, source: float) -> float: ...


@overload
def union(
    backdrop: NDArray[np.floating], source: NDArray[np.floating]
) -> NDArray[np.floating]: ...


@overload
def union(backdrop: float, source: NDArray[np.floating]) -> NDArray[np.floating]: ...


@overload
def union(backdrop: NDArray[np.floating], source: float) -> NDArray[np.floating]: ...


def union(
    backdrop: float | NDArray[np.floating],
    source: float | NDArray[np.floating],
) -> float | NDArray[np.floating]:
    """Generalized union of shape."""
    return backdrop + source - (backdrop * source)


def clip(x: NDArray[np.floating]) -> NDArray[np.floating]:
    """Clip between [0, 1]."""
    return np.clip(x, 0.0, 1.0)


class StyledEffect(Protocol):
    """What the compositor needs from an overlay or stroke effect.

    ``Effects.find()`` looks effects up by name at runtime and is typed as
    returning the base ``_Effect``, which does not declare ``blend_mode`` --
    that lives on the mixins the concrete classes bring in. Every name the
    compositor looks up resolves to a class that has one, so the iterators are
    narrowed to this rather than each use being cast separately.
    """

    @property
    def descriptor(self) -> Descriptor:
        """The effect's descriptor."""

    @property
    def opacity(self) -> float:
        """The effect's opacity, in percent."""

    @property
    def blend_mode(self) -> BlendMode:
        """The effect's blend mode."""


def styled(effects: Iterator[Any]) -> Iterator[StyledEffect]:
    """Narrow ``Effects.find()`` results to :py:class:`StyledEffect`."""
    return cast(Iterator[StyledEffect], effects)


# What an effect descriptor psd-tools did not write can raise on the way to
# being read, and then used: a key that is absent, so the read lands on the
# ``None`` ``Descriptor.get()`` returns (AttributeError); a key holding
# something other than what the read expects (TypeError, ValueError); a colour
# class that is none of the five (KeyError); and a number that parses but does
# not survive the arithmetic it is put through -- an infinite stroke size
# (OverflowError out of ``math.ceil``), a gradient scaled to zero
# (ZeroDivisionError). They all mean one thing -- this effect cannot be read --
# and none of them is worth losing the rest of the document over, so every
# guard on an effect read catches the whole set rather than the arm it happens
# to have met.
#
# Not here, deliberately: ``ImportError``, which names the package that would
# have drawn the effect, and ``AssertionError``, which states an invariant of
# this module rather than a property of the file (#826).
UNREADABLE = (
    AttributeError,
    KeyError,
    OverflowError,
    TypeError,
    ValueError,
    ZeroDivisionError,
)


def readable(layer: Layer, name: str) -> list[StyledEffect]:
    """The layer's enabled effects of one kind, empty if they cannot be listed.

    ``Effects`` re-reads the layer's block on every access, so the walk
    ``find()`` makes can fail before it yields anything. The callers guard each
    effect they read; this covers the listing they stand on (#828).
    """
    try:
        kind = _kind_by_name().get(name.lower())
        if kind is None:
            return []
        return list(styled(iter(layer.effects.of_type(kind, active=True))))
    except UNREADABLE as error:
        # Lazy arguments, not ``%``: a path that degrades must not depend on
        # formatting the layer it is degrading. ``logging`` absorbs a failed
        # format; ``%`` would re-raise it out of the handler.
        logger.debug("Cannot list the %s effects of %s: %s", name, layer, error)
        return []
