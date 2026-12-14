import re
from pathlib import Path

import pytest

from tools.photoshop import spec

ROOT = Path(__file__).resolve().parents[3]
SPECS = sorted((ROOT / "tools/photoshop/specs").glob("*.json"))
CREATOR_TOOL = re.compile(rb"CreatorTool>Adobe Photoshop ([\d.]+)")


@pytest.mark.parametrize("spec_path", SPECS, ids=lambda p: p.stem)
def test_recorded_version_is_the_one_that_saved_the_fixture(spec_path: Path) -> None:
    recorded = spec.load(spec_path)["photoshop_version"]
    saved = (ROOT / "tests/psd_files/effects" / f"{spec_path.stem}.psd").read_bytes()
    match = CREATOR_TOOL.search(saved)
    assert match, "no Photoshop creator tool in the fixture's XMP"
    creator = match.group(1).decode()
    assert recorded is not None
    assert spec.version_matches(creator, recorded)


@pytest.mark.parametrize(
    ("recorded", "actual", "expected"),
    [
        ("28.0", "28.0.1", True),
        ("28.0.1", "28.0.1", True),
        ("27.11", "27.1", False),
        ("27.1", "27.11", False),
        ("28.0.1", "28.0", False),
    ],
)
def test_version_matches_on_whole_components(
    recorded: str, actual: str, expected: bool
) -> None:
    assert spec.version_matches(recorded, actual) is expected
