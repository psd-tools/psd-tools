"""Bridge to Photoshop: build the ExtendScript source, run it, fail on ERR."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

JSX_DIR = Path(__file__).parent / "jsx"
APPLICATIONS = Path("/Applications")
TIMEOUT_SECONDS = 600

_APP_NAME = re.compile(r"Adobe Photoshop [0-9]{4}")


class AuthoringError(RuntimeError):
    """Photoshop reported a failure, or could not be driven."""


def find_app(applications: Path = APPLICATIONS) -> str:
    """Return the AppleScript name of the newest installed Photoshop."""
    found = [
        p.name
        for p in applications.glob("Adobe Photoshop *")
        if _APP_NAME.fullmatch(p.name)
    ]
    if not found:
        raise AuthoringError(f"no 'Adobe Photoshop <year>' found in {applications}")
    return max(found)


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


def run_jsx(source: str, app: str) -> str:
    """Run ``source`` in Photoshop ``app`` and return what it evaluates to."""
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
        raise AuthoringError(
            f"Photoshop did not answer in {TIMEOUT_SECONDS}s; it may still be busy "
            "and a document it opened may need closing by hand"
        ) from e
    if done.returncode != 0:
        raise AuthoringError(f"osascript failed: {done.stderr.strip()}")
    return done.stdout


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
