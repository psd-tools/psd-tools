"""Author a PSD fixture from a spec in the local Photoshop, then verify it.

Usage::

    uv run python -m tools.photoshop.author tools/photoshop/specs/NAME.json --out DIR

``--out`` should sit under ``$HOME``: saves under ``/private/tmp`` have failed.
``--check`` resolves the spec and prints its layout without Photoshop, so a spec can
be iterated offline. ``--install SUBDIR`` copies the verified PSD into
``tests/psd_files/SUBDIR``. Authoring runs on macOS (AppleScript) and Windows (COM
through PowerShell).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from . import runner, spec
from .effects import EFFECTS
from .verify import verify

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "tests" / "psd_files"


def author(spec_path: Path, out_dir: Path, app: str | None = None) -> Path:
    """Author ``spec_path`` into ``out_dir`` and return the saved PSD."""
    resolved = spec.load(spec_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir.resolve() / f"{resolved['name']}.psd"
    staging = out_path.with_name(f".staging-{out_path.name}")
    staging.unlink(missing_ok=True)
    try:
        version = runner.run(resolved, staging, app)
        recorded = resolved["photoshop_version"]
        if recorded is not None and not spec.version_matches(recorded, version):
            print(
                f"warning: spec records Photoshop {recorded}, authored with {version}",
                file=sys.stderr,
            )
        problems = verify(staging, resolved)
        if problems:
            raise runner.AuthoringError("readback differs:\n" + "\n".join(problems))
        os.replace(staging, out_path)
    finally:
        staging.unlink(missing_ok=True)
    return out_path


def describe(resolved: dict[str, Any]) -> str:
    """Return the resolved layout as text: canvas, backdrop and one line per layer."""
    width, height = resolved["canvas"]
    fills = resolved["backdrop"]
    lines = [
        f"{resolved['name']}: canvas {width}x{height}, "
        + (f"backdrop of {len(fills)} fill(s)" if fills else "transparent"),
    ]
    for case in resolved["cases"]:
        lines.append(_describe_case(case))
        for child in case.get("children", []):
            lines.append("  " + _describe_case(child))
    return "\n".join(lines)


def _describe_case(case: dict[str, Any]) -> str:
    active = [key for key in EFFECTS if case[key] is not None]
    parts = [f"{case['name']}: {case['kind']}", f"rect {case['rect']}"]
    if case["empty"]:
        parts.append("empty")
    if case.get("twin_of"):
        parts.append(f"twin of {case['twin_of']}")
    if active:
        parts.append("effects " + ", ".join(active))
    return " ".join(parts)


def install_dir(subdir: str) -> Path:
    """Return the existing folder ``tests/psd_files/<subdir>``."""
    target = (FIXTURE_ROOT / subdir).resolve()
    if target == FIXTURE_ROOT or not target.is_relative_to(FIXTURE_ROOT):
        raise spec.SpecError(
            f"--install {subdir!r} must name a folder under tests/psd_files"
        )
    if not target.is_dir():
        raise spec.SpecError(
            f"--install {subdir!r} is not an existing folder under tests/psd_files"
        )
    return target


def install(psd: Path, target: Path) -> Path:
    """Move a copy of ``psd`` into ``target``, replacing a same-named file or link."""
    dest = target / psd.name
    staging = target / f".staging-{psd.name}"
    # Unlink first: copying onto a stale staging link would write through it.
    staging.unlink(missing_ok=True)
    try:
        shutil.copy(psd, staging)
        os.replace(staging, dest)
    finally:
        staging.unlink(missing_ok=True)
    return dest


def main(argv: list[str] | None = None) -> int:
    """Run the command line; return the process exit status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("spec", type=Path)
    parser.add_argument("--out", type=Path, help="output directory")
    parser.add_argument(
        "--check",
        action="store_true",
        help="resolve the spec and print its layout; do not run Photoshop",
    )
    parser.add_argument(
        "--install",
        metavar="SUBDIR",
        help="also copy the verified PSD into tests/psd_files/SUBDIR",
    )
    parser.add_argument(
        "--app",
        help='macOS: AppleScript name, e.g. "Adobe Photoshop 2027"; '
        "Windows: path of Photoshop.exe",
    )
    args = parser.parse_args(argv)
    if args.check and (args.out or args.install is not None):
        parser.error("--check takes neither --out nor --install")
    if not args.check and args.out is None:
        parser.error("--out is required unless --check is given")
    try:
        if args.check:
            print(describe(spec.load(args.spec)))
            return 0
        target = install_dir(args.install) if args.install is not None else None
        out_path = author(args.spec, args.out, args.app)
        if target is not None:
            out_path = install(out_path, target)
    except (spec.SpecError, runner.AuthoringError, json.JSONDecodeError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
