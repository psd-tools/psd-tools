"""
Effects module.

Everything here is a read-only view on the layer's effects descriptor; none
of it has a setter. An effect is changed by editing its ``low_level`` descriptor in
place, which is the sanctioned way in, and an edit made that way has to be
followed by :py:meth:`~psd_tools.PSDImage.mark_updated` --
nothing else tells the document that its stored preview no longer matches
its layers::

    from psd_tools.psd.descriptor import UnitFloat
    from psd_tools.terminology import Key, Unit

    layer.effects[0].low_level[Key.Opacity] = UnitFloat(50.0, Unit.Percent)
    psd.mark_updated()

In place, because the view is rebuilt on every access: rebinding
``low_level`` itself replaces an object the next access throws away.
"""

import functools
import logging
import warnings
from collections.abc import Iterator
from typing import Any, Protocol, Type, TypeVar  # noqa: UP035

from psd_tools.api._deprecation import deprecated_alias
from psd_tools.api._descriptor import get_blend_mode, get_enum, get_scalar
from psd_tools.api.protocols import LayerProtocol
from psd_tools.constants import (
    BevelDirection,
    BevelStyle,
    BevelTechnique,
    BlendMode,
    GlowSource,
    GlowTechnique,
    GradientType,
    Resource,
    StrokeFillType,
    StrokePosition,
    Tag,
)
from psd_tools.psd.descriptor import Descriptor, List
from psd_tools.psd.image_resources import ImageResources
from psd_tools.registry import new_registry
from psd_tools.terminology import Key, Klass

logger = logging.getLogger(__name__)

_TYPES, register = new_registry()

_E = TypeVar("_E", bound="_Effect")


_EFFECTS_TAGS = (
    Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
    Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V0,
    Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V1,
)

_MULTI_EFFECT_KEYS = {
    b"DrSh": b"dropShadowMulti",
    b"IrSh": b"innerShadowMulti",
    b"SoFi": b"solidFillMulti",
    b"GrFl": b"gradientFillMulti",
    b"FrFX": b"frameFXMulti",
}


@functools.cache
def _kind_by_name() -> dict[str, type["_Effect"]]:
    """Effect classes by lowercased class name, built once the registry is full."""
    return {kls.__name__.lower(): kls for kls in _TYPES.values()}


def _master_switch(data: Descriptor | None) -> bool:
    """Whether the master fx switch is on. False when there is no block."""
    return get_scalar(data, b"masterFXSwitch", bool, False)


class Effects:
    """
    List-like effects.

    A live view on the layer's effects block: every access re-reads the
    descriptor, so an edit made underneath shows through, and :py:attr:`items`
    hands out a fresh list that cannot write back into the proxy.

    Only effects that this version can interpret are kept: one that is neither
    present nor enabled, and one whose effect class has no handler here, are
    both skipped. A layer whose effects block did not parse at all
    has no effects.

    For drop shadow, inner shadow, color overlay, gradient overlay and stroke,
    a multi-effect list replaces the single effect, even when the list is empty
    or has no enabled entries. A multi value that is not a list leaves the
    single effect in place.

    The block itself is not this proxy's subject. Photoshop creates it with
    the first effect attached and leaves it behind once the last is removed,
    so it outlives everything it ever listed. A caller who wants that fact
    asks the low-level structure, which spells the block three ways::

        any(
            tag in layer.tagged_blocks
            for tag in (
                Tag.OBJECT_BASED_EFFECTS_LAYER_INFO,
                Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V0,
                Tag.OBJECT_BASED_EFFECTS_LAYER_INFO_V1,
            )
        )
    """

    _data = deprecated_alias("_data", "low_level", settable=False)

    def __init__(self, layer: LayerProtocol):
        self._layer = layer

    @property
    def low_level(self) -> Descriptor | None:
        """The layer's effects descriptor, or None if there is none to read."""
        for tag in _EFFECTS_TAGS:
            # A block that could not be read is skipped, like a missing one:
            # both are the no-effects case, which every property below
            # answers for rather than raising (#828).
            data = self._layer.tagged_blocks.get_data(tag)
            if isinstance(data, Descriptor):
                return data
        return None

    def _list(
        self, data: Descriptor | None, kind: type["_Effect"] | None = None
    ) -> list["_Effect"]:
        """Return the effects ``data`` lists, in file order.

        Takes the descriptor rather than reading it, so :py:meth:`of_type`, which
        needs the master switch as well, reads the tagged blocks once. With
        ``kind``, other effect classes are skipped before their flags are read.
        """
        items: list[_Effect] = []
        if data is None:
            return items
        superseded = {
            single
            for single, multi in _MULTI_EFFECT_KEYS.items()
            if isinstance(data.get(multi), List)
        }
        for key in data:
            if key in superseded:
                continue
            value = data[key]
            if not isinstance(value, List):
                value = [value]
            for item in value:
                if (
                    kind is not None
                    and isinstance(item, Descriptor)
                    and _TYPES.get(item.classID) is not kind
                ):
                    continue
                # Photoshop draws an enabled effect whatever ``present`` says,
                # and writes unused ones as neither (#1149).
                if not (
                    isinstance(item, Descriptor)
                    and (
                        get_scalar(item, b"present", bool, False)
                        or get_scalar(item, Key.Enabled, bool, False)
                    )
                ):
                    continue
                kls = _TYPES.get(item.classID)
                if kls is None:
                    # Skip it, like the effect above that is not present.
                    # Rejecting it is defensible on its own, but ``Effects`` is
                    # read from read-only paths -- ``has_effects()``, and
                    # ``Layer.__repr__`` through it -- that can only pass a
                    # raise on. One effect lost, rather than the document
                    # (#828).
                    logger.debug("Effect class not found for %r", item.classID)
                    continue
                items.append(kls(item, self._layer._psd.image_resources))
        return items

    @property
    def scale(self) -> float:
        """The fx list's scale, in percent.

        100.0 where there is nothing to read, which is what a block that
        omits the key already answers. :py:attr:`enabled` answers on the
        same guard rather than raising, and this now matches it.
        """
        data = self.low_level
        if data is None:
            return 100.0
        return get_scalar(data, Key.Scale, float, 100.0)

    @property
    def enabled(self) -> bool:
        """Whether the master fx switch is on.

        Photoshop's one switch over the whole fx list, which greys every entry
        out at once. It says nothing about the individual effects' ``enabled``
        flags, and a list it has switched off still lists them.

        :rtype: bool
        """
        return _master_switch(self.low_level)

    @property
    def items(self) -> list["_Effect"]:
        """The listed effects, as a new list on every access."""
        return self._list(self.low_level)

    @property
    def active(self) -> list["_Effect"]:
        """The effects Photoshop draws, being the enabled ones under an on master switch."""
        return self.of_type(_Effect, active=True)

    def of_type(self, cls: Type[_E], active: bool = False) -> list[_E]:  # noqa: UP006
        """Return the listed effects that are instances of ``cls``, in file order.

        :param cls: An effect class, e.g. :py:class:`Stroke`.
        :param active: If true, only the effects that are drawn, as
            :py:attr:`active`.
        """
        data = self.low_level
        if active and not _master_switch(data):
            return []
        kind = cls if cls in _TYPES.values() else None
        return [
            item
            for item in self._list(data, kind)
            if isinstance(item, cls) and (item.enabled or not active)
        ]

    @property
    def drop_shadows(self) -> list["DropShadow"]:
        """The listed drop shadows, in file order."""
        return self.of_type(DropShadow)

    @property
    def inner_shadows(self) -> list["InnerShadow"]:
        """The listed inner shadows, in file order."""
        return self.of_type(InnerShadow)

    @property
    def color_overlays(self) -> list["ColorOverlay"]:
        """The listed color overlays, in file order."""
        return self.of_type(ColorOverlay)

    @property
    def gradient_overlays(self) -> list["GradientOverlay"]:
        """The listed gradient overlays, in file order."""
        return self.of_type(GradientOverlay)

    @property
    def strokes(self) -> list["Stroke"]:
        """The listed strokes, in file order."""
        return self.of_type(Stroke)

    @property
    def outer_glow(self) -> "OuterGlow | None":
        """The listed outer glow, or None. Enabled or not; see :py:attr:`active`."""
        return next(iter(self.of_type(OuterGlow)), None)

    @property
    def inner_glow(self) -> "InnerGlow | None":
        """The listed inner glow, or None. Enabled or not; see :py:attr:`active`."""
        return next(iter(self.of_type(InnerGlow)), None)

    @property
    def pattern_overlay(self) -> "PatternOverlay | None":
        """The listed pattern overlay, or None. Enabled or not; see :py:attr:`active`."""
        return next(iter(self.of_type(PatternOverlay)), None)

    @property
    def bevel_emboss(self) -> "BevelEmboss | None":
        """The listed bevel and emboss, or None. Enabled or not; see :py:attr:`active`."""
        return next(iter(self.of_type(BevelEmboss)), None)

    @property
    def satin(self) -> "Satin | None":
        """The listed satin, or None. Enabled or not; see :py:attr:`active`."""
        return next(iter(self.of_type(Satin)), None)

    def find(self, name: str, enabled: bool = True) -> Iterator["_Effect"]:
        """Iterate effect items by name.

        .. deprecated:: 1.29
            Use the per-kind accessors, :py:meth:`of_type` or :py:attr:`active`.

        :param name: Effect name, e.g. `DropShadow`, `InnerShadow`, `OuterGlow`,
            `InnerGlow`, `ColorOverlay`, `GradientOverlay`, `PatternOverlay`,
            `Stroke`, `BevelEmboss`, or `Satin`.
        :param enabled: If true, only return enabled effects.
        :rtype: Iterator[Effect]
        """
        warnings.warn(
            "Effects.find() is deprecated; use the per-kind accessors, "
            "Effects.of_type() or Effects.active.",
            DeprecationWarning,
            stacklevel=2,
        )
        target_kls = _kind_by_name().get(name.lower())
        if target_kls is None:
            logger.debug("Effect class not found for name=%r", name)
            return iter(())
        return iter(self.of_type(target_kls, active=enabled))

    def __len__(self) -> int:
        return len(self.items)

    def __iter__(self) -> Iterator["_Effect"]:
        return iter(self.items)

    def __getitem__(self, key: int) -> "_Effect":
        return self.items[key]

    def __repr__(self) -> str:
        return "{}({})".format(
            self.__class__.__name__,
            " ".join(x.__class__.__name__.lower() for x in self.items),
        )


class _EffectProtocol(Protocol):
    """Effect protocol."""

    low_level: Descriptor
    _image_resources: ImageResources


class _Effect(_EffectProtocol):
    """Base Effect class.

    A read-only view on one entry of the layer's fx list. ``low_level`` is
    that entry, and the only way to change one; see the module docstring for
    what an edit through it owes the document.
    """

    descriptor = deprecated_alias("descriptor", "low_level")

    def __init__(self, descriptor: Descriptor, image_resources: ImageResources):
        #: The effect descriptor. See the module docstring before editing it.
        self.low_level = descriptor
        self._image_resources = image_resources

    @property
    def enabled(self) -> bool:
        """Whether if the effect is enabled."""
        return get_scalar(self.low_level, Key.Enabled, bool, False)

    @property
    def present(self) -> bool:
        """The effect's stored ``present`` flag.

        Photoshop draws an effect by :py:attr:`enabled` alone, so an enabled
        effect can report False here.
        """
        return get_scalar(self.low_level, b"present", bool, False)

    @property
    def shown(self) -> bool:
        """Whether if the effect is shown in dialog."""
        return get_scalar(self.low_level, b"showInDialog", bool, False)

    @property
    def opacity(self) -> float:
        """Layer effect opacity in percentage."""
        return get_scalar(self.low_level, Key.Opacity, float, 100.0)

    def has_patterns(self) -> bool:
        return isinstance(self, _PatternMixin) and self.pattern is not None

    @property
    def name(self) -> str:
        """Effect name."""
        return self.__class__.__name__

    def __repr__(self) -> str:
        return self.name

    def _repr_pretty_(self, p: Any, cycle: bool) -> None:
        if cycle:
            return
        p.text(self.__repr__())


class _ColorMixin(_EffectProtocol):
    @property
    def color(self) -> Descriptor:
        """Color."""
        return self.low_level.get(Key.Color)

    @property
    def blend_mode(self) -> BlendMode:
        """Effect blending mode, `NORMAL` where the descriptor does not say."""
        return get_blend_mode(self.low_level, Key.Mode, BlendMode.NORMAL)


class _ChokeNoiseMixin(_ColorMixin):
    @property
    def choke(self) -> float:
        """Choke level in percent."""
        return get_scalar(self.low_level, Key.ChokeMatte, float, 0.0)

    @property
    def size(self) -> float:
        """Size in pixels."""
        return get_scalar(self.low_level, Key.Blur, float, 0.0)

    @property
    def noise(self) -> float:
        """Noise level in percent."""
        return get_scalar(self.low_level, Key.Noise, float, 0.0)

    @property
    def anti_aliased(self) -> bool:
        """Angi-aliased."""
        return get_scalar(self.low_level, Key.AntiAlias, bool, False)

    @property
    def contour(self) -> Descriptor:
        """Contour configuration."""
        return self.low_level.get(Key.TransferSpec)


class _AngleMixin(_EffectProtocol):
    @property
    def use_global_light(self) -> bool:
        """Using global light."""
        return get_scalar(self.low_level, Key.UseGlobalAngle, bool, False)

    @property
    def angle(self) -> float:
        """Angle value."""
        if self.use_global_light:
            return self._image_resources.get_data(Resource.GLOBAL_ANGLE, 30.0)
        return get_scalar(self.low_level, Key.LocalLightingAngle, float, 0.0)


class _GradientMixin(_EffectProtocol):
    @property
    def gradient(self) -> Descriptor:
        """Gradient configuration."""
        return self.low_level.get(Key.Gradient)

    @property
    def angle(self) -> float:
        """Angle value."""
        return get_scalar(self.low_level, Key.Angle, float, 0.0)

    @property
    def type(self) -> GradientType | None:
        """
        Gradient type, or None where the descriptor does not say.

        That is most of them: :py:class:`Stroke` and the two glows inherit
        this property from the gradient mixin, while only a gradient writes
        the key.
        """
        return get_enum(self.low_level, Key.Type, GradientType)

    @property
    def reversed(self) -> bool:
        """Reverse flag."""
        return get_scalar(self.low_level, Key.Reverse, bool, False)

    @property
    def dithered(self) -> bool:
        """Dither flag."""
        return get_scalar(self.low_level, Key.Dither, bool, False)

    @property
    def offset(self) -> Descriptor:
        """Offset value in Pnt descriptor."""
        return self.low_level.get(Key.Offset)


class _PatternMixin(_EffectProtocol):
    # ``b"Ptrn"`` and ``b"Lnkd"`` below are the codes Photoshop writes for
    # these keys, and they are also Enum.Pattern and Enum.Linked. Adobe
    # reuses a code across roles, and the Enum/Key/Klass split is a
    # psd-tools convention, so a key spelled like an Enum is not a bug.

    @property
    def pattern(self) -> Descriptor:
        """Pattern config."""
        # TODO: Expose nested property.
        return self.low_level.get(b"Ptrn")

    @property
    def linked(self) -> bool:
        """Linked; `True` when not stored."""
        return get_scalar(self.low_level, b"Lnkd", bool, True)

    @property
    def angle(self) -> float:
        """Angle value."""
        return get_scalar(self.low_level, Key.Angle, float, 0.0)

    @property
    def phase(self) -> Descriptor:
        """Phase value in Point."""
        return self.low_level.get(b"phase")


class _ShadowEffect(_Effect, _ChokeNoiseMixin, _AngleMixin):
    """Base class for shadow effect."""

    @property
    def distance(self) -> float:
        """Distance in pixels."""
        return get_scalar(self.low_level, Key.Distance, float, 0.0)


class _GlowEffect(_Effect, _ChokeNoiseMixin, _GradientMixin):
    """Base class for glow effect."""

    @property
    def glow_type(self) -> GlowTechnique | None:
        """Glow technique, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.GlowTechnique, GlowTechnique)

    @property
    def quality_range(self) -> float:
        """Quality range in percent."""
        return get_scalar(self.low_level, Key.InputRange, float, 0.0)

    @property
    def quality_jitter(self) -> float:
        """Quality jitter in percent."""
        return get_scalar(self.low_level, Key.ShadingNoise, float, 0.0)


class _OverlayEffect(_Effect):
    @property
    def blend_mode(self) -> BlendMode:
        """Effect blending mode, `NORMAL` where the descriptor does not say."""
        return get_blend_mode(self.low_level, Key.Mode, BlendMode.NORMAL)


class _AlignScaleMixin(_EffectProtocol):
    @property
    def scale(self) -> float:
        """Scale value."""
        return get_scalar(self.low_level, Key.Scale, float, 1.0)

    @property
    def aligned(self) -> bool:
        """Aligned; `True` when not stored."""
        return get_scalar(self.low_level, Key.Alignment, bool, True)


@register(Klass.DropShadow.value)
class DropShadow(_ShadowEffect):
    """Drop shadow effect."""

    @property
    def layer_knocks_out(self) -> bool:
        """Layers are knocking out."""
        return get_scalar(self.low_level, b"layerConceals", bool, False)


@register(Klass.InnerShadow.value)
class InnerShadow(_ShadowEffect):
    """Inner shadow effect."""


@register(Klass.OuterGlow.value)
class OuterGlow(_GlowEffect):
    """Outer glow effect."""

    @property
    def spread(self) -> float:
        """Spread level in percent, the same value as `choke`."""
        return self.choke


@register(Klass.InnerGlow.value)
class InnerGlow(_GlowEffect):
    """Inner glow effect."""

    @property
    def glow_source(self) -> GlowSource | None:
        """Elements source, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.InnerGlowSource, GlowSource)


@register(Klass.SolidFill.value)
class ColorOverlay(_OverlayEffect, _ColorMixin):
    """Color overlay effect."""


@register(b"GrFl")  # Enum.GradientFill's code, reused as a class ID.
class GradientOverlay(_OverlayEffect, _AlignScaleMixin, _GradientMixin):
    """Gradient overlay effect."""


@register(b"patternFill")
class PatternOverlay(_OverlayEffect, _AlignScaleMixin, _PatternMixin):
    """Pattern overlay effect."""

    @property
    def linked(self) -> bool:
        """Whether the tiling is linked to the layer (stored as ``Algn``)."""
        return get_scalar(self.low_level, Key.Alignment, bool, True)


@register(Klass.FrameFX.value)
class Stroke(_Effect, _ColorMixin, _PatternMixin, _GradientMixin):
    """Stroke effect."""

    @property
    def position(self) -> StrokePosition | None:
        """Position of the stroke, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.Style, StrokePosition)

    @property
    def fill_type(self) -> StrokeFillType | None:
        """Fill type, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.PaintType, StrokeFillType)

    @property
    def size(self) -> float:
        """Size value."""
        return get_scalar(self.low_level, Key.SizeKey, float, 0.0)

    @property
    def overprint(self) -> bool:
        """Overprint flag."""
        return get_scalar(self.low_level, b"overprint", bool, False)


@register(Klass.BevelEmboss.value)
class BevelEmboss(_Effect, _AngleMixin):
    """Bevel and emboss effect."""

    @property
    def highlight_mode(self) -> BlendMode:
        """Highlight blending mode, `NORMAL` where the descriptor does not say."""
        return get_blend_mode(self.low_level, Key.HighlightMode, BlendMode.NORMAL)

    @property
    def highlight_color(self) -> Descriptor:
        """Highlight color value."""
        return self.low_level.get(Key.HighlightColor)

    @property
    def highlight_opacity(self) -> float:
        """Highlight opacity value in percentage."""
        return get_scalar(self.low_level, Key.HighlightOpacity, float, 50.0)

    @property
    def shadow_mode(self) -> BlendMode:
        """Shadow blending mode, `NORMAL` where the descriptor does not say."""
        return get_blend_mode(self.low_level, Key.ShadowMode, BlendMode.NORMAL)

    @property
    def shadow_color(self) -> Descriptor:
        """Shadow color value."""
        return self.low_level.get(Key.ShadowColor)

    @property
    def shadow_opacity(self) -> float:
        """Shadow opacity value in percentage."""
        return get_scalar(self.low_level, Key.ShadowOpacity, float, 50.0)

    @property
    def bevel_type(self) -> BevelTechnique | None:
        """Bevel technique, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.BevelTechnique, BevelTechnique)

    @property
    def bevel_style(self) -> BevelStyle | None:
        """Bevel style, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.BevelStyle, BevelStyle)

    @property
    def altitude(self) -> float:
        """Altitude value in angle."""
        if self.use_global_light:
            return float(self._image_resources.get_data(Resource.GLOBAL_ALTITUDE, 30.0))
        return get_scalar(self.low_level, Key.LocalLightingAltitude, float, 30.0)

    @property
    def depth(self) -> float:
        """Depth value in percentage."""
        return get_scalar(self.low_level, Key.StrengthRatio, float, 0.0)

    @property
    def size(self) -> float:
        """Size value in pixel."""
        return get_scalar(self.low_level, Key.Blur, float, 0.0)

    @property
    def direction(self) -> BevelDirection | None:
        """Direction, or None where the descriptor does not say."""
        return get_enum(self.low_level, Key.BevelDirection, BevelDirection)

    @property
    def contour(self) -> Descriptor:
        """Contour configuration."""
        return self.low_level.get(Key.TransferSpec)

    @property
    def anti_aliased(self) -> bool:
        """Anti-aliased."""
        return get_scalar(self.low_level, b"antialiasGloss", bool, False)

    @property
    def soften(self) -> float:
        """Soften value in pixels."""
        return get_scalar(self.low_level, Key.Softness, float, 0.0)

    @property
    def use_shape(self) -> bool:
        """Using shape."""
        return get_scalar(self.low_level, b"useShape", bool, False)

    @property
    def use_texture(self) -> bool:
        """Using texture."""
        return get_scalar(self.low_level, b"useTexture", bool, False)


@register(Klass.ChromeFX.value)
class Satin(_Effect, _ColorMixin):
    """Satin effect."""

    @property
    def anti_aliased(self) -> bool:
        """Anti-aliased."""
        return get_scalar(self.low_level, Key.AntiAlias, bool, False)

    @property
    def inverted(self) -> bool:
        """Inverted."""
        return get_scalar(self.low_level, Key.Invert, bool, False)

    @property
    def angle(self) -> float:
        """Angle value in degrees."""
        return get_scalar(self.low_level, Key.LocalLightingAngle, float, 0.0)

    @property
    def distance(self) -> float:
        """Distance value in pixels."""
        return get_scalar(self.low_level, Key.Distance, float, 120.0)

    @property
    def size(self) -> float:
        """Size value in pixel."""
        return get_scalar(self.low_level, Key.Blur, float, 120.0)

    @property
    def contour(self) -> Descriptor:
        """Contour configuration."""
        return self.low_level.get(Key.MappingShape)
