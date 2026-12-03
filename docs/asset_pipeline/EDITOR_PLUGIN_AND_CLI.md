# Godot 4 Editor Plugin & CLI Reference

## 1. Godot 4 Editor Plugin (`addons/elysium_asset_pipeline/`)

The Editor Plugin registers an **Asset Audit** dock in Godot's bottom panel (`plugin.gd` -> `ElysiumAssetAuditPanel` -> `ElysiumAssetAuditCore`).

### Panel Controls & Workflow

1. **Scan Assets (`start_audit`):** Begins an incremental, frame-sliced (`_process`) scan across `res://` (`6` files per frame) so large repositories keep the Godot Editor responsive while updating the live `ProgressBar`.
2. **Cancel (`cancel_audit`):** Immediately halts an in-flight stepped scan cleanly.
3. **Starter Profile Selector:** Switches active thresholds between `balanced`, `low_spec`, and `high_detail`.
4. **Search & Multi-Facet Filters:**
   - Free-text search box matching asset paths, finding codes, and messages.
   - Severity dropdown (`all`, `error`, `warning`, `info`).
   - Category/domain dropdown (`all`, `model_3d`, `texture`, `vector_svg`, `godot_scene`, `godot_resource_text`, `godot_resource_binary`, `budget`, `dependencies`, `provenance`, `inventory`).
5. **Dual Master Views (`Assets` & `Findings` Trees):** Inspect every asset's category, triangle/dimension metric, and issue count, or browse prioritized findings directly.
6. **Detail Inspector & FileSystem Jump:** Displays exact disk bytes, SHA-256 prefix, geometry counts, analytical GPU VRAM estimate, dependency count, and SPDX license, plus **Locate in Editor FileSystem** (`EditorInterface.get_file_system_dock().navigate_to_path(...)`).
7. **Export Report (`user://asset_audit_export`):** Writes `audit_report.json`, formula-safe `findings.csv`, and escaped `report.html` into `user://` without touching `res://`.

### Editor Safety Guarantees

- **Non-Instantiating Scene Inspection:** `PackedScene` assets are inspected exclusively via `SceneState` (`packed_scene.get_state()`), never `.instantiate()`. The plugin works on the project that is already open in the editor and is not a sandbox for untrusted content; audit untrusted asset packs with the CLI first (see the security model).
- **Read-Only `res://` Boundary:** The plugin never modifies, re-imports, or deletes project assets.

---

## 2. Command-Line Interface (`tools/run_asset_pipeline.py`)

### Exit Codes

| Exit Code | Meaning |
| --- | --- |
| `0` | Command completed and all active validation/regression gates passed. |
| `1` | Validation errors detected, warnings detected with `--fail-on-warnings`, strict provenance failed, or `compare` regression thresholds breached. |
| `2` | Invalid CLI usage, path traversal / symlink / output-overlap security block, `AuditLimits` resource ceiling exceeded, incompatible `schema_version`, or `--require-godot` specified when Godot is unavailable. |

### Subcommands

#### `scan` — Fast Inventory & Duplicate Checksums

```bash
python3 tools/run_asset_pipeline.py scan \
  --project-root <dir> \
  [--cache-file /tmp/asset_scan_cache.json] \
  [--include "models/**"] [--exclude "wip/**"] \
  [--output-json /tmp/inventory.json] [--overwrite-output]
```

#### `validate` — Full Project Validation

```bash
python3 tools/run_asset_pipeline.py validate \
  --project-root <dir> \
  [--profile balanced|low_spec|high_detail|custom] \
  [--budget-config asset_pipeline/examples/budgets_example.toml] \
  [--provenance-db <path/to/provenance_db.json>] \
  [--strict-provenance] \
  [--pixel-fingerprints] \
  [--no-pot-hint] \
  [--godot-bin godot-4.6.3] [--require-godot] \
  [--fail-on-warnings] \
  [--output-dir /tmp/audit_bundle] [--output-json /tmp/audit.json] \
  [--overwrite-output]
```

#### `inventory` — Export Asset Inventory CSV / JSON

```bash
python3 tools/run_asset_pipeline.py inventory \
  --project-root <dir> \
  --output-csv /tmp/inventory.csv --overwrite-output
```

#### `dependencies` — Resource Dependency Graph & Cycle Check

```bash
python3 tools/run_asset_pipeline.py dependencies \
  --project-root <dir> \
  [--godot-bin godot-4.6.3] \
  --output-json /tmp/dependencies.json --overwrite-output
```

Exits `1` if `error`-severity dependency issues exist (missing external files, broken `res://`/`uid://` syntax, duplicate UIDs, circular dependencies, corrupted `.import` files, or Windows/Linux case mismatches). Uncertain orphan hints (`info`) never cause failure.

#### `provenance` — SPDX License Validation & Attribution Export

```bash
python3 tools/run_asset_pipeline.py provenance \
  --project-root <dir> \
  [--provenance-db <path/to/provenance_db.json>] \
  [--strict-provenance] \
  --output-dir /tmp/provenance_bundle --overwrite-output
```

Writes `provenance_summary.json`, `ATTRIBUTION.md`, and `attribution.csv`.

#### `compare` — Audit-to-Audit CI Regression Gate

```bash
python3 tools/run_asset_pipeline.py compare \
  --baseline /path/to/baseline_audit_report.json \
  --candidate /path/to/candidate_audit_report.json \
  [--max-triangle-increase 2500] \
  [--max-vram-increase-bytes 4194304] \
  [--fail-on-undocumented-provenance] \
  [--allow-new-budget-breaches] \
  --output-json /tmp/comparison.json \
  --output-html /tmp/comparison.html --overwrite-output
```

#### `report` — Render JSON / CSV / Offline HTML Bundle

```bash
python3 tools/run_asset_pipeline.py report \
  --input-json /tmp/audit.json \
  --output-dir /tmp/rendered_reports \
  --formats json,csv,html --overwrite-output
```

---

## 3. Headless CI Without Godot vs. With Godot

- **Python-Only Headless Mode (default when `--godot-bin` is omitted):** Fully inspects `.glb`, `.gltf`, `.png`, `.jpg`/`.jpeg`, `.webp`, `.svg`, `.import`, text `.tscn`/`.tres` dependencies, LODs, budgets, and provenance. Binary Godot `.res`/`.scn` geometry fields are honestly marked `"measurement_precision": "unavailable"` with `"reason": "godot_binary_not_configured"`.
- **Native Godot Headless Bridge (`--godot-bin godot-4.6.3 --require-godot`):** Copies scanned files into an isolated temporary directory, runs `godot --headless --import` followed by `SceneState`/`Mesh`/`ResourceLoader` inspection, and populates exact metrics for native Godot binary and scene resources without creating `.godot/` artifacts in your working tree. The scanned `project.godot` is never reused, and resources that embed scripts (or compressed binary resources that cannot be screened) are skipped with a `native_inspection_skipped` finding, so untrusted code is not executed.
