# CLI Reference, Editor Analyzer Dock, Benchmarks & Troubleshooting

## 1. Command-Line Interface (`savegame_migration/savegame_cli.py`)

The CLI accepts an optional leading `savegame` token (`./savegame_migration/savegame_cli.py savegame <subcommand>` or `./savegame_migration/savegame_cli.py <subcommand>`).

### Exit Codes

- `0` — Success; all integrity, schema, migration, or comparison checks passed.
- `1` — Savegame corruption, SHA-256 mismatch, schema error, migration failure, or `--fail-on-data-loss` regression.
- `2` — Invalid CLI arguments, missing file, symlink/traversal/reserved-name security block, resource limit breach, or missing `--confirm-write` flag on write operations.

### Subcommands & Examples

```bash
# 1. List profiles and slots (JSON or CSV)
./savegame_migration/savegame_cli.py list --save-root /path/to/saves --format json

# 2. Read-only metadata & integrity inspection
./savegame_migration/savegame_cli.py inspect --file savegame_migration/godot/demo/sample_saves/v2_inventory_vec3.esav.json

# 3. Validate container + payload schema
./savegame_migration/savegame_cli.py validate \
  --file savegame_migration/godot/demo/sample_saves/v3_modular_current.esav.json \
  --use-reference-schemas

# 4. Compare two savegames (optional CI gate on data loss)
./savegame_migration/savegame_cli.py compare \
  --base savegame_migration/godot/demo/sample_saves/v2_inventory_vec3.esav.json \
  --candidate savegame_migration/godot/demo/sample_saves/v3_modular_current.esav.json

# 5. Verify canonical SHA-256 checksum
./savegame_migration/savegame_cli.py verify --file savegame_migration/godot/demo/sample_saves/v1_legacy_flat.esav.json

# 6. Inspect rotating backups and recovery recommendation
./savegame_migration/savegame_cli.py backups --save-root /path/to/saves --profile hero_profile --slot slot_01

# 7. Recover slot from verified backup (requires --dry-run or --confirm-write)
./savegame_migration/savegame_cli.py recover --save-root /path/to/saves --profile hero_profile --slot slot_01 --dry-run

# 8. Migrate savegame to a distinct output file (never overwrites input in-place)
./savegame_migration/savegame_cli.py migrate \
  --input savegame_migration/godot/demo/sample_saves/v1_legacy_flat.esav.json \
  --target-version 3 \
  --output /tmp/migrated_v3.esav.json \
  --confirm-write

# 9. Export JSON, CSV, and offline HTML audit reports
./savegame_migration/savegame_cli.py report --save-root /path/to/saves --output-dir /tmp/savegame_audit
```

## 2. Godot `@tool` Editor Integration (`Savegame Analyzer`)

Enabling `Elysium Savegame & Migration Toolkit` (`Project -> Project Settings -> Plugins`) registers the **Savegame Analyzer** bottom dock (`ElysiumSavegameEditorPanel`):

- **Read-Only Default:** Inspecting files, listing backups, comparing two saves, and running **Dry-Run Migration** previews never mutate on-disk save files.
- **Bounded Payload Preview:** Renders structured `Tree` nodes capped at `MAX_PREVIEW_DEPTH = 8` and `MAX_PREVIEW_NODES = 150` (`[preview truncated safely]`) so multi-megabyte world saves never freeze the Godot editor UI.
- **Safe Report Export:** Exports JSON, CSV (formula-escaped), and HTML (entity-escaped) inspection reports exclusively into `user://` paths.

## 3. Synthetic 3-Schema Demo Project (`savegame_migration/godot/`)

The standalone Godot 4 project demonstrates schema evolution without binary assets or proprietary game dependencies:

- **Schema `v1` (`v1_legacy_flat.esav.json`):** Flat alpha layout (`pos_x`, `pos_y`, `pos_z`, `equipped_weapon_id: "wpn_rusty_sword"`, plus custom mod key `"mod_custom_banner"`).
- **Schema `v2` (`v2_inventory_vec3.esav.json`):** Upgrades coordinates to `Vector3` (`world_position`), computes `xp_total`, and introduces object-ID-tracked `inventory` arrays including retired alpha item `"potion_obsolete_alpha"`.
- **Schema `v3` (`v3_modular_current.esav.json`):** Partitions state into `character`, `inventory`, and `world_state` (`chunk_states`), resolves `"wpn_rusty_sword" -> "item_iron_shortsword"`, and replaces `"potion_obsolete_alpha" -> "item_healing_tonic"`.
- **Damaged Fixtures:** `damaged_truncated.esav.json` and `damaged_bad_checksum.esav.json` demonstrate deterministic corruption detection and recovery.

## 4. Performance Methodology & Synthetic Benchmarks

`./tools/run_savegame_benchmark.py --output-dir <dir> --iterations 12` benchmarks three synthetic entity tiers (`10`, `250`, and `2,000` inventory entities, including `> 2^53` `int64` paths) and reports **median** and **p95** latencies in microseconds across separate stages:

- `cpu_serialize_median_usec` — Domain encoding + canonical `sha256-canonical-v1` + pretty JSON emission.
- `fs_write_io_median_usec` — Journal write + `.tmp` write + `fsync` + read-back verification + atomic `os.replace`.
- `cpu_deserialize_median_usec` — Strict duplicate-key JSON parse + SHA-256 verification + domain type decoding.
- `fs_read_io_median_usec` — Raw filesystem read latency.
- `migration_v2_to_v3_median_usec` — Full isolated `v2 -> v3` transform, identity resolution, intermediate validation, and container re-sealing.

> [!NOTE]
> Filesystem `fs_write_io` and `fs_read_io` numbers depend heavily on OS page caching, `fsync` storage latency, and antivirus hooks (especially Windows Defender on NTFS). Always evaluate CPU codec/migration metrics separately from storage media I/O.

## 5. Known Limitations & Troubleshooting

| Symptom / Error Code | Cause | Resolution |
| --- | --- | --- |
| `integrity_checksum_mismatch` | File was truncated, manually edited without re-sealing, or suffered storage bit rot. | Run `savegame backups` and `savegame recover --confirm-write` to restore the latest verified backup while quarantining the damaged file. |
| `unsupported_newer_save_version` | Savegame was written by a newer game patch (`schema_version` > current game). | Prompt the player to update the game; do **not** force a downgrade unless a tested `is_downgrade=True` step is registered. |
| `newer_valid_save_protected` | `recover_slot()` refused to overwrite a healthy live save whose generation exceeds the backup. | Omit recovery, or pass `--allow-overwrite-newer` (`allow_overwrite_newer_valid=True`) if an intentional rollback is desired. |
| `concurrent_save_in_progress` | Another save is active on the same `(profile_id, slot_id)` or a prior process crashed leaving `.lock_<slot_id>`. | Route periodic saves through `ElysiumAutosaveScheduler`; after a hard crash, call `cleanup_interrupted_transactions(profile_id)`. |
| `modular_generation_mismatch` | Multi-part module files come from different save transactions (e.g., partial manual file copy). | Restore the full slot from backup or always copy `.manifest.esav.json` together with all `.mod.*.esav.json` files of the same generation. |
