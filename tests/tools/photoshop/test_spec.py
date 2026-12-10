import copy
from typing import Any

import pytest

from tools.photoshop import spec

CASE: dict[str, Any] = {"name": "a", "size": [40, 20]}


def make(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "fixture",
        "cell": [100, 80],
        "columns": 2,
        "cases": [copy.deepcopy(CASE), {**CASE, "name": "b"}, {**CASE, "name": "c"}],
    }
    return {**base, **overrides}


def test_layout_centres_cases_in_row_major_cells() -> None:
    resolved = spec.resolve(make())
    assert resolved["canvas"] == [200, 160]
    assert [c["rect"] for c in resolved["cases"]] == [
        [30, 30, 70, 50],
        [130, 30, 170, 50],
        [30, 110, 70, 130],
    ]


def test_defaults_are_filled() -> None:
    case = spec.resolve(make())["cases"][0]
    assert (case["opacity"], case["fill"], case["drop_shadow"]) == (100, 100, None)
    assert spec.resolve(make())["backdrop"] == [255, 255, 255]


def test_drop_shadow_defaults_merge_with_overrides() -> None:
    raw = make(cases=[{**CASE, "drop_shadow": {"distance": 9}}])
    shadow = spec.resolve(raw)["cases"][0]["drop_shadow"]
    assert shadow == {**spec.DROP_SHADOW_DEFAULTS, "distance": 9}


def test_resolve_does_not_mutate_its_input() -> None:
    raw = make(cases=[{**CASE, "drop_shadow": {}}])
    before = copy.deepcopy(raw)
    spec.resolve(raw)
    assert raw == before


@pytest.mark.parametrize(
    "raw",
    [
        make(typo=1),
        make(cases=[{**CASE, "colour": [0, 0, 0]}]),
        make(cases=[{**CASE, "drop_shadow": {"distence": 3}}]),
    ],
    ids=["spec", "case", "drop_shadow"],
)
def test_unknown_keys_are_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(spec.SpecError, match="unknown keys"):
        spec.resolve(raw)


@pytest.mark.parametrize(
    "raw",
    [
        make(cases=[]),
        make(columns=0),
        make(cases=[CASE, CASE]),
        make(cases=[{**CASE, "size": [0, 5]}]),
        make(cases=[{**CASE, "color": [0, 0, 256]}]),
        make(cases=[{**CASE, "opacity": 101}]),
        make(cases=[{**CASE, "opacity": True}]),
        make(cases=[{**CASE, "drop_shadow": {"mode": "bogus"}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": -1}}]),
        make(cases=[{**CASE, "drop_shadow": {"knockout": 1}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": float("inf")}}]),
        make(cases=[{**CASE, "drop_shadow": {"size": float("nan")}}]),
        make(cases=[{**CASE, "drop_shadow": {"angle": 400}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": 1e308, "size": 1e308}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": 10**1000}}]),
        make(cases=[{**CASE, "drop_shadow": {"angle": 10**1000}}]),
        make(cases=[{**CASE, "opacity": 10**1000}]),
        make(name="../escape"),
        make(name=".hidden"),
        make(photoshop_version=28),
        [],
        make(cases=[{**CASE, "name": "Background"}]),
        make(cases=[{**CASE, "drop_shadow": {"mode": ["multiply"]}}]),
        make(cases=[{**CASE, "drop_shadow": {"mode": {}}}]),
    ],
)
def test_invalid_values_are_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(spec.SpecError):
        spec.resolve(raw)


def test_canvas_size_guard() -> None:
    raw = make(cell=[spec.MAX_CANVAS_SIDE, 100], columns=2)
    with pytest.raises(spec.SpecError, match="exceeds"):
        spec.resolve(raw)


def test_cell_must_hold_layer_plus_effect_reach() -> None:
    shadow = {"distance": 10, "size": 10}
    fits = make(
        cell=[60, 60], cases=[{**CASE, "size": [20, 20], "drop_shadow": shadow}]
    )
    assert spec.resolve(fits)
    tight = make(
        cell=[59, 60], cases=[{**CASE, "size": [20, 20], "drop_shadow": shadow}]
    )
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(tight)
