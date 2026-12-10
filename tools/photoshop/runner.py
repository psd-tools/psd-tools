"""Bridge to Photoshop: build the ExtendScript source, run it, fail on ERR."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from typing import Any

if sys.platform == "win32":
    import winreg

JSX_DIR = Path(__file__).parent / "jsx"
APPLICATIONS = Path("/Applications")
TIMEOUT_SECONDS = 600

_APP_NAME = re.compile(r"Adobe Photoshop [0-9]{4}")
_APP_PATHS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Photoshop.exe"

# Runs in the in-box Windows PowerShell, so a contributor needs no extra Python
# package. The source and the executable come through the environment: the source is
# far past the command-line length limit. Get-Process -Name matches the image name
# exactly, so "Photoshop Elements" or a crash handler does not pass for Photoshop.
_POWERSHELL = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$source = [IO.File]::ReadAllText($env:PSD_TOOLS_JSX, [Text.Encoding]::UTF8)
if (-not (Get-Process -Name Photoshop -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $env:PSD_TOOLS_PHOTOSHOP
}
$app = $null
for ($i = 0; $i -lt 90 -and -not $app; $i++) {
    try { $app = New-Object -ComObject Photoshop.Application }
    catch { Start-Sleep -Seconds 2 }
}
if (-not $app) { throw 'Photoshop did not register its COM server in 180s' }
[Console]::Out.Write($app.DoJavaScript($source))
""".strip()


_TIMEOUT_MESSAGE = (
    f"Photoshop did not answer in {TIMEOUT_SECONDS}s; it may still be busy "
    "and a document it opened may need closing by hand"
)


class AuthoringError(RuntimeError):
    """Photoshop reported a failure, or could not be driven."""


def _read_app_path() -> str | None:
    """Return the default value of the ``Photoshop.exe`` App Paths key, if any."""
    if sys.platform == "win32":
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, _APP_PATHS_KEY) as key:
                    value, _ = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            if value:
                return str(value)
    return None


def find_windows_app(read_app_path: Callable[[], str | None] = _read_app_path) -> str:
    """Return the path of ``Photoshop.exe``: the copy Windows itself would launch."""
    exe = read_app_path()
    if not exe or not Path(exe).is_file():
        raise AuthoringError("no Photoshop.exe registered under App Paths")
    return exe


def find_macos_app(applications: Path = APPLICATIONS) -> str:
    """Return the AppleScript name of the newest installed Photoshop."""
    found = [
        p.name
        for p in applications.glob("Adobe Photoshop *")
        if _APP_NAME.fullmatch(p.name)
    ]
    if not found:
        raise AuthoringError(f"no 'Adobe Photoshop <year>' found in {applications}")
    return max(found)


def find_app() -> str:
    """Return what ``run_jsx`` takes as ``app`` on this platform."""
    return find_windows_app() if sys.platform == "win32" else find_macos_app()


def build_source(resolved: dict[str, Any], out_path: Path) -> str:
    """Return the ExtendScript that builds and saves ``resolved``.

    The spec is spliced in as a literal (ExtendScript has no JSON) and handed to
    ``main`` as an argument, so nothing is assigned at the global scope.
    """
    parts = [(JSX_DIR / "core.jsx").read_text(encoding="utf-8")]
    parts += [
        p.read_text(encoding="utf-8")
        for p in sorted((JSX_DIR / "effects").glob("*.jsx"))
    ]
    parts.append((JSX_DIR / "grid.jsx").read_text(encoding="utf-8"))
    spec = json.dumps(resolved, ensure_ascii=True)
    out = json.dumps(str(out_path), ensure_ascii=True)
    return (
        "(function () {\n" + "\n".join(parts) + f"\nreturn main({spec}, {out});\n}})();"
    )


def run_powershell(source: str, exe: str) -> str:
    """Run ``source`` through Photoshop's COM server, starting ``exe`` if needed."""
    if PureWindowsPath(exe).name.lower() != "photoshop.exe":
        raise AuthoringError(f"not a Photoshop executable: {exe!r}")
    with tempfile.TemporaryDirectory(prefix="psd-tools-jsx-") as tmp:
        jsx = Path(tmp) / "source.jsx"
        jsx.write_text(source, encoding="utf-8")
        env = {**os.environ, "PSD_TOOLS_JSX": str(jsx), "PSD_TOOLS_PHOTOSHOP": exe}
        command = ["powershell.exe", "-NoProfile", "-NonInteractive"]
        command += ["-Command", _POWERSHELL]
        try:
            done = subprocess.run(
                command,
                capture_output=True,
                env=env,
                timeout=TIMEOUT_SECONDS,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as e:
            raise AuthoringError(_TIMEOUT_MESSAGE) from e
    if done.returncode != 0:
        stderr = done.stderr.decode("utf-8", errors="replace").strip()
        raise AuthoringError(f"powershell failed: {stderr}")
    return done.stdout.decode("utf-8", errors="replace")


def run_osascript(source: str, app: str) -> str:
    """Run ``source`` in the macOS application ``app`` through AppleScript."""
    if not _APP_NAME.fullmatch(app):
        raise AuthoringError(f"not a Photoshop application name: {app!r}")
    # The name must be a literal for `do javascript` to compile. The source rides
    # in argv because a file path needs HFS form and the source needs no quoting.
    command = ["osascript"]
    for line in (
        "on run argv",
        f'tell application "{app}" to do javascript (item 1 of argv)',
        "end run",
    ):
        command += ["-e", line]
    command.append(source)
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired as e:
        raise AuthoringError(_TIMEOUT_MESSAGE) from e
    if done.returncode != 0:
        raise AuthoringError(f"osascript failed: {done.stderr.strip()}")
    return done.stdout


def run_jsx(source: str, app: str) -> str:
    """Run ``source`` in Photoshop ``app`` and return what it evaluates to."""
    run_backend = run_powershell if sys.platform == "win32" else run_osascript
    return run_backend(source, app)


def check_log(log: str) -> str:
    """Return the Photoshop version in ``log``, raising on any ERR line."""
    lines = log.splitlines()
    errors = [line for line in lines if line.startswith("ERR")]
    if errors:
        raise AuthoringError("\n".join(errors))
    version = [line.split(" ", 1)[1] for line in lines if line.startswith("VERSION ")]
    saved = any(line.startswith("SAVED ") for line in lines)
    if not version or not saved:
        raise AuthoringError(f"Photoshop returned an incomplete log:\n{log}")
    return version[0]


def run(resolved: dict[str, Any], out_path: Path, app: str | None = None) -> str:
    """Author ``resolved`` into ``out_path`` and return Photoshop's version."""
    source = build_source(resolved, out_path)
    return check_log(run_jsx(source, app or find_app()))
