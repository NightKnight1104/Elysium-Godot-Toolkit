#!/usr/bin/env python3
"""Entry-point script for Savegame & Migration Toolkit automated tests."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="run_savegame_tests.py")
    p.add_argument("-k", dest="keyword", type=str, default="")
    args = p.parse_args(argv)

    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-v",
        str(_REPO_ROOT / "tests" / "savegame_migration"),
    ]
    if args.keyword:
        cmd.extend(["-k", args.keyword])
    proc = subprocess.run(cmd, cwd=str(_REPO_ROOT), check=False)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
