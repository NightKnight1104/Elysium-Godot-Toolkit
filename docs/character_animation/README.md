# Character & Animation Toolkit — Architecture Overview

## 1. Design Goals

The **Elysium Character & Animation Toolkit** provides reusable validation, customization, retargeting, and runtime animation management for Godot `4.6.3-stable` and `4.7.2-stable` without coupling to any specific game genre, external binary asset pack, or mandatory global singleton.

Key design pillars:

1. **Zero Mandatory Autoloads:** Every GDScript utility is an explicit `RefCounted` helper or non-destructive `@tool` `Control` dock.
2. **Strict Security Boundary:** Static inspection and validation (`char-anim inspect`, `validate`, `compare`, `report`, `preset-validate`) parse `.tscn`, `.tres`, `.gltf`, and `.json` files in pure Python without launching Godot. Any operation that boots a Godot project (`benchmark`, `--live-godot`) requires `--allow-project-execution`.
3. **Procedural & Deterministic Verification:** All demo skeletons, skinned `ArrayMesh` surfaces, BlendShape targets, animation clips, and deliberately invalid defect fixtures are 100% self-authored in deterministic code and plain-text `.tscn`/`.json` files.
4. **Honest Telemetry & Rendering Provenance:** Benchmark reports record `gpu_provenance` (`headless_or_dummy_no_gpu`, `cpu_software_rasterizer`, or `physical_or_virtualized_hardware_gpu`) so CPU software rasterizers (`llvmpipe` / `Lavapipe`) are never misrepresented as physical GPU measurements.

## 2. Package Layout

```text
character_animation/
├── README.md
├── __init__.py
├── char_anim_cli.py
├── python/
│   ├── __init__.py
│   ├── security_and_static_inspector.py  # Pure-Python .tscn/.tres/.gltf parser & security guards
│   ├── preset_validator.py               # Static BlendShape preset & catalog validator
│   ├── process_runner.py                 # Authorized Godot runner, timeout & GPU provenance
│   ├── report_and_compare.py             # JSON, XXE-safe JUnit XML, CSV, CSP HTML & diffs
│   └── cli.py                            # 6-subcommand `char-anim` CLI
└── godot/
    ├── project.godot
    ├── addons/elysium_character_animation/
    │   ├── plugin.cfg
    │   ├── plugin.gd                     # @tool EditorPlugin (non-destructive startup)
    │   ├── character_animation_dock.gd   # 4-tab inspector dock + EditorUndoRedoManager
    │   ├── skeleton_validator.gd         # Hierarchy, rest, scale, Skin, weights & humanoid audit
    │   ├── animation_inspector.gd        # AnimationPlayer/Library/Tree, tracks & keyframe audit
    │   ├── retargeting_assistant.gd      # Humanoid/alias mapping & non-destructive retargeting
    │   ├── morph_customizer.gd           # BlendShapes, symmetry, exclusivity, presets & Undo
    │   └── runtime_utilities.gd          # Locomotion FSM, layer blender, events, root motion & LOD
    └── demo/
        ├── procedural_character_factory.gd   # Self-authored 18-bone rig, 8 morphs & defect builder
        ├── demo_showcase_controller.gd
        ├── demo_showcase_scene.tscn
        ├── demo_verification_suite.gd        # In-engine positive, negative & 100-cycle leak checks
        ├── demo_cli_harness.gd               # SceneTree CLI & benchmark harness
        ├── fixtures/invalid_rig_and_anim_fixture.tscn
        └── presets/*.json
```

## 3. Character Setup Workflow

1. Attach a `Skeleton3D` with unit scale `(1, 1, 1)` and right-handed orthonormal rest poses under your character root `Node3D`.
2. Bind one or more skinned `MeshInstance3D` nodes (`mesh_inst.skin = skeleton.create_skin_from_rest_transforms()`).
3. Run `ElysiumSkeletonValidator.validate_character_rig()` and `ElysiumAnimationInspector.inspect_and_validate_player()` in editor or CI to verify bone hierarchy, normalized vertex weights, valid track paths, and `AnimationTree` bindings before runtime deployment.
