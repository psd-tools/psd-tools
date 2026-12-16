"""
Shape module.

In PSD/PSB, shapes are all represented as :py:class:`VectorMask` in each
layer, and optionally there might be :py:class:`Origination` object to control
live shape properties and :py:class:`Stroke` to specify how outline is
stylized.
"""

import logging
import math
from itertools import pairwise
from typing import TYPE_CHECKING, ClassVar, Literal

from psd_tools.api._deprecation import deprecated_alias
from psd_tools.api._descriptor import get_blend_mode, get_descriptor, get_scalar
from psd_tools.constants import BlendMode, StrokeAlignment
from psd_tools.psd.descriptor import Descriptor, DescriptorBlock2
from psd_tools.psd.vector import (
    ClipboardRecord,
    InitialFillRule,
    Knot,
    Path,
    PathFillRule,
    Subpath,
    VectorMaskSetting,
    VectorStrokeContentSetting,
)
from psd_tools.terminology import Event

if TYPE_CHECKING:
    from psd_tools.api.protocols import PSDProtocol

logger = logging.getLogger(__name__)


class VectorMask:
    """
    Vector mask data.

    Vector mask is a resolution-independent mask that consists of one or more
    Path objects. In Photoshop, all the path objects are represented as
    Bezier curves. Check :py:attr:`~psd_tools.api.shape.VectorMask.paths`
    property for how to deal with path objects.
    """

    _data = deprecated_alias("_data", "low_level")

    def __init__(self, data: VectorMaskSetting, psd: "PSDProtocol | None" = None):
        #: The underlying structure; mutating it is outside the API contract.
        self.low_level = data
        self._psd = psd
        self._build()

    def _build(self) -> None:
        self._paths = []
        self._clipboard_record = None
        self._initial_fill_rule = None
        if self.low_level.path:
            for x in self.low_level.path:
                if isinstance(x, InitialFillRule):
                    self._initial_fill_rule = x
                elif isinstance(x, ClipboardRecord):
                    self._clipboard_record = x
                elif isinstance(x, Subpath):
                    self._paths.append(x)

    @property
    def inverted(self) -> bool:
        """Invert the mask."""
        return self.low_level.invert

    @property
    def not_linked(self) -> bool:
        """If the knots are not linked."""
        return self.low_level.not_link

    @property
    def disabled(self) -> bool:
        """If the mask is disabled."""
        return self.low_level.disable

    @property
    def paths(self) -> list[Subpath]:
        """
        List of :py:class:`~psd_tools.psd.vector.Subpath`.

        A Subpath is a list of :py:class:`~psd_tools.psd.vector.Knot` items,
        which hold relative Bezier control points.
        :py:attr:`~psd_tools.psd.vector.Subpath.index` names the origination
        item the subpath belongs to, and
        :py:class:`~psd_tools.psd.vector.Subpath.operation` says how to
        combine shape paths. The fill rule is even-odd.

        Example::

            for subpath in layer.vector_mask.paths:
                anchors = [(
                    int(knot.anchor[1] * psd.width),
                    int(knot.anchor[0] * psd.height),
                ) for knot in subpath]

        :return: List of Subpath.
        """
        return self._paths

    @property
    def initial_fill_rule(self) -> int:
        """
        Initial fill rule.

        When 0, fill inside of the path. When 1, fill outside of the shape.

        :return: `int`
        """
        if self._initial_fill_rule is None:
            return 0
        return self._initial_fill_rule.value

    @initial_fill_rule.setter
    def initial_fill_rule(self, value: Literal[0, 1]) -> None:
        if value not in (0, 1):
            raise ValueError(f"Initial fill rule must be 0 or 1, got {value}")
        if value == self.initial_fill_rule:
            return
        if self._initial_fill_rule is None:
            record = InitialFillRule(value)
            if self.low_level.path is None:
                self.low_level.path = Path()
            at = (
                1
                if self.low_level.path
                and isinstance(self.low_level.path[0], PathFillRule)
                else 0
            )
            self.low_level.path.insert(at, record)
            self._initial_fill_rule = record
        else:
            self._initial_fill_rule.value = value
        if self._psd is not None:
            self._psd.mark_updated()

    @property
    def clipboard_record(self) -> ClipboardRecord | None:
        """
        Clipboard record containing bounding box information.

        Depending on the Photoshop version, this field can be `None`.
        """
        return self._clipboard_record

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """
        Bounding box tuple (left, top, right, bottom).

        In relative coordinates, where the top-left corner is (0., 0.) and the
        bottom-right corner is (1., 1.).

        The bounding box accounts for the full extent of all cubic Bezier
        curves, not just the anchor points.

        :return: `tuple`
        """

        def _bezier_extrema(p0: float, p1: float, p2: float, p3: float) -> list[float]:
            """Return t values in (0, 1) where the cubic Bezier has extrema."""
            a = -p0 + 3 * p1 - 3 * p2 + p3
            b = 2 * (p0 - 2 * p1 + p2)
            c = p1 - p0
            ts = []
            if abs(a) < 1e-12:
                if abs(b) > 1e-12:
                    t = -c / b
                    if 0.0 < t < 1.0:
                        ts.append(t)
            else:
                disc = b * b - 4 * a * c
                if disc >= -1e-12:
                    sq = math.sqrt(max(0.0, disc))
                    for t in ((-b + sq) / (2 * a), (-b - sq) / (2 * a)):
                        if 0.0 < t < 1.0:
                            ts.append(t)
            return ts

        def _bezier_eval(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
            u = 1.0 - t
            return u**3 * p0 + 3 * u**2 * t * p1 + 3 * u * t**2 * p2 + t**3 * p3

        xs: list[float] = []
        ys: list[float] = []

        for path in self.paths:
            knots = [k for k in path if isinstance(k, Knot)]
            if len(knots) == 0:
                continue
            # For a single-knot open path there are no segments, but we still
            # need to include the anchor point in the bounding box.
            if len(knots) == 1 and not path.is_closed():
                xs.append(knots[0].anchor[1])
                ys.append(knots[0].anchor[0])
                continue
            pairs = (
                zip(knots, knots[1:] + knots[:1], strict=True)
                if path.is_closed()
                else pairwise(knots)
            )
            for k0, k1 in pairs:
                # anchor = (y, x); leaving/preceding = (y, x)
                x0, y0 = k0.anchor[1], k0.anchor[0]
                x1, y1 = k0.leaving[1], k0.leaving[0]
                x2, y2 = k1.preceding[1], k1.preceding[0]
                x3, y3 = k1.anchor[1], k1.anchor[0]

                xs.extend([x0, x3])
                ys.extend([y0, y3])
                for t in _bezier_extrema(x0, x1, x2, x3):
                    xs.append(_bezier_eval(x0, x1, x2, x3, t))
                for t in _bezier_extrema(y0, y1, y2, y3):
                    ys.append(_bezier_eval(y0, y1, y2, y3, t))

        if not xs:
            return (0.0, 0.0, 1.0, 1.0)
        return (min(xs), min(ys), max(xs), max(ys))

    def __repr__(self) -> str:
        bbox = self.bbox
        return "%s(bbox=(%g, %g, %g, %g) paths=%d%s)" % (
            self.__class__.__name__,
            bbox[0],
            bbox[1],
            bbox[2],
            bbox[3],
            len(self.paths),
            " disabled" if self.disabled else "",
        )


class Stroke:
    """
    Stroke contains decorative information for strokes.

    This is a thin wrapper around
    :py:class:`~psd_tools.psd.descriptor.Descriptor` structure.
    Check `low_level` attribute to get the raw data.
    """

    STROKE_STYLE_LINE_CAP_TYPES: ClassVar[dict[bytes, str]] = {
        b"strokeStyleButtCap": "butt",
        b"strokeStyleRoundCap": "round",
        b"strokeStyleSquareCap": "square",
    }

    STROKE_STYLE_LINE_JOIN_TYPES: ClassVar[dict[bytes, str]] = {
        b"strokeStyleMiterJoin": "miter",
        b"strokeStyleRoundJoin": "round",
        b"strokeStyleBevelJoin": "bevel",
    }

    STROKE_STYLE_LINE_ALIGNMENTS: ClassVar[dict[bytes, StrokeAlignment]] = {
        b"strokeStyleAlignInside": StrokeAlignment.INNER,
        b"strokeStyleAlignOutside": StrokeAlignment.OUTER,
        b"strokeStyleAlignCenter": StrokeAlignment.CENTER,
    }

    _data = deprecated_alias("_data", "low_level")

    def __init__(self, data: VectorStrokeContentSetting):
        #: The underlying structure; mutating it is outside the API contract.
        self.low_level = data
        if self.low_level.classID not in (b"strokeStyle", Event.Stroke):
            logger.warning(f"Unknown class ID found: {self.low_level.classID!r}")

    @property
    def enabled(self) -> bool:
        """If the stroke is enabled."""
        return bool(self.low_level.get(b"strokeEnabled"))

    @property
    def fill_enabled(self) -> bool:
        """If the stroke fill is enabled."""
        return bool(self.low_level.get(b"fillEnabled"))

    @property
    def line_width(self) -> float:
        """Stroke width as recorded, in the unit the file stores it in.

        Photoshop records points for a width set in points, so this is not
        always pixels; 1.0 if the file does not record a readable one.
        """
        return get_scalar(self.low_level, b"strokeStyleLineWidth", float, 1.0)

    @property
    def line_dash_set(self) -> list:
        """
        Line dash set in list of :py:class:`~psd_tools.psd.descriptor.UnitFloat`.

        :return: list
        """
        return self.low_level.get(b"strokeStyleLineDashSet")

    @property
    def line_dash_offset(self) -> float:
        """
        Line dash offset in float.

        :return: float
        """
        return get_scalar(self.low_level, b"strokeStyleLineDashOffset", float, 0.0)

    @property
    def miter_limit(self) -> float | None:
        """Miter limit, or `None` if the file does not record one."""
        return get_scalar(self.low_level, b"strokeStyleMiterLimit", float, None)

    @property
    def line_cap_type(self) -> str:
        """Cap type, one of `butt`, `round`, `square`; `butt` if not recorded."""
        key: bytes = getattr(self.low_level.get(b"strokeStyleLineCapType"), "enum", b"")
        return self.STROKE_STYLE_LINE_CAP_TYPES.get(key, str(key) if key else "butt")

    @property
    def line_join_type(self) -> str:
        """Join type, one of `miter`, `round`, `bevel`; `miter` if not recorded."""
        key: bytes = getattr(
            self.low_level.get(b"strokeStyleLineJoinType"), "enum", b""
        )
        return self.STROKE_STYLE_LINE_JOIN_TYPES.get(key, str(key) if key else "miter")

    @property
    def line_alignment(self) -> StrokeAlignment | None:
        """Alignment, or `None` if the file does not record a readable one."""
        raw = self.low_level.get(b"strokeStyleLineAlignment")
        key = getattr(raw, "enum", b"")
        alignment = self.STROKE_STYLE_LINE_ALIGNMENTS.get(key)
        if alignment is None and raw is not None:
            logger.debug("Cannot read line alignment as StrokeAlignment: %r", raw)
        return alignment

    @property
    def scale_lock(self) -> bool | None:
        """Scale lock, or `None` if the file does not record one."""
        return get_scalar(self.low_level, b"strokeStyleScaleLock", bool, None)

    @property
    def stroke_adjust(self) -> bool | None:
        """Stroke adjust, or `None` if the file does not record one."""
        return get_scalar(self.low_level, b"strokeStyleStrokeAdjust", bool, None)

    @property
    def blend_mode(self) -> BlendMode | None:
        """Blend mode, or `None` if the file does not record a readable one."""
        return get_blend_mode(self.low_level, b"strokeStyleBlendMode")

    @property
    def opacity(self) -> float | None:
        """Opacity in percent, or `None` if the file does not record one."""
        return get_scalar(self.low_level, b"strokeStyleOpacity", float, None)

    @property
    def content(self) -> Descriptor | None:
        """Fill effect."""
        return self.low_level.get(b"strokeStyleContent")

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(width={self.line_width:g})"


class Origination:
    """
    Vector origination.

    Vector origination keeps live shape properties for some of the primitive
    shapes.
    """

    @classmethod
    def create(
        kls, data: DescriptorBlock2
    ) -> "Invalidated | Rectangle | RoundedRectangle | Line | Ellipse":
        """Create the shape that matches a vector origination descriptor."""
        if data.get(b"keyShapeInvalidated"):
            return Invalidated(data)
        origin_type = get_scalar(data, b"keyOriginType", int, 0)
        types = {1: Rectangle, 2: RoundedRectangle, 4: Line, 5: Ellipse}
        return types.get(origin_type, kls)(data)  # type: ignore

    _data = deprecated_alias("_data", "low_level")

    def __init__(self, data: Descriptor) -> None:
        #: The underlying structure; mutating it is outside the API contract.
        self.low_level = data

    @property
    def origin_type(self) -> int:
        """
        Type of the vector shape.

        * 1: :py:class:`~psd_tools.api.shape.Rectangle`
        * 2: :py:class:`~psd_tools.api.shape.RoundedRectangle`
        * 4: :py:class:`~psd_tools.api.shape.Line`
        * 5: :py:class:`~psd_tools.api.shape.Ellipse`

        :return: `int`
        """
        return get_scalar(self.low_level, b"keyOriginType", int, 0)

    @property
    def resolution(self) -> float | None:
        """Resolution, or `None` if the file does not record one.

        :return: `float` or `None`
        """
        return get_scalar(self.low_level, b"keyOriginResolution", float, None)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """Bounding box of the live shape in pixels; zeros if the file does not record one.

        The box is in pixels at any document resolution, unlike a stroke width.

        :return: `tuple` of `float`
        """
        return self._read_bbox() or (0.0, 0.0, 0.0, 0.0)

    def _read_bbox(self) -> tuple[float, float, float, float] | None:
        rect = get_descriptor(self.low_level, b"keyOriginShapeBBox")
        sides = [
            get_scalar(rect, key, float, None)
            for key in (b"Left", b"Top ", b"Rght", b"Btom")
        ]
        if any(side is None or not math.isfinite(side) for side in sides):
            return None
        return (sides[0], sides[1], sides[2], sides[3])  # type: ignore[return-value]

    @property
    def index(self) -> int:
        """
        Origination item index.

        :return: `int`
        """
        return get_scalar(self.low_level, b"keyOriginIndex", int, 0)

    @property
    def invalidated(self) -> bool:
        """
        Whether the live shape is invalidated.

        :return: `bool`
        """
        return False

    def __repr__(self) -> str:
        bbox = self.bbox
        return f"{self.__class__.__name__}(bbox=({bbox[0]:g}, {bbox[1]:g}, {bbox[2]:g}, {bbox[3]:g}))"


class Invalidated(Origination):
    """
    Invalidated live shape.

    This equals to a primitive shape that does not provide Live shape
    properties. Use :py:class:`~psd_tools.api.shape.VectorMask` to access
    shape information instead of this origination object.
    """

    @property
    def invalidated(self) -> bool:
        """Always `True`."""
        return True

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}()"


class Rectangle(Origination):
    """Rectangle live shape."""


class Ellipse(Origination):
    """Ellipse live shape."""


class RoundedRectangle(Origination):
    """Rounded rectangle live shape."""

    @property
    def radii(self) -> Descriptor | None:
        """
        Corner radii of rounded rectangles.

        The order is top-left, top-right, bottom-left, bottom-right.

        :return: :py:class:`~psd_tools.psd.descriptor.Descriptor`
        """
        return self.low_level.get(b"keyOriginRRectRadii")


class Line(Origination):
    """Line live shape."""

    @property
    def line_end(self) -> Descriptor:
        """
        Line end.

        :return: :py:class:`~psd_tools.psd.descriptor.Descriptor`
        """
        return self.low_level.get(b"keyOriginLineEnd")

    @property
    def line_start(self) -> Descriptor:
        """
        Line start.

        :return: :py:class:`~psd_tools.psd.descriptor.Descriptor`
        """
        return self.low_level.get(b"keyOriginLineStart")

    @property
    def line_weight(self) -> float:
        """
        Line weight.

        :return: `float`
        """
        return get_scalar(self.low_level, b"keyOriginLineWeight", float, 0.0)

    @property
    def arrow_start(self) -> bool:
        """Line arrow start.

        :return: `bool`
        """
        return bool(self.low_level.get(b"keyOriginLineArrowSt"))

    @property
    def arrow_end(self) -> bool:
        """
        Line arrow end.

        :return: `bool`
        """
        return bool(self.low_level.get(b"keyOriginLineArrowEnd"))

    @property
    def arrow_width(self) -> float:
        """Line arrow width.

        :return: `float`
        """
        return get_scalar(self.low_level, b"keyOriginLineArrWdth", float, 0.0)

    @property
    def arrow_length(self) -> float:
        """Line arrow length.

        :return: `float`
        """
        return get_scalar(self.low_level, b"keyOriginLineArrLngth", float, 0.0)

    @property
    def arrow_conc(self) -> int:
        """
        Line arrow concavity.

        :return: `int`
        """
        return get_scalar(self.low_level, b"keyOriginLineArrConc", int, 0)
