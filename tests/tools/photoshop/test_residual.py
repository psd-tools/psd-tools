from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

pytest.importorskip("scipy")

from psd_tools import PSDImage
from tools.photoshop import spec
from tools.photoshop.pair import Pair
from tools.photoshop.residual import (
    Residual,
    main,
    residual_vs_renderer,
    save_heatmap,
)

ROOT = Path(__file__).resolve().parents[3]
PSD = ROOT / "tests/psd_files/effects/outer-glow-softer-twin.psd"
SPEC = ROOT / "tools/photoshop/specs/outer-glow-softer-twin.json"


@pytest.fixture
def pair() -> Pair:
    return Pair.load(PSD, spec.load(SPEC), "obj")


def test_pair_records_its_cell(pair: Pair) -> None:
    left, top, right, bottom = pair.cell
    assert pair.on.shape[:2] == (bottom - top, right - left)


MAX_MEAN_LEVELS = 2.0  # the renderer is already close to Photoshop on this cell


def test_residual_is_small_and_covers_the_effect(pair: Pair) -> None:
    result = residual_vs_renderer(pair, PSD)
    assert result.error.shape == pair.on.shape[:2]
    assert result.effect.any()
    assert result.effect_mean_levels < MAX_MEAN_LEVELS


def test_residual_uses_the_cell_origin(pair: Pair) -> None:
    left = pair.cell[2]
    off_cell = replace(
        pair,
        on=pair.off,
        cell=(left, pair.cell[1], left + pair.on.shape[1], pair.cell[3]),
    )
    assert off_cell.cell[0] > 0
    assert residual_vs_renderer(off_cell, PSD).mean_levels < MAX_MEAN_LEVELS


def test_residual_grows_when_photoshop_pixels_differ(pair: Pair) -> None:
    base = residual_vs_renderer(pair, PSD)
    shifted = replace(pair, on=np.clip(pair.on + 20 / 255, 0, 1))
    result = residual_vs_renderer(shifted, PSDImage.open(PSD))
    assert result.mean_levels > base.mean_levels + 10


def test_residual_of_identical_pixels_is_zero() -> None:
    result = Residual(error=np.zeros((4, 4)), effect=np.zeros((4, 4), dtype=bool))
    assert result.mean_levels == result.max_levels == result.effect_mean_levels == 0


def test_cli_prints_and_writes_heatmap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    png = tmp_path / "error.png"
    assert main([str(SPEC), str(PSD), "obj", "--png", str(png)]) == 0
    assert capsys.readouterr().out.startswith("cell: mean ")
    assert Image.open(png).size == (160, 160)


def test_save_heatmap_scales_to_the_peak(tmp_path: Path) -> None:
    error = np.array([[0.0, 2.0, 4.0]])
    save_heatmap(Residual(error, np.zeros((1, 3), dtype=bool)), tmp_path / "e.png")
    assert np.asarray(Image.open(tmp_path / "e.png")).tolist() == [[0, 128, 255]]
