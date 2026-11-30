# Architecture Overview

`Elysium-Godot-Toolkit` is structured as a collection of independent, self-contained Godot 4 subprojects and Python automation runners so each diagnostic probe or reusable addon can be verified in isolation without cross-contaminating project settings or `.godot/` import caches.

## 1. Repository Layout

```text
Elysium-Godot-Toolkit/
├── AGENTS.md                         # Binding development & multi-agent coordination rules
├── CHANGELOG.md                      # Chronological summary of notable changes
├── CONTRIBUTING.md                   # Public contribution and reporting rules
├── NEXT_TASK.md                      # Prioritized backlog and open follow-ups
├── ROADMAP.md                        # Milestone plan and release gates
├── pyproject.toml                    # Python QA configuration (pytest, ruff, mypy)
├── .github/workflows/
│   ├── diagnostic-ci.yml             # ResourceLoader probe matrix (4.6.3 & 4.7.2)
│   └── perf-monitor-ci.yml           # Performance Monitor & full linter/Xvfb CI
├── repro/                            # Standalone Godot 4 project: ResourceLoader probe
│   ├── project.godot
│   ├── probe.gd
│   └── textures/                     # Synthetic SVG test fixtures
├── perf_monitor/                     # Standalone Godot 4 project: Performance Monitor
│   ├── README.md                     # Addon integration, overhead table & quickstart guide
│   ├── project.godot
│   ├── addons/elysium_perf_monitor/  # Drop-in reusable Godot 4 addon
│   │   ├── plugin.cfg
│   │   ├── plugin.gd
│   │   ├── perf_ring_buffer.gd       # ElysiumPerfRingBuffer (O(1) bounded buffer)
│   │   ├── perf_monitor.gd           # ElysiumPerfMonitor (Node & snapshot collector)
│   │   ├── perf_exporter.gd          # ElysiumPerfExporter (JSON & CSV serializer)
│   │   └── perf_overlay.gd           # ElysiumPerfOverlay (optional CanvasLayer HUD)
│   ├── demo/                         # Standalone interactive & CLI-testable demo scene
│   │   ├── perf_monitor_demo.tscn
│   │   └── perf_monitor_demo.gd
│   └── tests/
│       ├── test_perf_monitor.gd      # 162-assertion GDScript unit & SceneTree suite
│       └── benchmark_overhead.gd     # Self-overhead microbenchmark (windows 60..3600)
├── tools/
│   ├── setup_environment.sh          # Idempotent Linux VM / CI toolchain installer
│   ├── run_probe.py                  # Isolated runner for repro/probe.gd
│   └── run_perf_monitor_tests.py     # Isolated multi-engine & Xvfb runner for perf_monitor/
├── tests/
│   ├── test_run_probe.py             # Unit tests for tools/run_probe.py
│   └── perf_monitor/
│       └── test_perf_monitor_suite.py # Unit + live 4.6.3/4.7.2 + Xvfb + NumPy/Pillow suite
└── docs/
    ├── ARCHITECTURE.md               # This document
    ├── ENVIRONMENT.md                # Toolchain versions, digests, and setup details
    ├── DEVELOPMENT_LOG.md            # Chronological engineering log
    ├── HANDOVER.md                   # Current state & cross-developer handover notes
    ├── TEST_STATUS.md                # ResourceLoader probe verification record
    └── resource-loader-investigation.md
```

## 2. Module 1: ResourceLoader Diagnostic Probe (`repro/`)

- **Purpose:** Exercises paired `ResourceLoader.load_threaded_request()` and `load_threaded_get()` calls across synthetic textures to investigate cache retention and `ObjectDB instances leaked at exit` diagnostics across Godot `4.6.3-stable` and `4.7.2-stable`.
- **Execution model:** `tools/run_probe.py` copies `repro/` into a fresh temporary directory, runs `--headless --editor --import`, executes `probe.gd` with isolated `XDG_*` directories per run, and writes raw logs plus `summary.json`.

## 3. Module 2: Godot Performance Monitor (`perf_monitor/`)

The Performance Monitor (`addons/elysium_perf_monitor/`) drops directly into any Godot 4 project's `res://addons/elysium_perf_monitor/` folder without requiring autoload singletons, external C++/GDExtension binaries, or paid services.

### 3.1 Component Responsibilities

1. **`ElysiumPerfRingBuffer` (`perf_ring_buffer.gd`, `extends RefCounted`):**
   - Pre-allocates a fixed-size `PackedFloat64Array` (`DEFAULT_CAPACITY = 300`, `MAX_CAPACITY = 360000`) plus a reusable `_scratch: PackedFloat64Array` buffer.
   - `push_sample_ms(value_ms)` validates finite non-negative inputs and writes in `O(1)` time (`~0.9–1.1 µs`) with **zero per-frame heap allocations**.
   - `compute_summary()` copies active window elements into `_scratch`, sorts in-place once on demand, and computes:
     - `current_frame_time_ms`, `min_frame_time_ms`, `max_frame_time_ms`, arithmetic `average_frame_time_ms`
     - `current_fps` (`1000.0 / current_frame_time_ms`) and **harmonic** `average_fps` (`1000.0 / average_frame_time_ms`, representing true frame throughput `N / sum(dt)` rather than the upward-biased mean of instantaneous `1 / dt`)
     - `P50`, `P95`, and `P99` frame times using standard R-7 linear interpolation (`rank = (p / 100.0) * (n - 1)`), matching `numpy.percentile(..., method="linear")`
   - `resize_capacity(new_capacity)` dynamically adjusts the rolling window while preserving the newest samples in chronological order.

2. **`ElysiumPerfMonitor` (`perf_monitor.gd`, `extends Node`):**
   - **Monotonic inter-frame timing:** Automatic live timing uses `Time.get_ticks_usec()` paired with `Engine.get_process_frames()` rather than `_process(delta)` (which Godot scales by `Engine.time_scale`, clamps via `max_fps` / fixed FPS settings, and distorts on startup). The first active `_process` tick establishes a monotonic anchor without recording a synthetic sample; `start()`, `stop()`, `reset()`, `_enter_tree()`, `_exit_tree()`, and `SceneTree.paused` transitions reset the anchor so paused or stopped intervals are never recorded as slow frames.
   - **Zero idle dispatch:** `stop()` disables `_process` (`set_process(false)`) and releases any viewport render-time measurement claim.
   - **Forward-only slow-frame threshold epochs:** Tracks configurable slow-frame thresholds (default `16.6667 ms` and `33.3333 ms`) across both the active rolling window (`window_counts`, `window_frames_evaluated`) and forward-only cumulative session history (`cumulative_counts`, `cumulative_frames_evaluated`, `threshold_epoch`). Reassigning an identical sorted threshold set is a no-op; assigning a distinct threshold set increments `threshold_epoch` and resets cumulative counters to `0` for the new epoch instead of overwriting cumulative history with partial ring-buffer counts.
   - **Reference-counted viewport GPU timing:** `RenderingServer.viewport_set_measure_render_time(rid, ...)` is managed through a static per-`Viewport`-`RID` reference table (`_viewport_timing_refcounts`) synchronized across `_enter_tree()`, `_ready()`, `start()`, `stop()`, `enable_viewport_gpu_timing`, `_exit_tree()`, and `NOTIFICATION_PREDELETE`. Stopping or freeing one monitor never disables measurement for sibling monitors on the same `Viewport`, and measurement turns off immediately when the last active monitor stops or exits.

3. **Four-Domain Telemetry Model (`get_snapshot()`, `schema_version = 2`):**

   | Snapshot Key | Source | Semantics & Missing-Data Policy |
   | :--- | :--- | :--- |
   | `frame_interval_metrics` | `monotonic_ticks_usec` | Real elapsed wall-clock inter-frame intervals (`Time.get_ticks_usec()`) or manual `record_frame_time_ms()` samples. All fields are `null` when `window_sample_count == 0`. |
   | `simulation_metrics` | `scene_tree_process_delta` | `engine_time_scale`, scaled `last_simulation_delta_ms` (`delta * 1000.0`, `null` before first tick), and `cumulative_simulation_time_sec`. Explicitly separated from wall-clock frame intervals. |
   | `engine_metrics` | `godot_performance_singleton` | CPU step processing durations (`cpu_processing.{process_step_ms, physics_step_ms, navigation_step_ms, viewport_render_cpu_ms}`), static memory (`MEMORY_STATIC`), `ObjectDB` counts, and rendering counters. In `--headless` / dummy mode, `rendering.available` is `false` and draw/VRAM fields are `null` (never fake `0`). |
   | `gpu_metrics` | `rendering_server_viewport_gpu_timestamp` | Hardware GPU render time via `RenderingServer.viewport_get_measured_render_time_gpu()`. Reported **only** when `enable_viewport_gpu_timing` is active on a running monitor attached to a non-software GPU under `forward_plus` / `mobile`. Under `--headless`, `gl_compatibility`, stopped monitors, or software rasterizers (`llvmpipe` / `Lavapipe`), `available` is `false` and `gpu_frame_time_ms` is `null` with an explicit `reason`. For `VIEWPORT_TIMING_WARMUP_FRAMES` (3) drawn frames after measurement is switched on, both viewport times are `null` with reason `viewport_timing_warming_up`, because `RenderingServer` returns a placeholder `0.0` until timestamps are read back; an exact `0.0` is never reported as a measurement, and `viewport_render_cpu_ms` is `null` under `gl_compatibility`, which does not measure viewports. |

4. **`ElysiumPerfExporter` (`perf_exporter.gd`, `extends RefCounted`):**
   - Stateless JSON (`snapshot_to_json`) and RFC 4180 CSV (`snapshot_to_csv`, `snapshots_to_csv`, `samples_to_csv`) serializers plus safe file writers (`write_text_file`) returning Godot `Error` codes.
   - Preserves `null` in JSON and empty cells (`""`) in CSV for unavailable metrics, and guards text cells against spreadsheet formula injection (`=`, `+`, `-`, `@` prefixes).

5. **`ElysiumPerfOverlay` (`perf_overlay.gd`, `extends CanvasLayer`):**
   - Non-interactive HUD (`Control.MOUSE_FILTER_IGNORE` throughout) rendered at `layer = 100`.
   - Stores its target monitor via `WeakRef` checked with `is_instance_valid()` so freeing the monitor node while the overlay stays active degrades gracefully to a detached status message without dangling-instance errors.
   - Throttles HUD formatting via monotonic `Time.get_ticks_usec()` (`refresh_interval_sec`, default `0.25 s` / `4 Hz`), remaining responsive even when `Engine.time_scale == 0.0`.

### 3.2 Measured Self-Overhead (`perf_monitor/tests/benchmark_overhead.gd`)

| Window Size | `record_frame_time_ms` (`4.6.3` / `4.7.2`) | `get_snapshot()` (`4.6.3` / `4.7.2`) | `format_snapshot_text` (`4.6.3` / `4.7.2`) | Amortized Frame Cost @ 60 FPS, 4 Hz HUD (`4.6.3` / `4.7.2`) |
| ---: | ---: | ---: | ---: | ---: |
| `60` | `1.04 µs` / `0.91 µs` | `65.7 µs` / `63.8 µs` | `46.9 µs` / `49.2 µs` | `8.55 µs` / `8.45 µs` |
| `300` | `1.03 µs` / `0.90 µs` | `144.9 µs` / `139.9 µs` | `46.9 µs` / `49.8 µs` | `13.82 µs` / `13.55 µs` |
| `1000` | `1.06 µs` / `0.95 µs` | `378.0 µs` / `369.0 µs` | `48.4 µs` / `48.5 µs` | `29.48 µs` / `28.79 µs` |
| `3600` | `1.02 µs` / `0.92 µs` | `1329.2 µs` / `1222.9 µs` | `49.9 µs` / `48.7 µs` | `92.95 µs` / `85.69 µs` |
