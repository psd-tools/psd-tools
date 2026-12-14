from pathlib import Path

import pytest

pytest.importorskip("scipy")

from tools.photoshop import spec
from tools.photoshop.candidates import (
    Box,
    Distance,
    Gaussian,
    Intermediate,
    expand,
)
from tools.photoshop.pair import Pair

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def pair() -> Pair:
    return Pair.load(
        ROOT / "tests/psd_files/effects/outer-glow-softer-twin.psd",
        spec.load(ROOT / "tools/photoshop/specs/outer-glow-softer-twin.json"),
        "obj",
    )


def test_distance_is_zero_on_the_matte_and_grows_outside(pair: Pair) -> None:
    distance = Distance()(pair)
    assert (distance[pair.matte > 0] == 0).all()
    assert distance[80, 100] == 1  # the first column right of the 60..99 object
    assert distance[80, 109] == 10


def test_gaussian_preserves_the_matte_centre_and_decays(pair: Pair) -> None:
    blurred = Gaussian(4)(pair)
    assert blurred[80, 80] == pytest.approx(1.0, abs=1e-6)
    assert blurred[80, 100] < 0.5 < blurred[80, 99]
    assert blurred[80, 100] > blurred[80, 106] > blurred[80, 130] >= 0


def test_box_averages_a_window(pair: Pair) -> None:
    assert Box(3)(pair)[80, 100] == pytest.approx(1 / 3)
    assert Box(0.2)(pair).shape == pair.matte.shape


def test_intermediate_wraps_a_function(pair: Pair) -> None:
    candidate = Intermediate("twice", lambda p: p.matte * 2)
    assert candidate.name == "twice"
    assert candidate(pair).max() == 2


def test_expand_takes_the_product_of_the_grid() -> None:
    grid = expand("gaussian", {"sigma": [1.0, 2.0, 3.0]})
    assert [c.params for c in grid] == [{"sigma": 1.0}, {"sigma": 2.0}, {"sigma": 3.0}]
    assert len(expand("distance", {})) == 1


def test_expand_rejects_an_unknown_candidate_or_parameter() -> None:
    with pytest.raises(ValueError, match="unknown candidate 'blur'"):
        expand("blur", {})
    with pytest.raises(ValueError, match="bad parameters for 'box'"):
        expand("box", {"sigma": [1.0]})
