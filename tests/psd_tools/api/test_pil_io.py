import logging
import os
import zlib

import pytest
from PIL import Image, ImageCms

from psd_tools.api import pil_io, utils
from psd_tools.api.psd_image import PSDImage
from psd_tools.compression import decompress_row_peak_bytes
from psd_tools.constants import ColorMode, Compression, Resource
from psd_tools.psd.image_resources import ImageResource
from psd_tools.psd.patterns import Pattern

from ..utils import TEST_ROOT, full_name
from .test_numpy_io import _forged_pattern, _forged_pattern_of_size

logger = logging.getLogger(__name__)


@pytest.mark.parametrize(
    "mode",
    [
        "L",
        "LA",
        "RGB",
        "RGBA",
        "CMYK",
        "CMYKA",
        "LAB",
        "1",
        "P",
    ],
)
def test_get_color_mode(mode: str) -> None:
    assert isinstance(pil_io.get_color_mode(mode), ColorMode)


@pytest.mark.parametrize(
    "mode, alpha, expected",
    [
        (ColorMode.BITMAP, False, "1"),
        (ColorMode.GRAYSCALE, False, "L"),
        (ColorMode.GRAYSCALE, True, "LA"),
        (ColorMode.RGB, False, "RGB"),
        (ColorMode.RGB, True, "RGBA"),
        (ColorMode.CMYK, False, "CMYK"),
        (ColorMode.CMYK, True, "CMYK"),  # CMYK with alpha is not supported.
        (ColorMode.LAB, False, "LAB"),
    ],
)
def test_get_pil_mode(mode: ColorMode, alpha: bool, expected: str) -> None:
    assert pil_io.get_pil_mode(mode, alpha) == expected


def test_convert_pattern_to_pil() -> None:
    filepath = os.path.join(TEST_ROOT, "tagged_blocks", "Patt_1.dat")
    with open(filepath, "rb") as f:
        pattern = Pattern.read(f)

    assert pil_io.convert_pattern_to_pil(pattern)


def _pattern_with_declared_size(side: int, depth: int = 8) -> Pattern:
    """A pattern whose channels hold 8x8 of real data under a ``side`` square."""
    pattern = _forged_pattern(8, Compression.RAW)
    for c in pattern.data.channels:
        if c.is_written:
            c.depth = c.pixel_depth = depth
            c.data = b"\x00" * (8 * 8 * depth // 8)
    pattern.data.rectangle = (0, 0, side, side)
    return pattern


def test_a_declared_pattern_size_is_checked_before_the_allocation() -> None:
    pattern = _pattern_with_declared_size(20000)
    with pytest.raises(ValueError, match="over the configured budget"):
        pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=1 << 20)


def test_a_declared_pattern_axis_past_the_limit_is_rejected() -> None:
    pattern = _pattern_with_declared_size(utils.MAX_DIMENSION_PSD + 1)
    with pytest.raises(ValueError, match="per axis"):
        pil_io.convert_pattern_to_pil(pattern)


def test_the_pattern_budget_is_the_modelled_peak() -> None:
    pattern = _pattern_with_declared_size(8)
    written = sum(1 for c in pattern.data.channels if c.is_written)
    peak = pil_io._pattern_peak_bytes(8, 8, written, 8, 1)

    assert pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=peak)
    with pytest.raises(ValueError, match="over the configured budget"):
        pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=peak - 1)


def test_a_tall_narrow_pattern_is_charged_its_decoded_rows() -> None:
    """The PIL pattern guard includes what one object per row costs.

    A one-pixel-wide body sizes the codec's payload multiple at a fraction of
    what the decode allocates, so a budget set at that estimate alone has to be
    refused rather than admitted.
    """
    rows = 20000
    pattern = _forged_pattern_of_size(1, rows, Compression.RLE)
    written = sum(1 for c in pattern.data.channels if c.is_written)
    payload_only = pil_io._pattern_peak_bytes(
        1, rows, written, 8, pil_io._DECOMPRESS_PEAK[Compression.RLE]
    )
    with pytest.raises(ValueError, match="over the configured budget"):
        pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=payload_only)

    charged = payload_only + decompress_row_peak_bytes(Compression.RLE, rows)
    assert pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=charged)


def test_a_pattern_is_charged_its_decompression_phase() -> None:
    side = 1000
    pixels = side * side
    # One 32-bit prediction channel decodes at 4x its 4 bytes per pixel.
    predicted = pil_io._pattern_peak_bytes(
        side, side, 1, 32, pil_io._DECOMPRESS_PEAK[Compression.ZIP_WITH_PREDICTION]
    )
    assert predicted >= 16 * pixels
    assert predicted > pil_io._pattern_peak_bytes(side, side, 1, 8, 1)


def test_a_declared_channel_size_is_checked_before_the_decompress() -> None:
    pattern = _pattern_with_declared_size(8)
    for c in pattern.data.channels:
        if c.is_written:
            c.rectangle = (0, 0, 20000, 20000)
            c.compression = Compression.ZIP
            c.data = zlib.compress(b"\x00" * 64)
    with pytest.raises(ValueError, match="over the configured budget"):
        pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=1 << 20)


def test_apply_icc_profile() -> None:
    filepath = full_name("colorprofiles/north_america_newspaper.psd")
    psd = PSDImage.open(filepath)
    no_icc = psd.topil(apply_icc=False)
    with_icc = psd.topil(apply_icc=True)
    assert no_icc is not None
    assert with_icc is not None
    assert no_icc.getextrema() != with_icc.getextrema()


def test_apply_icc_profile_of_a_lab_document() -> None:
    psd = PSDImage.open(full_name("colormodes/4x4_8bit_lab.psd"))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB"))
    psd.image_resources[Resource.ICC_PROFILE] = ImageResource(
        key=Resource.ICC_PROFILE, data=profile.tobytes()
    )
    no_icc = psd.topil(apply_icc=False)
    with_icc = psd.topil(apply_icc=True)
    assert no_icc is not None and no_icc.mode == "LAB"
    assert with_icc is not None and with_icc.mode == "RGB"
    assert with_icc.tobytes() == no_icc.convert("RGB").tobytes()


def test_a_pattern_is_charged_the_decode_depth_when_the_depths_disagree() -> None:
    pattern = _pattern_with_declared_size(8)
    for c in pattern.data.channels:
        if c.is_written:
            c.depth, c.pixel_depth = 32, 8
            c.compression = Compression.ZIP_WITH_PREDICTION
    written = sum(1 for c in pattern.data.channels if c.is_written)
    narrow = pil_io._pattern_peak_bytes(8, 8, written, 8, 4)

    with pytest.raises(ValueError, match="over the configured budget"):
        pil_io.convert_pattern_to_pil(pattern, max_alloc_bytes=narrow)


def test_an_unsupported_depth_does_not_hide_the_conversion_transient() -> None:
    sixteen = pil_io._pattern_peak_bytes(8, 8, 1, 16, 1)
    assert pil_io._pattern_peak_bytes(8, 8, 1, 17, 1) >= sixteen


@pytest.mark.parametrize("force", [False, True])
def test_composite_of_a_lab_document_with_a_profile_keeps_alpha(force: bool) -> None:
    pytest.importorskip("aggdraw")
    psd = PSDImage.new("LAB", (2, 2))
    psd.create_pixel_layer(Image.new("RGBA", (2, 2), (255, 0, 0, 128)))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB"))
    psd.image_resources[Resource.ICC_PROFILE] = ImageResource(
        key=Resource.ICC_PROFILE, data=profile.tobytes()
    )
    image = psd.composite(ignore_preview=True, force=force)
    assert image.mode == "RGBA"
    assert image.getchannel("A").getextrema() == (128, 128)
