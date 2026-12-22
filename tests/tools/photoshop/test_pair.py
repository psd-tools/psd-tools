from pathlib import Path
from typing import Any

import numpy as np
import pytest

from psd_tools import PSDImage
from tools.photoshop import fit as fit_module
from tools.photoshop import spec
from tools.photoshop.pair import Pair, _matte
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


class _Layer:
    def __init__(self, bbox: tuple[int, int, int, int], alpha: float | None) -> None:
        self.bbox = bbox
        width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
        self._pixels = (
            None if alpha is None else np.full((height, width, 4), alpha, dtype=float)
        )

    def numpy(self) -> np.ndarray | None:
        return self._pixels


def test_a_matte_is_clipped_to_the_cell() -> None:
    matte = _matte(_Layer((-5, 2, 4, 20), 0.5), [0, 0, 10, 10])
    assert matte.shape == (10, 10)
    assert set(np.unique(matte)) == {0.0, 0.5}
    assert np.nonzero(matte)[1].max() == 3 and np.nonzero(matte)[0].min() == 2


def test_an_empty_layer_has_an_empty_matte() -> None:
    assert not _matte(_Layer((0, 0, 4, 4), None), [0, 0, 10, 10]).any()


def test_the_cells_do_not_keep_the_canvas_alive(pair: Pair) -> None:
    assert pair.on.base is None and pair.off.base is None


def test_the_cells_are_read_without_icc_conversion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(FIXTURE)
    seen: list[bool] = []
    real = psd.topil

    def topil(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("apply_icc", True))
        return real(*args, **kwargs)

    monkeypatch.setattr(psd, "topil", topil)
    Pair.load(psd, spec.load(SPEC), "obj")
    assert seen == [False]


def test_an_effect_without_a_colour_still_loads() -> None:
    resolved = spec.load(SPEC)
    del next(c for c in resolved["cases"] if c["name"] == "obj")["outer_glow"]["color"]
    pair = Pair.load(FIXTURE, resolved, "obj")
    assert pair.color is None
    with pytest.raises(ValueError, match="no single colour"):
        fit_module.fit(pair, [])
