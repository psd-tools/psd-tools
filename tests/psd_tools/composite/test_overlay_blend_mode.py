"""Gradient and Pattern Overlay on a layer with a blend mode, against Photoshop renders.

The overlay colour is flat, so only the blend can differ from Photoshop.
"""

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.constants import BlendMode

from ..utils import full_name

LAYER_MODES = ("multiply", "screen", "lineardodge", "dodge")
NAMES = [
    f"{effect}-{own}-{mode}-fill128-lop153"
    for effect in ("grad", "patt")
    for own in ("nrml", "mltp", "scrn")
    for mode in LAYER_MODES
] + [
    f"{effect}-scrn-{mode}-fill128-lop255"
    for effect in ("grad", "patt")
    for mode in LAYER_MODES
]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("name", NAMES)
def test_overlay_blends_in_its_own_mode_over_the_layer_mode(
    name: str, force: bool
) -> None:
    psd = PSDImage.open(full_name(f"overlay-blend-mode/{name}.psd"))
    layer = psd[-1]
    assert layer.blend_mode != BlendMode.NORMAL
    assert layer.has_effects()
    preview = psd.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGBA"), dtype=np.float32)
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    assert np.max(np.abs(actual - expected)) <= 1
