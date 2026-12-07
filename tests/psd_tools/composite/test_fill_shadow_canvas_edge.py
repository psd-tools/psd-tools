import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.composite import paint
from psd_tools.composite.composite import Compositor

from ..utils import full_name

pytest.importorskip("scipy")

# A full-canvas solid fill over an opaque cyan background, under a mask that
# is black outside a 200x150 rectangle, with a black shadow 20 px away. The
# offset puts the shadow of what lies past the canvas on the edges opposite
# it: the top 14 rows, and the left or right 14 columns.
EDGE = 14
TOP_ROWS = (slice(None, EDGE), slice(None))
STRIPS: dict[str, list[tuple[slice, slice]]] = {
    "mask-fill-canvas-edge-shadow-135": [TOP_ROWS, (slice(None), slice(None, EDGE))],
    "mask-fill-canvas-edge-shadow-45": [TOP_ROWS, (slice(None), slice(-EDGE, None))],
}
# Eight-bit rounding of the shadow's coverage.
PREVIEW_TOLERANCE = 4


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("name", STRIPS)
def test_shadow_of_a_full_canvas_fill_shades_the_opposite_edges(
    name: str, force: bool
) -> None:
    psd = PSDImage.open(full_name(f"masks/{name}.psd"))
    preview = psd.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGB"), dtype=float)
    rendered = np.asarray(
        psd.composite(force=force, ignore_preview=True).convert("RGB"), dtype=float
    )
    assert expected[3, 200].tolist() == [0, 0, 0]
    for strip in STRIPS[name]:
        np.testing.assert_allclose(
            rendered[strip], expected[strip], atol=PREVIEW_TOLERANCE, rtol=0
        )


def test_cast_shape_keeps_a_mask_the_stored_shape_repeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(full_name("masks/mask-fill-canvas-edge-shadow-135.psd"))
    layer = next(layer for layer in psd.descendants() if layer.kind == "solidcolorfill")
    box = (0, 0, psd.width, psd.height)
    compositor = Compositor(
        box,
        np.ones((psd.height, psd.width, 3), dtype=np.float32),
        np.zeros((psd.height, psd.width, 1), dtype=np.float32),
    )
    stored = np.zeros((psd.height, psd.width, 1), dtype=np.float32)
    stored[75:225, 100:300] = 1.0
    color = np.ones((1, 1, 3), dtype=np.float32)
    monkeypatch.setattr(compositor, "_read_object", lambda _: (color, stored))
    monkeypatch.setattr(compositor, "_mask_repeats_shape", lambda _: True)
    grown = (-20, -20, psd.width + 20, psd.height + 20)
    cast = compositor._get_object_shape(layer, grown, casting=True)
    assert cast[20 + 150, 20 + 200, 0] == 1.0
    assert cast[20 + 10, 20 + 150, 0] == 0.0
    assert cast[0, 0, 0] == 1.0


def test_cast_shape_of_a_stored_fallback_ends_at_its_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(full_name("masks/mask-fill-canvas-edge-shadow-135.psd"))
    layer = next(layer for layer in psd.descendants() if layer.kind == "solidcolorfill")

    def unreadable(*_: object) -> None:
        raise KeyError("fill")

    monkeypatch.setattr(paint, "create_fill", unreadable)
    compositor = Compositor(
        (0, 0, psd.width, psd.height),
        np.ones((psd.height, psd.width, 3), dtype=np.float32),
        np.zeros((psd.height, psd.width, 1), dtype=np.float32),
        force=True,
    )
    grown = (-20, -20, psd.width + 20, psd.height + 20)
    cast = compositor._get_object_shape(layer, grown, casting=True)
    assert id(layer) in compositor._stored_fallback
    assert cast[0, 0, 0] == 0.0
