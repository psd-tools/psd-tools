"""A pattern stroke is drawn in the pattern's own colors, from the document origin."""

import numpy as np
import pytest

from psd_tools import PSDImage

from ..utils import full_name

CELL = (0, 240, 120, 360)
MEAN_ABS_ERROR = 1.0  # resampling a 946 px tile to 20% is not bit-stable


@pytest.fixture(scope="module")
def fixture() -> PSDImage:
    pytest.importorskip("scipy")
    return PSDImage.open(full_name("effects/stroke-fills.psd"))


def _cell(psd: PSDImage, image: np.ndarray) -> np.ndarray:
    left, top, right, bottom = CELL
    return image[top:bottom, left:right, :3]


def test_a_pattern_stroke_matches_photoshop(fixture: PSDImage) -> None:
    pytest.importorskip("aggdraw")
    preview = fixture.topil(apply_icc=False)
    assert preview is not None
    reference = np.asarray(preview.convert("RGB"), float)
    drawn = np.asarray(
        fixture.composite(force=True, apply_icc=False).convert("RGB"), float
    )
    error = np.abs(_cell(fixture, drawn) - _cell(fixture, reference))
    assert error.mean() <= MEAN_ABS_ERROR
