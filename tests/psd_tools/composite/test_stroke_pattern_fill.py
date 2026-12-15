"""A pattern stroke is drawn in the pattern's own colors, from the document origin."""

from types import SimpleNamespace

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.composite import paint
from psd_tools.constants import Tag
from psd_tools.psd.descriptor import Bool, Descriptor, Double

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


def _anchor(linked: bool, phase: tuple[float, float]) -> tuple | None:
    layer = SimpleNamespace(
        tagged_blocks=SimpleNamespace(
            get_data=lambda tag: [7.0, 9.0] if tag == Tag.REFERENCE_POINT else None
        )
    )
    desc = Descriptor(classID=b"FrFX")
    desc[b"Lnkd"] = Bool(linked)
    desc[b"phase"] = Descriptor(classID=b"Pnt ")
    desc[b"phase"][b"Hrzn"] = Double(phase[0])
    desc[b"phase"][b"Vrtc"] = Double(phase[1])
    return paint._pattern_anchor(layer, desc, b"Lnkd")  # type: ignore[arg-type]


def test_a_linked_effect_pattern_starts_at_the_reference_point() -> None:
    assert _anchor(True, (1.0, 2.0)) == (8.0, 11.0, 8.0, 11.0)


def test_an_unlinked_effect_pattern_starts_at_the_origin() -> None:
    assert _anchor(False, (1.0, 2.0)) == (1.0, 2.0, 1.0, 2.0)


def _render_with_reference(linked: bool, point: list[float]) -> np.ndarray:
    psd = PSDImage.open(full_name("effects/stroke-fills.psd"))
    layer = next(x for x in psd.descendants() if x.name == "pattern")
    layer.tagged_blocks[Tag.REFERENCE_POINT].data = point
    layer.effects[0].descriptor[b"Lnkd"] = Bool(linked)
    return np.asarray(psd.composite(force=True).convert("RGB"), float)


def test_a_composited_effect_pattern_honours_its_link_flag(
    fixture: PSDImage,
) -> None:
    pytest.importorskip("aggdraw")
    origin = _render_with_reference(True, [0.0, 0.0])
    moved = _render_with_reference(True, [30.0, 30.0])
    unlinked = _render_with_reference(False, [30.0, 30.0])
    assert not np.array_equal(moved, origin)
    assert np.array_equal(unlinked, origin)
