import copy
from pathlib import Path
from typing import Any

import pytest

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
