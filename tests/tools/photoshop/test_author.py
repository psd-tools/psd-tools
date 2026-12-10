import shutil
from pathlib import Path

import pytest

from tools.photoshop import author, runner

ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = ROOT / "tools/photoshop/specs/drop-shadow-opacity.json"
FIXTURE = ROOT / "tests/psd_files/effects/drop-shadow-opacity.psd"


def test_a_failed_run_neither_passes_on_nor_deletes_an_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = tmp_path / "drop-shadow-opacity.psd"
    shutil.copy(FIXTURE, stale)
    monkeypatch.setattr(runner, "run", lambda *args: "28.0.1")
    with pytest.raises(OSError):
        author.author(SPEC_PATH, tmp_path)
    assert stale.read_bytes() == FIXTURE.read_bytes()


def test_a_saved_file_matching_the_spec_is_returned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(resolved: dict, out_path: Path, app: str | None) -> str:
        assert out_path.suffix == ".psd"  # Photoshop appends one otherwise
        shutil.copy(FIXTURE, out_path)
        return "28.0.1"

    monkeypatch.setattr(runner, "run", fake_run)
    saved = author.author(SPEC_PATH, tmp_path)
    assert saved == (tmp_path / "drop-shadow-opacity.psd").resolve()
    assert [p.name for p in tmp_path.iterdir()] == ["drop-shadow-opacity.psd"]


def test_a_departure_in_the_saved_file_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(resolved: dict, out_path: Path, app: str | None) -> str:
        shutil.copy(FIXTURE, out_path)
        resolved["cases"][0]["drop_shadow"]["distance"] = 7
        return "28.0.1"

    monkeypatch.setattr(runner, "run", fake_run)
    with pytest.raises(runner.AuthoringError, match="distance"):
        author.author(SPEC_PATH, tmp_path)


def test_main_reports_failures_as_exit_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    assert author.main([str(bad), "--out", str(tmp_path)]) == 1
    assert author.main([str(tmp_path / "missing.json"), "--out", str(tmp_path)]) == 1
    assert capsys.readouterr().err.count("error:") == 2


def test_a_failed_authoring_run_leaves_no_staging_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(resolved: dict, out_path: Path, app: str | None) -> str:
        shutil.copy(FIXTURE, out_path)
        raise runner.AuthoringError("ERR a: boom")

    monkeypatch.setattr(runner, "run", fake_run)
    with pytest.raises(runner.AuthoringError):
        author.author(SPEC_PATH, tmp_path)
    assert list(tmp_path.iterdir()) == []
