"""``effects/pattern-overlay-rotation.psd``: pattern overlays authored in Photoshop.

Each layer is one case; the expected pixels are Photoshop's own composite.
"""

import numpy as np
import pytest

from psd_tools.api.psd_image import PSDImage
from psd_tools.composite import paint
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Bool

from ..utils import full_name

pytest.importorskip("scipy")

# Layer edge pixels are anti-aliased differently, so compare the interior.
EDGE = 2
# The resampling filter of a rotated or scaled tile is not Photoshop's exactly.
TOLERANCE = 3.0

PSD = PSDImage.open(full_name("effects/pattern-overlay-rotation.psd"))
CASES = [layer.name for layer in PSD if layer.name.startswith("overlay-")]


def _interior(image: np.ndarray, bbox: tuple[int, int, int, int]) -> np.ndarray:
    left, top, right, bottom = bbox
    return image[top + EDGE : bottom - EDGE, left + EDGE : right - EDGE].astype(float)


def _mean_error(expected: np.ndarray, actual: np.ndarray, layer) -> float:
    diff = _interior(expected, layer.bbox) - _interior(actual, layer.bbox)
    return float(np.abs(diff).mean())


@pytest.fixture(scope="module")
def renders() -> tuple[np.ndarray, np.ndarray]:
    preview = PSD.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGB"))
    actual = np.asarray(PSD.composite(force=True).convert("RGB"))
    return expected, actual


@pytest.mark.parametrize("name", CASES)
def test_overlay_matches_photoshop(name: str, renders) -> None:
    layer = next(layer for layer in PSD if layer.name == name)
    expected, actual = renders
    assert _mean_error(expected, actual, layer) < TOLERANCE


@pytest.mark.parametrize("name", CASES)
def test_layer_box_anchor_does_not_match(name: str, renders) -> None:
    """The tile starts at the reference point plus phase, not at the layer's corner."""
    layer = next(layer for layer in PSD if layer.name == name)
    expected, _ = renders
    overlay = layer.effects.pattern_overlay
    assert overlay is not None
    left, top = layer.bbox[:2]
    wrong, _ = paint.draw_pattern_fill(
        layer.bbox, PSD, overlay.low_level, (left, top, left, top)
    )
    wrong_image = np.round(np.asarray(wrong)[..., :3] * 255)
    left, top, right, bottom = layer.bbox
    reference = expected[top + EDGE : bottom - EDGE, left + EDGE : right - EDGE]
    cropped = wrong_image[EDGE:-EDGE, EDGE:-EDGE]
    assert np.abs(reference.astype(float) - cropped).mean() > TOLERANCE


def test_overlay_is_linked_by_algn_not_lnkd(renders) -> None:
    """Photoshop drops ``Lnkd`` from an overlay and follows ``Algn`` alone."""
    forged = PSDImage.open(full_name("effects/pattern-overlay-rotation.psd"))
    layer = next(layer for layer in forged if layer.name == "overlay-30-moved")
    overlay = layer.effects.pattern_overlay
    assert overlay is not None and overlay.low_level[b"Algn"]
    overlay.low_level[b"Lnkd"] = Bool(False)
    image = forged.composite(force=True)
    assert image is not None
    _, actual = renders
    assert _mean_error(np.asarray(image.convert("RGB")), actual, layer) == 0


def test_a_linked_overlay_without_a_reference_point_still_takes_its_phase() -> None:
    psd = PSDImage.open(full_name("effects/pattern-overlay-rotation.psd"))
    layer = next(layer for layer in psd if layer.name == "overlay-30-phase")
    overlay = layer.effects.pattern_overlay
    assert overlay is not None
    phase = overlay.low_level[b"phase"]
    left, top = layer.bbox[:2]
    del layer.tagged_blocks[Tag.REFERENCE_POINT]
    anchor = paint._pattern_anchor(layer, overlay.low_level, fallback=(left, top))
    assert anchor is not None
    x, y = left + float(phase[b"Hrzn"]), top + float(phase[b"Vrtc"])
    assert anchor == (x, y, x, y)
    assert paint._pattern_anchor(layer, overlay.low_level) is None
