"""Shared pytest fixtures for the Savegame & Migration Toolkit test suite."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture
def sample_saves_dir(repo_root: Path) -> Path:
    return repo_root / "savegame_migration" / "godot" / "demo" / "sample_saves"


def find_godot_binaries() -> list[str]:
    bins: list[str] = []
    for candidate in ("godot-4.6.3", "godot-4.7.2"):
        resolved = shutil.which(candidate)
        if resolved:
            bins.append(resolved)
    return bins
