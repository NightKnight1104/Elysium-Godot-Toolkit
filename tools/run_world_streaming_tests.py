#!/usr/bin/env python3
"""Standalone test runner for the World Streaming & LOD Toolkit (`pytest` + Godot 4.6.3/4.7.2)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="run_world_streaming_tests.py",
        description="Execute Python unit/security tests and Godot 4.6.3 & 4.7.2 integration/stress suites.",
    )
    parser.add_argument(
        "-k",
        dest="keyword",
        type=str,
        default="",
        help="Optional pytest -k filter expression.",
    )
    args = parser.parse_args(argv)

    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-v",
        str(_REPO_ROOT / "tests" / "world_streaming"),
    ]
    if args.keyword:
        cmd.extend(["-k", args.keyword])

    proc = subprocess.run(cmd, cwd=str(_REPO_ROOT), check=False)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
