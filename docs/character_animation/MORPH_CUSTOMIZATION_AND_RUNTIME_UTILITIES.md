# Morph Target Customization, Runtime Utilities & Editor Dock

## 1. BlendShape Character Customization (`ElysiumMorphCustomizer`)

`res://addons/elysium_character_animation/morph_customizer.gd`

`ElysiumMorphCustomizer` provides species- and asset-agnostic morph target discovery, constraints, presets, deterministic seeded generation, and Undo/Redo across one or more `MeshInstance3D` nodes.

### Example: Binding, Symmetry, Exclusivity, Presets & Seeded Generation

```gdscript
var customizer := ElysiumMorphCustomizer.new()
customizer.bind_meshes([$Skeleton3D/BodyMesh, $Skeleton3D/HeadMesh])

# Configure custom slider range & category
customizer.configure_morph("body_bulk", "body", 0.0, 1.0, 0.2)

# Link symmetrical L/R facial morphs
customizer.link_symmetric_pair("cheek_puff_l", "cheek_puff_r")
customizer.set_morph_value("cheek_puff_l", 0.6) # Mirrors 0.6 onto cheek_puff_r

# Allow asymmetrical scar/expression override when needed
customizer.symmetry_enabled = false
customizer.set_morph_value("cheek_puff_r", 0.15)

# Register mutually exclusive morphs & dependencies
var visor_excl: Array[String] = ["visor_closed", "brow_ridge"]
customizer.add_exclusive_group("visor_vs_brow", visor_excl)
customizer.add_dependency_rule("torso_taper", "body_bulk", 0.2)

# Deterministic character randomization from an integer seed
var preset_dict := customizer.randomize_character(4201, true)

# Validate against extreme morph stacking & restore preset safely
var check := customizer.validate_current_combination()
var restore := customizer.apply_preset_dict(preset_dict, true)
```

---

## 2. Modular Character Runtime Utilities (`ElysiumCharacterRuntime`)

`res://addons/elysium_character_animation/runtime_utilities.gd`

All runtime helpers are standalone `RefCounted` objects—no global autoloads or scene-tree singletons required:

1. **`LocomotionStateMachine`:**
   - Manages `IDLE`, `WALK`, `RUN`, `SPRINT`, `JUMP`, `FALL`, and `LAND` transitions with configurable speed thresholds (`walk_speed_threshold`, `run_speed_threshold`, `sprint_speed_threshold`), landing recovery hold (`landing_recovery_sec`), and normalized `blend_alpha`.
2. **`AnimationLayerBlender`:**
   - Evaluates a full-body locomotion clip alongside a masked upper-body action clip (`upper_body_bones`) with smooth weight ramping (`set_upper_body_action`, `clear_upper_body_action`, `step_weights`, `apply_layered_pose`).
3. **`AnimationEventDispatcher`:**
   - Dispatches time-keyed events (`footstep_l`, `footstep_r`, `melee_hit`) across normal forward playback and loop wraparounds (`curr_time < prev_time`) without double-firing on paused frames.
4. **`RootMotionCoordinator`:**
   - Switches cleanly between `MODE_CONTROLLER` (`velocity * delta`) and `MODE_ROOT_MOTION` (`AnimationMixer.get_root_motion_position()`), counting fallbacks (`fallback_warning_count`) if a clip lacks a configured `root_motion_track`.
5. **`AnimationLODBudgeter`:**
   - Classifies characters into `LOD0_FULL` (60 Hz), `LOD1_HALF` (30 Hz), `LOD2_QUARTER` (15 Hz), and `LOD3_OFFSCREEN` (5 Hz) based on camera distance and frustum visibility, enforces `max_skeleton_updates_per_frame`, and prioritizes characters by `frames_since_update * tier_weight` so distant crowds never starve while receiving accurate `effective_delta_sec`.

---

## 3. Godot `@tool` EditorPlugin (`Character & Animation` Dock)

Enabling `res://addons/elysium_character_animation/plugin.cfg` registers `ElysiumCharacterAnimationDock` in the bottom panel:

- **Four Inspection & Preview Tabs:** `Skeleton & Skin`, `Animation Audit`, `Retargeting`, and `Morph & Presets`.
- **`EditorUndoRedoManager` Integration:** Bone mapping overrides (`set_bone_override_with_undo`) and morph weight adjustments (`set_morph_with_undo`) commit reversible Undo/Redo actions to the Godot editor history.
- **Report Export:** `export_last_report_json(global_path)` exports structured diagnostics while rejecting path traversal and symbolic links.
- **Safe Startup:** Activating the plugin never modifies scenes or executes inspected project scripts automatically.
