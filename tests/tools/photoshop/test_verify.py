import copy
from pathlib import Path
from typing import Any

import pytest

from psd_tools import PSDImage
from tools.photoshop import spec
from tools.photoshop.verify import verify

ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = ROOT / "tools/photoshop/specs/drop-shadow-opacity.json"
FIXTURE = ROOT / "tests/psd_files/effects/drop-shadow-opacity.psd"


@pytest.fixture
def resolved() -> dict[str, Any]:
    return spec.load(SPEC_PATH)


def test_committed_fixture_matches_its_spec(resolved: dict[str, Any]) -> None:
    assert verify(FIXTURE, resolved) == []


@pytest.mark.parametrize(
    "name",
    [
        "drop-shadow-opacity",
        "drop-shadow-knockout",
        "drop-shadow-spread",
        "drop-shadow-blend-modes",
        "drop-shadow-groups",
    ],
)
def test_every_converted_fixture_matches_its_spec(name: str) -> None:
    resolved = spec.load(ROOT / f"tools/photoshop/specs/{name}.json")
    assert verify(ROOT / f"tests/psd_files/effects/{name}.psd", resolved) == []


def test_a_wrong_pixel_alpha_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "alpha50-ko")
    case["alpha"] = 60
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("alpha50-ko: pixel alpha" in p for p in problems), problems


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda c: c.update(shape="ellipse"), "corners are as opaque"),
        (lambda c: c.update(feather=6), "bbox"),
    ],
    ids=["hard square as an ellipse", "hard square as feathered"],
)
def test_a_hard_square_is_not_accepted_as_a_soft_shape(edit: Any, message: str) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "alpha50-ko")
    edit(case)
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("alpha50-ko" in p and message in p for p in problems), problems


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda g: g.update(blend_mode="normal"), "blend mode"),
        (lambda g: g["children"].reverse(), "children"),
        (lambda g: g.update(opacity=60), "opacity"),
        (lambda g: g.update(drop_shadow=None), "effects"),
        (lambda g: g.update(rect=[0, 0, 5, 5]), "bbox"),
    ],
)
def test_a_departure_in_a_group_is_reported(edit: Any, message: str) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-groups.json")
    group = next(c for c in resolved["cases"] if c["name"] == "group-passthrough")
    edit(group)
    problems = verify(ROOT / "tests/psd_files/effects/drop-shadow-groups.psd", resolved)
    assert any("group-passthrough" in p and message in p for p in problems), problems


def test_a_layer_where_a_group_is_expected_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-groups.json")
    child = resolved["cases"][0]["children"][0]
    resolved["cases"][0].update(kind="layer", children=[], **_layer_fields(child))
    problems = verify(ROOT / "tests/psd_files/effects/drop-shadow-groups.psd", resolved)
    assert any("expected a layer, found a group" in p for p in problems), problems


def _layer_fields(child: dict[str, Any]) -> dict[str, Any]:
    return {k: child[k] for k in ("shape", "alpha", "feather", "size", "color")}


def test_a_localized_background_name_is_still_the_backdrop(tmp_path: Path) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-blend-modes.json")
    psd = PSDImage.open(ROOT / "tests/psd_files/effects/drop-shadow-blend-modes.psd")
    psd[0].name = "背景"
    path = tmp_path / "localized.psd"
    psd.save(path)
    assert verify(path, resolved) == []


def test_a_wrong_backdrop_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-blend-modes.json")
    resolved["backdrop"][5]["color"] = [1, 2, 3]
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-blend-modes.psd", resolved
    )
    assert any(p.startswith("backdrop: ") for p in problems), problems


def test_an_undersized_hard_ellipse_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "alpha50-ko")
    case["shape"] = "ellipse"
    case["rect"] = [c + d for c, d in zip(case["rect"], (-6, -6, 6, 6), strict=True)]
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("alpha50-ko: bbox" in p for p in problems), problems


def test_a_feathered_shape_must_stay_centred_on_its_rect() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "soft-fill50-ko")
    case["rect"] = [c + 5 for c in case["rect"]]
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("soft-fill50-ko: bbox" in p for p in problems), problems


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda r: r["cases"][0]["drop_shadow"].update(distance=7), "distance is 6.0"),
        (lambda r: r["cases"][0]["drop_shadow"].update(size=8.01), "size is 8.0"),
        (lambda r: r["cases"][1].update(opacity=60), "opacity is 128"),
        (lambda r: r["cases"][2].update(fill=60), "fill opacity is 128"),
        (lambda r: r["cases"][3]["drop_shadow"].update(knockout=True), "knockout"),
        (lambda r: r["cases"][4]["drop_shadow"].update(color=[0, 0, 0]), "color"),
        (lambda r: r["cases"][5]["drop_shadow"].update(mode="screen"), "mode"),
        (lambda r: r["cases"][6].update(rect=[0, 0, 1, 1]), "bbox"),
        (lambda r: r["cases"][7].update(drop_shadow=None), "effects"),
        (lambda r: r.update(canvas=[10, 10]), "canvas"),
        (lambda r: r["cases"].pop(), "layers are"),
        (lambda r: r["cases"][0].update(name="renamed"), "layers are"),
    ],
)
def test_a_departure_from_the_spec_is_reported(
    resolved: dict[str, Any], edit: Any, message: str
) -> None:
    changed = copy.deepcopy(resolved)
    edit(changed)
    problems = verify(FIXTURE, changed)
    assert any(message in p for p in problems), problems
