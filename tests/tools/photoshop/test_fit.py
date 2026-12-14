import numpy as np
import pytest

from tools.photoshop.fit import bin_by_input, solve_factor

RED = (1.0, 0.0, 0.0)


def _twin(factor: np.ndarray, base: float) -> tuple[np.ndarray, np.ndarray]:
    off = np.full((*factor.shape, 3), base)
    on = off + factor[..., None] * (np.array(RED) - off)
    return on, off


def test_solve_factor_recovers_the_blend_factor() -> None:
    factor = np.linspace(0, 1, 11).reshape(1, 11)
    on, off = _twin(factor, 0.2)
    assert solve_factor(on, off, RED, channel=0) == pytest.approx(factor)


def test_solve_factor_skips_a_channel_that_cannot_tell() -> None:
    factor = np.full((2, 2), 0.5)
    on, off = _twin(factor, 0.0)
    assert np.isnan(solve_factor(on, off, RED, channel=1)).all()


def test_bin_by_input_reports_spread_per_level() -> None:
    inputs = np.array([0.0, 0.01, 0.5, 0.5, np.nan])
    solved = np.array([0.1, 0.1, 0.2, 0.4, 0.9])
    bins = bin_by_input(inputs, solved, step=0.1)
    assert [(b.level, b.size) for b in bins] == [(0.0, 2), (0.5, 2)]
    assert bins[0].spread == 0
    assert bins[1].median == pytest.approx(0.3)
    assert bins[1].spread == pytest.approx(0.2)


@pytest.mark.parametrize("step", [0.0, -0.1, float("nan"), float("inf")])
def test_bin_by_input_rejects_an_unusable_step(step: float) -> None:
    with pytest.raises(ValueError, match="step"):
        bin_by_input(np.array([0.0]), np.array([0.0]), step=step)
