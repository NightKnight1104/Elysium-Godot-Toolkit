#!/usr/bin/env python3
"""Entry-point script for Navigation & AI Performance Toolkit automated tests."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="run_navigation_ai_tests.py")
    p.add_argument("-k", dest="keyword", type=str, default="")
    args = p.parse_args(argv)

    pytest_bin = shutil.which("pytest")
    cmd = (
        [pytest_bin, "-v", str(_REPO_ROOT / "tests" / "navigation_ai")]
        if pytest_bin
        else [
            sys.executable,
            "-m",
            "pytest",
            "-v",
            str(_REPO_ROOT / "tests" / "navigation_ai"),
        ]
    )
    if args.keyword:
        cmd.extend(["-k", args.keyword])
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{_REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(_REPO_ROOT)
    )
    proc = subprocess.run(cmd, cwd=str(_REPO_ROOT), env=env, check=False)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
