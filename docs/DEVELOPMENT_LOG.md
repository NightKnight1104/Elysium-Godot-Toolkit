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
