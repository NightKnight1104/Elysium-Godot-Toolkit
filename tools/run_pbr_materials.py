#!/usr/bin/env python3
"""CLI entrypoint for the Elysium PBR Material Toolkit."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path


def _run() -> int:
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    cli_mod = importlib.import_module("pbr_materials.python.cli")
    result: int = cli_mod.main()
    return result


if __name__ == "__main__":
    raise SystemExit(_run())
