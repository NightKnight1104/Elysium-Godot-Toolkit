# Changelog

## Unreleased — 0.1.0 candidate

- Initial independent Godot resource-loading diagnostic probe and investigation notes.
- Added a repeatable Python runner with per-process logs, timeout handling, expected-count checks and JSON reports.
- Added 11 unit tests for summary classification and argument validation.
- Added a version-matrix CI workflow, contribution guidance and release criteria.

The initial standalone Godot runtime verification remains pending. No production queue or stable release is claimed.

### Added — Performance Monitor & Environment Tooling (Unreleased)

- Added standalone Godot 4 Performance Monitor subproject and reusable addon (`perf_monitor/addons/elysium_perf_monitor/`) with `O(1)` bounded `PackedFloat64Array` ring buffer, monotonic `Time.get_ticks_usec()` inter-frame interval timing, rolling `P50`/`P95`/`P99` percentiles, harmonic average FPS, forward-only epoch-based slow-frame counters, reference-counted per-`Viewport` GPU timing lifecycle, `start()`/`stop()`/`reset()` and pause handling, RFC 4180 CSV and JSON export, `WeakRef`-guarded `ElysiumPerfOverlay` HUD, and standalone demo scene (`perf_monitor/demo/`).
- Enforced strict four-domain telemetry separation (`schema_version = 2`) across monotonic wall-clock frame intervals (`frame_interval_metrics`), scaled `SceneTree` simulation deltas (`simulation_metrics`), `Performance` singleton engine/CPU step counters (`engine_metrics`), and hardware GPU viewport timestamps (`gpu_metrics`), keeping unavailable metrics `null` in JSON and empty cells in CSV.
- Added 162-assertion GDScript test suite (`perf_monitor/tests/test_perf_monitor.gd`), self-overhead microbenchmark (`perf_monitor/tests/benchmark_overhead.gd`), multi-engine + `Xvfb` (`gl_compatibility` & `forward_plus`) Python runner with strict renderer-fallback rejection (`tools/run_perf_monitor_tests.py`), `pytest`/`unittest` suite with `NumPy`/`Pillow` verification (`tests/perf_monitor/`), and dedicated CI workflow (`.github/workflows/perf-monitor-ci.yml`).
- Added idempotent, checksum-verified Linux environment setup script (`tools/setup_environment.sh`) and repository governance/architecture documentation (`AGENTS.md`, `NEXT_TASK.md`, `docs/ARCHITECTURE.md`, `docs/ENVIRONMENT.md`, `docs/DEVELOPMENT_LOG.md`, `docs/HANDOVER.md`).
