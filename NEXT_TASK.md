# Next Tasks and Prioritized Backlog

Before picking up any item below, follow `AGENTS.md`: check `origin/main`, open Pull Requests, `docs/HANDOVER.md`, and post a reservation on **`Elysium Godot Toolkit – AI Teamboard`** ([#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2)).

## Priority 1 — Review & Baseline Consolidation

1. **Review and merge open Draft PRs (`#1` and Performance Monitor PR):**
   - Complete independent cross-review between Codex, Coordinator, and Maintainer.
   - After both PRs land on `main`, add a top-level `README.md` entry pointing to `perf_monitor/README.md`, `tools/setup_environment.sh`, and `docs/ARCHITECTURE.md` (deferred during parallel work to avoid conflicting with PR #1's `README.md` edits).

## Priority 2 — Deterministic Visual Comparison Utility

- **Scope:** Standalone scene capture and image-comparison module + CLI runner using the verified `Xvfb` (`gl_compatibility` / `forward_plus`) + `Pillow` + `NumPy` pipeline.
- **Deliverables:**
  - Deterministic reference scene(s) with fixed seed, fixed timestep, and explicit renderer tagging.
  - Per-channel absolute/RMSE/pixel-threshold comparison in Python (`Pillow` + `NumPy`) producing diff heatmaps and structured JSON reports without overclaiming cross-GPU bit-exactness.
  - Clear separation between same-driver regression checks (`llvmpipe` / `Lavapipe` in CI) and cross-hardware tolerance profiles.

## Priority 3 — Ownership-Aware Threaded Resource Loading Queue

- **Prerequisite:** Coordinate with Codex after PR #1 (`codex/toolkit-diagnostic-validation`) settles so ResourceLoader findings inform the design without overlap.
- **Scope:** Standalone, well-tested GDScript resource queue (`addons/elysium_resource_queue/` or dedicated subproject) with explicit request ownership, deduplication, cancellation semantics, bounded concurrency, cache-lifetime tracking, and shutdown leak verification across Godot `4.6.3-stable` and `4.7.2-stable`.

## Priority 4 — Asset Provenance & Resource/Memory Reporting Utilities

- **Scope:** CLI and GDScript inspection utilities that inventory imported resources, license/provenance manifests, texture/mesh memory footprints, and orphan/unreferenced asset checks with JSON/CSV export compatible with CI pipelines.
