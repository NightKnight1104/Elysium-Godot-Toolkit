# Supported Formats, Memory/VRAM Methodology, Budgets, LODs & Schemas

## 1. Supported Formats & Measurement Precision Matrix

The toolkit never fabricates geometry or memory numbers. Every metric carries an explicit precision classification (`"exact"`, `"estimated"`, or `"unavailable"`):

| Extension(s) | Category | Python-Only Mode | With `--godot-bin` | Notes |
| --- | --- | --- | --- | --- |
| `.glb`, `.gltf` | `model_3d` | `"exact"` (uncompressed) / `"unavailable"` (Draco/meshopt or point/line modes) | `"exact"` | Validates binary chunks, strides, indices, AABB, normals, tangents, UVs, skins/bones, morph targets, animations, degenerate tris, OOB indices, and `NaN`/`Inf`. |
| `.png`, `.jpg`, `.jpeg`, `.webp` | `texture` | `"exact"` disk & decoded RAM; `"estimated"` GPU VRAM | Same | Optional bounded RGBA SHA-256 + 64-bit `dHash` pixel fingerprint (`--pixel-fingerprints`). |
| `.svg` | `vector_svg` | `"exact"` disk & XML bounds; `"unavailable_vector_until_rasterized"` RAM | Same | Blocks `<!DOCTYPE` / `<!ENTITY` expansion and flags `<script>`. |
| `.tscn`, `.tres` | `godot_scene`, `godot_resource_text` | Static `ext_resource`, `uid://`, `res://`, cycle & case-sensitivity graph | Adds native `SceneState` & `Mesh` exact counts | Never calls `PackedScene.instantiate()`. |
| `.res`, `.scn`, `.mesh`, `.material` | `godot_resource_binary`, `godot_scene_binary` | `"unavailable"` (`godot_binary_not_configured`) | `"exact"` via `ResourceLoader` + `Mesh` / `SceneState` | Honest unavailability when Godot is absent. Compressed (`RSCC`) or script-embedding resources are skipped (`native_inspection_skipped`). |
| `.import` | `godot_import` | `"exact"` INI `[remap]`, `[deps]`, `[params]` audit | Same | Checks missing source files, mipmaps, VRAM compression mode, and normal-map flags. |
| Other extensions | `unsupported` | Inventory SHA-256 + `unsupported_asset_format` warning | Same | Explicitly counted and reported; never silently dropped. |

---

## 2. Four-Tier Memory & Analytical GPU VRAM Methodology

Texture memory reports (`asset.texture.memory`) separate four distinct quantities:

1. **`disk_bytes` (`exact`):** Compressed file size on disk (`st_size`).
2. **`decoded_ram_bytes` (`exact` for raster images, `null` for vector `.svg`):** Uncompressed CPU buffer (`width * height * channels`).
3. **`estimated_gpu_vram` (`is_estimate = true`, `measurement_precision = "estimated"`):**
   - Computes mipmap pyramid levels $\{(w_0, h_0), (\max(1, \lfloor w_0/2 \rfloor), \max(1, \lfloor h_0/2 \rfloor)), \dots, (1, 1)\}$ when mipmaps are enabled (`~33.3%` overhead).
   - Evaluates block-compressed sizes per level using $\lceil w_i / b_w \rceil \times \lceil h_i / b_h \rceil \times \text{bytes\_per\_block}$ across:
     - `BPTC_BC7` ($4\times4$, 16 B), `RGTC_BC5` ($4\times4$, 16 B, normal maps), `RGTC_BC4` ($4\times4$, 8 B)
     - `S3TC_BC1` ($4\times4$, 8 B), `S3TC_BC3` ($4\times4$, 16 B)
     - `ETC2_RGB8` ($4\times4$, 8 B), `ETC2_RGBA8` ($4\times4$, 16 B)
     - `ASTC_4x4` ($4\times4$, 16 B), `ASTC_6x6` ($6\times6$, 16 B)
     - `UNCOMPRESSED` ($w_i \times h_i \times C$) when `.import` sets `compress/mode` to `0` (`lossless`) or `3` (`vram_uncompressed`).
4. **`measured_hardware_vram_bytes` (`null`):** Always `null` because static/headless asset inspection does not query live GPU driver heap allocations or alignment padding.

---

## 3. Starter Customizable Budget Profiles (JSON & TOML)

> **Important:** Built-in profiles (`low_spec`, `balanced`, `high_detail`, `custom`) are **starter customizable examples**, NOT universal hardware performance laws. Every JSON and HTML report includes this disclaimer.

| Threshold Key | `low_spec` | `balanced` | `high_detail` |
| --- | ---: | ---: | ---: |
| `max_triangles_per_asset` | 5,000 | 25,000 | 100,000 |
| `max_vertices_per_asset` | 8,000 | 35,000 | 150,000 |
| `max_surfaces_per_asset` | 4 | 8 | 16 |
| `max_materials_per_asset` | 3 | 6 | 12 |
| `max_bones_per_rig` | 64 | 128 | 256 |
| `max_morph_targets_per_asset` | 8 | 32 | 64 |
| `max_texture_dimension` | 1,024 | 2,048 | 4,096 |
| `max_estimated_vram_per_asset_bytes` | 4 MiB | 16 MiB | 64 MiB |
| `max_project_estimated_vram_bytes` | 64 MiB | 256 MiB | 1 GiB |
| `max_asset_disk_bytes` | 8 MiB | 32 MiB | 128 MiB |

### Override Precedence (Lowest to Highest)

1. `base_profile` (`low_spec` | `balanced` | `high_detail` | `custom`)
2. Top-level `thresholds` block in `--budget-config` (`.json` or `.toml`)
3. `category_overrides.<category>`
4. `directory_overrides."<glob_or_prefix>"`
5. `asset_overrides."<exact_path_or_glob>"`

See [`asset_pipeline/examples/budgets_example.json`](../../asset_pipeline/examples/budgets_example.json) and [`asset_pipeline/examples/budgets_example.toml`](../../asset_pipeline/examples/budgets_example.toml).

---

## 4. Non-Destructive LOD Validation Rules

LOD chains are discovered either from explicit `lod_groups` in `--budget-config` or automatically via `<stem>_lod<N>` / `<stem>_LOD<N>` / `<stem>.lod<N>` naming:

- `inconsistent_lod_naming` (`warning`): Mixed naming separators/casing within a group (e.g., `_lod0` + `_LOD1`).
- `missing_lod_level` (`warning`): Gaps in LOD indices (e.g., `lod0` and `lod2` without `lod1`) or fewer levels than `lod_expected_levels`.
- `missing_lod_file` (`error`): Explicit manifest references a missing file.
- `lod_non_decreasing_triangles` (`error`): $\text{tris}(\text{LOD}_k) \ge \text{tris}(\text{LOD}_{k-1})$.
- `lod_insufficient_reduction` (`warning`): Reduction ratio $1 - \text{tris}(\text{LOD}_k)/\text{tris}(\text{LOD}_{k-1}) < \text{lod\_min\_reduction\_ratio}$ (default `0.25`).
- `lod_bounds_or_origin_mismatch` (`warning`): Bounding-box center shifts beyond `lod_max_origin_drift` or max extent drifts beyond `lod_max_extent_drift_ratio`.
- `lod_increasing_material_slots` (`warning`): Lower-detail LOD uses more active material slots than a higher-detail LOD.

---

## 5. Report Schemas (`schema_version = "1.0.0"`)

- **`audit_report.json`:** Strict RFC 8259 JSON (`allow_nan=False`) containing top-level keys `schema_version` (`"1.0.0"`), `toolkit_version` (`"0.1.0"`), `summary`, `budget_policy`, `godot_inspection`, `inventory`, `lod_validation`, `dependencies`, `provenance`, `assets`, and `findings`.
- **`inventory.csv`, `findings.csv`, `attribution.csv`:** Any string starting with `=`, `+`, `-`, `@`, `\t`, `\r`, or `\n` is prefixed with `'` to neutralize spreadsheet formula injection.
- **`report.html` & `comparison_report.html`:** Self-contained offline dark-mode HTML with strict `html.escape(..., quote=True)` on all dynamic values and an embedded `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">` header blocking script execution and external network requests.
