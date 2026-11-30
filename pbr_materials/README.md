# Elysium PBR Material Toolkit (`pbr_materials/`)

A standalone, zero-paid-dependency **PBR Texture Processing, Validation, Provenance, and Godot 4 Material Generation Toolkit** (verified on official Linux builds `4.6.3-stable` and `4.7.2-stable` across `gl_compatibility` and `forward_plus`).

## Module Layout

- `pbr_materials/python/`: Typed Python 3.10+ toolkit (`Pillow` + `NumPy` only) covering path/symlink/memory-budget safety (`io_safety.py`), suffix auto-discovery & ambiguity checks (`conventions.py`), color-space & normal-vector validation (`validator.py`), ORM packing/extraction, DirectX/OpenGL normal conversion & linearized resampling (`processor.py`), analytical VRAM estimation (`vram_estimator.py`), provenance manifests (`provenance.py`), Godot `.tres` runner (`runner.py`), JSON/HTML reporting (`report.py`), and CLI (`cli.py`).
- `pbr_materials/godot/`: Standalone Godot 4 project and reusable addon (`addons/elysium_pbr_materials/`) featuring `ElysiumPbrMaterialBuilder` (`StandardMaterial3D` & `ORMMaterial3D` `.tres` creation + reload verification) and `pbr_preview_studio.tscn` (spheres, cubes, planes, normal-map comparison, roughness/transparency gallery, and multi-angle studio lighting).
- `pbr_materials/examples/`: Deterministic procedural generator (`generate_synthetic_examples.py`) producing MIT-licensed `brushed_steel` (DirectX normal + AO/Roughness/Metallic/Height) and `etched_copper_glass` (Glossiness + Opacity + Emission) example sets.
- `tools/run_pbr_materials.py`: Standalone CLI entrypoint.
- `tests/pbr_materials/`: Deterministic unit tests + live `2 x 2` (`4.6.3` / `4.7.2` x `gl_compatibility` / `forward_plus`) integration tests.
- `docs/pbr_materials/`: Complete English reference documentation.

## Quickstart

```bash
# 1. Ensure toolkit environment is provisioned
bash tools/setup_environment.sh

# 2. Generate MIT-licensed synthetic example textures
elysium-python pbr_materials/examples/generate_synthetic_examples.py \
  --output evidence/pbr_examples

# 3. Validate, convert DirectX -> OpenGL normals, pack ORM, record SHA-256 provenance,
#    build & verify Godot .tres material, and render studio preview PNGs
elysium-python tools/run_pbr_materials.py prepare \
  --manifest evidence/pbr_examples/brushed_steel/manifest.json \
  --godot godot-4.7.2 \
  --godot-res-prefix res://assets/materials/brushed_steel \
  --render-preview \
  --renderer forward_plus \
  --xvfb \
  --output evidence/prepared_brushed_steel
```

See [`docs/pbr_materials/README.md`](../docs/pbr_materials/README.md) for complete documentation.
