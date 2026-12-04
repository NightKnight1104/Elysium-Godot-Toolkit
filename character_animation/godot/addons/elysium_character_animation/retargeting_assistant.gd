@tool
class_name ElysiumRetargetingAssistant
extends RefCounted

const MIN_HUMANOID_CORE_RATIO := 0.50


func analyze_compatibility(
	source_skel: Skeleton3D, target_skel: Skeleton3D, direct_bone_overrides: Dictionary = {}
) -> Dictionary:
	var diags: Array[Dictionary] = []
	if (
		source_skel == null
		or target_skel == null
		or not is_instance_valid(source_skel)
		or not is_instance_valid(target_skel)
	):
		return {
			"compatible": false,
			"error": "null_source_or_target_skeleton",
			"bone_pair_map": {},
			"diagnostics": diags,
		}

	var src_hum := ElysiumSkeletonValidator.build_humanoid_bone_map(source_skel)
	var dst_hum := ElysiumSkeletonValidator.build_humanoid_bone_map(target_skel)
	var pair_map := _build_pair_map(
		source_skel, target_skel, src_hum, dst_hum, direct_bone_overrides
	)

	var matched_core := 0
	for cb in ElysiumSkeletonValidator.CORE_HUMANOID_BONES:
		if src_hum.has(cb) and dst_hum.has(cb):
			matched_core += 1
	var core_ratio := (
		float(matched_core) / float(ElysiumSkeletonValidator.CORE_HUMANOID_BONES.size())
	)

	var unmapped_src: Array[String] = []
	for i in range(source_skel.get_bone_count()):
		var bname := source_skel.get_bone_name(i)
		if not pair_map.has(bname):
			unmapped_src.append(bname)

	var mismatch_angles := _check_rest_mismatches(source_skel, target_skel, pair_map, diags)
	var height_scale := _compute_hips_height_ratio(source_skel, target_skel, src_hum, dst_hum)

	var compatible := true
	if core_ratio < MIN_HUMANOID_CORE_RATIO and pair_map.size() < 4:
		compatible = false
		(
			diags
			. append(
				{
					"code": "unsupported_rig_topology",
					"severity": "ERROR",
					"target": "%s->%s" % [str(source_skel.name), str(target_skel.name)],
					"message":
					(
						(
							"Humanoid coverage %.0f%% (< 50%%) and only %d mapped bones; "
							% [core_ratio * 100.0, pair_map.size()]
						)
						+ "non-humanoid/incompatible rig requires explicit bone overrides."
					),
					"recommendation":
					"Supply explicit direct_bone_overrides or use compatible humanoid rigs.",
				}
			)
		)

	return {
		"compatible": compatible,
		"mapped_bone_count": pair_map.size(),
		"core_humanoid_coverage": snappedf(core_ratio, 0.001),
		"hips_height_scale_ratio": snappedf(height_scale, 0.001),
		"bone_pair_map": pair_map,
		"unmapped_source_bones": unmapped_src,
		"rest_mismatch_deg": mismatch_angles,
		"diagnostics": diags,
	}


func retarget_animation_nondestructive(
	source_anim: Animation,
	source_skel: Skeleton3D,
	target_skel: Skeleton3D,
	target_root_node: Node,
	target_skeleton_relpath: String = "Skeleton3D",
	direct_bone_overrides: Dictionary = {},
	compensate_rest_basis: bool = true
) -> Dictionary:
	if source_anim == null:
		return {"ok": false, "error": "null_source_animation"}
	var compat := analyze_compatibility(source_skel, target_skel, direct_bone_overrides)
	if not bool(compat["compatible"]):
		return {"ok": false, "error": "incompatible_skeletons", "compatibility": compat}

	var pair_map: Dictionary = compat["bone_pair_map"]
	var scale_ratio := float(compat["hips_height_scale_ratio"])
	var inspector := ElysiumAnimationInspector.new()
	var before_diags: Array[Dictionary] = []
	var before_metrics := inspector.inspect_single_animation(
		source_anim, "source_clip", source_skel.get_parent(), {}, before_diags
	)

	var retargeted := Animation.new()
	retargeted.length = source_anim.length
	retargeted.loop_mode = source_anim.loop_mode
	retargeted.step = source_anim.step

	var skipped_tracks: Array[String] = []
	var remapped_tracks := 0

	for t_i in range(source_anim.get_track_count()):
		var src_np := source_anim.track_get_path(t_i)
		var ttype := source_anim.track_get_type(t_i)
		if src_np.get_subname_count() == 0:
			skipped_tracks.append(str(src_np))
			continue
		var src_bone := str(src_np.get_subname(0))
		if not pair_map.has(src_bone):
			skipped_tracks.append(str(src_np))
			continue
		var dst_bone := str(pair_map[src_bone])
		var dst_np := NodePath("%s:%s" % [target_skeleton_relpath, dst_bone])
		_copy_and_adapt_bone_track(
			source_anim,
			t_i,
			retargeted,
			dst_np,
			source_skel,
			target_skel,
			{
				"src_bone": src_bone,
				"dst_bone": dst_bone,
				"scale_ratio": scale_ratio,
				"compensate_rest": compensate_rest_basis,
			}
		)
		remapped_tracks += 1

	var after_diags: Array[Dictionary] = []
	var after_metrics := inspector.inspect_single_animation(
		retargeted, "retargeted_clip", target_root_node, {}, after_diags
	)
	var after_errors := 0
	for d in after_diags:
		if str(d["severity"]) == "ERROR":
			after_errors += 1

	return {
		"ok": after_errors == 0 and remapped_tracks > 0,
		"animation": retargeted,
		"remapped_track_count": remapped_tracks,
		"skipped_tracks": skipped_tracks,
		"compatibility": compat,
		"before_report": {"metrics": before_metrics, "diagnostics": before_diags},
		"after_report":
		{
			"metrics": after_metrics,
			"error_count": after_errors,
			"diagnostics": after_diags,
		},
	}


func _build_pair_map(
	source_skel: Skeleton3D,
	target_skel: Skeleton3D,
	src_hum: Dictionary,
	dst_hum: Dictionary,
	overrides: Dictionary
) -> Dictionary:
	var pair_map := {}
	for canonical in src_hum.keys():
		if dst_hum.has(canonical):
			pair_map[str(src_hum[canonical])] = str(dst_hum[canonical])

	for i in range(source_skel.get_bone_count()):
		var sb := source_skel.get_bone_name(i)
		if not pair_map.has(sb) and target_skel.find_bone(sb) != -1:
			pair_map[sb] = sb

	for ov_k in overrides.keys():
		var sb_ov := str(ov_k)
		var db_ov := str(overrides[ov_k])
		if source_skel.find_bone(sb_ov) != -1 and target_skel.find_bone(db_ov) != -1:
			pair_map[sb_ov] = db_ov
	return pair_map


func _check_rest_mismatches(
	source_skel: Skeleton3D, target_skel: Skeleton3D, pair_map: Dictionary, diags: Array[Dictionary]
) -> Dictionary:
	var angles := {}
	for sb_v in pair_map.keys():
		var sb := str(sb_v)
		var db := str(pair_map[sb])
		var s_idx := source_skel.find_bone(sb)
		var d_idx := target_skel.find_bone(db)
		if s_idx == -1 or d_idx == -1:
			continue
		var sq := source_skel.get_bone_rest(s_idx).basis.orthonormalized().get_rotation_quaternion()
		var dq := target_skel.get_bone_rest(d_idx).basis.orthonormalized().get_rotation_quaternion()
		var deg := snappedf(rad_to_deg(sq.angle_to(dq)), 0.01)
		angles[sb] = deg
		if deg > 20.0:
			(
				diags
				. append(
					{
						"code": "rest_orientation_mismatch",
						"severity": "WARNING",
						"target": "%s->%s" % [sb, db],
						"message":
						"Rest basis differs by %.1f deg; enable rest-basis compensation." % deg,
						"recommendation": "Keep compensate_rest_basis=true when retargeting.",
					}
				)
			)
	return angles


static func _compute_hips_height_ratio(
	source_skel: Skeleton3D, target_skel: Skeleton3D, src_hum: Dictionary, dst_hum: Dictionary
) -> float:
	var s_hips := str(src_hum.get("Hips", ""))
	var d_hips := str(dst_hum.get("Hips", ""))
	var s_i := source_skel.find_bone(s_hips) if not s_hips.is_empty() else 0
	var d_i := target_skel.find_bone(d_hips) if not d_hips.is_empty() else 0
	if (
		s_i < 0
		or s_i >= source_skel.get_bone_count()
		or d_i < 0
		or d_i >= target_skel.get_bone_count()
	):
		return 1.0
	var sy := absf(source_skel.get_bone_global_rest(s_i).origin.y)
	var dy := absf(target_skel.get_bone_global_rest(d_i).origin.y)
	if sy < 0.05 or dy < 0.05:
		return 1.0
	return clampf(dy / sy, 0.1, 10.0)


func _copy_and_adapt_bone_track(
	src_anim: Animation,
	src_t: int,
	dst_anim: Animation,
	dst_np: NodePath,
	src_skel: Skeleton3D,
	dst_skel: Skeleton3D,
	opts: Dictionary
) -> void:
	var ttype := src_anim.track_get_type(src_t)
	var src_bone := str(opts["src_bone"])
	var dst_bone := str(opts["dst_bone"])
	var scale_ratio := float(opts["scale_ratio"])
	var compensate_rest := bool(opts["compensate_rest"])

	var new_t := dst_anim.add_track(ttype)
	dst_anim.track_set_path(new_t, dst_np)
	dst_anim.track_set_interpolation_type(new_t, src_anim.track_get_interpolation_type(src_t))

	var s_idx := src_skel.find_bone(src_bone)
	var d_idx := dst_skel.find_bone(dst_bone)
	var rest_delta_q := Quaternion.IDENTITY
	if compensate_rest and s_idx != -1 and d_idx != -1:
		var sq := src_skel.get_bone_rest(s_idx).basis.orthonormalized().get_rotation_quaternion()
		var dq := dst_skel.get_bone_rest(d_idx).basis.orthonormalized().get_rotation_quaternion()
		rest_delta_q = (dq * sq.inverse()).normalized()

	var is_hips_or_root := dst_bone.to_lower() in ["root", "hips", "pelvis"]
	for k_i in range(src_anim.track_get_key_count(src_t)):
		var kt := src_anim.track_get_key_time(src_t, k_i)
		var kv: Variant = src_anim.track_get_key_value(src_t, k_i)
		if ttype == Animation.TYPE_ROTATION_3D and typeof(kv) == TYPE_QUATERNION:
			var rot_q := ((kv as Quaternion) * rest_delta_q).normalized()
			dst_anim.rotation_track_insert_key(new_t, kt, rot_q)
		elif ttype == Animation.TYPE_POSITION_3D and typeof(kv) == TYPE_VECTOR3:
			var pos_v := kv as Vector3
			if is_hips_or_root:
				pos_v *= scale_ratio
			dst_anim.position_track_insert_key(new_t, kt, pos_v)
		elif ttype == Animation.TYPE_SCALE_3D and typeof(kv) == TYPE_VECTOR3:
			dst_anim.scale_track_insert_key(new_t, kt, kv as Vector3)
		else:
			dst_anim.track_insert_key(new_t, kt, kv)
