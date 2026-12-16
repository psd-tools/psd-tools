import io
import logging
import os
import tracemalloc
from collections.abc import Sequence

import numpy as np
import pytest

from psd_tools.api import numpy_io, utils
from psd_tools.api.psd_image import PSDImage
from psd_tools.compression import decompress_row_peak_bytes
from psd_tools.constants import ColorMode, Compression, Resource, Tag
from psd_tools.psd.patterns import (
    Pattern,
    VirtualMemoryArray,
    VirtualMemoryArrayList,
)
from psd_tools.terminology import Key

from ..test_pixel_size import _forge
from ..utils import TEST_ROOT, full_name

logger = logging.getLogger(__name__)


@pytest.mark.parametrize("filename", ["Patt_1.dat", "Patt_2.dat"])
def test_get_pattern(filename: str) -> None:
    filepath = os.path.join(TEST_ROOT, "tagged_blocks", filename)
    with open(filepath, "rb") as f:
        pattern = Pattern.read(f)

    assert isinstance(numpy_io.get_pattern(pattern), np.ndarray)


def _slotted_pattern(color_mode: ColorMode, written: Sequence[int], slots: int = 26):
    """A pattern whose *written* slots hold a 1x1 plane and the rest nothing."""
    channels = [VirtualMemoryArray(is_written=0) for _ in range(slots)]
    for index in written:
        channels[index] = VirtualMemoryArray(
            is_written=1,
            depth=8,
            rectangle=(0, 0, 1, 1),
            pixel_depth=8,
            compression=Compression.RAW,
            data=b"\xff",
        )
    return Pattern(
        image_mode=color_mode,
        point=(1, 1),
        data=VirtualMemoryArrayList(rectangle=(0, 0, 1, 1), channels=channels),
    )


@pytest.mark.parametrize(
    ("color_mode", "written", "expected"),
    [
        # The three layouts Photoshop 2026 ships in Presets/Patterns/*.pat.
        (ColorMode.RGB, (0, 1, 2), 3),
        (ColorMode.RGB, (0, 1, 2, 25), 3),
        (ColorMode.GRAYSCALE, (0,), 1),
        # The same layouts under multichannel, whose count no constant fixes:
        # its EXPECTED_CHANNELS entry is the format's 64-channel maximum, so a
        # mode-keyed split could never fire at all (#741).
        (ColorMode.MULTICHANNEL, (0, 1, 2), 3),
        (ColorMode.MULTICHANNEL, (0, 1, 2, 25), 3),
        (ColorMode.MULTICHANNEL, (0, 25), 1),
        # Where the mode's constant and the slot layout agree, so a mode-keyed
        # rule and a slot-keyed one give the same count.
        (ColorMode.CMYK, (0, 1, 2, 3, 25), 4),
        # One colour plane and an alpha, under modes whose constant is wider
        # than that. A mode-keyed rule comparing 2 against 3 splits nothing
        # here either, so multichannel is not the only mode that needs the
        # slot layout -- it is just the only one whose constant is
        # unreachable.
        (ColorMode.RGB, (0, 25), 1),
        (ColorMode.INDEXED, (0, 25), 1),
    ],
)
def test_get_pattern_color_channels(
    color_mode: ColorMode, written: tuple, expected: int
) -> None:
    """The color count is the written slots in the color region, mode aside.

    ``len(channels) - 2`` slots are color -- 24 as Photoshop writes them,
    regardless of how many the pattern uses -- and the last of the remaining
    two carries transparency.
    """
    pattern = _slotted_pattern(color_mode, written)

    count = numpy_io.get_pattern_color_channels(pattern)

    assert count == expected
    # What the callers do with the count: everything past it is taken as the
    # alpha in one slice, so the split has to leave one trailing plane or none.
    # A count that stranded a color plane on the far side would pass the
    # equality above and still hand the canvas a plane of the wrong kind.
    assert numpy_io.get_pattern(pattern).shape[2] - count in (0, 1)


def test_an_indexed_pattern_is_read_through_its_color_table() -> None:
    pattern = _slotted_pattern(ColorMode.INDEXED, (0, 25))
    # Index 255 is the stored plane; it maps to a colour no grey ramp gives.
    pattern.color_table = [(i, 0, 0) for i in range(255)] + [(10, 200, 30)]

    pixels = numpy_io.get_pattern(pattern)

    assert pixels.shape == (1, 1, 4)
    np.testing.assert_allclose(pixels[0, 0], [10 / 255, 200 / 255, 30 / 255, 1.0])
    assert numpy_io.get_pattern_color_channels(pattern) == 3


def test_a_pattern_without_a_color_table_is_read_as_stored() -> None:
    pattern = _slotted_pattern(ColorMode.RGB, (0, 1, 2, 25))
    pattern.color_table = None  # type: ignore[assignment]

    assert numpy_io.get_pattern(pattern).shape == (1, 1, 4)


def _sized_pattern(color_mode: ColorMode, size: int = 100) -> Pattern:
    plane = VirtualMemoryArray(
        is_written=1,
        depth=8,
        rectangle=(0, 0, size, size),
        pixel_depth=8,
        compression=Compression.RAW,
        data=bytes(size * size),
    )
    channels = [VirtualMemoryArray(is_written=0) for _ in range(26)]
    channels[0] = channels[25] = plane
    pattern = Pattern(
        image_mode=color_mode,
        point=(size, size),
        data=VirtualMemoryArrayList(rectangle=(0, 0, size, size), channels=channels),
    )
    if color_mode == ColorMode.INDEXED:
        pattern.color_table = [(i, i, i) for i in range(256)]
    return pattern


def _fits(pattern: Pattern, budget: int) -> bool:
    try:
        numpy_io.get_pattern(pattern, budget)
    except ValueError:
        return False
    return True


def test_the_palette_expansion_is_held_to_the_allocation_budget() -> None:
    # The least budget the stored planes decode in is too little to expand them.
    low, high = 1, 1 << 30
    while low < high:
        middle = (low + high) // 2
        if _fits(_sized_pattern(ColorMode.RGB), middle):
            high = middle
        else:
            low = middle + 1

    assert _fits(_sized_pattern(ColorMode.RGB), low)
    assert not _fits(_sized_pattern(ColorMode.INDEXED), low)


@pytest.mark.parametrize("written", [(25,), (24, 25)])
def test_get_pattern_color_channels_degrades_without_a_color_slot(
    written: tuple,
) -> None:
    """Nothing in the color slots says nothing about where the boundary is.

    Rather than split at zero and hand back an empty color array, take every
    written plane as color: a pattern rendered without its alpha is worth more
    than one that cannot be read at all.
    """
    pattern = _slotted_pattern(ColorMode.MULTICHANNEL, written)

    count = numpy_io.get_pattern_color_channels(pattern)

    assert count == len(written)
    assert count == numpy_io.get_pattern(pattern).shape[2]


@pytest.mark.parametrize(
    "colormode, depth",
    [
        ("bitmap", 1),
        ("cmyk", 8),
        ("duotone", 8),
        ("grayscale", 8),
        ("index_color", 8),
        ("rgb", 8),
        ("rgba", 8),
        ("lab", 8),
        ("multichannel", 16),
        # Depth 32 earns its place in this sweep (#738): it is the one branch
        # of `_parse_array` that does no rescaling, so it is the one that can
        # hand back the raw buffer's dtype and mutability.
        ("grayscale", 32),
        ("rgb", 32),
    ],
)
def test_numpy_colormodes(colormode: str, depth: int) -> None:
    filename = f"colormodes/4x4_{depth:g}bit_{colormode}.psd"
    psd = PSDImage.open(full_name(filename))
    array = psd.numpy()
    assert isinstance(array, np.ndarray)
    _assert_array_contract(array)
    for layer in psd:
        layer_array = layer.numpy()
        assert isinstance(layer_array, (np.ndarray, type(None)))
        if layer_array is not None:
            _assert_array_contract(layer_array)


def _assert_array_contract(array: np.ndarray) -> None:
    """What every depth returns, depth 32 included (#738).

    Native ``float32`` and writeable. The other three branches get both for
    free from the ``.astype()`` their rescaling needs; 32-bit data needs no
    rescaling, so handing it back as ``np.frombuffer`` produces it gives a
    read-only view carrying the file's big-endian dtype.
    """
    assert array.dtype == np.float32, array.dtype
    assert array.dtype.byteorder in ("=", "|"), array.dtype.byteorder
    assert array.flags.writeable


@pytest.mark.parametrize("filename", ["transparentbg.psd", "transparentbg.psb"])
def test_numpy_reads_a_32bit_document_with_transparency(filename: str) -> None:
    """``numpy()`` on an ordinary Photoshop file shape (#738).

    ``_remove_background()`` un-premultiplies the merged preview in place, and
    it is reached only for RGB with a transparency channel -- so a read-only
    depth-32 array raises ``assignment destination is read-only`` there and
    nowhere else. These two shipped fixtures are the corpus's cases.
    """
    psd = PSDImage.open(full_name(filename))
    assert (psd.depth, psd.color_mode, psd.channels) == (32, ColorMode.RGB, 4)

    array = psd.numpy()  # raises ValueError where the array is read-only
    _assert_array_contract(array)
    assert array.shape == (psd.height, psd.width, 4)
    assert psd.numpy("color").shape == (psd.height, psd.width, 3)
    assert psd.numpy("shape").shape == (psd.height, psd.width, 1)

    # Not merely non-raising: where the preview is opaque there is nothing to
    # un-premultiply, so the colour has to agree with `topil()`, which reaches
    # the same pixels by the `Image.frombytes` path.
    preview = np.asarray(psd.topil()).astype(np.float32) / 255.0
    opaque = array[:, :, 3] > 0.999
    assert opaque.any()
    assert np.abs(array[:, :, :3][opaque] - preview[:, :, :3][opaque]).max() == 0.0


def test_parse_array_does_not_alias_its_input() -> None:
    """The mutability half, at the unit rather than the document level.

    Writing into what ``_parse_array`` returns must not reach back into the
    caller's buffer. A ``bytearray`` is used because the read-only-ness of the
    ``bytes`` real callers pass would hide an alias: over a mutable buffer
    ``np.frombuffer`` yields a *writeable* view, so the alias is silent
    corruption rather than a raise.
    """
    source = bytearray(np.arange(4, dtype=">f4").tobytes())
    parsed = numpy_io._parse_array(source, 32, 4)
    assert np.array_equal(parsed, np.arange(4, dtype=np.float32))
    parsed[0] = 99.0
    assert bytearray(np.arange(4, dtype=">f4").tobytes()) == source


def _forged_pattern_of_size(
    width: int, height: int, compression: Compression
) -> Pattern:
    """The fixture's pattern, every written channel re-declared *width* x *height*."""
    psd = PSDImage.open(full_name("layers-minimal/pattern-fill.psd"))
    desc = psd[0].tagged_blocks.get_data(Tag.PATTERN_FILL_SETTING)
    pattern = psd._get_pattern(desc[b"Ptrn"][Key.ID].value.rstrip("\x00"))
    assert pattern is not None
    for c in pattern.data.channels:
        if c.is_written:
            c.rectangle = (0, 0, height, width)
            c.compression = compression
            c.data = b"\x00" * (2 * height)
    pattern.data.rectangle = (0, 0, height, width)
    return pattern


def _forged_pattern(side: int, compression: Compression) -> Pattern:
    """The fixture's pattern, every written channel re-declared ``side`` square."""
    return _forged_pattern_of_size(side, side, compression)


def _rle_peak(side: int, planes: int) -> int:
    return numpy_io._layer_read_peak_bytes(
        side, side, 8, planes, numpy_io._DECOMPRESS_PEAK[Compression.RLE]
    )


def test_a_forged_pattern_size_is_checked_before_the_decode() -> None:
    side = 1000
    pattern = _forged_pattern(side, Compression.RLE)
    planes = sum(1 for c in pattern.data.channels if c.is_written)
    peak = _rle_peak(side, planes)

    assert numpy_io.get_pattern(pattern, peak).shape == (side, side, planes)
    with pytest.raises(ValueError, match="over the configured budget"):
        numpy_io.get_pattern(pattern, peak - 1)


def test_a_forged_pattern_axis_past_the_limit_is_rejected() -> None:
    pattern = _forged_pattern(utils.MAX_DIMENSION_PSD + 1, Compression.RLE)
    with pytest.raises(ValueError, match="per axis"):
        numpy_io.get_pattern(pattern)


def test_the_pattern_estimate_covers_the_decode_peak() -> None:
    side = 1000
    pattern = _forged_pattern(side, Compression.RLE)
    planes = sum(1 for c in pattern.data.channels if c.is_written)
    tracemalloc.start()
    try:
        numpy_io.get_pattern(pattern)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # Fixed interpreter-side objects are not modelled, as for layer reads.
    assert peak <= _rle_peak(side, planes) + 65536


def test_a_tall_narrow_pattern_is_guarded_at_its_own_rows() -> None:
    """Rows, not payload, are what an RLE pattern decode allocates.

    The codec's own multiple of the payload -- ``_layer_read_peak_bytes()``
    without ``row_objects`` -- is a fraction of what a one-pixel-wide pattern of
    the same row count allocates, so a budget set at it has to be refused rather
    than admitted.
    """
    rows = 20000
    pattern = _forged_pattern_of_size(1, rows, Compression.RLE)
    planes = sum(1 for c in pattern.data.channels if c.is_written)
    payload_only = numpy_io._layer_read_peak_bytes(
        1, rows, 8, planes, numpy_io._DECOMPRESS_PEAK[Compression.RLE]
    )
    with pytest.raises(ValueError, match="over the configured budget"):
        numpy_io.get_pattern(pattern, payload_only)
    charged = payload_only + decompress_row_peak_bytes(Compression.RLE, rows)
    assert numpy_io.get_pattern(pattern, charged).shape == (rows, 1, planes)


def test_a_pattern_whose_channels_do_not_share_a_codec() -> None:
    """The guard is per channel: its own multiple and its own rows together.

    The fixture's pattern carries three written channels. Tied on the codec's
    multiple, an estimate that takes the widest of them and no rows is still
    below what the RLE ones allocate.
    """
    rows = 20000
    pattern = _forged_pattern_of_size(1, rows, Compression.ZIP)
    written = [c for c in pattern.data.channels if c.is_written]
    assert len(written) == 3
    written[0].compression = Compression.RLE
    written[1].compression = Compression.RLE

    payload_only = numpy_io._layer_read_peak_bytes(
        1, rows, 8, len(written), numpy_io._DECOMPRESS_PEAK[Compression.ZIP]
    )
    with pytest.raises(ValueError, match="over the configured budget"):
        numpy_io.get_pattern(pattern, payload_only)

    charged = payload_only + decompress_row_peak_bytes(Compression.RLE, rows)
    assert numpy_io.get_pattern(pattern, charged).shape == (rows, 1, len(written))


def test_a_pattern_whose_depths_disagree_is_rejected_before_the_decode() -> None:
    pattern = _forged_pattern(1000, Compression.RLE)
    (first,) = [c for c in pattern.data.channels if c.is_written][:1]
    first.depth = 32
    with pytest.raises(ValueError, match="disagrees"):
        numpy_io.get_pattern(pattern)


@pytest.mark.parametrize("size", [9, 10])
def test_a_short_color_table_is_a_value_error(size: int) -> None:
    """A truncated table is rejected with a catchable error, not an IndexError."""
    psd = PSDImage.open(full_name("colormodes/4x4_8bit_index_color.psd"))
    psd.low_level.color_mode_data.value = psd.low_level.color_mode_data.value[:size]

    for read in (psd.numpy, psd.topil, psd.composite):
        with pytest.raises(ValueError, match="Color table"):
            read()


@pytest.mark.composite
def test_a_truncated_image_section_is_a_value_error() -> None:
    """Merged image data short of one plane per channel is rejected, not read as zero channels."""
    path = full_name("colormodes/20x5_1bit_bitmap.psd")
    with open(path, "rb") as f:
        data = f.read()[:18541]
    psd = PSDImage.open(io.BytesIO(data))

    for read in (psd.numpy, psd.topil, lambda: psd.composite(force=True)):
        with pytest.raises(ValueError, match="not enough image data"):
            read()


def test_an_overlong_color_table_reads_the_first_256_entries() -> None:
    """Planes are 256 bytes apart whatever follows them; trailing bytes are ignored."""
    psd = PSDImage.open(full_name("colormodes/4x4_8bit_index_color.psd"))
    table = bytes(range(256)) + bytes(range(255, -1, -1)) + bytes([7] * 256)
    psd.low_level.color_mode_data.value = table
    expected = psd.numpy()

    psd.low_level.color_mode_data.value = table + b"\x01\x02\x03"
    assert np.array_equal(psd.numpy(), expected)


@pytest.mark.composite
def test_numpy_unmattes_a_grayscale_preview_like_the_rgb_one() -> None:
    """``GRAYSCALE`` previews are stored over white and read back through it.

    Photoshop composites the merged preview over white for a grayscale document
    the way it does for RGB, so a read that keeps the stored plane returns that
    composite rather than the layer colour. ``composite()`` is the independent
    answer for what that colour is, and the PIL path has to land on it too.
    """
    from psd_tools.composite import composite  # noqa: PLC0415

    psd = PSDImage.open(full_name("gray0.psd"))
    array = psd.numpy()
    assert array is not None
    color, _, alpha = composite(psd)
    a = alpha[:, :, 0]
    partial = (a > 0.1) & (a < 0.9)
    assert partial.sum() > 1000

    assert np.abs(array[:, :, 0][partial] - color[:, :, 0][partial]).mean() < 0.01

    image = psd.topil()
    assert image is not None
    preview = np.asarray(image).astype(np.float32) / 255.0
    assert np.abs(preview[:, :, 0][partial] - color[:, :, 0][partial]).mean() < 0.02


@pytest.mark.composite
def test_a_grayscale_preview_without_a_profile_is_unmatted_as_la() -> None:
    """The ``LA`` branch of the removal, which no shipped fixture reaches.

    ``gray0.psd`` carries a profile, so ``post_process()`` converts its preview
    to RGB and ``_remove_white_background()`` arrives at an ``RGBA`` image.
    Without one that conversion never happens and the preview stays ``LA``, which
    the removal has to undo the white background of just the same (#868).
    """
    from psd_tools.composite import composite  # noqa: PLC0415

    psd = PSDImage.open(full_name("gray0.psd"))
    del psd.low_level.image_resources[Resource.ICC_PROFILE]
    image = psd.topil()
    assert image is not None
    assert image.mode == "LA"

    color, _, alpha = composite(psd)
    a = alpha[:, :, 0]
    partial = (a > 0.1) & (a < 0.9)
    preview = np.asarray(image).astype(np.float32) / 255.0
    assert np.abs(preview[:, :, 0][partial] - color[:, :, 0][partial]).mean() < 0.01


def test_a_duotone_preview_is_not_unmatted_as_la() -> None:
    """Duotone shares PIL's ``LA`` mode without sharing the convention.

    No duotone document with transparency is shipped, so nothing settles whether
    Photoshop stores one over white. The read is left as it stands rather than
    guessed at, which keeps ``topil()`` and ``numpy()`` on the same plane -- the
    two go on being read the same way, which is the whole of the fix (#868).
    """
    psd = _forge(4, 4, 2, 8, ColorMode.DUOTONE)
    assert utils.has_transparency(psd)
    image = psd.topil()
    assert image is not None
    assert image.mode == "LA"

    array = psd.numpy()
    assert array is not None
    preview = np.asarray(image).astype(np.float32) / 255.0
    assert np.abs(preview[:, :, 0] - array[:, :, 0]).max() < 1 / 255


def test_cactus_top_is_not_unmatted_on_an_undeclared_channel() -> None:
    """``cactus_top.psd`` keeps the colour stored in the file.

    The document is RGB with four channels and no alpha identifiers, so
    ``has_transparency()`` is false and the fourth channel is not a matte.
    That channel is not opaque, which is what makes dividing by it visible.
    """
    psd = PSDImage.open(full_name("third-party-psds/cactus_top.psd"))
    assert psd.color_mode == ColorMode.RGB
    assert psd.channels == 4
    assert not utils.has_transparency(psd)
    assert utils.get_transparency_index(psd) < 0

    raw = psd.low_level.image_data.get_data(psd.low_level.header)
    assert isinstance(raw, list)
    stored = (
        np.stack(
            [
                np.frombuffer(plane, np.uint8).reshape(psd.height, psd.width)
                for plane in raw
            ],
            axis=-1,
        ).astype(np.float32)
        / 255.0
    )

    array = psd.numpy()
    assert array is not None
    assert np.array_equal(array, stored)

    color = stored[:, :, :3]
    alpha = stored[:, :, 3]
    divided = color.copy()
    covered = alpha > 0
    divided[covered] = (color[covered] + alpha[covered, None] - 1) / alpha[
        covered, None
    ]
    assert not np.array_equal(divided, color)

    image = psd.topil(apply_icc=False)
    assert image is not None
    assert image.mode == "RGB"
    preview = np.asarray(image).astype(np.float32) / 255.0
    assert np.array_equal(preview, color)


def test_the_pattern_estimate_sizes_each_channel_by_its_own_rectangle() -> None:
    n = 1000
    pattern = _forged_pattern_of_size(n, 1, Compression.RAW)
    written = [c for c in pattern.data.channels if c.is_written]
    for i, c in enumerate(written):
        c.rectangle = (0, 0, 1, n) if i % 2 == 0 else (0, 0, n, 1)
        c.data = b"\x00" * n
    budget = numpy_io._layer_read_peak_bytes(
        n, 1, 8, len(written), numpy_io._DECOMPRESS_PEAK[Compression.RAW]
    )
    # The cross of the two axes is n x n pixels, far over this budget.
    assert budget < n * n

    assert numpy_io.get_pattern(pattern, budget).shape == (1, n, len(written))


def test_the_pattern_axis_limit_holds_when_channels_declare_their_own() -> None:
    pattern = _forged_pattern_of_size(utils.MAX_DIMENSION_PSD + 1, 1, Compression.RAW)
    for c in pattern.data.channels:
        if c.is_written:
            c.rectangle = (0, 0, 2, 2)
            c.data = b"\x00" * 4
    with pytest.raises(ValueError, match="per axis"):
        numpy_io.get_pattern(pattern)
