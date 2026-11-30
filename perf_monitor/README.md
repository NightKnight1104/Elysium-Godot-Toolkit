# Elysium Performance Monitor (`addons/elysium_perf_monitor`)

A standalone, bounded-memory performance monitoring addon and demo project for **Godot 4** (verified on official Linux builds `4.6.3-stable` and `4.7.2-stable`).

## Design Principles

- **Monotonic wall-clock frame intervals (`Time.get_ticks_usec()`):** Automatic frame-interval collection anchors on the first active `_process` tick and measures real elapsed inter-frame wall time via `Time.get_ticks_usec()` paired with `Engine.get_process_frames()`. Intervals remain accurate under altered `Engine.time_scale`, unthrottled frame rates, and real CPU stalls, while `stop()`, `start()`, `reset()`, and `SceneTree.paused` transitions cleanly re-anchor without recording paused gaps as slow frames. The monitor defaults to `PROCESS_MODE_ALWAYS`, so `pause_when_tree_paused` decides: `true` (default) discards paused intervals, `false` keeps recording while the tree is paused.
- **Zero per-frame heap allocations:** Frame-time intervals are written in `O(1)` (`~0.9–1.1 µs/frame`) into a pre-allocated `PackedFloat64Array` ring buffer (`ElysiumPerfRingBuffer`). Sorting and R-7 percentile interpolation (`P50`, `P95`, `P99`) run only when a snapshot or HUD refresh is requested.
- **Strict four-domain telemetry separation (`schema_version = 2`):** Snapshots and exports separate four measurement domains so scaled simulation deltas, engine step counters, and software rasterizers are never conflated with real wall intervals or hardware GPU timings:
  1. `frame_interval_metrics` (`monotonic_ticks_usec`): Real inter-frame wall intervals (or manual `record_frame_time_ms` samples), current FPS, harmonic average FPS (`1000.0 / mean_frame_ms`), min, max, and R-7 linear-interpolated `P50`, `P95`, and `P99` percentiles.
  2. `simulation_metrics` (`scene_tree_process_delta`): Active `Engine.time_scale`, scaled `_process(delta)` step duration (`last_simulation_delta_ms`), and cumulative simulation time (`cumulative_simulation_time_sec`).
  3. `engine_metrics` (`godot_performance_singleton`): CPU step processing times (`TIME_PROCESS`, `TIME_PHYSICS_PROCESS`, `TIME_NAVIGATION_PROCESS`, plus viewport CPU render time when enabled), static memory usage, `ObjectDB` counts, and rasterizer counters (`available = false` and `null` in `--headless` / dummy mode rather than fabricated zeros).
  4. `gpu_metrics` (`rendering_server_viewport_gpu_timestamp`): Hardware GPU viewport render times from `RenderingServer.viewport_get_measured_render_time_gpu`. Marked `available = false` (`gpu_frame_time_ms = null`) when disabled, stopped, running headless, under `gl_compatibility`, or on software rasterizers (`llvmpipe` / `Lavapipe`).
- **Safe lifecycle & multi-instance sharing:**
  - Viewport render-time measurement (`RenderingServer.viewport_set_measure_render_time`) is reference-counted per `Viewport` `RID`, so `stop()`, `start()`, exiting the `SceneTree`, or running multiple `ElysiumPerfMonitor` nodes on the same viewport never disables another active monitor's timing or leaves background measurement active when all monitors stop.
  - Changing `slow_frame_thresholds_ms` to a distinct sorted threshold set increments `slow_frames.threshold_epoch` and starts a fresh forward-only cumulative counting epoch (`cumulative_counts` and `cumulative_frames_evaluated` reset to `0`), while `window_counts` immediately reflects the active rolling buffer. Assigning an identical threshold set is a no-op.
  - `ElysiumPerfOverlay` holds its target monitor via a `WeakRef` guarded by `is_instance_valid()` and uses monotonic `Time.get_ticks_usec()` refresh throttling (`Engine.time_scale`-independent).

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

## Measured Self-Overhead

Measured via `res://tests/benchmark_overhead.gd` (`20,000` steady-state `record_frame_time_ms` calls and `500` `get_snapshot()` + `format_snapshot_text()` calls per window size in Linux cloud VM):

| Window Size | `record_frame_time_ms` (`4.6.3` / `4.7.2`) | `get_snapshot()` (`4.6.3` / `4.7.2`) | HUD Format (`4.6.3` / `4.7.2`) | Amortized Total @ 60 FPS, 4 Hz HUD (`4.6.3` / `4.7.2`) |
| ---: | ---: | ---: | ---: | ---: |
| `60` | `1.04 µs` / `0.91 µs` | `65.7 µs` / `63.8 µs` | `46.9 µs` / `49.2 µs` | `8.55 µs` / `8.45 µs` (`0.05%` of `16.67 ms`) |
| `300` *(default)* | `1.03 µs` / `0.90 µs` | `144.9 µs` / `139.9 µs` | `46.9 µs` / `49.8 µs` | `13.82 µs` / `13.55 µs` (`0.08%` of `16.67 ms`) |
| `1000` | `1.06 µs` / `0.95 µs` | `378.0 µs` / `369.0 µs` | `48.4 µs` / `48.5 µs` | `29.48 µs` / `28.79 µs` (`0.18%` of `16.67 ms`) |
| `3600` | `1.02 µs` / `0.92 µs` | `1329.2 µs` / `1222.9 µs` | `49.9 µs` / `48.7 µs` | `92.95 µs` / `85.69 µs` (`0.56%` of `16.67 ms`) |

Independent review measurement (PR #4 round 2, same Linux container before/after, headless, CPU wall time, two runs each; absolute values depend on the machine and are not comparable with the table above): `get_snapshot()` at `fa34969` vs. after the sorted-scratch optimization — `w=300`: `65–70 µs` → `27–36 µs`; `w=1000`: `160–179 µs` → `42–55 µs`; `w=3600`: `502–586 µs` → `105–123 µs` (`4.6.3` and `4.7.2`). `record_frame_time_ms` is unchanged (`~0.4–0.8 µs`).

## Running the Standalone Demo, Benchmarks, and Tests

From the repository root (after running `bash tools/setup_environment.sh`):

```bash
# Run the deterministic GDScript unit & SceneTree integration suite (162 assertions, unthrottled)
godot-4.6.3 --headless --path perf_monitor --editor --import
godot-4.6.3 --headless --path perf_monitor --script res://tests/test_perf_monitor.gd -- --expect-renderer=dummy
godot-4.7.2 --headless --path perf_monitor --script res://tests/test_perf_monitor.gd -- --expect-renderer=dummy

# Run the self-overhead microbenchmark across window sizes (60, 300, 1000, 3600)
godot-4.6.3 --headless --path perf_monitor --script res://tests/benchmark_overhead.gd
godot-4.7.2 --headless --path perf_monitor --script res://tests/benchmark_overhead.gd

# Run the automated multi-engine + Xvfb (gl_compatibility & forward_plus) runner
elysium-python tools/run_perf_monitor_tests.py --godot godot-4.6.3 --godot godot-4.7.2 --xvfb --output evidence/perf-run
```

> **Note on Software Rendering:** `Xvfb` runs use Mesa `llvmpipe` (OpenGL Compatibility) and `Lavapipe` (Vulkan Forward+) solely to verify rendering code paths, active renderer matching (no silent fallback), HUD layout, and viewport draw-call plumbing in headless CI/cloud VMs. Software rasterization timings do **not** represent real hardware GPU performance.
