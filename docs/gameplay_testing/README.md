# Automated Gameplay Testing Toolkit — Architecture & Integration Guide

## 1. Purpose & Design Philosophy

The **Elysium Automated Gameplay Testing Toolkit** verifies end-to-end playable workflows in Godot `4.6.3-stable` and `4.7.2-stable` projects—spanning RPGs, open-world games, action-adventures, and simulations—without coupling to any specific scene hierarchy, entity framework, or mandatory singleton.

Core architectural principles:

1. **Zero Mandatory Autoloads:** Every runtime class is instantiated explicitly (`RefCounted` or `@tool` `Control`). Games may wire their own state providers and action callbacks via `Callable`s.
2. **Strict Separation of Static Inspection vs. Subprocess Execution:** Discovering and validating `.json` scenarios uses pure-Python static parsing and never invokes Godot. Actual gameplay execution runs in an explicitly authorized (`--allow-project-execution`), isolated Godot OS process.
3. **Truthful Test Accounting:** `PASS`, `FAIL`, `ERROR`, `TIMEOUT`, `SKIP`, `XFAIL`, and `XPASS` are tracked distinctly. Crashed, timed-out, aborted, empty, or skipped-only test suites never report green.
4. **Real OS Process-Restart Persistence:** Save/load E2E verification executes across two separate OS process invocations so leftover static/singleton memory cannot mask missing serialization fields.

## 2. Directory Layout

```text
gameplay_testing/
├── README.md
├── __init__.py
├── gameplay_test_cli.py
├── python/
│   ├── __init__.py
│   ├── security_and_scenarios.py    # Static parser, schema/path/XXE/CSV/HTML security guards
│   ├── process_and_isolation.py     # Sentinel profile sandbox & Godot OS subprocess manager
│   ├── flaky_and_regression.py      # Multi-seed FlakyTestDetector & RegressionRunComparator
│   ├── report_generator.py          # JSON, JUnit XML, CSV & CSP HTML report writers
│   └── cli.py                       # 8-subcommand `gameplay-test` CLI implementation
└── godot/
    ├── project.godot                # Standalone demo & verification project
    ├── addons/elysium_gameplay_testing/
    │   ├── plugin.cfg
    │   ├── plugin.gd                        # @tool EditorPlugin (zero auto-execution on open)
    │   ├── gameplay_test_editor_panel.gd    # Bottom-panel dock with EditorUndoRedoManager
    │   ├── gameplay_test_runner.gd          # Suite/scenario runner, retries & XFAIL/XPASS
    │   ├── scenario_and_context.gd          # ScenarioBuilder, registry & GameplayTestContext
    │   ├── state_assertion_engine.gd        # 15+ typed & declarative state assertions
    │   ├── event_assertion_engine.gd        # Condition-based waits, signal watcher & cleanup
    │   ├── input_simulation_controller.gd   # Key/mouse/action/joypad sim & teardown release
    │   ├── gameplay_action_adapter.gd       # 13-domain pluggable gameplay action registry
    │   ├── scene_and_determinism.gd         # Seeded RNG, scene switching & leak detection
    │   ├── profile_and_save_testing.gd      # Sentinel isolator, SHA-256 saves & v1->v2 migration
    │   ├── failure_and_regression.gd        # Redacted .repro.json recorder & bug registry
    │   └── ui_stress_and_perf.gd            # 3-tier UI helper, stress runner & CPU P95/P99
    └── demo/
        ├── zone_controller.gd
        ├── zone_a_courtyard.tscn            # 3D Zone A scene with NPC, enemy, chest & HUD
        ├── zone_b_vault.tscn                # 3D Zone B vault scene for portal & restart tests
        ├── demo_game_world.gd               # 15-step RPG logic + 7 opt-in bug mutators
        ├── demo_unit_checks.gd              # In-engine component & canary safety checks
        ├── demo_e2e_harness.gd              # SceneTree harness (suite, 2-proc, stress)
        └── scenarios/*.json                 # 7 declarative E2E, XFAIL & SKIP scenarios
```

## 3. Optional Bridges to Sibling Elysium Toolkits

Each bridge is duck-typed (`Variant = null` by default) so `addons/elysium_gameplay_testing` works 100% standalone:

| Sibling Toolkit | Optional Hook Property | Purpose |
| --- | --- | --- |
| **Package 01 — Performance & Telemetry** | `PerformanceAssertions.external_perf_monitor` | Attach real viewport/GPU frame monitors alongside built-in monotonic CPU frame/step percentiles. |
| **Package 02 — Visual Regression** | `UITestHelper.external_visual_comparator` | Compare captured `ViewportTexture` images (`TIER_RENDERED_PIXELS`) against reference golden PNGs. |
| **Package 06 — Savegame & Migration** | `SavegameTestAdapter.external_save_driver` | Delegate `save_state` / `load_state` to production `SaveContainerIO` & `MigrationPipeline` containers. |
| **Package 07 — Navigation & AI** | `StateAssertionEngine.assert_freed_npc_no_pending_tasks` | Assert despawned NPCs leave zero queued navigation/AI tasks across zone transitions. |

## 4. Installation in Existing Games

1. Copy `gameplay_testing/godot/addons/elysium_gameplay_testing/` into `<your_project>/addons/elysium_gameplay_testing/`.
2. Create a lightweight `SceneTree` test harness script (modeled on `demo/demo_e2e_harness.gd`) that maps your game's domain actions onto `ElysiumGameplayActionAdapter` and exposes a state snapshot `Dictionary` via `ctx.state_provider`.
3. Store declarative scenarios in a dedicated folder (for example, `tests/scenarios/*.json`) and run them locally or in CI via `gameplay-test run --allow-project-execution`.
