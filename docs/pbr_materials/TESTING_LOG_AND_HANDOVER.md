# Testing Matrix, Known Limitations, Development Log, and Handover

## 1. Separation of Headless Logic Tests vs. Rendered Integration Tests

1. **Pure Python Unit & Security Suite (`tests/pbr_materials/test_discovery_and_safety.py`, `test_packing_normals_and_resampling.py`):**
   - Exercises suffix auto-discovery, fail-closed ambiguity rejection + `--map` override, path traversal (`..`), symlink rejection, source/output overlap prohibition, non-empty output protection, `bool`/`NaN`/`Inf` rejection, strict `allow_nan=False` JSON, header-first memory budget rejection, corrupted PNG handling, missing-license warnings, deterministic SHA-256 provenance, HTML XSS escaping, exact `ORM`/`RMA` packing roundtrips, glossiness inversion, `DirectX -> OpenGL` normal conversion & vector renormalization, `sRGB` (`~188`) vs. linear (`~128`) checkerboard downsampling, and analytical VRAM estimates.
2. **Headless GDScript Resource Logic Tests (`execution_kind = "headless_logic"`):**
   - Executed via `godot-4.6.3 --headless` and `godot-4.7.2 --headless` (`res://tests/test_pbr_godot.gd -- --expect-renderer=dummy`): builds `ORMMaterial3D` and `StandardMaterial3D` resources, saves `.tres` files via `ResourceSaver.save()`, reloads them with `CACHE_MODE_IGNORE`, and verifies channel mappings, transparency modes, UV scaling, and zero orphan nodes.
3. **Software-Rendered Studio Preview Tests (`execution_kind = "rendered_preview"` under `Xvfb`):**
   - Executed across all **4** target engine/renderer configurations with strict active-renderer & driver verification:
     - `godot-4.6.3` + `gl_compatibility` (`opengl3` / Mesa `llvmpipe`)
     - `godot-4.6.3` + `forward_plus` (`vulkan` / Mesa `Lavapipe`)
     - `godot-4.7.2` + `gl_compatibility` (`opengl3` / Mesa `llvmpipe`)
     - `godot-4.7.2` + `forward_plus` (`vulkan` / Mesa `Lavapipe`)
   - Imports prepared PNGs into `.ctex` textures, builds `<material>.tres` with `--godot-res-prefix` rewriting, reloads and binds the material inside `pbr_preview_studio.tscn` (hero sphere, cube, swatch plane, normal-comparison pair, roughness/glass reference gallery), and exports verified `hero_turntable` and `normal_comparison` PNG screenshots.

---

## 2. Known Limitations

1. **Software Rendering Boundary:** All `Xvfb` (`llvmpipe` / `Lavapipe`) runs verify Godot material loading, shader compilation, and studio preview rendering in CPU software rasterization. They are **not** evidence of physical GPU driver compatibility or hardware GPU frame-rate performance.
2. **Analytical VRAM Figures Are Estimates:** `vram_estimator.py` computes exact pixel/mipmap/block counts (`BC7`, `BC5`, `BC4`, `ETC2`, `ASTC`), explicitly marked `"is_estimate": true`. Actual GPU allocations depend on platform import settings and driver alignment.
3. **8-Bit LDR Texture Pipeline:** Current processing targets standard 8-bit per channel PBR maps (`PNG`/`JPEG`/`WebP`/`TGA`/`BMP`/`TIFF`). 16-bit displacement heightmaps and 32-bit float HDR environment panoramas (`.exr`/`.hdr`) are outside the current scope.
4. **No Automated Legal Clearance:** `provenance.json` records contributor-supplied license metadata and SHA-256 hashes; human legal/license verification of third-party assets remains mandatory.

---

## 3. Chronological Development Log (`2026-11-30`)

- **Pre-Flight & Coordination:** Verified `origin/main` (`87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`), read Maintainer's review assignment (`2026-11-30T11:57:54Z`) delegating review of Draft PRs #4 (`fa34969`) and #7 (`66dd13d`) to Claude Code, opened Issue [#8](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/8), logged reservation on AI Teamboard [#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2#issuecomment-7277914816), and left branches #1, #4, #5, and #7 completely untouched.
- **Empirical Godot 4.6.3 / 4.7.2 Probe:** Verified all 18 `StandardMaterial3D` and 6 `ORMMaterial3D` properties and `BaseMaterial3D.TextureChannel` enum constants across both engines before writing `pbr_material_builder.gd`.
- **Issues Found & Fixed During Development:**
  1. `ruff` `RUF046` flagged redundant `int(round(...))` casts in `cli.py` and `processor.py` -> simplified to `round(...)`.
  2. `gdlint` flagged `max-returns` in `pbr_cli_entry.gd` `_execute()` and `EXE001` executable bit on `generate_synthetic_examples.py` -> extracted `_load_and_build_material()` and set `chmod +x`.

---

## 4. Handover Notes (Claude Code, Codex, and ChatGPT)

- **Merge Isolation:** `antigravity/toolkit-pbr-materials` touches zero shared root docs and keeps `tools/setup_environment.sh` byte-identical to PRs #4 and #7 so all open branches (`#1`, `#4`, `#5`, `#7`, and PBR Materials) merge cleanly in any order.
- **Independent Review Pointers for Claude Code:**
  1. `pbr_materials/python/io_safety.py`: Verify symlink rejection across ancestor chains, disjoint source/output enforcement, header-first memory budget rejection before `img.load()`, `bool`/`NaN`/`Inf` rejection, and `allow_nan=False` atomic JSON writes.
  2. `pbr_materials/python/processor.py`: Verify linearized sRGB + alpha-premultiplied downsampling, 3D tangent-normal renormalization, fail-closed `unknown` normal-map convention handling, and ORM channel order (`R=AO, G=Roughness, B=Metallic`).
  3. `pbr_materials/godot/addons/elysium_pbr_materials/pbr_material_builder.gd`: Verify `ORMMaterial3D` vs. `StandardMaterial3D` `.tres` serialization, `CACHE_MODE_IGNORE` reload verification, and `--godot-res-prefix` path rewriting.
