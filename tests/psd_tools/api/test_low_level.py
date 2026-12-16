"""``low_level`` accessors and the deprecated ``_record`` aliases."""

from collections.abc import Callable
from typing import Any

import pytest

from psd_tools import PSDImage
from psd_tools.psd import PSD
from psd_tools.psd.layer_and_mask import LayerRecord

from ..utils import full_name


@pytest.fixture
def psd() -> PSDImage:
    return PSDImage.open(full_name("layers/pixel-layer.psd"))


def test_psdimage_low_level_is_the_psd(psd: PSDImage) -> None:
    assert isinstance(psd.low_level, PSD)


def test_layer_low_level_is_the_record(psd: PSDImage) -> None:
    layer = next(iter(psd))
    assert isinstance(layer.low_level, LayerRecord)


def test_psdimage_record_warns_and_forwards(psd: PSDImage) -> None:
    with pytest.warns(DeprecationWarning, match="PSDImage.low_level"):
        assert psd._record is psd.low_level


def test_layer_record_warns_and_forwards(psd: PSDImage) -> None:
    layer = next(iter(psd))
    with pytest.warns(DeprecationWarning, match="PixelLayer.low_level"):
        assert layer._record is layer.low_level


def test_layer_record_setter_warns_and_forwards(psd: PSDImage) -> None:
    layer = next(iter(psd))
    record = layer.low_level
    with pytest.warns(DeprecationWarning):
        layer._record = record
    assert layer.low_level is record


def test_hasattr_record_warns(psd: PSDImage) -> None:
    with pytest.warns(DeprecationWarning):
        assert hasattr(psd, "_record")


def _layer(path: str, pick: Callable[[Any], Any]) -> Any:
    for layer in PSDImage.open(full_name(path)).descendants():
        found = pick(layer)
        if found is not None:
            return found
    raise AssertionError(f"no layer in {path}")


_WRAPPERS = {
    "mask": ("2layer_8ele_tblocks.psd", lambda x: x.mask),
    "vector_mask": ("300dpi.psd", lambda x: x.vector_mask),
    "stroke": ("adjustment-fillers.psd", lambda x: x.stroke),
    "origination": (
        "adjustment-fillers.psd",
        lambda x: x.origination[0] if x.origination else None,
    ),
    "effects": (
        "advanced-blending.psd",
        lambda x: x.effects if len(x.effects) else None,
    ),
    "effect": (
        "advanced-blending.psd",
        lambda x: next(iter(x.effects), None) if len(x.effects) else None,
    ),
    "smart_object": (
        "artboard-duplicate.psd",
        lambda x: x.smart_object if x.kind == "smartobject" else None,
    ),
    "font": (
        "adjustment-fillers.psd",
        lambda x: next(iter(x.typesetting.fonts), None) if x.kind == "type" else None,
    ),
    "character_style": (
        "adjustment-fillers.psd",
        lambda x: x.typesetting.default_style if x.kind == "type" else None,
    ),
    "paragraph_style": (
        "adjustment-fillers.psd",
        lambda x: x.typesetting.default_paragraph_style if x.kind == "type" else None,
    ),
}
_OLD_NAMES = {
    "mask": ["_data", "data"],
    "vector_mask": ["_data"],
    "stroke": ["_data"],
    "origination": ["_data"],
    "effects": ["_data"],
    "effect": ["descriptor"],
    "smart_object": ["_config"],
    "font": ["_data"],
    "character_style": ["_data"],
    "paragraph_style": ["_data"],
}


@pytest.mark.parametrize(
    "wrapper, old",
    [(w, o) for w, names in _OLD_NAMES.items() for o in names],
)
def test_wrapper_old_name_warns_and_forwards(wrapper: str, old: str) -> None:
    path, pick = _WRAPPERS[wrapper]
    obj = _layer(path, pick)
    low_level = obj.low_level
    assert low_level is not None
    with pytest.warns(DeprecationWarning, match=f"{type(obj).__name__}.{old}"):
        assert getattr(obj, old) is low_level
