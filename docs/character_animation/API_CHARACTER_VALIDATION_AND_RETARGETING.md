# Public API: Character Validation, Animation Inspection & Retargeting

## 1. `ElysiumSkeletonValidator`

`res://addons/elysium_character_animation/skeleton_validator.gd`

### Key Methods

- `validate_character_rig(skeleton: Skeleton3D, meshes: Array[MeshInstance3D] = [], require_humanoid: bool = false, character_root: Node3D = null) -> Dictionary`
  - Returns `{ "valid": bool, "bone_count": int, "humanoid_mapped_count": int, "humanoid_map": Dictionary, "error_count": int, "warning_count": int, "diagnostics": Array[Dictionary] }`.
- `static build_humanoid_bone_map(skeleton: Skeleton3D, explicit_overrides: Dictionary = {}) -> Dictionary`
  - Maps skeleton bones onto Godot's `SkeletonProfileHumanoid` canonical names using exact names, Mixamo (`mixamorig_*`) and Blender/Unreal aliases (`pelvis`, `clavicle_l`, `thigh_l`, `calf_l`, etc.), plus `explicit_overrides`.

### Detected Defect Codes

| Code | Severity | Meaning & Actionable Recommendation |
| --- | --- | --- |
| `empty_skeleton` / `null_skeleton` | `ERROR` | `Skeleton3D` is null or defines 0 bones. |
| `empty_bone_name` / `duplicate_bone_name` | `ERROR` | Whitespace/empty or colliding bone names break `Skeleton3D:Bone` subnames. |
| `invalid_bone_parent` / `bone_hierarchy_cycle` | `ERROR` | Out-of-bounds parent index, self-parenting, or cyclic parent chain. |
| `zero_or_negative_rest_scale` | `ERROR` | Bone rest scale `<= 0.0001` collapses child transforms. |
| `non_uniform_bone_rest_scale` | `WARNING` | Non-uniform rest scale skews child rotations; freeze scale to `(1, 1, 1)`. |
| `mirrored_bone_rest_basis` | `ERROR` | Bone rest `basis.determinant() <= 0` (mirrored handedness). |
| `unapplied_character_scale` | `WARNING` | Non-unit `Node3D`/`Skeleton3D` scale (e.g., `0.01` cm-to-m FBX export). |
| `incomplete_humanoid_mapping` | `ERROR` | Missing one or more of the 17 core humanoid bones when `require_humanoid=true`. |
| `skin_bind_missing_bone` / `skin_bind_index_out_of_range` | `ERROR` | `Skin` bind points to a missing bone name or invalid bone index. |
| `invalid_vertex_bone_index` | `ERROR` | Surface `ARRAY_BONES` entry with positive weight points outside `[0, bone_count)`. |
| `unnormalized_vertex_weights` | `ERROR` | Surface `ARRAY_WEIGHTS` contains negative/NaN values or per-vertex sum `!= 1.0 +/- 0.02`. |

### Usage Example

```gdscript
var validator := ElysiumSkeletonValidator.new()
var report := validator.validate_character_rig($Skeleton3D, [$Skeleton3D/BodyMesh], true, self)
if not report["valid"]:
    for d in report["diagnostics"]:
        push_warning("[%s] %s -> %s" % [d["code"], d["message"], d["recommendation"]])
```

---

## 2. `ElysiumAnimationInspector`

`res://addons/elysium_character_animation/animation_inspector.gd`

### Key Methods

- `inspect_and_validate_player(anim_player: AnimationPlayer, profile_name: String = "standard", referenced_clips: Array[String] = []) -> Dictionary`
- `inspect_single_animation(anim: Animation, clip_name: String, root_node: Node, prof: Dictionary, diags: Array[Dictionary]) -> Dictionary`
- `validate_animation_tree(anim_tree: AnimationTree) -> Dictionary`
- `static validate_raw_keyframe_sequence(times: Array[float], clip_label: String = "raw_track") -> Array[Dictionary]`

### Validation Profiles

- `strict`: `max_tracks_per_clip = 96`, `max_keyframes_per_clip = 4000`, `fail_on_warnings = true`.
- `standard`: `max_tracks_per_clip = 160`, `max_keyframes_per_clip = 10000`, `fail_on_warnings = false`.
- `mobile_budget`: `max_tracks_per_clip = 64`, `max_keyframes_per_clip = 2000`, `fail_on_warnings = false`.

---

## 3. `ElysiumRetargetingAssistant`

`res://addons/elysium_character_animation/retargeting_assistant.gd`

### Non-Destructive Retargeting Example

```gdscript
var assistant := ElysiumRetargetingAssistant.new()
var overrides := {"custom_clavicle_L": "LeftShoulder"}

var compat := assistant.analyze_compatibility(source_skel, target_skel, overrides)
if compat["compatible"]:
    var res := assistant.retarget_animation_nondestructive(
        source_walk_anim,
        source_skel,
        target_skel,
        target_character_root,
        "Skeleton3D",
        overrides,
        true # compensate_rest_basis
    )
    if res["ok"]:
        var new_anim := res["animation"] as Animation
        target_anim_library.add_animation("walk_retargeted", new_anim)
```

### Supported vs. Unsupported Rig Topologies

- **Supported:** Biped humanoid skeletons (`SkeletonProfileHumanoid` names, Mixamo `mixamorig_*` rigs, standard Blender/Unreal biped naming) and custom rigs where `direct_bone_overrides` explicitly maps at least 4 compatible chains with orthonormal unit-scale rest poses.
- **Explicitly Unsupported (Refused or Flagged):**
  - Quadruped, arachnid, multi-limb, or mechanical turret rigs without explicit bone-pair overrides (`unsupported_rig_topology`).
  - Rigs with sheared / non-uniformly scaled bone rest matrices.
  - DCC-specific live IK constraints, bendy-bones/spline-IK, or cloth physics tracks (must be baked to FK rotation/root-position tracks prior to export).
