#!/usr/bin/env python3
"""Standalone CLI entrypoint for `char-anim`."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from character_animation.python.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
