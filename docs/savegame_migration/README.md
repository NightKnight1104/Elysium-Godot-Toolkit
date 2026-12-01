# Savegame & Migration Toolkit — Architecture & Integration Guide

## 1. Purpose & Design Principles

Long-lived Godot 4 games evolve across alpha, beta, release patches, DLCs, and community mods. Naive `ResourceLoader.load()` or unversioned `JSON` dumps fail under interrupted writes, silently lose player progress during schema refactors, or expose arbitrary script deserialization vectors (`Resource` / `GDScript` injection).

The **Elysium Savegame & Migration Toolkit** provides a standalone, genre-agnostic persistence layer built around five engineering invariants:

1. **Zero Arbitrary Code Execution:** Savegames are untrusted external data. Only pure structured JSON primitives and an explicit allowlist of seven value tags (`int64`, `Vector2`, `Vector3`, `Quaternion`, `Color`, `Transform2D`, `Transform3D`) are ever decoded.
2. **Strict Separation of Versions:** Container framing (`format_version: "1.0.0"`) is decoupled from game-domain `schema_version` (`1`, `2`, `3`, ...) and per-module `module_versions`.
3. **Never Overwrite Live Saves Directly:** Every save stages to a unique temporary file, writes a `.txn_*.json` journal, re-parses and verifies the staged SHA-256 digest, rotates backups of the prior valid generation, and publishes via atomic rename.
4. **Isolated Multi-Step Migrations:** `v1 -> v2 -> v3` chains execute on deep copies, validate every intermediate hop against its target schema, and never touch the on-disk slot if any hop fails.
5. **Immutable Gameplay Snapshots:** `ElysiumAutosaveScheduler` captures a deep `duplicate(true)` snapshot at enqueue time so live frame mutations cannot race background or deferred serialization.

## 2. Architecture Overview

```mermaid
flowchart TD
    Game["Gameplay State / Scene Nodes"] -->|"duplicate(true) snapshot"| Sched["ElysiumAutosaveScheduler"]
    Game -->|"save_manual / save_quick"| Mgr["ElysiumSavegameManager"]
    Sched --> Mgr
    Mgr --> Val["Schema & StableIdentity Validator"]
    Mgr --> Mig["MigrationRegistry & Executor (v1 -> v2 -> v3)"]
    Mgr --> Store["Transactional Storage & Single-Writer Lock"]
    Store -->|"1. Pre-overwrite backup"| Bak["Rotating Backups & Quarantine"]
    Store -->|"2. Write .tmp + .txn journal"| Tmp["Staged Temp File"]
    Tmp -->|"3. Read-back & sha256-canonical-v1 check"| Ver["Integrity Verifier"]
    Ver -->|"4. Atomic os.replace / rename_absolute"| Live["Committed Slot (.esav.json)"]
    CLI["Python CLI (savegame_cli.py)"] --> Live
    Dock["Godot @tool Savegame Analyzer Dock"] -->|"Read-only inspect / dry-run / diff"| Live
```

## 3. Repository Layout

- `savegame_migration/python/`
  - `safety_and_limits.py` — `SaveLimits`, cross-OS path/reserved-name/symlink guards, CSV/HTML escaping.
  - `format_codec.py` — Strict duplicate-key-rejecting JSON parser, 64-bit `int64` & Godot struct codecs, `sha256-canonical-v1`.
  - `schema_and_identities.py` — `SaveSchemaValidator` and `StableIdentityRegistry` (aliases & removed-resource policies).
  - `storage_and_backups.py` — `SavegameStorageManager`, fault-injection hooks, modular multi-part saves, backups, and verified recovery.
  - `migrations_and_diff.py` — `MigrationRegistry`, `MigrationExecutor`, `compare_savegames`, and synthetic `v1`/`v2`/`v3` reference schemas.
  - `cli.py` & `benchmark_runner.py` — 9-subcommand CLI and reproducible synthetic benchmark runner.
- `savegame_migration/godot/`
  - `addons/elysium_savegame/` — Native typed GDScript runtime & `@tool` **Savegame Analyzer** `EditorPlugin`.
  - `demo/` — Synthetic 3-schema (`v1`, `v2`, `v3`) + damaged-fixture demonstration project.
  - `tests/test_savegame_godot.gd` — Multi-engine (`4.6.3` & `4.7.2`) cross-language & renderer verification suite.

## 4. Profiles, Slots & Display-Name Stability

Save data is organized under `<save_root>/profiles/<profile_id>/`:

- `profile_meta.json` — Profile metadata (`profile_id`, `display_name`, timestamps, custom metadata).
- `slots/<slot_id>.esav.json` — Monolithic save slots (`manual`, `autosave`, `quicksave`).
- `slots/<slot_id>.manifest.esav.json` & `<slot_id>.mod.<module_id>.esav.json` — Generation-sealed modular multi-part saves.
- `backups/<slot_id>/bak_g<gen>_<reason>_<ns>.esav.json` — Rotating verified backups.
- `quarantine/` — Automatically preserved copies of damaged files prior to recovery or overwrite.
- `archive/` — Explicitly archived slots (`confirm_archive=True`).

Renaming a slot via `rename_slot_display_name()` updates only the human-readable `display_name` field inside the container; `profile_id` and `slot_id` remain immutable filesystem-safe ASCII identifiers (`[A-Za-z0-9][A-Za-z0-9_-]{0,63}`, excluding Windows reserved names `CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`).

## 5. Modular Multi-Part Saves & Consistency Model

Large open-world games can partition state across independent modules (e.g., `character`, `inventory`, `world_state`, `chunk_states`, `quests`, `settings`, or third-party mod modules):

1. Every module part is written to `<slot_id>.mod.<module_id>.esav.json.tmp.gen<N>` with identical `transaction_generation = N` and its own `sha256-canonical-v1`.
2. A coordinator manifest (`<slot_id>.manifest.esav.json`) records `transaction_generation = N`, `module_versions`, and `module_digests` (`{module_id: sha256}`).
3. Parts are atomically replaced first, followed by the manifest.
4. On `load_modular_slot()`, callers can load **all** modules or a **selective subset** (`selected_modules=["character", "world_state"]`), and the loader enforces that every loaded part matches both `manifest.transaction_generation` and `manifest.module_digests[module_id]`. Mixing parts from different generations raises `SavegameCorruptionError("modular_generation_mismatch")`.
5. When `partial_update=True`, untouched existing modules (including unknown custom mod modules) are carried forward and re-sealed under generation `N` so the slot remains generation-consistent.

## 6. Autosave Scheduler & Snapshot Isolation

`ElysiumAutosaveScheduler` (`autosave_scheduler.gd`) coordinates background-safe persistence without race conditions:

- **Immediate Deep Snapshot:** `enqueue_manual_save()` and `request_event_autosave()` immediately clone the passed `Dictionary` via `payload.duplicate(true)` before returning to gameplay code. Subsequent gameplay mutations in the same frame cannot corrupt queued data.
- **Manual Preemption & Cooldown:** Manual saves push to the head of the queue (`priority = 100`) and bypass `min_cooldown_sec`. Autosaves respect `min_cooldown_sec` and deduplicate in-place (`deduplicated_updated_snapshot`) when multiple events fire for the same `(profile_id, slot_id)` before cooldown expires.
- **Clean Shutdown:** `flush_and_shutdown(storage)` sets `_shutting_down = true`, commits any pending manual saves synchronously, and discards unstarted speculative autosave timers cleanly on `_exit_tree()`.

## 7. Optional Ecosystem Interfaces (Loose Coupling)

The toolkit has **zero hard dependencies** on other modules, while exposing clean dictionary/JSON contracts for optional integration:

- **World Streaming & LOD Toolkit:** Persist per-chunk delta dictionaries inside `world_state.chunk_states` (monolithic) or dedicated `chunk_<x>_<z>` module parts via `save_modular_slot(..., selected_modules=...)`.
- **Performance Monitor Toolkit:** `ElysiumSavegameDiagnostics.to_performance_monitor_payload()` exports `save_cpu_last_ms`, `save_io_last_ms`, `load_cpu_last_ms`, and `load_io_last_ms` as plain numeric metrics consumable by any frame-time profiler without importing profiler classes.
- **Asset Pipeline & Validation Toolkit:** Feed verified asset catalog IDs into `StableIdentityRegistry.register_resource(resource_id, canonical_path, category)` to detect broken or unindexed asset references in player saves during CI.
- **Visual Regression Toolkit:** Load deterministic `.esav.json` fixtures (`SOURCE_DATE_EPOCH` / fixed `FIXED_TS`) before rendering golden scenes to guarantee identical world/character state across regression runs.
