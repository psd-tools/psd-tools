"""PatternFill reads and writes its pattern, scale, angle, link and phase."""

from __future__ import annotations

import copy
import io
from typing import Any

import pytest

from psd_tools import PatternRef, PSDImage
from psd_tools.api.adjustments import PatternFill
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Double, Integer
from psd_tools.terminology import Unit

from ..utils import full_name

_SETTINGS = "layers/pattern-fill-settings.psd"
_GRASS = PatternRef("Tree Tile 4", "92150a0d-bc3e-9349-adc8-869fb042a4b0")
_OTHER = PatternRef("Other", "00000000-1111-2222-3333-444444444444")


def _open() -> PSDImage:
    return PSDImage.open(full_name(_SETTINGS))


def _layer(psd: PSDImage, name: str) -> Any:
    layer = next(x for x in psd.descendants() if x.name == name)
    assert isinstance(layer, PatternFill)
    return layer


def _reopen(psd: PSDImage) -> PSDImage:
    with io.BytesIO() as f:
        psd.save(f)
        f.seek(0)
        return PSDImage.open(f)


def _with_second_pattern(psd: PSDImage) -> None:
    blocks = psd.tagged_blocks
    assert blocks is not None
    records = blocks.get_data(Tag.PATTERNS1)
    clone = copy.deepcopy(records[0])
    clone.pattern_id = _OTHER.id
    clone.name = _OTHER.name
    records.append(clone)


def _bytes(layer: Any) -> bytes:
    return layer.tagged_blocks[type(layer)._KEY].data.tobytes()


def test_a_file_without_settings_reads_the_defaults() -> None:
    layer = _layer(_open(), "default")
    assert layer.pattern == _GRASS
    assert (layer.scale, layer.angle, layer.linked, layer.phase) == (
        1.0,
        0.0,
        True,
        (0.0, 0.0),
    )


def test_the_settings_are_what_photoshop_stored() -> None:
    layer = _layer(_open(), "custom")
    assert layer.pattern == _GRASS
    assert layer.scale == 1.5  # stored as 150 percent
    assert layer.angle == 30.0
    assert layer.linked is False
    assert layer.phase == (10.0, 20.0)


def test_the_document_lists_its_patterns() -> None:
    assert _open().patterns == [_GRASS]
    assert PSDImage.open(full_name("layers/pattern-fill.psd")).patterns[0].name == (
        "$$$/Presets/Patterns/ColorPaper_pat/MetallicFlecks=Metallic Flecks"
    )


def test_setting_a_value_it_already_reads_changes_nothing() -> None:
    psd = _open()
    for name in ("default", "custom"):
        layer = _layer(psd, name)
        before = _bytes(layer)
        for attr in ("pattern", "scale", "angle", "linked", "phase"):
            setattr(layer, attr, getattr(layer, attr))
        assert _bytes(layer) == before
    assert psd.revision == 0


@pytest.mark.parametrize("name", ["default", "custom"])
def test_every_setting_round_trips(name: str) -> None:
    psd = _open()
    _with_second_pattern(psd)
    layer = _layer(psd, name)
    others = [_bytes(_layer(psd, n)) for n in ("default", "custom") if n != name]
    layer.pattern = _OTHER
    layer.scale = 2.5
    layer.angle = -45.5
    layer.linked = name != "default"
    layer.phase = (3.0, -4.0)
    again = _layer(_reopen(psd), name)
    assert again.pattern == _OTHER
    assert again.scale == 2.5
    assert again.angle == -45.5
    assert again.linked is (name != "default")
    assert again.phase == (3.0, -4.0)
    assert others == [
        _bytes(_layer(psd, n)) for n in ("default", "custom") if n != name
    ]


@pytest.mark.parametrize("name", ["default", "custom"])
def test_a_written_element_has_the_unit_photoshop_uses(name: str) -> None:
    layer = _layer(_open(), name)
    layer.scale = 2.0
    layer.angle = 90.0
    layer.phase = (5.0, 6.0)
    data = layer._data
    assert (data[b"Scl "].unit, data[b"Scl "].value) == (Unit.Percent, 200.0)
    assert (data[b"Angl"].unit, data[b"Angl"].value) == (Unit.Angle, 90.0)
    assert data[b"phase"].classID == b"Pnt "
    assert isinstance(data[b"phase"][b"Hrzn"], Double)


def test_a_default_is_not_added_to_a_block_that_leaves_it_out() -> None:
    layer = _layer(_open(), "default")
    before = _bytes(layer)
    layer.scale = 1.0
    layer.angle = 0.0
    layer.linked = True
    layer.phase = (0.0, 0.0)
    assert _bytes(layer) == before


def test_a_pattern_the_document_lacks_is_refused() -> None:
    psd = _open()
    layer = _layer(psd, "custom")
    before = _bytes(layer)
    with pytest.raises(ValueError, match="no pattern"):
        layer.pattern = _OTHER
    assert _bytes(layer) == before
    assert psd.revision == 0


def test_the_document_names_the_pattern() -> None:
    psd = _open()
    layer = _layer(psd, "custom")
    layer.pattern = PatternRef("A different name", _GRASS.id)
    assert layer.pattern == _GRASS


@pytest.mark.parametrize(
    ("attr", "value", "error"),
    [
        ("pattern", "Grass", TypeError),
        ("pattern", None, TypeError),
        ("scale", "2", TypeError),
        ("scale", True, TypeError),
        ("scale", float("nan"), ValueError),
        ("scale", 10**400, ValueError),
        ("angle", 10**400, ValueError),
        ("phase", (1.0, 10**400), ValueError),
        ("scale", 0.0, ValueError),
        ("scale", -1.0, ValueError),
        ("angle", float("inf"), ValueError),
        ("angle", None, TypeError),
        ("linked", 1, TypeError),
        ("phase", 1.0, TypeError),
        ("phase", (1.0,), TypeError),
        ("phase", "ab", TypeError),
        ("phase", (1.0, float("nan")), ValueError),
    ],
)
def test_a_bad_value_is_refused_and_writes_nothing(
    attr: str, value: Any, error: type[Exception]
) -> None:
    psd = _open()
    layer = _layer(psd, "custom")
    before = _bytes(layer)
    with pytest.raises(error):
        setattr(layer, attr, value)
    assert _bytes(layer) == before
    assert psd.revision == 0


def test_a_setting_marks_the_preview_stale() -> None:
    psd = _open()
    _layer(psd, "default").scale = 2.0
    assert psd.revision == 1


def test_a_scale_changes_the_render() -> None:
    pytest.importorskip("scipy")
    psd = _open()
    layer = _layer(psd, "default")
    before = layer.composite(force=True).tobytes()
    layer.scale = 3.0
    assert layer.composite(force=True).tobytes() != before


def test_data_is_deprecated_for_pattern() -> None:
    with pytest.deprecated_call(match="PatternFill.data"):
        assert _layer(_open(), "default").data is not None


def test_pattern_ref_checks_its_fields() -> None:
    with pytest.raises(TypeError):
        PatternRef(1, "id")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        PatternRef("\ud800", "id")


def test_a_scale_is_stored_without_float_noise() -> None:
    layer = _layer(_open(), "custom")
    layer.scale = 1.1
    assert layer._data[b"Scl "].value == 110.0


def test_a_scale_that_overflows_when_stored_is_refused() -> None:
    layer = _layer(_open(), "custom")
    before = _bytes(layer)
    with pytest.raises(ValueError):
        layer.scale = 1e307
    assert _bytes(layer) == before


def test_a_layer_without_a_pattern_reference_refuses_one() -> None:
    psd = _open()
    layer = _layer(psd, "custom")
    del layer._data[b"Ptrn"]
    assert layer.pattern is None
    with pytest.raises(ValueError, match="no pattern"):
        layer.pattern = _GRASS


def test_the_pattern_list_skips_repeated_ids() -> None:
    psd = _open()
    blocks = psd.tagged_blocks
    assert blocks is not None
    records = blocks.get_data(Tag.PATTERNS1)
    records.append(copy.deepcopy(records[0]))
    assert psd.patterns == [_GRASS]


def test_a_tiny_scale_stays_positive() -> None:
    layer = _layer(_open(), "custom")
    layer.scale = 1e-12
    assert layer.scale > 0
    assert layer._data[b"Scl "].value > 0


def test_a_phase_that_fails_on_the_second_coordinate_writes_neither() -> None:
    psd = _open()
    layer = _layer(psd, "custom")
    layer._data[b"phase"][b"Vrtc"] = Integer(20)
    before = _bytes(layer)
    with pytest.raises(TypeError):
        layer.phase = (3.0, 4.5)
    assert _bytes(layer) == before
    assert psd.revision == 0


def test_an_integer_element_takes_an_integral_value_and_saves() -> None:
    psd = _open()
    layer = _layer(psd, "custom")
    data = layer._data
    data[b"phase"][b"Hrzn"] = Integer(20)
    data[b"phase"][b"Vrtc"] = Integer(20)
    layer.phase = (3.0, -4.0)
    assert _layer(_reopen(psd), "custom").phase == (3.0, -4.0)
    assert isinstance(data[b"phase"][b"Hrzn"], Integer)
