# Elysium Performance Monitor (`addons/elysium_perf_monitor`)

A standalone, bounded-memory performance monitoring addon and demo project for **Godot 4** (verified on official Linux builds `4.6.3-stable` and `4.7.2-stable`).

## Design Principles

- **Zero per-frame heap allocations:** Frame-time deltas are written in `O(1)` into a pre-allocated `PackedFloat64Array` ring buffer (`ElysiumPerfRingBuffer`). Sorting and percentile interpolation (`P50`, `P95`, `P99`) run only when a snapshot or HUD refresh is requested.
- **Strict metric separation:** Snapshots and exports separate three measurement domains so synthetic or unavailable counters are never confused with hardware measurements:
  1. `cpu_frame_metrics` (`measured_cpu_wall_delta`): Measured CPU main-loop inter-frame deltas (`_process(delta)` or manual `record_frame_time_ms`), current FPS, harmonic average FPS (`1000.0 / mean_frame_ms`), min, max, and R-7 linear-interpolated `P50`, `P95`, and `P99` percentiles.
  2. `engine_metrics` (`godot_performance_singleton`): Godot `Performance` process step times, static memory usage, `ObjectDB` counts, and rasterizer counters. In `--headless` / dummy renderer sessions, rendering counters are explicitly reported as `available = false` and `null` rather than fabricated zeros.
  3. `gpu_metrics` (`rendering_server_viewport_gpu_timestamp`): Hardware GPU viewport render times from `RenderingServer.viewport_get_measured_render_time_gpu`. Marked `available = false` (`gpu_frame_time_ms = null`) when disabled, when running headless, under `gl_compatibility` (which lacks GPU timestamp queries), or on software rasterizers (`llvmpipe` / `Lavapipe`).
- **Non-intrusive integration:** Dropping `addons/elysium_perf_monitor/` into any Godot 4 project registers `ElysiumPerfMonitor`, `ElysiumPerfOverlay`, `ElysiumPerfRingBuffer`, and `ElysiumPerfExporter` without injecting mandatory autoload singletons.

## Quick Integration

1. Copy `perf_monitor/addons/elysium_perf_monitor` into your project's `res://addons/elysium_perf_monitor`.
2. Instantiate `ElysiumPerfMonitor` (and optionally `ElysiumPerfOverlay`) in GDScript or via the scene editor:

   ```gdscript
   var monitor := ElysiumPerfMonitor.new()
   monitor.window_size = 300
   monitor.slow_frame_thresholds_ms = PackedFloat64Array([16.6667, 33.3333])
   add_child(monitor)

   var overlay := ElysiumPerfOverlay.new()
   overlay.set_monitor(monitor)
   add_child(overlay)
   ```

3. Control lifecycle and export reports at any point:

   ```gdscript
   monitor.stop()
   var snapshot: Dictionary = monitor.get_snapshot()
   monitor.save_json("user://perf_report.json", true)
   monitor.save_csv("user://perf_report.csv")
   monitor.reset()
   monitor.start()
   ```

## Running the Standalone Demo and Tests

From the repository root (after running `bash tools/setup_environment.sh`):

```bash
# Run the deterministic GDScript unit & SceneTree integration suite (111 assertions)
godot-4.6.3 --headless --path perf_monitor --editor --import
godot-4.6.3 --headless --path perf_monitor --fixed-fps 60 --script res://tests/test_perf_monitor.gd
godot-4.7.2 --headless --path perf_monitor --fixed-fps 60 --script res://tests/test_perf_monitor.gd

# Run the automated multi-engine + Xvfb (gl_compatibility & forward_plus) runner
elysium-python tools/run_perf_monitor_tests.py --godot godot-4.6.3 --godot godot-4.7.2 --xvfb --output evidence/perf-run
```

> **Note on Software Rendering:** `Xvfb` runs use Mesa `llvmpipe` (OpenGL Compatibility) and `Lavapipe` (Vulkan Forward+) solely to verify rendering code paths, HUD layout, and viewport draw-call plumbing in headless CI/cloud VMs. Software rasterization timings do **not** represent real hardware GPU performance.
