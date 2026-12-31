import io
import os
from typing import Any

import pytest

from psd_tools import PSDImage
from psd_tools.constants import ColorMode, Resource
from psd_tools.psd import PSD
from psd_tools.psd.descriptor import UnitFloats
from psd_tools.psd.image_resources import (
    AlphaChannel,
    AlphaChannelMode,
    ImageResource,
    ImageResources,
    PascalString,
    Slices,
    SliceV6,
    TransferFunction,
    TransferFunctions,
)
from psd_tools.psd.tagged_blocks import DescriptorBlock
from psd_tools.terminology import Key, Klass, Unit

from ..utils import TEST_ROOT, check_read_write, check_write_read


def test_image_resources_from_to() -> None:
    check_read_write(ImageResources, b"\x00\x00\x00\x00")


def test_image_resources_exception() -> None:
    with pytest.raises(IOError):
        ImageResources.frombytes(b"\x00\x00\x00\x01")


def test_image_resources_dict() -> None:
    image_resources = ImageResources.new()
    assert image_resources.get_data(Resource.VERSION_INFO)
    assert image_resources.get_data(Resource.OBSOLETE1) is None
    assert len([1 for key in image_resources if key == Resource.VERSION_INFO]) == 1


@pytest.mark.parametrize(
    ["fixture"],
    [
        (ImageResource(name="", data=b"\x01\x04\x02"),),
        (ImageResource(name="foo", data=b"\x01\x04\x02"),),
    ],
)
def test_image_resource_from_to(fixture: ImageResource) -> None:
    check_write_read(fixture)


def test_image_resource_exception() -> None:
    with pytest.raises(IOError):
        ImageResource.frombytes(b"\x00\x00\x00\x01")


@pytest.mark.parametrize(
    "kls, filename",
    [
        (Slices, "slices_0.dat"),
    ],
)
def test_image_resource_rw(kls: type[Any], filename: str) -> None:
    filepath = os.path.join(TEST_ROOT, "image_resources", filename)
    with open(filepath, "rb") as f:
        fixture = f.read()
    check_read_write(kls, fixture)


def test_display_info() -> None:
    filepath = os.path.join(TEST_ROOT, "psd_files", "cmyk-spot.psd")
    with open(filepath, "rb") as f:
        psd = PSD.read(f)
    assert psd.header.color_mode == ColorMode.CMYK
    info = psd.image_resources[Resource.DISPLAY_INFO].data
    assert len(info.alpha_channels) == 3
    expected_colors = [
        # RGB in uint16, with an extra zero because the color space can be CMYK
        [0, 30840, 49087, 0],
        [65535, 18504, 45232, 0],
        [65535, 59624, 0, 0],
    ]
    for i, c in enumerate(info.alpha_channels):
        assert c.mode == AlphaChannelMode.SPOT
        assert c.color_space == 0  # RGB color space
        assert [c.c1, c.c2, c.c3, c.c4] == expected_colors[i]


NULL_CURVE = [0, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, 1000]


@pytest.mark.parametrize(
    "curve, override",
    [
        # Adobe spec NULL curve: intermediate points are -1 (no point), exercises signed values
        (NULL_CURVE, 0),
        # All points explicitly set (fully-defined curve, all positive)
        ([0, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950, 975, 1000], 0),
        # Mixed -1 (no-point) with defined midpoints; also checks override is preserved
        ([0, 250, -1, 500, -1, 750, -1, -1, -1, -1, -1, -1, 1000], 1),
    ],
)
def test_transfer_function_write_read(curve: list, override: int) -> None:
    check_write_read(TransferFunction(curve=curve, override=override))


def test_transfer_functions_write_read() -> None:
    null_fn = TransferFunction(curve=NULL_CURVE, override=0)  # type: ignore[arg-type]
    # 1 function (grayscale)
    check_write_read(TransferFunctions([null_fn]))  # type: ignore[list-item]
    # 4 functions (duotone / CMYK / color)
    check_write_read(TransferFunctions([null_fn] * 4))  # type: ignore[list-item]


@pytest.mark.parametrize(
    "psd_path, resource_key",
    [
        (
            os.path.join("colormodes", "4x4_8bit_duotone.psd"),
            Resource.DUOTONE_TRANSFER_FUNCTION,
        ),
        (
            os.path.join("colormodes", "4x4_8bit_grayscale.psd"),
            Resource.GRAYSCALE_TRANSFER_FUNCTION,
        ),
        (
            os.path.join("colormodes", "4x4_16bit_grayscale.psd"),
            Resource.GRAYSCALE_TRANSFER_FUNCTION,
        ),
    ],
)
def test_transfer_functions_rw_from_psd(psd_path: str, resource_key: Resource) -> None:
    filepath = os.path.join(TEST_ROOT, "psd_files", psd_path)
    with open(filepath, "rb") as f:
        psd = PSD.read(f)
    check_write_read(psd.image_resources[resource_key].data)


@pytest.mark.parametrize(
    "psd_path, resource_key, expected_count",
    [
        (
            os.path.join("colormodes", "4x4_8bit_duotone.psd"),
            Resource.DUOTONE_TRANSFER_FUNCTION,
            4,
        ),
        (
            os.path.join("colormodes", "4x4_8bit_grayscale.psd"),
            Resource.GRAYSCALE_TRANSFER_FUNCTION,
            1,
        ),
    ],
)
def test_transfer_functions_values(
    psd_path: str, resource_key: Resource, expected_count: int
) -> None:
    """Decoded values must match the Adobe spec NULL curve with signed -1 sentinel."""
    filepath = os.path.join(TEST_ROOT, "psd_files", psd_path)
    with open(filepath, "rb") as f:
        psd = PSD.read(f)
    tf = psd.image_resources[resource_key].data
    assert len(tf) == expected_count
    for fn in tf:
        assert list(fn.curve) == NULL_CURVE
        assert fn.override == 0


def test_display_info_channel_type() -> None:
    filepath = os.path.join(TEST_ROOT, "psd_files", "cmyk-alpha-spot.psd")
    with open(filepath, "rb") as f:
        psd = PSD.read(f)

    assert psd.header.color_mode == ColorMode.CMYK
    info = psd.image_resources[Resource.DISPLAY_INFO].data
    assert len(info.alpha_channels) == 2
    assert info.alpha_channels[0].mode == AlphaChannelMode.SPOT
    assert info.alpha_channels[1].mode == AlphaChannelMode.INVERTED_ALPHA


def test_alpha_channel_converts_a_raw_mode() -> None:
    assert AlphaChannel(mode=2).mode is AlphaChannelMode.SPOT


@pytest.mark.parametrize("mode", [256, -1, None, "spot", 1.0, True])
def test_alpha_channel_rejects_a_mode_that_cannot_pack(mode: Any) -> None:
    with pytest.raises(ValueError):
        AlphaChannel(mode=mode)


def test_alpha_channel_keeps_an_unknown_mode_through_a_round_trip() -> None:
    data = b"\x00" * 12 + b"\x63"
    channel = AlphaChannel.read(io.BytesIO(data))
    assert channel.mode == 99
    assert not isinstance(channel.mode, AlphaChannelMode)
    out = io.BytesIO()
    channel.write(out)
    assert out.getvalue() == data
    assert AlphaChannel(mode=99).mode == 99


def test_slice_v6_probe_survives_a_bad_unit_in_a_truncated_descriptor() -> None:
    """A bad unit must reach the probe as ``ValueError``, not as a short read.

    ``SliceV6.read()`` has no way to tell a trailing descriptor from the next
    slice, so it tries one and catches ``ValueError`` to back out. Resolving
    ``UnitFloats.unit`` after its array is read would turn that into
    ``OSError``, which escapes the probe and takes the whole resource down.
    """
    block = DescriptorBlock(classID=Klass.Null.value)
    block[Key.Opacity] = UnitFloats(unit=Unit.Percent, values=[1.0])
    # A unit no enum knows, and the array it announces cut off entirely.
    descriptor = block.tobytes().replace(b"#Prc", b"ZZZZ")[:-8]
    payload = SliceV6().tobytes() + descriptor

    fp = io.BytesIO(payload)
    assert SliceV6.read(fp).data is None
    assert fp.tell() == len(SliceV6().tobytes())


@pytest.mark.parametrize("name", ["", "Path 1", "Path 12"])
@pytest.mark.parametrize("tail", [b"", b"\x00\x02\x80\x00\x00\x01"])
def test_pascal_string_keeps_the_bytes_after_it(name: str, tail: bytes) -> None:
    data = bytes([len(name)]) + name.encode("ascii") + tail
    element = PascalString.frombytes(data)
    assert element.value == name
    assert element.tail == tail
    assert element.tobytes() == data


@pytest.mark.parametrize(
    "key", [Resource.CAPTION_PASCAL, Resource.CLIPPING_PATH_NAME], ids=lambda x: x.name
)
def test_document_with_a_pascal_string_resource_reopens(key: Resource) -> None:
    # An even-length name makes the string an odd number of bytes.
    raw = b"\x06Path 1" + b"\x00\x02\x80\x00" + b"\x00\x01"
    psd = PSDImage.new("RGB", (4, 4))
    psd.image_resources[key] = ImageResource(key=key, data=raw)
    for _ in range(2):
        out = io.BytesIO()
        psd.save(out)
        psd = PSDImage.open(io.BytesIO(out.getvalue()))
        assert psd.image_resources.get_data(key) == "Path 1"
        assert psd.image_resources[key].data.tobytes() == raw
