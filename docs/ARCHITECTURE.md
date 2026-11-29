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
│   ├── README.md                     # Addon integration & quickstart guide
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
│       └── test_perf_monitor.gd      # Deterministic GDScript unit & SceneTree suite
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

The Performance Monitor (`addons/elysium_perf_monitor/`) is designed to drop directly into any Godot 4 project's `res://addons/elysium_perf_monitor/` folder without requiring autoload singletons, external C++/GDExtension binaries, or paid services.

### 3.1 Component Responsibilities

1. **`ElysiumPerfRingBuffer` (`perf_ring_buffer.gd`, `extends RefCounted`):**
   - Pre-allocates a fixed-size `PackedFloat64Array` (`DEFAULT_CAPACITY = 300`, `MAX_CAPACITY = 360000`) plus a reusable `_scratch: PackedFloat64Array` buffer.
   - `push_sample_ms(value_ms)` validates finite non-negative inputs and writes in `O(1)` time with **zero per-frame heap allocations**.
   - `compute_summary()` copies active window elements into `_scratch`, sorts in-place once on demand, and computes:
     - `current_frame_time_ms`, `min_frame_time_ms`, `max_frame_time_ms`, arithmetic `average_frame_time_ms`
     - `current_fps` (`1000.0 / current_frame_time_ms`) and **harmonic** `average_fps` (`1000.0 / average_frame_time_ms`, representing true frame throughput `N / sum(dt)` rather than the upward-biased mean of instantaneous `1 / dt`)
     - `P50`, `P95`, and `P99` frame times using standard R-7 linear interpolation (`rank = (p / 100.0) * (n - 1)`), matching `numpy.percentile(..., method="linear")`
   - `resize_capacity(new_capacity)` dynamically adjusts the rolling window while preserving the newest samples in chronological order.

2. **`ElysiumPerfMonitor` (`perf_monitor.gd`, `extends Node`):**
   - Lifecycle controls: `start()`, `stop()`, `reset()`, plus `autostart`, `window_size`, `slow_frame_thresholds_ms`, and `enable_viewport_gpu_timing` properties.
   - When stopped (`stop()`), disables `_process` (`set_process(false)`) so idle monitors incur zero per-frame script dispatch cost.
   - Tracks configurable slow-frame thresholds (default `16.6667 ms` and `33.3333 ms`) across both the active rolling window (`window_counts`) and cumulative session history (`cumulative_counts`).
   - Cleans up `RenderingServer.viewport_set_measure_render_time(rid, false)` automatically in `_exit_tree()`.

3. **Three-Domain Telemetry Model (`get_snapshot()`):**

   | Snapshot Key | Source | Semantics & Missing-Data Policy |
   | :--- | :--- | :--- |
   | `cpu_frame_metrics` | `measured_cpu_wall_delta` | Wall-clock inter-frame deltas recorded via `_process(delta)` or `record_frame_time_ms()`. All fields are `null` when `window_sample_count == 0`. |
   | `engine_metrics` | `godot_performance_singleton` | Engine step times (`TIME_PROCESS`, `TIME_PHYSICS_PROCESS`, `TIME_NAVIGATION_PROCESS`), static memory (`MEMORY_STATIC`), `ObjectDB` counts, and rendering counters. In `--headless` / dummy renderer mode, `rendering.available` is `false` and draw/VRAM fields are `null` (never fake `0`). |
   | `gpu_metrics` | `rendering_server_viewport_gpu_timestamp` | Hardware GPU render time via `RenderingServer.viewport_get_measured_render_time_gpu()`. Reported **only** when `enable_viewport_gpu_timing` is enabled on a supported backend (`forward_plus` / `mobile`) backed by a non-software GPU. Under `--headless`, `gl_compatibility`, or software rasterizers (`llvmpipe` / `Lavapipe`), `available` is `false` and `gpu_frame_time_ms` is `null` with an explicit `reason`. |

4. **`ElysiumPerfExporter` (`perf_exporter.gd`, `extends RefCounted`):**
   - Stateless JSON (`snapshot_to_json`) and RFC 4180 CSV (`snapshot_to_csv`, `snapshots_to_csv`, `samples_to_csv`) serializers plus safe file writers (`write_text_file`) returning Godot `Error` codes.
   - Preserves `null` in JSON and empty cells (`""`) in CSV for unavailable metrics.
   - Guards text cells against spreadsheet formula injection (`=`, `+`, `-`, `@` prefixes).

5. **`ElysiumPerfOverlay` (`perf_overlay.gd`, `extends CanvasLayer`):**
   - Non-interactive HUD (`Control.MOUSE_FILTER_IGNORE` throughout) rendered at `layer = 100`.
   - Throttles text formatting to `refresh_interval_sec` (default `0.25 s` / `4 Hz`) instead of updating UI layout every frame.
