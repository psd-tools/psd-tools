from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

pytest.importorskip("scipy")

from tools.photoshop import spec
from tools.photoshop.candidates import (
    Distance,
    Gaussian,
    Intermediate,
    expand,
)
from tools.photoshop.fit import (
    fit,
    format_curve,
    main,
    parse_candidate,
)
from tools.photoshop.pair import Pair

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def glow_pair() -> Pair:
    return Pair.load(
        ROOT / "tests/psd_files/effects/outer-glow-softer-twin.psd",
        spec.load(ROOT / "tools/photoshop/specs/outer-glow-softer-twin.json"),
        "obj",
    )


def test_fit_ranks_the_blur_the_glow_follows_first(glow_pair: Pair) -> None:
    ranked = fit(
        glow_pair,
        [
            *expand("gaussian", {"sigma": [3.0, 9.0, 15.0]}),
            Distance(),
            *expand("box", {"width": [9.0]}),
        ],
    )
    best = ranked[0]
    assert best.candidate.params == {"sigma": 9.0}
    assert best.spread < ranked[1].spread
    assert best.mean_levels < 1
    assert [b.level for b in best.bins] == sorted(b.level for b in best.bins)


def test_a_channel_the_glow_never_lights_scores_infinite(glow_pair: Pair) -> None:
    blue = fit(glow_pair, [Gaussian(9)], channel=2)[0]
    assert blue.bins == []
    assert blue.spread == float("inf")


def test_parse_candidate_reads_values_and_ranges() -> None:
    assert [c.params for c in parse_candidate("gaussian:sigma=4:5:0.5")] == [
        {"sigma": 4.0},
        {"sigma": 4.5},
        {"sigma": 5.0},
    ]
    assert [c.params for c in parse_candidate("box:width=7")] == [{"width": 7.0}]
    assert parse_candidate("distance")[0].name == "distance"


@pytest.mark.parametrize(
    "text", ["gaussian:sigma", "gaussian:sigma=1:2", "gaussian:sigma=1:2:0"]
)
def test_parse_candidate_rejects_malformed_grids(text: str) -> None:
    with pytest.raises(ValueError):
        parse_candidate(text)


def test_format_curve_lists_each_bin(glow_pair: Pair) -> None:
    best = fit(glow_pair, [Gaussian(9)])[0]
    assert len(format_curve(best).splitlines()) == len(best.bins) + 1


def test_cli_prints_the_ranking_and_writes_the_plot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    png = tmp_path / "curve.png"
    code = main(
        [
            str(ROOT / "tools/photoshop/specs/outer-glow-softer-twin.json"),
            str(ROOT / "tests/psd_files/effects/outer-glow-softer-twin.psd"),
            "obj",
            "--candidate", "gaussian:sigma=8:10:1",
            "--png", str(png),
        ]
    )  # fmt: skip
    assert code == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.startswith("gaussian {'sigma': 9.0}")
    assert Image.open(png).size == (480, 320)


@pytest.mark.parametrize("text", ["gaussian:sigma=3:1:1", "gaussian:sigma=nan"])
def test_parse_candidate_rejects_empty_or_nonfinite_grids(text: str) -> None:
    with pytest.raises(ValueError):
        parse_candidate(text)


def test_box_rejects_a_fractional_width() -> None:
    with pytest.raises(ValueError, match="whole number"):
        parse_candidate("box:width=2.5")


def test_inputs_are_scaled_to_the_range_they_span(glow_pair: Pair) -> None:
    near = Intermediate("near", Distance())
    shifted = Intermediate("shifted", lambda p: Distance()(p) + 100)
    scaled = Intermediate("scaled", lambda p: Distance()(p) * 3 + 5)
    results = fit(glow_pair, [near, shifted, scaled])
    assert len({r.spread for r in results}) == 1
    assert len({tuple(b.level for b in r.bins) for r in results}) == 1
    assert results[0].bins[0].level == 0
    assert results[0].bins[-1].level == pytest.approx(1)


def test_a_constant_input_is_a_single_bin(glow_pair: Pair) -> None:
    flat = Intermediate("flat", lambda p: np.full_like(p.matte, 7.0))
    (result,) = fit(glow_pair, [flat])
    assert [b.level for b in result.bins] == [0]


def test_a_non_normal_blend_mode_is_refused(glow_pair: Pair) -> None:
    screen = replace(glow_pair, effect={**glow_pair.effect, "mode": "screen"})
    with pytest.raises(ValueError, match="'screen'"):
        fit(screen, [Gaussian(9)])
