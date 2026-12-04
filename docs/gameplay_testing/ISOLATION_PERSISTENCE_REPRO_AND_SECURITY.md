# Profile Isolation, Cross-Process Persistence, Repro Bundles & Security

## 1. Mandatory Test-Profile Isolation (`.elysium_test_profile_owner.json`)

Automated gameplay tests must **never** overwrite, corrupt, or delete real player savegames or developer editor settings. Both `IsolatedTestProfileDir` (Python) and `ElysiumProfileAndSaveTesting.TestProfileIsolator` (GDScript) enforce strict directory ownership:

1. **Ownership Sentinel:** Initialization succeeds **only** if the target directory does not yet exist, is completely empty, or already contains a valid `.elysium_test_profile_owner.json` with `"owner": "elysium_gameplay_testing"`.
2. **Hard Refusal on Foreign Directories:** Pointing `--profile-dir` at a non-empty folder without `.elysium_test_profile_owner.json` immediately fails with `unowned_profile_directory_refused` before writing or deleting a single byte.
3. **OS User-Data Redirection:** `IsolatedTestProfileDir.build_isolated_os_env()` redirects `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `APPDATA`, `LOCALAPPDATA`, and `ELYSIUM_TEST_PROFILE_ROOT` inside the isolated sandbox so even direct `user://` accesses stay contained.

## 2. Real Two-Process OS Restart Persistence Verification

Testing `save()` followed immediately by `load()` inside the **same** Godot OS process can hide severe bugs when state accidentally survives in Autoload variables, static script fields, or cached `Resource` instances.

Passing `--two-process-persistence` to `gameplay-test run` executes `GodotTestProcessManager.run_two_process_persistence_test()`:

1. **Process #1 (`--mode=persistence_phase1`):** Boots Godot with unique `ELYSIUM_PROCESS_INSTANCE_ID`, plays the 15-step RPG flow across `ZoneACourtyard` and `ZoneBVault`, writes `slot_01.sav.json` (with SHA-256 payload digest), writes secondary profile & legacy `v1.0` fixtures, and **terminates the OS process completely**.
2. **Process #2 (`--mode=persistence_phase2`):** Spawns a brand-new Godot OS process, verifies `phase_2_instance_id != phase_1_instance_id`, loads `slot_01.sav.json` from disk, compares all persisted coordinates, attributes, inventory, equipment, storage containers, quests, and defeated/looted world IDs, verifies multi-profile isolation (`profile_beta` vs `e2e_hero`), migrates `v1.0 -> v2.0` legacy test saves, verifies corrupted primary saves fail SHA-256 verification and recover from `.sav.bak.json`, and continues gameplay post-load.

## 3. Sanitized Failure Reproduction Bundles & Replay

When any scenario ends in `FAIL`, `ERROR`, `TIMEOUT`, or `XPASS`, `FailureReproductionRecorder` writes `<scenario_id>_attempt<N>.repro.json` inside `<profile_root>/repro_bundles/`:

- **Captured Diagnostics:** `scenario_id`, `failed_step_id`, `status`, `message`, `seed`, `engine_info` (`godot_version`, `os_name`, `display_driver`, `rendering_method`), `scenario_snapshot`, `state_snapshot`, bounded `input_trace` & `event_trace` (last 128 entries), `engine_logs` (last 64 lines), and optional viewport screenshot PNG.
- **Zero-Secret Sanitization:** Host environment variables (`OS.get_environment()`) are **never** serialized. Keys containing `token`, `secret`, `password`, `passwd`, `apikey`, `api_key`, `auth`, or `credential` are redacted to `"<REDACTED>"`, and `$HOME` paths are scrubbed to `"<USER_HOME>"`.
- **Resource Caps:** Capped at `max_bundles = 25` and `max_bundle_bytes = 2 MiB` per run.
- **Inspection & Deterministic Replay:**

```bash
# Inspect failure metadata purely in Python without launching Godot
./gameplay_testing/gameplay_test_cli.py replay \
  --bundle /path/to/01_e2e_rpg_journey_attempt1.repro.json \
  --inspect-only

# Deterministically replay the exact scenario + seed in an isolated Godot process
./gameplay_testing/gameplay_test_cli.py replay \
  --allow-project-execution \
  --godot-bin godot-4.6.3 \
  --project-dir gameplay_testing/godot \
  --bundle /path/to/01_e2e_rpg_journey_attempt1.repro.json
```

## 4. Regression Tracking & Flaky Test Detection

- **`RegressionTestRegistry` & `gameplay-test compare`:** Maps bug IDs (`BUG-101`, component, priority `P0..P3`) to scenario IDs and compares baseline vs. candidate suite JSON reports (`newly_failing`, `newly_fixed`, `still_failing`, `timing_deltas`), exiting `1` if any regression occurs.
- **`FlakyTestDetector` & `gameplay-test flaky`:** Executes `N` runs across varied or fixed seeds. Classifies each scenario as `STABLE_PASS`, `DETERMINISTIC_FAIL`, or `FLAKY`. **Never masks intermittent failures:** `initial_failure` and every individual attempt outcome are preserved verbatim, and any `FLAKY` scenario causes a non-zero exit code (`1`).

## 5. Security Architecture & Trust Boundaries

1. **Godot Is Not a Sandbox:** Launching Godot on a project executes `project.godot` Autoloads, `@tool` `EditorPlugin`s, and `static func _static_init()` blocks. Therefore:
   - `discover`, `validate`, `compare`, `report`, and `replay --inspect-only` run **100% in pure Python** and never invoke Godot.
   - `run`, `replay` (live), `stress`, and `flaky` require explicit `--allow-project-execution` and invoke `subprocess.Popen` with list arguments only (`shell=False`).
2. **Untrusted Input Hardening:**
   - **JSON:** Enforces byte size (`4 MiB`), nesting depth (`24`), duplicate-key rejection, and `NaN`/`Infinity` rejection.
   - **JUnit XML:** Scans the **entire UTF-8 document buffer** for `<!DOCTYPE` and `<!ENTITY` before `ElementTree.fromstring` to block XXE and Billion Laughs DTD attacks regardless of XML preamble padding.
   - **CSV & HTML:** Prefixes formula-triggering cells (`=`, `+`, `-`, `@`, `\t`, `\r`) with `'` and embeds `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src data:;` with full HTML entity escaping.
   - **Paths & Symlinks:** Rejects traversal (`..`), Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`), and symlinks **within** workspace roots while tolerating OS-managed ancestor symlinks above temporary directories.
