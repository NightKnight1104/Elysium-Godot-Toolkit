# CLI Reference, Editor Dock, Stress/Perf Testing, CI & Troubleshooting

## 1. `gameplay-test` CLI Reference

Entrypoint: `./gameplay_testing/gameplay_test_cli.py <subcommand> [options]`

| Subcommand | Executes Godot? | Description |
| --- | --- | --- |
| `discover` | **Never** (Pure Python) | Discover and list `*.json` scenarios filtered by `--tag` or `--filter`. |
| `validate` | **Never** (Pure Python) | Validate scenario schema, dependencies, scene paths, and `--allowed-actions-file`. |
| `run` | Yes (`--allow-project-execution`) | Run gameplay scenarios (or `--two-process-persistence`) and emit JSON/JUnit/CSV/HTML reports. |
| `replay` | Optional (`--inspect-only` is Pure Python) | Inspect or deterministically replay a `.repro.json` failure bundle. |
| `compare` | **Never** (Pure Python) | Compare `--baseline` vs `--candidate` JSON reports and flag regressions. |
| `stress` | Yes (`--allow-project-execution`) | Run `--iterations` (`100` / `1000`) transition loops and verify zero resource/node leaks. |
| `report` | **Never** (Pure Python) | Convert an existing suite JSON report into JSON, JUnit XML, CSV, and/or HTML. |
| `flaky` | Yes (`--allow-project-execution`) | Run `--runs` multi-seed or fixed-seed iterations and flag `FLAKY` scenarios. |

### Exit Codes

- `0`: All executed checks passed (`suite_passed == true`, non-empty, non-aborted, zero regressions/flakes).
- `1`: Test assertion failure (`FAIL`, `XPASS`), regression detected, or flaky scenario detected.
- `2`: Security refusal (`execution_not_authorized`, `unowned_profile_directory_refused`, `prohibited_step_type`), validation error, or crashed/missing runner output.
- `3`: Active renderer mismatch (`--strict-renderer-check` detected fallback away from `--rendering-method`).
- `124`: Godot subprocess exceeded `--timeout` and was terminated (`TIMEOUT`).

## 2. Opt-In Intentional Bug Mutators in the Demo Project

The 3D demo (`gameplay_testing/godot/demo/`) ships clean by default and exposes 7 opt-in bug mutators via `--mutator <name>` to prove the toolkit catches real gameplay defects:

1. `double_reward` — grants quest gold/reward twice (`01_e2e_rpg_journey` fails `single_reward_grant`).
2. `item_duplication` — deposits item to chest without removing from inventory (`03_inventory_storage_conservation` fails `disjoint_sets`).
3. `item_loss` — removes item from chest without adding to inventory (`03_inventory_storage_conservation` fails `contains`).
4. `leaked_orphan_node` — allocates an unparented `Node3D` during scene transition (`teardown_leak_check` fails `leaked_orphan_nodes > 0`).
5. `unresponsive_input` — drops simulated movement and pause-menu input (`05_ui_menu_input_and_save_reload` fails).
6. `invalid_state_transition` — transitions `DEAD -> COMBAT` instead of `ALIVE` (`02_combat_death_respawn` fails).
7. `corrupted_save` — tampers with `.sav.json` payload after write (`05_ui_menu_input_and_save_reload` fails SHA-256 check).

## 3. Godot `@tool` EditorPlugin (`Gameplay Testing` Dock)

Enabling `res://addons/elysium_gameplay_testing/plugin.cfg` adds a **Gameplay Testing** bottom-panel dock (`ElysiumGameplayTestEditorPanel`):

- **Zero Auto-Execution:** Opening the project or activating the plugin never runs gameplay scenarios automatically.
- **Explicit Capability Notice:** Clearly distinguishes **Static Inspector Safe** in-editor browsing (`load_scenarios_from_dir_static`, `inspect_repro_bundle`) from **Isolated Subprocess Execution** (`gameplay-test run --allow-project-execution`).
- **Undo/Redo Support:** Scenario skip-reason and metadata edits route through `EditorUndoRedoManager` (`apply_skip_reason_with_undo`).

## 4. Stress Testing & Performance Assertions

- **`StressTestRunner` (`./tools/run_gameplay_stress_tests.py --iterations 1000`):** Executes 100 and 1,000 rapid scene switches, transient entity spawns/despawns, inventory/chest transfers, UI menu toggles, and save/load cycles while verifying `leaked_orphan_nodes == 0`, `leaked_host_children == 0`, and `leaked_signal_bindings == 0`.
- **`PerformanceAssertions`:** Records monotonic `Time.get_ticks_usec()` CPU durations, discards configurable `warmup_samples` (default `5`), computes `min`, `median`, `p95`, `p99`, `max`, and `mean`, and explicitly sets `"gpu_measured": false` unless an external GPU profiler is attached.

## 5. CI Integration (`Ubuntu 24.04` & `Windows`)

`.github/workflows/gameplay-testing-ci.yml` validates every push/PR touching `gameplay_testing/`:

1. **Static & Lint Gate (`ubuntu-24.04`):** `gdformat`, `gdlint`, `ruff`, `mypy --strict`, `shellcheck`, `yamllint`, `markdownlint-cli2`, `actionlint`, `unittest` compatibility, and pure-Python `discover`/`validate`.
2. **Linux Multi-Engine Matrix (`godot-4.6.3` & `godot-4.7.2`):** Headless E2E, two-process restart persistence, all 7 bug mutators, flaky detector, timeout/crash/renderer checks, `xvfb-run` windowed `gl_compatibility` & `forward_plus` pixel capture, 100 & 1,000-cycle stress tests, and uploaded JUnit/HTML report artifacts.
3. **Windows NTFS Smoke & Persistence (`windows-latest`):** Official `Godot_v4.6.3-stable_win64_console.exe` running the full `pytest` suite (including real two-process Windows restart persistence and reserved-name checks) + 100-cycle stress verification.

## 6. Determinism Boundaries, Limitations & Troubleshooting

- **Determinism Scope:** Fixed seeds (`DeterministicExecutionController.apply_seed`) make RNG streams, scenario ordering, and discrete tick/step sequences deterministic. Multithreaded physics, shader compilation stalls, and OS scheduling jitter are **not** bit-identical across hardware; use `assert_approx`, `assert_distance_3d_lte`, and `poll_until` instead of exact frame-time equality.
- **`execution_not_authorized` (Exit Code 2):** Add `--allow-project-execution` when running trusted projects via `run`, `replay`, `stress`, or `flaky`.
- **`unowned_profile_directory_refused` (Exit Code 2):** Point `--profile-dir` to a fresh or empty path, never an existing user-save directory.
- **`headless_or_dummy_renderer_has_no_real_pixels`:** Headless Godot uses the dummy rasterizer; wrap the command in `xvfb-run -a` with `--windowed --rendering-method gl_compatibility` (or `forward_plus` with Lavapipe) to capture real viewport pixels.
