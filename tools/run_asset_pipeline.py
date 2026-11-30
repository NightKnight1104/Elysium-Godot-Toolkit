#!/usr/bin/env python3
"""Entry-point script for the Elysium Godot 4 Asset Pipeline & Validation Toolkit."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from asset_pipeline.python.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
