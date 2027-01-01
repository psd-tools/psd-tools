"""PIL IO module."""

import io
import logging
from typing import TYPE_CHECKING, Literal, cast

import numpy as np
from PIL import Image, ImageChops, ImageMath

from psd_tools.api.numpy_io import _BACKGROUND_MODES, _encode_array
from psd_tools.api.utils import (
    AllocBudget,
    check_pixel_size,
    dimension_limit,
    get_transparency_index,
    has_transparency,
)
from psd_tools.compression import decompress_row_peak_bytes
from psd_tools.constants import ChannelID, ColorMode, Compression, Resource
from psd_tools.psd.image_resources import ThumbnailResource, ThumbnailResourceV4
from psd_tools.psd.layer_and_mask import ChannelData
from psd_tools.psd.patterns import Pattern

if TYPE_CHECKING:
    from psd_tools.api.protocols import LayerProtocol, PSDProtocol

logger = logging.getLogger(__name__)

# Matrix for `Image.convert()` that exchanges the first and the third channel.
_SWAP_RED_AND_BLUE = (0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 0)


def get_color_mode(mode: str) -> ColorMode:
    """Convert PIL mode to ColorMode.

    :raises ValueError: If no color mode corresponds to *mode*
    """
    name = mode.upper()
    name = name.rstrip("A")  # Trim alpha.
    name = {"1": "BITMAP", "L": "GRAYSCALE", "P": "INDEXED"}.get(name, name)
    if name not in ColorMode.__members__:
        raise ValueError(f"Unsupported PIL mode: {mode}")
    return ColorMode[name]


def check_sample_range(image: Image.Image) -> None:
    """Reject ``"I"`` and ``"F"``, whose sample range is not defined.

    ``convert()`` would clip them.

    :raises ValueError: If the image is in one of those modes
    """
    if image.mode in ("I", "F"):
        raise ValueError(f"Unsupported PIL mode: {image.mode}")


def get_pil_mode(color_mode: ColorMode, alpha: bool = False) -> str:
    """Get PIL mode from ColorMode."""
    name = {
        ColorMode.GRAYSCALE: "L",
        ColorMode.BITMAP: "1",
        ColorMode.DUOTONE: "L",
        ColorMode.INDEXED: "P",
        ColorMode.MULTICHANNEL: "L",  # TODO: Cannot support in PIL.
    }.get(color_mode, color_mode.name)
    if alpha and name in ("L", "RGB"):
        name += "A"
    return name


def get_pil_channels(pil_mode: str) -> int:
    """Get the number of channels for PIL modes."""
    return {
        "1": 1,
        "L": 1,
        "P": 1,
        "RGB": 3,
        "CMYK": 4,
        "YCbCr": 3,
        "LAB": 3,
        "HSV": 3,
        "I": 1,
        "F": 1,
    }.get(pil_mode, 3)


def get_pil_depth(pil_mode: str) -> int:
    """Get the depth of image for PIL modes."""
    return {
        # Bitmap images are converted to grayscale when the layer is created from pil object
        "1": 8,
        "L": 8,
        "P": 8,
        "RGB": 8,
        "CMYK": 8,
        "YCbCr": 8,
        "LAB": 8,
        "HSV": 8,
        "I": 32,
        "F": 32,
    }.get(pil_mode, 8)


def convert_layer_mode(image: Image.Image, mode: str) -> Image.Image:
    """Convert layer pixels to the document mode."""
    # Pillow's LAB transform only targets RGB modes.
    if image.mode == "LAB" and mode in ("L", "LA", "CMYK"):
        image = image.convert("RGB")
    return image.convert(mode)


def has_alpha_band(image: Image.Image) -> bool:
    """Whether a PIL image has an alpha band. The ``"A"`` of ``"LAB"`` is a*."""
    return image.mode != "LAB" and "A" in image.getbands()


def encode_matted_channels(image: Image.Image) -> list[bytes]:
    """Pack an 8-bit ``RGBA`` or ``LA`` image as merged preview planes.

    Color is composited over white, except where alpha is zero. Blending in PIL
    avoids the float copies of
    :func:`~psd_tools.api.numpy_io.encode_image_data`.
    """
    *bands, alpha = image.split()
    clear = alpha.point([255] + [0] * 255)
    white = Image.new("L", image.size, 255)
    planes = [
        Image.composite(band, Image.composite(band, white, alpha), clear).tobytes()
        for band in bands
    ]
    return [*planes, alpha.tobytes()]


def narrow_16bit(image: Image.Image) -> Image.Image:
    """Scale a 16-bit grayscale image to ``"L"``; return other images as they are.

    ``convert()`` alone clips ``"I;16"`` values at 255 instead of scaling them.
    A transparent color of the image is dropped. It is a 16-bit value and would
    match other pixels after the scaling.
    """
    if not image.mode.startswith("I;16"):
        return image
    return Image.fromarray((np.asarray(image) >> 8).astype(np.uint8))


def encode_channel(band: Image.Image, depth: Literal[1, 8, 16, 32]) -> bytes:
    """Pack one PIL band into the bytes a channel stores at *depth*.

    A PIL band holds a byte per pixel whatever the document's depth is, so
    ``band.tobytes()`` answers for depth 8 alone. Handed to a deeper document
    it writes a channel half or a quarter of the length the geometry requires,
    and the layer reads back empty (#867).

    The widening goes through :func:`~psd_tools.api.numpy_io._encode_array`,
    the packer the merged image data section uses and the exact inverse of the
    reader's :func:`~psd_tools.api.numpy_io._parse_array`, so what comes back
    is what PIL held: 128 is stored as 32896 at depth 16 and as 0.50196 at
    depth 32. The *precision* is still PIL's -- a band carries 8 bits of it
    however deep the document -- but the length and the sense are the
    document's.

    A "1" band is normalised to "L" first at every depth, its own included:
    ``tobytes()`` on it yields *packed bits*, three bytes for a row of 20,
    which is a malformed buffer at depth 8, and at depth 1 is the right
    length carrying the wrong sense -- PIL sets a bit for white and PSD sets
    one for black, so the two differ by a complement.

    A "P" band is the opposite case and is passed through untouched at depth
    8, because there its bytes are palette indices rather than values and
    nothing but the document's own palette gives them meaning. Nothing
    applies that palette to a *layer* channel on the way back:
    :func:`~psd_tools.api.numpy_io.get_layer_data` passes no lookup table,
    and only the merged image data read builds one.

    :param band: a single-band :py:class:`~PIL.Image.Image`, as
        :py:meth:`PIL.Image.Image.getchannel` returns.
    :param depth: the destination document's ``header.depth``.
    :raises ValueError: for a "P" band at a depth other than 8, where the
        indices have no meaning and converting through the palette would
        discard them silently.
    """
    if band.mode == "1":
        band = band.convert("L")
    if depth == 8:
        return band.tobytes()
    if band.mode == "P":
        raise ValueError(
            "Cannot store palette indices at depth %d; an indexed document is "
            "8-bit" % depth
        )
    plane = np.asarray(band, dtype=np.float32) / 255.0
    return _encode_array(plane, depth, band.width)


def encode_opaque_channel(
    width: int, height: int, depth: Literal[1, 8, 16, 32]
) -> bytes:
    r"""Return the bytes a fully opaque transparency channel stores at *depth*.

    Not ``b"\xff" * (width * height)``, which is opaque at depth 8 and a short
    buffer at 16 and 32. At depth 1 it is not even white: a *set* bit is black
    there, so full opacity is a run of zero bits.
    """
    if depth == 8:
        return b"\xff" * (width * height)
    return _encode_array(np.ones((height, width), dtype=np.float32), depth, width)


# The "I"/"F" image and the second one `.point()` builds from it, four bytes per
# pixel each, alive together with the "L" they narrow to. Flat rather than
# per-channel: the loop converts one channel at a time, so only one such pair
# exists at any moment however many channels the document stores. The
# retained "L" is counted with the other converted channels below rather than
# here.
_CONVERSION_TRANSIENT: int = 8

# `_remove_white_background()`, in bytes per pixel: the four bands `split()`
# hands back, the `ImageMath` expression promoting each of three to "I" at four
# bytes a pixel, the three "L" results, and the `merge()` that reassembles them.
# Rounded well up because PIL's buffers are C-side and the instrument that
# reads them is coarser than the one numpy gets.
_WHITE_BACKGROUND_TRANSIENT: int = 35
# The same for the `LA` result of a grayscale document, one colour band wide
# rather than three: two bands split, one promoted to "I", one "L" result, and
# the merge reassembling them.
_WHITE_BACKGROUND_TRANSIENT_1: int = 16

# PIL rounds each image up to its arena's block granularity, so the process grows
# by a little more than the bytes the images ask for. Every other term here
# counts requested bytes, as the numpy model does; this one covers the
# difference.
_ALLOCATOR_SLACK: int = 1

# Bytes live at the codec's own peak, as a multiple of the decompressed size.
# One step wider than the numpy path's table throughout, because this path asks
# `get_data()` to split the buffer per channel and the split is a second copy.
# RLE's per-row objects are not here: `decompress_row_peak_bytes()` counts them.
_DECOMPRESS_PEAK: dict[Compression, int] = {
    Compression.RAW: 2,
    Compression.RLE: 3,
    Compression.ZIP: 3,
    Compression.ZIP_WITH_PREDICTION: 4,
}


def _image_data_peak_bytes(
    psd: "PSDProtocol", channel: int | None, apply_icc: bool
) -> int:
    """Bytes :func:`convert_image_data_to_pil` allocates at its high-water mark.

    The counterpart to :func:`~psd_tools.api.numpy_io._image_data_peak_bytes`,
    and deliberately not the same model (#767). ``width * height * channels *
    4`` is a float32 plane, which is what the numpy path returns and what this
    one never holds: ``_create_image()`` yields "L", "P" or "1", and PIL stores
    a byte per pixel in all three. The 16- and 32-bit branches build an "I"/"F"
    image and then a second through ``.point()``, and anything whose alpha
    channel sends it through ``_remove_white_background()`` allocates more
    again, so the error runs in both directions and by different amounts.

    Phase-maxed like the numpy model, over the same three-stage shape:
    decompress, convert each channel, assemble. Every term is gated on the
    branch that allocates it -- indexed and multichannel documents take
    ``channels[0]`` and never merge, ``post_process()`` is a no-op without CMYK,
    a profile or an alpha channel, and the white background is removed only from
    an RGBA result. Ungated, those terms would make this *tighter* than a flat
    four-bytes-per-channel estimate on exactly the 8-bit documents it is meant
    to stop over-counting.

    PIL's buffers are C-side and invisible to ``tracemalloc``, so unlike the
    numpy model this is an analytic count of the images the path holds, with each
    phase measured in isolation rather than fitted to a whole-call figure -- a
    whole-call RSS delta cannot see a phase that reuses what the phase before it
    released. The same two exclusions apply as on the numpy side: per-object
    allocator overhead, and the RAW source buffer being counted even where
    ``get_data()`` would not re-allocate it.
    """
    pixels = psd.width * psd.height
    depth = psd.depth
    # Rounded up per row, as the format pads a 1-bit row to a byte boundary.
    source = ((psd.width * depth + 7) // 8) * psd.height * psd.channels
    conversion = _CONVERSION_TRANSIENT if depth in (16, 32) else 0
    codec = psd.low_level.image_data.compression
    # One pass decodes every channel: `height * channels` rows of the table.
    decompress = _DECOMPRESS_PEAK[codec] * source + decompress_row_peak_bytes(
        codec, psd.height * psd.channels
    )

    if channel is not None:
        # One `_create_image()` and no assembly: nothing is merged, there is no
        # alpha to put, and `_remove_white_background()` cannot fire on one band.
        return max(decompress, source + pixels * (1 + conversion))

    mode = get_pil_mode(psd.color_mode)
    bands = get_pil_channels(mode)
    alpha = has_transparency(psd)
    # Indexed and multichannel documents keep `channels[0]` and never merge.
    merged = (
        0 if psd.color_mode in (ColorMode.INDEXED, ColorMode.MULTICHANNEL) else bands
    )
    icc = apply_icc and Resource.ICC_PROFILE in psd.image_resources
    # A profile rewrites the image to RGB, so what `putalpha()` and the white
    # background see afterwards is not the mode the colour mode implies: a CMYK
    # or grayscale document with a profile *and* an alpha channel comes out RGBA
    # like any other, and is charged accordingly.
    final_bands = 3 if icc else bands
    widened = alpha and (icc or mode in ("RGB", "L"))
    # `post_process()`'s three widenings, whichever of them this document
    # reaches. They run in sequence and each frees what it replaced, so the
    # widest bounds the phase: the CMYK inversion is a second image of the same
    # mode; `_apply_icc()` holds its input alongside the RGB it writes;
    # `putalpha()` converts in place and holds the mode it is leaving alongside
    # the one it is building.
    post = max(
        bands if mode == "CMYK" else 0,
        bands + 3 if icc else 0,
        2 * final_bands + 1 if widened else 0,
    )
    # `_remove_white_background()` only ever sees what `putalpha()` has just
    # widened: an RGBA image from the RGB or ICC path, or the LA result a
    # grayscale document's own one-channel plane makes.
    white_background = 0
    if widened and (final_bands == 3 or psd.color_mode in _BACKGROUND_MODES):
        white_background = (
            _WHITE_BACKGROUND_TRANSIENT_1
            if final_bands == 1
            else _WHITE_BACKGROUND_TRANSIENT
        )

    # One narrow image per stored channel, held in `channels` to the end, and
    # the decompressed buffer it was built from, held just as long.
    retained = source + pixels * (psd.channels + _ALLOCATOR_SLACK)
    return max(
        decompress,
        retained + pixels * conversion,
        retained + pixels * (merged + post),
        retained + pixels * (merged + 1 + white_background),
    )


def convert_image_data_to_pil(
    psd: "PSDProtocol", channel: int | None, apply_icc: bool
) -> Image.Image | None:
    """Convert ImageData to PIL Image.

    :raises ValueError: If an invalid channel is specified
    """
    # The header's own channel count, with none of the corrections the numpy
    # path needs (:func:`~psd_tools.api.numpy_io._image_data_planes`), because
    # PIL allocates a plane per stored channel at every depth and mode. It sizes
    # nothing here -- `_image_data_peak_bytes()` does that -- but it still names
    # the shape the error message reports.
    check_pixel_size(
        psd.width,
        psd.height,
        psd.channels,
        max_alloc_bytes=psd._max_alloc_bytes,
        estimated_bytes=_image_data_peak_bytes(psd, channel, apply_icc),
        max_dimension=dimension_limit(psd.version),
    )

    if channel is not None and channel >= psd.channels:
        raise ValueError(
            f"Invalid channel specified: {channel} (max {psd.channels - 1})"
        )

    # Support alpha channel via ChannelID enum.
    if channel == ChannelID.TRANSPARENCY_MASK:
        channel = get_pil_channels(get_pil_mode(psd.color_mode))
        if channel >= psd.channels:
            return None

    alpha = None
    icc = None
    channel_data = psd.low_level.image_data.get_data(psd.low_level.header)
    size = (psd.width, psd.height)
    if channel is None:
        if not isinstance(channel_data, list):
            raise TypeError(
                f"Expected list of channel data, got {type(channel_data).__name__}"
            )
        channels = [_create_image(size, c, psd.depth) for c in channel_data]

        if has_transparency(psd):
            alpha = channels[get_transparency_index(psd)]

        if psd.color_mode == ColorMode.INDEXED:
            image = channels[0]
            image.putpalette(psd.low_level.color_mode_data.interleave())
        elif psd.color_mode == ColorMode.MULTICHANNEL:
            image = channels[0]  # Multi-channel mode is a collection of alpha.
        else:
            mode = get_pil_mode(psd.color_mode)
            image = Image.merge(mode, channels[: get_pil_channels(mode)])

        if apply_icc and (Resource.ICC_PROFILE in psd.image_resources):
            icc = psd.image_resources.get_data(Resource.ICC_PROFILE)
    else:
        if not isinstance(channel_data, list):
            raise TypeError(
                f"Expected list of channel data, got {type(channel_data).__name__}"
            )
        image = _create_image(size, channel_data[channel], psd.depth)

    if not image:
        return None

    image = post_process(image, alpha, icc)
    return _remove_white_background(image, psd.color_mode)


def _layer_peak_bytes(
    layer: "LayerProtocol", channel: int | None, apply_icc: bool
) -> tuple[int, int, int, int] | None:
    """``(width, height, planes, peak)`` for :func:`convert_layer_to_pil`.

    ``None`` where it reads nothing.

    The layer-scale counterpart of :func:`_image_data_peak_bytes`, over the same
    phases: decompress a channel, convert it, merge, post-process. ``planes`` is
    what the read stores -- one for a single channel, otherwise the colour
    channels and the alpha -- rather than the record's channel count.
    """
    psd = layer._psd
    # One decode per entry `_merge_channels()` iterates, each resolved to the
    # *last* record of its id as `_get_channel()` does, so a repeated id is
    # decoded once per repeat. An empty resolved entry decodes nothing.
    resolved: dict[int, ChannelData] = {
        i.id: c
        for i, c in zip(layer.low_level.channel_info, layer._channels, strict=False)
    }
    wanted: list[int]
    if channel is None:
        wanted = [i.id for i in layer.low_level.channel_info if i.id >= 0]
        wanted.append(ChannelID.TRANSPARENCY_MASK)
    else:
        wanted = [channel]
    reads = [resolved[i] for i in wanted if i in resolved and len(resolved[i].data) > 0]
    if channel in (ChannelID.USER_LAYER_MASK, ChannelID.REAL_USER_LAYER_MASK):
        if layer.mask is None:
            return None
        real = channel == ChannelID.REAL_USER_LAYER_MASK
        width = layer.mask.low_level.real_width if real else layer.mask.low_level.width
        height = (
            layer.mask.low_level.real_height if real else layer.mask.low_level.height
        )
    else:
        width, height = layer.width, layer.height
    if not reads or width < 1 or height < 1:
        return None

    pixels = width * height
    depth = psd.depth
    stored = len(reads)
    source = ((width * depth + 7) // 8) * height
    conversion = _CONVERSION_TRANSIENT if depth in (16, 32) else 0
    decompress = max(
        _DECOMPRESS_PEAK[c.compression] * source
        + decompress_row_peak_bytes(c.compression, height)
        for c in reads
    )
    retained = pixels * (stored + _ALLOCATOR_SLACK)
    phases = [
        pixels * (stored - 1) + decompress,
        retained + source + pixels * (1 + conversion),
    ]

    if channel is None:
        mode = get_pil_mode(psd.color_mode)
        bands = get_pil_channels(mode)
        icc = apply_icc and Resource.ICC_PROFILE in psd.image_resources
        final_bands = 3 if icc else bands
        has_alpha = (
            ChannelID.TRANSPARENCY_MASK in resolved
            and len(resolved[ChannelID.TRANSPARENCY_MASK].data) > 0
        )
        widened = has_alpha and (icc or mode in ("RGB", "L"))
        post = max(
            bands if mode == "CMYK" else 0,
            bands + 3 if icc else 0,
            2 * final_bands + 1 if widened else 0,
        )
        phases.append(retained + pixels * (bands + post))
    return width, height, stored, max(phases)


def convert_layer_to_pil(
    layer: "LayerProtocol", channel: int | None, apply_icc: bool
) -> Image.Image | None:
    """Convert Layer to PIL Image."""
    sized = _layer_peak_bytes(layer, channel, apply_icc)
    if sized is not None:
        width, height, planes, peak = sized
        check_pixel_size(
            width,
            height,
            planes,
            max_alloc_bytes=layer._psd._max_alloc_bytes,
            estimated_bytes=peak,
            warn=False,
            max_dimension=dimension_limit(layer._psd.version),
        )
    alpha = None
    icc = None
    image = None
    if channel is None:
        image = _merge_channels(layer)
        alpha = _get_channel(layer, ChannelID.TRANSPARENCY_MASK)
        if apply_icc and (Resource.ICC_PROFILE in layer._psd.image_resources):
            icc = layer._psd.image_resources.get_data(Resource.ICC_PROFILE)
    else:
        image = _get_channel(layer, channel)

    if not image or (channel is not None and channel < 0):
        return image  # Return None, alpha or mask.

    return post_process(image, alpha, icc)


def post_process(
    image: Image.Image,
    alpha: Image.Image | None,
    icc_profile: bytes | None = None,
) -> Image.Image:
    """Fix inverted CMYK, apply the ICC profile and attach the alpha channel."""
    # Fix inverted CMYK.
    if image.mode == "CMYK":
        image = ImageChops.invert(image)

    if icc_profile:
        image = _apply_icc(image, icc_profile)

    # In Pillow, alpha channel is only available in RGB or L.
    if alpha and image.mode in ("RGB", "L"):
        image.putalpha(alpha)
    return image


def _pattern_peak_bytes(
    width: int,
    height: int,
    written: int,
    depth: int,
    decompress: int,
    row_objects: int = 0,
) -> int:
    """Bytes :func:`convert_pattern_to_pil` holds at its high-water mark.

    Phase-maxed, with every written channel sized ``width`` x ``height``: the
    decode of one channel (``decompress`` times its source bytes, beside the
    "L" planes already built); that source beside one 16- or 32-bit conversion
    transient; and the merge and ``putalpha()`` widening, bounded by treating
    every written channel as a band. ``depth`` is the widest of the channels'
    ``depth`` (the decode) and ``pixel_depth`` (the conversion).

    ``row_objects`` is the per-row space the codec's payload multiple is not
    sized for, added by the caller from
    :func:`~psd_tools.compression.decompress_row_peak_bytes` for the channels
    it reads.
    """
    pixels = width * height
    source = ((width * depth + 7) // 8) * height
    conversion = _CONVERSION_TRANSIENT if depth >= 16 else 0
    return max(
        pixels * (written - 1) + decompress * source + row_objects,
        pixels * (written + _ALLOCATOR_SLACK) + source + pixels * conversion,
        pixels * (written + 3 * written + 1),
    )


def convert_pattern_to_pil(
    pattern: Pattern, max_alloc_bytes: AllocBudget | None = None
) -> Image.Image:
    """Convert Pattern to PIL Image.

    :raises ValueError: if the record's declared size exceeds the per-axis limit
        or *max_alloc_bytes* (default :data:`~psd_tools.api.utils.MAX_ALLOC_BYTES`).
    """
    mode = get_pil_mode(pattern.image_mode)
    # The order is different here.
    top, left, bottom, right = pattern.data.rectangle
    size = right - left, bottom - top
    written = [c for c in pattern.data.channels if c.is_written]
    # Both sizes are the file's: `get_data()` decompresses to the channel's own
    # rectangle, and `_create_image()` allocates the pattern's in full before it
    # looks at the data. The widest of them bounds the call.
    if written:
        width, height = size
        for c in written:
            if c.rectangle:
                width = max(width, c.rectangle[3] - c.rectangle[1])
                height = max(height, c.rectangle[2] - c.rectangle[0])
        check_pixel_size(
            width,
            height,
            len(written),
            max_alloc_bytes=max_alloc_bytes,
            estimated_bytes=_pattern_peak_bytes(
                width,
                height,
                len(written),
                max(max(c.depth or 8, c.pixel_depth or 8) for c in written),
                max(_DECOMPRESS_PEAK[c.compression] for c in written),
                row_objects=max(
                    decompress_row_peak_bytes(c.compression, height) for c in written
                ),
            ),
            warn=False,
        )
    channels = [
        _create_image(size, c.get_data() or b"", c.pixel_depth or 8).convert("L")
        for c in pattern.data.channels
        if c.is_written
    ]
    alpha = None
    channel_size = get_pil_channels(mode)
    if mode in ("RGB", "L") and len(channels) > channel_size:
        alpha = channels[channel_size]
    if mode == "P":
        image = channels[0]
        image.putpalette([x for rgb in pattern.color_table for x in rgb])
    else:
        image = Image.merge(mode, channels[:channel_size])

    return post_process(image, alpha, None)  # TODO: icc support?


def convert_thumbnail_to_pil(
    thumbnail: ThumbnailResource | ThumbnailResourceV4,
    max_alloc_bytes: AllocBudget | None = None,
) -> Image.Image:
    """Convert thumbnail resource."""
    if thumbnail.fmt == 0:
        # width/height are unvalidated header fields (GHSA-7m55-42q7-888r):
        # PIL allocates the full RGBX buffer before decoding thumbnail.data.
        check_pixel_size(
            thumbnail.width,
            thumbnail.height,
            4,
            max_alloc_bytes=max_alloc_bytes,
            estimated_bytes=thumbnail.width * thumbnail.height * 4,
        )
        try:
            image = Image.frombytes(
                "RGBX",
                (thumbnail.width, thumbnail.height),
                thumbnail.data,
                "raw",
                thumbnail._RAW_MODE,
                thumbnail.row,
            )
        except OverflowError as e:
            # Pillow takes the stride as a C int; the file field is unsigned.
            raise ValueError("Invalid thumbnail row: %d" % thumbnail.row) from e
    elif thumbnail.fmt == 1:
        with io.BytesIO(thumbnail.data) as f:
            # fmt == 1 is documented as JPEG (Adobe's kJpegRGB); restricting
            # Image.open() to that one format keeps every other registered
            # Pillow plugin from ever running against thumbnail.data. That
            # matters because some plugins decode pixels inside _open() itself
            # -- before any check below could run -- so checking the opened
            # image's own header is not enough on its own (GHSA-7m55-42q7-888r).
            try:
                image = Image.open(f, formats=["JPEG"])
            except Image.DecompressionBombError as e:
                # Pillow's own size limit, checked before check_pixel_size can run.
                raise ValueError(str(e)) from e
            # Pillow's C storage pads every pixel to 4 bytes except the
            # single-byte "1"/"L"/"P" modes -- measured directly across every
            # mode JPEG can decode to, since tobytes() strips that padding for
            # odd band counts (RGB serializes 3 bytes/pixel but is stored as
            # 4) and would silently undercount the real allocation.
            bytes_per_pixel = 1 if image.mode in ("1", "L", "P") else 4
            # The JPEG of a BGR thumbnail was encoded from BGR pixels. Swapping
            # them back takes a second image of the same size.
            swap = thumbnail._RAW_MODE == "BGR" and image.mode == "RGB"
            images = 2 if swap else 1
            check_pixel_size(
                image.width,
                image.height,
                bytes_per_pixel,
                max_alloc_bytes=max_alloc_bytes,
                estimated_bytes=image.width * image.height * bytes_per_pixel * images,
            )
            image.load()
            if swap:
                # Pasted in place to keep the format and info of the opened image.
                image.paste(image.convert("RGB", _SWAP_RED_AND_BLUE))
    else:
        raise ValueError("Unknown thumbnail format %d" % (thumbnail.fmt))
    return image


def _merge_channels(layer: "LayerProtocol") -> Image.Image | None:
    mode = get_pil_mode(layer._psd.color_mode)
    channel_images = [
        _get_channel(layer, info.id)
        for info in layer.low_level.channel_info
        if info.id >= 0
    ]
    if any(image is None for image in channel_images):
        return None
    channels = _check_channels(
        [img for img in channel_images if img is not None], layer._psd.color_mode
    )
    return Image.merge(mode, channels)  # type: ignore


def _get_channel(layer: "LayerProtocol", channel: int) -> Image.Image | None:
    if channel == ChannelID.USER_LAYER_MASK:
        if layer.mask is None:
            logger.debug("Layer has no mask.")
            return None
        width = layer.mask.low_level.width
        height = layer.mask.low_level.height
    elif channel == ChannelID.REAL_USER_LAYER_MASK:
        if layer.mask is None:
            logger.debug("Layer has no real mask.")
            return None
        width = layer.mask.low_level.real_width
        height = layer.mask.low_level.real_height
    else:
        width, height = layer.width, layer.height

    index = {info.id: i for i, info in enumerate(layer.low_level.channel_info)}
    if channel not in index:
        return None
    depth = layer._psd.depth
    channel_data = layer._channels[index[cast(ChannelID, channel)]]
    if width == 0 or height == 0 or len(channel_data.data) == 0:
        return None
    channel_bytes = channel_data.get_data(width, height, depth, layer._psd.version)
    return _create_image((width, height), channel_bytes, depth)


def _create_image(size: tuple[int, int], data: bytes, depth: int) -> Image.Image:
    if depth == 8:
        return Image.frombytes("L", size, data, "raw")
    elif depth == 16:
        image = Image.frombytes("I", size, data, "raw", "I;16B")
        return image.point(lambda x: x * (1.0 / 256.0)).convert("L")
    elif depth == 32:
        image = Image.frombytes("F", size, data, "raw", "F;32BF")
        # TODO: Check grayscale range.
        return image.point(lambda x: x * (256.0)).convert("L")
    elif depth == 1:
        return Image.frombytes("1", size, data, "raw", "1;I")
    else:
        raise ValueError(f"Unsupported depth: {depth:g}")


def _check_channels(
    channels: list[Image.Image], color_mode: ColorMode
) -> list[Image.Image]:
    expected_channels = ColorMode.channels(color_mode)
    if len(channels) > expected_channels:
        # Seems possible when FilterMask is attached.
        logger.debug(
            f"Channels mismatch: expected {expected_channels:g} != given {len(channels):g}"
        )
        channels = channels[:expected_channels]
    elif len(channels) < expected_channels:
        raise ValueError(
            f"Channels mismatch: expected {expected_channels:g} != given {len(channels):g}"
        )
    return channels


def _apply_icc(image: Image.Image, icc_profile: bytes) -> Image.Image:
    """Apply ICC Color profile."""
    try:
        from PIL import ImageCms  # noqa: PLC0415
    except ImportError:
        logger.warning("ICC profile found but not supported. Install little-cms.")
        return image

    try:
        with io.BytesIO(icc_profile) as f:
            in_profile = ImageCms.ImageCmsProfile(f)
        out_profile = ImageCms.createProfile("sRGB")

        alpha = None
        if image.mode in ("RGBA", "LA"):
            alpha = image.getchannel("A")

        working_image = (
            image
            if not has_alpha_band(image)
            else image.convert(image.mode.replace("A", ""))
        )

        result = ImageCms.profileToProfile(
            working_image, in_profile, out_profile, outputMode="RGB"
        )

    except ImageCms.PyCMSError as e:
        logger.error(f"Failed to apply ICC profile: {e}")
        return image

    if result is None:
        logger.error("Failed to apply ICC profile.")
        return image

    if alpha is not None:
        result.putalpha(alpha)

    logger.debug(f"input mode: {image.mode}, output mode: {result.mode}")
    return result


def _remove_white_background(image: Image.Image, color_mode: ColorMode) -> Image.Image:
    """Remove white background in the preview image.

    An ``RGBA`` image has come through the RGB or ICC path, whose preview
    convention the fixtures settle. An ``LA`` one is the document's own
    one-channel plane: grayscale is stored over white (``gray0.psd`` is white at
    every transparent pixel), while duotone shares that PIL mode without an
    equivalent to read (#868).
    """
    if image.mode == "RGBA" or (image.mode == "LA" and color_mode in _BACKGROUND_MODES):
        bands = image.split()
        a = bands[-1]
        color = [
            ImageMath.lambda_eval(
                lambda args: args["convert"](
                    args["float"](args["x"] + args["a"] - 255)
                    * 255.0
                    / args["float"](args["max"](args["a"], 1))
                    * args["float"](args["min"](args["a"], 1))
                    + args["float"](args["x"])
                    * args["float"](1 - args["min"](args["a"], 1)),
                    "L",
                ),
                x=x,
                a=a,
            )
            for x in bands[:-1]
        ]
        return Image.merge(bands=[*color, a], mode=image.mode)

    return image
