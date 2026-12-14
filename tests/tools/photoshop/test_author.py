import shutil
from pathlib import Path

import pytest

from tools.photoshop import author, runner

ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = ROOT / "tools/photoshop/specs/drop-shadow-opacity.json"
FIXTURE = ROOT / "tests/psd_files/effects/drop-shadow-opacity.psd"


def link(path: Path, target: Path) -> None:
    """Make ``path`` a symlink to ``target``, or skip where links need a privilege."""
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")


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


def test_check_prints_the_layout_without_photoshop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*args: object) -> str:
        raise AssertionError("Photoshop must not run")

    monkeypatch.setattr(runner, "run", fail)
    assert author.main([str(SPEC_PATH), "--check"]) == 0
    first, *rest = capsys.readouterr().out.splitlines()
    assert first.startswith("drop-shadow-opacity: canvas ")
    assert any("drop_shadow" in line and "rect [" in line for line in rest)


def test_check_lists_empty_layers_twins_and_transparency(
    capsys: pytest.CaptureFixture[str],
) -> None:
    layout = ROOT / "tools/photoshop/specs/layout-escape-hatches.json"
    assert author.main([str(layout), "--check"]) == 0
    out = capsys.readouterr().out
    assert "transparent" in out
    assert "nothing: layer rect [0, 0, 0, 0] empty" in out
    assert (
        author.main(
            [str(ROOT / "tools/photoshop/specs/outer-glow-softer-twin.json"), "--check"]
        )
        == 0
    )
    assert "twin of" in capsys.readouterr().out


def test_check_reports_a_bad_spec_as_exit_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert author.main([str(bad), "--check"]) == 1
    assert "error:" in capsys.readouterr().err


def test_check_conflicts_with_out_and_authoring_needs_out() -> None:
    with pytest.raises(SystemExit):
        author.main([str(SPEC_PATH), "--check", "--out", "x"])
    with pytest.raises(SystemExit):
        author.main([str(SPEC_PATH)])


def test_install_names_an_existing_fixture_folder_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "psd_files"
    (root / "effects").mkdir(parents=True)
    (tmp_path / "sibling").mkdir()
    link(root / "link", tmp_path / "sibling")
    monkeypatch.setattr(author, "FIXTURE_ROOT", root.resolve())
    assert author.install_dir("effects") == (root / "effects").resolve()
    for bad in ("missing", "../sibling", "link", ".", ""):
        with pytest.raises(author.spec.SpecError, match="--install"):
            author.install_dir(bad)


def test_a_bad_install_folder_fails_before_photoshop_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(*args: object) -> str:
        raise AssertionError("Photoshop must not run")

    monkeypatch.setattr(runner, "run", fail)
    argv = [str(SPEC_PATH), "--out", str(tmp_path), "--install", "missing"]
    assert author.main(argv) == 1
    assert "--install 'missing'" in capsys.readouterr().err


def test_install_replaces_a_file_and_never_writes_through_a_link(
    tmp_path: Path,
) -> None:
    target = tmp_path / "effects"
    target.mkdir()
    outside = tmp_path / "outside.psd"
    outside.write_bytes(b"keep")
    link(target / FIXTURE.name, outside)
    dest = author.install(FIXTURE, target)
    assert dest == target / FIXTURE.name
    assert not dest.is_symlink()
    assert dest.read_bytes() == FIXTURE.read_bytes()
    assert outside.read_bytes() == b"keep"
    assert [p.name for p in target.iterdir()] == [FIXTURE.name]


def test_main_installs_the_authored_psd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "psd_files"
    (root / "effects").mkdir(parents=True)
    (root / "effects" / FIXTURE.name).write_bytes(b"stale")
    monkeypatch.setattr(author, "FIXTURE_ROOT", root.resolve())
    monkeypatch.setattr(
        runner,
        "run",
        lambda resolved, out_path, app: shutil.copy(FIXTURE, out_path) and "28.0.1",
    )
    argv = [str(SPEC_PATH), "--out", str(tmp_path / "out"), "--install", "effects"]
    assert author.main(argv) == 0
    assert (root / "effects" / FIXTURE.name).read_bytes() == FIXTURE.read_bytes()


def test_check_rejects_an_empty_install_value() -> None:
    with pytest.raises(SystemExit):
        author.main([str(SPEC_PATH), "--check", "--install", ""])


def test_install_does_not_write_through_a_stale_staging_link(tmp_path: Path) -> None:
    target = tmp_path / "effects"
    target.mkdir()
    outside = tmp_path / "outside.psd"
    outside.write_bytes(b"keep")
    link(target / f".staging-{FIXTURE.name}", outside)
    author.install(FIXTURE, target)
    assert outside.read_bytes() == b"keep"
    assert (target / FIXTURE.name).read_bytes() == FIXTURE.read_bytes()
