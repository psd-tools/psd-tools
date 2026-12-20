import copy
import pickle
from typing import Any

import pytest

from psd_tools import Book, Color, PSDImage
from psd_tools.color_convert import hsb_to_rgb, rgb_to_hsb
from psd_tools.psd.descriptor import Integer, RawData, String

from ..utils import full_name

_FILL_RGB = "adjustments/solidcolorfill_rgb.psd"
_FILL_CMYK = "adjustments/solidcolorfill_cmyk.psd"
_FILL_GRAY = "adjustments/solidcolorfill_gray.psd"


def _fill(path: str) -> Any:
    return PSDImage.open(full_name(path))[1]


def test_a_color_equals_the_plain_tuple_of_its_channels() -> None:
    color = Color.rgb(0.25, 0.5, 0.75)
    assert color == (0.25, 0.5, 0.75)
    assert hash(color) == hash((0.25, 0.5, 0.75))
    assert color.space == "rgb"


def test_colors_in_different_spaces_are_not_equal() -> None:
    assert Color.hsb(0, 0, 0) != Color.rgb(0, 0, 0)
    assert Color.rgb(0, 0, 0) == Color.rgb(0, 0, 0)


def test_a_color_is_immutable_and_copies_whole() -> None:
    color = Color.lab(50, -10, 20)
    with pytest.raises(AttributeError):
        color.space = "rgb"  # type: ignore[misc]
    book = Book("Book", "Name", 1, b"key")
    spot = Color((1, 0, 0), "rgb", book)
    for clone in (
        copy.copy(spot),
        copy.deepcopy(spot),
        pickle.loads(pickle.dumps(spot)),
    ):
        assert clone == spot
        assert clone.space == "rgb"
        assert clone.book == book


def test_from_8bit_reads_0_to_255() -> None:
    assert Color.from_8bit(255, 0, 51) == pytest.approx((1.0, 0.0, 0.2))


def test_an_invalid_book_leaves_the_color_readable() -> None:
    layer = _fill(_FILL_RGB)
    color = layer._data[b"Clr "]
    color[b"Bk  "] = String("Book\x00")
    color[b"Nm  "] = String("Name\x00")
    color[b"bookID"] = Integer(2**31)
    color[b"bookKey"] = RawData(b"key")
    assert layer.color.book is None
    assert layer.color.space == "rgb"


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (((0, 0), "rgb"), ValueError),
        (((0, 0, 0), "xyz"), ValueError),
        (((0, 0, float("nan")), "rgb"), ValueError),
        (((0, 0, float("inf")), "rgb"), ValueError),
        (((0, 0, 10**400), "rgb"), ValueError),
        (((0, 0, True), "rgb"), TypeError),
        (("abc", "rgb"), TypeError),
        (((0, 0, "a"), "rgb"), TypeError),
    ],
)
def test_an_invalid_color_is_refused(args: tuple, error: type[Exception]) -> None:
    with pytest.raises(error):
        Color(*args)


def test_to_converts_through_color_convert_and_returns_a_copy() -> None:
    red = Color.rgb(1, 0, 0)
    assert red.to("rgb") is red
    assert red.to("cmyk") == (0.0, 1.0, 1.0, 0.0)
    assert red.to("cmyk").space == "cmyk"
    assert red.to("hsb") == (0.0, 1.0, 1.0)
    assert Color.gray(0.5).to("rgb") == (0.5, 0.5, 0.5)
    assert red.to("lab") == pytest.approx((54.29, 80.81, 69.89), abs=0.01)
    assert red == (1.0, 0.0, 0.0)
    with pytest.raises(ValueError):
        red.to("xyz")  # type: ignore[arg-type]


def test_hsb_hue_is_in_degrees() -> None:
    assert Color.hsb(120, 1, 1).to("rgb") == pytest.approx((0.0, 1.0, 0.0))
    assert Color.rgb(0, 0, 1).to("hsb") == pytest.approx((240.0, 1.0, 1.0))


@pytest.mark.parametrize("hue", [0.0, 0.1, 0.5, 0.9])
def test_rgb_to_hsb_inverts_hsb_to_rgb(hue: float) -> None:
    rgb = hsb_to_rgb(hue, 0.6, 0.8)
    assert rgb_to_hsb(*rgb) == pytest.approx((hue, 0.6, 0.8))


def test_a_cmyk_fill_reads_ink_amount_in_its_own_space() -> None:
    color = _fill(_FILL_CMYK).color
    assert color.space == "cmyk"
    assert color == pytest.approx((0.8, 0.3, 0.1, 0.05), abs=1e-6)


def test_a_color_in_another_space_is_converted_to_the_stored_one() -> None:
    layer = _fill(_FILL_CMYK)
    layer.color = Color.rgb(1, 0, 0)
    assert layer.color.space == "cmyk"
    assert layer.color == pytest.approx((0.0, 1.0, 1.0, 0.0), abs=1e-6)
    layer = _fill(_FILL_GRAY)
    layer.color = Color.hsb(0, 0, 0.25)
    assert layer.color == pytest.approx((0.25,), abs=1e-6)
    layer = _fill(_FILL_RGB)
    layer.color = Color.lab(100, 0, 0)
    assert layer.color == pytest.approx((1.0, 1.0, 1.0), abs=1e-4)


def test_a_converted_color_outside_the_gamut_is_clipped_without_a_warning(
    recwarn: pytest.WarningsRecorder,
) -> None:
    layer = _fill(_FILL_RGB)
    layer.color = Color.lab(50, 127, 127)
    assert all(0.0 <= v <= 1.0 for v in layer.color)
    assert not recwarn.list


def test_a_color_in_the_stored_space_is_clamped_with_a_warning() -> None:
    layer = _fill(_FILL_RGB)
    with pytest.warns(UserWarning, match="outside 0 to 1"):
        layer.color = Color.rgb(2, 0.5, 0)
    assert layer.color == pytest.approx((1.0, 0.5, 0.0))


def test_a_spot_color_keeps_its_book_through_a_read_and_a_write() -> None:
    layer = _fill(_FILL_RGB)
    color = layer._data[b"Clr "]
    color[b"Bk  "] = String("PANTONE+ Solid Coated\x00")
    color[b"Nm  "] = String("PANTONE 395 C\x00")
    color[b"bookID"] = Integer(3060)
    color[b"bookKey"] = RawData(b"1123SC")
    book = Book("PANTONE+ Solid Coated", "PANTONE 395 C", 3060, b"1123SC")
    assert layer.color.book == book
    layer.color = layer.color
    assert list(color)[-4:] == [b"Bk  ", b"Nm  ", b"bookID", b"bookKey"]
    layer.color = layer.color.to("rgb")
    assert layer.color.book == book
    layer.color = Color.rgb(0.1, 0.2, 0.3)
    assert layer.color.book is None
    assert list(color) == [b"Rd  ", b"Grn ", b"Bl  "]
    layer.color = Color((0.1, 0.2, 0.3), "rgb", book)
    assert layer.color.book == book
    assert color[b"Nm  "].value == "PANTONE 395 C\x00"


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (("b", "n", 2**31, b"k"), ValueError),
        ((1, "n", 3, b"k"), TypeError),
        (("b", 2, 3, b"k"), TypeError),
        (("b", "n", True, b"k"), TypeError),
        (("b", "n", 3, "k"), TypeError),
        (("b", "n\ud800", 3, b"k"), ValueError),
    ],
)
def test_a_malformed_book_is_refused_before_a_color_is_written(
    args: tuple, error: type[Exception]
) -> None:
    layer = _fill(_FILL_RGB)
    before = repr(layer._data)
    with pytest.raises(error):
        layer.color = Color((0.1, 0.2, 0.3), "rgb", Book(*args))
    assert repr(layer._data) == before


def test_a_book_survives_a_write_in_another_space() -> None:
    layer = _fill(_FILL_CMYK)
    book = Book("b", "n", 3, b"k")
    layer.color = Color((1, 0, 0), "rgb", book)
    assert layer.color.space == "cmyk"
    assert layer.color.book == book


def test_an_unbooked_color_clears_the_book_of_the_same_channels() -> None:
    layer = _fill(_FILL_RGB)
    book = Book("b", "n", 3, b"k")
    layer.color = Color((0.1, 0.2, 0.3), "rgb", book)
    revision = layer._psd.revision
    layer.color = Color.rgb(0.1, 0.2, 0.3)
    assert layer.color.book is None
    assert layer._psd.revision == revision + 1


def test_a_plain_tuple_of_the_same_channels_keeps_the_book() -> None:
    layer = _fill(_FILL_RGB)
    book = Book("b", "n", 3, b"k")
    layer.color = Color((0.1, 0.2, 0.3), "rgb", book)
    layer.color = (0.1, 0.2, 0.3)
    assert layer.color.book == book


def test_equality_includes_the_book_between_colors_only() -> None:
    book = Book("b", "n", 3, b"k")
    spot = Color((0.1, 0.2, 0.3), "rgb", book)
    assert spot != Color.rgb(0.1, 0.2, 0.3)
    assert spot == (0.1, 0.2, 0.3)


def test_to_clamps_out_of_range_channels() -> None:
    assert Color.rgb(-1, 0, 0).to("cmyk") == (0.0, 0.0, 0.0, 1.0)
    assert Color.rgb(2, 0.5, 0).to("rgb") == (2.0, 0.5, 0.0)
    assert Color.cmyk(-1, 0, 0, 0.5).to("rgb") == pytest.approx((0.5, 0.5, 0.5))
