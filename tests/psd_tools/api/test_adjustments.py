import logging
from collections.abc import Callable, Iterator
from typing import Any, cast

import pytest

from psd_tools.api import adjustments
from psd_tools.api.adjustments import GradientFill, PatternFill, SolidColorFill
from psd_tools.api.layers import Layer
from psd_tools.api.psd_image import PSDImage
from psd_tools.constants import Tag
from psd_tools.psd.adjustments import Curves as CurvesData
from psd_tools.psd.adjustments import CurvesExtraMarker
from psd_tools.psd.adjustments import Levels as LevelsData
from psd_tools.psd.descriptor import Descriptor, Integer, String
from psd_tools.psd.tagged_blocks import TaggedBlock

from ..utils import full_name

logger = logging.getLogger(__name__)

SetBlock = Callable[[Layer, Any], None]


@pytest.fixture(scope="module")
def psd() -> PSDImage:
    return PSDImage.open(full_name("fill_adjustments.psd"))


@pytest.fixture
def set_block() -> Iterator[Callable[[Layer, Any], None]]:
    """Replace a layer's settings block, or drop it with ``None``; undone at teardown."""
    saved: list[tuple[Any, Any, Any]] = []

    def apply(layer: Layer, value: Any) -> None:
        blocks = layer.tagged_blocks
        keys = [cast(Any, layer)._KEY]
        if isinstance(layer, adjustments.BrightnessContrast):
            keys.append(Tag.BRIGHTNESS_AND_CONTRAST)
        for key in keys:
            saved.append((blocks, key, blocks.get(key)))
            if value is None:
                blocks.pop(key, None)
            else:
                blocks[key] = TaggedBlock(key=key, data=value)
                break

    yield apply
    for blocks, key, block in reversed(saved):
        if block is None:
            blocks.pop(key, None)
        else:
            blocks[key] = block


def test_solid_color_fill() -> None:
    layer = PSDImage.open(full_name("layers/solid-color-fill.psd"))[0]
    assert isinstance(layer, SolidColorFill)
    assert layer.color == (1.0, 0.0, 0.0)
    with pytest.deprecated_call(match="SolidColorFill.data"):
        assert isinstance(layer.data, Descriptor)


def test_gradient_fill() -> None:
    layer = PSDImage.open(full_name("layers/gradient-fill.psd"))[0]
    assert isinstance(layer, GradientFill)
    assert layer.angle
    assert layer.gradient_kind
    with pytest.deprecated_call(match="GradientFill.data"):
        assert isinstance(layer.data, Descriptor)


def test_pattern_fill() -> None:
    layer = PSDImage.open(full_name("layers/pattern-fill.psd"))[0]
    assert isinstance(layer, PatternFill)
    assert layer.pattern is not None
    with pytest.deprecated_call(match="PatternFill.data"):
        assert isinstance(layer.data, Descriptor)


def test_brightness_contrast(psd: PSDImage) -> None:
    layer = psd[4]
    assert isinstance(layer, adjustments.BrightnessContrast)
    assert layer.brightness == 34
    assert layer.contrast == 18
    assert layer.mean == 127
    assert layer.use_legacy is False
    assert layer.automatic is False


@pytest.mark.parametrize(
    "colormode, brightness, contrast",
    [("rgb", 20, 57), ("cmyk", 44, 19), ("grayscale", -23, -26)],
)
def test_legacy_brightness_contrast(
    colormode: str, brightness: int, contrast: int
) -> None:
    psd = PSDImage.open(
        full_name(f"adjustments/brightnesscontrast_legacy_{colormode}.psd")
    )
    layer = psd[1]
    assert isinstance(layer, adjustments.BrightnessContrast)
    assert layer.brightness == brightness
    assert layer.contrast == contrast
    assert layer.mean == 127
    assert layer.lab is False
    assert layer.use_legacy is True


def test_levels(psd: PSDImage) -> None:
    layer = psd[5]
    assert isinstance(layer, adjustments.Levels)
    assert layer.levels
    with pytest.deprecated_call(match="Levels.master"):
        assert layer.master


def test_curves(psd: PSDImage) -> None:
    layer = psd[6]
    assert isinstance(layer, adjustments.Curves)
    assert layer.points
    assert isinstance(layer._data.extra, CurvesExtraMarker)


def test_curves_without_extra_records_reads_none(
    set_block: SetBlock, psd: PSDImage
) -> None:
    layer = psd[6]
    assert isinstance(layer, adjustments.Curves)
    set_block(layer, CurvesData(version=4))
    assert layer.points is None


def test_exposure(psd: PSDImage) -> None:
    layer = psd[7]
    assert isinstance(layer, adjustments.Exposure)
    assert pytest.approx(layer.exposure) == -0.39
    assert pytest.approx(layer.exposure_offset) == 0.0168
    assert pytest.approx(layer.gamma) == 0.91


def test_vibrance(psd: PSDImage) -> None:
    layer = psd[8]
    assert isinstance(layer, adjustments.Vibrance)
    assert layer.vibrance == -6
    assert layer.saturation == 2


def test_hue_saturation(psd: PSDImage) -> None:
    layer = psd[9]
    assert isinstance(layer, adjustments.HueSaturation)
    assert layer.enable_colorization is False
    assert layer.colorization == (0, 25, 0)
    assert layer.master == (-17, 19, 4)
    assert layer.ranges is not None
    assert len(layer.ranges) == 6
    with pytest.deprecated_call(match="HueSaturation.data"):
        assert layer.data is not None


def test_color_balance(psd: PSDImage) -> None:
    layer = psd[10]
    assert isinstance(layer, adjustments.ColorBalance)
    assert layer.shadows == (-4, 2, -5)
    assert layer.midtones == (10, 4, -9)
    assert layer.highlights == (1, -9, -3)
    assert layer.luminosity == 1


def test_black_and_white(psd: PSDImage) -> None:
    layer = psd[11]
    assert isinstance(layer, adjustments.BlackAndWhite)
    assert layer.red == 40
    assert layer.yellow == 60
    assert layer.green == 40
    assert layer.cyan == 60
    assert layer.blue == 20
    assert layer.magenta == 80
    assert layer.use_tint is False
    assert isinstance(layer.tint_color, Descriptor)
    assert layer.preset_kind == 1
    assert layer.preset_file_name == ""


def test_an_unreadable_adjustment_value_degrades_to_the_default(
    set_block: SetBlock, psd: PSDImage
) -> None:
    layer = psd[11]
    assert isinstance(layer, adjustments.BlackAndWhite)
    data = Descriptor(
        items={  # type: ignore[arg-type]
            b"Rd  ": String("x"),
            b"useTint": String("y"),
            b"Yllw": Integer(5),
        }
    )
    set_block(layer, data)
    assert layer.red == 40
    assert layer.use_tint is False
    assert layer.yellow == 5


def test_a_layer_without_data_reads_defaults(
    set_block: SetBlock, psd: PSDImage
) -> None:
    vibrance = psd[8]
    assert isinstance(vibrance, adjustments.Vibrance)
    set_block(vibrance, None)
    assert vibrance.vibrance == 0
    contrast = psd[4]
    assert isinstance(contrast, adjustments.BrightnessContrast)
    set_block(contrast, None)
    assert contrast.brightness == 0
    assert contrast.vrsn == 1
    assert contrast.automatic is False


def test_an_unreadable_preset_file_name_is_empty(
    set_block: SetBlock, psd: PSDImage
) -> None:
    layer = psd[11]
    assert isinstance(layer, adjustments.BlackAndWhite)
    data = Descriptor(
        items={b"blackAndWhitePresetFileName": Integer(1)}  # type: ignore[arg-type]
    )
    set_block(layer, data)
    assert layer.preset_file_name == ""


@pytest.mark.parametrize("items", [{}, {b"Angl": String("x")}])
def test_a_missing_or_unreadable_gradient_angle_is_none(
    set_block: SetBlock, items: dict
) -> None:
    layer = PSDImage.open(full_name("layers/gradient-fill.psd"))[0]
    assert isinstance(layer, GradientFill)
    set_block(layer, Descriptor(items=items))
    assert layer.angle is None


_DESCRIPTOR_GETTERS = [
    ("layers/solid-color-fill.psd", 0, "data", b"Clr "),
    ("layers/pattern-fill.psd", 0, "data", b"Ptrn"),
    ("layers/gradient-fill.psd", 0, "data", b"Grad"),
    ("fill_adjustments.psd", 11, "tint_color", b"tintColor"),
]


@pytest.mark.parametrize("filename, index, attr, key", _DESCRIPTOR_GETTERS)
@pytest.mark.parametrize("block", [None, Descriptor()])
def test_a_missing_descriptor_reads_none(
    set_block: SetBlock,
    filename: str,
    index: int,
    attr: str,
    key: bytes,
    block: Descriptor | None,
) -> None:
    layer = PSDImage.open(full_name(filename))[index]
    set_block(layer, block)
    assert getattr(layer, attr) is None


@pytest.mark.parametrize("filename, index, attr, key", _DESCRIPTOR_GETTERS)
def test_a_non_descriptor_value_reads_none(
    set_block: SetBlock, filename: str, index: int, attr: str, key: bytes
) -> None:
    layer = PSDImage.open(full_name(filename))[index]
    set_block(layer, Descriptor(items={key: Integer(1)}))  # type: ignore[arg-type]
    assert getattr(layer, attr) is None


def test_photo_filter(psd: PSDImage) -> None:
    layer = psd[12]
    assert isinstance(layer, adjustments.PhotoFilter)
    assert layer.xyz is None
    assert layer.color_space == 7
    assert layer.color_components == (6706, 3200, 12000, 0)
    assert layer.density == 25
    assert layer.luminosity == 1


def test_channel_mixer(psd: PSDImage) -> None:
    layer = psd[13]
    assert isinstance(layer, adjustments.ChannelMixer)
    assert layer.monochrome is False
    coefficients = layer.coefficients
    assert coefficients is not None
    assert len(coefficients) == 4
    assert coefficients[0] == [100, 0, 0, 0, 0]
    with pytest.deprecated_call(match="ChannelMixer.data"):
        assert layer.data == [100, 0, 0, 0, 0]


def test_color_lookup(psd: PSDImage) -> None:
    layer = psd[14]
    assert isinstance(layer, adjustments.ColorLookup)


def test_invert(psd: PSDImage) -> None:
    layer = psd[15]
    assert isinstance(layer, adjustments.Invert)


def test_posterize(psd: PSDImage) -> None:
    layer = psd[16]
    assert isinstance(layer, adjustments.Posterize)
    assert layer.posterize == 4


def test_threshold(psd: PSDImage) -> None:
    layer = psd[17]
    assert isinstance(layer, adjustments.Threshold)
    assert layer.threshold == 128


def test_selective_color(psd: PSDImage) -> None:
    layer = psd[18]
    assert isinstance(layer, adjustments.SelectiveColor)
    assert layer.method == 0
    assert layer.corrections is not None
    assert len(layer.corrections) == 9
    with pytest.deprecated_call(match="SelectiveColor.data"):
        assert layer.data is not None
        assert len(layer.data) == 10


def _test_gradient_map_common(layer: adjustments.GradientMap, random_seed: int) -> None:
    assert layer.reversed == 0
    assert layer.dithered == 0
    assert layer.gradient_name == "Foreground to Background"
    assert layer.color_stops is not None
    assert len(layer.color_stops) == 2
    assert layer.transparency_stops is not None
    assert len(layer.transparency_stops) == 2
    assert layer.expansion == 2
    assert layer.interpolation == 1.0
    assert layer.length == 32
    assert layer.mode == 0
    assert layer.random_seed == random_seed
    assert layer.show_transparency == 0
    assert layer.use_vector_color == 1
    assert layer.roughness == 2048
    assert layer.color_model == 3
    assert layer.min_color == [0, 0, 0, 0]
    assert layer.max_color == [32768, 32768, 32768, 32768]


def test_gradient_map(psd: PSDImage) -> None:
    layer = psd[19]
    assert isinstance(layer, adjustments.GradientMap)
    _test_gradient_map_common(layer, 470415386)


def test_gradient_map_v3() -> None:
    for suffix, method in (
        ("classic", b"Gcls"),
        ("linear", b"Lnr "),
        ("perceptual", b"Perc"),
    ):
        layer = PSDImage.open(full_name("layers/gradient-map-v3-" + suffix + ".psd"))[0]
        assert isinstance(layer, adjustments.GradientMap)
        _test_gradient_map_common(layer, 691687736)
        assert layer._data is not None
        assert layer._data.version == 3
        assert layer._data.method == method


def test_gradient_kind_reads_as_none_when_unreadable() -> None:
    layer = PSDImage.open(full_name("layers/gradient-fill.psd"))[0]
    assert isinstance(layer, GradientFill)
    data = layer._data
    assert data is not None
    assert layer.gradient_kind == "Linear"
    for unreadable in (b"nope", b"shapeburst"):
        data[b"Type"].enum = unreadable
        assert layer.gradient_kind is None
    del data[b"Type"]
    assert layer.gradient_kind is None


_STRUCT_GETTERS = [
    (5, ("data", "master")),
    (6, ("points",)),
    (7, ("exposure", "exposure_offset", "gamma")),
    (9, ("data", "enable_colorization", "colorization", "master")),
    (10, ("shadows", "midtones", "highlights", "luminosity")),
    (
        12,
        ("xyz", "color_space", "color_components", "density", "luminosity"),
    ),
    (13, ("monochrome", "coefficients")),
    (16, ("posterize",)),
    (17, ("threshold",)),
    (18, ("method", "corrections")),
    (
        19,
        (
            "reversed",
            "dithered",
            "gradient_name",
            "color_stops",
            "transparency_stops",
            "expansion",
            "interpolation",
            "length",
            "mode",
            "random_seed",
            "show_transparency",
            "use_vector_color",
            "roughness",
            "color_model",
            "min_color",
            "max_color",
        ),
    ),
]


@pytest.mark.parametrize("index, attrs", _STRUCT_GETTERS)
def test_an_absent_adjustment_block_reads_none(
    set_block: SetBlock, psd: PSDImage, index: int, attrs: tuple[str, ...]
) -> None:
    layer = psd[index]
    for attr in attrs:
        if attr != "xyz":  # the fixture is a version 2 record
            assert getattr(layer, attr) is not None, attr
    set_block(layer, None)
    for attr in attrs:
        assert getattr(layer, attr) is None, attr


def test_levels_without_records_reads_no_master(
    set_block: SetBlock, psd: PSDImage
) -> None:
    layer = psd[5]
    assert isinstance(layer, adjustments.Levels)
    set_block(layer, LevelsData(version=2))
    with pytest.deprecated_call(match="Levels.master"):
        assert layer.master is None
    assert layer.levels == {}
