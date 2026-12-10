"""Inner effects on a layer with a blend mode, against Photoshop 27.4.0 renders."""

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.constants import BlendMode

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
