"""Color mode data structure."""

import array
import logging
from collections.abc import Iterable
from typing import IO, Any, Self

from attrs import define

from psd_tools.psd.base import ValueElement
from psd_tools.psd.bin_utils import read_length_block, write_bytes, write_length_block

logger = logging.getLogger(__name__)


# The ``hdrt`` (HDR toning) block Photoshop writes into every 32-bit document;
# it rejects a 32-bit file whose color mode data lacks one (#869).
HDRT_DEFAULT = bytes.fromhex(
    "68647274000000033f000000000000020000000800440065006600610075006c00740000000200020000000000ff00ff010100000000000000004180000000000001000000003f800000"
)

# An indexed color table holds 256 entries, stored as three planes: all the
# red entries, then the green ones, then the blue ones.
COLOR_TABLE_ENTRIES = 256
COLOR_TABLE_SIZE = COLOR_TABLE_ENTRIES * 3

# The color table used when an indexed document is created without one.
DEFAULT_COLOR_TABLE: list[tuple[int, int, int]] = [
    (i, i, i) for i in range(COLOR_TABLE_ENTRIES)
]


@define(repr=False)
class ColorModeData(ValueElement):
    """
    Color mode data section of the PSD file.

    For indexed color images the data is the color table for the image in a
    non-interleaved order: 256 red entries, followed by 256 green entries and
    256 blue entries. Use :py:attr:`color_table` to read the entries and
    :py:meth:`from_color_table` to build the section from them.

    Duotone images also have this data, but the data format is undocumented.
    """

    value: bytes = b""

    @classmethod
    def read(cls, fp: IO[bytes], **kwargs: Any) -> Self:
        """Read the structure from a file-like object."""
        value = read_length_block(fp)
        logger.debug("reading color mode data, len=%d" % (len(value)))
        return cls(value)

    def write(self, fp: IO[bytes], **kwargs: Any) -> int:
        """Write the structure to a file-like object and return the bytes written."""

        def writer(f: IO[bytes]) -> int:
            return write_bytes(f, self.value)

        logger.debug("writing color mode data, len=%d" % (len(self.value)))
        return write_length_block(fp, writer)

    @property
    def color_table(self) -> list[tuple[int, int, int]]:
        """
        Return the indexed color table as 256 (red, green, blue) entries.

        :raises ValueError: if the table is shorter than 256 entries.
        """
        if len(self.value) < COLOR_TABLE_SIZE:
            raise ValueError(
                "Color table is %d bytes, expected at least %d"
                % (len(self.value), COLOR_TABLE_SIZE)
            )
        return [
            (self.value[i], self.value[i + 256], self.value[i + 512])
            for i in range(COLOR_TABLE_ENTRIES)
        ]

    @classmethod
    def from_color_table(cls, palette: Iterable[tuple[int, int, int]]) -> Self:
        """
        Create color mode data from (red, green, blue) entries.

        Entries past the end of *palette* are filled with black to the 256
        entries an indexed document stores.

        :param palette: up to 256 (red, green, blue) tuples of 0-255 values.
        :raises ValueError: if the palette has more than 256 entries, or an
            entry is not three integers between 0 and 255.
        """
        entries = list(palette)
        if len(entries) > COLOR_TABLE_ENTRIES:
            raise ValueError(
                "Color table has %d entries, expected at most %d"
                % (len(entries), COLOR_TABLE_ENTRIES)
            )
        red = bytearray(COLOR_TABLE_ENTRIES)
        green = bytearray(COLOR_TABLE_ENTRIES)
        blue = bytearray(COLOR_TABLE_ENTRIES)
        for index, entry in enumerate(entries):
            red[index], green[index], blue[index] = _color_entry(index, entry)
        return cls(bytes(red + green + blue))

    def interleave(self) -> bytes:
        """
        Return interleaved color table in bytes.

        :raises ValueError: if the table is shorter than 256 entries.
        """
        if len(self.value) < COLOR_TABLE_SIZE:
            raise ValueError(
                "Color table is %d bytes, expected at least %d"
                % (len(self.value), COLOR_TABLE_SIZE)
            )
        return b"".join(
            array.array(
                "B", [(self.value[i]), (self.value[i + 256]), (self.value[i + 512])]
            ).tobytes()
            for i in range(256)
        )


def _color_entry(index: int, entry: Any) -> tuple[int, int, int]:
    """Validate one (red, green, blue) color table entry."""
    try:
        red, green, blue = entry
    except (TypeError, ValueError):
        raise ValueError(
            "Color table entry %d must be three integers, not %r" % (index, entry)
        ) from None
    for value in (red, green, blue):
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= 255
        ):
            raise ValueError(
                "Color table entry %d must hold 0-255 values, not %r" % (index, entry)
            )
    return red, green, blue
