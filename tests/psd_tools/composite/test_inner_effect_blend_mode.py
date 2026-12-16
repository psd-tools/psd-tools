"""Inner effects on a layer with a blend mode, against Photoshop 27.4.0 renders."""

import copy

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import BlendMode, Tag
from psd_tools.psd.descriptor import UnitFloat

from ..utils import full_name

NAMES = [
    f"{mode}-{effect}-fill{fill}-lop{opacity}-bd255"
    for mode in ("multiply", "screen", "lineardodge", "dodge")
    for effect in ("nrml", "mltp", "scrn")
    for fill, opacity in ((255, 255), (128, 153))
] + [
    f"{mode}-nrml-fill128-lop255-bd128"
    for mode in ("multiply", "screen", "lineardodge", "dodge")
]
NAMES += [
    f"{mode}-nrml-flag{flag}-fill128-ov50"
    for mode in ("lineardodge", "colorburn", "vivid", "linearburn", "dodge")
    for flag in (0, 1)
]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("name", NAMES)
def test_inner_effect_keeps_its_own_blend_mode(name: str, force: bool) -> None:
    psd = PSDImage.open(full_name(f"inner-effect-blend-mode/{name}.psd"))
    assert psd[-1].blend_mode != BlendMode.NORMAL
    assert psd[-1].has_effects()
    preview = psd.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGBA"), dtype=np.float32)
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    covered = (expected[:, :, 3] >= 128) & (actual[:, :, 3] > 0)
    assert np.max(np.abs(actual[:, :, :3] - expected[:, :, :3])[covered]) <= 2
    assert np.max(np.abs(actual[:, :, 3] - expected[:, :, 3])) <= 1


@pytest.mark.parametrize("force", [False, True])
def test_inside_stroke_band_stays_opaque_at_partial_fill(force: bool) -> None:
    psd = PSDImage.open(full_name("effects/stroke-effects.psd"))
    layer = next(
        layer for layer in psd.descendants() if layer.name == "Shape InsetFrame"
    )
    layer.blend_mode = BlendMode.MULTIPLY
    layer.fill_opacity = 128
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    assert np.asarray(rendered.convert("RGBA"))[41, 34, 3] == 255


@pytest.mark.parametrize("force", [False, True])
def test_effect_blend_mode_holds_over_a_transparent_backdrop(force: bool) -> None:
    source = PSDImage.open(
        full_name("inner-effect-blend-mode/multiply-mltp-fill255-lop255-bd255.psd")
    )
    psd = PSDImage.new("RGB", (8, 8))
    layer = PixelLayer.fromarray(
        np.full((8, 8, 4), 128, dtype=np.uint8), psd, name="gray"
    )
    layer.blend_mode = BlendMode.MULTIPLY
    block = copy.deepcopy(
        source[-1].low_level.tagged_blocks[Tag.OBJECT_BASED_EFFECTS_LAYER_INFO]
    )
    for channel in (b"Rd  ", b"Grn ", b"Bl  "):
        block.data[b"SoFi"][b"Clr "][channel] = 128.0
    block.data[b"SoFi"][b"Opct"] = UnitFloat(
        unit=block.data[b"SoFi"][b"Opct"].unit, value=100.0
    )
    layer.low_level.tagged_blocks[Tag.OBJECT_BASED_EFFECTS_LAYER_INFO] = block
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    assert np.asarray(rendered.convert("RGBA"))[4, 4, 0] == pytest.approx(64, abs=2)
