"""A fill descriptor the compositor cannot read costs that layer, not the document."""

import io
from collections.abc import Callable

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.api.layers import Layer
from psd_tools.composite import paint
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Descriptor, Double
from psd_tools.terminology import Enum, Key

from ..utils import full_name

pytest.importorskip("scipy")

Mutation = Callable[[Descriptor], None]
LayerMutation = Callable[[Layer], None]


def _unknown_color_class(desc: Descriptor) -> None:
    desc[Key.Color].classID = b"XXXX"


def _missing_color(desc: Descriptor) -> None:
    del desc[Key.Color]


def _missing_color_component(desc: Descriptor) -> None:
    del desc[Key.Color][Key.Green]


def _missing_gradient_type(desc: Descriptor) -> None:
    del desc[Key.Type]


def _no_gradient_stops(desc: Descriptor) -> None:
    del desc[Key.Gradient][Key.Colors][:]


def _missing_gradient_form(desc: Descriptor) -> None:
    del desc[Key.Gradient][b"GrdF"]


def _gradient_at_no_angle(desc: Descriptor) -> None:
    desc[Key.Angle] = Double(float("nan"))


def _gradient_offset_to_infinity(desc: Descriptor) -> None:
    desc[Key.Offset] = Descriptor(classID=b"Pnt ")
    desc[Key.Offset][Key.Horizontal] = Double(float("inf"))


def _reopened(psd: PSDImage) -> PSDImage:
    buf = io.BytesIO()
    psd.save(buf)
    buf.seek(0)
    return PSDImage.open(buf)


def _forged(layer_name: str, tag: Tag, mutate: Mutation) -> PSDImage:
    psd = PSDImage.open(full_name("adjustment-fillers.psd"))
    layer = next(x for x in psd.descendants() if x.name == layer_name)
    assert not layer.has_pixels()
    mutate(layer.low_level.tagged_blocks.get_data(tag))
    return _reopened(psd)


FORGED = [
    ("Color Fill 1", Tag.SOLID_COLOR_SHEET_SETTING, _unknown_color_class),
    ("Color Fill 1", Tag.SOLID_COLOR_SHEET_SETTING, _missing_color_component),
    ("Color Fill 1", Tag.SOLID_COLOR_SHEET_SETTING, _missing_color),
    ("Polygon 2", Tag.GRADIENT_FILL_SETTING, _missing_gradient_type),
    ("Polygon 2", Tag.GRADIENT_FILL_SETTING, _missing_gradient_form),
    ("Polygon 2", Tag.GRADIENT_FILL_SETTING, _no_gradient_stops),
    ("Polygon 2", Tag.GRADIENT_FILL_SETTING, _gradient_at_no_angle),
    ("Polygon 2", Tag.GRADIENT_FILL_SETTING, _gradient_offset_to_infinity),
]


@pytest.mark.parametrize(("layer_name", "tag", "mutate"), FORGED)
@pytest.mark.parametrize("force", [False, True])
def test_a_layer_whose_fill_is_unreadable_draws_nothing(
    layer_name: str, tag: Tag, mutate: Mutation, force: bool
) -> None:
    psd = _forged(layer_name, tag, mutate)
    layer = next(x for x in psd.descendants() if x.name == layer_name)
    drawn = layer.composite(force=force)
    assert drawn is not None
    alpha = np.asarray(drawn.getchannel("A"))
    # A layer's own stroke is drawn from the path and survives; the fill's
    # interior is what is lost.
    assert alpha[alpha.shape[0] // 2, alpha.shape[1] // 2] == 0
    assert psd.composite(ignore_preview=True, force=force) is not None


def _stroke_render(layer_name: str, edit: Mutation) -> np.ndarray:
    """The ``stroke.psd`` render after *edit* is applied to the layer's stroke."""
    psd = PSDImage.open(full_name("stroke.psd"))
    layer = next(x for x in psd if x.name == layer_name)
    assert layer.stroke is not None
    edit(layer.stroke.low_level)
    return np.asarray(_reopened(psd).composite(ignore_preview=True, force=True))


def _content(mutate: Mutation) -> Mutation:
    return lambda data: mutate(data[b"strokeStyleContent"])


def _disabled(data: Descriptor) -> None:
    data[b"strokeEnabled"].value = False


def _missing_color_component_in_stroke(desc: Descriptor) -> None:
    del desc[Key.Color][Key.Green]


def _gradient_scaled_to_zero(desc: Descriptor) -> None:
    desc[Key.Scale].value = 0.0


STROKED = [
    ("Shape 1", _missing_gradient_type),
    ("Shape 1", _gradient_scaled_to_zero),
    ("Shape 1", _gradient_at_no_angle),
    ("Rectangle 1", _missing_color_component_in_stroke),
    ("Rectangle 1", _missing_color),
]


@pytest.mark.parametrize(("layer_name", "mutate"), STROKED)
def test_a_stroke_whose_fill_is_unreadable_is_dropped(
    layer_name: str, mutate: Mutation
) -> None:
    intact = _stroke_render(layer_name, lambda data: None)
    forged = _stroke_render(layer_name, _content(mutate))
    strokeless = _stroke_render(layer_name, _disabled)
    assert not np.array_equal(intact, strokeless)
    assert np.array_equal(forged, strokeless)


def test_paint_raises_value_error_on_an_unknown_color_class() -> None:
    psd = PSDImage.open(full_name("adjustment-fillers.psd"))
    layer = next(x for x in psd.descendants() if x.name == "Color Fill 1")
    desc = layer.low_level.tagged_blocks.get_data(Tag.SOLID_COLOR_SHEET_SETTING)
    _unknown_color_class(desc)
    with pytest.raises(ValueError):
        paint.draw_solid_color_fill(layer.bbox, psd.color_mode, desc)


@pytest.mark.parametrize("mutate", [_missing_gradient_type, _missing_gradient_form])
def test_paint_raises_value_error_on_a_gradient_missing_an_enum(
    mutate: Mutation,
) -> None:
    psd = PSDImage.open(full_name("adjustment-fillers.psd"))
    layer = next(x for x in psd.descendants() if x.name == "Polygon 2")
    desc = layer.low_level.tagged_blocks.get_data(Tag.GRADIENT_FILL_SETTING)
    mutate(desc)
    with pytest.raises(ValueError):
        paint.draw_gradient_fill(layer.bbox, psd.color_mode, desc)


@pytest.mark.parametrize("force", [False, True])
def test_a_fill_layer_over_the_budget_still_raises(force: bool) -> None:
    psd = PSDImage.open(full_name("layers-minimal/pattern-fill.psd"))
    layer = next(
        x
        for x in psd.descendants()
        if x.tagged_blocks.get_data(Tag.PATTERN_FILL_SETTING) is not None
    )
    forged = _reopened(psd)
    forged._max_alloc_bytes = 1 << 12
    forged_layer = next(x for x in forged.descendants() if x.name == layer.name)
    with pytest.raises(ValueError, match="over the"):
        forged_layer.composite(force=force)


def test_a_stroke_without_content_is_dropped() -> None:
    forged = _stroke_render("Shape 1", lambda data: data.pop(b"strokeStyleContent"))
    strokeless = _stroke_render("Shape 1", _disabled)
    assert np.array_equal(forged, strokeless)


@pytest.mark.parametrize("force", [False, True])
def test_a_layer_whose_fill_block_does_not_parse_draws_nothing(force: bool) -> None:
    psd = PSDImage.open(full_name("adjustment-fillers.psd"))
    layer = next(x for x in psd.descendants() if x.name == "Color Fill 1")
    layer.low_level.tagged_blocks[Tag.SOLID_COLOR_SHEET_SETTING].data = b"\x00\x01junk"
    forged = _reopened(psd)
    forged_layer = next(x for x in forged.descendants() if x.name == layer.name)
    assert forged_layer.tagged_blocks.get_data(Tag.SOLID_COLOR_SHEET_SETTING) is None
    drawn = forged_layer.composite(force=force)
    assert drawn is not None
    assert not np.asarray(drawn.getchannel("A")).any()


def _corrupt_fill(tag: Tag, mutate: Mutation) -> LayerMutation:
    return lambda layer: mutate(layer.low_level.tagged_blocks.get_data(tag))


def _unparseable_fill(tag: Tag) -> LayerMutation:
    def edit(layer: Layer) -> None:
        layer.low_level.tagged_blocks[tag].data = b"\x00\x01junk"

    return edit


def _missing_pattern_id(desc: Descriptor) -> None:
    del desc[Enum.Pattern][Key.ID]


STORED_FALLBACK = [
    (
        "advanced-blending.psd",
        "Rectangle 1",
        _corrupt_fill(Tag.SOLID_COLOR_SHEET_SETTING, _unknown_color_class),
    ),
    (
        "advanced-blending.psd",
        "Rectangle 1",
        _unparseable_fill(Tag.SOLID_COLOR_SHEET_SETTING),
    ),
    (
        "stroke.psd",
        "Rounded Rectangle 1",
        _corrupt_fill(Tag.VECTOR_STROKE_CONTENT_DATA, _unknown_color_class),
    ),
    (
        "stroke.psd",
        "Shape 1",
        _corrupt_fill(Tag.VECTOR_STROKE_CONTENT_DATA, _missing_pattern_id),
    ),
    (
        "stroke.psd",
        "Rectangle 1",
        _unparseable_fill(Tag.VECTOR_STROKE_CONTENT_DATA),
    ),
]


@pytest.mark.parametrize(("filename", "layer_name", "edit"), STORED_FALLBACK)
def test_a_stored_pixel_fallback_matches_unforced_composite(
    filename: str, layer_name: str, edit: LayerMutation
) -> None:
    psd = PSDImage.open(full_name(filename))
    layer = next(x for x in psd.descendants() if x.name == layer_name)
    assert layer.has_pixels()
    edit(layer)
    forged = _reopened(psd)
    forged_layer = next(x for x in forged.descendants() if x.name == layer_name)
    stored = forged_layer.composite(force=False)
    forced = forged_layer.composite(force=True)
    assert stored is not None and forced is not None
    assert np.array_equal(np.asarray(forced), np.asarray(stored))


def test_a_stored_pixel_fallback_casts_the_stored_drop_shadow() -> None:
    psd = PSDImage.open(full_name("masks.psb"))
    layer = next(x for x in psd.descendants() if x.name == "Rounded Rectangle 3")
    assert layer.has_pixels()
    _unknown_color_class(
        layer.low_level.tagged_blocks.get_data(Tag.SOLID_COLOR_SHEET_SETTING)
    )
    forged = _reopened(psd)
    forged_layer = next(
        x for x in forged.descendants() if x.name == "Rounded Rectangle 3"
    )
    stored = forged.composite(
        ignore_preview=True, layer_filter=lambda x: x is forged_layer, force=False
    )
    forced = forged.composite(
        ignore_preview=True, layer_filter=lambda x: x is forged_layer, force=True
    )
    assert stored is not None and forced is not None
    assert np.array_equal(np.asarray(forced), np.asarray(stored))
    left, top, right, bottom = forged_layer.bbox
    forced_alpha = np.asarray(forced)[:, :, 3]
    outside = np.ones(forced_alpha.shape, dtype=bool)
    outside[top:bottom, left:right] = False
    assert np.any(forced_alpha[outside] > 0)
