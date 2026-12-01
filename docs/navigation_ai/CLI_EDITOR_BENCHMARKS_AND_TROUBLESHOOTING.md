# Editor Plugin & 3D Gizmos, CLI Reference, Benchmarks & Troubleshooting

## 1. Godot `@tool` Editor Plugin & 3D Gizmos

Enabling `Elysium Navigation & AI Performance Toolkit` in `Project -> Project Settings -> Plugins` activates two editor tools:

1. **Bottom Dock (`Navigation & AI` / `ElysiumNavigationEditorPanel`):**
   - Explicitly displays `MODE: STATIC EDITOR CONFIGURATION (No live game attached)` until a running `ElysiumNavigationCoordinator` is attached via `attach_live_coordinator()`, never misrepresenting static inspector settings as live game telemetry.
   - Edits to AI-LOD distances (`lod0_max_dist`, `lod1_max_dist`, `lod2_max_dist`) and scheduler budgets (`max_requests_per_frame`, `soft_cpu_budget_usec`) integrate with Godot's `EditorUndoRedoManager` for full Undo/Redo support.
   - Exports JSON, CSV, and HTML snapshots strictly into `user://`.
2. **3D Viewport Gizmos (`ElysiumNavDebugMarker3D` + `ElysiumNavigationAgentGizmoPlugin`):**
   - Add an `ElysiumNavDebugMarker3D` node to any 3D scene to visualize `agent_radius` (green, or red when `is_stuck_highlighted`), `perception_radius` (blue), `lod0_distance` / `lod1_distance` rings (amber), and `preview_path_local` polylines directly in the 3D editor viewport.

## 2. Python Command-Line Interface (`navigation_ai/navigation_cli.py`)

### Documented Exit Codes

- `0` — Success; configuration valid and all performance/correctness thresholds passed.
- `1` — Threshold breach (`--max-frame-p95-usec`, `--max-unwanted-stuck`, `--fail-on-warnings`) or benchmark comparison regression (`frame_p95_regression`, `gameplay_movement_dropped`, `stuck_agents_increased`).
- `2` — Invalid CLI flags, missing input file, path traversal / symlink / Windows reserved filename security violation, resource limit error, or unavailable Godot binary.

### Subcommand Reference

```bash
# 1. Execute controlled A-E benchmarks inside a real Godot 4 process
./navigation_ai/navigation_cli.py benchmark \
  --godot godot-4.6.3 \
  --agents 25,100,250,500,1000 \
  --modes A,B,C,D,E \
  --warmup-frames 6 \
  --measured-frames 20 \
  --seed 42 \
  --output-dir /tmp/nav_bench

# 2. Validate untrusted external JSON configuration
./navigation_ai/navigation_cli.py validate-config --config path/to/config.json

# 3. Analyze benchmark/diagnostic JSON with CI thresholds
./navigation_ai/navigation_cli.py analyze \
  --input /tmp/nav_bench/navigation_benchmark_raw.json \
  --max-frame-p95-usec 50000 \
  --max-unwanted-stuck 0

# 4. Compare two benchmark runs (verifies BOTH CPU P95 AND movement retention!)
./navigation_ai/navigation_cli.py compare \
  --baseline /tmp/nav_bench_prev/navigation_benchmark_raw.json \
  --candidate /tmp/nav_bench/navigation_benchmark_raw.json \
  --max-p95-regression-pct 25.0 \
  --min-distance-retention 0.70

# 5. Export JSON, formula-escaped CSV, and CSP-hardened standalone HTML reports
./navigation_ai/navigation_cli.py report \
  --input /tmp/nav_bench/navigation_benchmark_raw.json \
  --output-dir /tmp/nav_reports \
  --formats json,csv,html
```

## 3. Reproducible Benchmark Methodology (Configurations A–E)

`godot_benchmark_runner.gd` runs inside an actual `godot-4.6.3` or `godot-4.7.2` engine instance on the synthetic 3D multi-region/chokepoint/mezzanine world (`ElysiumSyntheticNavWorld3D`). Engine startup, navmesh synchronization (`iter >= 2`), and `--warmup-frames` are excluded before resetting counters and timing `--measured-frames` via `Time.get_ticks_usec()`:

- **Mode A (`A`):** Unbudgeted synchronized periodic `NavigationServer3D.map_get_path()` spikes + linear $O(N)$ neighbor scans without AI-LOD.
- **Mode B (`B`):** Budgeted `ElysiumPathfindingScheduler` + smart refresh thresholds (no AI-LOD, linear neighbor scan).
- **Mode C (`C`):** Budgeted scheduler + `ElysiumAILodController` + frame-sliced `ElysiumAISimulationScheduler` (linear neighbor scan).
- **Mode D (`D`):** Budgeted scheduler + AI-LOD + `ElysiumSpatialIndex3D` $O(k)$ neighbor queries.
- **Mode E (`E`):** Mode D + `ElysiumPathCache` + `ElysiumCrowdManager` goal distribution.

> [!IMPORTANT]
> **Correctness-Verified Benchmarking:** Every run records `total_distance_moved_m`, `goals_reached_in_window`, `successful_path_computations`, `remaining_queue_size`, `max_request_wait_usec`, `unwanted_stuck_agents`, and `simulation_tasks_executed`. `navigation compare` fails with `gameplay_movement_dropped` if a candidate achieves lower CPU time by failing to move agents. All CI numbers are measured under Linux headless / software `Xvfb` (`llvmpipe`/`Lavapipe`); no hardware GPU, VRAM, or display FPS claims are made.

## 4. CI Integration & Known Limitations

- **GitHub Actions Workflow (`.github/workflows/navigation-ai-ci.yml`):**
  - `Ubuntu 24.04`: Runs `ruff`, `mypy --strict`, `gdformat`, `gdlint`, `shellcheck`, `actionlint`, `yamllint -s`, `markdownlint-cli2`, full multi-engine tests on `godot-4.6.3` and `godot-4.7.2` (`headless`, `Xvfb gl_compatibility`, `Xvfb forward_plus` with active renderer verification and `1,000`-cycle stress checks), plus real Godot A–E benchmark smoke runs.
  - `Windows`: Runs Python config/limit/security validation, Windows reserved-name/path checks, spatial-vs-linear verification, comparator, and CLI tests natively on `windows-latest` *(Godot engine binaries are executed on the Linux job; hardware GPU and macOS runs are not executed in CI)*.
- **Troubleshooting:**
  - `navigation_not_ready`: Wait for 2–3 physics frames after registering a new map + region (or call `world_manager.force_synchronize_map(map_id)` during loading screens).
  - `soft_budget_overrun`: A single complex `NavigationServer3D` polygon query exceeded `soft_cpu_budget_usec`; simplify overly dense navmesh polygons or partition distant regions into separate maps.
  - `agent_recovery_exhausted`: An agent's goal lies on a disconnected navmesh island (e.g., behind a closed gate); listen to `recovery.recovery_exhausted` to switch the NPC's high-level AI task.
