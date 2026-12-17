"""
Adjustment and fill layers.

Example::

    if layer.kind == 'brightnesscontrast':
        print(layer.brightness)

    if layer.kind == 'gradientfill':
        print(layer.gradient_kind)
"""

import logging
import math
import struct
from collections.abc import Callable
from numbers import Real
from typing import Any

from psd_tools.api._descriptor import (
    clamp,
    get_descriptor,
    get_enum,
    get_scalar,
    set_scalar,
    set_text,
)
from psd_tools.api.layers import AdjustmentLayer, FillLayer, _mutates
from psd_tools.constants import GradientType, Tag
from psd_tools.psd.adjustments import BrightnessContrast as BrightnessContrastData
from psd_tools.psd.adjustments import Curves as CurvesData
from psd_tools.psd.adjustments import CurvesExtraMarker, LevelRecord
from psd_tools.psd.adjustments import Levels as LevelsData
from psd_tools.psd.descriptor import Bool, Descriptor, Integer
from psd_tools.registry import new_registry

logger = logging.getLogger(__name__)

TYPES, register = new_registry(attribute="_KEY")


# Ranges Photoshop clamps to, except the Black and White sliders.
_EXPOSURE_RANGE = (-20.0, 20.0)
_EXPOSURE_OFFSET_RANGE = (-0.5, 0.5)
_GAMMA_RANGE = (0.01, 9.99)
_VIBRANCE_RANGE = (-100, 100)
_BRIGHTNESS_RANGE = (-150, 150)
_CONTRAST_RANGE = (-50, 100)
_LEGACY_BRIGHTNESS_RANGE = (-100, 100)
_BLACK_AND_WHITE_RANGE = (-200, 300)  # the dialog's range; Photoshop stores any value


_FLOAT32_MAX = 3.4e38


def _float32(value: float) -> float:
    return float(struct.unpack("f", struct.pack("f", value))[0])


def _set_exposure_field(
    data: Any, field: str, value: float, bounds: tuple[float, float]
) -> None:
    if data is None:
        raise ValueError("The layer has no exposure block")
    if not isinstance(value, Real) or isinstance(value, bool):
        raise TypeError(f"Cannot write {value!r} as a float")
    if not math.isfinite(value):
        raise ValueError(f"Cannot write {value!r} as a float")
    # The block stores float32, so compare and store what a reopened file reads back.
    low, high = _float32(bounds[0]), _float32(bounds[1])
    if abs(value) < _FLOAT32_MAX:
        value = _float32(value)
    setattr(data, field, _float32(clamp(value, (low, high), field)))


@register(Tag.SOLID_COLOR_SHEET_SETTING)
class SolidColorFill(FillLayer):
    """Solid color fill."""

    _kind = "solidcolorfill"

    @property
    def data(self) -> Descriptor | None:
        """Color in Descriptor(RGB)."""
        return get_descriptor(self._data, b"Clr ")


@register(Tag.PATTERN_FILL_SETTING)
class PatternFill(FillLayer):
    """Pattern fill."""

    _kind = "patternfill"

    @property
    def data(self) -> Descriptor | None:
        """Pattern in Descriptor(PATTERN)."""
        return get_descriptor(self._data, b"Ptrn")


@register(Tag.GRADIENT_FILL_SETTING)
class GradientFill(FillLayer):
    """Gradient fill."""

    _kind = "gradientfill"

    @property
    def angle(self) -> float | None:
        """Angle of the gradient in degrees, or `None` if not set."""
        return get_scalar(self._data, b"Angl", float, None)

    @property
    def gradient_kind(self) -> str | None:
        """
        Kind of the gradient, or `None` if the file does not record one.

        One of `Linear`, `Radial`, `Angle`, `Reflected` or `Diamond`.
        """
        kind = get_enum(self._data, b"Type", GradientType)
        if kind is None or kind is GradientType.SHAPE_BURST:  # Stroke only.
            return None
        return kind.name.capitalize()

    @property
    def data(self) -> Descriptor | None:
        """Gradient in Descriptor(GRADIENT)."""
        return get_descriptor(self._data, b"Grad")


@register(Tag.CONTENT_GENERATOR_EXTRA_DATA)
@register(Tag.BRIGHTNESS_AND_CONTRAST)
class BrightnessContrast(AdjustmentLayer):
    """Brightness and contrast adjustment.

    ``brightness``, ``contrast`` and ``lab`` are settable, on a modern or a legacy
    record alike. A value outside the range of the record is limited to it with a
    :py:class:`UserWarning`.
    """

    _kind = "brightnesscontrast"

    @property
    def _data(self) -> Any:
        # The outer @register leaves _KEY at CgEd, so this is that descriptor
        # when present. A CgEd layer also carries a zeroed brit block, so brit
        # is read only when there is no CgEd.
        modern = self.tagged_blocks.get_data(self.__class__._KEY)
        if modern is not None:
            return modern
        legacy = self.tagged_blocks.get_data(Tag.BRIGHTNESS_AND_CONTRAST)
        if isinstance(legacy, BrightnessContrastData):
            return {
                b"Brgh": legacy.brightness,
                b"Cntr": legacy.contrast,
                b"means": legacy.mean,
                b"Lab ": bool(legacy.lab_only),
                b"useLegacy": True,
            }
        return None

    def _settings_for_write(self) -> tuple[Any, Callable[[], None], bool]:
        """Return the block to write, how to commit it, and whether it uses the legacy ranges.

        A legacy ``brit`` struct is edited through a scratch descriptor so that
        it shares the validation of the modern block.
        """
        modern = self.tagged_blocks.get_data(self.__class__._KEY)
        if modern is not None:
            return modern, lambda: None, get_scalar(modern, b"useLegacy", bool, False)
        legacy = self.tagged_blocks.get_data(Tag.BRIGHTNESS_AND_CONTRAST)
        if not isinstance(legacy, BrightnessContrastData):
            raise ValueError("The layer has no brightness and contrast block")
        scratch = {
            b"Brgh": Integer(legacy.brightness),
            b"Cntr": Integer(legacy.contrast),
            b"Lab ": Bool(bool(legacy.lab_only)),
        }

        def commit() -> None:
            legacy.brightness = scratch[b"Brgh"].value
            legacy.contrast = scratch[b"Cntr"].value
            if bool(legacy.lab_only) != scratch[b"Lab "].value:
                legacy.lab_only = int(scratch[b"Lab "].value)

        return scratch, commit, True

    @property
    def brightness(self) -> int:
        """Brightness adjustment, from -150 to 150 (-100 to 100 for a legacy record)."""
        return get_scalar(self._data, b"Brgh", int, 0)

    @brightness.setter
    @_mutates(settings=True)
    def brightness(self, value: int) -> None:
        data, commit, legacy = self._settings_for_write()
        bounds = _LEGACY_BRIGHTNESS_RANGE if legacy else _BRIGHTNESS_RANGE
        set_scalar(data, b"Brgh", value, int, bounds)
        commit()

    @property
    def contrast(self) -> int:
        """Contrast adjustment, from -50 to 100 (-100 to 100 for a legacy record)."""
        return get_scalar(self._data, b"Cntr", int, 0)

    @contrast.setter
    @_mutates(settings=True)
    def contrast(self, value: int) -> None:
        data, commit, legacy = self._settings_for_write()
        bounds = _LEGACY_BRIGHTNESS_RANGE if legacy else _CONTRAST_RANGE
        set_scalar(data, b"Cntr", value, int, bounds)
        commit()

    @property
    def mean(self) -> int:
        """Value of the `means` key, 0 if absent."""
        return get_scalar(self._data, b"means", int, 0)

    @property
    def lab(self) -> bool:
        """Value of the ``b"Lab "`` flag."""
        return get_scalar(self._data, b"Lab ", bool, False)

    @lab.setter
    @_mutates(settings=True)
    def lab(self, value: bool) -> None:
        data, commit, _ = self._settings_for_write()
        set_scalar(data, b"Lab ", value, bool)
        commit()

    @property
    def use_legacy(self) -> bool:
        """Whether the legacy algorithm is used."""
        return get_scalar(self._data, b"useLegacy", bool, False)

    @property
    def vrsn(self) -> int:
        """Version of the adjustment record."""
        return get_scalar(self._data, b"Vrsn", int, 1)

    @property
    def automatic(self) -> bool:
        """Value of the `auto` flag."""
        return get_scalar(self._data, b"auto", bool, False)


@register(Tag.CURVES)
class Curves(AdjustmentLayer):
    """Curves adjustment."""

    _kind = "curves"

    @property
    def data(self) -> CurvesData | None:
        """
        Raw data.

        :return: :py:class:`~psd_tools.psd.adjustments.Curves`, or `None` if the
            block is absent
        """
        return self._data

    @property
    def extra(self) -> CurvesExtraMarker | None:
        """Extra curves records, or `None` if the file has none."""
        if self._data is None:
            return None
        extra = self._data.extra
        return extra if isinstance(extra, CurvesExtraMarker) else None


@register(Tag.EXPOSURE)
class Exposure(AdjustmentLayer):
    """Exposure adjustment.

    :py:attr:`exposure`, :py:attr:`exposure_offset` and :py:attr:`gamma` are settable.
    A value outside Photoshop's range (-20 to 20, -0.5 to 0.5 and 0.01 to 9.99) is
    limited to it with a ``UserWarning``.
    """

    _kind = "exposure"

    @property
    def exposure(self) -> float | None:
        """Exposure.

        :return: `float`, or `None` if the block is absent
        """
        return None if self._data is None else float(self._data.exposure)

    @exposure.setter
    @_mutates(settings=True)
    def exposure(self, value: float) -> None:
        _set_exposure_field(self._data, "exposure", value, _EXPOSURE_RANGE)

    @property
    def exposure_offset(self) -> float | None:
        """Exposure offset.

        :return: `float`, or `None` if the block is absent
        """
        return None if self._data is None else float(self._data.offset)

    @exposure_offset.setter
    @_mutates(settings=True)
    def exposure_offset(self, value: float) -> None:
        _set_exposure_field(self._data, "offset", value, _EXPOSURE_OFFSET_RANGE)

    @property
    def gamma(self) -> float | None:
        """Gamma.

        :return: `float`, or `None` if the block is absent
        """
        return None if self._data is None else float(self._data.gamma)

    @gamma.setter
    @_mutates(settings=True)
    def gamma(self, value: float) -> None:
        _set_exposure_field(self._data, "gamma", value, _GAMMA_RANGE)


@register(Tag.LEVELS)
class Levels(AdjustmentLayer):
    """
    Levels adjustment.

    Levels contain a list of
    :py:class:`~psd_tools.psd.adjustments.LevelRecord`.
    """

    _kind = "levels"

    @property
    def data(self) -> LevelsData | None:
        """
        List of level records. The first record is the master.

        :return: :py:class:`~psd_tools.psd.adjustments.Levels`, or `None` if the
            block is absent
        """
        return self._data

    @property
    def master(self) -> LevelRecord | None:
        """Master record, or `None` if the block is absent or empty."""
        return self._data[0] if self._data else None


@register(Tag.VIBRANCE)
class Vibrance(AdjustmentLayer):
    """Vibrance adjustment.

    :py:attr:`vibrance` and :py:attr:`saturation` are settable. A value outside
    -100 to 100 is limited to it with a ``UserWarning``.
    """

    _kind = "vibrance"
    _rendered = False

    @property
    def vibrance(self) -> int:
        """Vibrance.

        :return: `int`
        """
        return get_scalar(self._data, b"vibrance", int, 0)

    @vibrance.setter
    @_mutates(settings=True)
    def vibrance(self, value: int) -> None:
        set_scalar(self._data, b"vibrance", value, int, _VIBRANCE_RANGE)

    @property
    def saturation(self) -> int:
        """Saturation.

        :return: `int`
        """
        return get_scalar(self._data, b"Strt", int, 0)

    @saturation.setter
    @_mutates(settings=True)
    def saturation(self, value: int) -> None:
        set_scalar(self._data, b"Strt", value, int, _VIBRANCE_RANGE)


@register(Tag.HUE_SATURATION)
class HueSaturation(AdjustmentLayer):
    """
    Hue/Saturation adjustment.

    HueSaturation contains a list of data.
    """

    _kind = "huesaturation"

    @property
    def data(self) -> list | None:
        """
        List of Hue/Saturation records.

        :return: `list`, or `None` if the block is absent
        """
        return None if self._data is None else self._data.items

    @property
    def enable_colorization(self) -> int | None:
        """Enable colorization.

        :return: `int`, or `None` if the block is absent
        """
        return None if self._data is None else int(self._data.enable)

    @property
    def colorization(self) -> tuple | None:
        """Colorization.

        :return: `tuple`, or `None` if the block is absent
        """
        return None if self._data is None else self._data.colorization

    @property
    def master(self) -> tuple | None:
        """Master record.

        :return: `tuple`, or `None` if the block is absent
        """
        return None if self._data is None else self._data.master


@register(Tag.COLOR_BALANCE)
class ColorBalance(AdjustmentLayer):
    """Color balance adjustment."""

    _kind = "colorbalance"
    _rendered = False

    @property
    def shadows(self) -> tuple | None:
        """Shadows.

        :return: `tuple`, or `None` if the block is absent
        """
        return None if self._data is None else self._data.shadows

    @property
    def midtones(self) -> tuple | None:
        """Mid-tones.

        :return: `tuple`, or `None` if the block is absent
        """
        return None if self._data is None else self._data.midtones

    @property
    def highlights(self) -> tuple | None:
        """Highlights.

        :return: `tuple`, or `None` if the block is absent
        """
        return None if self._data is None else self._data.highlights

    @property
    def luminosity(self) -> int | None:
        """Luminosity.

        :return: `int`, or `None` if the block is absent
        """
        return None if self._data is None else int(self._data.luminosity)


@register(Tag.BLACK_AND_WHITE)
class BlackAndWhite(AdjustmentLayer):
    """Black and white adjustment.

    The six color sliders are settable. A value outside -200 to 300, the range
    of the Photoshop dialog, is limited to it with a :py:class:`UserWarning`.
    """

    _kind = "blackandwhite"
    _rendered = False

    @property
    def red(self) -> int:
        """Red slider value."""
        return get_scalar(self._data, b"Rd  ", int, 40)

    @red.setter
    @_mutates(settings=True)
    def red(self, value: int) -> None:
        set_scalar(self._data, b"Rd  ", value, int, _BLACK_AND_WHITE_RANGE)

    @property
    def yellow(self) -> int:
        """Yellow slider value."""
        return get_scalar(self._data, b"Yllw", int, 60)

    @yellow.setter
    @_mutates(settings=True)
    def yellow(self, value: int) -> None:
        set_scalar(self._data, b"Yllw", value, int, _BLACK_AND_WHITE_RANGE)

    @property
    def green(self) -> int:
        """Green slider value."""
        return get_scalar(self._data, b"Grn ", int, 40)

    @green.setter
    @_mutates(settings=True)
    def green(self, value: int) -> None:
        set_scalar(self._data, b"Grn ", value, int, _BLACK_AND_WHITE_RANGE)

    @property
    def cyan(self) -> int:
        """Cyan slider value."""
        return get_scalar(self._data, b"Cyn ", int, 60)

    @cyan.setter
    @_mutates(settings=True)
    def cyan(self, value: int) -> None:
        set_scalar(self._data, b"Cyn ", value, int, _BLACK_AND_WHITE_RANGE)

    @property
    def blue(self) -> int:
        """Blue slider value."""
        return get_scalar(self._data, b"Bl  ", int, 20)

    @blue.setter
    @_mutates(settings=True)
    def blue(self, value: int) -> None:
        set_scalar(self._data, b"Bl  ", value, int, _BLACK_AND_WHITE_RANGE)

    @property
    def magenta(self) -> int:
        """Magenta slider value."""
        return get_scalar(self._data, b"Mgnt", int, 80)

    @magenta.setter
    @_mutates(settings=True)
    def magenta(self, value: int) -> None:
        set_scalar(self._data, b"Mgnt", value, int, _BLACK_AND_WHITE_RANGE)

    @property
    def use_tint(self) -> bool:
        """Whether the tint is enabled."""
        return get_scalar(self._data, b"useTint", bool, False)

    @use_tint.setter
    @_mutates(settings=True)
    def use_tint(self, value: bool) -> None:
        set_scalar(self._data, b"useTint", value, bool)

    @property
    def tint_color(self) -> Descriptor | None:
        """Tint color descriptor, or `None` if not set."""
        return get_descriptor(self._data, b"tintColor")

    @property
    def preset_kind(self) -> int:
        """Preset kind."""
        return get_scalar(self._data, b"bwPresetKind", int, 1)

    @preset_kind.setter
    @_mutates(settings=True)
    def preset_kind(self, value: int) -> None:
        set_scalar(self._data, b"bwPresetKind", value, int)

    @property
    def preset_file_name(self) -> str:
        """File name of the preset."""
        value = get_scalar(self._data, b"blackAndWhitePresetFileName", str, "")
        return value.strip("\x00")

    @preset_file_name.setter
    @_mutates(settings=True)
    def preset_file_name(self, value: str) -> None:
        set_text(self._data, b"blackAndWhitePresetFileName", value)


@register(Tag.PHOTO_FILTER)
class PhotoFilter(AdjustmentLayer):
    """Photo filter adjustment."""

    _kind = "photofilter"
    _rendered = False

    @property
    def xyz(self) -> tuple[int, ...] | None:
        """XYZ coordinates, present in version 3 records.

        Version 2 records carry `color_space` and `color_components` instead,
        and leave this `None`.

        :return: `tuple` of three `int`, or `None`
        """
        return None if self._data is None else self._data.xyz

    @property
    def color_space(self) -> int | None:
        """Color space of the filter color, or `None` for a version 3 record."""
        return None if self._data is None else self._data.color_space

    @property
    def color_components(self) -> tuple | None:
        """Components of the filter color in `color_space`, or `None` for a version 3 record."""
        return None if self._data is None else self._data.color_components

    @property
    def density(self) -> int | None:
        """Density of the filter, or `None` if not set."""
        return None if self._data is None else self._data.density

    @property
    def luminosity(self) -> int | None:
        """Preserve luminosity setting, or `None` if not set."""
        return None if self._data is None else self._data.luminosity


@register(Tag.CHANNEL_MIXER)
class ChannelMixer(AdjustmentLayer):
    """Channel mixer adjustment."""

    _kind = "channelmixer"
    _rendered = False

    @property
    def monochrome(self) -> int | None:
        """Monochrome setting, or `None` if not set."""
        return None if self._data is None else self._data.monochrome

    @property
    def data(self) -> list | None:
        """Channel mixer coefficients, or `None` if not set."""
        return None if self._data is None else self._data.data


@register(Tag.COLOR_LOOKUP)
class ColorLookup(AdjustmentLayer):
    """Color lookup adjustment."""

    _kind = "colorlookup"
    _rendered = False


@register(Tag.INVERT)
class Invert(AdjustmentLayer):
    """Invert adjustment."""

    _kind = "invert"


@register(Tag.POSTERIZE)
class Posterize(AdjustmentLayer):
    """Posterize adjustment."""

    _kind = "posterize"

    @property
    def posterize(self) -> int | None:
        """Posterize value.

        :return: `int`, or `None` if the block is absent
        """
        return self._data


@register(Tag.THRESHOLD)
class Threshold(AdjustmentLayer):
    """Threshold adjustment."""

    _kind = "threshold"

    @property
    def threshold(self) -> int | None:
        """Threshold value.

        :return: `int`, or `None` if the block is absent
        """
        return self._data


@register(Tag.SELECTIVE_COLOR)
class SelectiveColor(AdjustmentLayer):
    """Selective color adjustment."""

    _kind = "selectivecolor"
    _rendered = False

    @property
    def method(self) -> int | None:
        """Adjustment method, or `None` if not set."""
        return None if self._data is None else self._data.method

    @property
    def data(self) -> list | None:
        """Adjustment values per color range, or `None` if not set."""
        return None if self._data is None else self._data.data


@register(Tag.GRADIENT_MAP)
class GradientMap(AdjustmentLayer):
    """Gradient map adjustment."""

    _kind = "gradientmap"
    _rendered = False

    @property
    def reversed(self) -> int | None:
        """Whether the gradient is reversed, or `None` if not set."""
        return None if self._data is None else self._data.is_reversed

    @property
    def dithered(self) -> int | None:
        """Whether the gradient is dithered, or `None` if not set."""
        return None if self._data is None else self._data.is_dithered

    @property
    def gradient_name(self) -> str | None:
        """Name of the gradient, or `None` if not set."""
        return None if self._data is None else self._data.name.strip("\x00")

    @property
    def color_stops(self) -> list | None:
        """Color stops, or `None` if not set."""
        return None if self._data is None else self._data.color_stops

    @property
    def transparency_stops(self) -> list | None:
        """Transparency stops, or `None` if not set."""
        return None if self._data is None else self._data.transparency_stops

    @property
    def expansion(self) -> int | None:
        """Expansion of the gradient, or `None` if not set."""
        return None if self._data is None else self._data.expansion

    @property
    def interpolation(self) -> float | None:
        """Interpolation between 0.0 and 1.0."""
        return None if self._data is None else self._data.interpolation / 4096.0

    @property
    def length(self) -> int | None:
        """Byte count of the parameter block, or `None` if not set."""
        return None if self._data is None else self._data.length

    @property
    def mode(self) -> int | None:
        """Mode of the gradient, or `None` if not set."""
        return None if self._data is None else self._data.mode

    @property
    def random_seed(self) -> int | None:
        """Random seed of a noise gradient, or `None` if not set."""
        return None if self._data is None else self._data.random_seed

    @property
    def show_transparency(self) -> int | None:
        """Whether a noise gradient shows transparency, or `None` if not set."""
        return None if self._data is None else self._data.show_transparency

    @property
    def use_vector_color(self) -> int | None:
        """Whether a noise gradient uses vector color, or `None` if not set."""
        return None if self._data is None else self._data.use_vector_color

    @property
    def roughness(self) -> int | None:
        """Roughness of a noise gradient, or `None` if not set."""
        return None if self._data is None else self._data.roughness

    @property
    def color_model(self) -> int | None:
        """Color model of a noise gradient, or `None` if not set."""
        return None if self._data is None else self._data.color_model

    @property
    def min_color(self) -> list | None:
        """Minimum color of a noise gradient, or `None` if not set."""
        return None if self._data is None else self._data.minimum_color

    @property
    def max_color(self) -> list | None:
        """Maximum color of a noise gradient, or `None` if not set."""
        return None if self._data is None else self._data.maximum_color
