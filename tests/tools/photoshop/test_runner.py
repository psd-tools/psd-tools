import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools.photoshop import runner, spec
from tools.photoshop.effects import EFFECTS

RESOLVED = spec.resolve(
    {
        "name": "fixture",
        "cell": [100, 100],
        "columns": 1,
        "cases": [{"name": "a", "size": [20, 20], "drop_shadow": {}}],
    }
)
OK_LOG = "VERSION 28.0.1\nOK a\nSAVED /out/fixture.psd"


def test_find_macos_app_picks_the_newest_year(tmp_path: Path) -> None:
    for name in (
        "Adobe Photoshop 2025",
        "Adobe Photoshop 2027",
        "Adobe Photoshop (Beta)",
    ):
        (tmp_path / name).mkdir()
    (tmp_path / "Adobe Bridge 2027").mkdir()
    assert runner.find_macos_app(tmp_path) == "Adobe Photoshop 2027"


def test_find_macos_app_without_photoshop(tmp_path: Path) -> None:
    with pytest.raises(runner.AuthoringError):
        runner.find_macos_app(tmp_path)


def test_find_windows_app_returns_the_registered_executable(tmp_path: Path) -> None:
    exe = tmp_path / "Photoshop.exe"
    exe.touch()
    assert runner.find_windows_app(lambda: str(exe)) == str(exe)


@pytest.mark.parametrize("registered", [None, "", "{tmp}/gone/Photoshop.exe"])
def test_find_windows_app_without_photoshop(
    tmp_path: Path, registered: str | None
) -> None:
    value = registered and registered.format(tmp=tmp_path)
    with pytest.raises(runner.AuthoringError, match="App Paths"):
        runner.find_windows_app(lambda: value)


def test_source_embeds_spec_and_output_without_global_assignments() -> None:
    source = runner.build_source(RESOLVED, Path("/out/fixture.psd"))
    out = json.dumps(str(Path("/out/fixture.psd")))
    assert f"return main({json.dumps(RESOLVED)}, {out});" in source
    assert source.startswith("(function () {") and source.endswith("})();")
    assert "APPLY.drop_shadow" in source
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


def _var_names(text: str, start: int) -> list[str]:
    """Return every name in the ``var`` declaration list that begins at ``start``."""
    names: list[str] = []
    nesting = 0
    segment = start
    for i in range(start, len(text) + 1):
        char = text[i] if i < len(text) else ";"
        if char in "([{":
            nesting += 1
        elif char in ")]}" and nesting:
            nesting -= 1
        elif nesting == 0 and char in ",;)]}":
            if m := re.match(r"\s*(\w+)", text[segment:i]):
                names.append(m.group(1))
            if char != ",":
                break
            segment = i + 1
    return names


def _jsx_scopes(text: str) -> tuple[list[str], list[str]]:
    """Return the names declared at the top level, and those declared below it.

    A name is a function, a ``var`` or a parameter, whichever scope holds it.
    """
    text = re.sub(
        r"""/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""",
        " ",
        text,
        flags=re.DOTALL,
    )
    top: list[str] = []
    inner: list[str] = []
    depth = 0
    for token in re.finditer(r"[{}]|\bfunction\s*(\w*)\s*\(([^)]*)\)|\bvar\b", text):
        if token.group(0) == "{":
            depth += 1
        elif token.group(0) == "}":
            depth -= 1
        elif token.group(0).startswith("var"):
            (top if depth == 0 else inner).extend(_var_names(text, token.end()))
        else:
            if token.group(1):
                (top if depth == 0 else inner).append(token.group(1))
            inner += [a.strip() for a in token.group(2).split(",") if a.strip()]
    return top, inner


def test_no_jsx_helper_is_shadowed_or_redefined() -> None:
    top: list[str] = []
    inner: list[str] = []
    for path in sorted(runner.JSX_DIR.rglob("*.jsx")):
        file_top, file_inner = _jsx_scopes(path.read_text())
        top += file_top
        inner += file_inner
    assert len(set(top)) == len(top), "a helper is defined twice"
    assert not set(top) & set(inner), set(top) & set(inner)


def test_the_shadowing_lint_sees_a_parameter_and_a_local_named_like_a_helper() -> None:
    top, inner = _jsx_scopes("function px(v) { var s = 1; }\nfunction f(px, c) { }")
    assert top == ["px", "f"]
    assert inner == ["v", "s", "px", "c"]


def test_the_shadowing_lint_ignores_comments_and_strings_of_either_quote() -> None:
    top, inner = _jsx_scopes(
        "/* function a(x) { */ function f() { var s = 'function g(y) {'; }\n"
        's = "it\'s // not a comment"; // function h(z) {\n'
        "function k() { }"
    )
    assert top == ["f", "k"]
    assert inner == ["s"]


def test_the_shadowing_lint_sees_every_declarator_in_a_var_list() -> None:
    top, inner = _jsx_scopes(
        "function f() { var a = g(1, 2), s = [1, 2], t; for (var i = 0, n = 1; i < n; i++) {} }"
    )
    assert top == ["f"]
    assert inner == ["a", "s", "t", "i", "n"]


def test_run_osascript_passes_source_as_argv_to_a_literal_app_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["command"], seen["kwargs"] = command, kwargs
        return subprocess.CompletedProcess(command, 0, stdout="out\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert runner.run_osascript("SOURCE", "Adobe Photoshop 2027") == "out\n"
    command = seen["command"]
    assert command[0] == "osascript" and command[-1] == "SOURCE"
    applescript = [command[i + 1] for i, c in enumerate(command) if c == "-e"]
    assert 'tell application "Adobe Photoshop 2027" to do javascript' in applescript[1]
    assert seen["kwargs"]["timeout"] == runner.TIMEOUT_SECONDS


def test_run_osascript_rejects_an_app_name_that_could_inject_applescript() -> None:
    with pytest.raises(runner.AuthoringError, match="not a Photoshop"):
        runner.run_osascript("x", 'Adobe Photoshop 2027" to quit --')


def test_run_osascript_surfaces_osascript_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="no Photoshop")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(runner.AuthoringError, match="no Photoshop"):
        runner.run_osascript("x", "Adobe Photoshop 2027")


def test_run_jsx_picks_the_backend_by_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "run_powershell", lambda source, app: "win")
    monkeypatch.setattr(runner, "run_osascript", lambda source, app: "mac")
    monkeypatch.setattr(sys, "platform", "win32")
    assert runner.run_jsx("x", "app") == "win"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert runner.run_jsx("x", "app") == "mac"


def test_run_powershell_hands_over_the_source_by_file_and_decodes_utf8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(
        command: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        env = kwargs["env"]
        seen["command"], seen["kwargs"] = command, kwargs
        seen["source"] = Path(env["PSD_TOOLS_JSX"]).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "SAVED 背景".encode(), b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    source = "x" * 200_000  # far past the command-line length limit
    exe = r"C:\Program Files\Adobe\Adobe Photoshop 2027\Photoshop.exe"
    assert runner.run_powershell(source, exe) == "SAVED 背景"
    command, kwargs = seen["command"], seen["kwargs"]
    assert command[0] == "powershell.exe" and source not in command
    assert seen["source"] == source
    assert kwargs["env"]["PSD_TOOLS_PHOTOSHOP"] == exe
    assert kwargs["timeout"] == runner.TIMEOUT_SECONDS
    assert not Path(kwargs["env"]["PSD_TOOLS_JSX"]).exists()  # cleaned up


def test_run_powershell_rejects_a_program_that_is_not_photoshop() -> None:
    with pytest.raises(runner.AuthoringError, match="not a Photoshop"):
        runner.run_powershell("x", r"C:\Windows\System32\cmd.exe")


def test_run_powershell_surfaces_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(
        command: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(command, 1, b"", b"no COM server")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(runner.AuthoringError, match="no COM server"):
        runner.run_powershell("x", "Photoshop.exe")


def test_run_powershell_reports_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(
        command: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(command, runner.TIMEOUT_SECONDS)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(runner.AuthoringError, match="did not answer"):
        runner.run_powershell("x", "Photoshop.exe")


def test_powershell_matches_the_process_by_exact_image_name() -> None:
    script = runner.POWERSHELL_SCRIPT.read_text(encoding="utf-8")
    assert "Get-Process -Name Photoshop " in script
    assert "*" not in script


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


def test_every_effect_registers_its_drawing_function() -> None:
    source = runner.build_source({"name": "x"}, Path("out.psd"))
    assert all(f"APPLY.{key} = " in source for key in EFFECTS)
