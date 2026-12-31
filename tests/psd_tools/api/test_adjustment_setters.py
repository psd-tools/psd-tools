"""Setters on adjustment and fill layers write the block, and the block alone."""

import io
import struct
import warnings
from collections.abc import Callable
from fractions import Fraction
from typing import Any

import pytest

from psd_tools.api import adjustments
from psd_tools.api._descriptor import set_scalar
from psd_tools.api.layers import AdjustmentLayer
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite.adjustments import ADJUSTMENT_FUNC
from psd_tools.constants import ColorMode, Tag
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
_BRIGHTNESS = 4
_BLACK_AND_WHITE = 11
_COLOR_BALANCE = 10
_PHOTO_FILTER = 12
_GRADIENT_MAP = 19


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


def test_vibrance_sets_a_key_photoshop_omits() -> None:
    # Photoshop leaves a zero setting out of the block: this one is empty.
    psd = PSDImage.open(full_name("layers/vibrance.psd"))
    layer = psd[0]
    assert isinstance(layer, adjustments.Vibrance)
    assert len(layer.tagged_blocks[type(layer)._KEY].data) == 0
    layer.vibrance = 0
    assert len(layer.tagged_blocks[type(layer)._KEY].data) == 0
    assert psd.revision == 0
    layer.vibrance = -30
    layer.saturation = 12
    with pytest.warns(UserWarning, match="outside") as caught:
        layer.saturation = 500
    assert caught[0].filename == __file__
    reopened = _reopen(psd)[0]
    assert isinstance(reopened, adjustments.Vibrance)
    assert (reopened.vibrance, reopened.saturation) == (-30, 100)
    data = reopened.tagged_blocks[type(reopened)._KEY].data
    assert type(data.get(b"vibrance")) is Integer
    assert type(data.get(b"Strt")) is Integer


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
    _at(psd, _EXPOSURE).exposure = 5
    assert psd.is_updated()


def test_an_undrawn_edit_counts_without_staling_the_preview() -> None:
    psd = _open()
    revision = psd.revision
    _at(psd, _VIBRANCE).vibrance = 5
    assert psd.revision > revision
    assert not psd.is_updated()


def test_an_edit_in_a_color_mode_the_compositor_skips_keeps_the_preview() -> None:
    psd = _open()
    psd.low_level.header.color_mode = ColorMode.LAB
    layer = _at(psd, _BRIGHTNESS)
    revision = psd.revision
    layer.brightness = 10
    layer.contrast = 10
    assert psd.revision > revision
    assert not psd.is_updated()


@pytest.mark.parametrize("attribute", ["visible", "clipping"])
def test_a_layer_property_of_an_undrawn_adjustment_still_marks_the_preview(
    attribute: str,
) -> None:
    psd = _open()
    layer = _at(psd, _VIBRANCE)
    setattr(layer, attribute, not getattr(layer, attribute))
    assert psd.is_updated()


def test_every_adjustment_class_is_rendered_exactly_when_the_compositor_draws_it() -> (
    None
):
    kinds = {
        cls._kind: cls
        for cls in vars(adjustments).values()
        if isinstance(cls, type)
        and issubclass(cls, AdjustmentLayer)
        and cls.__module__ == adjustments.__name__
    }
    assert {kind for kind, cls in kinds.items() if cls._rendered} == set(
        ADJUSTMENT_FUNC
    )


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
    assert psd.is_updated() is layer._rendered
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


_LEGACY_FILE = "adjustments/brightnesscontrast_legacy_rgb.psd"
_SLIDERS = ["red", "yellow", "green", "cyan", "blue", "magenta"]


def _legacy() -> PSDImage:
    return PSDImage.open(full_name(_LEGACY_FILE))


def test_black_and_white_round_trips() -> None:
    def edit(layer: adjustments.BlackAndWhite) -> None:
        for number, name in enumerate(_SLIDERS):
            setattr(layer, name, number * 10 - 20)
        layer.use_tint = True
        layer.preset_kind = 3
        layer.preset_file_name = "Infrared"

    layer = assert_round_trip(
        _BLACK_AND_WHITE,
        edit,
        {
            **{name: number * 10 - 20 for number, name in enumerate(_SLIDERS)},
            "use_tint": True,
            "preset_kind": 3,
            "preset_file_name": "Infrared",
        },
    )
    data = layer.tagged_blocks[type(layer)._KEY].data
    assert data[b"blackAndWhitePresetFileName"].value == "Infrared\x00"
    assert data[b"tintColor"].get(b"Rd  ") is not None


@pytest.mark.parametrize("name", _SLIDERS)
def test_a_black_and_white_slider_changes_only_itself(name: str) -> None:
    layer = _at(_open(), _BLACK_AND_WHITE)
    before = {other: getattr(layer, other) for other in _SLIDERS}
    setattr(layer, name, 77)
    before[name] = 77
    assert {other: getattr(layer, other) for other in _SLIDERS} == before


@pytest.mark.parametrize(
    "attribute, value, stored",
    [("red", 301, 300), ("blue", -201, -200), ("magenta", 2**40, 300)],
)
def test_a_black_and_white_slider_is_clamped_with_a_warning(
    attribute: str, value: int, stored: int
) -> None:
    layer = _at(_open(), _BLACK_AND_WHITE)
    with pytest.warns(UserWarning, match="outside -200 to 300") as caught:
        setattr(layer, attribute, value)
    assert caught[0].filename == __file__
    assert getattr(layer, attribute) == stored


@pytest.mark.parametrize(
    "attribute, value, error",
    [
        ("red", float("nan"), ValueError),
        ("red", 1.5, TypeError),
        ("red", "1", TypeError),
        ("red", True, TypeError),
        ("use_tint", "yes", TypeError),
        ("preset_kind", None, TypeError),
        ("preset_file_name", 1, TypeError),
    ],
)
def test_an_invalid_black_and_white_value_changes_nothing(
    attribute: str, value: Any, error: type[Exception]
) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises(error):
        setattr(_at(psd, _BLACK_AND_WHITE), attribute, value)
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


def test_the_preset_file_name_keeps_its_terminator_and_reads_without_it() -> None:
    layer = _at(_open(), _BLACK_AND_WHITE)
    layer.preset_file_name = "a\x00"
    assert layer.preset_file_name == "a"
    data = layer.tagged_blocks[type(layer)._KEY].data
    assert data[b"blackAndWhitePresetFileName"].value == "a\x00"


def test_assigning_the_current_preset_file_name_is_not_an_edit() -> None:
    psd = _open()
    layer = _at(psd, _BLACK_AND_WHITE)
    layer.preset_file_name = layer.preset_file_name
    assert not psd.is_updated()


def test_modern_brightness_contrast_round_trips() -> None:
    def edit(layer: adjustments.BrightnessContrast) -> None:
        layer.brightness = -20
        layer.contrast = 30
        layer.lab = True

    layer = assert_round_trip(
        _BRIGHTNESS, edit, {"brightness": -20, "contrast": 30, "lab": True}
    )
    assert layer.mean == 127
    assert layer.use_legacy is False
    brit = layer.tagged_blocks.get_data(Tag.BRIGHTNESS_AND_CONTRAST)
    assert (brit.brightness, brit.contrast, brit.lab_only) == (0, 0, 0)


@pytest.mark.parametrize(
    "attribute, value, stored",
    [
        ("brightness", 151, 150),
        ("brightness", -151, -150),
        ("contrast", 101, 100),
        ("contrast", -51, -50),
    ],
)
def test_modern_brightness_contrast_is_clamped_with_a_warning(
    attribute: str, value: int, stored: int
) -> None:
    layer = _at(_open(), _BRIGHTNESS)
    with pytest.warns(UserWarning, match="outside") as caught:
        setattr(layer, attribute, value)
    assert caught[0].filename == __file__
    assert getattr(layer, attribute) == stored


def test_legacy_brightness_contrast_writes_the_brit_struct() -> None:
    psd = _legacy()
    layer = _at(psd, 1)
    assert isinstance(layer, adjustments.BrightnessContrast)
    untouched = layer.tagged_blocks.get_data(Tag.BRIGHTNESS_AND_CONTRAST).mean
    layer.brightness = -40
    layer.contrast = 80
    layer.lab = True
    assert Tag.CONTENT_GENERATOR_EXTRA_DATA not in layer.tagged_blocks
    reopened = _at(_reopen(psd), 1)
    assert (reopened.brightness, reopened.contrast, reopened.lab) == (-40, 80, True)
    assert reopened.use_legacy is True
    assert reopened.mean == untouched
    assert reopened.tagged_blocks.get_data(Tag.BRIGHTNESS_AND_CONTRAST).lab_only == 1


@pytest.mark.parametrize(
    "attribute, value, stored",
    [
        ("brightness", 101, 100),
        ("brightness", -150, -100),
        ("contrast", 101, 100),
        ("contrast", -101, -100),
    ],
)
def test_legacy_brightness_contrast_is_clamped_with_a_warning(
    attribute: str, value: int, stored: int
) -> None:
    psd = _legacy()
    layer = _at(psd, 1)
    with pytest.warns(UserWarning, match="outside") as caught:
        setattr(layer, attribute, value)
    assert caught[0].filename == __file__
    assert getattr(_at(_reopen(psd), 1), attribute) == stored


def test_an_invalid_legacy_value_changes_nothing() -> None:
    psd = _legacy()
    before = psd.low_level.tobytes()
    with pytest.raises(TypeError):
        _at(psd, 1).brightness = 1.5
    with pytest.raises(ValueError):
        _at(psd, 1).contrast = float("inf")
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


def test_a_brightness_contrast_layer_without_a_block_raises() -> None:
    psd = _legacy()
    layer = _at(psd, 1)
    del layer.tagged_blocks[Tag.BRIGHTNESS_AND_CONTRAST]
    with pytest.raises(ValueError):
        layer.brightness = 1
    assert not psd.is_updated()


def test_a_value_on_the_brightness_limit_does_not_warn() -> None:
    layer = _at(_open(), _BRIGHTNESS)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        layer.brightness = 150
        layer.contrast = -50


def test_a_descriptor_that_selects_the_legacy_algorithm_uses_the_legacy_ranges() -> (
    None
):
    psd = _open()
    layer = _at(psd, _BRIGHTNESS)
    layer.tagged_blocks[type(layer)._KEY].data[b"useLegacy"].value = True
    layer.contrast = -80
    assert layer.contrast == -80
    with pytest.warns(UserWarning, match="outside -100 to 100"):
        layer.brightness = 120
    assert layer.brightness == 100


def test_a_lone_surrogate_in_the_preset_file_name_changes_nothing() -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises(ValueError):
        _at(psd, _BLACK_AND_WHITE).preset_file_name = "\ud800"
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


def test_color_balance_round_trips() -> None:
    def edit(layer: adjustments.ColorBalance) -> None:
        layer.shadows = (-100, 0, 100)
        layer.midtones = [1, 2, 3]  # type: ignore[assignment]
        layer.highlights = (-4, -5, -6)
        layer.luminosity = False

    assert_round_trip(
        _COLOR_BALANCE,
        edit,
        {
            "shadows": (-100, 0, 100),
            "midtones": (1, 2, 3),
            "highlights": (-4, -5, -6),
            "luminosity": False,
        },
    )


def test_a_color_balance_range_changes_only_itself() -> None:
    layer = _at(_open(), _COLOR_BALANCE)
    midtones, highlights, luminosity = (
        layer.midtones,
        layer.highlights,
        layer.luminosity,
    )
    layer.shadows = (9, 8, 7)
    assert (layer.midtones, layer.highlights, layer.luminosity) == (
        midtones,
        highlights,
        luminosity,
    )


def test_color_balance_levels_are_clamped_with_a_warning() -> None:
    layer = _at(_open(), _COLOR_BALANCE)
    with pytest.warns(UserWarning, match="outside -100 to 100") as caught:
        layer.shadows = (101, -300, 5)
    assert caught[0].filename == __file__
    assert layer.shadows == (100, -100, 5)


def test_the_color_balance_getters_read_plain_values() -> None:
    layer = _at(_open(), _COLOR_BALANCE)
    assert isinstance(layer.shadows, tuple)
    assert layer.luminosity is True


@pytest.mark.parametrize(
    "layer_index, attribute, value, error",
    [
        (_COLOR_BALANCE, "shadows", (1, 2), ValueError),
        (_COLOR_BALANCE, "shadows", (1, 2, 3, 4), ValueError),
        (_COLOR_BALANCE, "shadows", (1, 2, float("nan")), ValueError),
        (_COLOR_BALANCE, "shadows", (1, 2, 1.5), TypeError),
        (_COLOR_BALANCE, "shadows", 5, TypeError),
        (_COLOR_BALANCE, "shadows", (1, 2, True), TypeError),
        (_COLOR_BALANCE, "luminosity", 1, TypeError),
        (_PHOTO_FILTER, "density", 1.5, TypeError),
        (_PHOTO_FILTER, "density", True, TypeError),
        (_PHOTO_FILTER, "density", float("inf"), ValueError),
        (_PHOTO_FILTER, "luminosity", "yes", TypeError),
        (_GRADIENT_MAP, "reversed", 1, TypeError),
        (_GRADIENT_MAP, "gradient_name", 1, TypeError),
        (_GRADIENT_MAP, "gradient_name", "\ud800", ValueError),
        (_GRADIENT_MAP, "interpolation", float("nan"), ValueError),
        (_GRADIENT_MAP, "interpolation", "1", TypeError),
        (_GRADIENT_MAP, "random_seed", 1.5, TypeError),
        (_GRADIENT_MAP, "roughness", None, TypeError),
    ],
)
def test_an_invalid_struct_value_changes_nothing(
    layer_index: int, attribute: str, value: Any, error: type[Exception]
) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises(error):
        setattr(_at(psd, layer_index), attribute, value)
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


def test_photo_filter_round_trips_and_keeps_its_color() -> None:
    def edit(layer: adjustments.PhotoFilter) -> None:
        layer.density = 60
        layer.luminosity = False

    color = (lambda layer: (layer.color_space, layer.color_components, layer.xyz))(
        _at(_open(), _PHOTO_FILTER)
    )
    layer = assert_round_trip(_PHOTO_FILTER, edit, {"density": 60, "luminosity": False})
    assert (layer.color_space, layer.color_components, layer.xyz) == color


@pytest.mark.parametrize("value, stored", [(101, 100), (-5, 0), (2**40, 100)])
def test_photo_filter_density_is_clamped_with_a_warning(
    value: int, stored: int
) -> None:
    psd = _open()
    layer = _at(psd, _PHOTO_FILTER)
    with pytest.warns(UserWarning, match="outside 0 to 100") as caught:
        layer.density = value
    assert caught[0].filename == __file__
    assert layer.density == stored
    assert _at(_reopen(psd), _PHOTO_FILTER).density == stored


def test_gradient_map_scalars_round_trip() -> None:
    def edit(layer: adjustments.GradientMap) -> None:
        layer.reversed = True
        layer.dithered = True
        layer.gradient_name = "Warm"
        layer.interpolation = 0.5
        layer.random_seed = 42
        layer.show_transparency = True
        layer.use_vector_color = False
        layer.roughness = 1024

    layer = assert_round_trip(
        _GRADIENT_MAP,
        edit,
        {
            "reversed": True,
            "dithered": True,
            "gradient_name": "Warm",
            "interpolation": 0.5,
            "random_seed": 42,
            "show_transparency": True,
            "use_vector_color": False,
            "roughness": 1024,
        },
    )
    assert layer._data.name == "Warm\x00"


def test_a_gradient_map_setter_leaves_the_stops_alone() -> None:
    layer = _at(_open(), _GRADIENT_MAP)
    stops = [list(layer.color_stops or []), list(layer.transparency_stops or [])]
    layer.reversed = True
    layer.interpolation = 0.25
    assert [
        list(layer.color_stops or []),
        list(layer.transparency_stops or []),
    ] == stops


@pytest.mark.parametrize(
    "attribute, value, stored, bound",
    [
        ("interpolation", 1.5, 1.0, "outside 0 to 1"),
        ("interpolation", -1, 0.0, "outside 0 to 1"),
        ("roughness", 5000, 4096, "outside 0 to 4096"),
        ("roughness", -1, 0, "outside 0 to 4096"),
        ("random_seed", 2**32, 2**32 - 1, "outside 0 to 4.29497e"),
        ("random_seed", -1, 0, "outside 0 to 4.29497e"),
    ],
)
def test_gradient_map_values_are_clamped_with_a_warning(
    attribute: str, value: float, stored: float, bound: str
) -> None:
    psd = _open()
    layer = _at(psd, _GRADIENT_MAP)
    with pytest.warns(UserWarning, match=bound) as caught:
        setattr(layer, attribute, value)
    assert caught[0].filename == __file__
    assert getattr(layer, attribute) == stored
    _reopen(psd)


def test_gradient_map_version_3_round_trips() -> None:
    psd = PSDImage.open(full_name("layers/gradient-map-v3-linear.psd"))
    layer = _at(psd, 0)
    layer.dithered = True
    layer.gradient_name = "x"
    again = _at(_reopen(psd), 0)
    assert again.dithered is True
    assert again.gradient_name == "x"
    assert again._data.method == b"Lnr "


def test_assigning_the_current_struct_value_is_not_an_edit() -> None:
    psd = _open()
    for index, attribute in (
        (_COLOR_BALANCE, "shadows"),
        (_COLOR_BALANCE, "luminosity"),
        (_PHOTO_FILTER, "density"),
        (_GRADIENT_MAP, "interpolation"),
        (_GRADIENT_MAP, "gradient_name"),
        (_GRADIENT_MAP, "reversed"),
    ):
        layer = _at(psd, index)
        setattr(layer, attribute, getattr(layer, attribute))
    assert not psd.is_updated()
    assert psd.revision == 0


def test_an_edit_to_a_struct_adjustment_keeps_the_stored_preview() -> None:
    psd = _open()
    revision = psd.revision
    _at(psd, _COLOR_BALANCE).luminosity = False
    assert psd.revision == revision + 1
    assert not psd.is_updated()


@pytest.mark.parametrize(
    "layer_index, attribute, stored",
    [
        (_COLOR_BALANCE, "shadows", (100, 100, 100)),
        (_PHOTO_FILTER, "density", 100),
        (_GRADIENT_MAP, "interpolation", 1.0),
        (_GRADIENT_MAP, "roughness", 4096),
        (_GRADIENT_MAP, "random_seed", 2**32 - 1),
        (_BRIGHTNESS, "brightness", 150),
        (_BLACK_AND_WHITE, "red", 300),
        (_EXPOSURE, "exposure", 20.0),
    ],
)
def test_an_integer_too_large_for_a_float_is_clamped(
    layer_index: int, attribute: str, stored: Any
) -> None:
    layer = _at(_open(), layer_index)
    huge: Any = (2**1400,) * 3 if attribute == "shadows" else 2**1400
    with pytest.warns(UserWarning, match="outside"):
        setattr(layer, attribute, huge)
    assert getattr(layer, attribute) == pytest.approx(stored)


def test_a_gradient_map_getter_returns_copies() -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    layer = _at(psd, _GRADIENT_MAP)
    layer.color_stops[0].location = 7
    layer.transparency_stops[0].opacity = 7
    layer.color_stops.clear()
    layer.min_color[0] = 7
    layer.max_color.clear()
    assert not psd.is_updated()
    assert psd.low_level.tobytes() == before


def test_a_fraction_too_large_for_a_float_is_clamped() -> None:
    layer = _at(_open(), _PHOTO_FILTER)
    with pytest.warns(UserWarning, match="outside"):
        layer.density = Fraction(10**10000)  # type: ignore[assignment]
    assert layer.density == 100


def test_assigning_a_name_with_several_terminators_is_not_an_edit() -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    gradient = _at(psd, _GRADIENT_MAP)
    gradient._data.name = "x\x00\x00"
    preset = _at(psd, _BLACK_AND_WHITE)
    preset.tagged_blocks[type(preset)._KEY].data[
        b"blackAndWhitePresetFileName"
    ].value = "y\x00\x00"
    patched = psd.low_level.tobytes()
    gradient.gradient_name = gradient.gradient_name
    preset.preset_file_name = preset.preset_file_name
    assert psd.low_level.tobytes() == patched
    assert not psd.is_updated()
    assert before != patched
    gradient.gradient_name = "z"
    assert gradient._data.name == "z\x00\x00"


_POSTERIZE = 16
_THRESHOLD = 17


@pytest.mark.parametrize(
    "index, attribute, value",
    [(_POSTERIZE, "posterize", 7), (_THRESHOLD, "threshold", 200)],
)
def test_a_short_integer_adjustment_round_trips(
    index: int, attribute: str, value: int
) -> None:
    assert_round_trip(
        index, lambda layer: setattr(layer, attribute, value), {attribute: value}
    )


@pytest.mark.parametrize(
    "index, attribute, value, stored",
    [
        (_POSTERIZE, "posterize", 1, 2),
        (_POSTERIZE, "posterize", 0, 2),
        (_POSTERIZE, "posterize", -5, 2),
        (_POSTERIZE, "posterize", 256, 255),
        (_POSTERIZE, "posterize", 2**1400, 255),
        (_THRESHOLD, "threshold", 0, 1),
        (_THRESHOLD, "threshold", -1, 1),
        (_THRESHOLD, "threshold", 256, 255),
        (_THRESHOLD, "threshold", 2**1400, 255),
    ],
)
def test_a_short_integer_adjustment_clamps_with_a_warning(
    index: int, attribute: str, value: int, stored: int
) -> None:
    layer = _at(_open(), index)
    with pytest.warns(UserWarning, match="outside") as caught:
        setattr(layer, attribute, value)
    assert caught[0].filename == __file__
    assert getattr(layer, attribute) == stored


@pytest.mark.parametrize(
    "index, attribute, value",
    [
        (_POSTERIZE, "posterize", 4.5),
        (_POSTERIZE, "posterize", True),
        (_POSTERIZE, "posterize", "4"),
        (_POSTERIZE, "posterize", float("nan")),
        (_THRESHOLD, "threshold", None),
        (_THRESHOLD, "threshold", float("inf")),
    ],
)
def test_an_invalid_short_integer_leaves_the_document_unchanged(
    index: int, attribute: str, value: Any
) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises((TypeError, ValueError)):
        setattr(_at(psd, index), attribute, value)
    assert psd.low_level.tobytes() == before
    assert not psd.is_updated()


@pytest.mark.parametrize(
    "index, attribute", [(_POSTERIZE, "posterize"), (_THRESHOLD, "threshold")]
)
def test_a_short_integer_edit_marks_the_preview_stale_and_a_no_op_does_not(
    index: int, attribute: str
) -> None:
    psd = _open()
    layer = _at(psd, index)
    setattr(layer, attribute, getattr(layer, attribute))
    assert not psd.is_updated()
    setattr(layer, attribute, 9)
    assert psd.is_updated()


@pytest.mark.parametrize(
    "index, attribute", [(_POSTERIZE, "posterize"), (_THRESHOLD, "threshold")]
)
def test_a_short_integer_adjustment_without_its_block_refuses(
    index: int, attribute: str
) -> None:
    psd = _open()
    layer = _at(psd, index)
    del layer.tagged_blocks[type(layer)._KEY]
    with pytest.raises(ValueError, match="no .* block"):
        setattr(layer, attribute, 3)


def test_a_threshold_edit_in_cmyk_keeps_the_preview_the_compositor_cannot_redraw() -> (
    None
):
    psd = PSDImage.open(full_name("adjustments/threshold_cmyk.psd"))
    layer: Any = next(x for x in psd.descendants() if x.kind == "threshold")
    revision = psd.revision
    layer.threshold = 77
    assert psd.revision > revision
    assert not psd.is_updated()


_CURVES = 6
_CURVE_SET = {0: [(0, 0), (64, 100), (255, 255)], 2: [(0, 10), (255, 200)]}


def test_curves_round_trip_and_keep_the_block_consistent() -> None:
    psd = _open()
    untouched = _other_bytes(psd, _CURVES)
    _at(psd, _CURVES).points = _CURVE_SET
    reopened = _reopen(psd)
    layer = _at(reopened, _CURVES)
    assert layer.points == _CURVE_SET
    assert _other_bytes(reopened, _CURVES) == untouched
    data = layer._data
    assert data.count_map == 0b101
    assert [len(x) for x in data.data] == [3, 2]
    assert [x.channel_id for x in data.extra] == [0, 2]
    assert data.data[0][1] == (100, 64)  # stored as (output, input)


def test_curves_accept_an_empty_mapping_and_any_channel_order() -> None:
    layer = _at(_open(), _CURVES)
    layer.points = {}
    assert layer.points == {}
    layer.points = {3: [(0, 0), (9, 9)], 1: [(0, 1), (9, 8)]}
    assert list(layer.points) == [1, 3]


def test_curves_clamp_with_a_warning() -> None:
    layer = _at(_open(), _CURVES)
    with pytest.warns(UserWarning, match="outside") as caught:
        layer.points = {0: [(-5, 0), (300, 2**1400)]}
    assert caught[0].filename == __file__
    assert layer.points == {0: [(0, 0), (255, 255)]}


@pytest.mark.parametrize(
    "value",
    [
        {0: [(5, 5)]},
        {0: [(i * 10, i) for i in range(17)]},
        {0: [(0, 0), (9, 9), (5, 5)]},
        {0: [(0, 0), (5, 1), (5, 9)]},
        {5: [(0, 0), (9, 9)]},
        {0: [(0, 0, 0), (9, 9)]},
        {0: [(0, 0), (9, 4.5)]},
        {0: [(0, 0), (9, True)]},
        {0: [(0, 0), (9, float("nan"))]},
        {0: 7},
        {"a": [(0, 0), (9, 9)]},
        [(0, 0), (9, 9)],
        None,
    ],
)
def test_invalid_curves_leave_the_document_unchanged(value: Any) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises((TypeError, ValueError)):
        _at(psd, _CURVES).points = value
    assert psd.low_level.tobytes() == before
    assert not psd.is_updated()


def test_a_curves_edit_marks_the_preview_stale_and_a_no_op_does_not() -> None:
    psd = _open()
    layer = _at(psd, _CURVES)
    layer.points = layer.points
    assert not psd.is_updated()
    layer.points = _CURVE_SET
    assert psd.is_updated()


def test_curves_points_are_a_copy() -> None:
    layer = _at(_open(), _CURVES)
    layer.points[0].append((1, 1))  # type: ignore[index]
    layer.points[9] = []  # type: ignore[index]
    assert len(layer.points[0]) == 3  # type: ignore[index]
    assert 9 not in layer.points  # type: ignore[operator]


def test_curves_without_a_point_block_read_none_and_refuse_writes() -> None:
    psd = _open()
    layer = _at(psd, _CURVES)
    layer._data.is_map = True
    assert layer.points is None
    with pytest.raises(ValueError, match="version 1 point curves"):
        layer.points = _CURVE_SET
    layer._data.is_map = False
    layer._data.version = 4
    with pytest.raises(ValueError, match="version 1 point curves"):
        layer.points = _CURVE_SET
    del layer.tagged_blocks[adjustments.Curves._KEY]
    assert layer.points is None
    with pytest.raises(ValueError, match="no curves block"):
        layer.points = _CURVE_SET


def test_a_curves_edit_changes_the_composite() -> None:
    pytest.importorskip("scipy")
    psd = _open()
    before = psd.composite(force=True).tobytes()
    _at(psd, _CURVES).points = {0: [(0, 255), (255, 0)]}
    assert psd.composite(force=True).tobytes() != before


@pytest.mark.parametrize("name", ["data", "extra"])
def test_the_raw_curves_accessors_warn(name: str) -> None:
    layer = _at(_open(), _CURVES)
    with pytest.warns(DeprecationWarning, match=f"Curves.{name} is deprecated") as w:
        getattr(layer, name)
    assert w[0].filename == __file__


def test_grayscale_curves_take_channel_one_only() -> None:
    psd = PSDImage.open(full_name("adjustments/curves_grayscale.psd"))
    layer: Any = next(x for x in psd.descendants() if x.kind == "curves")
    with pytest.raises(ValueError, match="channel 0"):
        layer.points = {0: [(0, 255), (255, 0)]}
    layer.points = {1: [(0, 255), (255, 0)]}
    assert layer.points == {1: [(0, 255), (255, 0)]}


def test_version_one_points_without_extra_records_read_edit_and_reopen() -> None:
    psd = _open()
    layer = _at(psd, _CURVES)
    layer._data.extra = None
    layer._data.count_map = 0b1010
    layer._data.data[:] = [[(0, 0), (9, 9)], [(3, 1), (200, 250)]]
    assert layer.points == {1: [(0, 0), (9, 9)], 3: [(1, 3), (250, 200)]}
    layer.points = {1: [(0, 0), (9, 9)], 3: [(1, 4), (250, 200)]}
    reopened = _at(_reopen(psd), _CURVES)
    assert reopened.points == {1: [(0, 0), (9, 9)], 3: [(1, 4), (250, 200)]}
    assert [x.channel_id for x in reopened._data.extra] == [1, 3]


def test_assigning_the_same_points_to_an_extra_less_block_changes_nothing() -> None:
    psd = _open()
    layer = _at(psd, _CURVES)
    layer._data.extra = None
    before = psd.low_level.tobytes()
    revision = psd.revision
    layer.points = layer.points
    assert layer._data.extra is None
    assert psd.low_level.tobytes() == before
    assert psd.revision == revision
    assert not psd.is_updated()


_LEVELS = 5


def test_levels_round_trip_and_keep_the_other_records_byte_identical() -> None:
    psd = _open()
    untouched = _other_bytes(psd, _LEVELS)
    layer = _at(psd, _LEVELS)
    before = layer.levels
    data = layer._data
    tail = [r.tobytes() for r in list(data)[4:]]
    version, extra_version, count = data.version, data.extra_version, len(data)
    layer.levels = {
        0: {"input_floor": 10, "gamma": 1.5},
        2: {"output_ceiling": 200, "input_ceiling": 240},
    }
    expected = {ch: dict(fields) for ch, fields in before.items()}
    expected[0].update(input_floor=10, gamma=1.5)
    expected[2].update(output_ceiling=200, input_ceiling=240)
    assert [r.tobytes() for r in list(data)[4:]] == tail
    reopened = _reopen(psd)
    layer = _at(reopened, _LEVELS)
    assert layer.levels == expected
    assert _other_bytes(reopened, _LEVELS) == untouched
    assert [r.tobytes() for r in list(layer._data)[4:]] == tail
    assert layer._data.version == version
    assert layer._data.extra_version == extra_version
    assert len(layer._data) == count


def test_levels_gamma_is_a_float_stored_in_hundredths() -> None:
    layer = _at(_open(), _LEVELS)
    layer.levels = {0: {"gamma": 2.55}}
    assert layer._data[0].gamma == 255
    assert layer.levels[0]["gamma"] == pytest.approx(2.55)  # type: ignore[index]


def test_levels_clamp_with_a_warning() -> None:
    layer = _at(_open(), _LEVELS)
    with pytest.warns(UserWarning, match="outside") as caught:
        layer.levels = {0: {"gamma": 50, "input_floor": -3, "output_ceiling": 999}}
    assert caught[0].filename == __file__
    record = layer.levels[0]  # type: ignore[index]
    assert (record["gamma"], record["input_floor"], record["output_ceiling"]) == (
        9.99,
        0,
        255,
    )


@pytest.mark.parametrize(
    "value",
    [
        {0: {"input_floor": 200, "input_ceiling": 100}},
        {0: {"input_floor": 100, "input_ceiling": 100}},
        {0: {"bogus": 1}},
        {0: {"gamma": True}},
        {0: {"gamma": float("nan")}},
        {0: {"input_floor": 1.5}},
        {0: {"input_floor": 9}, 7: {"input_floor": 9}},
        {0: 5},
        {"a": {"input_floor": 9}},
        [(0, 1)],
        None,
    ],
)
def test_invalid_levels_leave_the_document_unchanged(value: Any) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    with pytest.raises((TypeError, ValueError)):
        _at(psd, _LEVELS).levels = value
    assert psd.low_level.tobytes() == before
    assert not psd.is_updated()


def test_a_levels_edit_marks_the_preview_stale_and_a_no_op_does_not() -> None:
    psd = _open()
    layer = _at(psd, _LEVELS)
    layer.levels = layer.levels
    assert not psd.is_updated()
    layer.levels = {0: {"input_floor": 9}}
    assert psd.is_updated()


def test_levels_are_a_copy() -> None:
    layer = _at(_open(), _LEVELS)
    layer.levels[0]["input_floor"] = 99  # type: ignore[index]
    layer.levels[9] = {}  # type: ignore[index]
    assert layer.levels[0]["input_floor"] != 99  # type: ignore[index]
    assert 9 not in layer.levels  # type: ignore[operator]


def test_levels_without_a_block_read_none_and_refuse_writes() -> None:
    layer = _at(_open(), _LEVELS)
    del layer.tagged_blocks[adjustments.Levels._KEY]
    assert layer.levels is None
    with pytest.raises(ValueError, match="no levels block"):
        layer.levels = {0: {"input_floor": 9}}


def test_a_levels_edit_changes_the_composite() -> None:
    pytest.importorskip("scipy")
    psd = _open()
    before = psd.composite(force=True).tobytes()
    _at(psd, _LEVELS).levels = {0: {"output_floor": 255, "output_ceiling": 0}}
    assert psd.composite(force=True).tobytes() != before


@pytest.mark.parametrize("name", ["data", "master"])
def test_the_raw_levels_accessors_warn(name: str) -> None:
    layer = _at(_open(), _LEVELS)
    with pytest.warns(DeprecationWarning, match=f"Levels.{name} is deprecated") as w:
        getattr(layer, name)
    assert w[0].filename == __file__


def test_grayscale_levels_take_channel_one_only() -> None:
    layer = _at(_open(), _LEVELS)
    layer._psd.low_level.header.color_mode = ColorMode.GRAYSCALE
    assert list(layer.levels) == [1]  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="channel 0"):
        layer.levels = {0: {"input_floor": 9}}
    layer.levels = {1: {"input_floor": 9}}
    assert layer.levels[1]["input_floor"] == 9  # type: ignore[index]


def test_cmyk_levels_take_the_master_and_four_channels() -> None:
    layer = _at(_open(), _LEVELS)
    layer._psd.low_level.header.color_mode = ColorMode.CMYK
    assert list(layer.levels) == [0, 1, 2, 3, 4]  # type: ignore[arg-type]
    layer.levels = {4: {"input_floor": 9}}
    assert layer.levels[4]["input_floor"] == 9  # type: ignore[index]
    with pytest.raises(ValueError, match="channel 5"):
        layer.levels = {5: {"input_floor": 9}}


def test_levels_with_fewer_records_than_a_channel_refuse_the_channel() -> None:
    layer = _at(_open(), _LEVELS)
    del layer._data[2:]  # a hand-built block; a read always yields 29 records
    assert list(layer.levels) == [0, 1]  # type: ignore[arg-type]
    before = [r.input_floor for r in layer._data]
    with pytest.raises(ValueError, match="channel 2"):
        layer.levels = {2: {"input_floor": 9}}
    assert [r.input_floor for r in layer._data] == before


_HUE_SATURATION = 9
_TAILED = "adjustments/huesaturation_rgb.psd"  # carries the midpoint triples


def _tailed() -> PSDImage:
    return PSDImage.open(full_name(_TAILED))


def _hue_layer(psd: PSDImage) -> Any:
    return next(layer for layer in psd.descendants() if layer.kind == "huesaturation")


def _midpoints(layer: Any) -> tuple[int, ...]:
    return struct.unpack(">18h", layer._data.unknown[:36])[0::3]


def test_hue_saturation_round_trips_and_keeps_the_rest_byte_identical() -> None:
    psd = _open()
    untouched = _other_bytes(psd, _HUE_SATURATION)
    layer = _at(psd, _HUE_SATURATION)
    ranges = layer.ranges
    layer.enable_colorization = True
    layer.colorization = (-120, 50, 10)
    layer.master = [10, -20, 30]
    layer.ranges = [((10, 20, 30, 40), (1, 2, 3)), *ranges[1:]]
    reopened = _reopen(psd)
    layer = _at(reopened, _HUE_SATURATION)
    assert layer.enable_colorization is True
    assert layer.colorization == (-120, 50, 10)
    assert layer.master == (10, -20, 30)
    assert layer.ranges == [((10, 20, 30, 40), (1, 2, 3)), *ranges[1:]]
    assert _other_bytes(reopened, _HUE_SATURATION) == untouched


def test_a_moved_range_moves_its_midpoint_and_nothing_else_in_the_tail() -> None:
    psd = _tailed()
    layer = _hue_layer(psd)
    before = layer._data.unknown
    ranges = layer.ranges
    # 347 to 42 spans the wrap; its 27.5 degrees past 347 round up to 15.
    ranges[2] = ((330, 347, 42, 65), ranges[2][1])
    layer.ranges = ranges
    after = _hue_layer(_reopen(psd))._data.unknown
    assert _midpoints(layer)[2] == 15
    assert after == layer._data.unknown
    unchanged = [i for i in range(36) if not 12 <= i < 14]
    assert all(after[i] == before[i] for i in unchanged)


def test_a_settings_only_edit_leaves_the_tail_untouched() -> None:
    layer = _hue_layer(_tailed())
    before = layer._data.unknown
    layer.ranges = [(band, (5, 6, 7)) for band, _ in layer.ranges]
    layer.master = (1, 2, 3)
    assert layer._data.unknown == before


def test_a_block_without_a_tail_stays_without_one() -> None:
    layer = _at(_open(), _HUE_SATURATION)
    assert layer._data.unknown == b""
    layer.ranges = [((1, 2, 3, 4), (0, 0, 0))] * 6
    assert layer._data.unknown == b""


def test_the_hue_saturation_tail_past_the_midpoints_survives() -> None:
    psd = PSDImage.open(full_name("clipping-alpha/adjustment_clip_huesaturation.psd"))
    layer = _hue_layer(psd)
    rest = layer._data.unknown[36:]
    assert rest
    layer.ranges = [((1, 2, 3, 4), (0, 0, 0))] * 6
    assert _hue_layer(_reopen(psd))._data.unknown[36:] == rest


def test_hue_saturation_values_are_clamped_with_a_warning() -> None:
    layer = _at(_open(), _HUE_SATURATION)
    with pytest.warns(UserWarning, match="outside") as caught:
        layer.master = (500, -500, 101)
        layer.colorization = (0, -5, 0)
        layer.ranges = [((-1, 360, 5, 6), (181, 0, 0))] * 6
    assert all(w.filename == __file__ for w in caught)
    assert layer.master == (180, -100, 100)
    assert layer.colorization == (0, 0, 0)
    assert layer.ranges[0] == ((0, 359, 5, 6), (180, 0, 0))


def test_the_hue_saturation_getters_read_copies() -> None:
    layer = _at(_open(), _HUE_SATURATION)
    ranges = layer.ranges
    assert isinstance(ranges, list)
    ranges[0] = ((1, 2, 3, 4), (9, 9, 9))
    assert layer.ranges[0] != ranges[0]
    assert isinstance(layer.ranges[0][0], tuple)


@pytest.mark.parametrize(
    "name, value, error",
    [
        ("master", (1, 2), ValueError),
        ("master", (1, 2, 3, 4), ValueError),
        ("master", (1, 2, float("nan")), ValueError),
        ("master", (1, 2, 1.5), TypeError),
        ("master", (1, 2, True), TypeError),
        ("master", 5, TypeError),
        ("colorization", (1, 2), ValueError),
        ("enable_colorization", 1, TypeError),
        ("ranges", [((1, 2, 3, 4), (0, 0, 0))] * 5, ValueError),
        ("ranges", [((1, 2, 3, 4), (0, 0, 0))] * 7, ValueError),
        ("ranges", 5, TypeError),
        ("ranges", [((1, 2, 3), (0, 0, 0))] * 6, ValueError),
        ("ranges", [((1, 2, 3, 4), (0, 0))] * 6, ValueError),
        ("ranges", [((1, 2, 3, 4),)] * 6, TypeError),
        (
            "ranges",
            [((1, 2, 3, 4), (0, 0, 0))] * 5 + [((1, 2, 3, 4.5), (0, 0, 0))],
            TypeError,
        ),
    ],
)
def test_an_invalid_hue_saturation_value_leaves_the_document_unchanged(
    name: str, value: Any, error: type[Exception]
) -> None:
    psd = _tailed()
    before = psd.low_level.tobytes()
    revision = psd.revision
    with pytest.raises(error):
        setattr(_hue_layer(psd), name, value)
    assert psd.low_level.tobytes() == before
    assert psd.revision == revision
    assert not psd.is_updated()


def test_a_hue_saturation_edit_marks_the_preview_stale_and_an_equal_one_does_not() -> (
    None
):
    psd = _open()
    layer = _at(psd, _HUE_SATURATION)
    layer.master = layer.master
    layer.ranges = layer.ranges
    assert not psd.is_updated()
    layer.master = (1, 2, 3)
    assert psd.is_updated()


def test_a_missing_hue_saturation_block_reads_none_and_refuses_writes() -> None:
    layer = _at(_open(), _HUE_SATURATION)
    del layer.tagged_blocks[Tag.HUE_SATURATION]
    assert layer.ranges is None
    assert layer.master is None
    with pytest.raises(ValueError):
        layer.master = (1, 2, 3)
    with pytest.raises(ValueError):
        layer.ranges = [((1, 2, 3, 4), (0, 0, 0))] * 6


def test_a_hue_saturation_edit_changes_the_composite() -> None:
    pytest.importorskip("scipy")
    psd = _open()
    before = psd.composite(force=True).tobytes()
    _at(psd, _HUE_SATURATION).master = (90, 0, 0)
    assert psd.composite(force=True).tobytes() != before


def test_the_hue_saturation_data_getter_warns() -> None:
    layer = _at(_open(), _HUE_SATURATION)
    with pytest.deprecated_call(match="HueSaturation.data"):
        assert layer.data == layer._data.items


@pytest.mark.parametrize("mode", [ColorMode.CMYK, ColorMode.GRAYSCALE])
def test_a_hue_saturation_edit_keeps_the_preview_in_modes_the_compositor_skips(
    mode: ColorMode,
) -> None:
    psd = _open()
    psd.low_level.header.color_mode = mode
    revision = psd.revision
    _at(psd, _HUE_SATURATION).master = (1, 2, 3)
    assert psd.revision > revision
    assert not psd.is_updated()


_BANDS = "adjustments/huesaturation_bands_rgb.psd"  # one edited band per layer, from Photoshop


def test_a_set_band_stores_the_midpoint_photoshop_stored_for_it() -> None:
    probe = PSDImage.open(full_name(_BANDS))
    layers: list[Any] = [x for x in probe.descendants() if x.kind == "huesaturation"]
    edited = [(x, i) for x in layers for i, (b, s) in enumerate(x.ranges) if any(s)]
    assert len(edited) >= 8
    for source, i in edited:
        target = _hue_layer(PSDImage.open(full_name(_BANDS)))
        ranges = target.ranges
        ranges[i] = (source.ranges[i][0], ranges[i][1])
        target.ranges = ranges
        assert _midpoints(target)[i] == _midpoints(source)[i], source.name


_CHANNEL_MIXER = 13
_MIXER_RGB = "adjustments/channelmixer_rgb.psd"
_MIXER_CMYK = "adjustments/channelmixer_cmyk.psd"


def _mixer(path: str, name: str) -> Any:
    psd = PSDImage.open(full_name(path))
    return next(layer for layer in psd if layer.name == name)


def test_channel_mixer_round_trips_and_keeps_the_rest_byte_identical() -> None:
    psd = _open()
    untouched = _other_bytes(psd, _CHANNEL_MIXER)
    layer = _at(psd, _CHANNEL_MIXER)
    layer.monochrome = True
    layer.coefficients = [[i * 5 + j - 10 for j in range(5)] for i in range(4)]
    reopened = _reopen(psd)
    layer = _at(reopened, _CHANNEL_MIXER)
    assert layer.monochrome is True
    assert layer.coefficients == [[i * 5 + j - 10 for j in range(5)] for i in range(4)]
    assert _other_bytes(reopened, _CHANNEL_MIXER) == untouched


@pytest.mark.parametrize(
    ("path", "name", "mono", "rows"),
    [
        (
            _MIXER_RGB,
            "color",
            False,
            [[11, 12, 13, 0, 14], [21, 22, 23, 0, 24], [31, 32, 33, 0, 34], [0] * 5],
        ),
        (_MIXER_RGB, "mono", True, [[41, 42, 43, 0, 44], *([[0] * 5] * 3)]),
        (
            _MIXER_CMYK,
            "color",
            False,
            [[r * 10 + c for c in range(1, 6)] for r in range(1, 5)],
        ),
        (_MIXER_CMYK, "mono", True, [[51, 52, 53, 54, 55], *([[0] * 5] * 3)]),
    ],
)
def test_the_coefficients_are_what_photoshop_stored(
    path: str, name: str, mono: bool, rows: list[list[int]]
) -> None:
    layer = _mixer(path, name)
    assert layer.monochrome is mono
    assert layer.coefficients == rows
    block = _block_bytes(layer)
    layer.coefficients = rows
    assert _block_bytes(layer) == block


def test_the_coefficients_clamp_to_the_range_photoshop_stores() -> None:
    limits = _mixer(_MIXER_RGB, "limits")
    mine = _mixer(_MIXER_RGB, "color")
    with pytest.warns(UserWarning, match="outside") as caught:
        mine.coefficients = [
            [300, -300, 250, 0, 201],
            [-201, 200, -200, 0, 0],
            [1, 2, 3, 0, 4],
            [0] * 5,
        ]
    assert all(w.filename == __file__ for w in caught)
    assert mine.coefficients == limits.coefficients
    assert _block_bytes(mine) == _block_bytes(limits)


def test_the_channel_mixer_getters_read_copies() -> None:
    layer = _at(_open(), _CHANNEL_MIXER)
    before = layer._data.data[:], layer._data.unknown
    layer.coefficients[0][0] = 99
    layer.coefficients.append([1] * 5)
    assert (layer._data.data, layer._data.unknown) == before


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("monochrome", 1, TypeError),
        ("monochrome", None, TypeError),
        ("coefficients", [[0] * 5] * 3, ValueError),
        ("coefficients", [[0] * 5] * 5, ValueError),
        ("coefficients", 5, TypeError),
        ("coefficients", [[0] * 4] * 4, ValueError),
        ("coefficients", [[0] * 6] * 4, ValueError),
        ("coefficients", [[0] * 5] * 3 + [[0, 0, 0, 0, 1.5]], TypeError),
        ("coefficients", [[0] * 5] * 3 + [5], TypeError),
        ("coefficients", [[0] * 5] * 3 + [[True, 0, 0, 0, 0]], TypeError),
    ],
)
def test_an_invalid_channel_mixer_value_leaves_the_document_unchanged(
    name: str, value: Any, error: type[Exception]
) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    revision = psd.revision
    with pytest.raises(error):
        setattr(_at(psd, _CHANNEL_MIXER), name, value)
    assert psd.low_level.tobytes() == before
    assert psd.revision == revision
    assert not psd.is_updated()


def test_a_channel_mixer_edit_marks_the_preview_stale_and_a_no_op_does_not() -> None:
    psd = _open()
    layer = _at(psd, _CHANNEL_MIXER)
    layer.coefficients = layer.coefficients
    layer.monochrome = layer.monochrome
    assert psd.revision == 0
    assert not psd.is_updated()
    layer.monochrome = True
    layer.coefficients = [[1] * 5] * 4
    assert psd.revision == 2
    assert psd.is_updated()


def test_a_block_without_a_matrix_tail_reads_one_row_and_keeps_that_shape() -> None:
    layer = _at(_open(), _CHANNEL_MIXER)
    layer._data.unknown = b""
    assert layer.coefficients == [[100, 0, 0, 0, 0]]
    layer.coefficients = [[1, 2, 3, 4, 5]]
    assert layer._data.data == [1, 2, 3, 4, 5]
    assert layer._data.unknown == b""
    with pytest.raises(ValueError):
        layer.coefficients = [[1, 2, 3, 4, 5]] * 4


def test_a_mixer_that_lacks_rows_keeps_the_stored_preview() -> None:
    psd = _open()
    layer = _at(psd, _CHANNEL_MIXER)
    layer._data.unknown = b""
    layer.coefficients = [[1, 2, 3, 4, 5]]
    assert psd.revision == 1
    assert not psd.is_updated()
    # Monochrome needs the first row only, so it can be drawn.
    layer.monochrome = True
    assert psd.is_updated()


def test_bytes_past_the_matrix_survive_a_write() -> None:
    layer = _at(_open(), _CHANNEL_MIXER)
    layer._data.unknown += b"\x01\x02\x03"
    layer.coefficients = [[7] * 5] * 4
    assert layer._data.unknown[-3:] == b"\x01\x02\x03"
    assert layer.coefficients == [[7] * 5] * 4


def test_a_missing_channel_mixer_block_reads_none_and_refuses_writes() -> None:
    layer = _at(_open(), _CHANNEL_MIXER)
    del layer.tagged_blocks[Tag.CHANNEL_MIXER]
    assert layer.coefficients is None
    assert layer.monochrome is None
    with pytest.raises(ValueError):
        layer.monochrome = True
    with pytest.raises(ValueError):
        layer.coefficients = [[0] * 5] * 4


def test_the_channel_mixer_data_getter_warns() -> None:
    layer = _at(_open(), _CHANNEL_MIXER)
    with pytest.deprecated_call(match="ChannelMixer.data"):
        assert layer.data == layer.coefficients[0]


def test_bytes_beyond_four_rows_are_not_read_as_coefficients() -> None:
    layer = _at(_open(), _CHANNEL_MIXER)
    layer._data.unknown += b"\x00\x07" * 5
    assert len(layer.coefficients) == 4
    layer.coefficients = [[9] * 5] * 4
    assert layer._data.unknown[30:] == b"\x00\x07" * 5


_SELECTIVE_COLOR = 18
_SELECTIVE_RGB = "adjustments/selectivecolor_rgb.psd"
_SELECTIVE_CMYK = "adjustments/selectivecolor_cmyk.psd"
_SELECTIVE_NAMES = (
    "reds",
    "yellows",
    "greens",
    "cyans",
    "blues",
    "magentas",
    "whites",
    "neutrals",
    "blacks",
)


def _selective(path: str, name: str) -> Any:
    psd = PSDImage.open(full_name(path))
    return next(layer for layer in psd if layer.name == name)


def _ramp(base: int, step: int, limit: bool = True) -> dict[str, tuple[int, ...]]:
    """Return the fixture's values: nine colours of four, counting from *base*."""
    result = {}
    for i, name in enumerate(_SELECTIVE_NAMES):
        values = [base + step * (i * 4 + k) for k in range(4)]
        result[name] = tuple(max(-100, min(100, v)) if limit else v for v in values)
    return result


def test_selective_color_round_trips_and_keeps_the_rest_byte_identical() -> None:
    psd = _open()
    untouched = _other_bytes(psd, _SELECTIVE_COLOR)
    layer = _at(psd, _SELECTIVE_COLOR)
    layer.method = 1
    layer.corrections = _ramp(-20, 2)
    reopened = _reopen(psd)
    layer = _at(reopened, _SELECTIVE_COLOR)
    assert layer.method == 1
    assert layer.corrections == _ramp(-20, 2)
    assert _other_bytes(reopened, _SELECTIVE_COLOR) == untouched


@pytest.mark.parametrize(
    ("path", "name", "method", "base"),
    [
        (_SELECTIVE_RGB, "relative", 0, -50),
        (_SELECTIVE_RGB, "absolute", 1, -45),
        (_SELECTIVE_CMYK, "relative", 0, -50),
        (_SELECTIVE_CMYK, "absolute", 1, -45),
    ],
)
def test_the_corrections_are_what_photoshop_stored(
    path: str, name: str, method: int, base: int
) -> None:
    layer = _selective(path, name)
    assert layer.method == method
    assert layer.corrections == _ramp(base, 3)
    assert layer.data[0] == (0, 0, 0, 0)  # not a colour
    block = _block_bytes(layer)
    layer.corrections = _ramp(base, 3)
    layer.method = method
    assert _block_bytes(layer) == block


def test_the_corrections_clamp_to_the_range_photoshop_stores() -> None:
    limits = _selective(_SELECTIVE_RGB, "limits")
    mine = _selective(_SELECTIVE_RGB, "relative")
    with pytest.warns(UserWarning, match="outside") as caught:
        mine.corrections = _ramp(150, -9, limit=False)
    assert all(w.filename == __file__ for w in caught)
    assert mine.corrections == limits.corrections
    assert _block_bytes(mine) == _block_bytes(limits)


def test_assigning_some_colors_changes_only_those() -> None:
    layer = _selective(_SELECTIVE_RGB, "relative")
    before = layer.corrections
    layer.corrections = {"greens": (1, 2, 3, 4)}
    assert layer.corrections == {**before, "greens": (1, 2, 3, 4)}
    assert layer.data[0] == (0, 0, 0, 0)


def test_the_selective_color_getters_read_copies() -> None:
    layer = _at(_open(), _SELECTIVE_COLOR)
    before = list(layer._data.data)
    layer.corrections["reds"] = (9, 9, 9, 9)
    layer.corrections.clear()
    assert layer._data.data == before


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("method", 2, ValueError),
        ("method", -1, ValueError),
        ("method", True, TypeError),
        ("method", 1.5, TypeError),
        ("method", None, TypeError),
        ("corrections", [("reds", (0, 0, 0, 0))], TypeError),
        ("corrections", {"reds": (0, 0, 0)}, ValueError),
        ("corrections", {"reds": (0, 0, 0, 0, 0)}, ValueError),
        ("corrections", {"reds": 5}, TypeError),
        ("corrections", {"reds": (0, 0, 0, 1.5)}, TypeError),
        ("corrections", {"reds": (0, 0, 0, True)}, TypeError),
        ("corrections", {"purples": (0, 0, 0, 0)}, ValueError),
        ("corrections", {0: (0, 0, 0, 0)}, ValueError),
        ("corrections", {"reds": (1, 1, 1, 1), "blues": (0, 0, 0)}, ValueError),
    ],
)
def test_an_invalid_selective_color_value_leaves_the_document_unchanged(
    name: str, value: Any, error: type[Exception]
) -> None:
    psd = _open()
    before = psd.low_level.tobytes()
    revision = psd.revision
    with pytest.raises(error):
        setattr(_at(psd, _SELECTIVE_COLOR), name, value)
    assert psd.low_level.tobytes() == before
    assert psd.revision == revision
    assert not psd.is_updated()


def test_a_selective_color_edit_marks_the_preview_stale_and_a_no_op_does_not() -> None:
    psd = _open()
    layer = _at(psd, _SELECTIVE_COLOR)
    layer.corrections = layer.corrections
    layer.method = layer.method
    assert psd.revision == 0
    assert not psd.is_updated()
    layer.method = 1
    layer.corrections = {"reds": (1, 2, 3, 4)}
    assert psd.revision == 2
    assert psd.is_updated()


def test_a_block_with_fewer_records_refuses_a_missing_color() -> None:
    layer = _at(_open(), _SELECTIVE_COLOR)
    del layer._data.data[5:]
    assert list(layer.corrections) == list(_SELECTIVE_NAMES[:4])
    layer.corrections = {"cyans": (1, 2, 3, 4)}
    with pytest.raises(ValueError):
        layer.corrections = {"blues": (1, 2, 3, 4)}
    assert len(layer._data.data) == 5


def test_a_missing_selective_color_block_reads_none_and_refuses_writes() -> None:
    layer = _at(_open(), _SELECTIVE_COLOR)
    del layer.tagged_blocks[Tag.SELECTIVE_COLOR]
    assert layer.method is None
    assert layer.corrections is None
    with pytest.raises(ValueError):
        layer.method = 1
    with pytest.raises(ValueError):
        layer.corrections = {"reds": (0, 0, 0, 0)}


def test_the_selective_color_data_getter_warns() -> None:
    layer = _at(_open(), _SELECTIVE_COLOR)
    with pytest.deprecated_call(match="SelectiveColor.data"):
        assert len(layer.data) == 10


_FILL_RGB = "adjustments/solidcolorfill_rgb.psd"
_FILL_CMYK = "adjustments/solidcolorfill_cmyk.psd"
_FILL_GRAY = "adjustments/solidcolorfill_gray.psd"
_FILL_LAB = "descriptors/lab-color-swatches.psd"


def _fill_in(psd: PSDImage, name: str) -> Any:
    return next(layer for layer in psd.descendants() if layer.name == name)


def _fill(path: str, name: str = "plain") -> Any:
    return _fill_in(PSDImage.open(full_name(path)), name)


def _stored(layer: Any) -> dict[bytes, float]:
    color = layer._data[b"Clr "]
    return {key: color[key].value for key in color}


@pytest.mark.parametrize(
    ("path", "expected", "stored"),
    [
        (_FILL_RGB, (200 / 255, 100 / 255, 50 / 255), (200.0, 100.0, 50.0)),
        (_FILL_CMYK, (0.8, 0.3, 0.1, 0.05), (80.0, 30.0, 10.0, 5.0)),
        (_FILL_GRAY, (0.75,), (25.0,)),
    ],
)
def test_the_color_is_what_photoshop_stored(
    path: str, expected: tuple[float, ...], stored: tuple[float, ...]
) -> None:
    layer = _fill(path)
    assert layer.color == pytest.approx(expected, abs=1e-6)
    assert tuple(_stored(layer).values()) == pytest.approx(stored, abs=1e-5)
    block = _block_bytes(layer)
    layer.color = layer.color
    assert _block_bytes(layer) == block
    assert layer._psd.revision == 0


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (_FILL_RGB, (0.2, 0.4, 0.6)),
        (_FILL_CMYK, (0.1, 0.2, 0.3, 0.4)),
        (_FILL_GRAY, (0.5,)),
    ],
)
def test_a_color_round_trips_and_renders(path: str, value: tuple[float, ...]) -> None:
    psd = PSDImage.open(full_name(path))
    layer: Any = psd[1]
    layer.color = value
    reopened = _reopen(psd)
    again: Any = reopened[1]
    assert again.color == pytest.approx(value, abs=1e-6)
    drawn: Any = reopened.composite(force=True).getpixel((4, 4))
    pixel = drawn if isinstance(drawn, tuple) else (drawn,)
    expected = tuple(round(v * 255) for v in value)
    assert pixel[: len(expected)] == pytest.approx(expected, abs=1)


def test_a_lab_color_round_trips() -> None:
    layer = _fill(_FILL_LAB, "Lab 100 0 0")
    assert layer.color.space == "lab"
    assert layer.color == pytest.approx((100.0, 0.0, 0.0))
    layer.color = (50.0, -32.0, 62.0)
    again = _fill_in(_reopen(layer._psd), "Lab 100 0 0")
    assert again.color == pytest.approx((50.0, -32.0, 62.0), abs=1e-6)
    assert _stored(again)[b"Lmnc"] == pytest.approx(50.0)


def test_a_color_edit_changes_only_the_color_values() -> None:
    layer = _fill(_FILL_CMYK)
    keys = list(layer._data[b"Clr "])
    elements = [type(layer._data[b"Clr "][key]) for key in keys]
    layer.color = (0.0, 0.5, 1.0, 0.25)
    assert list(layer._data[b"Clr "]) == keys
    assert [type(layer._data[b"Clr "][key]) for key in keys] == elements
    assert tuple(_stored(layer).values()) == pytest.approx((0.0, 50.0, 100.0, 25.0))


def test_a_color_outside_the_unit_range_is_clamped_with_a_warning() -> None:
    layer = _fill(_FILL_RGB)
    with pytest.warns(UserWarning, match="outside 0 to 1") as caught:
        layer.color = (-1, 0.5, 2)
    assert all(w.filename == __file__ for w in caught)
    assert layer.color == pytest.approx((0.0, 0.5, 1.0))


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ((0.1, 0.2), ValueError),
        ((0.1, 0.2, 0.3, 0.4), ValueError),
        ((float("nan"), 0, 0), ValueError),
        ((float("inf"), 0, 0), ValueError),
        ((True, 0, 0), TypeError),
        (("a", 0, 0), TypeError),
        ("abc", TypeError),
        (b"abc", TypeError),
        (0.5, TypeError),
        (None, TypeError),
        ({0.1, 0.2, 0.3}, TypeError),
        ({0: 0.1, 1: 0.2, 2: 0.3}, TypeError),
    ],
)
def test_an_invalid_color_raises_before_anything_changes(
    value: Any, error: type[Exception]
) -> None:
    layer = _fill(_FILL_RGB)
    block = _block_bytes(layer)
    with pytest.raises(error):
        layer.color = value
    assert _block_bytes(layer) == block
    assert layer._psd.revision == 0


def test_a_color_the_document_mode_cannot_hold_is_refused() -> None:
    layer = _fill(_FILL_RGB)
    layer._data[b"Clr "].classID = b"HSBC"
    block = _block_bytes(layer)
    with pytest.raises(ValueError, match="HSBC"):
        layer.color = (0.1, 0.2, 0.3)
    assert _block_bytes(layer) == block


def test_a_spot_color_loses_its_swatch_when_the_color_changes() -> None:
    layer = _fill(_FILL_RGB)
    color = layer._data[b"Clr "]
    color[b"Bk  "] = String("PANTONE+ Solid Coated\x00")
    color[b"Nm  "] = String("PANTONE 395 C\x00")
    color[b"bookID"] = Integer(3060)
    layer.color = layer.color
    assert b"Nm  " in color
    layer.color = (0.1, 0.2, 0.3)
    assert list(color) == [b"Rd  ", b"Grn ", b"Bl  "]


def test_a_float_rgb_color_is_written_in_its_own_keys() -> None:
    layer = _fill(_FILL_RGB)
    color = layer._data[b"Clr "]
    for old, new in (
        (b"Rd  ", b"redFloat"),
        (b"Grn ", b"greenFloat"),
        (b"Bl  ", b"blueFloat"),
    ):
        color[new] = Double(color.pop(old).value / 255)
    layer.color = (0.25, 0.5, 0.75)
    assert [color[k].value for k in (b"redFloat", b"greenFloat", b"blueFloat")] == [
        0.25,
        0.5,
        0.75,
    ]
    assert layer.color == (0.25, 0.5, 0.75)


def test_a_color_edit_marks_the_preview_stale() -> None:
    psd = PSDImage.open(full_name(_FILL_RGB))
    layer: Any = psd[1]
    assert not psd.is_updated()
    layer.color = (0.0, 1.0, 0.0)
    assert psd.is_updated()
    assert psd.revision == 1


def test_a_missing_color_reads_none_and_refuses_writes() -> None:
    layer = _fill(_FILL_RGB)
    del layer._data[b"Clr "]
    assert layer.color is None
    with pytest.raises(ValueError):
        layer.color = (0, 0, 0)
    del layer.tagged_blocks[Tag.SOLID_COLOR_SHEET_SETTING]
    assert layer.color is None
    with pytest.raises(ValueError):
        layer.color = (0, 0, 0)


def test_the_solid_color_data_getter_warns() -> None:
    with pytest.deprecated_call(match="SolidColorFill.data"):
        assert _fill(_FILL_RGB).data is not None


@pytest.mark.parametrize("element", [Integer(5), Bool(True)])
def test_a_color_element_that_cannot_hold_a_float_is_refused_whole(
    element: Any,
) -> None:
    layer = _fill(_FILL_RGB)
    layer._data[b"Clr "][b"Bl  "] = element
    before = repr(layer._data)
    with pytest.raises(ValueError):
        layer.color = (0.1, 0.2, 0.3)
    assert repr(layer._data) == before


_LOOKUP = "adjustments/colorlookup_look.psd"
_LOOKUP_PRESET = "Soft_Warming.look"
_COLOR_LOOKUP = 14


def _lookup_in(psd: PSDImage) -> Any:
    return psd[1]


def _lookup() -> Any:
    return _lookup_in(PSDImage.open(full_name(_LOOKUP)))


def test_the_lookup_is_what_photoshop_stored() -> None:
    layer = _lookup()
    assert isinstance(layer, adjustments.ColorLookup)
    assert layer.lookup_type == "3DLUT"
    assert layer.lut_format == "LUTFormatLOOK"
    assert layer.lut_path is not None
    assert layer.lut_path.endswith("/" + _LOOKUP_PRESET)
    assert layer.dither is True


def test_a_lookup_without_settings_reads_as_none() -> None:
    layer = _at(_open(), _COLOR_LOOKUP)
    assert isinstance(layer, adjustments.ColorLookup)
    assert len(layer._data) == 0
    assert (layer.lookup_type, layer.lut_format, layer.lut_path, layer.dither) == (
        None,
        None,
        None,
        None,
    )


def test_the_dither_round_trips_and_changes_one_byte() -> None:
    psd = PSDImage.open(full_name(_LOOKUP))
    before = _lookup_in(psd).low_level.tagged_blocks.tobytes()
    _lookup_in(psd).dither = False
    reopened = _reopen(psd)
    after = _lookup_in(reopened).low_level.tagged_blocks.tobytes()
    assert _lookup_in(reopened).dither is False
    assert len(after) == len(before)
    assert sum(a != b for a, b in zip(before, after, strict=True)) == 1
    assert _lookup_in(reopened).lut_path == _lookup_in(psd).lut_path


def test_the_dither_setter_keeps_the_lookup_data() -> None:
    layer = _lookup()
    stored = {key: layer._data[key] for key in layer._data}
    layer.dither = False
    assert list(layer._data) == list(stored)
    assert all(layer._data[key] is value for key, value in stored.items())


def test_a_lookup_dither_edit_counts_without_a_stale_preview() -> None:
    psd = PSDImage.open(full_name(_LOOKUP))
    revision = psd.revision
    _lookup_in(psd).dither = False
    assert psd.revision > revision
    assert not psd.is_updated()


def test_the_dither_needs_a_lookup() -> None:
    psd = _open()
    layer = _at(psd, _COLOR_LOOKUP)
    before = layer.low_level.tagged_blocks.tobytes()
    revision = psd.revision
    with pytest.raises(ValueError, match="Dthr"):
        layer.dither = True
    assert layer.low_level.tagged_blocks.tobytes() == before
    assert psd.revision == revision


def test_an_invalid_dither_leaves_the_lookup_untouched() -> None:
    psd = PSDImage.open(full_name(_LOOKUP))
    before = _lookup_in(psd).low_level.tagged_blocks.tobytes()
    with pytest.raises(TypeError):
        _lookup_in(psd).dither = "no"
    assert _lookup_in(psd).low_level.tagged_blocks.tobytes() == before
    assert _lookup_in(psd).dither is True


def test_the_lookup_path_falls_back_to_the_name() -> None:
    layer = _lookup()
    path = layer.lut_path
    del layer._data[b"LUT3DFileName"]
    assert layer.lut_path == path
    layer._data[b"Nm  "] = String("\x00")
    assert layer.lut_path is None
