#!/usr/bin/env python3
"""Run multi-character animation & morph scaling benchmarks across installed Godot binaries."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from character_animation.python.cli import main as cli_main


def _detect_godot_binaries(explicit_bin: str) -> list[str]:
    if explicit_bin:
        return [explicit_bin]
    env_bin = os.environ.get("GODOT_BIN", "").strip()
    if env_bin:
        return [env_bin]
    found = [b for b in ("godot-4.6.3", "godot-4.7.2") if shutil.which(b)]
    if found:
        return found
    fallback = shutil.which("godot")
    return [fallback] if fallback else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Execute deterministic Character & Animation scaling benchmarks."
    )
    parser.add_argument("--godot-bin", default="")
    parser.add_argument("--counts", default="1,8,32,64")
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    bins = _detect_godot_binaries(args.godot_bin)
    if not bins:
        sys.stderr.write(
            "ERROR: No Godot binary found on PATH or via --godot-bin / GODOT_BIN.\n"
        )
        return 2

    project_dir = _REPO_ROOT / "character_animation" / "godot"
    overall_rc = 0
    for idx, gbin in enumerate(bins):
        cli_args = [
            "benchmark",
            "--allow-project-execution",
            "--godot-bin",
            gbin,
            "--project-dir",
            str(project_dir),
            "--counts",
            args.counts,
            "--frames",
            str(args.frames),
        ]
        if args.json_out is not None and idx == len(bins) - 1:
            cli_args.extend(["--json-out", str(args.json_out)])
        rc = cli_main(cli_args)
        if rc != 0:
            overall_rc = rc
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
