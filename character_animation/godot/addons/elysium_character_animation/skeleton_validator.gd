@tool
class_name ElysiumSkeletonValidator
extends RefCounted

const CORE_HUMANOID_BONES := [
	"Hips",
	"Spine",
	"Chest",
	"Neck",
	"Head",
	"LeftUpperArm",
	"LeftLowerArm",
	"LeftHand",
	"RightUpperArm",
	"RightLowerArm",
	"RightHand",
	"LeftUpperLeg",
	"LeftLowerLeg",
	"LeftFoot",
	"RightUpperLeg",
	"RightLowerLeg",
	"RightFoot",
]

const HUMANOID_ALIASES := {
	"pelvis": "Hips",
	"hips": "Hips",
	"spine": "Spine",
	"spine_01": "Spine",
	"chest": "Chest",
	"spine_02": "Chest",
	"upperchest": "UpperChest",
	"neck": "Neck",
	"head": "Head",
	"shoulder_l": "LeftShoulder",
	"clavicle_l": "LeftShoulder",
	"upperarm_l": "LeftUpperArm",
	"lowerarm_l": "LeftLowerArm",
	"forearm_l": "LeftLowerArm",
	"hand_l": "LeftHand",
	"shoulder_r": "RightShoulder",
	"clavicle_r": "RightShoulder",
	"upperarm_r": "RightUpperArm",
	"lowerarm_r": "RightLowerArm",
	"forearm_r": "RightLowerArm",
	"hand_r": "RightHand",
	"upperleg_l": "LeftUpperLeg",
	"thigh_l": "LeftUpperLeg",
	"lowerleg_l": "LeftLowerLeg",
	"calf_l": "LeftLowerLeg",
	"foot_l": "LeftFoot",
	"upperleg_r": "RightUpperLeg",
	"thigh_r": "RightUpperLeg",
	"lowerleg_r": "RightLowerLeg",
	"calf_r": "RightLowerLeg",
	"foot_r": "RightFoot",
}


func validate_character_rig(
	skeleton: Skeleton3D,
	meshes: Array[MeshInstance3D] = [],
	require_humanoid: bool = false,
	character_root: Node3D = null
) -> Dictionary:
	var diags: Array[Dictionary] = []
	if skeleton == null or not is_instance_valid(skeleton):
		diags.append(
			_diag(
				"null_skeleton",
				"ERROR",
				"Skeleton3D",
				"Skeleton3D reference is null or freed.",
				"Pass a valid live Skeleton3D node."
			)
		)
		return _summarize(diags, 0, {})

	var bone_count := skeleton.get_bone_count()
	if bone_count == 0:
		diags.append(
			_diag(
				"empty_skeleton",
				"ERROR",
				str(skeleton.name),
				"Skeleton3D has 0 bones.",
				"Import or construct at least a root bone before skinning."
			)
		)
		return _summarize(diags, 0, {})

	_check_bone_hierarchy_and_rests(skeleton, diags)
	if character_root != null and is_instance_valid(character_root):
		_check_character_transform(character_root, diags)
	_check_character_transform(skeleton, diags)

	var humanoid_map := build_humanoid_bone_map(skeleton)
	if require_humanoid:
		_check_humanoid_completeness(skeleton, humanoid_map, diags)

	for mi in meshes:
		if mi != null and is_instance_valid(mi):
			_check_skin_and_mesh_weights(skeleton, mi, diags)

	return _summarize(diags, bone_count, humanoid_map)


static func build_humanoid_bone_map(
	skeleton: Skeleton3D, explicit_overrides: Dictionary = {}
) -> Dictionary:
	var profile := SkeletonProfileHumanoid.new()
	var valid_profile_names := {}
	for i in range(profile.bone_size):
		valid_profile_names[profile.get_bone_name(i)] = true

	var mapped := {}
	for b_idx in range(skeleton.get_bone_count()):
		var raw_name := skeleton.get_bone_name(b_idx)
		if explicit_overrides.has(raw_name):
			mapped[str(explicit_overrides[raw_name])] = raw_name
			continue
		if valid_profile_names.has(raw_name):
			mapped[raw_name] = raw_name
			continue
		var norm := _normalize_bone_key(raw_name)
		if HUMANOID_ALIASES.has(norm):
			var canonical := str(HUMANOID_ALIASES[norm])
			if not mapped.has(canonical):
				mapped[canonical] = raw_name
	return mapped


static func _normalize_bone_key(raw_name: String) -> String:
	var s := raw_name.strip_edges()
	if s.contains(":"):
		s = s.substr(s.find(":") + 1)
	s = s.to_lower().replace(".", "_").replace("-", "_").replace(" ", "_")
	if s.begins_with("mixamorig_"):
		s = s.substr(10)
	if s.begins_with("def_"):
		s = s.substr(4)
	return s


func _check_bone_hierarchy_and_rests(skeleton: Skeleton3D, diags: Array[Dictionary]) -> void:
	var bcount := skeleton.get_bone_count()
	var seen_names := {}
	var root_bones: Array[String] = []

	for idx in range(bcount):
		var bname := skeleton.get_bone_name(idx).strip_edges()
		var label := "%s:%s" % [str(skeleton.name), bname if not bname.is_empty() else str(idx)]
		if bname.is_empty():
			diags.append(
				_diag(
					"empty_bone_name",
					"ERROR",
					label,
					"Bone #%d has an empty or whitespace-only name." % idx,
					"Assign unique descriptive bone names."
				)
			)
		elif seen_names.has(bname):
			diags.append(
				_diag(
					"duplicate_bone_name",
					"ERROR",
					label,
					"Duplicate bone name '%s' at index %d." % [bname, idx],
					"Ensure every bone in Skeleton3D has a unique name."
				)
			)
		else:
			seen_names[bname] = idx

		var parent := skeleton.get_bone_parent(idx)
		if parent == -1:
			root_bones.append(bname)
		elif parent < -1 or parent >= bcount or parent == idx:
			diags.append(
				_diag(
					"invalid_bone_parent",
					"ERROR",
					label,
					"Bone '%s' has invalid parent index %d." % [bname, parent],
					"Set bone parent to -1 or a valid ancestor index."
				)
			)
		elif _has_parent_cycle(skeleton, idx, bcount):
			diags.append(
				_diag(
					"bone_hierarchy_cycle",
					"ERROR",
					label,
					"Cycle detected in bone parent chain starting at '%s'." % bname,
					"Break cyclic parent assignments in Skeleton3D."
				)
			)

		_check_single_bone_rest(skeleton.get_bone_rest(idx), label, diags)

	if root_bones.size() > 1:
		(
			diags
			. append(
				_diag(
					"multiple_root_bones",
					"WARNING",
					str(skeleton.name),
					"Skeleton has %d root bones (%s)." % [root_bones.size(), str(root_bones)],
					"Add a single 'Root' or 'Hips' root bone for predictable root motion and retargeting."
				)
			)
		)


func _check_single_bone_rest(rest: Transform3D, label: String, diags: Array[Dictionary]) -> void:
	if not rest.is_finite():
		diags.append(
			_diag(
				"non_finite_bone_rest",
				"ERROR",
				label,
				"Bone rest Transform3D contains NaN or Infinity.",
				"Recompute finite rest transforms before exporting."
			)
		)
		return
	var sc := rest.basis.get_scale()
	if sc.x <= 0.0001 or sc.y <= 0.0001 or sc.z <= 0.0001:
		diags.append(
			_diag(
				"zero_or_negative_rest_scale",
				"ERROR",
				label,
				"Bone rest has zero/negative scale %s." % str(sc),
				"Apply positive unit scale (1, 1, 1) to all skeleton bones."
			)
		)
	elif absf(sc.x - sc.y) > 0.02 or absf(sc.y - sc.z) > 0.02:
		diags.append(
			_diag(
				"non_uniform_bone_rest_scale",
				"WARNING",
				label,
				"Non-uniform bone rest scale %s can shear child rotations." % str(sc),
				"Freeze bone scale to uniform (1, 1, 1) in your DCC rig."
			)
		)
	if rest.basis.determinant() <= 0.0:
		diags.append(
			_diag(
				"mirrored_bone_rest_basis",
				"ERROR",
				label,
				"Bone rest basis determinant <= 0 (inverted/mirrored handedness).",
				"Recalculate bone roll/axes with right-handed orthonormal basis."
			)
		)


func _check_character_transform(node: Node3D, diags: Array[Dictionary]) -> void:
	var sc := node.scale
	if not sc.is_finite() or sc.x <= 0.0001 or sc.y <= 0.0001 or sc.z <= 0.0001:
		diags.append(
			_diag(
				"invalid_character_scale",
				"ERROR",
				str(node.name),
				"Node3D '%s' has invalid scale %s." % [str(node.name), str(sc)],
				"Keep character root and Skeleton3D scale positive and uniform."
			)
		)
	elif not sc.is_equal_approx(Vector3.ONE):
		(
			diags
			. append(
				_diag(
					"unapplied_character_scale",
					"WARNING",
					str(node.name),
					(
						"Node3D '%s' has non-unit scale %s (common 0.01 FBX scale mismatch)."
						% [str(node.name), str(sc)]
					),
					"Apply unit scale (1, 1, 1) at import so physics capsules and root motion match meters."
				)
			)
		)


func _check_humanoid_completeness(
	skeleton: Skeleton3D, humanoid_map: Dictionary, diags: Array[Dictionary]
) -> void:
	var missing: Array[String] = []
	for req in CORE_HUMANOID_BONES:
		if not humanoid_map.has(req):
			missing.append(req)
	if not missing.is_empty():
		(
			diags
			. append(
				_diag(
					"incomplete_humanoid_mapping",
					"ERROR",
					str(skeleton.name),
					"Missing %d required humanoid bone(s): %s" % [missing.size(), str(missing)],
					"Provide explicit bone overrides or rename rig bones to SkeletonProfileHumanoid names."
				)
			)
		)


func _check_skin_and_mesh_weights(
	skeleton: Skeleton3D, mi: MeshInstance3D, diags: Array[Dictionary]
) -> void:
	var bcount := skeleton.get_bone_count()
	var skin := mi.skin
	if skin != null:
		for bind_i in range(skin.get_bind_count()):
			var bname := skin.get_bind_name(bind_i)
			var bbone := skin.get_bind_bone(bind_i)
			if not bname.is_empty() and skeleton.find_bone(bname) == -1:
				diags.append(
					_diag(
						"skin_bind_missing_bone",
						"ERROR",
						"%s:%s" % [str(mi.name), bname],
						"Skin bind #%d references missing bone '%s'." % [bind_i, bname],
						"Re-bind Skin against target Skeleton3D or update bind bone names."
					)
				)
			elif bname.is_empty() and (bbone < 0 or bbone >= bcount):
				diags.append(
					_diag(
						"skin_bind_index_out_of_range",
						"ERROR",
						str(mi.name),
						"Skin bind #%d bone index %d outside [0, %d)." % [bind_i, bbone, bcount],
						"Rebuild Skin binds to match Skeleton3D bone count."
					)
				)

	var arr_mesh := mi.mesh as ArrayMesh
	if arr_mesh == null:
		return
	for surf_i in range(arr_mesh.get_surface_count()):
		_check_surface_skin_arrays(arr_mesh.surface_get_arrays(surf_i), bcount, mi, surf_i, diags)


func _check_surface_skin_arrays(
	arrays: Array, bcount: int, mi: MeshInstance3D, surf_i: int, diags: Array[Dictionary]
) -> void:
	if arrays.size() <= Mesh.ARRAY_WEIGHTS:
		return
	var bones_v: Variant = arrays[Mesh.ARRAY_BONES]
	var weights_v: Variant = arrays[Mesh.ARRAY_WEIGHTS]
	if typeof(bones_v) != TYPE_PACKED_INT32_ARRAY or typeof(weights_v) != TYPE_PACKED_FLOAT32_ARRAY:
		return
	var bone_ids := bones_v as PackedInt32Array
	var weights := weights_v as PackedFloat32Array
	if bone_ids.is_empty() or bone_ids.size() != weights.size():
		return

	var influences := 4 if (bone_ids.size() % 4 == 0) else 8
	var vert_cnt := bone_ids.size() / influences
	var bad_idx_cnt := 0
	var bad_sum_cnt := 0

	for v_i in range(vert_cnt):
		var w_sum := 0.0
		var base := v_i * influences
		for k in range(influences):
			var w := weights[base + k]
			var b_id := bone_ids[base + k]
			if is_nan(w) or is_inf(w) or w < 0.0:
				bad_sum_cnt += 1
			else:
				w_sum += w
			if w > 0.0 and (b_id < 0 or b_id >= bcount):
				bad_idx_cnt += 1
		if absf(w_sum - 1.0) > 0.02:
			bad_sum_cnt += 1

	var target_lbl := "%s[surface %d]" % [str(mi.name), surf_i]
	if bad_idx_cnt > 0:
		diags.append(
			_diag(
				"invalid_vertex_bone_index",
				"ERROR",
				target_lbl,
				"%d vertex bone influence(s) reference out-of-bounds bone indices." % bad_idx_cnt,
				"Clamp or remap ARRAY_BONES indices into [0, skeleton.get_bone_count())."
			)
		)
	if bad_sum_cnt > 0:
		diags.append(
			_diag(
				"unnormalized_vertex_weights",
				"ERROR",
				target_lbl,
				"%d vertex weight group(s) are negative, NaN, or do not sum to 1.0." % bad_sum_cnt,
				"Normalize skinning weights per vertex so active influences sum to 1.0."
			)
		)


static func _has_parent_cycle(skeleton: Skeleton3D, start_idx: int, bcount: int) -> bool:
	var cur := skeleton.get_bone_parent(start_idx)
	var steps := 0
	while cur >= 0 and cur < bcount:
		if cur == start_idx or steps > bcount:
			return true
		cur = skeleton.get_bone_parent(cur)
		steps += 1
	return false


static func _diag(
	code: String, severity: String, target: String, msg: String, rec: String
) -> Dictionary:
	return {
		"code": code,
		"severity": severity,
		"target": target,
		"message": msg,
		"recommendation": rec,
	}


static func _summarize(
	diags: Array[Dictionary], bone_count: int, humanoid_map: Dictionary
) -> Dictionary:
	var errors := 0
	var warnings := 0
	for d in diags:
		if str(d["severity"]) == "ERROR":
			errors += 1
		elif str(d["severity"]) == "WARNING":
			warnings += 1
	return {
		"valid": errors == 0,
		"bone_count": bone_count,
		"humanoid_mapped_count": humanoid_map.size(),
		"humanoid_map": humanoid_map,
		"error_count": errors,
		"warning_count": warnings,
		"diagnostics": diags,
	}
