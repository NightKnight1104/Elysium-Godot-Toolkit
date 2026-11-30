"""Elysium Godot Toolkit — Standalone Visual Regression Package."""

from __future__ import annotations

from visual_regression.python.baseline import (
    BaselineError,
    BaselineMetadata,
    create_or_update_baseline,
    load_baseline_metadata,
    validate_baseline_entry,
    verify_environment_compatibility,
)
from visual_regression.python.diff_visuals import (
    DiffArtifactPaths,
    generate_diff_artifacts,
)
from visual_regression.python.metrics import (
    ComparisonConfig,
    ComparisonMetrics,
    ComparisonThresholds,
    RectRegion,
    RegionTolerance,
    compare_image_arrays,
    compare_image_files,
)

__all__ = [
    "BaselineError",
    "BaselineMetadata",
    "ComparisonConfig",
    "ComparisonMetrics",
    "ComparisonThresholds",
    "DiffArtifactPaths",
    "RectRegion",
    "RegionTolerance",
    "compare_image_arrays",
    "compare_image_files",
    "create_or_update_baseline",
    "generate_diff_artifacts",
    "load_baseline_metadata",
    "validate_baseline_entry",
    "verify_environment_compatibility",
]
