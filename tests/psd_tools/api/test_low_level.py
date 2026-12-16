"""``low_level`` accessors and the deprecated ``_record`` aliases."""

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
