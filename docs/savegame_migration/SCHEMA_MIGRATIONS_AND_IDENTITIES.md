# Schema Validation, Persistent Identities, Multi-Step Migrations & Comparator

## 1. Schema Validation (`SaveSchemaValidator` / `ElysiumSaveSchemaValidator`)

Schemas are declarative dictionaries bound to a positive integer `schema_version`:

- **Supported Field Constraints:** `required`, `nullable`, `default`, `type` (`bool`, `int`, `float`, `string`, `array`, `object`, `Vector2`, `Vector3`, `Quaternion`, `Color`, `Transform2D`, `Transform3D`, `any`), numeric `min`/`max`, string `min_length`/`max_length`, `enum`, array `max_items` + recursive `items`, nested `fields`, `is_object_id`, and `ref_kind` (`"object_ref"` or `"resource_ref"`).
- **Unknown-Field Preservation (Default `preserve_unknown_fields=True`):** Unrecognized keys (such as mod data or optional plugin extensions) are preserved lossless during validation and emit an informational `unknown_field_preserved` finding. Setting `preserve_unknown_fields=False` turns unknown fields into `unknown_field_rejected` errors for strict tournament or certification profiles.
- **Custom Domain Rules:** In Python, `custom_validators=[fn]` enables cross-field invariants (e.g., verifying `character.hp <= character.max_hp` with structured `remediation_hint` messages).

## 2. Persistent Object & Resource Identities (`StableIdentityRegistry`)

 Godot node paths (`/root/World/Enemy_3`) and raw `.tres` file paths break whenever scenes are reorganized or folders are renamed. The toolkit enforces two stable identity layers:

1. **Persistent Entity IDs (`is_object_id: True`):** Every saved world entity or inventory instance carries an explicit `object_id`. Duplicate `object_id` values in the same payload fail validation (`duplicate_object_identity`), and `"ref_kind": "object_ref"` fields verify that referenced entities exist (`dangling_object_reference`).
2. **Stable Resource IDs (`StableIdentityRegistry`):**
   - `register_resource(resource_id, canonical_target, category)` maps logical IDs (`"item_iron_shortsword"`) to current engine paths (`"res://items/iron_shortsword.tres"`).
   - `register_alias(legacy_id, target_id)` records controlled renames (`"wpn_rusty_sword" -> "item_iron_shortsword"`) while preventing self-aliases and multi-hop alias cycles (`alias_cycle_detected`).
   - `register_removed_resource_policy(removed_id, strategy, placeholder_id)` handles retired alpha/beta content deterministically via three explicit strategies:
     - `"replace_with_placeholder"` — Substitutes a safe fallback (`"potion_obsolete_alpha" -> "item_healing_tonic"`).
     - `"drop_entry"` — Cleanly removes obsolete entries during migration.
     - `"preserve_inert"` — Keeps the entry archived without instantiating missing engine assets.

## 3. Safe Multi-Step Migrations (`MigrationRegistry` & `MigrationExecutor`)

Migrations are **trusted application-registered functions** (`source_version -> target_version`) — never serialized inside save files.

### Path Resolution Guards

- **Sequential Chaining (`v1 -> v2 -> v3`):** Breadth-first search resolves the shortest registered path and tracks path multiplicity (`ways[v]`).
- **Cycle Rejection:** Registering a forward step that forms a cycle raises `migration_cycle_detected`.
- **Ambiguity Rejection:** Equal-length competing paths (e.g., `1 -> 2 -> 4` and `1 -> 3 -> 4`) raise `ambiguous_migration_path`.
- **Missing Path Rejection:** Unreachable target versions raise `missing_migration_path`.
- **Unsupported Newer Saves (No Silent Downgrade):** If a save has `schema_version = 4` and the running game supports up to `3`, `resolve_path(4, 3, allow_downgrade=False)` immediately raises `unsupported_newer_save_version`. Backward migrations (`is_downgrade=True`) only execute when explicitly registered **and** invoked with `allow_downgrade=True`.

### Execution & Rollback Invariants

1. **Source Integrity & Schema Check:** Verifies `sha256-canonical-v1` and source schema validity before running any transform.
2. **Pre-Migration Backup:** `migrate_stored_slot()` writes an atomic `pre_migration` backup before transforming a disk slot (skipped during `dry_run=True`).
3. **Isolated Working Copy & Intermediate Hop Validation:** Each step receives a deep copy of the payload, encodes domain values (`Vec3Val`, `int64`, etc.), and validates the intermediate output against `validators[step.target_version]`.
4. **Zero Partial Mutation on Failure:** If step `2 -> 3` raises an exception or fails v3 schema validation after `1 -> 2` succeeded, the working copy is discarded and the on-disk v1 save remains **100% untouched**.

## 4. Savegame Diff & Regression Comparator (`compare_savegames`)

`compare_savegames(baseline, candidate, identity_registry=...)` compares effective state across versions or save/load cycles while ignoring volatile envelope fields (`modified_at_utc`, `integrity`):

- Reports `added_fields`, `removed_fields`, `modified_fields`, `type_changes`, `module_version_changes`, `object_identity_changes` (`added_object_ids` / `removed_object_ids`), and `missing_resource_references`.
- Sets `potential_unintended_data_loss = True` whenever payload fields or persistent `object_id` instances disappear, enabling CI gates via `savegame compare --fail-on-data-loss` (exit code `1`).
