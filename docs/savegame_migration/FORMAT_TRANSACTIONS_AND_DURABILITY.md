# Container Format, Transactional Saves, Backups & Honest Durability Guarantees

## 1. Container Format Specification (`format_version: "1.0.0"`)

Every savegame file (`.esav.json`), modular manifest (`.manifest.esav.json`), and modular part (`.mod.<module_id>.esav.json`) is a UTF-8 JSON object with strict separation between **container envelope** and **game payload**:

```json
{
  "format_version": "1.0.0",
  "container_kind": "monolithic",
  "schema_version": 3,
  "game_version": "0.3.0",
  "profile_id": "hero_profile",
  "slot_id": "slot_01",
  "slot_kind": "manual",
  "display_name": "Harbor Overlook",
  "created_at_utc": "2026-01-01T00:00:00Z",
  "modified_at_utc": "2026-01-01T00:05:12Z",
  "transaction_generation": 4,
  "module_versions": {
    "character": 3,
    "inventory": 3,
    "world_state": 3
  },
  "custom_metadata": {},
  "preview_image_relpath": null,
  "module_digests": {},
  "payload": {
    "character": { "player_name": "Astra", "level": 12 }
  },
  "integrity": {
    "algorithm": "sha256-canonical-v1",
    "covered_fields": [
      "container_kind", "created_at_utc", "custom_metadata", "display_name",
      "format_version", "game_version", "modified_at_utc", "module_digests",
      "module_versions", "payload", "preview_image_relpath", "profile_id",
      "schema_version", "slot_id", "slot_kind", "transaction_generation"
    ],
    "sha256": "<64-char-lowercase-hex>",
    "anti_tamper_disclaimer": "Detects accidental disk/transfer corruption only; unkeyed SHA-256 is NOT anti-cheat."
  }
}
```

### Supported Value Types & Cross-Language Encoding

| Domain Type | JSON Wire Representation | Precision & Security Notes |
| --- | --- | --- |
| `null`, `bool`, `String` | Native JSON `null`, `true`/`false`, UTF-8 string | Valid UTF-8 enforced; max string byte budget enforced |
| `int` (`[-2^53+1, 2^53-1]`) | Native JSON integer (`42`) | Exact across Python `int`, GDScript `int`, and IEEE-754 parsers |
| `int` (`< -2^53+1` or `> 2^53-1`) | `{"$type": "int64", "value": "9223372036854775807"}` | Lossless signed 64-bit integer (`[-2^63, 2^63-1]`) without float rounding |
| `float` | Finite JSON number (`12.5`, `-0.0 -> 0.0`) | `NaN`, `Infinity`, and `-Infinity` strictly rejected |
| `Array` / `Dictionary` | JSON `[...]` / `{...}` | String keys only; **duplicate JSON keys rejected** (`duplicate_json_key`) |
| `Vector2` | `{"$type": "Vector2", "x": 1.0, "y": 2.0}` | Finite components verified |
| `Vector3` | `{"$type": "Vector3", "x": 1.0, "y": 2.0, "z": 3.0}` | Finite components verified |
| `Quaternion` | `{"$type": "Quaternion", "x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}` | Finite components verified |
| `Color` | `{"$type": "Color", "r": 0.2, "g": 0.4, "b": 0.8, "a": 1.0}` | Finite RGBA channels verified |
| `Transform2D` | `{"$type": "Transform2D", "x": [...], "y": [...], "origin": [...]}` | 2x2 basis + 2D origin |
| `Transform3D` | `{"$type": "Transform3D", "basis": [[...],[...],[...]], "origin": [...]}` | 3x3 basis + 3D origin |

> [!IMPORTANT]
> Any `$type` tag outside `{"int64", "Vector2", "Vector3", "Quaternion", "Color", "Transform2D", "Transform3D"}` (such as `"Object"`, `"Resource"`, `"GDScript"`, or `"Callable"`) is unconditionally rejected with `unsupported_serialized_type` in both Python and GDScript.

## 2. Canonical SHA-256 Integrity (`sha256-canonical-v1`)

To guarantee identical SHA-256 digests across Python and GDScript:

1. The 16 `COVERED_HEADER_FIELDS` are extracted into a dictionary sorted lexicographically by UTF-8 key name at every nesting level, with zero insignificant whitespace (`:` and `,` separators).
2. Integers serialize as base-10 digits; strings serialize via standard RFC 8259 escaping.
3. Finite floats normalize `-0.0` to `0.0` and format in deterministic 12-decimal mantissa scientific notation (`[-]d.dddddddddddde[+-]dd`, e.g., `1.250000000000e+01`). Note that when Godot decodes `Vector2`/`Vector3`/`Color` on standard single-precision `real_t` builds, components round to 32-bit IEEE-754 upon re-encoding, and the container's new `sha256` seals those exact values.

> [!NOTE]
> **Integrity vs. Anti-Cheat Boundary:** `sha256-canonical-v1` is an unkeyed cryptographic hash designed to catch truncated writes, bit rot, partial cloud-sync transfers, and accidental manual syntax edits. Because the algorithm is public MIT code without a secret server key, a local user can recompute the hash after editing a save. Never treat client-side save checksums as competitive multiplayer anti-cheat.

## 3. Transactional Write Lifecycle & Backup Rotation

Every `save_slot()` executes the following sequence under a per-slot single-writer lock:

1. **Pre-Overwrite Inspection & Backup:** If `<slot_id>.esav.json` already exists and passes `verify_container_integrity()`, its `transaction_generation` (`G`) is read and an atomic backup `bak_g<G>_pre_overwrite_<ns>.esav.json` is written and pruned according to `BackupPolicy` (`max_backups_per_slot`, `max_backup_bytes_per_profile`, `max_age_seconds`). If the existing file is corrupted, it is copied to `quarantine/corrupted_<slot_id>_<ns>.esav.json` so forensic evidence is never destroyed.
2. **Pre-Save Schema Validation:** If a `SaveSchemaValidator` is registered for `schema_version`, invalid payloads abort **before** staging I/O begins.
3. **Transaction Journal & Temp Staging:** `.txn_<slot_id>.json` records the in-flight generation `G + 1` and temp filename `<slot_id>.esav.json.tmp.<pid>_<ns>`. In Python, the temp file is opened with `O_CREAT | O_EXCL | O_WRONLY` (`0600`), written, and flushed via `os.fsync(fd)` (in GDScript, `FileAccess.flush()` + `close()`).
4. **Full Read-Back Verification:** Before touching the target slot, the staged `.tmp` file is re-read from disk, parsed by the strict duplicate-key-rejecting JSON parser, and verified against `verify_container_integrity()`.
5. **Atomic Publish & Cleanup:** `os.replace(tmp_path, target_path)` (Python) or `DirAccess.rename_absolute(tmp_path, target_path)` (GDScript) atomically updates the directory entry, followed by best-effort POSIX directory `fsync` in Python and removal of `.txn_<slot_id>.json`.

## 4. Explicit Durability & OS Filesystem Matrix

Engineering honesty requires distinguishing between **application-crash atomicity** and **physical power-loss durability**:

| Failure / Contention Scenario | Guaranteed Behavior | Explicit Boundary / Caveat |
| --- | --- | --- |
| **Application exception, OOM, or `SIGKILL` mid-write** | **Guaranteed safe.** Prior valid generation `G` remains intact; `.tmp` and `.txn` orphans are cleaned by `cleanup_interrupted_transactions()`. | Verified by automated fault-injection hooks and real subprocess `SIGKILL` / `os._exit` crash tests. |
| **Same-filesystem atomic rename (POSIX ext4/XFS/APFS & Windows NTFS)** | `os.replace()` / `MoveFileExW(MOVEFILE_REPLACE_EXISTING)` replaces target atomically when target is not held open with exclusive share locks. | On **Windows**, if an external antivirus scanner or editor holds `<slot_id>.esav.json` open without `FILE_SHARE_DELETE`, `os.replace` / `rename_absolute` can raise `PermissionError`; the prior file remains intact and `ElysiumAutosaveScheduler` can retry. |
| **OS kernel panic or sudden physical power loss** | Python calls `os.fsync(fd)` + POSIX directory `fsync`. GDScript `FileAccess.flush()` flushes libc/OS user buffers (`fflush`), **not** hardware disk controller caches (`fsync`/`F_FULLFSYNC`). | Under sudden physical power loss during a GDScript write or on consumer SSDs that ignore barriers, the live slot could see zeroed blocks — which `sha256-canonical-v1` detects on next boot so `recover_slot()` can fall back to the prior verified backup! |
| **Concurrent writers** | Cooperative in-process lock + `O_CREAT \| O_EXCL` `.lock_<slot_id>` blocks accidental re-entrant or dual-scheduler writes (`concurrent_save_in_progress`). | Not a distributed network lock; cloud-sync folders (Steam Cloud / OneDrive / Syncthing) syncing two machines simultaneously should rely on profile isolation or platform conflict resolution. |

## 5. Security Hardening & Resource Limits

- **Path Containment & Symlinks:** `resolve_contained_save_path()` and `reject_symlinks_in_chain()` block `..` traversal, absolute overrides, NUL bytes, and symbolic links across every directory component.
- **Cross-OS Filename Rules:** `validate_stable_identifier()` and `validate_safe_filename_component()` block Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9` with or without extensions), control characters, `<>:"/\|?*`, and trailing dots or spaces.
- **Configurable `SaveLimits`:** Bounds `max_file_bytes` (`32 MiB` default), `max_recursion_depth` (`32`), `max_array_length` (`50,000`), `max_dict_keys` (`10,000`), `max_string_bytes` (`1 MiB`), and `max_preview_bytes` (`4 MiB`).
- **Report Injection Protection:** CSV exports neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`) and HTML reports escape all untrusted fields under a strict `default-src 'none'` Content-Security-Policy.
