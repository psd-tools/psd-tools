import io
import logging

import numpy as np
import pytest
from PIL import Image

from psd_tools.api.psd_image import PSDImage
from psd_tools.constants import ChannelID
from psd_tools.psd.layer_and_mask import MaskData

from ..utils import full_name

logger = logging.getLogger(__name__)


@pytest.fixture
def layer_mask_data() -> PSDImage:
    return PSDImage.open(full_name("layer_mask_data.psd"))


@pytest.mark.parametrize("real", [True, False])
def test_layer_mask(layer_mask_data: PSDImage, real: bool) -> None:
    mask = layer_mask_data[4].mask
    assert mask is not None
    assert mask.real_flags is not None
    mask.real_flags.parameters_applied = real
    mask.background_color
    mask.bbox
    mask.size
    mask.disabled
    mask.flags
    mask.parameters
    mask.real_flags
    repr(mask)
    assert mask.topil()


def test_mask_topil_layer_sized_background_color() -> None:
    """Regression test for issue #389: layer_sized=True must apply background_color."""
    psdimage = PSDImage.new(mode="RGB", size=(100, 100))
    layer = psdimage.create_pixel_layer(Image.new("RGB", (100, 100)))
    # Create a 40x30 black mask patch
    layer.create_mask(Image.new("L", (40, 30), 0))

    # Simulate inverted mask: bbox at (10, 20)–(50, 50), background=255
    mask_data = layer.low_level.mask_data
    assert isinstance(mask_data, MaskData)
    mask_data.top = 20
    mask_data.left = 10
    mask_data.bottom = 50
    mask_data.right = 50
    mask_data.background_color = 255

    mask = layer.mask
    assert mask is not None

    # Raw topil() still returns bbox-sized image (backward compat)
    raw = mask.topil(layer_sized=False)
    assert raw is not None
    assert raw.size == (40, 30)

    # layer_sized=True returns full layer image with background fill
    img = mask.topil(layer_sized=True)
    assert img is not None
    assert img.size == layer.size  # (100, 100)
    assert img.getpixel((0, 0)) == 255  # outside bbox → background_color
    assert img.getpixel((99, 99)) == 255  # outside bbox → background_color
    assert img.getpixel((10, 20)) == 0  # top-left of pasted mask data


def test_mask_disabled_setter() -> None:
    psdimage = PSDImage.new(mode="RGB", size=(30, 30))
    layer = psdimage.create_pixel_layer(Image.new("RGB", (30, 30)))
    layer.create_mask(Image.new("L", (30, 30), 200))

    mask = layer.mask
    assert mask is not None
    assert not mask.disabled

    mask.disabled = True
    assert mask.disabled

    mask.disabled = False
    assert not mask.disabled


def test_mask_parameters_without_real_channel() -> None:
    """A 36-byte mask block with no REAL_USER_LAYER_MASK channel (#693)."""
    psdimage = PSDImage.open(full_name("mask-parameters-no-real-channel.psd"))
    layer = next(layer for layer in psdimage if layer.name == "heart")
    mask = layer.mask
    assert mask is not None
    assert mask.real_flags is None
    parameters = mask.parameters
    assert parameters is not None
    assert parameters.user_mask_density is None
    assert parameters.user_mask_feather == 3.0
    assert parameters.vector_mask_density == 191
    assert parameters.vector_mask_feather == 6.0


@pytest.mark.parametrize("from_array", [False, True])
def test_update_mask_drops_real_mask(
    layer_mask_data: PSDImage, from_array: bool
) -> None:
    layer = layer_mask_data[4]
    mask = layer.mask
    assert mask is not None and mask.real_flags is not None
    mask.real_flags.parameters_applied = True
    assert mask.has_real()
    assert mask.bbox != (
        mask.low_level.left,
        mask.low_level.top,
        mask.low_level.right,
        mask.low_level.bottom,
    )

    if from_array:
        updated = layer.update_mask_from_array(
            np.full((7, 9), 0.5, dtype=np.float32), top=3, left=4
        )
    else:
        updated = layer.update_mask(Image.new("L", (9, 7), 128), top=3, left=4)

    assert updated.bbox == (4, 3, 13, 10)
    assert not updated.has_real()
    assert ChannelID.REAL_USER_LAYER_MASK not in [
        c.id for c in layer.low_level.channel_info
    ]
    assert len(layer._channels) == len(layer.low_level.channel_info)
    topil = updated.topil()
    assert topil is not None and topil.size == (9, 7)
    assert set(topil.tobytes()) == {128}


def test_remove_mask_drops_real_mask(layer_mask_data: PSDImage) -> None:
    layer = layer_mask_data[4]
    assert ChannelID.REAL_USER_LAYER_MASK in [
        c.id for c in layer.low_level.channel_info
    ]
    has_vector_mask = layer.has_vector_mask()

    layer.remove_mask()

    ids = [c.id for c in layer.low_level.channel_info]
    assert ChannelID.USER_LAYER_MASK not in ids
    assert ChannelID.REAL_USER_LAYER_MASK not in ids
    assert len(layer._channels) == len(layer.low_level.channel_info)
    assert layer.has_vector_mask() == has_vector_mask

    stream = io.BytesIO()
    layer_mask_data.save(stream)
    stream.seek(0)
    reopened = PSDImage.open(stream)[4]
    assert not reopened.has_mask()
    assert ChannelID.REAL_USER_LAYER_MASK not in [
        c.id for c in reopened.low_level.channel_info
    ]
