# Architecture, Naming Conventions, and Godot 4 Import Requirements

## 1. Component Architecture

```text
Elysium-Godot-Toolkit/
├── .github/workflows/pbr-materials-ci.yml
├── tools/
│   ├── setup_environment.sh          # Shared byte-identical environment bootstrap
│   └── run_pbr_materials.py          # Standalone CLI entrypoint
├── pbr_materials/
│   ├── __init__.py                   # Public Python API
│   ├── python/
│   │   ├── io_safety.py              # Symlink/traversal guards, finite numbers, memory budgets, atomic I/O
│   │   ├── conventions.py            # Suffix discovery, fail-closed ambiguity checks, packing presets
│   │   ├── validator.py              # Error/warning/info diagnostics & Godot import hints
│   │   ├── processor.py              # ORM packing/extraction, DX<->GL normals, domain-aware resampling
│   │   ├── vram_estimator.py         # Explicit analytical RAM/mipmap/block-compressed VRAM estimates
│   │   ├── provenance.py             # Attribution, license status, SHA-256 input/output audit trails
│   │   ├── runner.py                 # Isolated Godot 4 .tres builder & Xvfb preview orchestrator
│   │   ├── report.py                 # Strict RFC 8259 JSON, console, and offline escaped HTML reports
│   │   └── cli.py                    # 8 subcommands with exit codes 0 / 1 / 2
│   ├── godot/
│   │   ├── project.godot
│   │   ├── addons/elysium_pbr_materials/
│   │   │   ├── pbr_material_builder.gd  # ElysiumPbrMaterialBuilder (StandardMaterial3D & ORMMaterial3D)
│   │   │   └── pbr_cli_entry.{gd,tscn}  # CLI .tres generation, reload check & preview capture
│   │   ├── scenes/pbr_preview_studio.{gd,tscn}
│   │   └── tests/test_pbr_godot.gd
│   └── examples/generate_synthetic_examples.py
├── tests/pbr_materials/
└── docs/pbr_materials/
```

---

## 2. Supported PBR Texture Naming Conventions

`discover_textures_in_directory()` strips optional trailing resolution tokens (`_512`, `_1k`, `_2k`, `_4k`, `_1024`, `_2048`, `_4096`) and classifies stems case-insensitively:

| Canonical Slot (`PbrMapSlot`) | Recognized Filename Suffixes | Physical Domain |
| :--- | :--- | :--- |
| `albedo` | `_basecolor`, `_base_color`, `_albedo`, `_diffuse`, `_color`, `_col`, `_diff` | `srgb_color` |
| `normal` (`opengl`) | `_nor_gl`, `_normal_gl`, `_normal_opengl`, `_nrm_gl`, `-nor_gl` | `tangent_normal` (`+Y` up) |
| `normal` (`directx`) | `_nor_dx`, `_normal_dx`, `_normal_directx`, `_nrm_dx`, `-nor_dx` | `tangent_normal` (`-Y` down) |
| `normal` (`unknown`) | `_normal`, `_norm`, `_nrm`, `_nor` | `tangent_normal` (unmarked) |
| `roughness` | `_roughness`, `_rough`, `_rgh` | `linear_scalar` |
| `glossiness` | `_glossiness`, `_gloss`, `_gls`, `_smoothness` | `linear_scalar` (`255 - gloss`) |
| `metallic` | `_metallic`, `_metalness`, `_metal`, `_met`, `_mtl` | `linear_scalar` |
| `ao` | `_ambientocclusion`, `_ambient_occlusion`, `_occlusion`, `_ao` | `linear_scalar` |
| `height` | `_displacement`, `_heightmap`, `_height`, `_disp`, `_bump` | `linear_scalar` |
| `emission` | `_emissive`, `_emission`, `_emit` | `srgb_color` |
| `opacity` | `_opacity`, `_alpha`, `_mask` | `linear_mask` |
| `orm` / `arm` | `_orm`, `_arm` | `linear_packed` (`R=AO, G=Rough, B=Metal`) |
| `rma` | `_rma` | `linear_packed` (`R=Rough, G=Metal, B=AO`) |
| `mra` | `_mra` | `linear_packed` (`R=Metal, G=Rough, B=AO`) |

### Fail-Closed Ambiguity Policy

- Multiple files matching the same slot (e.g., `wood_nor_gl.png` and `wood_nor_dx.png`), simultaneous `roughness` + `glossiness` maps, or competing packed maps (`_orm` + `_rma`) are **never** resolved by guessing. They emit `severity = "error"` (`ambiguous_texture_slot` / `competing_material_workflow`, CLI exit code `1`) until resolved via `--map <slot>=<file>` or a manifest JSON.

---

## 3. Channel Packing Presets and Documented Defaults

Godot 4's `ORMMaterial3D.orm_texture` natively expects **`ORM`** channel ordering:

- **Red (`R`, channel `0`):** Ambient Occlusion (`ao_enabled = true`)
- **Green (`G`, channel `1`):** Roughness
- **Blue (`B`, channel `2`):** Metallic

When optional maps are absent during `pack_channels_to_image()`, documented neutral defaults are filled and logged in `transformations`:

- Missing `ao` -> `255` (`1.0`, unoccluded white so lighting is not darkened)
- Missing `roughness` -> `255` (`1.0`, rough surface fallback)
- Missing `metallic` -> `0` (`0.0`, non-metallic dielectric default)

---

## 4. Godot 4 Import Requirements & Renderer Differences (`gl_compatibility` vs. `forward_plus`)

1. **Texture Color-Space Import Settings (Godot 4):**
   - Godot 4 has **no per-texture sRGB import toggle** (that was Godot 3). Colour decoding is a property of the material sampler: `BaseMaterial3D` samples `albedo` and `emission` with the `source_color` hint (sRGB to linear), and every other map without it.
   - `orm`, `roughness`, `metallic`, `ao`, `height`, and `opacity` are therefore read as linear data with the default import settings. Do not gamma-convert them when exporting from a painting tool ($0.5^{2.2} \approx 0.218$ would make mid-roughness surfaces look glossy).
   - `normal` maps **must** use OpenGL `+Y` convention (or `process/normal_map_invert_y`) and should use `compress/normal_map = Enable` (`RGTC/BC5` on desktop, `EAC_RG11` on mobile export targets).
2. **`gl_compatibility` vs. `forward_plus` Material Differences (Verified on Godot `4.6.3` & `4.7.2`):**
   - **Height Mapping (`heightmap_enabled`):** Active parallax/height relief is supported in `forward_plus` (and `mobile`). Under `gl_compatibility`, Godot loads `.tres` materials with `heightmap_enabled = true` cleanly without errors, while rendering standard normal-mapped shading without deep parallax raymarching.
   - **Reflections & Tonemapping:** `forward_plus` evaluates multi-roughness GGX sky radiance mips and Vulkan HDR tonemapping, whereas `gl_compatibility` uses OpenGL ES 3 specular approximations.
   - **GPU Block Compression:** chosen per export platform, not per renderer: desktop targets use `S3TC`/`BPTC` (`BC1`-`BC7`) and `RGTC` (`BC4`/`BC5`); mobile targets use `ETC2`/`EAC` or `ASTC`.

---

## 5. Future Synergy with Visual Regression & Performance Monitor Modules

`pbr_materials/` operates with zero code dependency on Draft PR #4 (`perf_monitor/`) or Draft PR #7 (`visual_regression/`). Once merged to `main`, `pbr_preview_studio.tscn` can be driven directly by `ElysiumVrCaptureRig` to regression-test shader/material presets across engine upgrades while `ElysiumPerfMonitor` measures draw-call and VRAM deltas.
