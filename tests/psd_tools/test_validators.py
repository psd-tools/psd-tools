import pytest
from attrs import define, field

from psd_tools.psd.header import FileHeader
from psd_tools.validators import range_


def test_range_validator_message_names_field_bounds_and_value() -> None:
    with pytest.raises(
        ValueError, match=r"'channels' must be in range \[1, 57\], got 99"
    ):
        FileHeader(channels=99)


def test_range_validator_message_for_other_fields() -> None:
    with pytest.raises(
        ValueError, match=r"'width' must be in range \[1, 300001\], got 0"
    ):
        FileHeader(width=0)


def test_range_validator_accepts_bounds() -> None:
    @define
    class Example:
        opacity: int = field(default=255, validator=range_(0, 255))

    assert Example(0).opacity == 0
    assert Example(255).opacity == 255
    with pytest.raises(
        ValueError, match=r"'opacity' must be in range \[0, 255\], got 256"
    ):
        Example(256)


def test_range_validator_repr() -> None:
    assert repr(range_(0, 255)) == "<range_ validator with [0, 255]>"
