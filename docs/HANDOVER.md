# Developer Handover

Current project status and cross-agent handover summary as of **2026-11-29** (updated after Draft PR #4 Revision Round 1).

## 1. Active Branches and Pull Requests

| Branch | Owner | Base (`main`) | Scope | Merge-Conflict Isolation |
| :--- | :--- | :--- | :--- | :--- |
| `codex/toolkit-diagnostic-validation` (PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1)) | Codex | `87a9c2e` | `repro/` runtime verification, `tools/run_probe.py`, `tests/test_run_probe.py`, `docs/TEST_STATUS.md`, `docs/resource-loader-investigation.md`, `README.md`, `ROADMAP.md` (0.1.0 section) | Untouched by Performance Monitor branch |
| `codex/toolkit-upstream-history` (PR [#5](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/5)) | Codex | `87a9c2e` | `docs/resource-loader-upstream-history.md` | Untouched by Performance Monitor branch |
| `antigravity/toolkit-performance-monitor` (PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4), Issue [#3](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/3)) | Antigravity | `87a9c2e` | `perf_monitor/` module + demo + GDScript tests + overhead benchmark, `tools/setup_environment.sh`, `tools/run_perf_monitor_tests.py`, `tests/perf_monitor/`, `.github/workflows/perf-monitor-ci.yml`, `AGENTS.md`, `NEXT_TASK.md`, `CHANGELOG.md`, `ROADMAP.md` (Later milestones section), `docs/{ARCHITECTURE,ENVIRONMENT,DEVELOPMENT_LOG,HANDOVER}.md` | Verified conflict-free against PR #1 and PR #5 via `git merge-tree` |

Central coordination issue: **`Elysium Godot Toolkit – AI Teamboard`** ([#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2)).

## 2. What Was Completed in `antigravity/toolkit-performance-monitor` (Including Revision Round 1)

1. **Idempotent Environment Provisioning (`tools/setup_environment.sh`):**
   - Installs and verifies official Linux builds of Godot `4.6.3-stable` (`godot-4.6.3`) and `4.7.2-stable` (`godot-4.7.2`) with dual SHA-512 checks, isolated Python `venv` (`pytest`, `ruff`, `mypy`, `gdtoolkit`, `yamllint`, `Pillow`, `NumPy` via `elysium-python`), `actionlint` (SHA-256 verified), `markdownlint-cli2`, `shellcheck`, `Xvfb`, Mesa `llvmpipe`, and Vulkan `Lavapipe` without mutating user dotfiles.
2. **Standalone Godot 4 Performance Monitor (`perf_monitor/`, `schema_version = 2`):**
   - **Monotonic Inter-Frame Timing (P1 Fix):** `ElysiumPerfMonitor` uses `Time.get_ticks_usec()` paired with `Engine.get_process_frames()` and `pause_when_tree_paused` instead of `_process(delta)`, cleanly handling first-tick anchoring, `start()`/`stop()`/`reset()`, `SceneTree.paused`, and altered `Engine.time_scale`.
   - **Four-Domain Telemetry Separation (P1 Fix):** Strictly separates `frame_interval_metrics` (`monotonic_ticks_usec`), `simulation_metrics` (`scene_tree_process_delta`), `engine_metrics` (`godot_performance_singleton`), and `gpu_metrics` (`rendering_server_viewport_gpu_timestamp`), keeping unavailable values `null` in JSON and empty cells in CSV.
   - **Reference-Counted Viewport GPU Lifecycle (P2 Fix):** Static per-`Viewport`-`RID` refcounting (`_viewport_timing_refcounts`) prevents background measurement while stopped and prevents sibling `ElysiumPerfMonitor` instances from disabling each other's viewport timing on `stop()` or `_exit_tree()`.
   - **Forward-Only Slow-Frame Threshold Epochs (P2 Fix):** Changing `slow_frame_thresholds_ms` to a new sorted set increments `slow_frames.threshold_epoch` and resets cumulative counters to `0` for the new epoch instead of overwriting cumulative counts with partial ring-buffer history; identical threshold sets are a no-op.
   - **Freed-Monitor Overlay Guard (P3 Fix):** `ElysiumPerfOverlay` holds its monitor via `WeakRef` checked with `is_instance_valid()` and throttles refreshes via `Time.get_ticks_usec()`.
3. **Self-Overhead Benchmarks & Strict Multi-Engine Verification:**
   - **Self-Overhead (`perf_monitor/tests/benchmark_overhead.gd`):** `record_frame_time_ms` costs constant `~0.90–1.06 µs/frame` across window sizes `60`, `300`, `1000`, and `3600`; `get_snapshot()` scales from `~64–66 µs` (`w=60`) and `~140–145 µs` (`w=300`) to `~1.22–1.33 ms` (`w=3600`). At 60 FPS with 4 Hz HUD refresh and default `w=300`, total amortized overhead is `~13.6–13.8 µs/frame` (`0.08%` of a `16.67 ms` frame budget).
   - **Strict Renderer Validation (P2 Fix):** Both GDScript suites (`--expect-renderer=...`) and `tools/run_perf_monitor_tests.py` verify that the active renderer and driver match the requested backend so silent `forward_plus -> gl_compatibility` fallbacks fail immediately.
   - **162 GDScript assertions** (run unthrottled without `--fixed-fps`) + **20 Python `pytest` tests** passing across `godot-4.6.3` and `godot-4.7.2` (headless, `Xvfb` `gl_compatibility`, `Xvfb` `forward_plus`) with zero `ObjectDB` leaks.

## 3. Pending Review Items & Known Limitations

- **Re-Review Gate:** Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) is ready for Revision Round 1 re-review by Coordinator (ChatGPT) / Reviewer (Codex) and Maintainer merge sign-off.
- **README Link Follow-up After PR #1 Merges:** `README.md` remains untouched on `antigravity/toolkit-performance-monitor` to preserve zero merge conflicts with PR #1. Once PR #1 merges to `main`, add a brief section to `README.md` linking to `perf_monitor/README.md` and `docs/ARCHITECTURE.md`.
- **Large Window Snapshot Trade-off:** Because `get_snapshot()` sorts a copy of the active window to compute exact `P50`/`P95`/`P99` percentiles, very large windows (`window_size >= 3600`) incur `~1.2–1.3 ms` per snapshot call in GDScript; callers using multi-thousand-frame windows should poll `get_snapshot()` / HUD refreshes at `1–4 Hz` rather than every frame. Since the PR #4 round-2 review, threshold counts use binary search on the sorted copy and the copy is native, cutting the `w=3600` snapshot cost to roughly a fifth on the same machine (see `perf_monitor/README.md`).
- **Hardware GPU Validation Boundary:** Cloud VM and CI runs exercise CPU software rasterization (`llvmpipe` / `Lavapipe`). Real hardware GPU timestamp behavior (`RenderingServer.viewport_get_measured_render_time_gpu()`) on desktop/mobile Forward+ and Mobile GPUs still requires validation on physical GPU hardware before making hardware GPU timing claims.
