import numpy as np
import pytest

from psd_tools import PSDImage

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
