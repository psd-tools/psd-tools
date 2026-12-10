"""Author a PSD fixture from a spec in the local Photoshop, then verify it.

Usage::

    uv run python -m tools.photoshop.author tools/photoshop/specs/NAME.json --out DIR

``--out`` is required and should sit under ``$HOME``: saves under
``/private/tmp`` have failed. Runs on macOS (AppleScript) and Windows (COM through
PowerShell).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import runner, spec
from .verify import verify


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
        if recorded is not None and recorded != version:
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


def main(argv: list[str] | None = None) -> int:
    """Run the command line; return the process exit status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("spec", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument(
        "--app",
        help='macOS: AppleScript name, e.g. "Adobe Photoshop 2027"; '
        "Windows: path of Photoshop.exe",
    )
    args = parser.parse_args(argv)
    try:
        out_path = author(args.spec, args.out, args.app)
    except (spec.SpecError, runner.AuthoringError, json.JSONDecodeError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
