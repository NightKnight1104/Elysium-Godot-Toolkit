# Elysium Godot Toolkit — Standalone Asset Pipeline & Validation Toolkit

A standalone, non-destructive open-source asset auditing, geometry/texture validation, LOD verification, resource dependency graph, SPDX provenance/licensing, and CI regression toolkit for **Godot 4** (`4.6.3-stable` and `4.7.2-stable`) and **Python 3.10+**.

## Key Capabilities

- **Deterministic Asset Inventory & Incremental Caching:** Recursively scans `.glb`, `.gltf`, `.png`, `.jpg`/`.jpeg`, `.webp`, `.svg`, `.tscn`, `.scn`, `.tres`, `.res`, `.mesh`, `.material`, and `.import` files with SHA-256 checksums, byte-exact and optional decoded-pixel duplicate detection, glob include/exclude rules, `.gdignore` awareness, and invalidated incremental caching.
- **3D Mesh & Geometry Validation:** Inspects uncompressed binary `.glb`/`.gltf` buffers directly in Python and native Godot `Mesh`/`SceneState` resources via an optional isolated headless Godot bridge—checking vertices, triangles (`TRIANGLES`, `TRIANGLE_STRIP`, `TRIANGLE_FAN`), surfaces, material slots, AABB bounds, normals, tangents, UV channels, skinning/bones, morph targets, animations, degenerate triangles, out-of-bounds indices, and `NaN`/`Inf` values while marking compressed `KHR_draco_mesh_compression` / `EXT_meshopt_compression` metrics `"unavailable"` rather than fabricating counts.
- **Texture, `.import`, & 4-Tier Memory Analysis:** Evaluates dimensions, channels, alpha, optional power-of-two hints, `.import` mipmap/compression/normal-map settings, and strictly separates **exact disk bytes**, **exact decoded raster RAM**, **analytical GPU VRAM estimates** (BC7, BC5, BC4, BC1, BC3, ETC2, ASTC with mipmap overhead), and `measured_hardware_vram_bytes = null`.
- **Customizable Starter Budget Profiles & Non-Destructive LOD Validation:** Ships starter example profiles (`low_spec`, `balanced`, `high_detail`, `custom`) configurable via JSON or TOML with category, directory, and per-asset overrides, plus non-destructive LOD chain checks.
- **Resource Dependency Graph & Uncertain Orphan Hints:** Validates `res://` and `uid://` references, duplicate UIDs, circular dependencies, `.import` integrity, and Windows/Linux case-sensitivity mismatches while labeling unreferenced leaf assets as **uncertain potential orphans** (`info`).
- **SPDX Asset Provenance & Attribution Exports:** Audits structured provenance records (`provenance_db.json`) against disk SHA-256 checksums and exports deterministic `ATTRIBUTION.md` and formula-safe `attribution.csv` summaries without inferring legal rights from filenames or URLs.
- **Godot 4 Editor Plugin (`addons/elysium_asset_pipeline/`):** Provides a native `@tool` **Asset Audit** bottom panel with stepped progress, mid-scan cancellation, search, severity/category filters, detail inspection, Editor FileSystem navigation, and report export—never instantiating scenes (it runs on the project already open in the editor; audit untrusted packs with the CLI first).
- **CI Regression Comparison (`compare`):** Diffs baseline vs. candidate `audit_report.json` snapshots to block new errors, budget breaches, triangle spikes, or estimated VRAM regressions in pull requests.

## Quickstart (CLI)

```bash
# 1. Fast inventory & SHA-256 duplicate scan
python3 tools/run_asset_pipeline.py scan \
  --project-root asset_pipeline/godot \
  --output-json /tmp/scan_inventory.json

# 2. Full project validation + JSON, CSV, HTML, and Attribution reports
python3 tools/run_asset_pipeline.py validate \
  --project-root asset_pipeline/godot \
  --profile balanced \
  --godot-bin godot-4.6.3 \
  --output-dir /tmp/asset_audit_bundle

# 3. Compare candidate audit against a baseline snapshot in CI
python3 tools/run_asset_pipeline.py compare \
  --baseline /tmp/asset_audit_bundle/audit_report.json \
  --candidate /tmp/asset_audit_bundle/audit_report.json \
  --max-triangle-increase 500 \
  --max-vram-increase-bytes 1048576
```

## Documentation Index

- [Architecture, Scope Boundaries & Quickstart](../../docs/asset_pipeline/README.md)
- [Godot 4 Editor Plugin & Complete CLI Reference](../../docs/asset_pipeline/EDITOR_PLUGIN_AND_CLI.md)
- [Supported Formats,VRAM Methodology, Budgets, LODs & Report Schemas](../../docs/asset_pipeline/FORMATS_BUDGETS_AND_SCHEMAS.md)
- [Dependencies, SPDX Provenance Database & Security Model](../../docs/asset_pipeline/DEPENDENCIES_PROVENANCE_AND_SECURITY.md)
- [Verification Matrix, Scalability Benchmarks & Handover](../../docs/asset_pipeline/TESTING_LOG_AND_HANDOVER.md)

## License

Released under the MIT License as part of `NightKnight1104/Elysium-Godot-Toolkit`.
