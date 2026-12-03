# Resource Dependencies, SPDX Provenance & Security Model

## 1. Resource Dependency Graph (`dependencies.py`)

The dependency analyzer constructs a deterministic directed graph across `.tscn`, `.tres`, `.import`, `.gltf`/`.glb` external URIs, and (when `--godot-bin` is enabled) native `ResourceLoader.get_dependencies()`.

### Detected Dependency Issues

| Finding Code | Severity | Description |
| --- | --- | --- |
| `missing_external_dependency` | `error` | Referenced `res://` resource or external glTF buffer/texture does not exist. |
| `invalid_resource_uri` | `error` | Malformed `res://` path (`..`, backslashes, null bytes), malformed `uid://`, or illegal `user://` project dependency. |
| `duplicate_resource_uid` | `error` | Multiple scanned resources declare the exact same `uid://` identifier. |
| `circular_resource_dependency` | `error` | Deterministic elementary cycle (`A -> B -> A`) detected via canonicalized DFS. |
| `corrupted_import_file` / `missing_import_source` | `error` | Malformed `.import` INI, missing `[remap]`/`[deps]`, or missing `source_file`. |
| `case_sensitivity_path_mismatch` | `error` | `res://` reference differs in letter case from actual disk path (works on Windows/macOS, breaks on Linux and exported `.pck` archives). |
| `unresolved_uid_reference` | `warning` | `uid://` reference has no matching declaration in the scanned directory. |
| `reference_to_excluded_asset` | `warning` | Active resource depends on a non-script asset located inside an excluded/ignored path. |
| `potentially_unreferenced_asset` | `info` | Leaf asset has no static incoming edge from scanned scenes/resources. |

### Why Orphan Detection Is Explicitly Marked Uncertain

Godot projects frequently load assets dynamically via GDScript `load()`, `ResourceLoader.load_threaded_request()`, `DirAccess` directory iteration, string interpolation, or data tables. Therefore, unreferenced leaf assets are **never** reported as confirmed errors; every candidate carries `"severity": "info"` and `"certainty": "potential_orphan_dynamic_load_possible"`.

---

## 2. SPDX Asset Provenance & License Database (`provenance_db.py`)

> **Legal Notice:** Provenance and SPDX checks verify technical metadata completeness and cryptographic checksum consistency only. They do **not** constitute legal advice or a legal license clearance guarantee. The toolkit **never** infers licenses or authorship from filenames, folder names, or URLs.

### Record Schema (`provenance_db.json`)

Each entry in `assets` tracks:

- `asset_name` (`string`)
- `relative_path` (`string`, POSIX relative path)
- `source_url` (`string`)
- `author` (`string`)
- `source_version` (`string`)
- `license_id` (`string`, standard SPDX ID such as `CC0-1.0`, `CC-BY-4.0`, `MIT`, `Apache-2.0`, `OFL-1.1`, or `LicenseRef-<CustomName>`)
- `attribution_requirements` (`string`)
- `acquired_date` (`string`, `YYYY-MM-DD`)
- `original_sha256` (`string`, 64-char hex)
- `current_sha256` (`string`, 64-char hex)
- `modification_history` (`array` of `string`)
- `verification_status` (`"verified"` | `"self_authored"` | `"pending_review"`)
- `redistribution_confirmed` (`boolean`)
- `notes` (`string`)

### Provenance Validation Checks

- `missing_provenance_record` (`warning`, or `error` with `--strict-provenance`)
- `missing_license_id` (`error`) & `unrecognized_spdx_license` (`warning`)
- `missing_attribution_requirements` (`warning` when `license_id` requires attribution, e.g., `CC-BY-4.0`, `MIT`, `Apache-2.0`)
- `restricted_spdx_license` (`warning` for NonCommercial / NoDerivatives SPDX IDs such as `CC-BY-NC-4.0`)
- `provenance_checksum_mismatch` (`error` when disk SHA-256 differs from `current_sha256`)
- `unrecorded_asset_modification` (`warning` when disk SHA-256 differs from `original_sha256` with an empty `modification_history`)
- `duplicate_provenance_entry` & `conflicting_license_for_identical_sha256` (`error`)
- `redistribution_not_confirmed` (`warning`, or `error` with `--strict-provenance`)
- `stale_provenance_record` (`warning` when `relative_path` no longer exists on disk)

---

## 3. Untrusted-Asset Security Threat Model (`safety.py`)

Asset packs downloaded from external marketplaces or submitted in pull requests must be treated as **untrusted binary/text inputs**:

1. **Path Traversal & Symlink Blocking:** `reject_symlinks_in_chain` and `resolve_contained_path` block symbolic links, `..` traversal, null bytes, and external glTF buffer/image URIs (`http://`, `file://`, `../`).
2. **Read-Only Scan Root & Non-Overlapping Outputs:** `prepare_safe_output_dir` and `prepare_safe_output_file` forbid writing reports or caches inside scanned directories and require `--overwrite-output` before writing into non-empty output paths. Atomic temp-file + `os.replace` writes prevent half-written JSON/CSV/HTML artifacts.
3. **Resource Ceilings (`AuditLimits`):** Enforces explicit caps on `max_file_bytes` (256 MiB), `max_recursion_depth` (24), `max_scanned_files` (50,000), `max_image_dimension` (16,384 px), `max_image_pixels` (67.1M px via Pillow `MAX_IMAGE_PIXELS`), `max_working_memory_bytes` (512 MiB), `max_gltf_json_bytes` (32 MiB), `max_gltf_elements` (10M), `max_svg_bytes` (4 MiB), and `max_svg_elements` (25,000).
4. **SVG XXE / Entity Expansion & Script Defense:** Rejects `<!DOCTYPE` and `<!ENTITY` declarations prior to XML parsing and flags embedded `<script>` elements.
5. **Script-Free Godot Inspection (`godot_bridge.py`):** Scenes are inspected via `SceneState` and never instantiated. Loading a resource is still not inert: Godot compiles built-in (embedded) scripts on load and runs their static initializers, and a scanned `project.godot` can declare autoloads and editor plugins. The headless bridge therefore:
   - always writes its own minimal `project.godot` and never reuses the scanned one;
   - copies only known asset categories into the scratch project (no `.gd`, `.cs`, `.gdextension`, native libraries or unknown files);
   - does not load any native resource that embeds a script (`GDScript`, `CSharpScript`, `GDExtension`, `script/source`) or that cannot be screened for one (compressed `RSCC` binary resources). Such files get a `native_inspection_skipped` finding instead (`warning` for embedded scripts, `info` for unscreenable binaries).

   The `HOME`/`XDG_*` redirect only isolates editor settings; it is not a sandbox. The Editor Plugin runs inside the Godot editor on the project that is already open, so it offers no protection beyond the editor's own: open untrusted projects in the editor only after a CLI audit.
6. **Report Injection Hardening:** CSV cells neutralize formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`, `\n`), JSON rejects `NaN`/`Infinity`, and offline HTML reports escape all strings and enforce `default-src 'none'`.
