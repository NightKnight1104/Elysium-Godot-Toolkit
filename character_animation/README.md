# Elysium Character & Animation Toolkit for Godot 4

A standalone, MIT-licensed character rig validation, animation inspection, non-destructive humanoid retargeting, BlendShape morph customization, and runtime locomotion/LOD toolkit for **Godot 4.6.3-stable** and **Godot 4.7.2-stable**.

## Core Capabilities

- **Character, Skeleton, Skin & Vertex-Weight Validation (`ElysiumSkeletonValidator`):** Audits `Skeleton3D` hierarchies, parent cycles, duplicate/empty bone names, zero/non-uniform/mirrored rest transforms, character root scale mismatches, `Skin` bind validity, `ARRAY_BONES`/`ARRAY_WEIGHTS` index bounds and normalization (`sum == 1.0`), and `SkeletonProfileHumanoid` mappings.
- **Animation & `AnimationTree` Inspection (`ElysiumAnimationInspector`):** Validates `AnimationPlayer`, `AnimationLibrary`, and `AnimationTree` setups; catches missing node/bone track paths, unsorted/duplicate/NaN keyframes, unnormalized rotation quaternions, empty/unused clips, root-motion track errors, and budget overflows across `strict`, `standard`, and `mobile_budget` profiles.
- **Safe Non-Destructive Retargeting (`ElysiumRetargetingAssistant`):** Analyzes source-to-target humanoid/alias compatibility (`SkeletonProfileHumanoid`, `mixamorig_*`, Blender/DCC aliases, explicit bone overrides), measures rest-pose mismatch angles and hip-height ratios, generates new retargeted `Animation` resources without mutating source clips, and emits before/after validation reports.
- **BlendShape Morph & Customization Framework (`ElysiumMorphCustomizer`):** Discovers normalized and relative BlendShapes, enforces slider ranges, categories (`body`, `face`), symmetrical L/R linking & asymmetrical overrides, mutual-exclusion groups, morph dependencies, extreme-sum warnings, JSON preset serialization, deterministic seeded generation, and Undo/Redo history.
- **Zero-Singleton Runtime Utilities (`ElysiumCharacterRuntime`):** Modular `LocomotionStateMachine` (`IDLE`, `WALK`, `RUN`, `SPRINT`, `JUMP`, `FALL`, `LAND`), `AnimationLayerBlender` (upper/lower-body masking), loop-safe `AnimationEventDispatcher`, `RootMotionCoordinator`, and starvation-free `AnimationLODBudgeter`.
- **Security-Separated Python CLI & `@tool` Editor Dock:** Static CLI commands (`inspect`, `validate`, `compare`, `report`, `preset-validate`) parse `.tscn`/`.tres`/`.gltf`/JSON in pure Python and **never** launch Godot or execute untrusted GDScript. Live Godot execution (`benchmark`, `--live-godot`) requires explicit `--allow-project-execution`.

## Quick Start

### 1. Addon Installation

Copy `character_animation/godot/addons/elysium_character_animation/` into your Godot 4 project's `res://addons/elysium_character_animation/` directory and optionally enable **Elysium Character & Animation Toolkit** in **Project -> Project Settings -> Plugins**.

### 2. Static Inspection, Validation & Preset Checks (Zero Godot Execution)

```bash
# Statically inspect .tscn / .tres / .gltf files in pure Python
./character_animation/char_anim_cli.py inspect \
  --path character_animation/godot/demo/demo_showcase_scene.tscn

# Statically validate character scenes against a profile
./character_animation/char_anim_cli.py validate \
  --path character_animation/godot/demo/demo_showcase_scene.tscn \
  --profile standard

# Statically validate a BlendShape customization preset against a morph catalog
./character_animation/char_anim_cli.py preset-validate \
  --preset character_animation/godot/demo/presets/valid_athletic_preset.json \
  --catalog character_animation/godot/demo/presets/morph_catalog.json
```

### 3. Authorized Live Godot Verification & Multi-Character Benchmarks

```bash
# Live in-engine validation exporting JSON, JUnit XML, CSV & CSP HTML reports
./character_animation/char_anim_cli.py validate \
  --path character_animation/godot \
  --live-godot \
  --allow-project-execution \
  --godot-bin godot-4.6.3 \
  --json-out /tmp/char_anim/report.json \
  --junit-out /tmp/char_anim/junit.xml \
  --csv-out /tmp/char_anim/report.csv \
  --html-out /tmp/char_anim/report.html

# Run full pytest suite & multi-character scaling benchmarks (1..96 characters)
./tools/run_character_animation_tests.py
./tools/run_character_animation_benchmarks.py --counts 1,8,32,64,96 --frames 30
```

## Documentation

- [Architecture & Module Overview](../docs/character_animation/README.md)
- [Public API: Skeleton Validation, Animation Inspection & Retargeting](../docs/character_animation/API_CHARACTER_VALIDATION_AND_RETARGETING.md)
- [Morph Target Customization, Runtime Utilities & Editor Dock](../docs/character_animation/MORPH_CUSTOMIZATION_AND_RUNTIME_UTILITIES.md)
- [Security Model, Benchmarks, Asset Provenance, Limitations & Troubleshooting](../docs/character_animation/SECURITY_BENCHMARKS_PROVENANCE_AND_TROUBLESHOOTING.md)

## License

MIT License — part of the public `NightKnight1104/Elysium-Godot-Toolkit` repository.
