# Changelog

## Unreleased — 0.1.0 candidate

- Initial independent Godot resource-loading diagnostic probe and investigation notes.
- Added a repeatable Python runner with per-process logs, timeout handling, expected-count checks and JSON reports.
- Added 11 unit tests for summary classification and argument validation.
- Added a version-matrix CI workflow, contribution guidance and release criteria.

The initial standalone Godot runtime verification remains pending. No production queue or stable release is claimed.

### Added — Performance Monitor & Environment Tooling (Unreleased)

- Added standalone Godot 4 Performance Monitor subproject and reusable addon (`perf_monitor/addons/elysium_perf_monitor/`) with `O(1)` bounded `PackedFloat64Array` ring buffer, rolling `P50`/`P95`/`P99` frame-time percentiles, harmonic average FPS, configurable slow-frame thresholds, `start()`/`stop()`/`reset()` lifecycle, RFC 4180 CSV and JSON export, optional `ElysiumPerfOverlay` HUD, and standalone demo scene (`perf_monitor/demo/`).
- Enforced strict telemetry separation between measured CPU frame deltas, `Performance` singleton engine statistics, and hardware GPU viewport timestamps (reporting `null` / empty cells rather than fabricated zeros when unavailable or running under headless/software renderers).
- Added 111-assertion GDScript test suite (`perf_monitor/tests/test_perf_monitor.gd`), multi-engine + `Xvfb` (`gl_compatibility` & `forward_plus`) Python runner (`tools/run_perf_monitor_tests.py`), `pytest`/`unittest` suite with `NumPy`/`Pillow` verification (`tests/perf_monitor/`), and dedicated CI workflow (`.github/workflows/perf-monitor-ci.yml`).
- Added idempotent, checksum-verified Linux environment setup script (`tools/setup_environment.sh`) and repository governance/architecture documentation (`AGENTS.md`, `NEXT_TASK.md`, `docs/ARCHITECTURE.md`, `docs/ENVIRONMENT.md`, `docs/DEVELOPMENT_LOG.md`, `docs/HANDOVER.md`).
