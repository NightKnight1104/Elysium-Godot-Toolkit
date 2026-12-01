#!/usr/bin/env python3
"""Entry-point wrapper for Savegame & Migration Toolkit benchmarks."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from savegame_migration.python.benchmark_runner import main

if __name__ == "__main__":
    raise SystemExit(main())
