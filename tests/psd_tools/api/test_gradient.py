"""Gradient values, and GradientFill reading and writing them."""

from __future__ import annotations

import io
from typing import Any

import pytest

from psd_tools import Color, ColorStop, Gradient, OpacityStop, PSDImage
from psd_tools.api.adjustments import GradientFill
from psd_tools.psd.descriptor import Double, Enumerated
from psd_tools.terminology import Enum

from ..utils import full_name

_FILL = "layers/gradient-fill.psd"
_RED, _GREEN, _BLUE = Color.rgb(1, 0, 0), Color.rgb(0, 1, 0), Color.rgb(0, 0, 1)


def _open() -> tuple[PSDImage, Any]:
    psd = PSDImage.open(full_name(_FILL))
    layer = psd[0]
    assert isinstance(layer, GradientFill)
    return psd, layer


def _reopen(psd: PSDImage) -> Any:
    with io.BytesIO() as f:
        psd.save(f)
        f.seek(0)
        return PSDImage.open(f)[0]


def _saved(psd: PSDImage) -> bytes:
    with io.BytesIO() as f:
        psd.save(f)
        return f.getvalue()


def test_from_colors_spaces_stops_evenly() -> None:
    gradient = Gradient.from_colors([_RED, _GREEN, _BLUE], name="rgb")
    assert [s.location for s in gradient.colors] == [0.0, 0.5, 1.0]
    assert [(s.opacity, s.location) for s in gradient.opacities or ()] == [
        (1.0, 0.0),
        (1.0, 1.0),
    ]
    assert gradient.name == "rgb"


@pytest.mark.parametrize(
    "build",
    [
        lambda: Gradient([ColorStop(0, _RED)]),
        lambda: Gradient(
            [ColorStop(0, _RED), ColorStop(0.7, _RED), ColorStop(0.3, _RED)]
        ),
        lambda: Gradient(
            [ColorStop(0, _RED), ColorStop(1, _BLUE)], [OpacityStop(0, 1)]
        ),
        lambda: Gradient([ColorStop(0, _RED), ColorStop(1, _BLUE)], smoothness=2),
        lambda: ColorStop(1.5, _RED),
        lambda: ColorStop(0, _RED, midpoint=float("nan")),
        lambda: ColorStop(0, None),
        lambda: ColorStop(0, _RED, kind="foreground"),
        lambda: OpacityStop(0, 2),
        lambda: Gradient.from_colors([_RED]),
    ],
)
def test_an_invalid_value_is_refused(build: Any) -> None:
    with pytest.raises(ValueError):
        build()


def test_wrong_types_are_refused() -> None:
    with pytest.raises(TypeError):
        ColorStop(0, (1, 0, 0))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ColorStop("0", _RED)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Gradient("ab")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Gradient([OpacityStop(0, 1), OpacityStop(1, 1)])  # type: ignore[list-item]


def test_equal_locations_make_a_hard_edge_and_a_value_is_hashable() -> None:
    gradient = Gradient(
        [
            ColorStop(0, _RED),
            ColorStop(0.5, _RED),
            ColorStop(0.5, _BLUE),
            ColorStop(1, _BLUE),
        ]
    )
    assert hash(gradient) == hash(Gradient(list(gradient.colors)))


def test_reads_the_fixture() -> None:
    _, layer = _open()
    gradient = layer.gradient
    assert gradient.name == "Color to Transparent"
    assert gradient.smoothness == 1.0
    assert [(s.location, s.color) for s in gradient.colors] == [
        (0.0, _RED),
        (1.0, _RED),
    ]
    assert [(s.location, s.opacity) for s in gradient.opacities] == [
        (0.0, 1.0),
        (1.0, 0.0),
    ]


def test_reading_then_writing_the_same_value_changes_no_byte() -> None:
    psd, layer = _open()
    before = _saved(psd)
    layer.gradient = layer.gradient
    assert _saved(psd) == before


def test_set_save_reopen_reads_back_and_leaves_the_rest_byte_identical() -> None:
    psd, layer = _open()
    value = Gradient(
        [ColorStop(0, _RED), ColorStop(0.5, _GREEN, 0.25), ColorStop(1, _BLUE)],
        [OpacityStop(0, 1), OpacityStop(0.25, 0.5, 0.75), OpacityStop(1, 0.5)],
        0.5,
        "three",
    )
    other = {k: v for k, v in layer._data.items() if k != b"Grad"}
    layer.gradient = value
    assert _reopen(psd).gradient == value
    assert {k: v for k, v in layer._data.items() if k != b"Grad"} == other


def test_a_removed_stop_is_dropped_and_an_added_one_copies_its_neighbour() -> None:
    _, layer = _open()
    grad = layer._data[b"Grad"]
    list_object = grad[b"Clrs"]
    list_object[1][b"extra"] = list_object[1][b"Mdpn"]  # an unknown key
    layer.gradient = Gradient.from_colors([_RED, _GREEN, _BLUE])
    assert grad[b"Clrs"] is list_object
    assert [b"extra" in s for s in list_object] == [False, True, True]
    layer.gradient = Gradient.from_colors([_BLUE, _GREEN])
    assert len(list_object) == 2 and len(grad[b"Trns"]) == 2


def test_a_colour_in_another_space_is_converted_to_the_stored_class() -> None:
    _, layer = _open()
    layer.gradient = Gradient.from_colors([Color.gray(0.5), Color.cmyk(0, 0, 0, 0)])
    assert layer.gradient.colors[0].color.space == "rgb"


def test_a_foreground_stop_keeps_its_stored_colour_and_reads_without_one() -> None:
    psd, layer = _open()
    value = Gradient(
        [ColorStop(0, None, kind="foreground"), ColorStop(1, None, kind="background")]
    )
    layer.gradient = value
    again = _reopen(psd).gradient
    assert [s.kind for s in again.colors] == ["foreground", "background"]
    assert all(s.color is None for s in again.colors)
    assert Enum.ForegroundColor == layer._data[b"Grad"][b"Clrs"][0][b"Type"].enum


def test_a_user_stop_without_a_colour_gets_one() -> None:
    _, layer = _open()
    layer.gradient = Gradient(
        [ColorStop(0, None, kind="foreground"), ColorStop(1, None, kind="background")]
    )
    for stop in layer._data[b"Grad"][b"Clrs"]:
        del stop[b"Clr "]
    layer.gradient = Gradient.from_colors([_GREEN, _BLUE])
    assert layer.gradient.colors[0].color == _GREEN


def test_unsorted_stored_stops_read_sorted_and_an_unknown_type_is_a_user_stop() -> None:
    _, layer = _open()
    grad = layer._data[b"Grad"]
    grad[b"Clrs"].reverse()
    grad[b"Clrs"][0][b"Type"] = Enumerated(b"Clry", b"Zzzz")
    assert [s.location for s in layer.gradient.colors] == [0.0, 1.0]
    assert layer.gradient.colors[1].kind == "user"


def test_a_noise_gradient_reads_none_and_refuses_a_write() -> None:
    _, layer = _open()
    layer._data[b"Grad"][b"GrdF"] = Enumerated(b"GrdF", Enum.ColorNoise)
    assert layer.gradient is None
    with pytest.raises(ValueError, match="custom gradient"):
        layer.gradient = Gradient.from_colors([_RED, _BLUE])


def test_a_bad_write_changes_nothing() -> None:
    psd, layer = _open()
    before = _saved(psd)
    with pytest.raises(TypeError):
        layer.gradient = [_RED, _BLUE]
    with pytest.raises(TypeError):
        layer.gradient = None
    layer._data[b"Grad"][b"Clrs"][1][b"Clr "][b"Rd  "] = Enumerated(b"a", b"b")
    before = _saved(psd)
    with pytest.raises(ValueError):
        layer.gradient = Gradient.from_colors([_RED, _GREEN, _BLUE])
    assert len(layer._data[b"Grad"][b"Clrs"]) == 2
    assert _saved(psd) == before


def test_a_colour_outside_its_range_warns_at_the_caller() -> None:
    _, layer = _open()
    with pytest.warns(UserWarning) as caught:
        layer.gradient = Gradient.from_colors([Color.rgb(2, 0, 0), _BLUE])
    assert caught[0].filename == __file__


def test_a_fractional_location_is_stored_on_the_4096_grid() -> None:
    _, layer = _open()
    layer.gradient = Gradient(
        [ColorStop(0, _RED), ColorStop(1 / 3, _GREEN), ColorStop(1, _BLUE)]
    )
    assert layer._data[b"Grad"][b"Clrs"][1][b"Lctn"] == round(4096 / 3)


def test_a_key_the_file_leaves_out_is_read_as_its_default_and_written_when_needed() -> (
    None
):
    psd, layer = _open()
    grad = layer._data[b"Grad"]
    for stop in [*grad[b"Clrs"], *grad[b"Trns"]]:
        del stop[b"Mdpn"]
    del grad[b"Intr"], grad[b"Nm  "]
    before = layer.gradient
    layer.gradient = before
    assert b"Mdpn" not in grad[b"Clrs"][0] and b"Intr" not in grad
    layer.gradient = Gradient(
        [ColorStop(0, _RED, 0.25), ColorStop(1, _BLUE)],
        [OpacityStop(0, 0.5), OpacityStop(1, 1)],
        0.5,
        "named",
    )
    again = _reopen(psd).gradient
    assert again.colors[0].midpoint == 0.25 and again.opacities[0].opacity == 0.5
    assert (again.smoothness, again.name) == (0.5, "named")


def test_stored_outer_stops_inside_the_range_are_kept() -> None:
    psd, layer = _open()
    for stop, at in zip(layer._data[b"Grad"][b"Clrs"], (1024, 3072), strict=True):
        stop[b"Lctn"].value = at
    before = _saved(psd)
    assert [s.location for s in layer.gradient.colors] == [0.25, 0.75]
    layer.gradient = layer.gradient
    assert _saved(psd) == before


def test_a_float_midpoint_is_compared_unrounded() -> None:
    _, layer = _open()
    layer._data[b"Grad"][b"Clrs"][0][b"Mdpn"] = Double(50.9)
    assert layer.gradient.colors[0].midpoint == pytest.approx(0.509)
    layer.gradient = Gradient.from_colors([_RED, _RED])
    assert layer.gradient.colors[0].midpoint == 0.5


def test_assigning_an_unsorted_gradient_back_changes_no_byte() -> None:
    psd, layer = _open()
    layer._data[b"Grad"][b"Clrs"].reverse()
    before = _saved(psd)
    layer.gradient = layer.gradient
    assert _saved(psd) == before


def test_an_unrecognised_stop_type_survives_a_change_to_another_field() -> None:
    _, layer = _open()
    stop = layer._data[b"Grad"][b"Clrs"][0]
    stop[b"Type"] = Enumerated(b"Clry", b"Zzzz")
    layer.gradient = Gradient.from_colors([_GREEN, _BLUE])
    assert stop[b"Type"].enum == b"Zzzz"


def test_a_name_that_is_not_text_is_refused_before_anything_is_written() -> None:
    psd, layer = _open()
    layer._data[b"Grad"][b"Nm  "] = Enumerated(b"a", b"b")
    before = _saved(psd)
    with pytest.raises(ValueError, match="name"):
        layer.gradient = Gradient.from_colors([_GREEN, _BLUE], name="x")
    assert _saved(psd) == before


def test_surviving_stop_descriptors_stay_the_same_objects() -> None:
    _, layer = _open()
    grad = layer._data[b"Grad"]
    stops = list(grad[b"Clrs"]) + list(grad[b"Trns"])
    colour = grad[b"Clrs"][0][b"Clr "]
    layer.gradient = Gradient.from_colors([_GREEN, _BLUE], name="renamed")
    assert all(
        a is b for a, b in zip(stops, [*grad[b"Clrs"], *grad[b"Trns"]], strict=True)
    )
    assert grad[b"Clrs"][0][b"Clr "] is colour
    assert layer.gradient.colors[0].color == _GREEN
    layer.gradient = Gradient.from_colors([_GREEN, _BLUE, _RED])
    assert grad[b"Clrs"][0] is stops[0] and len(grad[b"Clrs"]) == 3
