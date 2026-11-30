# CLI Reference, Asset Provenance, and License Documentation

Entrypoint: `elysium-python tools/run_pbr_materials.py <subcommand> [options]`

## 1. Exit Codes

| Exit Code | Status | Meaning |
| :---: | :--- | :--- |
| **`0`** | **Success** | Analysis, packing, conversion, preparation, manifest check, or Godot `.tres` build succeeded with zero validation errors. |
| **`1`** | **Validation Problem** | Material or manifest validation found hard errors (`ambiguous_texture_slot`, `competing_material_workflow`, `grayscale_normal_map`, `invalid_normal_z_hemisphere`, `inconsistent_map_resolutions` with conflicting aspect ratios, or missing license under `--require-license`). |
| **`2`** | **Technical / Security Error** | Invalid CLI flags, path traversal, symlink detected, overlapping source/output directories, non-empty output without `--overwrite-output`, memory budget exceeded,upscale attempted without `--allow-upscale`, unknown normal convention during `convert-normal`, or Godot execution error. |

---

## 2. Subcommands Overview

1. **`analyze`:** Inspect a texture directory (`--input-dir`) or manifest (`--manifest`), emitting `error`/`warning`/`info` diagnostics, Godot `.import` recommendations, and analytical VRAM estimates (`--output <dir>` writes `pbr_report.json` + `pbr_report.html`).
2. **`pack-orm`:** Pack `--ao`, `--roughness` (or `--glossiness`), and `--metallic` into `--preset {orm,arm,rma,mra}` inside `--output`.
3. **`extract-channel`:** Extract `--channel {r,g,b,a,ao,roughness,metallic}` from `--input` (with optional `--preset`) into a single-channel grayscale PNG.
4. **`convert-normal`:** Explicitly convert `--input` from `--source-convention {directx,opengl}` to `--target-convention {opengl,directx}`, with optional `--renormalize`.
5. **`prepare`:** End-to-end preparation into disjoint `--output`: validates inputs, optionally resamples (`--target-resolution {512,1024,2048,4096}`, `--allow-upscale`), converts glossiness/normals/presets, packs ORM (unless `--no-pack-orm`), writes `material_spec.json` + `provenance.json` + `pbr_report.{json,html}`, and optionally builds & verifies a Godot `.tres` resource + studio preview PNGs (`--godot`, `--godot-res-prefix`, `--render-preview`, `--renderer`, `--xvfb`).
6. **`build-godot`:** Build and reload-verify `<name>.tres` (and optional `--render-preview` PNGs) from an existing `--prepared-dir`.
7. **`validate-manifest`:** Validate a material manifest JSON (`--manifest`, optional `--require-license` and `--json-output`).
8. **`estimate-memory`:** Output analytical RAM/mipmap/GPU compressed VRAM estimates for `--input-dir` / `--manifest` or explicit `--width <W> --height <H> --channels <C> --slot <slot>`.

---

## 3. Asset Provenance Schema (`provenance.json`)

Every `prepare` run writes `provenance.json` alongside prepared textures:

```json
{
  "schema_version": 1,
  "generated_at_utc": "2026-11-30T12:25:00Z",
  "legal_notice": "This provenance manifest records user-provided attribution metadata and SHA-256 file checksums. It does not constitute legal advice or an automated guarantee of copyright/license validity.",
  "asset_name": "Procedural Brushed Steel",
  "author": "Elysium Godot Toolkit Contributors",
  "source_name": "Elysium-Godot-Toolkit Synthetic Procedural Generator",
  "download_url": null,
  "license_id": "MIT",
  "license_url": "https://opensource.org/licenses/MIT",
  "license_status": "declared",
  "attribution_complete": true,
  "provenance_warnings": [],
  "source_files": [{ "slot": "albedo", "file": "brushed_steel_basecolor.png", "sha256": "...", "bytes": 12345 }],
  "transformations_applied": ["Inverted normal green channel (directx -> opengl). Renormalized tangent vectors to unit length."],
  "generated_files": [{ "slot": "orm", "relative_path": "textures/brushed_steel_orm.png", "sha256": "...", "bytes": 9876 }]
}
```

- Whenever `license_id` is omitted or set to `"unknown"`/`"missing"`, `license_status` is explicitly marked `"missing_or_unknown"` and `provenance_warnings` lists every missing attribution field.
- The toolkit performs **zero** external web scraping or automatic asset downloads.

---

## 4. Toolkit Dependencies and Licenses

| Component | Version | License | Notes |
| :--- | :--- | :--- | :--- |
| **Elysium PBR Material Toolkit & Synthetic Examples** | `0.1.0` | MIT | 100% original repository code & procedural textures |
| **Godot Engine** (`4.6.3-stable`, `4.7.2-stable`) | Official Linux `x86_64` | MIT | `.tres` serialization, import, and `SubViewport` preview |
| **Python Standard Library** | `3.10+` | PSF-2.0 | CLI, JSON, SHA-256, atomic file staging |
| **Pillow (`PIL`)** | `13.0.0` | MIT-CMU | Header inspection, PNG I/O, `float32` area/bilinear resize |
| **NumPy** | `2.5.5` | BSD-3-Clause | sRGB LUTs, chunked normal renormalization, channel packing |
