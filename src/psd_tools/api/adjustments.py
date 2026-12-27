"""
Adjustment and fill layers.

Example::

    if layer.kind == 'brightnesscontrast':
        print(layer.brightness)

    if layer.kind == 'gradientfill':
        print(layer.gradient_kind)
"""

import copy
import itertools
import logging
import struct
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from numbers import Real
from typing import Any

from psd_tools.api._deprecation import deprecated_getter
from psd_tools.api._descriptor import (
    clamp,
    get_descriptor,
    get_enum,
    get_scalar,
    is_finite,
    set_scalar,
    set_text,
)
from psd_tools.api._gradient import (
    read_gradient,
    read_interpolation_method,
    write_gradient,
    write_gradient_kind,
    write_interpolation_method,
)
from psd_tools.api._paint import read_color, write_color
from psd_tools.api._pattern import (
    read_pattern,
    write_angle,
    write_linked,
    write_pattern,
    write_phase,
    write_scale,
)
from psd_tools.api.layers import AdjustmentLayer, FillLayer, _mutates
from psd_tools.api.paint import Color, Gradient, PatternRef
from psd_tools.constants import ColorMode, GradientType, Tag
from psd_tools.psd.adjustments import BrightnessContrast as BrightnessContrastData
from psd_tools.psd.adjustments import Curves as CurvesData
from psd_tools.psd.adjustments import CurvesExtraItem, CurvesExtraMarker, LevelRecord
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
_COLOR_BALANCE_RANGE = (-100, 100)
_COLOR_BALANCE_BOUNDS = (_COLOR_BALANCE_RANGE,) * 3
_PHOTO_FILTER_DENSITY_RANGE = (0, 100)  # the dialog's 1 to 100; the field is unsigned
_GRADIENT_MAP_ROUGHNESS_RANGE = (0, 4096)
_GRADIENT_MAP_INTERPOLATION_RANGE = (0.0, 1.0)
_GRADIENT_MAP_SEED_RANGE = (0, 2**32 - 1)  # the field's storage; Photoshop has no limit
_POSTERIZE_RANGE = (2, 255)
_THRESHOLD_RANGE = (1, 255)
_CURVE_COORDINATE_RANGE = (0, 255)
_CURVE_POINT_COUNT = (2, 16)  # Photoshop rejects a curve outside this
_CURVE_CHANNELS = range(5)  # 0 is the composite curve, then one per channel
_LEVEL_RANGES = {
    "input_floor": (0, 253),
    "input_ceiling": (2, 255),
    "output_floor": (0, 255),
    "output_ceiling": (0, 255),
}
_LEVEL_GAMMA_RANGE = (0.1, 9.99)
_HUE_ANGLE_RANGE = (0, 359)  # the colour-range sliders
_HUE_SHIFT_RANGE = (-180, 180)
_HUE_PERCENT_RANGE = (-100, 100)
_COLORIZE_SATURATION_RANGE = (0, 100)
_HUE_SETTINGS = (_HUE_SHIFT_RANGE, _HUE_PERCENT_RANGE, _HUE_PERCENT_RANGE)
_COLORIZE_SETTINGS = (_HUE_SHIFT_RANGE, _COLORIZE_SATURATION_RANGE, _HUE_PERCENT_RANGE)
_HUE_RANGE_COUNT = 6
_HUE_MIDPOINT_BYTES = 36  # six (hue, 100, 50) triples open `unknown`
_MIXER_RANGE = (-200, 200)  # Photoshop limits the constant too
_MIXER_COLUMNS = 5  # four input channels, then the constant
_MIXER_ROWS = 4
_SELECTIVE_COLORS = (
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
_SELECTIVE_RANGE = (-100, 100)
_SELECTIVE_METHODS = (0, 1)  # relative, absolute


_FLOAT32_MAX = 3.4e38


def _float32(value: float) -> float:
    return float(struct.unpack("f", struct.pack("f", value))[0])


def _set_exposure_field(
    data: Any, field: str, value: float, bounds: tuple[float, float]
) -> None:
    _require(data, "exposure")
    number = _as_float(value, field)
    # The block stores float32, so compare and store what a reopened file reads back.
    low, high = _float32(bounds[0]), _float32(bounds[1])
    if abs(number) < _FLOAT32_MAX:
        number = _float32(number)
    setattr(data, field, _float32(clamp(number, (low, high), field)))


def _require(data: Any, label: str) -> Any:
    if data is None:
        raise ValueError(f"The layer has no {label} block")
    return data


def _enum_token(data: Any, key: bytes) -> str | None:
    """Read the ``Enumerated`` at *key* as its stored token, or `None` if absent."""
    token = getattr(None if data is None else data.get(key), "enum", None)
    return token.decode("latin-1") if isinstance(token, bytes) else None


def _as_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"Cannot write {value!r} as an integer to {label}")
    if not is_finite(value):
        raise ValueError(f"Cannot write {value!r} to {label}")
    if value != int(value):  # type: ignore[call-overload]
        raise TypeError(f"Cannot write {value!r} as an integer to {label}")
    return int(value)  # type: ignore[call-overload]


def _as_float(value: Any, label: str) -> Any:
    """Validate a finite real; the value is returned as given, so a huge int clamps."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"Cannot write {value!r} as a float to {label}")
    if not is_finite(value):
        raise ValueError(f"Cannot write {value!r} to {label}")
    return value


def _field(data: Any, name: str, cast: Callable[[Any], Any] | None = None) -> Any:
    """Read a struct field, or `None` if the block or the value is absent."""
    value = None if data is None else getattr(data, name)
    return value if value is None or cast is None else cast(value)


def _rows(value: Any, count: int, label: str) -> list[Any]:
    """Return *value* as a list of exactly *count* entries."""
    try:
        entries = list(value)
    except TypeError:
        raise TypeError(f"Cannot write {value!r} as {label}") from None
    if len(entries) != count:
        raise ValueError(f"Cannot write {value!r}: need {count} entries for {label}")
    return entries


@contextmanager
def _vibrance_slot(data: Any, key: bytes) -> Iterator[Any]:
    """Yield the mapping a Vibrance setter writes *key* into.

    Photoshop leaves a zero setting out of the block, so a missing key is written into a
    scratch mapping and added on exit when non-zero. Nothing is added if the write raises.
    """
    if data is None or key in data:
        yield data
        return
    scratch = {key: Integer(0)}
    yield scratch
    if scratch[key].value != 0:
        data[key] = scratch[key]


def _set_struct_int(data: Any, field: str, value: Any, bounds: tuple[int, int]) -> None:
    _require(data, field)
    number = _as_int(value, field)
    setattr(data, field, int(clamp(number, bounds, field)))


def _set_short(layer: AdjustmentLayer, value: Any, bounds: tuple[int, int]) -> None:
    """Write a bare short-integer block in place; the element keeps its framing."""
    kind = type(layer)._kind
    _require(layer._data, kind)
    element = layer.tagged_blocks[type(layer)._KEY].data
    number = _as_int(value, kind)
    element.value = int(clamp(number, bounds, kind))


def _set_struct_choice(
    data: Any, field: str, value: Any, choices: tuple[int, ...]
) -> None:
    _require(data, field)
    number = _as_int(value, field)
    if number not in choices:
        raise ValueError(
            f"Cannot write {value!r} to {field}: expected one of {choices}"
        )
    setattr(data, field, number)


def _set_struct_flag(data: Any, field: str, value: Any) -> None:
    _require(data, field)
    if not isinstance(value, bool):
        raise TypeError(f"Cannot write {value!r} as bool to {field}")
    setattr(data, field, int(value))


def _ints(value: Any, label: str, count: int) -> list[int]:
    """Validate a sequence of *count* integers, unclamped."""
    try:
        numbers = [_as_int(item, label) for item in value]
    except TypeError:
        raise TypeError(
            f"Cannot write {value!r} as {count} integers to {label}"
        ) from None
    if len(numbers) != count:
        raise ValueError(f"Cannot write {value!r} to {label}: need {count} values")
    return numbers


def _set_struct_triple(
    data: Any, field: str, value: Any, bounds: tuple[tuple[int, int], ...]
) -> None:
    _require(data, field)
    numbers = _ints(value, field, 3)
    staged = []
    # A loop, not a generator, keeps clamp()'s warning on the caller.
    for number, bound in zip(numbers, bounds, strict=True):
        staged.append(int(clamp(number, bound, field)))
    setattr(data, field, tuple(staged))


def _set_curves(layer: AdjustmentLayer, value: Any) -> None:
    """Write the point curves to the block and its extra records, in channel order."""
    data = _require(layer._data, "curves")
    if data.is_map or data.version != 1:
        raise ValueError("Only version 1 point curves can be written")
    if not isinstance(value, Mapping):
        raise TypeError(f"Cannot write {value!r} as curves per channel")
    channels_allowed = (
        range(1, 2) if layer._psd.color_mode == ColorMode.GRAYSCALE else _CURVE_CHANNELS
    )
    staged: dict[int, list[tuple[int, int]]] = {}
    for key, curve in value.items():
        channel = _as_int(key, "curves channel")
        if channel not in channels_allowed:
            raise ValueError(f"Cannot write curves for channel {key!r}")
        try:
            pairs = [tuple(point) for point in curve]
        except TypeError:
            raise TypeError(f"Cannot write {curve!r} as a list of points") from None
        if not _CURVE_POINT_COUNT[0] <= len(pairs) <= _CURVE_POINT_COUNT[1]:
            raise ValueError(
                f"A curve takes {_CURVE_POINT_COUNT[0]} to {_CURVE_POINT_COUNT[1]} "
                f"points, got {len(pairs)}"
            )
        points: list[tuple[int, int]] = []
        # A loop, not a generator, keeps clamp()'s warning on the caller.
        for pair in pairs:
            if len(pair) != 2:
                raise ValueError(f"Cannot write {pair!r} as an (input, output) point")
            x = int(clamp(_as_int(pair[0], "curve"), _CURVE_COORDINATE_RANGE, "curve"))
            y = int(clamp(_as_int(pair[1], "curve"), _CURVE_COORDINATE_RANGE, "curve"))
            points.append((x, y))
        if any(a[0] >= b[0] for a, b in itertools.pairwise(points)):
            raise ValueError("Curve inputs must be strictly increasing")
        staged[channel] = points

    if staged == getattr(layer, "points", None):
        return  # an equal value must not materialize the extra records
    channels = sorted(staged)
    data.count_map = sum(1 << channel for channel in channels)
    stored = [[(y, x) for x, y in staged[channel]] for channel in channels]
    data.data[:] = stored
    if not isinstance(data.extra, CurvesExtraMarker):
        data.extra = CurvesExtraMarker()
    data.extra[:] = [
        CurvesExtraItem(channel, points)  # type: ignore[call-arg, arg-type]
        for channel, points in zip(channels, stored, strict=True)
    ]


def _mixer_values(data: Any) -> list[int]:
    """Return the matrix as stored: the first row in its field, the rest in `unknown`."""
    count = min(len(data.unknown) // 2, _MIXER_COLUMNS * (_MIXER_ROWS - 1))
    return [*data.data, *struct.unpack(f">{count}h", data.unknown[: count * 2])]


def _set_mixer_coefficients(layer: AdjustmentLayer, value: Any) -> None:
    """Write every row of the matrix; bytes past the matrix in `unknown` stay."""
    data = _require(layer._data, "channel mixer")
    stored = _mixer_values(data)
    rows = len(stored) // _MIXER_COLUMNS
    entries = _rows(value, rows, "channel mixer rows")
    staged: list[int] = []
    for entry in entries:
        for number in _ints(entry, "channel mixer", _MIXER_COLUMNS):
            # A loop, not a generator, keeps clamp()'s warning on the caller.
            staged.append(int(clamp(number, _MIXER_RANGE, "channel mixer")))
    tail = staged[_MIXER_COLUMNS:]
    data.data[:] = staged[:_MIXER_COLUMNS]
    data.unknown = struct.pack(f">{len(tail)}h", *tail) + data.unknown[len(tail) * 2 :]


def _set_selective_corrections(layer: AdjustmentLayer, value: Any) -> None:
    """Merge the given colours into their records; record 0 is not a colour."""
    data = _require(layer._data, "selective color")
    if not isinstance(value, Mapping):
        raise TypeError(f"Cannot write {value!r} as selective color corrections")
    staged: dict[int, tuple[int, ...]] = {}
    for key, entry in value.items():
        if key not in _SELECTIVE_COLORS:
            raise ValueError(f"Unknown selective color {key!r}")
        index = _SELECTIVE_COLORS.index(key) + 1
        if index >= len(data.data):
            raise ValueError(f"Cannot write selective color {key!r}: no such record")
        numbers = _ints(entry, "selective color", 4)
        # A loop, not a generator, keeps clamp()'s warning on the caller.
        for i, number in enumerate(numbers):
            numbers[i] = int(clamp(number, _SELECTIVE_RANGE, "selective color"))
        staged[index] = tuple(numbers)
    for index, plate in staged.items():
        data.data[index] = plate


def _level_channels(layer: AdjustmentLayer) -> range:
    """Channels whose record Photoshop reads: 0 is the master, then one per channel."""
    mode = layer._psd.color_mode
    if mode == ColorMode.GRAYSCALE:
        return range(1, 2)
    return range(ColorMode.channels(mode) + 1)


def _set_levels(layer: AdjustmentLayer, value: Any) -> None:
    """Merge the given fields into the channel records, validating all first."""
    data = _require(layer._data, "levels")
    if not isinstance(value, Mapping):
        raise TypeError(f"Cannot write {value!r} as levels per channel")
    allowed = _level_channels(layer)
    staged: dict[int, dict[str, int]] = {}
    for key, fields in value.items():
        channel = _as_int(key, "levels channel")
        if channel not in allowed or channel >= len(data):
            raise ValueError(f"Cannot write levels for channel {key!r}")
        if not isinstance(fields, Mapping):
            raise TypeError(f"Cannot write {fields!r} as the levels of a channel")
        record = data[channel]
        merged = {name: getattr(record, name) for name in (*_LEVEL_RANGES, "gamma")}
        for name, item in fields.items():
            if name == "gamma":
                gamma = clamp(_as_float(item, "gamma"), _LEVEL_GAMMA_RANGE, "gamma")
                merged["gamma"] = round(gamma * 100)
            elif name in _LEVEL_RANGES:
                number = _as_int(item, name)
                merged[name] = int(clamp(number, _LEVEL_RANGES[name], name))
            else:
                raise ValueError(f"Unknown levels field {name!r}")
        if merged["input_floor"] >= merged["input_ceiling"]:
            raise ValueError("input_floor must be below input_ceiling")
        staged[channel] = merged

    for channel, merged in staged.items():
        for name, number in merged.items():
            setattr(data[channel], name, number)


def _set_hue_ranges(layer: AdjustmentLayer, value: Any) -> None:
    """Replace the six ranges in place; a moved range moves its midpoint triple."""
    data = _require(layer._data, "huesaturation")
    entries = _rows(value, _HUE_RANGE_COUNT, "hue ranges")
    staged = []
    for entry in entries:
        try:
            band, settings = entry
        except (TypeError, ValueError):
            raise TypeError(
                f"Cannot write {entry!r} as a range and its settings"
            ) from None
        angles = _ints(band, "range", 4)
        shifts = _ints(settings, "range settings", 3)
        # Loops, not generators, keep clamp()'s warning on the caller.
        for i, number in enumerate(angles):
            angles[i] = int(clamp(number, _HUE_ANGLE_RANGE, "range"))
        for i, (number, bound) in enumerate(zip(shifts, _HUE_SETTINGS, strict=True)):
            shifts[i] = int(clamp(number, bound, "range settings"))
        staged.append((tuple(angles), tuple(shifts)))

    midpoints = bytearray(data.unknown[:_HUE_MIDPOINT_BYTES])
    track = len(midpoints) == _HUE_MIDPOINT_BYTES
    for i, (band, settings) in enumerate(staged):
        if track and tuple(data.items[i][0]) != band:
            floor, ceiling = band[1], band[2]
            # Half a degree rounds up, as Photoshop stores a whole-degree band.
            hue = (floor + ((ceiling - floor) % 360 + 1) // 2) % 360
            struct.pack_into(">h", midpoints, i * 6, hue)
        data.items[i][0] = band
        data.items[i][1] = settings
    if track:
        data.unknown = bytes(midpoints) + data.unknown[_HUE_MIDPOINT_BYTES:]


def _set_interpolation(data: Any, value: Any) -> None:
    _require(data, "interpolation")
    number = _as_float(value, "interpolation")
    stored = clamp(number, _GRADIENT_MAP_INTERPOLATION_RANGE, "interpolation")
    data.interpolation = round(stored * 4096)


@register(Tag.SOLID_COLOR_SHEET_SETTING)
class SolidColorFill(FillLayer):
    """Solid color fill."""

    _kind = "solidcolorfill"

    @property
    def color(self) -> Color | None:
        """
        Fill color in the colour space the file stores it in, or `None` if not set.

        A :py:class:`~psd_tools.api.paint.Color` is a tuple that also names its
        ``space``. A CMYK value counts ink, and a Lab value is in native units, unlike
        :py:attr:`~psd_tools.PSDImage.background_color`. The setter takes a
        `Color` in any space and converts it to the stored one with fixed formulas,
        or a plain tuple in the document's space.
        """
        return read_color(self._data)

    @color.setter
    @_mutates(settings=True)
    def color(self, value: Color | tuple) -> None:
        write_color(self._psd.color_mode, self._data, value)

    @property
    @deprecated_getter("color")
    def data(self) -> Descriptor | None:
        """Color in Descriptor(RGB)."""
        return get_descriptor(self._data, b"Clr ")


@register(Tag.PATTERN_FILL_SETTING)
class PatternFill(FillLayer):
    """Pattern fill."""

    _kind = "patternfill"

    @property
    def pattern(self) -> PatternRef | None:
        """
        Pattern the layer tiles, or `None` if not set.

        The setter takes a :py:class:`~psd_tools.api.paint.PatternRef` and matches it
        to :py:attr:`PSDImage.patterns <psd_tools.PSDImage.patterns>` by id alone,
        storing the document's name. It raises `ValueError` for an id the document
        does not hold, and for a layer that stores no pattern reference.
        """
        return read_pattern(self._data)

    @pattern.setter
    @_mutates(settings=True)
    def pattern(self, value: PatternRef) -> None:
        write_pattern(self._psd.patterns, self._data, value)

    @property
    def scale(self) -> float:
        """Scale of the tiling as a fraction, 1.0 when the file stores none."""
        return get_scalar(self._data, b"Scl ", float, 100.0) / 100.0

    @scale.setter
    @_mutates(settings=True)
    def scale(self, value: float) -> None:
        write_scale(self._data, value)

    @property
    def angle(self) -> float:
        """Counterclockwise rotation of the tiling in degrees, 0.0 when the file stores none."""
        return get_scalar(self._data, b"Angl", float, 0.0)

    @angle.setter
    @_mutates(settings=True)
    def angle(self, value: float) -> None:
        write_angle(self._data, value)

    @property
    def linked(self) -> bool:
        """Whether the tiling starts at the layer's origin; `True` when not stored."""
        return get_scalar(self._data, b"Algn", bool, True)

    @linked.setter
    @_mutates(settings=True)
    def linked(self, value: bool) -> None:
        write_linked(self._data, value)

    @property
    def phase(self) -> tuple[float, float]:
        """Offset of the tiling in pixels, as ``(horizontal, vertical)``."""
        phase = get_descriptor(self._data, b"phase")
        return (
            get_scalar(phase, b"Hrzn", float, 0.0),
            get_scalar(phase, b"Vrtc", float, 0.0),
        )

    @phase.setter
    @_mutates(settings=True)
    def phase(self, value: tuple[float, float]) -> None:
        write_phase(self._data, value)

    @property
    @deprecated_getter("pattern")
    def data(self) -> Descriptor | None:
        """Pattern in Descriptor(PATTERN)."""
        return get_descriptor(self._data, b"Ptrn")


@register(Tag.GRADIENT_FILL_SETTING)
class GradientFill(FillLayer):
    """Gradient fill."""

    _kind = "gradientfill"

    @property
    def angle(self) -> float | None:
        """
        Angle of the gradient in degrees, or `None` if not set.

        The setter stores the value as given, without wrapping it.
        """
        return get_scalar(self._data, b"Angl", float, None)

    @angle.setter
    @_mutates(settings=True)
    def angle(self, value: float) -> None:
        write_angle(self._data, value, default=None)

    @property
    def gradient_kind(self) -> str | None:
        """
        Kind of the gradient, or `None` if the file does not record one.

        One of `Linear`, `Radial`, `Angle`, `Reflected` or `Diamond`, which is what
        the setter takes. It raises `ValueError` for any other name.
        """
        kind = get_enum(self._data, b"Type", GradientType)
        if kind is None or kind is GradientType.SHAPE_BURST:  # Stroke only.
            return None
        return kind.name.capitalize()

    @gradient_kind.setter
    @_mutates(settings=True)
    def gradient_kind(self, value: str) -> None:
        write_gradient_kind(self._data, value)

    @property
    def interpolation_method(self) -> str | None:
        """
        How colours are mixed between stops, or `None` if the file does not record it.

        One of `Classic`, `Perceptual`, `Linear` or `Smooth`, which is what the
        setter takes. It raises `ValueError` for any other name.
        """
        return read_interpolation_method(self._data)

    @interpolation_method.setter
    @_mutates(settings=True)
    def interpolation_method(self, value: str) -> None:
        write_interpolation_method(self._data, value)

    @property
    def gradient(self) -> Gradient | None:
        """
        Colour and opacity stops of the gradient, or `None` for a noise gradient.

        The setter takes a :py:class:`~psd_tools.api.paint.Gradient` and keeps the
        stored stops' other keys. It raises `ValueError` for a noise gradient or a
        colour the document mode cannot hold.
        """
        return read_gradient(self._data)

    @gradient.setter
    @_mutates(settings=True)
    def gradient(self, value: Gradient) -> None:
        write_gradient(self._psd.color_mode, self._data, value)

    @property
    @deprecated_getter("gradient")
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
    """Curves adjustment.

    :py:attr:`points` is settable. A coordinate outside 0 to 255 is limited to it with a
    ``UserWarning``; a curve of fewer than 2 or more than 16 points, or one whose inputs
    do not increase, raises ``ValueError``.
    """

    _kind = "curves"

    @property
    def points(self) -> dict[int, list[tuple[int, int]]] | None:
        """Curve points per channel, as (input, output) pairs from 0 to 255.

        Channel 0 is the composite curve and the rest follow the channel order; a
        grayscale document has only channel 1.

        :return: `dict` of channel to points, or `None` if the block is absent or
            does not store points
        """
        data = self._data
        if data is None or data.is_map:
            return None
        if isinstance(data.extra, CurvesExtraMarker):
            return {
                item.channel_id: [(x, y) for y, x in item.points] for item in data.extra
            }
        if data.version != 1:
            return None
        channels = [c for c in range(32) if data.count_map >> c & 1]
        if len(channels) != len(data.data):
            return None
        return {
            channel: [(x, y) for y, x in curve]
            for channel, curve in zip(channels, data.data, strict=True)
        }

    @points.setter
    @_mutates(settings=True)
    def points(self, value: Mapping[int, Any]) -> None:
        _set_curves(self, value)

    @property
    @deprecated_getter("points")
    def data(self) -> CurvesData | None:
        """
        Raw data.

        :return: :py:class:`~psd_tools.psd.adjustments.Curves`, or `None` if the
            block is absent
        """
        return self._data

    @property
    @deprecated_getter("points")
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
    _color_modes = (ColorMode.GRAYSCALE, ColorMode.RGB)

    @property
    def exposure(self) -> float | None:
        """Exposure.

        :return: `float`, or `None` if the block is absent
        """
        return _field(self._data, "exposure", float)

    @exposure.setter
    @_mutates(settings=True)
    def exposure(self, value: float) -> None:
        _set_exposure_field(self._data, "exposure", value, _EXPOSURE_RANGE)

    @property
    def exposure_offset(self) -> float | None:
        """Exposure offset.

        :return: `float`, or `None` if the block is absent
        """
        return _field(self._data, "offset", float)

    @exposure_offset.setter
    @_mutates(settings=True)
    def exposure_offset(self, value: float) -> None:
        _set_exposure_field(self._data, "offset", value, _EXPOSURE_OFFSET_RANGE)

    @property
    def gamma(self) -> float | None:
        """Gamma.

        :return: `float`, or `None` if the block is absent
        """
        return _field(self._data, "gamma", float)

    @gamma.setter
    @_mutates(settings=True)
    def gamma(self, value: float) -> None:
        _set_exposure_field(self._data, "gamma", value, _GAMMA_RANGE)


@register(Tag.LEVELS)
class Levels(AdjustmentLayer):
    """Levels adjustment.

    :py:attr:`levels` is settable. A value outside its range is limited to it with a
    ``UserWarning``; an ``input_floor`` that is not below ``input_ceiling``, an unknown
    channel or an unknown field raises ``ValueError``.
    """

    _kind = "levels"

    @property
    def levels(self) -> dict[int, dict[str, int | float]] | None:
        """Levels per channel.

        Channel 0 is the master and the rest follow the channel order; a grayscale
        document has only channel 1. Each channel has ``input_floor`` (0 to 253),
        ``input_ceiling`` (2 to 255), ``output_floor`` and ``output_ceiling`` (0 to 255)
        and ``gamma`` as a `float` (0.1 to 9.99). Assigning a mapping updates only the
        channels and fields it names.

        :return: `dict` of channel to settings, or `None` if the block is absent
        """
        data = self._data
        if data is None:
            return None
        return {
            channel: {
                "input_floor": data[channel].input_floor,
                "input_ceiling": data[channel].input_ceiling,
                "output_floor": data[channel].output_floor,
                "output_ceiling": data[channel].output_ceiling,
                "gamma": data[channel].gamma / 100,
            }
            for channel in _level_channels(self)
            if channel < len(data)
        }

    @levels.setter
    @_mutates(settings=True)
    def levels(self, value: Mapping[int, Any]) -> None:
        _set_levels(self, value)

    @property
    @deprecated_getter("levels")
    def data(self) -> LevelsData | None:
        """
        List of level records. The first record is the master.

        :return: :py:class:`~psd_tools.psd.adjustments.Levels`, or `None` if the
            block is absent
        """
        return self._data

    @property
    @deprecated_getter("levels")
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
    _color_modes = (ColorMode.RGB,)

    @property
    def vibrance(self) -> int:
        """Vibrance.

        :return: `int`
        """
        return get_scalar(self._data, b"vibrance", int, 0)

    @vibrance.setter
    @_mutates(settings=True)
    def vibrance(self, value: int) -> None:
        with _vibrance_slot(self._data, b"vibrance") as slot:
            set_scalar(slot, b"vibrance", value, int, _VIBRANCE_RANGE)

    @property
    def saturation(self) -> int:
        """Saturation.

        :return: `int`
        """
        return get_scalar(self._data, b"Strt", int, 0)

    @saturation.setter
    @_mutates(settings=True)
    def saturation(self, value: int) -> None:
        with _vibrance_slot(self._data, b"Strt") as slot:
            set_scalar(slot, b"Strt", value, int, _VIBRANCE_RANGE)


@register(Tag.HUE_SATURATION)
class HueSaturation(AdjustmentLayer):
    """
    Hue/Saturation adjustment.

    Every property is settable. A value outside its range is limited to it with a
    :py:class:`UserWarning`.
    """

    _kind = "huesaturation"
    _color_modes = (ColorMode.CMYK, ColorMode.RGB)

    def _drawable(self) -> bool:
        return super()._drawable() and self._psd.color_mode == ColorMode.RGB

    @property
    def ranges(self) -> list[tuple[tuple, tuple]] | None:
        """Six color ranges, each ``(band, settings)``.

        ``band`` is four hue angles, the outer and inner edges of the range, and
        ``settings`` is its ``(hue, saturation, lightness)``. Moving a band
        moves the midpoint Photoshop keeps alongside it.

        :return: `list` of six pairs of `tuple`, or `None` if the block is absent
        """
        if self._data is None:
            return None
        return [(tuple(band), tuple(settings)) for band, settings in self._data.items]

    @ranges.setter
    @_mutates(settings=True)
    def ranges(self, value: list) -> None:
        _set_hue_ranges(self, value)

    @property
    @deprecated_getter("ranges")
    def data(self) -> list | None:
        """
        List of Hue/Saturation records.

        :return: `list`, or `None` if the block is absent
        """
        return _field(self._data, "items")

    @property
    def enable_colorization(self) -> bool | None:
        """Enable colorization.

        :return: `bool`, or `None` if the block is absent
        """
        return _field(self._data, "enable", bool)

    @enable_colorization.setter
    @_mutates(settings=True)
    def enable_colorization(self, value: bool) -> None:
        _set_struct_flag(self._data, "enable", value)

    @property
    def colorization(self) -> tuple | None:
        """Colorization ``(hue, saturation, lightness)``.

        :return: `tuple` of three `int`, or `None` if the block is absent
        """
        return _field(self._data, "colorization")

    @colorization.setter
    @_mutates(settings=True)
    def colorization(self, value: tuple) -> None:
        _set_struct_triple(self._data, "colorization", value, _COLORIZE_SETTINGS)

    @property
    def master(self) -> tuple | None:
        """Master ``(hue, saturation, lightness)``.

        :return: `tuple` of three `int`, or `None` if the block is absent
        """
        return _field(self._data, "master")

    @master.setter
    @_mutates(settings=True)
    def master(self, value: tuple) -> None:
        _set_struct_triple(self._data, "master", value, _HUE_SETTINGS)


@register(Tag.COLOR_BALANCE)
class ColorBalance(AdjustmentLayer):
    """Color balance adjustment.

    Every property is settable. A level outside -100 to 100 is limited to it with a
    :py:class:`UserWarning`.
    """

    _kind = "colorbalance"
    _rendered = False
    _color_modes = (ColorMode.CMYK, ColorMode.RGB)

    @property
    def shadows(self) -> tuple | None:
        """Shadows.

        :return: `tuple` of three `int`, or `None` if the block is absent
        """
        return _field(self._data, "shadows")

    @shadows.setter
    @_mutates(settings=True)
    def shadows(self, value: tuple) -> None:
        _set_struct_triple(self._data, "shadows", value, _COLOR_BALANCE_BOUNDS)

    @property
    def midtones(self) -> tuple | None:
        """Mid-tones.

        :return: `tuple` of three `int`, or `None` if the block is absent
        """
        return _field(self._data, "midtones")

    @midtones.setter
    @_mutates(settings=True)
    def midtones(self, value: tuple) -> None:
        _set_struct_triple(self._data, "midtones", value, _COLOR_BALANCE_BOUNDS)

    @property
    def highlights(self) -> tuple | None:
        """Highlights.

        :return: `tuple` of three `int`, or `None` if the block is absent
        """
        return _field(self._data, "highlights")

    @highlights.setter
    @_mutates(settings=True)
    def highlights(self, value: tuple) -> None:
        _set_struct_triple(self._data, "highlights", value, _COLOR_BALANCE_BOUNDS)

    @property
    def luminosity(self) -> bool | None:
        """Whether to preserve luminosity.

        :return: `bool`, or `None` if the block is absent
        """
        return _field(self._data, "luminosity", bool)

    @luminosity.setter
    @_mutates(settings=True)
    def luminosity(self, value: bool) -> None:
        _set_struct_flag(self._data, "luminosity", value)


@register(Tag.BLACK_AND_WHITE)
class BlackAndWhite(AdjustmentLayer):
    """Black and white adjustment.

    The six color sliders are settable. A value outside -200 to 300, the range
    of the Photoshop dialog, is limited to it with a :py:class:`UserWarning`.
    """

    _kind = "blackandwhite"
    _color_modes = (ColorMode.RGB,)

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
    """Photo filter adjustment.

    :py:attr:`density` and :py:attr:`luminosity` are settable. A density outside 0 to
    100 is limited to it with a :py:class:`UserWarning`. The filter color is read-only.
    """

    _kind = "photofilter"
    _rendered = False
    _color_modes = (ColorMode.CMYK, ColorMode.RGB)

    @property
    def xyz(self) -> tuple[int, ...] | None:
        """XYZ coordinates, present in version 3 records.

        Version 2 records carry `color_space` and `color_components` instead,
        and leave this `None`.

        :return: `tuple` of three `int`, or `None`
        """
        return _field(self._data, "xyz")

    @property
    def color_space(self) -> int | None:
        """Color space of the filter color, or `None` for a version 3 record."""
        return _field(self._data, "color_space")

    @property
    def color_components(self) -> tuple | None:
        """Components of the filter color in `color_space`, or `None` for a version 3 record."""
        return _field(self._data, "color_components")

    @property
    def density(self) -> int | None:
        """Density of the filter, or `None` if not set."""
        return _field(self._data, "density")

    @density.setter
    @_mutates(settings=True)
    def density(self, value: int) -> None:
        _set_struct_int(self._data, "density", value, _PHOTO_FILTER_DENSITY_RANGE)

    @property
    def luminosity(self) -> bool | None:
        """Whether to preserve luminosity, or `None` if not set."""
        return _field(self._data, "luminosity", bool)

    @luminosity.setter
    @_mutates(settings=True)
    def luminosity(self, value: bool) -> None:
        _set_struct_flag(self._data, "luminosity", value)


@register(Tag.CHANNEL_MIXER)
class ChannelMixer(AdjustmentLayer):
    """Channel mixer adjustment.

    Every property is settable. A coefficient outside -200 to 200 is limited to it
    with a :py:class:`UserWarning`.
    """

    _kind = "channelmixer"
    _color_modes = (ColorMode.CMYK, ColorMode.RGB)

    def _drawable(self) -> bool:
        rows = 1 if self.monochrome else ColorMode.channels(self._psd.color_mode)
        return super()._drawable() and len(self.coefficients or ()) >= rows

    @property
    def monochrome(self) -> bool | None:
        """Monochrome setting.

        :return: `bool`, or `None` if the block is absent
        """
        return _field(self._data, "monochrome", bool)

    @monochrome.setter
    @_mutates(settings=True)
    def monochrome(self, value: bool) -> None:
        _set_struct_flag(self._data, "monochrome", value)

    @property
    def coefficients(self) -> list[list[int]] | None:
        """Channel mixer coefficients, one row per output channel.

        Rows and columns follow the document's channel order, and the last column
        is the constant. In RGB the fourth column and the fourth row are unused, and
        monochrome reads the first row only.

        :return: `list` of four rows of five `int`, or `None` if the block is absent
        """
        if self._data is None:
            return None
        values = _mixer_values(self._data)
        return [
            values[start : start + _MIXER_COLUMNS]
            for start in range(0, len(values) - _MIXER_COLUMNS + 1, _MIXER_COLUMNS)
        ]

    @coefficients.setter
    @_mutates(settings=True)
    def coefficients(self, value: list) -> None:
        _set_mixer_coefficients(self, value)

    @property
    @deprecated_getter("coefficients")
    def data(self) -> list | None:
        """Coefficients of the first output channel, or `None` if not set."""
        return _field(self._data, "data")


@register(Tag.COLOR_LOOKUP)
class ColorLookup(AdjustmentLayer):
    """Color lookup adjustment.

    :py:attr:`dither` is settable. The lookup table itself is read-only.
    """

    _kind = "colorlookup"
    _color_modes = (ColorMode.RGB,)

    @property
    def _profile(self) -> bytes | None:
        """The device-link profile Photoshop renders from, if the layer stores one."""
        raw = getattr(
            None if self._data is None else self._data.get(b"profile"), "value", None
        )
        return raw if isinstance(raw, bytes) else None

    def _drawable(self) -> bool:
        if not super()._drawable():
            return False
        from psd_tools.composite.adjustments import _parse_device_link  # noqa: PLC0415

        profile = self._profile
        return profile is None or _parse_device_link(profile) is not None

    @property
    def lookup_type(self) -> str | None:
        """Kind of lookup, such as ``"3DLUT"``.

        :return: `str`, or `None` if the block has no lookup
        """
        return _enum_token(self._data, b"lookupType")

    @property
    def lut_format(self) -> str | None:
        """Format of the 3D lookup table file, such as ``"LUTFormat3DL"``.

        :return: `str`, or `None` if the block has no lookup table
        """
        return _enum_token(self._data, b"LUTFormat")

    @property
    def lut_path(self) -> str | None:
        """Path of the lookup table file the layer was loaded from.

        :return: `str`, or `None` if the block has no lookup table
        """
        for key in (b"LUT3DFileName", b"Nm  "):
            path = (get_scalar(self._data, key, str, None) or "").rstrip("\x00")
            if path:
                return path
        return None

    @property
    def dither(self) -> bool | None:
        """Whether the lookup dithers, which the compositor does not draw.

        :return: `bool`, or `None` if the block has no lookup
        """
        return get_scalar(self._data, b"Dthr", bool, None)

    @dither.setter
    @_mutates(visual=False)
    def dither(self, value: bool) -> None:
        set_scalar(self._data, b"Dthr", value, bool)


@register(Tag.INVERT)
class Invert(AdjustmentLayer):
    """Invert adjustment."""

    _kind = "invert"


@register(Tag.POSTERIZE)
class Posterize(AdjustmentLayer):
    """Posterize adjustment.

    :py:attr:`posterize` is settable. A value outside 2 to 255 is limited to it with
    a ``UserWarning``.
    """

    _kind = "posterize"

    @property
    def posterize(self) -> int | None:
        """Posterize value.

        :return: `int`, or `None` if the block is absent
        """
        return self._data

    @posterize.setter
    @_mutates(settings=True)
    def posterize(self, value: int) -> None:
        _set_short(self, value, _POSTERIZE_RANGE)


@register(Tag.THRESHOLD)
class Threshold(AdjustmentLayer):
    """Threshold adjustment.

    :py:attr:`threshold` is settable. A value outside 1 to 255 is limited to it with
    a ``UserWarning``.
    """

    _kind = "threshold"

    def _drawable(self) -> bool:
        return super()._drawable() and self._psd.color_mode != ColorMode.CMYK

    @property
    def threshold(self) -> int | None:
        """Threshold value.

        :return: `int`, or `None` if the block is absent
        """
        return self._data

    @threshold.setter
    @_mutates(settings=True)
    def threshold(self, value: int) -> None:
        _set_short(self, value, _THRESHOLD_RANGE)


@register(Tag.SELECTIVE_COLOR)
class SelectiveColor(AdjustmentLayer):
    """Selective color adjustment.

    :py:attr:`method` and :py:attr:`corrections` are settable. A percentage outside
    -100 to 100 is limited to it with a :py:class:`UserWarning`.
    """

    _kind = "selectivecolor"
    _rendered = False
    _color_modes = (ColorMode.CMYK, ColorMode.RGB)

    @property
    def method(self) -> int | None:
        """Adjustment method, 0 for relative or 1 for absolute.

        :return: `int`, or `None` if the block is absent
        """
        return _field(self._data, "method")

    @method.setter
    @_mutates(settings=True)
    def method(self, value: int) -> None:
        _set_struct_choice(self._data, "method", value, _SELECTIVE_METHODS)

    @property
    def corrections(self) -> dict[str, tuple[int, int, int, int]] | None:
        """Corrections per color range, as (cyan, magenta, yellow, black) percentages.

        The keys are ``reds``, ``yellows``, ``greens``, ``cyans``, ``blues``,
        ``magentas``, ``whites``, ``neutrals`` and ``blacks``. Assigning a dict
        changes only the colors it names.

        :return: `dict` of color to four `int`, or `None` if the block is absent
        """
        data = self._data
        if data is None:
            return None
        return {
            name: tuple(record)  # type: ignore[misc]
            for name, record in zip(_SELECTIVE_COLORS, data.data[1:], strict=False)
        }

    @corrections.setter
    @_mutates(settings=True)
    def corrections(self, value: Mapping[str, Any]) -> None:
        _set_selective_corrections(self, value)

    @property
    @deprecated_getter("corrections")
    def data(self) -> list | None:
        """Adjustment values per color range, or `None` if not set."""
        return _field(self._data, "data")


@register(Tag.GRADIENT_MAP)
class GradientMap(AdjustmentLayer):
    """Gradient map adjustment.

    The flags, :py:attr:`gradient_name`, :py:attr:`interpolation` and the noise
    gradient's :py:attr:`random_seed` and :py:attr:`roughness` are settable. A value
    outside the field's range is limited to it with a :py:class:`UserWarning`. The
    stops and colors are read-only.
    """

    _kind = "gradientmap"
    _rendered = False

    @property
    def reversed(self) -> bool | None:
        """Whether the gradient is reversed, or `None` if not set."""
        return _field(self._data, "is_reversed", bool)

    @reversed.setter
    @_mutates(settings=True)
    def reversed(self, value: bool) -> None:
        _set_struct_flag(self._data, "is_reversed", value)

    @property
    def dithered(self) -> bool | None:
        """Whether the gradient is dithered, or `None` if not set."""
        return _field(self._data, "is_dithered", bool)

    @dithered.setter
    @_mutates(settings=True)
    def dithered(self, value: bool) -> None:
        _set_struct_flag(self._data, "is_dithered", value)

    @property
    def gradient_name(self) -> str | None:
        """Name of the gradient, or `None` if not set."""
        return None if self._data is None else self._data.name.strip("\x00")

    @gradient_name.setter
    @_mutates(settings=True)
    def gradient_name(self, value: str) -> None:
        data = _require(self._data, "name")
        if not isinstance(value, str):
            raise TypeError(f"Cannot write {value!r} as str to name")
        text = value.rstrip("\x00")
        try:
            text.encode("utf-16-be")
        except UnicodeEncodeError:
            raise ValueError(f"Cannot encode {value!r} as UTF-16") from None
        data.name = text + data.name[len(data.name.rstrip("\x00")) :]

    @property
    def color_stops(self) -> list | None:
        """Color stops (copies), or `None` if not set."""
        return None if self._data is None else copy.deepcopy(self._data.color_stops)

    @property
    def transparency_stops(self) -> list | None:
        """Transparency stops (copies), or `None` if not set."""
        return (
            None if self._data is None else copy.deepcopy(self._data.transparency_stops)
        )

    @property
    def expansion(self) -> int | None:
        """Expansion of the gradient, or `None` if not set."""
        return _field(self._data, "expansion")

    @property
    def interpolation(self) -> float | None:
        """Interpolation between 0.0 and 1.0."""
        return None if self._data is None else self._data.interpolation / 4096.0

    @interpolation.setter
    @_mutates(settings=True)
    def interpolation(self, value: float) -> None:
        _set_interpolation(self._data, value)

    @property
    def length(self) -> int | None:
        """Byte count of the parameter block, or `None` if not set."""
        return _field(self._data, "length")

    @property
    def mode(self) -> int | None:
        """Mode of the gradient, or `None` if not set."""
        return _field(self._data, "mode")

    @property
    def random_seed(self) -> int | None:
        """Random seed of a noise gradient, or `None` if not set."""
        return _field(self._data, "random_seed")

    @random_seed.setter
    @_mutates(settings=True)
    def random_seed(self, value: int) -> None:
        _set_struct_int(self._data, "random_seed", value, _GRADIENT_MAP_SEED_RANGE)

    @property
    def show_transparency(self) -> bool | None:
        """Whether a noise gradient shows transparency, or `None` if not set."""
        return _field(self._data, "show_transparency", bool)

    @show_transparency.setter
    @_mutates(settings=True)
    def show_transparency(self, value: bool) -> None:
        _set_struct_flag(self._data, "show_transparency", value)

    @property
    def use_vector_color(self) -> bool | None:
        """Whether a noise gradient uses vector color, or `None` if not set."""
        return _field(self._data, "use_vector_color", bool)

    @use_vector_color.setter
    @_mutates(settings=True)
    def use_vector_color(self, value: bool) -> None:
        _set_struct_flag(self._data, "use_vector_color", value)

    @property
    def roughness(self) -> int | None:
        """Roughness of a noise gradient, or `None` if not set."""
        return _field(self._data, "roughness")

    @roughness.setter
    @_mutates(settings=True)
    def roughness(self, value: int) -> None:
        _set_struct_int(self._data, "roughness", value, _GRADIENT_MAP_ROUGHNESS_RANGE)

    @property
    def color_model(self) -> int | None:
        """Color model of a noise gradient, or `None` if not set."""
        return _field(self._data, "color_model")

    @property
    def min_color(self) -> list | None:
        """Minimum color of a noise gradient, or `None` if not set."""
        return _field(self._data, "minimum_color", list)

    @property
    def max_color(self) -> list | None:
        """Maximum color of a noise gradient, or `None` if not set."""
        return _field(self._data, "maximum_color", list)
