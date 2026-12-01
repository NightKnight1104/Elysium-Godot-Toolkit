"""Elysium Godot Toolkit — Standalone Savegame & Migration Toolkit."""

from __future__ import annotations

TOOLKIT_VERSION: str = "0.1.0"
CONTAINER_FORMAT_VERSION: str = "1.0.0"
INTEGRITY_ALGORITHM: str = "sha256-canonical-v1"
REPORT_SCHEMA_VERSION: str = "1.0.0"

__all__ = [
    "CONTAINER_FORMAT_VERSION",
    "INTEGRITY_ALGORITHM",
    "REPORT_SCHEMA_VERSION",
    "TOOLKIT_VERSION",
]
