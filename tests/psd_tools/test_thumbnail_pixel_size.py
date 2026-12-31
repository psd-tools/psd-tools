"""Regression tests for GHSA-7m55-42q7-888r.

ThumbnailResource.read() takes width/height straight from the thumbnail
image-resource header, with no comparison against the resource's own byte
length. convert_thumbnail_to_pil() then fed those dimensions straight to
Image.frombytes(), which allocates the full output buffer before decoding
any pixel data -- the same allocation-from-unvalidated-header-dimensions
class as GHSA-8q6g-vjhf-jp8m (see test_pixel_size.py), just in a parser path
that guard never covered.
"""

import io
import struct
from typing import Any

import pytest
from PIL import Image, UnidentifiedImageError

from psd_tools import PSDImage
from psd_tools.api.pil_io import convert_thumbnail_to_pil
from psd_tools.api.utils import MAX_DIMENSION_PSD
from psd_tools.constants import Resource
from psd_tools.psd.image_resources import ThumbnailResource, ThumbnailResourceV4


def _build_jpeg_bytes(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def _build_image_bytes(mode: str, color: Any, fmt: str, size: tuple = (4, 2)) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format=fmt)
    return buf.getvalue()


def _build_psd_with_thumbnail(
    width: int,
    height: int,
    data: bytes = b"",
    resource_id: int = Resource.THUMBNAIL_RESOURCE,
) -> io.BytesIO:
    """Return a minimal structurally valid PSD carrying one thumbnail resource.

    The canvas itself is a trivial 1x1 RGB image; only the thumbnail resource's
    declared width/height are under test.
    """
    payload = struct.pack(">6I2H", 0, width, height, 0, len(data), len(data), 24, 1)
    payload += data
    block = struct.pack(">4sH", b"8BIM", resource_id) + b"\x00\x00"
    block += struct.pack(">I", len(payload)) + payload
    resources = struct.pack(">I", len(block)) + block

    buf = io.BytesIO()
    # File header: signature, version, 6-byte reserved, channels, height,
    # width, depth, color_mode (RGB = 3).
    buf.write(struct.pack(">4sH6xHIIHH", b"8BPS", 1, 3, 1, 1, 8, 3))
    buf.write(struct.pack(">I", 0))  # color mode data length
    buf.write(resources)
    buf.write(struct.pack(">I", 0))  # layer and mask info length
    buf.write(struct.pack(">H", 0))  # image data: compression = raw
    buf.write(b"\x00" * 3)  # 1x1x3 image data
    buf.seek(0)
    return buf


# width/height are a raw uint32 each, independent of the file's own size, so
# a tiny file can declare a value MAX_DIMENSION_PSD must reject.
_OVER_SPEC = MAX_DIMENSION_PSD + 1


@pytest.mark.parametrize(
    "resource_id", [Resource.THUMBNAIL_RESOURCE, Resource.THUMBNAIL_RESOURCE_PS4]
)
def test_thumbnail_raises_when_exceeds_spec(resource_id: int) -> None:
    """thumbnail() must raise ValueError when either axis exceeds the spec.

    Parametrized over both resource IDs: THUMBNAIL_RESOURCE_PS4 parses into a
    ThumbnailResourceV4, a separate class sharing the same converter.
    """
    psd = PSDImage.open(
        _build_psd_with_thumbnail(_OVER_SPEC, 1, resource_id=resource_id)
    )
    with pytest.raises(ValueError, match="exceeds"):
        psd.thumbnail()


def test_thumbnail_open_does_not_raise_for_out_of_spec_dimensions() -> None:
    """Parsing the file structure must succeed; the guard only fires on convert."""
    psd = PSDImage.open(_build_psd_with_thumbnail(_OVER_SPEC, _OVER_SPEC))
    assert psd.has_thumbnail() is True


def test_thumbnail_byte_budget_raises_when_set() -> None:
    """A within-spec but oversized thumbnail is still bounded by max_alloc_bytes."""
    # 25,000 x 25,000 x 4 bytes/px ~= 2.5 GB, within MAX_DIMENSION_PSD.
    psd = PSDImage.open(
        _build_psd_with_thumbnail(25_000, 25_000), max_alloc_bytes=10_000_000
    )
    with pytest.raises(ValueError, match="configured budget"):
        psd.thumbnail()


def test_thumbnail_default_byte_budget_admits_small_thumbnail() -> None:
    """With no max_alloc_bytes set, a normal small thumbnail is unaffected."""
    data = bytes(range(24))  # 4x2 RGB, row = 4*3 = 12
    psd = PSDImage.open(_build_psd_with_thumbnail(4, 2, data=data))
    assert psd._max_alloc_bytes is None
    image = psd.thumbnail()
    assert image is not None and image.size == (4, 2)


def test_convert_thumbnail_to_pil_raises_before_allocating() -> None:
    """The guard runs on the ThumbnailResource fields directly, unit-level."""
    thumb = ThumbnailResource(
        fmt=0, width=_OVER_SPEC, height=1, row=0, total_size=0, bits=24, planes=1
    )
    with pytest.raises(ValueError, match="exceeds"):
        convert_thumbnail_to_pil(thumb)


def test_convert_thumbnail_to_pil_honours_max_alloc_bytes() -> None:
    """A caller-supplied budget is enforced even for a within-spec thumbnail."""
    thumb = ThumbnailResource(
        fmt=0, width=20_000, height=20_000, row=0, total_size=0, bits=24, planes=1
    )
    with pytest.raises(ValueError, match="configured budget"):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=10_000_000)


def test_convert_thumbnail_to_pil_still_decodes_a_legitimate_thumbnail() -> None:
    """The guard must not reject a correctly sized raw RGBX thumbnail."""
    data = bytes(range(24))  # 4x2 RGB, row = 4*3 = 12
    thumb = ThumbnailResource(
        fmt=0, width=4, height=2, row=12, total_size=24, bits=24, planes=1, data=data
    )
    image = convert_thumbnail_to_pil(thumb)
    assert image.size == (4, 2)
    assert image.mode == "RGBX"


def test_convert_thumbnail_to_pil_exact_byte_budget_boundary() -> None:
    """The RGBX estimate must be exactly width*height*4, not some other multiplier.

    A 4x2 thumbnail decodes to a 32-byte RGBX buffer (4*2*4); a budget one
    byte under that must reject it and the exact budget must allow it.
    """
    data = bytes(range(24))  # 4x2 RGB, row = 4*3 = 12
    thumb = ThumbnailResource(
        fmt=0, width=4, height=2, row=12, total_size=24, bits=24, planes=1, data=data
    )
    with pytest.raises(ValueError, match="configured budget"):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=31)
    image = convert_thumbnail_to_pil(thumb, max_alloc_bytes=32)
    assert image.size == (4, 2)


def test_convert_thumbnail_to_pil_jpeg_honours_max_alloc_bytes() -> None:
    """A JPEG thumbnail is bounded by the embedded image's own dimensions."""
    jpeg = _build_jpeg_bytes(200, 200)  # 200*200*4 = 160,000 bytes allocated
    thumb = ThumbnailResource(
        fmt=1,
        width=0,
        height=0,
        row=0,
        total_size=len(jpeg),
        bits=24,
        planes=1,
        data=jpeg,
    )
    with pytest.raises(ValueError, match="configured budget"):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=1_000)


def test_convert_thumbnail_to_pil_jpeg_still_decodes_a_legitimate_thumbnail() -> None:
    """The JPEG guard must not reject a normal small embedded thumbnail."""
    jpeg = _build_jpeg_bytes(4, 2)
    thumb = ThumbnailResource(
        fmt=1,
        width=0,
        height=0,
        row=0,
        total_size=len(jpeg),
        bits=24,
        planes=1,
        data=jpeg,
    )
    image = convert_thumbnail_to_pil(thumb)
    assert image.size == (4, 2)


def test_convert_thumbnail_to_pil_jpeg_rgb_budget_matches_internal_storage() -> None:
    """RGB serializes to 3 bytes/px, but the real allocation is 4."""
    jpeg = _build_jpeg_bytes(4, 2)  # 4x2 RGB -> 8 px * 4 bytes = 32 bytes real
    thumb = ThumbnailResource(
        fmt=1,
        width=0,
        height=0,
        row=0,
        total_size=len(jpeg),
        bits=24,
        planes=1,
        data=jpeg,
    )
    with pytest.raises(ValueError, match="configured budget"):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=31)
    image = convert_thumbnail_to_pil(thumb, max_alloc_bytes=32)
    assert image.size == (4, 2)


def test_convert_thumbnail_to_pil_jpeg_grayscale_budget_matches_pixel_size() -> None:
    """A grayscale JPEG (1 byte/px) is bounded by its own multiplier, not RGB's 4."""
    jpeg = _build_image_bytes("L", 128, "JPEG")
    thumb = ThumbnailResource(
        fmt=1,
        width=0,
        height=0,
        row=0,
        total_size=len(jpeg),
        bits=24,
        planes=1,
        data=jpeg,
    )
    with pytest.raises(ValueError, match="configured budget"):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=7)
    image = convert_thumbnail_to_pil(thumb, max_alloc_bytes=8)
    assert image.size == (4, 2)


@pytest.mark.parametrize(
    "mode, color, budget",
    [
        ("RGB", (10, 20, 30), 64),  # 8 px * 4 bytes, twice for the channel swap
        ("L", 128, 8),
        ("CMYK", (10, 20, 30, 40), 32),
    ],
)
def test_convert_photoshop4_jpeg_thumbnail_budget_boundary(
    mode: str, color: Any, budget: int
) -> None:
    """Only an RGB JPEG is swapped, which holds a second image of the same size."""
    thumb = ThumbnailResourceV4(fmt=1, data=_build_image_bytes(mode, color, "JPEG"))
    with pytest.raises(ValueError, match="configured budget"):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=budget - 1)
    image = convert_thumbnail_to_pil(thumb, max_alloc_bytes=budget)
    assert (image.mode, image.size) == (mode, (4, 2))


def test_convert_thumbnail_to_pil_jpeg_rejects_non_jpeg_payloads() -> None:
    """A non-JPEG payload (ICO decodes pixels inside its own _open()) is rejected outright."""
    ico = _build_image_bytes("RGBA", (1, 2, 3, 4), "ICO", size=(16, 16))
    thumb = ThumbnailResource(
        fmt=1,
        width=0,
        height=0,
        row=0,
        total_size=len(ico),
        bits=24,
        planes=1,
        data=ico,
    )
    with pytest.raises(UnidentifiedImageError):
        convert_thumbnail_to_pil(thumb, max_alloc_bytes=1)


def test_convert_thumbnail_to_pil_rejects_row_beyond_c_int() -> None:
    thumb = ThumbnailResource(
        fmt=0, width=1, height=1, row=2**31, total_size=4, bits=24, planes=1
    )
    with pytest.raises(ValueError, match="Invalid thumbnail row"):
        convert_thumbnail_to_pil(thumb)


def test_convert_thumbnail_to_pil_jpeg_over_pillow_limit_raises_value_error() -> None:
    """A forged JPEG header above Pillow's decompression bomb limit."""
    jpeg = (
        b"\xff\xd8"
        + b"\xff\xc0\x00\x11\x08"
        + struct.pack(">HH", 20_000, 20_000)
        + b"\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
        + b"\xff\xda\x00\x0c\x03\x01\x00\x02\x00\x03\x00\x00\x3f\x00"
        + b"\xff\xd9"
    )
    thumb = ThumbnailResource(
        fmt=1,
        width=0,
        height=0,
        row=0,
        total_size=len(jpeg),
        bits=24,
        planes=1,
        data=jpeg,
    )
    with pytest.raises(ValueError, match="decompression bomb"):
        convert_thumbnail_to_pil(thumb)
