# Elysium Automated Gameplay Testing Toolkit for Godot 4

A standalone, MIT-licensed automated gameplay, integration, end-to-end (E2E), cross-process persistence, regression, flaky-detection, and stress testing framework for **Godot 4.6.3-stable** and **Godot 4.7.2-stable**.

Unlike isolated unit-test runners, this toolkit verifies **complete playable gameplay loops**—player spawning, simulated input, NPC dialogue, quest progression, combat, loot/equipment conservation, scene transitions, UI menus, and **save/load persistence across actual OS process restarts**—without requiring mandatory autoload singletons or imposing a specific game architecture.

## Key Capabilities

- **Zero Mandatory Singletons:** Every GDScript component (`ElysiumGameplayTestRunner`, `ElysiumScenarioAndContext`, `ElysiumInputSimulationController`, `ElysiumGameplayActionAdapter`, `ElysiumStateAssertionEngine`, `ElysiumEventAssertionEngine`, `ElysiumSceneAndDeterminism`, `ElysiumProfileAndSaveTesting`, `ElysiumFailureAndRegression`, `ElysiumUIStressAndPerf`) is a standalone `RefCounted` or `@tool` `Control` class.
- **Explicit Outcome Semantics:** Distinguishes `PASS`, `FAIL`, `ERROR`, `TIMEOUT`, `SKIP`, `XFAIL`, and `XPASS`. Aborted, crashed, empty, or skipped-only runs **never** pass as green.
- **Static Discovery vs. Authorized Execution:** `gameplay-test discover` and `gameplay-test validate` are **100% pure-Python static** commands that never launch Godot or execute untrusted GDScript, autoloads, `EditorPlugin`s, or `static func _static_init()`. Running Godot requires explicit `--allow-project-execution`.
- **Sentinel-Guarded Profile Isolation:** Refuses to write to or clean up any non-empty directory lacking `.elysium_test_profile_owner.json` (`owner == "elysium_gameplay_testing"`), and redirects `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `APPDATA`, and `LOCALAPPDATA` into an isolated test sandbox.
- **Real Two-Process Persistence Verification:** Orchestrates Phase 1 (play + save + exit Godot OS process) followed by Phase 2 (fresh Godot OS process + load + assert + continue gameplay), catching in-memory singleton illusions that single-process save round-trips miss.
- **Sanitized Failure Bundles, Flaky Detection & Multi-Format Reports:** Emits redacted `.repro.json` bundles (zero host env vars or secrets), detects seed/timing flakiness without masking `initial_failure`, runs 100 and 1,000-cycle leak/stress loops, and exports JSON, XXE-hardened JUnit XML, formula-safe CSV, and CSP-hardened HTML reports.

## 5-Minute Quickstart

### 1. Copy the Addon into Any Godot 4 Project

Copy `gameplay_testing/godot/addons/elysium_gameplay_testing/` into your project's `res://addons/elysium_gameplay_testing/` folder and optionally enable **Elysium Gameplay Testing Toolkit** under **Project -> Project Settings -> Plugins**.

### 2. Discover & Validate Scenarios Statically (Zero Code Execution)

```bash
./gameplay_testing/gameplay_test_cli.py discover \
  --scenarios-dir gameplay_testing/godot/demo/scenarios

./gameplay_testing/gameplay_test_cli.py validate \
  --path gameplay_testing/godot/demo/scenarios
```

### 3. Run E2E Gameplay Suite, Cross-Process Persistence & Stress Tests

```bash
# Execute the E2E suite in an isolated test profile and emit all 4 report formats
./gameplay_testing/gameplay_test_cli.py run \
  --allow-project-execution \
  --godot-bin godot-4.6.3 \
  --project-dir gameplay_testing/godot \
  --json-out /tmp/gptest/report.json \
  --junit-out /tmp/gptest/junit.xml \
  --csv-out /tmp/gptest/report.csv \
  --html-out /tmp/gptest/report.html

# Verify savegame persistence across two distinct Godot OS processes
./gameplay_testing/gameplay_test_cli.py run \
  --allow-project-execution \
  --godot-bin godot-4.6.3 \
  --project-dir gameplay_testing/godot \
  --two-process-persistence

# Run the complete pytest + multi-engine verification & 1,000-cycle stress suite
./tools/run_gameplay_tests.py
./tools/run_gameplay_stress_tests.py --iterations 1000
```

## Documentation Index

- [Architecture & Module Overview](../docs/gameplay_testing/README.md)
- [Scenarios, Input Simulation, Action Adapters & Assertions](../docs/gameplay_testing/SCENARIOS_INPUT_ADAPTERS_AND_ASSERTIONS.md)
- [Profile Isolation, Cross-Process Persistence, Repro Bundles & Security](../docs/gameplay_testing/ISOLATION_PERSISTENCE_REPRO_AND_SECURITY.md)
- [CLI Reference, Editor Dock, Stress/Perf Testing, CI & Troubleshooting](../docs/gameplay_testing/CLI_EDITOR_STRESS_REPORTS_AND_TROUBLESHOOTING.md)

## License

MIT License — part of the public `NightKnight1104/Elysium-Godot-Toolkit` repository.
