import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tools.photoshop import runner, spec

RESOLVED = spec.resolve(
    {
        "name": "fixture",
        "cell": [100, 100],
        "columns": 1,
        "cases": [{"name": "a", "size": [20, 20], "drop_shadow": {}}],
    }
)
OK_LOG = "VERSION 28.0.1\nOK a\nSAVED /out/fixture.psd"


def test_find_app_picks_the_newest_year(tmp_path: Path) -> None:
    for name in (
        "Adobe Photoshop 2025",
        "Adobe Photoshop 2027",
        "Adobe Photoshop (Beta)",
    ):
        (tmp_path / name).mkdir()
    (tmp_path / "Adobe Bridge 2027").mkdir()
    assert runner.find_app(tmp_path) == "Adobe Photoshop 2027"


def test_find_app_without_photoshop(tmp_path: Path) -> None:
    with pytest.raises(runner.AuthoringError):
        runner.find_app(tmp_path)


def test_source_embeds_spec_and_output_without_global_assignments() -> None:
    source = runner.build_source(RESOLVED, Path("/out/fixture.psd"))
    out = json.dumps(str(Path("/out/fixture.psd")))
    assert f"return main({json.dumps(RESOLVED)}, {out});" in source
    assert source.startswith("(function () {") and source.endswith("})();")
    assert "function applyDropShadow" in source
    # Everything sits inside the wrapper, so a `var name` could not hit the global.
    assert not re.search(r"\bvar name\b", source)
    assert "closeAll" not in source


def test_source_is_ascii_for_any_spec_text() -> None:
    odd = {**RESOLVED, "name": "café  "}
    assert runner.build_source(odd, Path("/o/ .psd")).isascii()


@pytest.mark.parametrize(
    "path", sorted(runner.JSX_DIR.rglob("*.jsx")), ids=lambda p: p.name
)
def test_jsx_stays_within_extendscript_es3(path: Path) -> None:
    text = re.sub(r"//.*", "", path.read_text())
    banned = (
        r"\b(let|const)\b",
        r"=>",
        r"\.(map|forEach|filter|indexOf|trim)\(",
        r"\bJSON\b",
        r",\s*[\]\)}]",
    )
    for pattern in banned:
        assert not re.search(pattern, text), pattern


def test_run_jsx_passes_source_as_argv_to_a_literal_app_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["command"], seen["kwargs"] = command, kwargs
        return subprocess.CompletedProcess(command, 0, stdout="out\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert runner.run_jsx("SOURCE", "Adobe Photoshop 2027") == "out\n"
    command = seen["command"]
    assert command[0] == "osascript" and command[-1] == "SOURCE"
    applescript = [command[i + 1] for i, c in enumerate(command) if c == "-e"]
    assert 'tell application "Adobe Photoshop 2027" to do javascript' in applescript[1]
    assert seen["kwargs"]["timeout"] == runner.TIMEOUT_SECONDS


def test_run_jsx_rejects_an_app_name_that_could_inject_applescript() -> None:
    with pytest.raises(runner.AuthoringError, match="not a Photoshop"):
        runner.run_jsx("x", 'Adobe Photoshop 2027" to quit --')


def test_run_jsx_surfaces_osascript_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="no Photoshop")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(runner.AuthoringError, match="no Photoshop"):
        runner.run_jsx("x", "Adobe Photoshop 2027")


def test_check_log_returns_the_version() -> None:
    assert runner.check_log(OK_LOG) == "28.0.1"


@pytest.mark.parametrize(
    "log",
    [
        OK_LOG + "\nERR a: boom",
        "VERSION 28.0.1\nOK a",
        "SAVED /out/fixture.psd",
        "",
    ],
    ids=["err", "not saved", "no version", "empty"],
)
def test_check_log_fails_loudly(log: str) -> None:
    with pytest.raises(runner.AuthoringError):
        runner.check_log(log)
