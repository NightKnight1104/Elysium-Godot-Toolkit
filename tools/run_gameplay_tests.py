#!/usr/bin/env python3
"""Run the complete Automated Gameplay Testing Toolkit pytest suite."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    suite_dir = repo_root / "tests" / "gameplay_testing"
    extra = list(argv if argv is not None else sys.argv[1:])

    pytest_bin = shutil.which("pytest")
    if pytest_bin:
        cmd = [pytest_bin, str(suite_dir), "-v", *extra]
    else:
        cmd = [sys.executable, "-m", "pytest", str(suite_dir), "-v", *extra]

    env = dict(os.environ)
    prev_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{repo_root}{os.pathsep}{prev_pp}" if prev_pp else str(repo_root)
    )
    proc = subprocess.run(cmd, cwd=str(repo_root), env=env, check=False)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
