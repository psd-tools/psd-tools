from pathlib import Path

import numpy as np
import pytest

from tools.photoshop import spec
from tools.photoshop.pair import Pair
from tools.photoshop.verify import verify

ROOT = Path(__file__).resolve().parents[3]
SPEC = ROOT / "tools/photoshop/specs/outer-glow-softer-twin.json"
FIXTURE = ROOT / "tests/psd_files/effects/outer-glow-softer-twin.psd"


@pytest.fixture
def pair() -> Pair:
    return Pair.load(FIXTURE, spec.load(SPEC), "obj")


def test_committed_twin_fixture_matches_its_spec() -> None:
    assert verify(FIXTURE, spec.load(SPEC)) == []


def test_the_off_cell_is_the_object_alone(pair: Pair) -> None:
    assert pair.on.shape == pair.off.shape == (160, 160, 3)
    inside = pair.matte > 0
    assert (pair.off[inside] == (1.0, 0.0, 0.0)).all()
    assert (pair.off[~inside] == 0).all()


def test_the_matte_is_the_objects_rect(pair: Pair) -> None:
    rows, columns = np.nonzero(pair.matte)
    assert (rows.min(), rows.max(), columns.min(), columns.max()) == (60, 99, 60, 99)
    assert set(np.unique(pair.matte)) == {0.0, 1.0}


def test_the_effect_only_adds_light_outside_the_object(pair: Pair) -> None:
    changed = (pair.on != pair.off).any(axis=-1)
    assert changed.any()
    assert not changed[pair.matte > 0].any()
    assert pair.effect_kind == "outer_glow"
    assert pair.color == (1.0, 1.0, 0.0)


def test_a_case_without_a_twin_is_refused() -> None:
    resolved = spec.load(SPEC)
    with pytest.raises(KeyError, match="obj-off"):
        Pair.load(FIXTURE, resolved, "obj-off")
