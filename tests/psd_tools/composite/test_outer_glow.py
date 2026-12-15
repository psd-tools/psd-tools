"""The outer glow layer effect, drawn and composited.

The ``effects/outer-glow-*.psd`` fixtures are authored in Photoshop, one case
to a document, so the preview each carries is Photoshop's own render of the
glow. Every fixture is a red 40x40 square on black, with a yellow glow.
"""

import numpy as np
import pytest

from psd_tools.api.effects import OuterGlow
from psd_tools.api.layers import Layer
from psd_tools.api.psd_image import PSDImage
from psd_tools.composite import effects
from psd_tools.composite.reach import effect_reach, is_solid_glow
from psd_tools.psd.descriptor import Bool
from psd_tools.terminology import Key

from ..utils import full_name

pytest.importorskip("scipy")

# Squared error bounds, each above what its fixture measures: a Photoshop blur
# is not a gaussian, and the feathered Precise glow's distance field starts from
# the first stored coverage rather than from a sub-pixel edge.
FIXTURES = [
    ("softer", 1e-5),
    ("softer-spread", 3e-5),
    ("softer-range", 4e-5),
    ("fill-zero", 1e-5),
    ("layer-opacity", 1e-5),
    ("feathered", 1e-5),
    ("screen", 1e-5),
    ("precise-spread", 2e-5),
    ("precise-feathered", 1e-3),
]


def _glow_layer(psd: PSDImage) -> Layer:
    return next(layer for layer in psd.descendants() if layer.name == "obj")


def _error(psd: PSDImage) -> float:
    reference = psd.numpy()[:, :, :3]
    rendered = np.asarray(
        psd.composite(force=True, ignore_preview=True).convert("RGB"), dtype=np.float32
    )
    return float(np.mean((rendered / 255 - reference) ** 2))


@pytest.mark.parametrize(("name", "bound"), FIXTURES)
def test_an_outer_glow_matches_photoshops_preview(name: str, bound: float) -> None:
    psd = PSDImage.open(full_name("effects/outer-glow-%s.psd" % name))
    drawn = _error(psd)

    for glow in _glow_layer(psd).effects.of_type(OuterGlow, active=True):
        glow.descriptor[Key.Enabled] = Bool(False)
    undrawn = _error(psd)

    assert drawn < bound
    assert undrawn > 10 * drawn, "the fixture cannot tell a glow from none"


@pytest.mark.parametrize("fill_name", ["fill-zero", "softer"])
def test_the_layer_knocks_out_its_own_glow(fill_name: str) -> None:
    """Nothing of the glow shows inside the silhouette, at any fill opacity."""
    psd = PSDImage.open(full_name("effects/outer-glow-%s.psd" % fill_name))
    rendered = np.asarray(psd.composite(force=True, ignore_preview=True).convert("RGB"))

    green = rendered[70:90, 70:90, 1]
    assert green.max() == 0


def test_a_glow_is_symmetric_about_its_silhouette() -> None:
    shape = np.zeros((101, 101, 1), dtype=np.float32)
    shape[40:61, 40:61] = 1.0

    coverage = effects.draw_outer_glow((0, 0, 101, 101), shape, size=15, spread=0)[
        :, :, 0
    ]

    np.testing.assert_allclose(coverage, coverage[::-1, ::-1], atol=1e-6)
    np.testing.assert_allclose(coverage, coverage.T, atol=1e-6)


def test_a_narrower_range_saturates_the_glow_nearer_the_layer() -> None:
    shape = np.zeros((101, 101, 1), dtype=np.float32)
    shape[40:61, 40:61] = 1.0

    def row(range_: float) -> np.ndarray:
        coverage = effects.draw_outer_glow(
            (0, 0, 101, 101), shape, size=20, spread=0, range_=range_
        )
        return coverage[50, :40, 0]

    wide, narrow = row(100.0), row(25.0)
    assert (narrow >= wide).all()
    assert narrow.max() == 1.0 and wide.max() < 1.0
    np.testing.assert_allclose(narrow, np.minimum(wide * 4, 1.0), atol=1e-6)


def test_a_precise_glow_falls_off_linearly_with_distance() -> None:
    """Over a pixel row a glow of size 10 loses a eleventh of itself a pixel."""
    shape = np.zeros((60, 60, 1), dtype=np.float32)
    shape[20:40, 20:40] = 1.0

    coverage = effects.draw_outer_glow(
        (0, 0, 60, 60), shape, size=10, spread=0, range_=50.0, precise=True
    )

    outward = coverage[30, 19::-1, 0][:11]
    np.testing.assert_allclose(
        outward, [1 - (step + 1) / 11 for step in range(11)], atol=1e-6
    )
    assert coverage[30, 30, 0] == 1.0


def test_spread_pushes_a_precise_glow_out_before_it_falls_off() -> None:
    shape = np.zeros((80, 80, 1), dtype=np.float32)
    shape[30:50, 30:50] = 1.0

    coverage = effects.draw_outer_glow(
        (0, 0, 80, 80), shape, size=20, spread=50.0, precise=True
    )

    solid = coverage[40, :30, 0] >= 1.0
    assert solid[20:].all() and not solid[:20].any()


@pytest.mark.parametrize("parameter", ["size", "spread", "range_"])
def test_a_glow_parameter_that_is_not_finite_is_refused(parameter: str) -> None:
    shape = np.ones((8, 8, 1), dtype=np.float32)
    nan = float("nan")
    size = nan if parameter == "size" else 4.0
    spread = nan if parameter == "spread" else 0.0
    range_ = nan if parameter == "range_" else 50.0

    with pytest.raises(ValueError):
        effects.draw_outer_glow(
            (0, 0, 8, 8), shape, size=size, spread=spread, range_=range_
        )


def test_a_gradient_glow_is_not_drawn() -> None:
    psd = PSDImage.open(full_name("layer_params.psd"))
    glow = next(
        effect
        for layer in psd.descendants()
        for effect in layer.effects.of_type(OuterGlow, active=True)
    )

    assert isinstance(glow, OuterGlow)
    assert not is_solid_glow(glow)


def test_a_glow_extends_the_reach_of_its_layer() -> None:
    psd = PSDImage.open(full_name("effects/outer-glow-softer.psd"))
    layer = _glow_layer(psd)
    left, top, right, bottom = layer.bbox

    reach = effect_reach(layer)

    assert reach[0] <= left - 20 and reach[1] <= top - 20
    assert reach[2] >= right + 20 and reach[3] >= bottom + 20


def test_an_unreadable_glow_is_skipped_rather_than_raised() -> None:
    psd = PSDImage.open(full_name("effects/outer-glow-softer.psd"))
    expected = _error(psd)
    glow = next(iter(_glow_layer(psd).effects.of_type(OuterGlow, active=True)))
    glow.descriptor[Key.Blur].value = float("nan")

    assert np.isfinite(_error(psd))
    assert _error(psd) > expected
