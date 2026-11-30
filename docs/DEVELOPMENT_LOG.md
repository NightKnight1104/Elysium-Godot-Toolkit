# Development Log

Chronological engineering log for `NightKnight1104/Elysium-Godot-Toolkit`. Every entry records the checked baseline SHA, coordination status, technical decisions, executed tests (including failed intermediate runs and fixes), and resulting artifacts.

---

## 2026-11-29 — Environment Setup, Governance Docs & Godot Performance Monitor (Antigravity)

### 1. Baseline & Coordination Check

- **Checked `origin/main` HEAD:** `87a9c2e29c9fa30372de15a4d5f4532e4a15bf68` (*"Add repeatable diagnostic runner, tests, CI and contribution guidelines"*)
- **Checked Baseline CI:** Run [`46259289890`](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/actions/runs/46259289890) passed on `main` across `4.6.3-stable` and `4.7.2-stable`.
- **Checked Concurrent Work:** Open Draft PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) (`codex/toolkit-diagnostic-validation` @ `1698c9f734e210005e01226a5afea8c56d97cd07`, CI run [`46279407482`](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/actions/runs/46279407482)) modifies `README.md`, `ROADMAP.md` (lines 9–11), `docs/TEST_STATUS.md`, `docs/resource-loader-investigation.md`, `tools/run_probe.py`, and `tests/test_run_probe.py`.
- **Coordination Actions:**
  - Created central coordination issue [#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2) (`Elysium Godot Toolkit – AI Teamboard`).
  - Reserved work package in issue [#3](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/3) and logged reservation on Teamboard [#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2#issuecomment-7261652486).
  - Created branch `antigravity/toolkit-performance-monitor` from `main` (`87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`) and isolated all new code/tests under `perf_monitor/`, `tools/run_perf_monitor_tests.py`, `tools/setup_environment.sh`, and `tests/perf_monitor/` to guarantee zero merge conflicts with PR #1.

### 2. Technical Decisions

1. **Isolated Multi-Engine Prefix (`/opt/elysium-toolkit`) without Dotfile Mutation:**
   - Installed official `Godot_v4.6.3-stable_linux.x86_64` and `Godot_v4.7.2-stable_linux.x86_64` (verified against both pinned SHA-512 hashes and upstream `SHA512-SUMS.txt`) as explicit `godot-4.6.3` and `godot-4.7.2` commands in `/usr/local/bin`.
   - Installed pinned Python QA/imaging packages (`pytest==9.2.0`, `ruff==0.17.6`, `mypy==2.4.1`, `gdtoolkit==4.5.0`, `yamllint==1.38.0`, `pillow==13.0.0`, `numpy==2.5.5`) inside `/opt/elysium-toolkit/venv` with an `/usr/local/bin/elysium-python` wrapper script so global user configs (`~/.bashrc`) remain untouched.
2. **Standalone `perf_monitor/` Godot Project + Reusable `addons/elysium_perf_monitor/`:**
   - Mirrors the `repro/` isolation pattern: `perf_monitor/project.godot` runs directly in the Godot editor or CLI without symlinks on Linux, macOS, and Windows, while `perf_monitor/addons/elysium_perf_monitor/` can be copied verbatim into `res://addons/elysium_perf_monitor/` of any external Godot 4 project.
3. **Zero Per-Frame Heap Allocation & Three-Domain Telemetry:**
   - `ElysiumPerfRingBuffer` stores frame deltas in a pre-allocated `PackedFloat64Array` and reuses a pre-allocated `_scratch` buffer for on-demand R-7 linear-interpolation percentiles (`P50`, `P95`, `P99`).
   - `ElysiumPerfMonitor` strictly separates `cpu_frame_metrics` (`measured_cpu_wall_delta`), `engine_metrics` (`godot_performance_singleton`), and `gpu_metrics` (`rendering_server_viewport_gpu_timestamp`), keeping unavailable counters `null` in JSON and empty (`""`) in CSV.
   - Probed Godot `4.6.3` and `4.7.2` empirically first: confirmed that under `--headless`, `DisplayServer.get_name()` is `"headless"` and `RenderingServer.get_video_adapter_name()` is `""` even though `get_current_rendering_method()` still reports `"gl_compatibility"`, and under `Xvfb` `forward_plus` on Lavapipe `RenderingServer.get_video_adapter_type()` is `4` (`DEVICE_TYPE_CPU`). Used both signals to classify dummy and software renderers accurately.

### 3. Issues Encountered and Fixed During Verification

1. **`setup_environment.sh` initial verification run (3 failures fixed):**
   - *Symptom 1:* Symlinking `/usr/local/bin/elysium-python -> /opt/elysium-toolkit/venv/bin/python` caused `ModuleNotFoundError: No module named 'numpy'` because CPython resolves `pyvenv.cfg` relative to `argv[0]` (`/usr/local/`) before dereferencing symlinks. *Fix:* Installed `/usr/local/bin/elysium-python` as a 2-line `exec` wrapper invoking `/opt/elysium-toolkit/venv/bin/python "$@"`.
   - *Symptom 2:* Piping `unzip -v` and `markdownlint-cli2 --version` through `| head -n 1` under `set -o pipefail` triggered intermittent `SIGPIPE` / `EPIPE` non-zero exits. *Fix:* Captured command output directly in `check_cmd` and extracted the first line via Bash parameter expansion `${out%%$'\n'*}`.
   - *Symptom 3:* `run_fs` checked `-w "$1"` on a symlink (which tests target writability rather than `/usr/local/bin` directory writability) and `shellcheck` flagged `SC2155` on `readonly SCRIPT_NAME="$(basename "$0")"`. *Fix:* Checked parent directory writability in `run_fs` and separated declaration/assignment for `SCRIPT_NAME`. Subsequent consecutive runs of `bash tools/setup_environment.sh` and `shellcheck` passed with exit code `0`.
2. **GDScript constant & linter checks (2 fixes):**
   - *Symptom 1:* `gdlint` flagged `max-public-methods` (21 > 20) in `perf_monitor.gd` and `@onready var` ordering in `perf_monitor_demo.gd`. *Fix:* Consolidated duplicate getter methods onto typed `@export` properties and ordered `@onready var` declarations after regular `var` members.
   - *Symptom 2:* First Godot `4.6.3` / `4.7.2` run failed to parse `const CSV_COLUMNS: PackedStringArray = PackedStringArray([...])` in `perf_exporter.gd` (*"Assigned value for constant 'CSV_COLUMNS' isn't a constant expression"*). *Fix:* Replaced the `PackedStringArray(...)` constructor call with a constant array literal `[...]`.
3. **Python `pytest` collection & `PATH` precedence:**
   - *Symptom:* Bare `pytest` resolved to preinstalled `/opt/pipx/bin/pytest` without `.` on `sys.path`. *Fix:* Added `pyproject.toml` (`pythonpath = ["."]`, `ruff`, and `mypy` settings) and standardized on `elysium-python -m pytest -v`.
4. **Relative `--output` path resolution in `tools/run_perf_monitor_tests.py` (caught by GitHub Actions run `46306258174`):**
   - *Symptom:* Passing `--output evidence/perf-monitor` (relative path) forwarded relative `--export-json` / `--export-csv` paths to Godot, which resolves relative paths against `--path <temp_project_dir>` rather than the caller's working directory. *Fix:* Resolved `output_dir = args.output.resolve()` up front and added a dedicated `test_relative_output_path_resolves_cleanly` regression test.

### 4. Executed Verification Matrix

- `bash tools/setup_environment.sh` (executed twice consecutively): exit `0`, idempotent second pass completed in ~4 s with zero re-downloads.
- `shellcheck tools/setup_environment.sh`: exit `0` (0 warnings).
- `gdformat --check` & `gdlint` on all 7 `.gd` files under `perf_monitor/`: exit `0` (0 problems).
- `godot-4.6.3` & `godot-4.7.2` `test_perf_monitor.gd` across **headless**, **Xvfb `gl_compatibility`** (Mesa `llvmpipe`), and **Xvfb `forward_plus`** (Mesa `Lavapipe`): **111/111 assertions passed** in all 6 engine/renderer combinations, exit `0`, zero `ObjectDB` leak warnings.
- `godot-4.6.3` & `godot-4.7.2` `perf_monitor_demo.tscn` across headless + Xvfb `gl_compatibility` + Xvfb `forward_plus`: exit `0`, JSON + CSV + 4 PNG screenshots exported and verified via `Pillow` + `NumPy`.
- `elysium-python -m ruff check`, `ruff format --check`, `mypy`: exit `0` (0 issues).
- `elysium-python -m pytest -v`: **18 passed, 2 subtests passed** (covering both existing `test_run_probe.py` and `tests/perf_monitor/test_perf_monitor_suite.py`).

---

## 2026-11-29 — Draft PR #4 Revision Round 1 (Independent QA Review Fixes & Overhead Benchmarks)

### 1. Pre-Flight & Independent Review Findings Checked

- **Checked `origin/main` HEAD:** `87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`
- **Checked Open PRs:** Draft PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) (`codex/toolkit-diagnostic-validation`), Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) (`antigravity/toolkit-performance-monitor` @ `a14a825e6043f6c20ce4811cda2d2e22be2b17a1`), and Draft PR [#5](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/5) (`codex/toolkit-upstream-history`, touching only `docs/resource-loader-upstream-history.md`).
- **Teamboard Coordination:** Logged Revision Round 1 start on AI Teamboard [#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2#issuecomment-7262241335).

### 2. Root-Cause Verification & Implemented Fixes (P1–P3)

1. **P1 — Monotonic Inter-Frame Timing & Four-Domain Telemetry Separation (`perf_monitor.gd`, `perf_exporter.gd`):**
   - *Empirical finding:* Probing Godot `4.6.3` and `4.7.2` without `--fixed-fps`, with `Engine.time_scale = 0.25`, `OS.delay_usec(10000)` stalls, and `SceneTree.paused = true` confirmed that `_process(delta)` scales by `Engine.time_scale` (`~2.58 ms` instead of `~10.4 ms`) and clamps startup deltas.
   - *Fix:* Switched live inter-frame timing to `Time.get_ticks_usec()` paired with `Engine.get_process_frames()` (`cur_frame == _last_process_frame + 1`) and `pause_when_tree_paused` (default `true`). The first active `_process` tick anchors `_last_tick_usec` without recording a synthetic sample; `start()`, `stop()`, `reset()`, `_enter_tree()`, `_exit_tree()`, and `SceneTree.paused` transitions cleanly reset the anchor so stopped/paused durations are never recorded as slow frames.
   - *Schema separation (`schema_version = 2`):* Separated snapshots and CSV exports into four explicit domains: `frame_interval_metrics` (`monotonic_ticks_usec`), `simulation_metrics` (`scene_tree_process_delta`: `engine_time_scale`, `last_simulation_delta_ms`, `cumulative_simulation_time_sec`), `engine_metrics` (`godot_performance_singleton`: `cpu_processing`, `memory`, `objects`, `rendering`), and `gpu_metrics` (`rendering_server_viewport_gpu_timestamp`).
   - *Regression tests:* Removed `--fixed-fps` from `tools/run_perf_monitor_tests.py` and added `_test_monotonic_timing_time_scale_delay_and_pause()` testing `Engine.time_scale = 0.2`, `12 ms` `OS.delay_usec` stalls, `40 ms` `stop()`/`start()` gaps, and `45 ms` `SceneTree.paused = true` gaps.

2. **P2 — Strict Active Renderer Validation (`test_perf_monitor.gd`, `perf_monitor_demo.gd`, `run_perf_monitor_tests.py`, `test_perf_monitor_suite.py`):**
   - *Finding:* Previously, if `godot --rendering-method forward_plus` silently fell back to `gl_compatibility` / `opengl3`, exit code `0` and non-empty exports could still be classified as passing.
   - *Fix:* Added `--expect-renderer=<method>` enforcement in `test_perf_monitor.gd` and `perf_monitor_demo.gd`, plus two-layer verification in `parse_demo_log` / `_validate_exported_files` checking both the `DEMO_OK` backend line and exported JSON `environment.rendering_method` (and rejecting `rendering_driver in ("", "dummy", "opengl3")` when `expected_renderer == "forward_plus"`). Added explicit unit tests in `RunnerLogAnalysisTests` proving fallback and spoofed logs fail.

3. **P2 — Reference-Counted Viewport GPU Measurement Lifecycle (`perf_monitor.gd`):**
   - *Finding:* Direct `RenderingServer.viewport_set_measure_render_time(rid, ...)` calls per instance left viewport timing active during `stop()`, failed to re-register cleanly across `stop()` -> `start()` or tree re-entry, and allowed one monitor stopping/exiting to disable measurement for another active monitor sharing the same `Viewport`.
   - *Fix:* Implemented static per-`Viewport`-`RID` reference counting (`_viewport_timing_refcounts`, `_claimed_viewport_rid`, `get_active_viewport_timing_refcount()`) synchronized across `_enter_tree()`, `_ready()`, `start()`, `stop()`, `enable_viewport_gpu_timing`, `_exit_tree()`, and `NOTIFICATION_PREDELETE`. Also marked `gpu_metrics` unavailable (`reason = "monitor_stopped"`) while stopped. Added multi-instance lifecycle regression tests in `_test_viewport_gpu_timing_lifecycle_and_multi_instance()`.

4. **P2 — Forward-Only Epoch Semantics for Slow-Frame Counters (`perf_monitor.gd`, `perf_exporter.gd`):**
   - *Finding:* Recomputing `_cumulative_slow_counts` from the current ring buffer when `slow_frame_thresholds_ms` changed silently overwrote earlier cumulative history with partial window counts whenever `total_frames_recorded > window_sample_count`.
   - *Fix:* Defined explicit forward-only epoch semantics: assigning an identical sorted threshold set is a no-op; assigning a distinct threshold set increments `slow_frames.threshold_epoch` and resets `cumulative_counts` and `cumulative_frames_evaluated` to `0` for the new epoch while `window_counts` (`window_frames_evaluated`) immediately reflects the active ring buffer. Added dedicated assertions in `_test_slow_frame_thresholds_and_epochs()`.

5. **P3 — Overlay Freed-Monitor Lifecycle Safety (`perf_overlay.gd`):**
   - *Finding:* Freeing a bound `ElysiumPerfMonitor` while `ElysiumPerfOverlay` remained in the `SceneTree` left a dangling raw node reference in `_overlay._monitor` and throttled HUD updates via scaled `_process(delta)`.
   - *Fix:* Stored the target monitor via `WeakRef` (`_monitor_ref`) guarded by `is_instance_valid()` in `set_monitor()`, `get_monitor()`, and `refresh_now()`, switched HUD refresh throttling to `Time.get_ticks_usec()` (immune to `Engine.time_scale = 0.0`), and added `_test_overlay_freed_monitor_safety()` freeing a monitor via both `queue_free()` and `free()` while `ElysiumPerfOverlay` continues processing frames.

### 3. Self-Overhead Benchmark Across Window Sizes (`benchmark_overhead.gd`)

Executed `res://tests/benchmark_overhead.gd` (`20,000` steady-state `record_frame_time_ms` iterations and `500` `get_snapshot()` + `format_snapshot_text()` iterations per window size):

- **`godot-4.6.3`:**
  - `window = 60`: `record = 1.038 µs`, `get_snapshot = 65.73 µs`, `format_hud = 46.91 µs`, amortized @ 60 FPS / 4 Hz HUD = `8.55 µs/frame`
  - `window = 300`: `record = 1.032 µs`, `get_snapshot = 144.93 µs`, `format_hud = 46.88 µs`, amortized @ 60 FPS / 4 Hz HUD = `13.82 µs/frame`
  - `window = 1000`: `record = 1.057 µs`, `get_snapshot = 377.95 µs`, `format_hud = 48.35 µs`, amortized @ 60 FPS / 4 Hz HUD = `29.48 µs/frame`
  - `window = 3600`: `record = 1.015 µs`, `get_snapshot = 1329.22 µs`, `format_hud = 49.85 µs`, amortized @ 60 FPS / 4 Hz HUD = `92.95 µs/frame`
- **`godot-4.7.2`:**
  - `window = 60`: `record = 0.913 µs`, `get_snapshot = 63.76 µs`, `format_hud = 49.22 µs`, amortized @ 60 FPS / 4 Hz HUD = `8.45 µs/frame`
  - `window = 300`: `record = 0.902 µs`, `get_snapshot = 139.91 µs`, `format_hud = 49.77 µs`, amortized @ 60 FPS / 4 Hz HUD = `13.55 µs/frame`
  - `window = 1000`: `record = 0.949 µs`, `get_snapshot = 369.00 µs`, `format_hud = 48.54 µs`, amortized @ 60 FPS / 4 Hz HUD = `28.79 µs/frame`
  - `window = 3600`: `record = 0.917 µs`, `get_snapshot = 1222.92 µs`, `format_hud = 48.72 µs`, amortized @ 60 FPS / 4 Hz HUD = `85.69 µs/frame`

### 4. Executed Revision Round 1 Verification Matrix

- `gdformat --check` & `gdlint` on all 8 `.gd` files under `perf_monitor/`: exit `0` (0 problems).
- `godot-4.6.3` & `godot-4.7.2` `test_perf_monitor.gd` (unthrottled, without `--fixed-fps`) across **headless** (`--expect-renderer=dummy`), **Xvfb `gl_compatibility`** (`--expect-renderer=gl_compatibility`), and **Xvfb `forward_plus`** (`--expect-renderer=forward_plus`): **162/162 assertions passed** in all 6 engine/renderer runs, exit `0`, zero `ObjectDB` leaks.
- `elysium-python -m ruff check`, `ruff format --check`, `mypy`: exit `0` (0 issues).
- `elysium-python -m pytest -v`: **20 passed, 2 subtests passed**.

## PR #4 Revision Round 2 — Independent Review Corrections (Claude, 2026-11-30)

- Viewport timings: `RenderingServer` returns a placeholder `0.0` for the first drawn frames after measurement is enabled, and `gl_compatibility` never measures viewports. Both are now `null` (`viewport_timing_warming_up`), never a measured `0.0`.
- `pause_when_tree_paused = false` had no effect with the default process mode; the monitor now defaults to `PROCESS_MODE_ALWAYS`.
- `get_snapshot()`: native copy plus binary-search threshold counts on the sorted scratch buffer. Independent review measurement (PR #4 round 2, same Linux container before/after, headless, CPU wall time, two runs each; absolute values depend on the machine and are not comparable with the table above): `get_snapshot()` at `fa34969` vs. after the sorted-scratch optimization — `w=300`: `65–70 µs` → `27–36 µs`; `w=1000`: `160–179 µs` → `42–55 µs`; `w=3600`: `502–586 µs` → `105–123 µs` (`4.6.3` and `4.7.2`). `record_frame_time_ms` is unchanged (`~0.4–0.8 µs`).
- Verification and limitations are recorded on PR #4 and the AI Teamboard (#2). No hardware GPU measurement was performed (Mesa `llvmpipe`/`Lavapipe` only).
