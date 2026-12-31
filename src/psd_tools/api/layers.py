"""
Layer module.

This module implements the high-level layer API for psd-tools, providing
Pythonic interfaces for working with Photoshop layers. It defines the layer
type hierarchy and common operations.

Key classes:

- :py:class:`Layer`: Base class for all layer types
- :py:class:`GroupMixin`: Mixin for layers that contain children (groups, documents)
- :py:class:`Group`: Folder/group layer containing other layers
- :py:class:`PixelLayer`: Regular raster layer with pixel data
- :py:class:`TypeLayer`: Text layer with typography information
- :py:class:`ShapeLayer`: Vector shape layer
- :py:class:`SmartObjectLayer`: Embedded or linked smart object
- :py:class:`AdjustmentLayer`: Non-destructive adjustment (curves, levels, etc.)

Layer hierarchy:

Layers are organized in a tree structure where groups can contain child layers.
The :py:class:`GroupMixin` provides iteration, indexing, and search capabilities::

    # Iterate through all layers
    for layer in psd:
        print(layer.name)

    # Access by index
    first_layer = psd[0]

    # Check if layer is a specific type
    if layer.kind == 'pixel':
        pixels = layer.toarray()

Common layer properties:

- ``name``: Layer name
- ``visible``: Visibility flag
- ``opacity``: Opacity (0-255)
- ``blend_mode``: Blend mode enum
- ``bbox``: Bounding box (left, top, right, bottom)
- ``width``, ``height``: Dimensions
- ``kind``: Layer type string ('pixel', 'group', 'type', etc.)
- ``parent``: Parent layer or document

Layer operations:

- :py:meth:`~Layer.composite`: Render layer to PIL Image
- :py:meth:`~Layer.toarray`: Get pixel data as NumPy array
- :py:meth:`~Layer.topil`: Convert to PIL Image
- :py:meth:`~Layer.has_mask`: Check if layer has a mask
- :py:meth:`~Layer.has_clip_layers`: Check if layer has clipping mask

Example usage::

    from psd_tools import PSDImage

    psd = PSDImage.open('document.psd')

    # Access first layer
    layer = psd[0]

    # Modify layer properties
    layer.visible = False
    layer.opacity = 128
    layer.name = "New Name"

    # Get pixel data
    pixels = layer.toarray()  # NumPy array
    image = layer.topil()   # PIL Image

    # Work with groups
    for group in psd.descendants():
        if group.kind == 'group':
            print(f"Group: {group.name} with {len(group)} layers")

    # Composite specific layer
    rendered = layer.composite()
    rendered.save('layer.png')

Layer types are automatically determined from the underlying PSD structures
and exposed through the ``kind`` property for easy type checking.
"""

import copy
import functools
import logging
import operator
import sys
import uuid
import warnings
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from copy import deepcopy
from itertools import chain
from numbers import Integral
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Literal,
    NamedTuple,
    Protocol,
    Self,
    TypeVar,
    cast,
    runtime_checkable,
)

if TYPE_CHECKING:
    from psd_tools.api.typesetting import TypeSetting

import numpy as np
from PIL import Image, ImageChops

import psd_tools.psd.engine_data as engine_data
from psd_tools.api import numpy_io, pil_io
from psd_tools.api._deprecation import deprecated_alias
from psd_tools.api._resources import ResourceTransfer
from psd_tools.api.effects import Effects, _kind_by_name
from psd_tools.api.mask import Mask
from psd_tools.api.protocols import GroupMixinProtocol, LayerProtocol, PSDProtocol
from psd_tools.api.shape import Origination, Stroke, VectorMask
from psd_tools.api.smart_object import SmartObject
from psd_tools.api.utils import get_color_channels
from psd_tools.color_convert import LAB_NEUTRAL_CHROMA, rgb_to_grayscale
from psd_tools.compression import PSDDecompressionWarning
from psd_tools.constants import (
    BlendMode,
    ChannelID,
    Clipping,
    ColorMode,
    CompatibilityMode,
    Compression,
    ProtectedFlags,
    Resource,
    SectionDivider,
    SheetColorType,
    Tag,
    TextType,
)
from psd_tools.psd.descriptor import Descriptor, DescriptorBlock, String
from psd_tools.psd.header import FileHeader
from psd_tools.psd.image_resources import ImageResource, Integer
from psd_tools.psd.layer_and_mask import (
    ChannelData,
    ChannelDataList,
    ChannelInfo,
    LayerRecord,
    MaskData,
    MaskFlags,
)
from psd_tools.psd.tagged_blocks import (
    ProtectedSetting,
    SectionDividerSetting,
    SmartObjectLayerData,
    TaggedBlocks,
    TypeToolObjectSetting,
)
from psd_tools.psd.vector import ClipboardRecord, Knot, Subpath, _pixel_coordinate
from psd_tools.terminology import Key

logger = logging.getLogger(__name__)


def _checked_opacity(value: int) -> int:
    """Return *value* as a stored opacity, raising as the setter does."""
    if not (0 <= value <= 255):
        raise ValueError(f"Opacity must be in range [0, 255], got {value}")
    return int(value)


def _checked_blend_mode(value: bytes | str | BlendMode) -> BlendMode:
    """Return *value* as a ``BlendMode``, raising as the setter does."""
    if isinstance(value, str):
        value = value.encode("ascii")
    return BlendMode(value)


def _checked_integer(name: str, value: int) -> int:
    if not isinstance(value, Integral) or isinstance(value, bool):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    return int(value)


def _checked_coordinate(name: str, value: int, size: int = 0) -> int:
    """Return *value* as a storable layer coordinate, or raise.

    Bounds are signed 32-bit integers in the file, so both the coordinate
    and the far edge (``value + size``) must fit; anything else would only
    fail when the document is saved.
    """
    value = _checked_integer(name, value)
    if not (-(2**31) <= value <= 2**31 - 1 and -(2**31) <= value + size <= 2**31 - 1):
        raise ValueError(
            f"{name} must keep the rectangle within signed 32-bit "
            f"coordinates, got {name}={value} and size={size}"
        )
    return value


def _compression_for(compression: Compression, depth: int) -> Compression:
    """Return the codec to store a channel with, given the document's *depth*.

    ZIP with prediction delta-encodes whole samples and a 1-bit channel has
    none, so a bitmap document takes plain ZIP. The choice is recorded in the
    channel's own ``compression`` field.
    """
    if depth == 1 and compression == Compression.ZIP_WITH_PREDICTION:
        logger.debug("ZIP with prediction is not defined at depth 1; using ZIP.")
        return Compression.ZIP
    return compression


def _channel_geometry(record: LayerRecord, channel_id: int) -> tuple[int, int] | None:
    """Return the ``(width, height)`` a stored channel was compressed against.

    A mask channel carries its own rectangle, and the user mask's is not the
    real mask's. :py:attr:`Mask.width` cannot answer for both: it reports the
    real rectangle whenever :py:meth:`Mask.has_real` says the real mask's
    parameters are applied, which is a different question from whether the
    real bounds exist -- ``vector-mask2.psd`` has a layer with real bounds and
    ``has_real()`` false.

    ``None`` where the rectangle is missing -- a mask channel with no mask
    block, or a real-mask channel whose ``real_*`` bounds are unset, both of
    which the format permits and neither of which can be decompressed.
    """
    if channel_id not in (
        ChannelID.USER_LAYER_MASK,
        ChannelID.REAL_USER_LAYER_MASK,
    ):
        return record.right - record.left, record.bottom - record.top
    mask = record.mask_data
    if mask is None:
        return None
    if channel_id == ChannelID.USER_LAYER_MASK:
        return mask.right - mask.left, mask.bottom - mask.top
    left, top = mask.real_left, mask.real_top
    right, bottom = mask.real_right, mask.real_bottom
    if left is None or top is None or right is None or bottom is None:
        return None
    return right - left, bottom - top


def _repack_channel(
    record: LayerRecord,
    info: ChannelInfo,
    data: ChannelData,
    source: FileHeader,
    dest: FileHeader,
) -> None:
    """Unpack *data* at *source*'s depth and version and pack it at *dest*'s.

    A channel that cannot be read is left exactly as it stands rather than
    rewritten from what the codec returned. The codec has two ways of failing
    and only one of them raises: the other *succeeds*, with black, which is why
    the read promotes :py:class:`~psd_tools.compression.PSDDecompressionWarning`
    to an error. Repacking a black-filled channel would turn an unreadable
    channel into a readable wrong one.

    ``catch_warnings()`` is process-global and not thread-safe; for the length
    of the read another thread's decode warning is an error too. The scope is
    one statement, as it is in :py:func:`~psd_tools.api.numpy_io._stored_planes`.
    """
    if len(data.data) == 0:
        return
    geometry = _channel_geometry(record, info.id)
    if geometry is None:
        return
    width, height = geometry
    if width <= 0 or height <= 0:
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", PSDDecompressionWarning)
            raw = data.get_data(width, height, source.depth, source.version)
        plane = numpy_io._parse_array(
            raw, cast(Literal[1, 8, 16, 32], source.depth), width
        )
        encoded = numpy_io._encode_array(
            plane, cast(Literal[1, 8, 16, 32], dest.depth), width
        )
    except (PSDDecompressionWarning, ValueError, TypeError, OSError) as e:
        logger.warning(
            "Channel %s could not be re-encoded for depth %d; leaving it as stored: %s",
            info.id,
            dest.depth,
            e,
        )
        return
    data.compression = _compression_for(data.compression, dest.depth)
    data.set_data(encoded, width, height, dest.depth, dest.version)
    info.length = data._length


def _reencoded(
    record: LayerRecord,
    channels: ChannelDataList,
    source: FileHeader,
    dest: FileHeader,
    color: Image.Image | None = None,
) -> tuple[LayerRecord, ChannelDataList]:
    """Copy of *record* and *channels* stored the way *dest*'s document stores them.

    Depth sets the bytes per sample and file version sets the width of an RLE
    channel's row-length words, so a channel moved into a document that
    differs in either is unpacked at *source*'s numbers and packed at *dest*'s.
    The values are unchanged.

    *color* is the layer's pixels already converted to *dest*'s colour mode,
    with no alpha band and the size of the layer's rectangle. It replaces the
    colour channels; the transparency and mask channels belong to no colour
    mode and are repacked like the rest. Everything else on the record --
    opacity, blend mode, mask and tagged blocks -- is kept.

    Neither argument is modified.
    """
    record = copy.deepcopy(record)
    channels = copy.deepcopy(channels)
    if (source.depth, source.version) != (dest.depth, dest.version):
        for info, data in zip(record.channel_info, channels, strict=False):
            if color is None or info.id < 0:
                _repack_channel(record, info, data, source, dest)
    if color is None:
        return record, channels

    depth = cast(Literal[1, 8, 16, 32], dest.depth)
    painted: list[tuple[ChannelInfo, ChannelData]] = []
    for index in range(pil_io.get_pil_channels(color.mode)):
        data = ChannelData(_compression_for(Compression.RLE, depth))
        data.set_data(
            pil_io.encode_channel(color.getchannel(index), depth),
            color.width,
            color.height,
            depth,
            dest.version,
        )
        painted.append((ChannelInfo(id=ChannelID(index), length=data._length), data))
    pairs: list[tuple[ChannelInfo, ChannelData]] = []
    for info, data in zip(record.channel_info, channels, strict=False):
        if info.id >= 0:
            pairs, painted = pairs + painted, []
        else:
            pairs.append((info, data))
    pairs += painted
    record.channel_info = [info for info, _ in pairs]
    channels = ChannelDataList()
    channels.extend(data for _, data in pairs)
    return record, channels


def _set_record_name(record: LayerRecord, name: str) -> None:
    """Store *name* in *record*, both as Unicode and as the legacy Pascal string.

    :raises ValueError: If the name is longer than 255 characters.
    """
    if len(name) >= 256:
        raise ValueError(
            "Layer name too long (%d characters, max 255): %s" % (len(name), name)
        )
    try:
        name.encode("macroman")
        record.name = name
    except UnicodeEncodeError:
        record.name = "?"
    record.tagged_blocks.set_data(Tag.UNICODE_LAYER_NAME, name)


_F = TypeVar("_F", bound=Callable[..., Any])


def _mutates(
    *,
    bbox: Literal["up", "subtree", "both"] | None = None,
    on_change: bool = True,
    visual: bool = True,
    settings: bool = False,
) -> Callable[[_F], _F]:
    """Count the edit, mark the preview stale and drop the bbox caches it invalidates.

    With ``visual`` false the edit leaves the rendered pixels alone, so it counts
    toward the revision without marking the preview.

    With ``settings``, the setter edits an adjustment's own settings. When the
    compositor cannot draw the layer (``_drawable`` is false) the edit counts
    without marking the preview, because a regenerated preview would drop the
    effect the stored one carries.

    With ``on_change``, the decorated property setter acts only when the
    property reads differently afterwards. ``bbox`` names the direction:
    ``"up"`` for ancestors, ``"subtree"`` for descendants, ``"both"`` for each.
    A setter must validate before it mutates: nothing is marked if it raises.
    """

    def decorate(fn: _F) -> _F:
        @functools.wraps(fn)
        def wrapper(self: "Layer | GroupMixin", *args: Any, **kwargs: Any) -> Any:
            before = getattr(self, fn.__name__) if on_change else None
            result = fn(self, *args, **kwargs)
            if on_change and getattr(self, fn.__name__) == before:
                return result
            if visual and not (settings and not cast(Any, self)._drawable()):
                self._psd.mark_updated()
            else:
                self._psd._mark_edited()
            if bbox in ("up", "both"):
                self._invalidate_bbox()
            if bbox in ("subtree", "both") and isinstance(self, Layer):
                self._invalidate_moved_bbox()
            return result

        return cast(_F, wrapper)

    return decorate


class Layer(LayerProtocol):
    """
    Base class of the layers.

    The underlying :py:class:`~psd_tools.psd.layer_and_mask.LayerRecord` is
    available as ``low_level``. It is for inspection: mutating it is outside the
    API contract, and nothing is invalidated automatically. Call
    :py:meth:`~psd_tools.PSDImage.mark_updated` after changing it.
    """

    _kind: ClassVar[str]

    _record = deprecated_alias("_record", "low_level")

    def __init__(
        self,
        parent: "GroupMixin",
        record: LayerRecord,
        channels: ChannelDataList,
    ):
        self._psd = parent._psd
        self._parent: GroupMixinProtocol | None = parent
        #: The underlying :py:class:`~psd_tools.psd.layer_and_mask.LayerRecord`.
        #: Mutating it is outside the API contract.
        self.low_level = record
        self._channels = channels

    @property
    def name(self) -> str:
        """
        Layer name. Writable.

        :return: `str`
        """
        return self.low_level.tagged_blocks.get_data(
            Tag.UNICODE_LAYER_NAME, self.low_level.name
        )

    @name.setter
    @_mutates(visual=False)
    def name(self, value: str) -> None:
        _set_record_name(self.low_level, value)

    @property
    def kind(self) -> str:
        """
        Kind of this layer.

        One of group, artboard, pixel, shape, type, smartobject, fill or
        adjustment, or the lowercase name of a specific fill or adjustment
        class such as solidcolorfill or curves.

        :return: `str`
        """
        return self._kind

    @property
    def layer_id(self) -> int:
        """
        Layer ID.

        :return: int layer id. if the layer is not assigned an id, -1.
        """
        return self.tagged_blocks.get_data(Tag.LAYER_ID, -1)

    def _invalidate_bbox(self) -> None:
        """Invalidate this layer's cached box, if any, and every one above it."""
        # Every parent is a container that caches a box of its own, and the
        # document is one of them: the walk must not stop at a ``Layer``
        # ancestor, or it leaves :py:class:`~psd_tools.PSDImage` stale after a
        # top-level child changed (#814).
        self._drop_bbox()
        parent = self.parent
        if parent is not None:
            parent._invalidate_bbox()

    def _drop_bbox(self) -> None:
        """Clear the box this object caches, if it caches one; nothing above or below."""

    def _invalidate_moved_bbox(self) -> None:
        """Drop the cached boxes this layer carries after an ancestor changed."""
        self._drop_bbox()

    def _check_parent(self, parent: "GroupMixin") -> None:
        """Raise ``ValueError`` if this layer cannot be placed in ``parent``."""

    def _default_duplicate_offset(self) -> tuple[int, int]:
        """Offset ``duplicate()`` applies when the caller gives none."""
        return (0, 0)

    def _descendant_layers(self) -> list["Layer"]:
        """Layers beneath this one, in :py:meth:`GroupMixin.descendants` order."""
        return []

    def _records(self) -> Iterator[LayerRecord]:
        """Yield the low-level records this layer occupies in a layer list."""
        yield self.low_level

    @property
    def visible(self) -> bool:
        """
        Layer visibility. Doesn't take group visibility in account. Writable.

        :return: `bool`
        """
        return self.low_level.flags.visible

    @visible.setter
    @_mutates(bbox="both")
    def visible(self, value: bool) -> None:
        # Up: every ancestor's union gains or loses this layer. Down:
        # ``Group.extract_bbox()`` filters children through ``is_visible()``,
        # which walks up the parent chain (#819).
        self.low_level.flags.visible = bool(value)

    def is_visible(self) -> bool:
        """
        Layer visibility. Takes group visibility in account.

        :return: `bool`
        """
        if not self.visible:
            return False
        elif self.parent is not None:
            return self.parent.is_visible()
        return True

    @property
    def opacity(self) -> int:
        """
        Opacity of this layer in [0, 255] range. Writable.

        :return: int
        """
        return self.low_level.opacity

    @opacity.setter
    @_mutates()
    def opacity(self, value: int) -> None:
        self.low_level.opacity = _checked_opacity(value)

    @property
    def parent(self) -> GroupMixinProtocol | None:
        """Parent of this layer."""
        return self._parent  # type: ignore

    def next_sibling(self, visible: bool = False) -> Self | None:
        """Next sibling of this layer."""
        if self.parent is None:
            return None
        index = self.parent.index(self)  # type: ignore
        for i in range(index + 1, len(self.parent)):
            if not visible or self.parent[i].visible:
                return self.parent[i]  # type: ignore[return-value]
        return None

    def previous_sibling(self, visible: bool = False) -> Self | None:
        """Previous sibling of this layer."""
        if self.parent is None:
            return None
        index = self.parent.index(self)  # type: ignore
        for i in range(index - 1, -1, -1):
            if not visible or self.parent[i].visible:
                return self.parent[i]  # type: ignore[return-value]
        return None

    def is_group(self) -> bool:
        """
        Return True if the layer is a group.

        :return: `bool`
        """
        return False

    @property
    def blend_mode(self) -> BlendMode:
        """
        Blend mode of this layer. Writable.

        Example::

            from psd_tools.constants import BlendMode
            if layer.blend_mode == BlendMode.NORMAL:
                layer.blend_mode = BlendMode.SCREEN

        :return: :py:class:`~psd_tools.constants.BlendMode`.
        """
        return self.low_level.blend_mode

    @blend_mode.setter
    @_mutates()
    def blend_mode(self, value: bytes | str | BlendMode) -> None:
        self.low_level.blend_mode = _checked_blend_mode(value)

    @property
    def left(self) -> int:
        """
        Left coordinate. Writable; the layer's masks, vector paths and transforms move with it.

        :return: int
        """
        return self.low_level.left

    @left.setter
    @_mutates(bbox="up")
    def left(self, value: int) -> None:
        value = _checked_integer("left", value)
        # A move beyond _MAX_OFFSET keeps the existing offset/vector-path
        # error from _translate_data(); a smaller move must still land
        # inside the storable range, however far earlier moves went.
        if abs(value - self.left) <= _MAX_OFFSET:
            _checked_coordinate("left", value, self.width)
        self._move_by(value - self.left, 0)

    @property
    def top(self) -> int:
        """
        Top coordinate. Writable; the layer's masks, vector paths and transforms move with it.

        :return: int
        """
        return self.low_level.top

    @top.setter
    @_mutates(bbox="up")
    def top(self, value: int) -> None:
        value = _checked_integer("top", value)
        if abs(value - self.top) <= _MAX_OFFSET:
            _checked_coordinate("top", value, self.height)
        self._move_by(0, value - self.top)

    @property
    def right(self) -> int:
        """
        Right coordinate.

        :return: int
        """
        return self.low_level.right

    @property
    def bottom(self) -> int:
        """
        Bottom coordinate.

        :return: int
        """
        return self.low_level.bottom

    @property
    def width(self) -> int:
        """
        Width of the layer.

        :return: int
        """
        return self.right - self.left

    @property
    def height(self) -> int:
        """
        Height of the layer.

        :return: int
        """
        return self.bottom - self.top

    @property
    def offset(self) -> tuple[int, int]:
        """
        (left, top) tuple. Writable; the layer's masks, vector paths and transforms move with it.

        :return: `tuple`
        """
        return self.left, self.top

    @offset.setter
    @_mutates(bbox="up")
    def offset(self, value: tuple[int, int]) -> None:
        if len(value) != 2:
            raise ValueError(
                f"Offset must be a tuple of 2 integers, got {len(value)} elements"
            )
        left = _checked_integer("left", value[0])
        top = _checked_integer("top", value[1])
        if abs(left - self.left) <= _MAX_OFFSET:
            _checked_coordinate("left", left, self.width)
        if abs(top - self.top) <= _MAX_OFFSET:
            _checked_coordinate("top", top, self.height)
        self._move_by(left - self.left, top - self.top)

    @property
    def size(self) -> tuple[int, int]:
        """
        (width, height) tuple.

        :return: `tuple`
        """
        return self.width, self.height

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) tuple."""
        return self.left, self.top, self.right, self.bottom

    @property
    def effects_bbox(self) -> tuple[int, int, int, int]:
        """
        (left, top, right, bottom) tuple containing the layer's effects.

        :py:attr:`bbox` grown by the outward reach of each enabled effect that
        :py:meth:`composite` renders, such as a stroke or a drop shadow. A group
        also covers the effects of its children. The box is a conservative
        envelope: it may hold transparent margin, and may widen as more effects
        are rendered. Equal to :py:attr:`bbox` when no effect reaches outside it.
        """
        return self._effects_bbox()

    def _effects_bbox(self) -> tuple[int, int, int, int]:
        from psd_tools.composite.reach import paint_bbox  # noqa: PLC0415

        return paint_bbox(self, {})

    def _composite_viewport(
        self, viewport: tuple[int, int, int, int] | None, include_effects: bool
    ) -> tuple[int, int, int, int] | None:
        if not include_effects:
            return viewport
        if viewport is not None:
            raise ValueError("Pass either viewport or include_effects, not both.")
        bbox = self.effects_bbox
        return bbox if bbox[0] < bbox[2] and bbox[1] < bbox[3] else None

    def has_pixels(self) -> bool:
        """
        Whether the layer has associated pixels.

        When True, the `topil` method returns :py:class:`PIL.Image.Image`.

        :return: `bool`
        """
        return any(
            ci.id >= 0 and cd.data and len(cd.data) > 0
            for ci, cd in zip(self.low_level.channel_info, self._channels, strict=False)
        )

    def has_mask(self) -> bool:
        """
        Return True if the layer has a mask.

        :return: `bool`
        """
        return self.low_level.mask_data is not None

    @property
    def mask(self) -> Mask | None:
        """
        Returns mask associated with this layer.

        :return: :py:class:`~psd_tools.api.mask.Mask` or `None`
        """
        if not hasattr(self, "_mask"):
            self._mask = Mask(self) if self.has_mask() else None
        return self._mask

    def _make_mask_channel_data(
        self,
        image: Image.Image,
        compression: Compression,
    ) -> tuple[ChannelData, int, int]:
        """Return ``(channel_data, width, height)`` for a mask image.

        If the image has an alpha channel the alpha channel is used as the
        mask data; otherwise the image is converted to grayscale (``L`` mode).

        A mask is stored at the **document's** depth, as every other channel
        is, and :py:func:`~psd_tools.api.numpy_io.get_layer_data` reads a mask
        channel at ``layer._psd.depth`` like any other. Writing one at a fixed
        8 bits would give a 16-bit document half the rows it asked for (#867).
        """
        pil_io.check_sample_range(image)
        if image.mode == "LAB":
            image = image.getchannel("L")  # "A" here is a*, not alpha
        if "A" in image.getbands():
            mask_pixels = image.getchannel("A")
        else:
            mask_pixels = pil_io.narrow_16bit(image).convert("L")

        width, height = mask_pixels.size
        depth = cast(Literal[1, 8, 16, 32], self._psd.low_level.header.depth)
        return self._mask_channel_data(
            pil_io.encode_channel(mask_pixels, depth), width, height, compression
        )

    def _make_mask_channel_data_from_array(
        self,
        array: np.ndarray,
        compression: Compression,
    ) -> tuple[ChannelData, int, int]:
        """Return ``(channel_data, width, height)`` for a mask array.

        The array is ``(height, width)`` or ``(height, width, 1)``.
        """
        values = numpy_io._unit_values(array)
        if values.shape[2] != 1:
            raise ValueError(
                f"Expected a single-channel mask, got {values.shape[2]} channels"
            )
        height, width = values.shape[:2]
        depth = cast(Literal[1, 8, 16, 32], self._psd.low_level.header.depth)
        return self._mask_channel_data(
            numpy_io._encode_array(values[:, :, 0], depth, width),
            width,
            height,
            compression,
        )

    def _mask_channel_data(
        self,
        plane: bytes,
        width: int,
        height: int,
        compression: Compression,
    ) -> tuple[ChannelData, int, int]:
        header = self._psd.low_level.header
        depth = cast(Literal[1, 8, 16, 32], header.depth)
        channel_data = ChannelData(_compression_for(compression, depth))
        channel_data.set_data(plane, width, height, depth, header.version)
        return channel_data, width, height

    def create_mask(
        self,
        image: Image.Image,
        top: int | None = None,
        left: int | None = None,
        compression: Compression = Compression.RLE,
    ) -> Mask:
        """
        Create a pixel mask on this layer from a PIL Image.

        If the image has an alpha channel (e.g. RGBA, LA), the alpha channel
        is used as the mask data. Otherwise the image is converted to
        grayscale (``L`` mode). White (255) means fully unmasked, black (0)
        means fully masked.

        On a group other than an artboard, the default offset is the top left of its
        visible, non-clipping layers. If it has none, its ``bbox`` is empty and the mask is
        placed at ``(0, 0)``; pass ``top`` and ``left`` to place it elsewhere.

        :param image: Source :py:class:`~PIL.Image.Image` for the mask.
        :param top: Top offset of the mask. Defaults to the layer's top.
        :param left: Left offset of the mask. Defaults to the layer's left.
        :param compression: Compression algorithm for the mask data.
        :return: The new :py:class:`~psd_tools.api.mask.Mask`.
        :raises ValueError: If the layer already has a mask, or the image is in
            mode ``"I"`` or ``"F"``.
        """
        self._check_no_mask()
        channel_data, width, height = self._make_mask_channel_data(image, compression)
        return self._add_mask(channel_data, width, height, top, left)

    def create_mask_from_array(
        self,
        array: np.ndarray,
        top: int | None = None,
        left: int | None = None,
        compression: Compression = Compression.RLE,
    ) -> Mask:
        """
        Create a pixel mask on this layer from an array, at the document's depth.

        Unlike :py:meth:`create_mask`, a 16- or 32-bit document keeps more than
        8 bits. White (1.0) means fully unmasked, black (0.0) means fully masked.

        On a group other than an artboard, the default offset is the top left of its
        visible, non-clipping layers. If it has none, its ``bbox`` is empty and the mask is
        placed at ``(0, 0)``; pass ``top`` and ``left`` to place it elsewhere.

        :param array: ``(height, width)`` or ``(height, width, 1)`` array;
            ``float32`` in [0, 1], ``uint8`` or ``uint16``.
        :param top: Top offset of the mask. Defaults to the layer's top.
        :param left: Left offset of the mask. Defaults to the layer's left.
        :param compression: Compression algorithm for the mask data.
        :return: The new :py:class:`~psd_tools.api.mask.Mask`.
        :raises TypeError: If the array is not a float, ``uint8`` or ``uint16`` ``numpy.ndarray``.
        :raises ValueError: If the layer already has a mask, or the array is
            empty, non-finite, or not a single channel.
        """
        self._check_no_mask()
        channel_data, width, height = self._make_mask_channel_data_from_array(
            array, compression
        )
        return self._add_mask(channel_data, width, height, top, left)

    def _check_no_mask(self) -> None:
        if self.has_mask():
            raise ValueError("Layer already has a mask. Remove it first.")

    @_mutates(on_change=False)
    def _add_mask(
        self,
        channel_data: ChannelData,
        width: int,
        height: int,
        top: int | None,
        left: int | None,
    ) -> Mask:
        if top is None:
            top = self.top
        if left is None:
            left = self.left
        top = _checked_coordinate("top", top, height)
        left = _checked_coordinate("left", left, width)

        mask_data = MaskData(
            top=top,
            left=left,
            bottom=top + height,
            right=left + width,
            background_color=0,
            flags=MaskFlags(),
        )

        channel_info = ChannelInfo(
            id=ChannelID.USER_LAYER_MASK,
            length=channel_data._length,
        )

        self.low_level.mask_data = mask_data
        self.low_level.channel_info.append(channel_info)
        self._channels.append(channel_data)

        if hasattr(self, "_mask"):
            del self._mask
        return self.mask  # type: ignore[return-value]

    @_mutates(on_change=False)
    def remove_mask(self) -> None:
        """
        Remove the pixel mask from this layer.

        A stored real mask (the combined user and vector mask) is removed too.
        The vector mask is kept.

        :raises ValueError: If the layer does not have a mask.
        """
        if not self.has_mask():
            raise ValueError("Layer does not have a mask.")

        for i, ci in enumerate(self.low_level.channel_info):
            if ci.id == ChannelID.USER_LAYER_MASK:
                self.low_level.channel_info.pop(i)
                self._channels.pop(i)
                break
        self._drop_real_mask_channel()

        self.low_level.mask_data = None

        if hasattr(self, "_mask"):
            del self._mask

    def update_mask(
        self,
        image: Image.Image,
        top: int | None = None,
        left: int | None = None,
        compression: Compression = Compression.RLE,
    ) -> Mask:
        """
        Update the pixel mask of this layer with a new image.

        If the image has an alpha channel (e.g. RGBA, LA), the alpha channel
        is used as the mask data. Otherwise the image is converted to
        grayscale (``L`` mode). White (255) means fully unmasked, black (0)
        means fully masked. A stored real mask (the combined user and vector
        mask) is dropped, so the new mask is the one that applies.

        :param image: New source :py:class:`~PIL.Image.Image` for the mask.
        :param top: New top offset of the mask. Defaults to current mask top.
        :param left: New left offset of the mask. Defaults to current mask left.
        :param compression: Compression algorithm for the mask data.
        :return: The updated :py:class:`~psd_tools.api.mask.Mask`.
        :raises ValueError: If the layer does not have a mask, or the image is in
            mode ``"I"`` or ``"F"``.
        """
        self._check_has_mask()
        channel_data, width, height = self._make_mask_channel_data(image, compression)
        return self._replace_mask(channel_data, width, height, top, left)

    def update_mask_from_array(
        self,
        array: np.ndarray,
        top: int | None = None,
        left: int | None = None,
        compression: Compression = Compression.RLE,
    ) -> Mask:
        """
        Update the pixel mask of this layer from an array, at the document's depth.

        See :py:meth:`create_mask_from_array` for the accepted arrays. A stored
        real mask is dropped, as in :py:meth:`update_mask`.

        :param array: New mask array.
        :param top: New top offset of the mask. Defaults to current mask top.
        :param left: New left offset of the mask. Defaults to current mask left.
        :param compression: Compression algorithm for the mask data.
        :return: The updated :py:class:`~psd_tools.api.mask.Mask`.
        :raises TypeError: If the array is not a float, ``uint8`` or ``uint16`` ``numpy.ndarray``.
        :raises ValueError: If the layer does not have a mask, or the array is
            empty, non-finite, or not a single channel.
        """
        self._check_has_mask()
        channel_data, width, height = self._make_mask_channel_data_from_array(
            array, compression
        )
        return self._replace_mask(channel_data, width, height, top, left)

    def _check_has_mask(self) -> None:
        if not self.has_mask():
            raise ValueError("Layer does not have a mask. Use create_mask() first.")

    @_mutates(on_change=False)
    def _replace_mask(
        self,
        channel_data: ChannelData,
        width: int,
        height: int,
        top: int | None,
        left: int | None,
    ) -> Mask:
        mask_data = cast(MaskData, self.low_level.mask_data)
        # Checked before any field is written, so a rejected coordinate
        # leaves the existing mask untouched.
        new_top = _checked_coordinate(
            "top", top if top is not None else mask_data.top, height
        )
        new_left = _checked_coordinate(
            "left", left if left is not None else mask_data.left, width
        )
        mask_data.top = new_top
        mask_data.left = new_left
        mask_data.bottom = new_top + height
        mask_data.right = new_left + width

        for i, ci in enumerate(self.low_level.channel_info):
            if ci.id == ChannelID.USER_LAYER_MASK:
                self._channels[i] = channel_data
                self.low_level.channel_info[i].length = channel_data._length
                break

        self._drop_real_mask(mask_data)

        if hasattr(self, "_mask"):
            del self._mask
        return self.mask  # type: ignore[return-value]

    def _drop_real_mask_channel(self) -> None:
        for i, ci in enumerate(self.low_level.channel_info):
            if ci.id == ChannelID.REAL_USER_LAYER_MASK:
                self.low_level.channel_info.pop(i)
                self._channels.pop(i)
                break

    def _drop_real_mask(self, mask_data: MaskData) -> None:
        self._drop_real_mask_channel()
        mask_data.real_flags = None
        mask_data.real_background_color = None
        mask_data.real_top = None
        mask_data.real_left = None
        mask_data.real_bottom = None
        mask_data.real_right = None

    def has_vector_mask(self) -> bool:
        """
        Return True if the layer has a vector mask.

        :return: `bool`
        """
        return any(
            self.tagged_blocks.get_data(key) is not None
            for key in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2)
        )

    @property
    def vector_mask(self) -> VectorMask | None:
        """
        Returns vector mask associated with this layer.

        :return: :py:class:`~psd_tools.api.shape.VectorMask` or `None`
        """
        if not hasattr(self, "_vector_mask"):
            self._vector_mask = None
            blocks = self.tagged_blocks
            for key in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2):
                data = blocks.get_data(key)
                if data is not None:
                    self._vector_mask = VectorMask(data, self._psd)
                    break
        return self._vector_mask

    def has_origination(self) -> bool:
        """
        Return True if the layer has live shape properties.

        :return: `bool`
        """
        return bool(self.origination)

    @property
    def origination(self) -> list[Origination]:
        """
        Property for a list of live shapes or a line.

        Some of the vector masks have associated live shape properties, that
        are Photoshop feature to handle primitive shapes such as a rectangle,
        an ellipse, or a line. Vector masks without live shape properties are
        plain path objects.

        See :py:mod:`psd_tools.api.shape`.

        :return: List of :py:class:`~psd_tools.api.shape.Invalidated`,
            :py:class:`~psd_tools.api.shape.Rectangle`,
            :py:class:`~psd_tools.api.shape.RoundedRectangle`,
            :py:class:`~psd_tools.api.shape.Ellipse`, or
            :py:class:`~psd_tools.api.shape.Line`.
        """
        if not hasattr(self, "_origination"):
            data = self.tagged_blocks.get_data(Tag.VECTOR_ORIGINATION_DATA, {})
            self._origination: list[Origination] = [
                Origination.create(x)
                for x in data.get(b"keyDescriptorList", [])
                if not data.get(b"keyShapeInvalidated")
            ]
        return self._origination

    def has_stroke(self) -> bool:
        """Return True if the shape has a stroke."""
        return Tag.VECTOR_STROKE_DATA in self.tagged_blocks

    @property
    def stroke(self) -> Stroke | None:
        """Property for strokes."""
        if not hasattr(self, "_stroke"):
            self._stroke = None
            stroke = self.tagged_blocks.get_data(Tag.VECTOR_STROKE_DATA)
            if stroke:
                self._stroke = Stroke(stroke)
        return self._stroke

    @_mutates(visual=False, on_change=False)
    def lock(self, lock_flags: int = ProtectedFlags.COMPLETE) -> None:
        """
        Locks a layer according to the combination of flags.

        :param lock_flags: An integer representing the locking state

        Example using the constants of ProtectedFlags and bitwise or operation
        to lock both pixels and positions::

            layer.lock(ProtectedFlags.COMPOSITE | ProtectedFlags.POSITION)
        """
        locks = self.locks

        if locks is None:
            self.tagged_blocks.set_data(Tag.PROTECTED_SETTING, int(lock_flags))
        else:
            locks.lock(lock_flags)

    def unlock(self) -> None:
        """Clear every lock of the layer."""
        self.lock(0)

    @property
    def locks(self) -> ProtectedSetting | None:
        """Lock settings of the layer, or `None` if the layer has none."""
        protected_settings_block = self.tagged_blocks.get(Tag.PROTECTED_SETTING)

        if protected_settings_block is not None:
            return protected_settings_block.data

        return None

    def _apply_reencoded(self, converted: tuple[LayerRecord, ChannelDataList]) -> None:
        """Store the result of :py:meth:`_reencode`; it cannot fail."""
        record, self._channels = converted
        # The record object stays, so wrappers cached on it stay bound.
        self.low_level.channel_info = record.channel_info

    def _reencode(
        self, parent: "GroupMixin"
    ) -> tuple[LayerRecord, ChannelDataList] | None:
        """Return the layer's record and channels as *parent*'s document stores them.

        A move that changes the destination's colour mode, depth or file
        version leaves channels it cannot read. See :py:func:`_reencoded`.
        A colour mode change renders the layer through PIL for the colour
        channels. ``None`` when nothing changes. The layer is not modified, so
        a move can run this for every layer before it touches either tree.
        """
        source = self._psd.low_level.header
        dest = parent._psd.low_level.header
        color = None
        if self._needs_render(parent, source, dest):
            mode = parent._psd.pil_mode.rstrip("A")
            if self.has_pixels() and not self.is_group():
                image = self.topil()
                if not isinstance(image, Image.Image):
                    raise ValueError("Failed to render the image for mode conversion.")
                color = image.convert(mode)
            else:
                color = Image.new(mode, (0, 0))
            if color.mode == "CMYK":
                color = ImageChops.invert(color)
        if color is None and (source.depth, source.version) == (
            dest.depth,
            dest.version,
        ):
            return None
        return _reencoded(self.low_level, self._channels, source, dest, color)

    def _needs_render(
        self, parent: "GroupMixin", source: FileHeader, dest: FileHeader
    ) -> bool:
        """Whether a move must re-render through PIL rather than repack in place.

        The colour mode decides it, and so does narrowing a 32-bit layer, where
        only the render tone-maps the stored linear values the way Photoshop's
        mode change does. ``pil_mode`` also carries the document's merged-image
        alpha, which says nothing about how a layer's channels are packed, so
        it is not compared.
        """
        if source.color_mode != dest.color_mode:
            return True
        return source.depth == 32 and dest.depth != 32

    def topil(
        self, channel: int | None = None, apply_icc: bool = True
    ) -> Image.Image | None:
        """
        Get PIL Image of the layer.

        :param channel: Which channel to return; e.g., 0 for 'R' channel in RGB
            image. See :py:class:`~psd_tools.constants.ChannelID`. When `None`,
            the method returns all the channels supported by PIL modes.
        :param apply_icc: Whether to apply ICC profile conversion to sRGB.
        :return: :py:class:`PIL.Image.Image`, or `None` if the layer has no pixels.

        Example::

            from psd_tools.constants import ChannelID

            image = layer.topil()
            red = layer.topil(ChannelID.CHANNEL_0)
            alpha = layer.topil(ChannelID.TRANSPARENCY_MASK)

        .. note:: Not all of the PSD image modes are supported in
            :py:class:`PIL.Image.Image`. For example, 'CMYK' mode cannot include
            alpha channel in PIL. In this case, topil drops alpha channel.

        .. note:: PIL has no 16- or 32-bit RGB, CMYK or LAB mode, so a deep
            layer comes back with 8 bits per channel. Use
            :py:meth:`numpy` for the stored precision.
        """
        return pil_io.convert_layer_to_pil(self, channel, apply_icc)

    def toarray(
        self, channel: str | None = None, real_mask: bool = True
    ) -> np.ndarray | None:
        """
        Get NumPy array of the layer.

        The inverse of :py:meth:`~psd_tools.api.layers.PixelLayer.fromarray`;
        :py:meth:`numpy` is an alias.

        :param channel: Which channel to return, can be 'color',
            'shape', 'alpha', or 'mask'. Default is 'color+alpha'.
        :param real_mask: Whether to use the real mask.
        :return: :py:class:`numpy.ndarray` or None if there is no pixel.
        """
        return numpy_io.get_array(self, channel, real_mask=real_mask)

    numpy = toarray

    def composite(
        self,
        viewport: tuple[int, int, int, int] | None = None,
        force: bool = False,
        color: float | Sequence[float] | np.ndarray = 1.0,
        alpha: float | np.ndarray = 0.0,
        layer_filter: Callable | None = None,
        apply_icc: bool = True,
        include_effects: bool = False,
    ) -> Image.Image | None:
        """
        Composite layer and masks (mask, vector mask, and clipping layers).

        :param viewport: Viewport bounding box specified by (x1, y1, x2, y2)
            tuple. Default is the layer's bbox.
        :param force: Boolean flag to force vector drawing.
        :param color: Backdrop color, as a scalar, a per-channel sequence, or a
            full ``(height, width, channels)`` array.
            The color value should be in [0.0, 1.0]. For example, (1., 0., 0.)
            specifies red in RGB color mode.
        :param alpha: Backdrop alpha in [0.0, 1.0].
        :param layer_filter: Callable that takes a layer as argument and
            returns whether if the layer is composited. Default is
            :py:meth:`~psd_tools.api.layers.Layer.is_visible`.
        :param include_effects: Use :py:attr:`effects_bbox` as the viewport, so
            effects that paint outside the layer are kept. Default is False,
            which keeps the output the size of :py:attr:`bbox`. Cannot be
            combined with ``viewport``.
        :return: :py:class:`PIL.Image.Image` or `None`.
        """
        from psd_tools.composite import composite_pil  # noqa: PLC0415

        viewport = self._composite_viewport(viewport, include_effects)
        if self._psd._layer_pixels_stale():
            force = True

        return composite_pil(
            self, color, alpha, viewport, layer_filter, force, apply_icc=apply_icc
        )

    def has_clip_layers(self, visible: bool = False) -> bool:
        """
        Return True if the layer has associated clipping.

        :param visible: If True, check for visible clipping layers.
        :return: `bool`
        """
        if visible:
            return any(layer.is_visible() for layer in self.clip_layers)
        return len(self.clip_layers) > 0

    @property
    def clip_layers(self) -> list[Self]:
        """
        Clip layers associated with this layer.

        :return: list of layers
        """
        if self.clipping:
            return []
        return self._clipped_above()

    def _clipped_above(self) -> list[Self]:
        """Return the run of clipping siblings directly above this layer."""
        # A detached layer has no siblings, so nothing clips to it.
        parent: GroupMixin | None = self.parent  # type: ignore
        if parent is None:
            return []
        index = parent.index(self)

        # TODO: Cache the result and invalidate when needed.
        _clip_layers = []
        for layer in parent[index + 1 :]:  # type: ignore
            if layer.clipping:
                if (
                    layer.is_group()
                    and layer._psd.compatibility_mode == CompatibilityMode.PHOTOSHOP
                ):
                    # In Photoshop, clipping groups are not supported.
                    break
                _clip_layers.append(layer)
            else:
                break

        return _clip_layers

    @property
    def clipping(self) -> bool:
        """
        Clipping flag for this layer. Writable.

        :return: `bool`
        """
        return self.low_level.clipping == Clipping.NON_BASE

    @clipping.setter
    @_mutates(bbox="up")
    def clipping(self, value: bool) -> None:
        self.low_level.clipping = Clipping.NON_BASE if value else Clipping.BASE

    def has_effects(self, enabled: bool = True, name: str | None = None) -> bool:
        """
        Return True if the layer has effects.

        ``has_effects()`` asks "does this layer draw any effect?": the master
        switch on and an entry enabled under it. ``has_effects(enabled=False)``
        asks "does the fx list show anything?", the same as
        ``len(layer.effects) > 0``.

        Neither tests for an effects tagged block, which Photoshop leaves behind
        after the last effect is removed; ask
        :py:attr:`~psd_tools.api.layers.Layer.tagged_blocks` for that (#318, #830).

        :param enabled: If True, check for enabled effects.
        :param name: If given, check for specific effect type.
        :return: `bool`
        """
        effects = self.effects
        if name is not None:
            kind = _kind_by_name().get(name.lower())
            return kind is not None and bool(effects.of_type(kind, active=enabled))
        if enabled:
            return effects.enabled and any(effect.enabled for effect in effects)
        return len(effects) > 0

    @property
    def effects(self) -> Effects:
        """
        Layer effects.

        A live view: the proxy re-reads the layer's effects block on every
        access, so an edit made underneath shows through without it having to
        be discarded first. It holds no state worth memoising -- building one
        costs a fraction of listing the effects once.

        :return: :py:class:`~psd_tools.api.effects.Effects`
        """
        return Effects(self)

    @property
    def tagged_blocks(self) -> TaggedBlocks:
        """
        Layer tagged blocks that is a dict-like container of settings.

        See :py:class:`psd_tools.constants.Tag` for available
        keys.

        :return: :py:class:`~psd_tools.psd.tagged_blocks.TaggedBlocks`.

        Example::

            from psd_tools.constants import Tag
            metadata = layer.tagged_blocks.get_data(Tag.METADATA_SETTING)
        """
        return self.low_level.tagged_blocks

    @property
    def fill_opacity(self) -> int:
        """
        Fill opacity of this layer in [0, 255] range. Writable.

        :return: int
        """
        return self.tagged_blocks.get_data(Tag.BLEND_FILL_OPACITY, 255)

    @fill_opacity.setter
    @_mutates()
    def fill_opacity(self, value: int) -> None:
        if value < 0 or value > 255:
            raise ValueError("Fill opacity must be between 0 and 255.")
        self.tagged_blocks.set_data(Tag.BLEND_FILL_OPACITY, int(value))

    @property
    def reference_point(self) -> tuple[float, float]:
        """
        Reference point of this layer as (x, y) tuple in the canvas coordinates. Writable.

        Reference point is used for transformations such as rotation and scaling.

        :return: (x, y) tuple
        """
        return tuple(self.tagged_blocks.get_data(Tag.REFERENCE_POINT, (0.0, 0.0)))

    @reference_point.setter
    @_mutates()
    def reference_point(self, value: Sequence[float]) -> None:
        if len(value) != 2:
            raise ValueError("Reference point must be a sequence of two floats.")
        self.tagged_blocks.set_data(
            Tag.REFERENCE_POINT, [float(value[0]), float(value[1])]
        )

    @property
    def sheet_color(self) -> SheetColorType:
        """
        Color label of this layer in the Photoshop layers panel. Writable.

        :return: :py:class:`~psd_tools.constants.SheetColorType`
        """
        return self.tagged_blocks.get_data(
            Tag.SHEET_COLOR_SETTING, SheetColorType.NO_COLOR
        )

    @sheet_color.setter
    @_mutates()
    def sheet_color(self, value: SheetColorType) -> None:
        self.tagged_blocks.set_data(Tag.SHEET_COLOR_SETTING, SheetColorType(value))

    def _annotate(self, describe: Callable[[], str]) -> str:
        """One optional part of :py:meth:`__repr__`, dropped if it will not read.

        ``except Exception``, and not the narrow tuple
        :py:mod:`psd_tools.composite.composite` guards its descriptor reads
        with: that one is narrow because its caller goes on to *draw*, so an
        exception outside the set is a bug worth surfacing rather than wrong
        pixels worth hiding. A repr draws nothing, and nothing that calls one
        -- ``print()``, pdb, a logging handler, pytest -- asked what this
        reads. Sharing that tuple would also mean reaching into the rendering
        subpackage from a repr (#828).
        """
        try:
            return describe()
        except Exception as error:
            logger.debug(
                "%s() raised for a %s: %s",
                describe.__name__,
                type(self).__name__,
                error,
            )
            return ""

    def _repr_size(self) -> str:
        has_size = self.width > 0 and self.height > 0
        return " size=%dx%d" % (self.width, self.height) if has_size else ""

    def _repr_effects(self) -> str:
        return " effects" if self.has_effects() else ""

    def __repr__(self) -> str:
        # ``size`` and ``effects`` go through ``_annotate()`` because they are
        # the two parts that read beyond the record's own fields: ``bbox`` is
        # overridden to walk a group's children, to read an artboard's tagged
        # block -- which raises outright when it is absent -- to read a
        # shape's origination, and on a ``FillLayer`` to raise without a
        # document; ``has_effects()`` parses the effects descriptor. ``name``,
        # ``visible``, ``clipping`` and ``has_mask()`` read already-parsed
        # record fields, so guarding them would guard nothing --
        # ``Group.clipping`` being the one that reads further, for the
        # document's compatibility mode, which is set before a group exists.
        return "{}({!r}{}{}{}{}{})".format(
            self.__class__.__name__,
            self.name,
            self._annotate(self._repr_size),
            " invisible" if not self.visible else "",
            " clip" if self.clipping else "",
            " mask" if self.has_mask() else "",
            self._annotate(self._repr_effects),
        )

    # Structure operations
    def _is_attached(self) -> bool:
        """Whether the parent chain reaches this layer's document."""
        node: Any = self
        while node.parent is not None:
            node = node.parent
        return node is self._psd

    def _require_attached(self) -> None:
        if not self._is_attached():
            raise ValueError(f"Layer {self} is not attached to a document")

    def duplicate(
        self,
        parent: "GroupMixin | None" = None,
        *,
        index: int | None = None,
        name: str | None = None,
        offset: tuple[int, int] | None = None,
    ) -> Self:
        """
        Deep-copy this layer, including a group's descendants, in its document.

        The copy retains its layer type, channels, masks and layer metadata,
        with fresh layer IDs. Document resources such as smart-object contents
        remain shared. No cached API wrappers are copied. An artboard's copy is
        placed to the right of the source, as Photoshop does, and the document
        canvas is not resized to hold it.

        :param parent: Destination group or document. Defaults to this layer's
            parent. A detached layer requires an explicit destination.
        :param index: The copy's final position in the destination, counting
            from the bottom; negative counts from the top, so ``-1`` is the top.
            Defaults to immediately above the source in the same parent, or
            the top of another container. A copy placed directly above its
            source releases the clipped layers above the source.
        :param name: Optional name for the copy's root layer.
        :param offset: ``(dx, dy)`` pixels to move the copy by, with a group's
            descendants, masks, vector paths and smart-object transforms moving
            along. Defaults to a gap of 100 pixels to the right of the source for
            an artboard, and no movement for any other layer; pass ``(0, 0)`` to
            keep an artboard on the source's rectangle. A clipboard path record
            and legacy type data cannot be moved; they stay put with a warning.
        :raises TypeError: If the destination, index, name or offset has an
            invalid type.
        :raises ValueError: If no destination is available, the destination is
            in another document, an artboard is not going to the document root,
            the name exceeds 255 characters, the offset exceeds 2**30 pixels, or it
            moves a vector path beyond what the file format can store.
        :raises IndexError: If ``index`` is out of range.
        :return: The inserted copy; the source remains in place.
        """
        if parent is None:
            parent = cast("GroupMixin | None", self.parent)
        if parent is None:
            raise ValueError("A detached layer requires a destination parent")
        if not isinstance(parent, GroupMixin):
            raise TypeError("Parent must be a group or PSDImage")
        if parent._psd is not self._psd:
            raise ValueError("Cannot duplicate a layer into another document")
        if parent is not self._psd and not cast(Layer, parent)._is_attached():
            raise ValueError("Cannot duplicate a layer into a removed group")
        self._check_parent(parent)
        if index is None:
            index = (
                parent.index(self) + 1
                if parent is self.parent and self in parent
                else len(parent)
            )
        else:
            index = _insertion_index(parent, index)
        if name is not None:
            if not isinstance(name, str):
                raise TypeError("Layer name must be a string")
            if len(name) >= 256:
                raise ValueError("Layer name too long (max 255 characters)")
        if offset is None:
            offset = self._default_duplicate_offset()
        else:
            if (
                not isinstance(offset, (tuple, list))
                or len(offset) != 2
                or not all(
                    isinstance(v, Integral) and not isinstance(v, bool) for v in offset
                )
            ):
                raise TypeError("offset must be a (dx, dy) pair of integers")
            offset = (int(offset[0]), int(offset[1]))
            if any(abs(v) > _MAX_OFFSET for v in offset):
                raise ValueError(f"offset must be within +-{_MAX_OFFSET} pixels")

        # Reconstruct from records so lazy wrappers bind to the copy, without
        # following parent or document references through deepcopy().
        duplicate = self._duplicate(parent)
        duplicate._translate(offset[0], offset[1])
        sources: list[LayerProtocol] = [*self._psd.descendants(), self]
        sources.extend(self._descendant_layers())
        copies: list[Layer] = [duplicate, *duplicate._descendant_layers()]
        seed_resource = _issue_layer_ids(self._psd, sources, copies)
        if name is not None:
            duplicate.name = name
        clip_layers = (
            self._clipped_above()
            if parent is self.parent and index == parent.index(self) + 1
            else []
        )
        parent.insert(index, duplicate)
        self._psd.image_resources[Resource.IDS_SEED_NUMBER] = seed_resource
        for layer in clip_layers:
            layer.clipping = False
        return duplicate

    def copy_to(self, group: "GroupMixin", index: int | None = None) -> Self:
        """
        Copy the layer into ``group``, a group or document of any document.

        The copy is deep, including a group's descendants, and has fresh layer
        IDs. The source and its document are left as they were. Channels are
        converted to the destination's colour mode, depth and file version;
        narrowing a 32-bit layer tone-maps as Photoshop does. The patterns and
        linked smart objects it uses are copied into the destination document,
        patterns unconverted to its colour mode. Clipping is positional: the
        layers clipped to this one are not copied, and a copy keeps its own
        clipping flag.

        :param group: The destination :py:class:`~psd_tools.api.layers.Group` or
            document.
        :param index: The copy's position in ``group`` afterwards, counting
            from the bottom; negative counts from the top, so ``-1`` is the top.
            Default is the top.
        :raises TypeError: If ``group`` is not a group or document, or
            ``index`` is not an integer.
        :raises ValueError: If ``group`` is a removed group or in a Bitmap,
            Indexed or Multichannel document, which cannot hold layers; an
            :py:class:`~psd_tools.api.layers.Artboard` is not going to the
            document root; the layer cannot be converted to the
            destination's colour mode; or a vector path is too far outside the
            destination's canvas to be stored.
        :raises IndexError: If ``index`` is out of range.
        :return: The inserted copy.
        """
        if not isinstance(group, GroupMixin):
            raise TypeError("Destination must be a group or PSDImage")
        if group._psd is self._psd:
            return self.duplicate(group, index=len(group) if index is None else index)
        _check_holds_layers(group._psd)
        if group is not group._psd and not cast(Layer, group)._is_attached():
            raise ValueError("Cannot copy a layer into a removed group")
        self._check_parent(group)
        position = len(group) if index is None else _insertion_index(group, index)

        # Converted from the source, which still names its own document, before
        # the destination changes.
        copy_ = self._duplicate(group)
        sources: list[Layer] = [self, *self._descendant_layers()]
        copies: list[Layer] = [copy_, *copy_._descendant_layers()]
        for source, target in zip(sources, copies, strict=False):
            if (converted := source._reencode(group)) is not None:
                target._apply_reencoded(converted)
            target._rescale_vectors(self._psd.size, group._psd.size)
        seed_resource = _issue_layer_ids(group._psd, group._psd.descendants(), copies)
        transfer = ResourceTransfer(group._psd)
        for node in copies:
            transfer.add(self._psd, _layer_records(node))
        group.insert(position, copy_)
        group._psd.image_resources[Resource.IDS_SEED_NUMBER] = seed_resource
        return copy_

    def _duplicate(self, parent: "GroupMixin") -> Self:
        """Build a detached copy of this subtree from its low-level records."""
        duplicate = type(self)(
            parent, deepcopy(self.low_level), deepcopy(self._channels)
        )
        instance_id = str(uuid.uuid4())
        for key in (Tag.SMART_OBJECT_LAYER_DATA1, Tag.SMART_OBJECT_LAYER_DATA2):
            config = duplicate.tagged_blocks.get_data(key)
            if isinstance(config, SmartObjectLayerData):
                config.data[b"placed"] = String(instance_id)
        return duplicate

    def _translate(self, dx: int, dy: int, stacklevel: int = 4) -> None:
        """Move this layer's stored geometry by ``(dx, dy)`` pixels.

        ``stacklevel`` attributes warnings to the caller of ``duplicate()``; each
        override adds one when it delegates.
        """
        if not (dx or dy):
            return
        record = self.low_level
        if record.left or record.top or record.right or record.bottom:
            _checked_coordinate("left", record.left + dx, record.right - record.left)
            _checked_coordinate("top", record.top + dy, record.bottom - record.top)
        self._translate_data(dx, dy, stacklevel=stacklevel)
        if record.left or record.top or record.right or record.bottom:
            self._shift_record(dx, dy)
        self._invalidate_bbox()

    def _move_by(self, dx: int, dy: int) -> None:
        """Move the layer record and its stored geometry; backs the position setters."""
        if not (dx or dy):
            return
        width, height = self.width, self.height
        self._translate_data(dx, dy, stacklevel=5)
        record = self.low_level
        if dx:
            record.left += dx
            record.right = record.left + width
        if dy:
            record.top += dy
            record.bottom = record.top + height

    def _shift_record(self, dx: int, dy: int) -> None:
        record = self.low_level
        record.left += dx
        record.right += dx
        record.top += dy
        record.bottom += dy

    def _vector_knots(self) -> Iterator[Knot]:
        """Yield each knot of the vector mask once."""
        seen: set[int] = set()
        for key in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2):
            setting = self.tagged_blocks.get_data(key)
            if setting is None or setting.path is None:
                continue
            for subpath in setting.path:
                if not isinstance(subpath, Subpath):
                    continue
                for knot in subpath:
                    if id(knot) not in seen:
                        seen.add(id(knot))
                        yield knot

    def _rescale_vectors(self, source: tuple[int, int], dest: tuple[int, int]) -> None:
        """Keep the vector mask's pixel position when the canvas size changes.

        Knots are stored as fractions of the canvas, unlike every other coordinate.
        """
        if source == dest:
            return
        for key in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2):
            setting = self.tagged_blocks.get_data(key)
            path = setting.path if setting is not None else None
            if any(isinstance(item, ClipboardRecord) for item in path or ()):
                warnings.warn(
                    f"Layer {self.name!r} holds a clipboard path record, "
                    "which is not rescaled to the new canvas",
                    stacklevel=3,  # the caller of copy_to()
                )
                break
        for knot in self._vector_knots():
            for point in ("preceding", "anchor", "leaving"):
                y, x = getattr(knot, point)
                y = _pixel_coordinate(y, source[1]) / dest[1]
                x = _pixel_coordinate(x, source[0]) / dest[0]
                if not (-_MAX_KNOT <= y < _MAX_KNOT and -_MAX_KNOT <= x < _MAX_KNOT):
                    raise ValueError(
                        "a vector path is too far outside the destination's canvas to be stored"
                    )
                setattr(knot, point, (y, x))

    def _plan_vector_shift(
        self, dx: int, dy: int
    ) -> tuple[list[tuple[Knot, str, tuple[float, float]]], set[str]]:
        """Compute every knot's new position without writing, or raise ``ValueError``."""
        plan: list[tuple[Knot, str, tuple[float, float]]] = []
        unmoved: set[str] = set()
        for key in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2):
            setting = self.tagged_blocks.get_data(key)
            path = setting.path if setting is not None else None
            if any(isinstance(item, ClipboardRecord) for item in path or ()):
                unmoved.add("a clipboard path record")
        for knot in self._vector_knots():
            for point in ("preceding", "anchor", "leaving"):
                y, x = getattr(knot, point)
                try:
                    y += dy / self._psd.height
                    x += dx / self._psd.width
                except OverflowError:
                    y = x = _MAX_KNOT
                if not (-_MAX_KNOT <= y < _MAX_KNOT and -_MAX_KNOT <= x < _MAX_KNOT):
                    raise ValueError(
                        "offset moves a vector path outside the range the file can store"
                    )
                plan.append((knot, point, (y, x)))
        return plan, unmoved

    def _translate_data(self, dx: int, dy: int, *, stacklevel: int) -> None:
        """Move everything but the record bounds; raise or warn before writing anything."""
        plan, unmoved = self._plan_vector_shift(dx, dy)
        blocks = self.tagged_blocks
        if Tag.TYPE_TOOL_INFO in blocks:
            unmoved.add("legacy type data")
        if max(abs(dx), abs(dy)) > _MAX_OFFSET:
            raise ValueError(f"offset must be within +-{_MAX_OFFSET} pixels")
        mask = self.low_level.mask_data
        if mask is not None:
            for prefix, flags in (("", mask.flags), ("real_", mask.real_flags)):
                sides = [getattr(mask, prefix + side) for side in _SIDES]
                if any(sides) and not (flags and flags.pos_relative_to_layer):
                    for side, value in zip(_SIDES, sides, strict=True):
                        if value is not None:
                            shift = dx if side in ("left", "right") else dy
                            _checked_coordinate(f"mask {prefix}{side}", value + shift)
        if unmoved:
            warnings.warn(
                f"Layer {self.name!r} holds {' and '.join(sorted(unmoved))}, "
                "which cannot be moved; it stays at its old position",
                stacklevel=stacklevel,
            )
        for knot, point, position in plan:
            setattr(knot, point, position)
        self._translate_mask(dx, dy)
        reference = blocks.get_data(Tag.REFERENCE_POINT)
        if reference is not None:
            reference[0] += dx
            reference[1] += dy
        origination = blocks.get_data(Tag.VECTOR_ORIGINATION_DATA)
        if origination is not None:
            for shape in origination.get(b"keyDescriptorList") or ():
                _translate_origination(shape, dx, dy)
        for key in (Tag.PLACED_LAYER1, Tag.PLACED_LAYER2):
            placed = blocks.get_data(key)
            if placed is not None:
                placed.transform = _shift_quad(placed.transform, dx, dy)
        for key in (Tag.SMART_OBJECT_LAYER_DATA1, Tag.SMART_OBJECT_LAYER_DATA2):
            config = blocks.get_data(key)
            if isinstance(config, SmartObjectLayerData):
                for field in (b"Trnf", b"nonAffineTransform"):
                    quad = config.data.get(field)
                    if quad is not None:
                        for index, number in enumerate(quad):
                            number.value += dy if index % 2 else dx
        text = blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)
        if isinstance(text, TypeToolObjectSetting):
            transform = list(text.transform)
            transform[4] += dx
            transform[5] += dy
            text.transform = tuple(transform)

    def _translate_mask(self, dx: int, dy: int) -> None:
        """Move the stored pixel mask boxes by ``(dx, dy)`` pixels."""
        mask = self.low_level.mask_data
        if mask is None:
            return
        for prefix, flags in (("", mask.flags), ("real_", mask.real_flags)):
            sides = [getattr(mask, prefix + side) for side in _SIDES]
            if any(sides) and not (flags and flags.pos_relative_to_layer):
                for side, value in zip(_SIDES, sides, strict=True):
                    if value is not None:
                        shift = dx if side in ("left", "right") else dy
                        setattr(mask, prefix + side, value + shift)

    def _resolve_placement(self, parent: "GroupMixin", index: int | None) -> int:
        """Validate placing this layer in ``parent`` and return its final index.

        Checks run in a fixed order, before anything is mutated: types, same
        document, reference loops, then the range of ``index``. A layer already
        in ``parent`` is placed among the others, so the range is one shorter.

        :raises ValueError: If ``parent`` is not a group or document of this
            layer's document, the placement would create a loop, or an artboard
            is not going to the document root.
        :raises IndexError: If ``index`` is out of range.
        """
        if not (
            isinstance(parent, Group)
            or (parent is not None and parent is getattr(parent, "_psd", None))
        ):
            raise ValueError(
                f"Expected a Group or document, got {type(parent).__name__}"
            )
        if parent._psd is not self._psd:
            raise ValueError("The layer and the parent are in different documents")
        parent._check_insertion([self])
        self._check_parent(parent)
        final_length = len(parent) + (0 if self in parent else 1)
        if index is None:
            return final_length - 1
        index = operator.index(index)
        if not -final_length <= index < final_length:
            raise IndexError(f"Index {index} out of range for {final_length} layers")
        return index % final_length

    def move_to(self, parent: "GroupMixin", *, index: int | None = None) -> Self:
        """
        Move the layer into ``parent``, a group or document of the same document.

        A layer has one parent, so this moves rather than copies. A layer
        already at the requested position is left alone. Clipping is
        positional: the layers clipped to this one are not carried with it.
        Moving into a removed group removes the layer from the document.

        :param parent: The destination :py:class:`~psd_tools.api.layers.Group` or document.
        :param index: The layer's position in ``parent`` afterwards, counting
            from the bottom; negative counts from the top, so ``-1`` is the top.
            Default is the top.
        :raises ValueError: If ``parent`` is not a group or document of this
            layer's document, the move would create a reference loop, or the
            layer is an :py:class:`~psd_tools.api.layers.Artboard` and
            ``parent`` is not the document.
        :raises TypeError: If ``index`` is not an integer.
        :raises IndexError: If ``index`` is out of range.
        :return: self
        """
        target = self._resolve_placement(parent, index)
        if self.parent is parent and parent.index(self) == target:
            return self
        parent.insert(target, self)
        return self

    def move_up(self, offset: int = 1) -> Self:
        """
        Move the layer up a certain offset within the group the layer is in.

        :param offset: The number of positions to move the layer up (can be negative).
        :raises ValueError: If the layer is not attached to a document
        :raises TypeError: If ``offset`` is not an integer.
        :raises IndexError: If the new index is out of bounds
        :return: self
        """
        offset = operator.index(offset)
        self._require_attached()
        if not isinstance(self.parent, GroupMixin):
            raise TypeError(
                f"Parent must be a GroupMixin, got {type(self.parent).__name__}"
            )

        newindex = self.parent.index(self) + offset
        if newindex < 0:
            raise IndexError("Cannot move layer beyond the bottom of the group")
        elif newindex >= len(self.parent):
            raise IndexError("Cannot move layer beyond the top of the group")
        parent = self.parent
        parent.remove(self)
        parent.insert(newindex, self)
        return self

    def move_down(self, offset: int = 1) -> Self:
        """
        Move the layer down a certain offset within the group the layer is in.

        :param offset: The number of positions to move the layer down (can be negative).
        :raises ValueError: If the layer is not attached to a document
        :raises TypeError: If ``offset`` is not an integer.
        :raises IndexError: If the new index is out of bounds
        :return: self
        """
        return self.move_up(-1 * offset)


ADJUSTMENT_COLOR_MODES = (ColorMode.CMYK, ColorMode.GRAYSCALE, ColorMode.RGB)
_LAYERLESS_MODES = (ColorMode.BITMAP, ColorMode.INDEXED, ColorMode.MULTICHANNEL)


def _check_holds_layers(psd: PSDProtocol) -> None:
    """Raise if *psd* is in a colour mode that takes no new layers."""
    if psd.color_mode in _LAYERLESS_MODES:
        raise ValueError(f"A {psd.color_mode.name} document cannot hold layers")


def _insertion_index(parent: "GroupMixin", index: Any) -> int:
    """Return the final position of a layer added to *parent*, counting from the bottom."""
    index = operator.index(index)
    final_length = len(parent) + 1
    if not -final_length <= index < final_length:
        raise IndexError(f"Index {index} out of range for {final_length} layers")
    return index % final_length


def _issue_layer_ids(
    psd: PSDProtocol, existing: Iterable[LayerProtocol], copies: Iterable[Layer]
) -> ImageResource:
    """Give *copies* layer IDs unused in *psd* and by *existing*.

    Returns the seed resource to store once the copies are in place.

    :raises ValueError: If the 32-bit ID space is exhausted.
    """
    used_ids = {
        layer_id
        for layer in existing
        for record in _layer_records(layer)
        if isinstance(layer_id := record.tagged_blocks.get_data(Tag.LAYER_ID), int)
    }
    seed = psd.image_resources.get_data(Resource.IDS_SEED_NUMBER, 0)
    # The seed resource stores a signed 32-bit integer, but layer IDs are
    # unsigned. Compare the same 32 bits when the high bit is set.
    next_id = max(seed & 0xFFFFFFFF, max(used_ids, default=0)) + 1
    for layer in copies:
        for record in _layer_records(layer):
            if (
                record is not layer.low_level
                and Tag.LAYER_ID not in record.tagged_blocks
            ):
                continue
            if next_id > 0xFFFFFFFF:
                raise ValueError("No unused layer IDs available")
            record.tagged_blocks.set_data(Tag.LAYER_ID, next_id)
            next_id += 1
    seed = next_id - 1
    return ImageResource(
        key=Resource.IDS_SEED_NUMBER,
        data=Integer(seed if seed < 0x80000000 else seed - 0x100000000),  # type: ignore[arg-type]
    )


def _layer_records(layer: LayerProtocol) -> Iterator[LayerRecord]:
    """Yield a layer's record and, for groups, its closing divider record."""
    return cast(Layer, layer)._records()


@runtime_checkable
class GroupMixin(GroupMixinProtocol, Protocol):
    """
    Container behaviour shared by groups and documents.

    :py:class:`Group` and :py:class:`~psd_tools.PSDImage` both
    hold an ordered list of child layers, and this mixin supplies what
    operates on it: iteration and indexing, the mutation methods below, the
    :py:meth:`descendants` walk, and a :py:attr:`bbox` computed from the
    visible, non-clipping children.

    A layer belongs to at most one container, so adding one that already has
    a parent moves it out of that parent rather than copying it; see
    :py:meth:`extend`. The list methods here are a fixed set: ``sort()``,
    ``reverse()``, ``+=``, ``copy()`` and slice assignment or deletion are not
    provided.
    """

    _psd: PSDProtocol
    _bbox: tuple[int, int, int, int] | None = None
    _layers: list[Layer]

    # Note: left, top, right, bottom properties are inherited from Layer
    # and computed via bbox. Groups compute bbox from children, not from low_level.

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) tuple computed from visible, non-clipping children."""
        if self._bbox is None:
            self._bbox = Group.extract_bbox(self)
        return self._bbox

    def _invalidate_bbox(self) -> None:
        """Drop this container's cached bbox, and every cached box above it.

        ``GroupMixin`` precedes :py:class:`Layer` in ``Group``'s MRO, so this
        is what a group invalidates through. It differs from
        :py:meth:`Layer._invalidate_bbox` only in being available on
        :py:class:`~psd_tools.PSDImage`, which caches a box here
        too but is not a ``Layer``; the walk stops there, since the document
        has no parent.
        """
        self._drop_bbox()
        parent = self.parent
        if parent is not None:
            parent._invalidate_bbox()

    def _drop_bbox(self) -> None:
        self._bbox = None

    def _invalidate_subtree_bbox(self) -> None:
        """Drop this container's cached bbox and every cached box *beneath* it.

        For a layer whose ancestors change rather than its contents. Two cached
        boxes read something above their holder:

        - a group's, because :py:meth:`Group.extract_bbox` filters children
          through ``is_visible()``, which walks up the parent chain;
        - a vector-mask-only shape's, because it scales the mask's normalized
          bounds by ``self._psd`` size.

        Reparenting can do both; toggling a group's visibility (#819) only the
        first. An ordinary layer's box is its record's offsets and is kept.
        """
        self._drop_bbox()
        for child in self._layers:
            child._invalidate_moved_bbox()

    def __len__(self) -> int:
        return self._layers.__len__()

    def __iter__(self) -> Iterator[Layer]:
        return self._layers.__iter__()

    def __reversed__(self) -> Iterator[Layer]:
        return self._layers.__reversed__()

    def __contains__(self, item: object) -> bool:
        return item in self._layers

    def __getitem__(self, key: int) -> Layer:
        return self._layers.__getitem__(key)

    def __setitem__(self, key: int, value: Layer) -> None:
        """
        Replace the layer at the specified index with the given layer.

        This operation rewrites the internal references of the layer. If the
        given layer is already in this group, it is moved next to where the
        replaced layer was and the group shrinks by one, following the
        no-duplicates rule of ``extend()``. Its final index is
        one lower than the given one when it came from before the replaced
        layer, because taking it out shifts the rest of the group down.

        :param key: The index of the layer to replace.
        :param value: The layer to put at that index.
        :raises IndexError: If the index is out of range.
        :raises TypeError: If the key is not an index, or the provided object
            is not a Layer instance.
        :raises ValueError: If attempting to add a group to itself, or a layer
            of another document; use :py:meth:`~psd_tools.api.layers.Layer.copy_to`.
        """
        if isinstance(key, slice):
            raise TypeError("Slice assignment is not supported")
        target = self._layers[key]
        if target is value:
            return
        index = key if key >= 0 else key + len(self._layers)
        self._insert(index, value)
        self.remove(target)

    def __delitem__(self, key: int) -> None:
        """
        Remove the layer at the specified index from the group.

        This operation rewrites the internal references of the layer.

        :param key: The index of the layer to remove.
        :raises IndexError: If the index is out of range.
        :raises TypeError: If the key is not an index.
        """
        if isinstance(key, slice):
            raise TypeError("Slice deletion is not supported")
        self.remove(self._layers[key])

    @_mutates(on_change=False)
    def create_pixel_layer(
        self,
        image: Image.Image,
        name: str = "Layer",
        top: int = 0,
        left: int = 0,
        compression: Compression = Compression.RLE,
        opacity: int = 255,
        blend_mode: BlendMode = BlendMode.NORMAL,
    ) -> "PixelLayer":
        """
        Create a new pixel layer at the top of this group or document.

        Example::

            psdimage = PSDImage.new("RGB", (640, 480))
            layer = psdimage.create_pixel_layer(image, name='Layer 1')

        :param name: Name of the new layer.
        :param image: PIL Image object. On a 16- or 32-bit document the layer
            is stored at the document's depth, carrying the image's own 8-bit
            precision; use :py:meth:`create_pixel_layer_from_array` to keep more.
        :param top: Top coordinate of the new layer.
        :param left: Left coordinate of the new layer.
        :param compression: Compression method for the layer image data.
        :param opacity: Opacity of the new layer (0-255).
        :param blend_mode: Blend mode of the new layer, default is ``BlendMode.NORMAL``.
        :return: The created :py:class:`~psd_tools.api.layers.PixelLayer` object.
        :raises ValueError: If the document is in Bitmap, Indexed or
            Multichannel mode, which cannot hold layers, the name is longer
            than 255 characters, or the image is in mode ``"I"`` or ``"F"``.
        """
        # Checked before ``frompil`` appends the layer, so a rejected
        # argument leaves the document unchanged.
        checked_opacity = _checked_opacity(opacity)
        checked_blend_mode = _checked_blend_mode(blend_mode)
        layer = PixelLayer.frompil(
            image, parent=self, name=name, top=top, left=left, compression=compression
        )
        layer.opacity = checked_opacity
        layer.blend_mode = checked_blend_mode
        return layer

    @_mutates(on_change=False)
    def create_pixel_layer_from_array(
        self,
        array: np.ndarray,
        name: str = "Layer",
        top: int = 0,
        left: int = 0,
        compression: Compression = Compression.RLE,
        opacity: int = 255,
        blend_mode: BlendMode = BlendMode.NORMAL,
    ) -> "PixelLayer":
        """
        Create a new pixel layer from an array at the document's full precision.

        Unlike :py:meth:`create_pixel_layer`, a 16- or 32-bit document keeps
        more than 8 bits; see :py:meth:`~psd_tools.api.layers.PixelLayer.fromarray`
        for the accepted arrays.

        Example::

            psdimage = PSDImage.new("RGB", (640, 480), depth=16)
            array = np.random.rand(480, 640, 3).astype(np.float32)
            layer = psdimage.create_pixel_layer_from_array(array)

        :param array: ``float32`` in [0, 1], ``uint8`` or ``uint16`` array.
        :param name: Name of the new layer.
        :param top: Top coordinate of the new layer.
        :param left: Left coordinate of the new layer.
        :param compression: Compression method for the layer image data.
        :param opacity: Opacity of the new layer (0-255).
        :param blend_mode: Blend mode of the new layer, default is ``BlendMode.NORMAL``.
        :return: The created :py:class:`~psd_tools.api.layers.PixelLayer` object.
        :raises ValueError: If the document is in Bitmap, Indexed or
            Multichannel mode, which cannot hold layers, or the name is longer
            than 255 characters.
        """
        checked_opacity = _checked_opacity(opacity)
        checked_blend_mode = _checked_blend_mode(blend_mode)
        layer = PixelLayer.fromarray(
            array, parent=self, name=name, top=top, left=left, compression=compression
        )
        layer.opacity = checked_opacity
        layer.blend_mode = checked_blend_mode
        return layer

    @_mutates(on_change=False)
    def create_group(
        self,
        layer_list: Iterable[Layer] | None = None,
        name: str = "Group",
        opacity: int = 255,
        blend_mode: BlendMode = BlendMode.PASS_THROUGH,
        open_folder: bool = True,
    ) -> "Group":
        """
        Create a new group at the top of this group or document.

        Example::

            group = psdimage.create_group(name='New Group')
            layer = group.create_pixel_layer(image, name='Layer in Group')

        :param layer_list: Optional iterable of layers to add to the group.
        :param name: Name of the new group.
        :param opacity: Opacity of the new layer (0-255).
        :param blend_mode: Blend mode of the new layer, default is ``BlendMode.PASS_THROUGH``.
        :param open_folder: Whether the group is an open folder in the Photoshop UI.
        :return: The created :py:class:`~psd_tools.api.layers.Group` object.
        :raises ValueError: If the document is in Bitmap, Indexed or
            Multichannel mode, which cannot hold layers, or the name is longer
            than 255 characters.
        """
        pending = None if layer_list is None else list(layer_list)
        if pending is not None:
            self._reject_cross_document(pending)
            self._check_insertion(pending)
        # Checked before the group is added and layers move into it, so a
        # rejected argument leaves the document unchanged.
        checked_opacity = _checked_opacity(opacity)
        checked_blend_mode = _checked_blend_mode(blend_mode)
        group = Group.new(parent=self, name=name, open_folder=open_folder)
        # Against ``None``, not truthiness: ``layer_list`` is any iterable, and
        # one can be falsey while holding layers, or refuse to be tested at all
        # -- ``bool()`` on a multi-element NumPy array raises. ``extend()``
        # handles an empty iterable itself (#820).
        if pending is not None:
            group._extend(pending)
        group.opacity = checked_opacity
        group.blend_mode = checked_blend_mode
        return group

    def append(self, layer: Layer) -> None:
        """
        Add a layer to the end (top) of the group.

        This operation rewrites the internal references of the layer.
        Adding the same layer will not create a duplicate; it moves to the end
        instead. See ``extend()``, which this delegates to.

        :param layer: The layer to add.
        :raises TypeError: If the provided object is not a Layer instance.
        :raises ValueError: If attempting to add a group to itself, or a layer
            of another document; use :py:meth:`~psd_tools.api.layers.Layer.copy_to`.
        """
        self._extend([layer])

    def extend(self, layers: Iterable[Layer]) -> None:
        """
        Add layers to the end (top) of the group.

        This operation rewrites the internal references of the layers.
        A layer named more than once, or already in this group, ends up once,
        at the position of its last mention, as a loop of ``append()`` calls
        leaves it. The iterable is walked once, so a generator or a live
        container being emptied into this group is accepted::

            dest.extend(src)  # Moves every layer of src into dest.

        :param layers: The layers to add.
        :raises TypeError: If the provided object is not a Layer instance.
        :raises ValueError: If attempting to add a group to itself, or a layer
            of another document; use :py:meth:`~psd_tools.api.layers.Layer.copy_to`.
        """
        self._extend(layers)

    def _extend(self, layers: Iterable[Layer]) -> None:
        # Materialized before anything walks it. Everything below iterates
        # ``layers`` again, so a one-shot iterable would reach the detach loop
        # already empty, and a live container would be mutated *while* being
        # iterated -- ``dest.extend(src)`` dropping every other layer of
        # ``src``, and ``g.extend(g)`` never terminating (#820).
        pending = list(layers)
        # Keep each layer's *last* mention, which is where a loop of
        # ``append()`` calls leaves it, since a layer already in this group is
        # detached below and re-added at the end. Deliberately not
        # ``dict.fromkeys(pending)``, which looks equivalent but keeps the
        # first. Safe ahead of ``_check_insertion()``, and spares it a repeat
        # of its per-group ``descendants()`` walk, because every dropped
        # element is the same object as one that is kept.
        if len(pending) > 1:
            last = {id(layer): index for index, layer in enumerate(pending)}
            pending = [
                layer for index, layer in enumerate(pending) if last[id(layer)] == index
            ]
        self._check_insertion(pending)
        self._reject_cross_document(pending)
        # Remove parent's reference to the layers.
        donors: list[GroupMixin] = []
        seen: set[int] = set()
        for layer in pending:
            # NOTE: New or removed layers may not be in the parent container.
            if layer.parent is not None and layer in layer.parent:
                donor = cast(GroupMixin, layer.parent)
                donor._layers.remove(layer)  # Skip checks for performance
                # Collected so each donor is invalidated once, not once per
                # layer it gave up (#814).
                if id(donor) not in seen:
                    seen.add(id(donor))
                    donors.append(donor)
        self._layers.extend(pending)
        for layer in pending:
            layer._parent = self
        self._restructured(donors, pending)

    def insert(self, index: int, layer: Layer) -> None:
        """
        Insert the given layer at the specified index.

        This operation rewrites the internal references of the layer. A layer
        already in this group is moved rather than copied, following the
        no-duplicates rule of ``extend()``, so the index it lands at is one
        lower than the given one when it came from before that position.

        :param index: The index to insert the layer at.
        :param layer: The layer to insert.
        :raises TypeError: If ``index`` is not an integer, or the provided
            object is not a Layer instance.
        :raises ValueError: If attempting to add a group to itself, or a layer
            of another document; use :py:meth:`~psd_tools.api.layers.Layer.copy_to`.
        """
        self._insert(index, layer)

    def _insert(self, index: int, layer: Layer) -> None:
        # list.insert() overflows past sys.maxsize, after the donor gave the layer up.
        index = max(-sys.maxsize, min(operator.index(index), sys.maxsize))
        self._check_insertion([layer])
        self._reject_cross_document([layer])
        # Remove parent's reference to the layer.
        donor: GroupMixin | None = None
        if layer.parent is not None and layer in layer.parent:
            donor = cast(GroupMixin, layer.parent)
            donor._layers.remove(layer)  # Skip checks for performance
        self._layers.insert(index, layer)
        layer._parent = self
        self._restructured([donor] if donor is not None else [], [layer])

    def _restructured(
        self, donors: Iterable["GroupMixin"], moved: Iterable[Layer]
    ) -> None:
        """Record a change of the tree: this group gained or lost ``moved``.

        The one place a structural mutator ends: it recompiles the records,
        which marks the preview and counts the edit, then drops the boxes of
        ``donors`` (groups that gave layers up), of this group and its
        ancestors, and of each moved layer's subtree. Last, because by then
        the tree is consistent and a caller that reads a box next recomputes
        it once.
        """
        self._psd._update_record()
        for donor in donors:
            donor._invalidate_bbox()
        for layer in moved:
            layer._invalidate_moved_bbox()
        self._invalidate_bbox()

    def _reject_cross_document(self, layers: Iterable[Layer]) -> None:
        if any(
            isinstance(layer, Layer) and layer._psd is not self._psd for layer in layers
        ):
            raise ValueError(
                "A layer cannot be moved into another document; "
                "use Layer.copy_to() to copy it."
            )

    def remove(self, layer: Layer) -> Self:
        """
        Remove the specified layer from the group.

        This operation rewrites the internal references of the layer.

        :param layer: The layer to remove.
        :raises ValueError: If the layer is not found in the group.
        :return: self
        """
        if layer not in self:
            raise ValueError(f"Layer {layer} not found in group {self}")
        self._layers.remove(layer)
        layer._parent = None
        self._restructured([], [layer])
        return self

    def pop(self, index: int = -1) -> Layer:
        """
        Remove the specified layer from the list and return it.

        This operation rewrites the internal references of the layer.

        :param index: The index of the layer to remove. Default is -1 (the last layer).
        :raises IndexError: If the index is out of range.
        :return: The removed layer.
        """
        layer = self[index]
        self.remove(layer)
        return layer

    def clear(self) -> None:
        """
        Clear the group.

        This operation rewrites the internal references of the layers.

        :return: None
        """
        detached = list(self._layers)
        for layer in detached:
            layer._parent = None
        self._layers.clear()
        self._restructured([], detached)

    def index(self, layer: Layer) -> int:
        """
        Return the index of the specified layer in the group.

        :param layer: The layer to find.
        """
        return self._layers.index(layer)

    def count(self, layer: Layer) -> int:
        """
        Return 1 if the layer is a child of this container, else 0.

        Adding a layer that is already here moves it, so it never appears twice.

        :param layer: The layer to count.
        """
        return self._layers.count(layer)

    def _check_insertion(self, layers: Collection[Layer]) -> None:
        """Check that the given layers can be added to this group.

        ``Collection``, not ``Iterable``: this walks its argument, so a caller
        that walks it again afterwards -- ``extend()`` does -- must not hand it
        a one-shot iterable for this to drain (#820). A re-iterable container,
        a ``Group`` included, is fine, which is why this is not ``Sequence``.

        :raises ValueError: If attempting to add a group to itself or create a reference loop
        :raises TypeError: If the provided object is not a Layer instance
        """
        for layer in layers:
            if not isinstance(layer, Layer):
                raise TypeError(f"Expected Layer instance, got {type(layer).__name__}")
            if layer is self:
                raise ValueError(f"Cannot add the group {self} to itself")
            if layer.is_group() and self in list(cast(Group, layer).descendants()):
                raise ValueError(
                    "This operation would create a reference loop "
                    f"within the group between {self} and {layer}"
                )

    def is_visible(self) -> bool:
        """Return visibility of the element."""
        return Layer.is_visible(self)  # type: ignore

    def is_group(self) -> bool:
        """Return True if this is a group."""
        return True

    def descendants(self, include_clip: bool = True) -> Iterator[Layer]:
        """
        Return a generator to iterate over all descendant layers.

        :param include_clip: Whether to include clipping layers. Default is True.

        Example::

            # Iterate over all layers
            for layer in psd.descendants():
                print(layer)

            # Iterate over all layers in reverse order
            for layer in reversed(list(psd.descendants())):
                print(layer)
        """
        for layer in self:
            if not include_clip and hasattr(layer, "clipping") and layer.clipping:
                continue
            yield layer
            if layer.is_group():
                yield from cast(Group, layer).descendants(include_clip=include_clip)

    def find(self, name: str) -> Layer | None:
        """
        Return the first layer found for the given layer name.

        :param name:
        """
        for layer in self.findall(name):
            return layer
        return None

    def findall(self, name: str) -> Iterator[Layer]:
        """
        Return a generator to iterate over all layers with the given name.

        :param name:
        """
        for layer in self.descendants():
            if layer.name == name:
                yield layer


class Group(GroupMixin, Layer):
    """
    Group of layers.

    Example::

        group = psd[1]
        for layer in group:
            if layer.kind == 'pixel':
                print(layer.name)
    """

    _kind = "group"

    def __init__(
        self,
        parent: GroupMixin,
        record: LayerRecord,
        channels: ChannelDataList,
    ):
        self._layers = []
        self._bounding_record: LayerRecord | None = None
        self._bounding_channels: ChannelDataList | None = None
        Layer.__init__(self, parent, record, channels)

    def _invalidate_moved_bbox(self) -> None:
        self._invalidate_subtree_bbox()

    def _descendant_layers(self) -> list[Layer]:
        return list(self.descendants())

    def _records(self) -> Iterator[LayerRecord]:
        yield from super()._records()
        if self._bounding_record is not None:
            yield self._bounding_record

    def _duplicate(self, parent: GroupMixin) -> Self:
        duplicate = super()._duplicate(parent)
        duplicate._bounding_record = deepcopy(self._bounding_record)
        duplicate._bounding_channels = deepcopy(self._bounding_channels)
        duplicate._layers = [child._duplicate(duplicate) for child in self]
        return duplicate

    def _translate(self, dx: int, dy: int, stacklevel: int = 4) -> None:
        super()._translate(dx, dy, stacklevel + 1)
        for child in self:
            child._translate(dx, dy, stacklevel + 1)

    @property
    def _setting(self) -> SectionDividerSetting | None:
        """Low-level section divider setting."""
        # Can be None.
        return self.tagged_blocks.get_data(Tag.SECTION_DIVIDER_SETTING)

    @property
    def blend_mode(self) -> BlendMode:
        """Blend mode of this layer. Writable."""
        setting = self._setting
        # Use the blend mode from the section divider setting if present.
        if setting is not None and setting.blend_mode is not None:
            return setting.blend_mode
        return super().blend_mode

    @blend_mode.setter
    @_mutates()
    def blend_mode(self, value: str | bytes | BlendMode) -> None:
        _value = BlendMode(value.encode("ascii") if isinstance(value, str) else value)
        if _value == BlendMode.PASS_THROUGH:
            self.low_level.blend_mode = BlendMode.NORMAL
        else:
            self.low_level.blend_mode = _value
        setting = self._setting
        if setting is not None:
            setting.blend_mode = _value

    # Override Layer's writable position properties with read-only computed ones
    @property
    def left(self) -> int:
        """Left coordinate (computed from children, read-only)."""
        return self.bbox[0]

    @left.setter
    def left(self, value: int) -> None:
        raise NotImplementedError(
            "Cannot set position on Group directly. Position is computed from children."
        )

    @property
    def top(self) -> int:
        """Top coordinate (computed from children, read-only)."""
        return self.bbox[1]

    @top.setter
    def top(self, value: int) -> None:
        raise NotImplementedError(
            "Cannot set position on Group directly. Position is computed from children."
        )

    def _move_by(self, dx: int, dy: int) -> None:
        raise NotImplementedError(
            "Cannot set position on Group directly. Position is computed from children."
        )

    @property
    def right(self) -> int:
        """Right coordinate (computed from children, read-only)."""
        return self.bbox[2]

    @property
    def bottom(self) -> int:
        """Bottom coordinate (computed from children, read-only)."""
        return self.bbox[3]

    @property
    def clipping(self) -> bool:
        """
        Clipping flag for this layer. Writable.

        :return: `bool`
        """
        if self._psd.compatibility_mode == CompatibilityMode.PHOTOSHOP:
            # In Photoshop, clipping groups are not supported.
            return False
        return self.low_level.clipping == Clipping.NON_BASE

    @clipping.setter
    @_mutates(bbox="up")
    def clipping(self, value: bool) -> None:
        if self._psd.compatibility_mode == CompatibilityMode.PHOTOSHOP:
            logger.warning(
                "Cannot set clipping flag on groups in Photoshop compatibility mode."
            )
            return
        self.low_level.clipping = Clipping.NON_BASE if value else Clipping.BASE

    @property
    def open_folder(self) -> bool:
        """
        Returns True if the group is an open folder.

        :return: `bool`
        """
        if self._setting is None:
            raise ValueError("Section divider setting is missing.")
        return self._setting.kind == SectionDivider.OPEN_FOLDER

    @open_folder.setter
    @_mutates(visual=False)
    def open_folder(self, value: bool) -> None:
        """
        Set whether the group is an open folder.

        :param value: `bool`
        """
        if self._setting is None:
            raise ValueError("Section divider setting is missing.")
        kind = SectionDivider.OPEN_FOLDER if value else SectionDivider.CLOSED_FOLDER
        self._setting.kind = kind

    def is_group(self) -> bool:
        """
        Return True if the layer is a group.

        :return: `bool`
        """
        return True

    def composite(
        self,
        viewport: tuple[int, int, int, int] | None = None,
        force: bool = False,
        color: float | Sequence[float] | np.ndarray = 1.0,
        alpha: float | np.ndarray = 0.0,
        layer_filter: Callable | None = None,
        apply_icc: bool = True,
        include_effects: bool = False,
    ) -> Image.Image | None:
        """
        Composite layer and masks (mask, vector mask, and clipping layers).

        :param viewport: Viewport bounding box specified by (x1, y1, x2, y2)
            tuple. Default is the layer's bbox.
        :param force: Boolean flag to force vector drawing.
        :param color: Backdrop color, as a scalar, a per-channel sequence, or a
            full ``(height, width, channels)`` array.
            The color value should be in [0.0, 1.0]. For example, (1., 0., 0.)
            specifies red in RGB color mode.
        :param alpha: Backdrop alpha in [0.0, 1.0].
        :param layer_filter: Callable that takes a layer as argument and
            returns whether if the layer is composited. Default is
            :py:meth:`~psd_tools.api.layers.Layer.is_visible`.
        :param include_effects: Use :py:attr:`~Layer.effects_bbox` as the viewport, so
            effects that paint outside the layer are kept. Default is False,
            which keeps the output the size of :py:attr:`~Layer.bbox`. Cannot be
            combined with ``viewport``.
        :return: :py:class:`PIL.Image.Image`.
        """
        from psd_tools.composite import composite_pil  # noqa: PLC0415

        viewport = self._composite_viewport(viewport, include_effects)
        return composite_pil(
            self,
            color,
            alpha,
            viewport,
            layer_filter,
            force,
            as_layer=True,
            apply_icc=apply_icc,
        )

    @staticmethod
    def extract_bbox(
        layers: Sequence[Layer] | GroupMixin,
        include_invisible: bool = False,
        include_clipping: bool = False,
    ) -> tuple[int, int, int, int]:
        """
        Return a bounding box for ``layers``.

        Gives (0, 0, 0, 0) if the layers have no bounding box.

        :param layers: sequence of layers or a group.
        :param include_invisible: include invisible layers in calculation.
        :param include_clipping: include clipping layers in calculation.
            Defaults to False to match visible pixel bounds.
        :return: tuple of four int
        """

        def _get_bbox(layer: Layer, **kwargs: Any) -> tuple[int, int, int, int]:
            if layer.is_group():
                return Group.extract_bbox(cast(Group, layer), **kwargs)
            else:
                return layer.bbox

        bboxes = [
            _get_bbox(
                layer,
                include_invisible=include_invisible,
                include_clipping=include_clipping,
            )
            for layer in layers
            if (include_invisible or layer.is_visible())
            and (include_clipping or not layer.clipping)
        ]
        bboxes = [bbox for bbox in bboxes if bbox != (0, 0, 0, 0)]
        if len(bboxes) == 0:  # Empty bounding box.
            logger.debug("No bounding box could be extracted from the given layers.")
            return (0, 0, 0, 0)
        lefts, tops, rights, bottoms = zip(*bboxes, strict=True)
        return (min(lefts), min(tops), max(rights), max(bottoms))

    def _set_bounding_records(
        self, _bounding_record: LayerRecord, _bounding_channels: ChannelDataList
    ) -> None:
        # Attributes that store the record for the folder divider.
        # Used when updating the record so that we don't need to recompute
        # Them from the ending layer
        self._bounding_record = _bounding_record
        self._bounding_channels = _bounding_channels
        return

    @classmethod
    def new(
        cls,
        parent: GroupMixin,
        name: str = "Group",
        open_folder: bool = True,
    ) -> Self:
        """
        Create a new Group object.

        Builds the minimal records, data channels and metadata needed to
        include the group in the PSD file.

        :param name: The display name of the group. Default to "Group".
        :param open_folder: Boolean defining whether the folder will be open or closed
            in photoshop. Default to True.
        :param parent: Optional parent folder to move the newly created group into.

        :return: A :py:class:`~psd_tools.api.layers.Group` object
        :raises ValueError: If parent is None or in a Bitmap, Indexed or
            Multichannel document, which cannot hold layers, or the name is
            longer than 255 characters
        """
        if parent is None:
            raise ValueError("Parent cannot be None")
        _check_holds_layers(parent._psd)

        # Create the layer record for the group.
        record = LayerRecord(top=0, left=0, bottom=0, right=0)
        record.tagged_blocks = TaggedBlocks()
        kind = (
            SectionDivider.OPEN_FOLDER if open_folder else SectionDivider.CLOSED_FOLDER
        )
        record.tagged_blocks.set_data(Tag.SECTION_DIVIDER_SETTING, kind=kind)
        _set_record_name(record, name)
        # TODO: Check the number of channels needed
        record.channel_info = [ChannelInfo(id=i - 1, length=2) for i in range(4)]

        # Create the bounding layer record.
        bounding_record = LayerRecord(
            top=0, left=0, bottom=0, right=0, name="</Layer group>"
        )
        bounding_record.tagged_blocks = TaggedBlocks()
        bounding_record.tagged_blocks.set_data(
            Tag.SECTION_DIVIDER_SETTING, SectionDivider.BOUNDING_SECTION_DIVIDER
        )
        bounding_record.tagged_blocks.set_data(Tag.UNICODE_LAYER_NAME, "</Layer group>")
        bounding_record.channel_info = [
            ChannelInfo(id=i - 1, length=2) for i in range(4)
        ]

        # One list per record: adding a mask to the group appends to its own.
        channels = ChannelDataList()
        bounding_channels = ChannelDataList()
        for _ in range(4):  # TODO: Check the number of channels needed
            channels.append(ChannelData(compression=Compression.RAW, data=b""))
            bounding_channels.append(ChannelData(compression=Compression.RAW, data=b""))

        group = cls(parent, record, channels)
        group._set_bounding_records(bounding_record, bounding_channels)
        parent.append(group)
        return group


ARTBOARD_COPY_GAP = 100
_MAX_OFFSET = 2**30
_MAX_KNOT = 128.0
_SIDES = ("left", "top", "right", "bottom")


def _shift_quad(quad: tuple, dx: int, dy: int) -> tuple:
    """Shift a flat (x0, y0, x1, y1, ...) corner tuple."""
    return tuple(v + (dy if i % 2 else dx) for i, v in enumerate(quad))


def _shift_numbers(descriptor: Any, keys: tuple[bytes, ...], shift: int) -> None:
    for key in keys:
        if key in descriptor:
            descriptor[key].value += shift


def _translate_origination(shape: Any, dx: int, dy: int) -> None:
    """Shift the pixel coordinates a shape-tool origination descriptor stores."""
    transform = shape.get(b"Trnf")
    if transform is not None:
        _shift_numbers(transform, (b"tx",), dx)
        _shift_numbers(transform, (b"ty",), dy)
    bbox = shape.get(b"keyOriginShapeBBox")
    if bbox is not None:
        _shift_numbers(bbox, (b"Left", b"Rght"), dx)
        _shift_numbers(bbox, (b"Top ", b"Btom"), dy)
    corners = shape.get(b"keyOriginBoxCorners")
    points = list(corners.values()) if corners is not None else []
    points += [
        shape[key]
        for key in (b"keyOriginLineStart", b"keyOriginLineEnd")
        if key in shape
    ]
    for point in points:
        _shift_numbers(point, (b"Hrzn",), dx)
        _shift_numbers(point, (b"Vrtc",), dy)


_ArtboardKind = Literal["transparent", "white", "black", "custom"]


class ArtboardBackground(NamedTuple):
    """Background of an :py:class:`Artboard`, independent of the document color mode."""

    kind: Literal["transparent", "white", "black", "custom"]
    """Photoshop's background setting."""
    color: tuple[float, float, float] | None
    """RGB in [0.0, 1.0], or ``None`` for a transparent background."""
    alpha: float
    """``0.0`` for a transparent background, ``1.0`` otherwise."""


_ARTBOARD_BACKGROUND_KINDS: dict[int, _ArtboardKind] = {
    1: "transparent",
    2: "white",
    3: "black",
    4: "custom",
}


class Artboard(Group):
    """Artboard is a special kind of group that has a pre-defined viewbox."""

    _kind = "artboard"

    @property
    def background(self) -> ArtboardBackground:
        """
        The artboard's background setting, as stored in the file.

        Unlike what :py:meth:`composite` applies, the result does not depend on
        the document color mode: the color is always RGB, so a custom color on
        a CMYK or Lab document is reported as RGB. A missing,
        malformed or unknown setting reads as transparent.
        """
        transparent = ArtboardBackground("transparent", None, 0.0)
        data = self._artboard_data()
        if data is None:
            return transparent
        raw = data.get(b"artboardBackgroundType")
        try:
            if int(raw) != float(raw):  # type: ignore[arg-type]
                return transparent
            kind = _ARTBOARD_BACKGROUND_KINDS.get(int(raw))  # type: ignore[arg-type]
        except (TypeError, ValueError, OverflowError):
            return transparent
        if kind == "white":
            return ArtboardBackground(kind, (1.0, 1.0, 1.0), 1.0)
        if kind == "black":
            return ArtboardBackground(kind, (0.0, 0.0, 0.0), 1.0)
        if kind == "custom":
            clr = data.get(Key.Color)
            if not isinstance(clr, Descriptor):
                return transparent
            try:
                red, green, blue = (
                    float(clr[key]) / 255.0 for key in (Key.Red, Key.Green, Key.Blue)
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                return transparent
            if not all(0.0 <= v <= 1.0 for v in (red, green, blue)):
                return transparent
            return ArtboardBackground(kind, (red, green, blue), 1.0)
        return transparent

    def _artboard_data(self) -> Any:
        data = None
        for key in (Tag.ARTBOARD_DATA1, Tag.ARTBOARD_DATA2, Tag.ARTBOARD_DATA3):
            data = self.tagged_blocks.get_data(key, data)
        return data

    @classmethod
    def _move(kls, group: Group) -> "Artboard":
        """Convert a Group into an Artboard, updating all references as needed.

        :raises ValueError: If group has no parent
        """
        if group.parent is None:
            raise ValueError("Cannot convert a group without a parent to an Artboard")
        self = kls(group.parent, group.low_level, group._channels)  # type: ignore
        self._layers = group._layers
        if group._bounding_record is not None and group._bounding_channels is not None:
            self._set_bounding_records(group._bounding_record, group._bounding_channels)
        for layer in self._layers:
            layer._parent = self
        if self.parent is None:
            raise ValueError("Artboard parent is None after conversion")
        for index in range(len(self.parent)):
            if group == self.parent[index]:
                # Not isinstance(): on Python <= 3.11 a Protocol check reads
                # ``bbox`` and caches a box built from the half-made tree (#1230).
                cast(GroupMixin, self.parent)._layers[index] = self
        return self

    def _check_parent(self, parent: GroupMixin) -> None:
        if parent is not parent._psd:
            raise ValueError("An artboard can only be placed at the document root")

    def _default_duplicate_offset(self) -> tuple[int, int]:
        return (self.width + ARTBOARD_COPY_GAP, 0)

    def _effects_bbox(self) -> tuple[int, int, int, int]:
        return self.bbox

    def _translate(self, dx: int, dy: int, stacklevel: int = 4) -> None:
        super()._translate(dx, dy, stacklevel + 1)
        for key in (Tag.ARTBOARD_DATA1, Tag.ARTBOARD_DATA2, Tag.ARTBOARD_DATA3):
            data = self.tagged_blocks.get_data(key)
            rect = data.get(b"artboardRect") if data is not None else None
            if isinstance(rect, Descriptor):
                _shift_numbers(rect, (b"Left", b"Rght"), dx)
                _shift_numbers(rect, (b"Top ", b"Btom"), dy)

    def composite(
        self,
        viewport: tuple[int, int, int, int] | None = None,
        force: bool = False,
        color: float | Sequence[float] | np.ndarray | None = None,
        alpha: float | np.ndarray | None = None,
        layer_filter: Callable | None = None,
        apply_icc: bool = True,
        include_effects: bool = False,
    ) -> Image.Image | None:
        """
        Composite layer, automatically applying the artboard's background color.

        When either ``color`` or ``alpha`` is not explicitly provided, reads
        the artboard background from the ARTBOARD_DATA tagged block
        (``artboardBackgroundType`` and ``Clr`` descriptor) and uses the
        missing value or values as the compositing backdrop. See
        :py:meth:`Group.composite` for the other parameters.
        """
        if color is None or alpha is None:
            artboard_color, artboard_alpha = self._artboard_background_defaults()
            if color is None:
                color = artboard_color
            if alpha is None:
                alpha = artboard_alpha
        # NOTE: The lower-level psd_tools.composite.composite(artboard) function
        # does not inject artboard background.
        return super().composite(
            viewport=viewport,
            force=force,
            color=color,
            alpha=alpha,
            layer_filter=layer_filter,
            apply_icc=apply_icc,
            include_effects=include_effects,
        )

    def _artboard_background_defaults(
        self,
    ) -> tuple[float | tuple[float, ...], float]:
        """Return (color, alpha) based on artboard background settings.

        Reads artboardBackgroundType from ARTBOARD_DATA1/2/3 tagged blocks
        (last one found wins, matching the bbox() iteration pattern).

        Background types (Photoshop scripting convention):
          1 = Transparent, 2 = White, 3 = Black, 4 = Custom color

        Falls back to (1.0, 0.0) — the Group default — on any missing or
        unsupported data.
        """
        data = self._artboard_data()

        if data is None:
            return 1.0, 0.0

        bg_type = data.get(b"artboardBackgroundType")
        if bg_type is None:
            return 1.0, 0.0

        color_mode = self._psd.color_mode

        bg_type = int(bg_type)
        if bg_type == 1:  # Transparent
            return 1.0, 0.0
        elif bg_type in (2, 3):  # White or Black — color-mode aware
            white = bg_type == 2
            if color_mode in (
                ColorMode.RGB,
                ColorMode.GRAYSCALE,
                ColorMode.BITMAP,
                ColorMode.DUOTONE,
            ):
                return (1.0 if white else 0.0), 1.0
            elif color_mode == ColorMode.LAB:
                # LAB: L in [0,1]; a and b are offset-encoded, so neutral is
                # 128/255 rather than 0.5 -- 0.5 truncates to byte 127 on the
                # way out where Photoshop writes 128 (#743).
                return (
                    (1.0 if white else 0.0, LAB_NEUTRAL_CHROMA, LAB_NEUTRAL_CHROMA),
                    1.0,
                )
            elif color_mode == ColorMode.CMYK:
                # CMYK arrays store what is left rather than what is laid down,
                # so 1.0 is no ink: white is (1,1,1,1) and black is full key,
                # (1,1,1,0). Writing the ink-space spelling here put a white
                # artboard background on a CMYK document at solid black (#747).
                return ((1.0, 1.0, 1.0, 1.0) if white else (1.0, 1.0, 1.0, 0.0)), 1.0
            else:
                logger.debug(
                    "Artboard background color not applied: unsupported color mode %s",
                    color_mode,
                )
                return 1.0, 0.0
        elif bg_type == 4:  # Custom color (Clr descriptor, RGB 0-255)
            rgb = self.background.color
            if rgb is None:
                return 1.0, 0.0
            r, g, b_val = rgb
            if color_mode == ColorMode.RGB:
                return (r, g, b_val), 1.0
            elif color_mode in (
                ColorMode.GRAYSCALE,
                ColorMode.BITMAP,
                ColorMode.DUOTONE,
            ):
                lum = rgb_to_grayscale(r, g, b_val)
                return lum, 1.0
            elif color_mode in (ColorMode.CMYK, ColorMode.LAB):
                from psd_tools.composite.paint import _from_rgb  # noqa: PLC0415

                return _from_rgb(color_mode, (r, g, b_val)), 1.0
            else:
                # NOTE: The Clr descriptor is always RGB regardless of document
                # color mode; the remaining modes fall back to the transparent default.
                logger.debug(
                    "Artboard background color not applied: unsupported color mode %s",
                    color_mode,
                )
                return 1.0, 0.0

        return 1.0, 0.0  # Unknown background type

    @property
    def left(self) -> int:
        """Left coordinate of the bounding box."""
        return self.bbox[0]

    @left.setter
    def left(self, value: int) -> None:
        raise NotImplementedError("Artboard left position is not writable yet.")

    @property
    def top(self) -> int:
        """Top coordinate of the bounding box."""
        return self.bbox[1]

    @top.setter
    def top(self, value: int) -> None:
        raise NotImplementedError("Artboard top position is not writable yet.")

    def _move_by(self, dx: int, dy: int) -> None:
        raise NotImplementedError("Artboard position is not writable yet.")

    @property
    def right(self) -> int:
        """Right coordinate of the bounding box."""
        return self.bbox[2]

    @property
    def bottom(self) -> int:
        """Bottom coordinate of the bounding box."""
        return self.bbox[3]

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) tuple in pixels."""
        if self._bbox is None:
            data = self._artboard_data()
            if data is None:
                raise ValueError("Artboard data not found in tagged blocks")
            rect = data.get(b"artboardRect")
            if not isinstance(rect, Descriptor):
                raise ValueError("Artboard rect not found")
            sides: list[Any] = [
                rect.get(key) for key in (b"Left", b"Top ", b"Rght", b"Btom")
            ]
            if any(side is None for side in sides):
                raise ValueError("Artboard rect is incomplete")
            try:
                left, top, right, bottom = (int(side) for side in sides)
            except (TypeError, OverflowError) as e:
                raise ValueError("Artboard rect is not a finite number") from e
            self._bbox = (left, top, right, bottom)
        return self._bbox


class PixelLayer(Layer):
    """
    Layer that has rasterized image in pixels.

    Example::

        assert layer.kind == 'pixel':
        image = layer.composite()
        image.save('layer.png')
    """

    _kind = "pixel"

    @classmethod
    def frompil(
        cls,
        image: Image.Image,
        parent: GroupMixin,
        name: str = "Layer",
        top: int = 0,
        left: int = 0,
        compression: Compression = Compression.RLE,
        **kwargs: Any,
    ) -> "PixelLayer":
        """
        Create a PixelLayer from a PIL image for a given psd file.

        :param image: The :py:class:`~PIL.Image.Image` object to convert to photoshop
        :param parent: The parent group or PSDImage this layer belongs to.
        :param name: The name of the layer. Defaults to "Layer"
        :param top: Pixelwise offset from the top of the canvas for the new layer.
        :param left: Pixelwise offset from the left of the canvas for the new layer.
        :param compression: Compression algorithm to use for the data.

        :return: A :py:class:`~psd_tools.api.layers.PixelLayer` object
        :raises TypeError: If image is not a PIL Image
        :raises ValueError: If parent is None or in a Bitmap, Indexed or
            Multichannel document, which cannot hold layers, the name is
            longer than 255 characters, or the image is in mode ``"I"`` or
            ``"F"``; convert it to a supported mode first

        .. note::
            If the image has an alpha channel and the parent PSD mode supports
            layer transparency (e.g. RGBA, LA), the alpha is stored as the
            layer transparency channel and no extra mask is created.  For PSD
            modes that do not carry a transparency band (e.g. RGB, CMYK), the
            alpha channel is instead stored as a pixel mask
            (``USER_LAYER_MASK``).
            The transparent color or palette alpha of an ``RGB``, ``L`` or
            ``P`` image counts as an alpha channel.

        .. note::
            On a 16- or 32-bit document the layer is stored at the document's
            depth but with a PIL image's *precision*, which is 8 bits: PIL
            has no 16-bit RGB, CMYK or LAB mode to carry more, and the image
            is converted to
            :py:attr:`~psd_tools.PSDImage.pil_mode` on the way
            in. The values are widened, not padded -- 128 becomes 32896 at
            depth 16 -- so the layer reads back as the image given here.
            Use :py:meth:`~psd_tools.api.layers.PixelLayer.fromarray` to keep
            more precision.
        """
        if not isinstance(image, Image.Image):
            raise TypeError(f"Expected PIL Image, got {type(image).__name__}")
        if parent is None:
            raise ValueError("Parent cannot be None")
        _check_holds_layers(parent._psd)
        pil_io.check_sample_range(image)

        image = pil_io.narrow_16bit(image)

        # Materialize keyed or palette transparency for the mask. Only a mode
        # with alpha takes its colors from the RGBA image: converting L to CMYK
        # through RGBA moves black ink into C, M and Y.
        original_image = image
        if image.mode in ("RGB", "L", "P") and image.has_transparency_data:
            original_image = image.convert("RGBA")
            if parent._psd.pil_mode.endswith("A"):
                image = original_image

        # Convert 1-bit images to 8-bit grayscale
        if image.mode == "1":
            image = image.convert("L")
        image = image.convert(parent._psd.pil_mode)
        if image.mode == "CMYK":
            image = ImageChops.invert(image)

        # Build layer record and channel data list.
        layer_record, channel_data_list = cls._build_layer_record_and_channels(
            image,
            name,
            left,
            top,
            compression,
            version=parent._psd.low_level.header.version,
            depth=cast(Literal[1, 8, 16, 32], parent._psd.low_level.header.depth),
        )
        self = cls(parent, layer_record, channel_data_list)
        parent.append(self)

        # Only create a mask if alpha was present in the original image but is
        # NOT preserved in the converted image (e.g. RGB-mode PSD with RGBA
        # input). For alpha-capable PSD modes (RGBA, LA) the alpha is already
        # stored as the transparency channel, so no extra mask is needed.
        if pil_io.has_alpha_band(original_image) and not pil_io.has_alpha_band(image):
            self.create_mask(
                original_image, top=top, left=left, compression=compression
            )

        return self

    @staticmethod
    def _build_layer_record_and_channels(
        image: Image.Image,
        name: str,
        left: int,
        top: int,
        compression: Compression,
        version: int = 1,
        depth: Literal[1, 8, 16, 32] = 8,
        **kwargs: Any,
    ) -> tuple[LayerRecord, ChannelDataList]:
        """Build layer record and channel data list from a PIL image.

        *depth* and *version* are the destination document's, not the image's.
        A PIL image is 8-bit whatever it describes, so taking the depth from it
        wrote a 16- or 32-bit document a channel a half or a quarter of its
        declared length, and the layer read back empty (#867).
        """
        compression = _compression_for(compression, depth)

        # `has_alpha_band()` rather than `has_transparency_data`, which is also true
        # of a "P" image carrying an `info["transparency"]` key -- there is no
        # "A" band to index on one of those, so the lookup below raised.
        if pil_io.has_alpha_band(image):
            transparency = pil_io.encode_channel(
                image.getchannel(image.getbands().index("A")), depth
            )
        else:
            transparency = pil_io.encode_opaque_channel(
                image.width, image.height, depth
            )
        colors = (
            pil_io.encode_channel(image.getchannel(index), depth)
            for index in range(pil_io.get_pil_channels(image.mode.rstrip("A")))
        )
        return PixelLayer._assemble(
            transparency,
            colors,
            name,
            left,
            top,
            image.width,
            image.height,
            compression,
            version,
            depth,
            **kwargs,
        )

    @staticmethod
    def _assemble(
        transparency: bytes,
        colors: Iterable[bytes],
        name: str,
        left: int,
        top: int,
        width: int,
        height: int,
        compression: Compression,
        version: int,
        depth: Literal[1, 8, 16, 32],
        **kwargs: Any,
    ) -> tuple[LayerRecord, ChannelDataList]:
        """Pack encoded planes into a layer record, transparency first.

        *colors* is consumed lazily so only one uncompressed plane is held
        beside the compressed ones.
        """
        top = _checked_coordinate("top", top, height)
        left = _checked_coordinate("left", left, width)
        layer_record = LayerRecord(
            top=top,
            left=left,
            bottom=top + height,
            right=left + width,
            channel_info=[],
            **kwargs,
        )
        _set_record_name(layer_record, name)
        channel_data_list = ChannelDataList()

        planes = chain(
            [(ChannelID.TRANSPARENCY_MASK, transparency)],
            ((ChannelID(index), plane) for index, plane in enumerate(colors)),
        )
        for channel_id, plane in planes:
            channel_data = ChannelData(compression)
            channel_data.set_data(plane, width, height, depth, version)
            layer_record.channel_info.append(
                ChannelInfo(channel_id, len(channel_data.data) + 2)
            )
            channel_data_list.append(channel_data)
        return layer_record, channel_data_list

    @classmethod
    def fromarray(
        cls,
        array: np.ndarray,
        parent: GroupMixin,
        name: str = "Layer",
        top: int = 0,
        left: int = 0,
        compression: Compression = Compression.RLE,
        **kwargs: Any,
    ) -> "PixelLayer":
        """
        Create a PixelLayer from an array at the document's full precision.

        The inverse of :py:meth:`~psd_tools.api.layers.Layer.toarray`: a layer
        read back with ``toarray()`` returns the array given here, to the
        precision of the document's depth.

        :param array: ``(height, width, channels)`` array, or ``(height,
            width)`` for a single channel. ``channels`` is the colour mode's
            colour channel count, with one more for the layer's transparency;
            a layer without it is opaque. Floating point values are in
            [0, 1] (32-bit documents also keep values outside it); ``uint8``
            and ``uint16`` are scaled by their maximum. Values are in the
            stored convention ``numpy()`` returns, so a CMYK layer holds
            255 for no ink.
        :param parent: The parent group or PSDImage this layer belongs to.
        :param name: The name of the layer. Defaults to "Layer"
        :param top: Pixelwise offset from the top of the canvas for the new layer.
        :param left: Pixelwise offset from the left of the canvas for the new layer.
        :param compression: Compression algorithm to use for the data.

        :return: A :py:class:`~psd_tools.api.layers.PixelLayer` object
        :raises TypeError: If the array is not a float, ``uint8`` or ``uint16`` ``numpy.ndarray``
        :raises ValueError: If parent is None or in a Bitmap, Indexed or
            Multichannel document, which cannot hold layers, the array is empty,
            non-finite, or of the wrong shape for the document's colour mode,
            or the name is longer than 255 characters
        """
        if parent is None:
            raise ValueError("Parent cannot be None")
        psd = parent._psd
        _check_holds_layers(psd)
        values = numpy_io._unit_values(array)

        planes = get_color_channels(psd)
        height, width, channels = values.shape
        if channels not in (planes, planes + 1):
            raise ValueError(
                f"Expected {planes} or {planes + 1} channels for color mode "
                f"{psd.color_mode.name}, got {channels}"
            )
        depth = cast(Literal[1, 8, 16, 32], psd.low_level.header.depth)
        compression = _compression_for(compression, depth)

        if channels > planes:
            transparency = numpy_io._encode_array(values[:, :, planes], depth, width)
        else:
            transparency = pil_io.encode_opaque_channel(width, height, depth)
        colors = (
            numpy_io._encode_array(values[:, :, index], depth, width)
            for index in range(planes)
        )
        layer_record, channel_data_list = cls._assemble(
            transparency,
            colors,
            name,
            left,
            top,
            width,
            height,
            compression,
            psd.low_level.header.version,
            depth,
            **kwargs,
        )
        self = cls(parent, layer_record, channel_data_list)
        parent.append(self)
        return self


class SmartObjectLayer(Layer):
    """
    Layer that inserts external data.

    Use :py:attr:`~psd_tools.api.layers.SmartObjectLayer.smart_object`
    attribute to get the external data. See
    :py:class:`~psd_tools.api.smart_object.SmartObject`.

    Example::

        import io
        so = layer.smart_object
        if so.detected_filetype == 'jpg':
            # Use open(external_dir=...) when processing untrusted PSD files.
            with so.open() as f:
                image = Image.open(io.BytesIO(f.read()))
    """

    _kind = "smartobject"

    @property
    def smart_object(self) -> SmartObject:
        """
        Associated smart object.

        :return: :py:class:`~psd_tools.api.smart_object.SmartObject`.
        """
        if not hasattr(self, "_smart_object"):
            self._smart_object = SmartObject(self)
        return self._smart_object


def _engine_path(node: Any, *keys: str) -> Any:
    """Follow ``keys`` through engine dicts; ``None`` if any step is not one."""
    for key in keys:
        node = node.get(key) if isinstance(node, engine_data.Dict) else None
    return node


class TypeLayer(Layer):
    """
    Layer that has text and styling information for fonts or paragraphs.

    Text is accessible at :py:attr:`~psd_tools.api.layers.TypeLayer.text`
    property. Styling information for paragraphs is in
    :py:attr:`~psd_tools.api.layers.TypeLayer.engine_dict`.
    Document styling information such as font list is is
    :py:attr:`~psd_tools.api.layers.TypeLayer.resource_dict`.

    Currently, textual information is read-only.

    Example::

        if layer.kind == 'type':
            print(layer.text)
            print(layer.engine_dict['StyleRun'])

            # Extract font for each substring in the text.
            text = layer.engine_dict['Editor']['Text'].value
            fontset = layer.resource_dict['FontSet']
            runlength = layer.engine_dict['StyleRun']['RunLengthArray']
            rundata = layer.engine_dict['StyleRun']['RunArray']
            index = 0
            for length, style in zip(runlength, rundata):
                substring = text[index:index + length]
                stylesheet = style['StyleSheet']['StyleSheetData']
                font = fontset[stylesheet['Font']]
                print('%r gets %s' % (substring, font))
                index += length
    """

    _kind = "type"

    def __init__(self, *args: Any):
        super().__init__(*args)
        self._type_data = self.tagged_blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)

    @property
    def _data(self) -> TypeToolObjectSetting:
        if self._type_data is None:
            raise ValueError("Type tool data not found")
        return self._type_data

    @property
    def text(self) -> str:
        r"""
        Text in the layer. Read-only.

        .. note:: New-line character in Photoshop is ``'\r'``.
        """
        item = self._data.text_data.get(b"Txt ")
        value = item.value if item is not None else None
        return value.rstrip("\x00") if isinstance(value, str) else ""

    @property
    def text_type(self) -> TextType | None:
        """
        Text type. Read-only.

        :return:
         - :py:attr:`psd_tools.constants.TextType.POINT` for point type text
            (also known as character type)
         - :py:attr:`psd_tools.constants.TextType.PARAGRAPH` for paragraph type text
            (also known as area type)
         - `None` if text type cannot be determined or information is unavailable

        See :py:class:`psd_tools.constants.TextType`.
        """
        shapes = _engine_path(self.engine_dict, "Rendered", "Shapes", "Children")
        if not isinstance(shapes, engine_data.List):
            shapes = []
        if len(shapes) == 1:
            text_type = _engine_path(shapes[0], "Cookie", "Photoshop", "ShapeType")
            if text_type in (0, 1):
                return TextType.POINT if text_type == 0 else TextType.PARAGRAPH
            else:
                logger.warning(
                    f"Cannot determine text_type of layer '{self.name}' "
                    "because information inside ShapeType was not found."
                )
        elif not shapes:
            logger.warning(
                f"Cannot determine text_type of layer '{self.name}' "
                "because information inside EngineDict was not found."
            )
        elif len(shapes) > 1:
            logger.warning(
                f"Cannot determine text_type of layer '{self.name}' "
                "because EngineDict has {len(shapes)} shapes."
            )
        return None

    @property
    def transform(self) -> tuple[float, float, float, float, float, float]:
        """Matrix (xx, xy, yx, yy, tx, ty) applies affine transformation."""
        return self._data.transform

    @property
    def _engine_data(self) -> engine_data.Dict:
        """Styling and resource information; empty if missing or unparsable."""
        item = self._data.text_data.get(b"EngineData")
        value = item.value if item is not None else None
        return value if isinstance(value, engine_data.Dict) else engine_data.Dict()

    def _engine_section(self, key: str) -> engine_data.Dict:
        section = self._engine_data.get(key)
        return section if isinstance(section, engine_data.Dict) else engine_data.Dict()

    @property
    def engine_dict(self) -> engine_data.Dict:
        """Styling information dict; empty if the engine data is unreadable."""
        return self._engine_section("EngineDict")

    @property
    def resource_dict(self) -> engine_data.Dict:
        """Resource set."""
        return self._engine_section("ResourceDict")

    @property
    def document_resources(self) -> engine_data.Dict:
        """Resource set relevant to the document."""
        return self._engine_section("DocumentResources")

    @property
    def warp(self) -> DescriptorBlock | None:
        """Warp configuration."""
        return self._data.warp

    @property
    def typesetting(self) -> "TypeSetting":
        """
        Structured typographic data.

        Returns a :py:class:`~psd_tools.api.typesetting.TypeSetting` object
        that provides Pythonic access to fonts, paragraphs, styled runs,
        and default styles without navigating raw engine data dicts.

        Example::

            ts = layer.typesetting
            for paragraph in ts:
                print(paragraph.style.justification)
                for run in paragraph.runs:
                    print(run.text, run.style.font_name, run.style.font_size)

        See also: :py:attr:`engine_dict`, :py:attr:`resource_dict` for raw data.
        """
        if not hasattr(self, "_typesetting"):
            from psd_tools.api.typesetting import TypeSetting  # noqa: PLC0415

            self._typesetting = TypeSetting(
                self.text,
                self.engine_dict,
                self.resource_dict,
            )
        return self._typesetting

    @property
    def font_names(self) -> list[str]:
        """
        List of PostScript font names used in this text layer.

        Convenience shortcut for::

            [font.postscript_name for font in layer.typesetting.fonts]
        """
        return [font.postscript_name for font in self.typesetting.fonts]


class ShapeLayer(Layer):
    """Layer that has drawing in vector mask."""

    _kind = "shape"

    _bbox: tuple[int, int, int, int] | None = None

    def _drop_bbox(self) -> None:
        self._bbox = None

    @property
    def left(self) -> int:
        """Left coordinate of the bounding box."""
        return self.bbox[0]

    @left.setter
    def left(self, value: int) -> None:
        raise NotImplementedError("ShapeLayer left position is not writable yet.")

    @property
    def top(self) -> int:
        """Top coordinate of the bounding box."""
        return self.bbox[1]

    @top.setter
    def top(self, value: int) -> None:
        raise NotImplementedError("ShapeLayer top position is not writable yet.")

    def _move_by(self, dx: int, dy: int) -> None:
        raise NotImplementedError("ShapeLayer position is not writable yet.")

    @property
    def right(self) -> int:
        """Right coordinate of the bounding box."""
        return self.bbox[2]

    @property
    def bottom(self) -> int:
        """Bottom coordinate of the bounding box."""
        return self.bbox[3]

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) tuple."""
        if self._bbox is None:
            if self.has_pixels():
                self._bbox = (
                    self.low_level.left,
                    self.low_level.top,
                    self.low_level.right,
                    self.low_level.bottom,
                )
            elif (
                self.has_origination()
                and not any(x.invalidated for x in self.origination)
                and all(x._read_bbox() is not None for x in self.origination)
            ):
                lefts, tops, rights, bottoms = zip(
                    *[x.bbox for x in self.origination], strict=True
                )
                self._bbox = (
                    int(min(lefts)),
                    int(min(tops)),
                    int(max(rights)),
                    int(max(bottoms)),
                )
            elif self.has_vector_mask():
                if self.vector_mask is None:
                    raise ValueError(
                        "Vector mask is None despite has_vector_mask() returning True"
                    )
                bbox = self.vector_mask.bbox
                self._bbox = (
                    round(bbox[0] * self._psd.width),
                    round(bbox[1] * self._psd.height),
                    round(bbox[2] * self._psd.width),
                    round(bbox[3] * self._psd.height),
                )
            else:
                self._bbox = (0, 0, 0, 0)
            if self._bbox is None:
                raise ValueError("Failed to compute bbox for shape layer")
        return self._bbox


class AdjustmentLayer(Layer):
    """Layer that applies specified image adjustment effect."""

    _kind = "adjustment"
    _KEY: ClassVar[bytes]
    _rendered: ClassVar[bool] = True
    _color_modes: ClassVar[tuple[ColorMode, ...]] = ADJUSTMENT_COLOR_MODES

    def _supports_color_mode(self, mode: ColorMode) -> bool:
        """Whether Photoshop applies this adjustment in ``mode``."""
        return mode in self._color_modes

    def _drawable(self) -> bool:
        """Whether the compositor draws this layer in the document's color mode."""
        return self._rendered and self._supports_color_mode(self._psd.color_mode)

    @property
    def _data(self) -> Any:
        """The settings block, read live so a getter and a setter see the same one."""
        key = getattr(self.__class__, "_KEY", None)
        return None if key is None else self.tagged_blocks.get_data(key)


class FillLayer(Layer):
    """Layer that fills the canvas region."""

    _kind = "fill"
    _KEY: ClassVar[bytes]

    def _drawable(self) -> bool:
        return True

    @property
    def _data(self) -> Any:
        """The settings block, read live so a getter and a setter see the same one."""
        key = getattr(self.__class__, "_KEY", None)
        return None if key is None else self.tagged_blocks.get_data(key)

    @property
    def right(self) -> int:
        """Right coordinate of the layer record, or the document width if the record has none."""
        # A lone zero is a real edge: the box ends at the canvas origin.
        if self.low_level.left or self.low_level.right:
            return self.low_level.right
        return self._psd.width

    @property
    def bottom(self) -> int:
        """Bottom coordinate of the layer record, or the document height if the record has none."""
        if self.low_level.top or self.low_level.bottom:
            return self.low_level.bottom
        return self._psd.height
