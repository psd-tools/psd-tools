from collections.abc import Iterator

import pytest

from psd_tools.psd.header import FileHeader


@pytest.fixture
def fixture() -> Iterator[bytes]:
    yield (
        b"8BPS\x00\x01\x00\x00\x00\x00\x00\x00\x00\x03\x00\x00\x00\x96\x00"
        b"\x00\x00d\x00 \x00\x03"
    )


def test_header_from_to(fixture: bytes) -> None:
    header = FileHeader.frombytes(fixture)
    assert header.tobytes() == fixture


def test_header_exception(fixture: bytes) -> None:
    with pytest.raises(ValueError):
        FileHeader.frombytes(b" " + fixture)


def test_header_channels_limit() -> None:
    FileHeader(channels=56)
    with pytest.raises(ValueError, match="'channels'"):
        FileHeader(channels=57)


@pytest.mark.parametrize("version", [1, 2])
def test_header_size_limit(version: int) -> None:
    FileHeader(version=version, width=300000, height=300000)
    with pytest.raises(ValueError, match="'width'"):
        FileHeader(version=version, width=300001)
    with pytest.raises(ValueError, match="'height'"):
        FileHeader(version=version, height=300001)
