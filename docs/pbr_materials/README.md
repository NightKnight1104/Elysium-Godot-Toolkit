# PBR Material Toolkit — Installation, Integration, and Examples

This directory contains the complete technical documentation for **Development Package 03: PBR Material Toolkit** (`antigravity/toolkit-pbr-materials`).

## Documentation Index

1. [**Installation, Integration & Examples (`README.md`)**](./README.md) — Setup, workflow walkthroughs, and integrating generated `.tres` materials and `addons/elysium_pbr_materials/` into external Godot 4 projects.
2. [**Architecture, Naming Conventions & Godot Import Rules (`ARCHITECTURE_AND_CONVENTIONS.md`)**](./ARCHITECTURE_AND_CONVENTIONS.md) — Module interfaces, supported filename suffixes, channel-packing presets (`ORM`, `ARM`, `RMA`, `MRA`), Godot `.import` settings, and `gl_compatibility` vs. `forward_plus` rendering differences.
3. [**Color Spaces, Vector Math, VRAM & Security (`MATH_COLORSPACE_AND_MEMORY.md`)**](./MATH_COLORSPACE_AND_MEMORY.md) — Exact sRGB/linear equations, normal-map unit-vector renormalization, analytical RAM/mipmap/GPU block-compression formulas, memory budgets, symlink/path-traversal guards, and atomic writes.
4. [**CLI Reference & Asset Provenance (`CLI_AND_PROVENANCE.md`)**](./CLI_AND_PROVENANCE.md) — All 8 CLI subcommands, exit codes (`0`, `1`, `2`), JSON manifest and provenance schemas, and license audit disclaimers.
5. [**Testing Matrix, Development Log & Handover (`TESTING_LOG_AND_HANDOVER.md`)**](./TESTING_LOG_AND_HANDOVER.md) — Executed `headless_logic` vs. `2 x 2` `Xvfb` rendering tests, known limitations, chronological engineering log, and handover notes.

---

## 1. Installation

Provision or verify the isolated Linux toolkit environment (`godot-4.6.3`, `godot-4.7.2`, `elysium-python` with `Pillow` + `NumPy`, `xvfb-run`, Mesa `llvmpipe` & `Lavapipe`):

```bash
bash tools/setup_environment.sh
bash tools/setup_environment.sh --check-only
```

No extra Python wheels or paid external services are required.

---

## 2. Worked End-to-End Examples

### Example A: Auto-Discovering and Preparing a Third-Party PBR Folder

Suppose `./raw_wood/` contains `oak_planks_basecolor_2k.png`, `oak_planks_nor_dx_2k.png`, `oak_planks_rough_2k.png`, and `oak_planks_ao_2k.png`:

```bash
# 1. Inspect color spaces, DirectX normal warning, and analytical VRAM estimates
elysium-python tools/run_pbr_materials.py analyze \
  --input-dir ./raw_wood \
  --author "Example Artist" \
  --source-name "Example CC0 Library" \
  --license-id "CC0-1.0" \
  --license-url "https://creativecommons.org/publicdomain/zero/1.0/"

# 2. Downsample to 1024px (linearized sRGB for albedo, vector-renormalized for normals),
#    invert DirectX (-Y) -> OpenGL (+Y) normal green channel, pack ORM (R=AO, G=Rough, B=0),
#    and build an ORMMaterial3D .tres for Godot 4
elysium-python tools/run_pbr_materials.py prepare \
  --input-dir ./raw_wood \
  --target-resolution 1024 \
  --godot godot-4.7.2 \
  --godot-res-prefix res://assets/materials/oak_planks \
  --author "Example Artist" \
  --source-name "Example CC0 Library" \
  --license-id "CC0-1.0" \
  --output ./prepared_oak_planks
```

### Example B: Resolving Competing / Ambiguous Textures Explicitly

If a folder contains both `brick_nor_gl.png` and `brick_nor_dx.png`, `analyze` exits with code `1` (`ambiguous_texture_slot`) rather than guessing. Select the intended file explicitly with `--map`:

```bash
elysium-python tools/run_pbr_materials.py prepare \
  --input-dir ./raw_brick \
  --map normal=brick_nor_gl.png \
  --output ./prepared_brick
```

---

## 3. Integrating into an External Godot 4 Project

1. Copy the prepared output folder (`textures/*.png`, `<material>.tres`, and `provenance.json`) into the matching directory inside your Godot 4 project (for example `res://assets/materials/oak_planks/`, matching `--godot-res-prefix`).
2. Open the project in Godot `4.6.3+` / `4.7.2+` (or run `godot --headless --editor --import`) and ensure Godot's texture import presets match `pbr_report.json`'s `godot_import_recommendations` (`sRGB` enabled only for Albedo/Emission; `Linear` for ORM/Roughness/Metallic/AO/Height; `Normal Map` compression enabled for `_nor_gl.png`).
3. Optional: Copy `pbr_materials/godot/addons/elysium_pbr_materials/` into your project's `res://addons/elysium_pbr_materials/` to invoke `ElysiumPbrMaterialBuilder.build_material_from_spec()` directly at runtime or from editor scripts.
