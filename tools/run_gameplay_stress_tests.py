#!/usr/bin/env python3
"""Run 100 and 1,000-cycle gameplay stress & leak tests across installed Godot binaries."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from gameplay_testing.python.cli import main as cli_main


def _detect_godot_binaries(explicit_bin: str) -> list[str]:
    if explicit_bin:
        return [explicit_bin]
    env_bin = os.environ.get("GODOT_BIN", "").strip()
    if env_bin:
        return [env_bin]
    found: list[str] = []
    for candidate in ("godot-4.6.3", "godot-4.7.2"):
        if shutil.which(candidate):
            found.append(candidate)
    if found:
        return found
    fallback = shutil.which("godot")
    return [fallback] if fallback else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Execute gameplay stress & leak loops (100 / 1,000 cycles)."
    )
    parser.add_argument("--godot-bin", default="")
    parser.add_argument("--iterations", type=int, default=1000)
    parser.add_argument("--category", default="all")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    bins = _detect_godot_binaries(args.godot_bin)
    if not bins:
        sys.stderr.write(
            "ERROR: No Godot binary found on PATH or via --godot-bin / GODOT_BIN.\n"
        )
        return 2

    project_dir = _REPO_ROOT / "gameplay_testing" / "godot"
    overall_rc = 0
    for idx, gbin in enumerate(bins):
        cli_args = [
            "stress",
            "--allow-project-execution",
            "--godot-bin",
            gbin,
            "--project-dir",
            str(project_dir),
            "--iterations",
            str(args.iterations),
            "--category",
            args.category,
        ]
        if args.json_out is not None and idx == len(bins) - 1:
            cli_args.extend(["--json-out", str(args.json_out)])
        rc = cli_main(cli_args)
        if rc != 0:
            overall_rc = rc
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
