"""Setters on adjustment and fill layers write the block, and the block alone."""

from __future__ import annotations

import io
import warnings
from collections.abc import Callable
from typing import Any

import pytest

from psd_tools.api import adjustments
from psd_tools.api._descriptor import set_scalar
from psd_tools.api.psd_image import PSDImage
from psd_tools.psd.descriptor import (
    Bool,
    Double,
    Integer,
    LargeInteger,
    String,
    UnitFloat,
)

from ..utils import full_name

_FILE = "fill_adjustments.psd"
_EXPOSURE = 7
_VIBRANCE = 8


def _open() -> PSDImage:
    return PSDImage.open(full_name(_FILE))


def _at(psd: PSDImage, index: int) -> Any:
    return psd[index]


def _reopen(psd: PSDImage) -> PSDImage:
    with io.BytesIO() as f:
        psd.save(f)
        f.seek(0)
        return PSDImage.open(f)


def _block_bytes(layer: Any) -> bytes:
    key = type(layer)._KEY
    return layer.tagged_blocks[key].data.tobytes()


def _other_bytes(psd: PSDImage, skip: int) -> list[bytes]:
    """Return every other layer's tagged blocks as bytes."""
    return [
        layer.low_level.tagged_blocks.tobytes()
        for i, layer in enumerate(psd)
        if i != skip
    ]


def assert_round_trip(
    index: int, edit: Callable[[Any], None], expected: dict[str, Any]
) -> Any:
    """Edit one layer, save, reopen; the edit reads back and nothing else moves."""
    psd = _open()
    untouched = _other_bytes(psd, index)
    edit(_at(psd, index))
    reopened = _reopen(psd)
    layer = _at(reopened, index)
    for name, value in expected.items():
        assert getattr(layer, name) == pytest.approx(value)
    assert _other_bytes(reopened, index) == untouched
    return layer


def test_vibrance_round_trips() -> None:
    def edit(layer: adjustments.Vibrance) -> None:
        layer.vibrance = -30
        layer.saturation = 12

    layer = assert_round_trip(_VIBRANCE, edit, {"vibrance": -30, "saturation": 12})
    assert type(layer.tagged_blocks[type(layer)._KEY].data.get(b"vibrance")) is Integer


def test_exposure_round_trips() -> None:
    def edit(layer: adjustments.Exposure) -> None:
        layer.exposure = 1.5
        layer.exposure_offset = -0.25
        layer.gamma = 2.0

    assert_round_trip(
        _EXPOSURE, edit, {"exposure": 1.5, "exposure_offset": -0.25, "gamma": 2.0}
    )


def test_a_setter_changes_only_its_own_field() -> None:
    psd = _open()
    layer = _at(psd, _VIBRANCE)
    saturation = layer.saturation
    layer.vibrance = 77
    assert layer.saturation == saturation
    exposure = _at(psd, _EXPOSURE)
    offset, gamma = exposure.exposure_offset, exposure.gamma
    exposure.exposure = 2.0
    assert (exposure.exposure_offset, exposure.gamma) == (offset, gamma)


def test_a_setter_marks_the_preview_stale() -> None:
    psd = _open()
    assert not psd.is_updated()
    _at(psd, _VIBRANCE).vibrance = 5
    assert psd.is_updated()


def test_assigning_the_current_value_leaves_the_preview_fresh() -> None:
    psd = _open()
    layer = _at(psd, _VIBRANCE)
    layer.vibrance = layer.vibrance
    assert not psd.is_updated()


def test_the_wrapper_reads_the_block_live() -> None:
    psd = _open()
    layer = _at(psd, _VIBRANCE)
    layer.tagged_blocks[type(layer)._KEY].data[b"vibrance"].value = 91
    assert layer.vibrance == 91


@pytest.mark.parametrize(
    "value, error",
    [
        (float("nan"), ValueError),
        (float("inf"), ValueError),
        ("1", TypeError),
        (None, TypeError),
        (True, TypeError),
        (3.5, TypeError),
    ],
)
def test_an_invalid_value_raises_before_anything_is_marked(
    value: Any, error: type[Exception]
) -> None:
    psd = _open()
    revision = psd.revision
    before = psd.low_level.tobytes()
    with pytest.raises(error):
        _at(psd, _VIBRANCE).vibrance = value
    assert psd.revision == revision
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


@pytest.mark.parametrize(
    "value, error",
    [
        (float("nan"), ValueError),
        ("1", TypeError),
        (True, TypeError),
    ],
)
def test_an_invalid_exposure_raises_before_anything_is_marked(
    value: Any, error: type[Exception]
) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises(error):
        _at(psd, _EXPOSURE).gamma = value
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


@pytest.mark.parametrize(
    "layer_index, attribute, value, stored",
    [
        (_VIBRANCE, "vibrance", 101, 100),
        (_VIBRANCE, "vibrance", -(2**40), -100),
        (_VIBRANCE, "saturation", 500, 100),
        (_EXPOSURE, "exposure", 25.0, 20.0),
        (_EXPOSURE, "exposure", -1e39, -20.0),
        (_EXPOSURE, "exposure_offset", 0.6, 0.5),
        (_EXPOSURE, "exposure_offset", -2, -0.5),
        (_EXPOSURE, "gamma", 0, 0.01),
        (_EXPOSURE, "gamma", -1, 0.01),
        (_EXPOSURE, "gamma", 100, 9.99),
    ],
)
def test_an_out_of_range_value_is_clamped_with_a_warning(
    layer_index: int, attribute: str, value: float, stored: float
) -> None:
    psd = _open()
    layer = _at(psd, layer_index)
    with pytest.warns(UserWarning, match="outside") as caught:
        setattr(layer, attribute, value)
    assert caught[0].filename == __file__
    assert getattr(layer, attribute) == pytest.approx(stored)
    assert psd.is_updated()
    assert_round_trip(
        layer_index,
        lambda target: setattr(target, attribute, stored),
        {attribute: stored},
    )


@pytest.mark.parametrize(
    "layer_index, attribute, value",
    [
        (_VIBRANCE, "vibrance", 100),
        (_VIBRANCE, "saturation", -100),
        (_EXPOSURE, "exposure", 20.0),
        (_EXPOSURE, "exposure_offset", -0.5),
        (_EXPOSURE, "gamma", 9.99),
    ],
)
def test_a_value_on_the_limit_does_not_warn(
    layer_index: int, attribute: str, value: float
) -> None:
    layer = _at(_open(), layer_index)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        setattr(layer, attribute, value)


def test_a_missing_block_raises() -> None:
    psd = _open()
    for layer in (_at(psd, _VIBRANCE), _at(psd, _EXPOSURE)):
        del layer.tagged_blocks[type(layer)._KEY]
    with pytest.raises(ValueError):
        _at(psd, _VIBRANCE).vibrance = 1
    with pytest.raises(ValueError):
        _at(psd, _EXPOSURE).exposure = 1.0
    assert not psd.is_updated()


def test_legacy_brightness_contrast_reads_live() -> None:
    layer = _at(_open(), 4)
    assert isinstance(layer, adjustments.BrightnessContrast)
    before = layer.brightness
    layer.tagged_blocks[type(layer)._KEY].data[b"Brgh"].value = before + 1
    assert layer.brightness == before + 1


def test_set_scalar_keeps_the_element_type() -> None:
    items: dict[bytes, Any] = {
        b"int": Integer(1),
        b"dbl": Double(1.0),
        b"unit": UnitFloat(1.0, b"#Prc"),
    }
    set_scalar(items, b"int", 3.0, int)
    set_scalar(items, b"dbl", 2, float)
    set_scalar(items, b"unit", 7, float)
    assert (type(items[b"int"]), items[b"int"].value) == (Integer, 3)
    assert (type(items[b"dbl"]), items[b"dbl"].value) == (Double, 2.0)
    assert (type(items[b"unit"]), items[b"unit"].value) == (UnitFloat, 7.0)
    assert items[b"unit"].unit == UnitFloat(0, b"#Prc").unit


@pytest.mark.parametrize(
    "items, value, error",
    [
        ({}, 1, ValueError),
        ({b"k": Integer(1)}, float("nan"), ValueError),
        ({b"k": Integer(1)}, 2**31, ValueError),
        ({b"k": Integer(1)}, "x", TypeError),
        ({b"k": String("x")}, 1, ValueError),
        ({b"k": LargeInteger(1)}, 2**63, ValueError),
        ({b"k": Bool(True)}, 40, ValueError),
    ],
)
def test_set_scalar_rejects_what_it_cannot_write(
    items: dict, value: Any, error: type[Exception]
) -> None:
    before = {k: getattr(v, "value", v) for k, v in items.items()}
    with pytest.raises(error):
        set_scalar(items, b"k", value, int)
    assert {k: getattr(v, "value", v) for k, v in items.items()} == before


@pytest.mark.parametrize("element", [Integer(1), LargeInteger(1)])
def test_set_scalar_rejects_a_fraction_for_an_integer_element(element: Any) -> None:
    with pytest.raises(TypeError):
        set_scalar({b"k": element}, b"k", 2.5, float)
    assert element.value == 1


def test_set_scalar_writes_a_bool_into_a_bool_element() -> None:
    items: dict[bytes, Any] = {b"k": Bool(True)}
    set_scalar(items, b"k", False, bool)
    assert items[b"k"].value is False


@pytest.mark.parametrize("attribute", ["exposure", "exposure_offset", "gamma"])
@pytest.mark.parametrize("end", [0, 1])
def test_assigning_a_limit_back_after_a_reopen_is_a_no_op(
    attribute: str, end: int
) -> None:
    limits = {
        "exposure": (-20.0, 20.0),
        "exposure_offset": (-0.5, 0.5),
        "gamma": (0.01, 9.99),
    }
    psd = _open()
    setattr(_at(psd, _EXPOSURE), attribute, limits[attribute][end])
    reopened = _reopen(psd)
    revision = reopened.revision
    layer = _at(reopened, _EXPOSURE)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        setattr(layer, attribute, getattr(layer, attribute))
    assert reopened.revision == revision
    assert not reopened.is_updated()
