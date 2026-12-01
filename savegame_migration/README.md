# Elysium Savegame & Migration Toolkit

Standalone, MIT-licensed savegame persistence, schema validation, persistent identity resolution, multi-step migration, backup rotation, crash recovery, CLI, and `@tool` Godot 4 editor toolkit (`Godot 4.6.3-stable` and `4.7.2-stable`, typed GDScript & Python 3.10+).

## Key Capabilities

- **Versioned Container & Cross-Language Codec (`1.0.0`):** Strictly separates container `format_version` from payload `schema_version` and per-module `module_versions`. Supports lossless bidirectional round-trips between typed GDScript and Python for `int` (including full signed 64-bit `int64` values beyond IEEE-754 `2^53`), finite `float`, `bool`, `String`, `null`, `Array`, `Dictionary`, `Vector2`, `Vector3`, `Quaternion`, `Color`, `Transform2D`, and `Transform3D` **without** arbitrary object or script deserialization.
- **Deterministic Integrity Verification (`sha256-canonical-v1`):** Canonical JSON serialization with normalized 12-decimal scientific float formatting produces identical SHA-256 digests in Python and GDScript. *(Detects accidental disk/transfer corruption; intentionally not an anti-cheat or cryptographic DRM mechanism.)*
- **Transactional Saves, Rotating Backups & Verified Recovery:** Writes to isolated `.tmp` staging files with `.txn_*.json` journals, performs full read-back & SHA-256 verification prior to atomic rename (`os.replace` / `DirAccess.rename_absolute`), rotates pre-overwrite and pre-migration backups (by count, byte budget, and age), quarantines damaged saves, and blocks accidental overwrites of newer valid saves.
- **Schema Validation, Persistent Identities & Safe Multi-Step Migrations:** Validates required/optional fields, bounds, enums, nested objects, persistent `object_id` uniqueness, and `StableIdentityRegistry` resource aliases/removed-resource policies while preserving unknown mod/extension fields by default. Executes cycle-free, unambiguous `v1 -> v2 -> v3` chains on isolated working copies with intermediate validation at every hop.
- **Modular Multi-Part Saves & Autosave Snapshot Isolation:** Supports generation-sealed multi-module saves (`character`, `inventory`, `world_state`, custom modules) preventing cross-transaction mixing, plus `ElysiumAutosaveScheduler` with deep immutable `duplicate(true)` snapshot capture, cooldowns, deduplication, and manual-save preemption.
- **CLI & Godot `@tool` Editor Integration:** Includes `savegame_migration/savegame_cli.py` (`list`, `inspect`, `validate`, `compare`, `verify`, `backups`, `recover`, `migrate`, `report`) and the read-only **Savegame Analyzer** bottom dock (`addons/elysium_savegame/plugin.cfg`).

## Quick Start

### Python CLI

```bash
# Inspect and verify synthetic demo saves
./savegame_migration/savegame_cli.py inspect --file savegame_migration/godot/demo/sample_saves/v1_legacy_flat.esav.json
./savegame_migration/savegame_cli.py verify --file savegame_migration/godot/demo/sample_saves/v3_modular_current.esav.json

# Dry-run multi-step migration (v1 -> v2 -> v3)
./savegame_migration/savegame_cli.py migrate \
  --input savegame_migration/godot/demo/sample_saves/v1_legacy_flat.esav.json \
  --target-version 3 \
  --dry-run

# Run full automated test & crash-recovery suite and synthetic benchmarks
./tools/run_savegame_tests.py
./tools/run_savegame_benchmark.py --output-dir /tmp/savegame_bench --iterations 10
```

### Typed GDScript (`addons/elysium_savegame`)

```gdscript
var manager := ElysiumSavegameManager.new()
add_child(manager)
manager.configure(ProjectSettings.globalize_path("user://saves"))

var result := manager.save_manual(
    "profile_01",
    "slot_01",
    {"player_name": "Astra", "gold": 250, "spawn": Vector3(12.0, 1.5, -4.0)},
    3,
    "Chapter 1 - Harbor"
)
```

## Documentation Index

- [Architecture, Profiles, Modular Saves & Optional Toolkit Bridges](../docs/savegame_migration/README.md)
- [Container Format, Transactional Saves, Backups & Honest Durability Guarantees](../docs/savegame_migration/FORMAT_TRANSACTIONS_AND_DURABILITY.md)
- [Schema Validation, Persistent Identities, Multi-Step Migrations & Comparator](../docs/savegame_migration/SCHEMA_MIGRATIONS_AND_IDENTITIES.md)
- [CLI Reference, Editor Analyzer Dock, Benchmarks & Troubleshooting](../docs/savegame_migration/CLI_EDITOR_BENCHMARKS_AND_TROUBLESHOOTING.md)
