"""RGB8 Fill scale of the Dodge/Burn family against Photoshop 27.4.0 renders."""

import numpy as np
import pytest
from PIL import Image

from psd_tools.constants import BlendMode

from ..utils import full_name
from .test_color_dodge_fill import make_document

MODES = {
    "lineardodge": BlendMode.LINEAR_DODGE,
    "colorburn": BlendMode.COLOR_BURN,
    "vivid": BlendMode.VIVID_LIGHT,
    "linearburn": BlendMode.LINEAR_BURN,
}


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("fill", [2, 128, 204, 255])
@pytest.mark.parametrize("flag", [0, 1])
@pytest.mark.parametrize("mode", MODES)
def test_fill_scales_source_like_photoshop(
    mode: str, flag: int, fill: int, force: bool
) -> None:
    doc = make_document(fill=fill, flag=bool(flag))
    doc[-1].blend_mode = MODES[mode]
    with Image.open(
        full_name(f"fill-scaled-blend/{mode}-flag{flag}-fill{fill}-reference.png")
    ) as image:
        expected = np.asarray(image.convert("RGBA"), dtype=np.float32)
    rendered = doc.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    covered = (expected[:, :, 3] > 0) & (actual[:, :, 3] > 0)
    assert np.max(np.abs(actual[:, :, :3] - expected[:, :, :3])[covered]) <= 2
    assert np.max(np.abs(actual[:, :, 3] - expected[:, :, 3])) <= 1
