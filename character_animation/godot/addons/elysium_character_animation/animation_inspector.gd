@tool
class_name ElysiumAnimationInspector
extends RefCounted

const PROFILES := {
	"strict":
	{
		"max_tracks_per_clip": 96,
		"max_keyframes_per_clip": 4000,
		"fail_on_warnings": true,
	},
	"standard":
	{
		"max_tracks_per_clip": 160,
		"max_keyframes_per_clip": 10000,
		"fail_on_warnings": false,
	},
	"mobile_budget":
	{
		"max_tracks_per_clip": 64,
		"max_keyframes_per_clip": 2000,
		"fail_on_warnings": false,
	},
}


func inspect_and_validate_player(
	anim_player: AnimationPlayer,
	profile_name: String = "standard",
	referenced_clips: Array[String] = []
) -> Dictionary:
	var prof: Dictionary = PROFILES.get(profile_name, PROFILES["standard"])
	var diags: Array[Dictionary] = []
	var clip_metrics: Array[Dictionary] = []

	if anim_player == null or not is_instance_valid(anim_player):
		diags.append(
			_diag(
				"null_animation_player",
				"ERROR",
				"AnimationPlayer",
				"AnimationPlayer is null or freed.",
				"Provide a live AnimationPlayer node."
			)
		)
		return _finalize(diags, clip_metrics, profile_name, prof)

	var root_node := anim_player.get_node_or_null(anim_player.root_node)
	if root_node == null:
		diags.append(
			_diag(
				"invalid_player_root_node",
				"ERROR",
				str(anim_player.name),
				(
					"AnimationPlayer.root_node ('%s') could not be resolved."
					% str(anim_player.root_node)
				),
				"Point AnimationPlayer.root_node to the character root Node3D."
			)
		)

	var lib_names := anim_player.get_animation_library_list()
	for lib_key in lib_names:
		var lib := anim_player.get_animation_library(lib_key)
		if lib == null:
			continue
		for anim_key in lib.get_animation_list():
			var full_name := (
				str(anim_key)
				if str(lib_key).is_empty()
				else "%s/%s" % [str(lib_key), str(anim_key)]
			)
			var anim := lib.get_animation(anim_key)
			var m := inspect_single_animation(anim, full_name, root_node, prof, diags)
			if not referenced_clips.is_empty() and not referenced_clips.has(full_name):
				m["unused_in_tree"] = true
				(
					diags
					. append(
						_diag(
							"unused_animation_clip",
							"WARNING",
							full_name,
							(
								"Animation '%s' is not referenced by active state machines."
								% full_name
							),
							"Wire clip into AnimationTree/Locomotion controller or prune unused resource."
						)
					)
				)
			clip_metrics.append(m)

	return _finalize(diags, clip_metrics, profile_name, prof)


func inspect_single_animation(
	anim: Animation, clip_name: String, root_node: Node, prof: Dictionary, diags: Array[Dictionary]
) -> Dictionary:
	if anim == null:
		diags.append(_diag("null_animation", "ERROR", clip_name, "Animation is null.", "Fix clip."))
		return {"clip_name": clip_name, "track_count": 0, "total_keyframes": 0}

	var tcount := anim.get_track_count()
	var length := anim.length
	var total_keys := 0
	var root_motion_tracks := 0

	if is_nan(length) or is_inf(length) or length <= 0.0:
		diags.append(
			_diag(
				"invalid_animation_length",
				"ERROR",
				clip_name,
				(
					"Animation '%s' has non-positive or non-finite length (%s)."
					% [clip_name, str(length)]
				),
				"Set Animation.length to a positive duration in seconds."
			)
		)
	if tcount == 0:
		diags.append(
			_diag(
				"empty_animation_clip",
				"WARNING",
				clip_name,
				"Animation '%s' contains 0 tracks." % clip_name,
				"Remove redundant empty clips or populate animation tracks."
			)
		)
	elif tcount > int(prof.get("max_tracks_per_clip", 160)):
		diags.append(
			_diag(
				"track_budget_exceeded",
				"WARNING",
				clip_name,
				(
					"Animation '%s' has %d tracks (budget %d)."
					% [clip_name, tcount, int(prof["max_tracks_per_clip"])]
				),
				"Optimize constant tracks or raise profile track limit."
			)
		)

	for t_i in range(tcount):
		var k_cnt := anim.track_get_key_count(t_i)
		total_keys += k_cnt
		var np := anim.track_get_path(t_i)
		if _is_root_bone_track(np):
			root_motion_tracks += 1
		_validate_track_target(anim, t_i, np, clip_name, root_node, diags)
		_validate_track_keyframes(anim, t_i, k_cnt, clip_name, diags)

	if total_keys > int(prof.get("max_keyframes_per_clip", 10000)):
		diags.append(
			_diag(
				"keyframe_budget_exceeded",
				"WARNING",
				clip_name,
				"Animation '%s' has %d total keyframes." % [clip_name, total_keys],
				"Apply keyframe decimation or linear/page compression."
			)
		)

	return {
		"clip_name": clip_name,
		"length_sec": snappedf(maxf(length, 0.0), 0.001),
		"loop_mode": int(anim.loop_mode),
		"track_count": tcount,
		"total_keyframes": total_keys,
		"keys_per_sec": snappedf(float(total_keys) / maxf(length, 0.001), 0.1),
		"root_motion_track_count": root_motion_tracks,
		"unused_in_tree": false,
	}


func validate_animation_tree(anim_tree: AnimationTree) -> Dictionary:
	var diags: Array[Dictionary] = []
	var referenced_clips: Array[String] = []
	if anim_tree == null or not is_instance_valid(anim_tree):
		diags.append(
			_diag(
				"null_animation_tree",
				"ERROR",
				"AnimationTree",
				"AnimationTree is null or freed.",
				"Provide a live AnimationTree node."
			)
		)
		return {"valid": false, "diagnostics": diags, "referenced_clips": referenced_clips}

	var label := str(anim_tree.name)
	if anim_tree.tree_root == null:
		diags.append(
			_diag(
				"anim_tree_missing_root",
				"ERROR",
				label,
				"AnimationTree.tree_root is null.",
				"Assign an AnimationNodeStateMachine or AnimationNodeBlendTree."
			)
		)
	else:
		_inspect_tree_root_node(anim_tree.tree_root, label, referenced_clips, diags)

	var player := anim_tree.get_node_or_null(anim_tree.anim_player) as AnimationPlayer
	if player == null:
		diags.append(
			_diag(
				"anim_tree_missing_player",
				"ERROR",
				label,
				(
					"AnimationTree.anim_player ('%s') does not resolve to an AnimationPlayer."
					% [str(anim_tree.anim_player)]
				),
				"Set anim_player to a valid AnimationPlayer NodePath."
			)
		)
	elif not anim_tree.root_motion_track.is_empty():
		var p_root := player.get_node_or_null(player.root_node)
		if p_root != null:
			_check_root_motion_path(p_root, anim_tree.root_motion_track, label, diags)

	var err_cnt := 0
	for d in diags:
		if str(d["severity"]) == "ERROR":
			err_cnt += 1
	return {
		"valid": err_cnt == 0,
		"error_count": err_cnt,
		"referenced_clips": referenced_clips,
		"diagnostics": diags,
	}


static func validate_raw_keyframe_sequence(
	times: Array[float], clip_label: String = "raw_track"
) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for i in range(times.size()):
		var t := times[i]
		if is_nan(t) or is_inf(t) or t < 0.0:
			out.append(
				_diag(
					"invalid_keyframe_time",
					"ERROR",
					clip_label,
					"Keyframe #%d has negative or non-finite time %s." % [i, str(t)],
					"Ensure all keyframe timestamps are finite and >= 0.0."
				)
			)
		elif i > 0:
			var prev := times[i - 1]
			if t < prev:
				out.append(
					_diag(
						"unsorted_keyframes",
						"ERROR",
						clip_label,
						(
							"Keyframe #%d time (%.4f) precedes keyframe #%d (%.4f)."
							% [i, t, i - 1, prev]
						),
						"Sort keyframe timestamps monotonically before serializing."
					)
				)
			elif absf(t - prev) < 0.00001:
				out.append(
					_diag(
						"duplicate_keyframe_timestamp",
						"WARNING",
						clip_label,
						"Duplicate keyframe timestamp %.5f at indices %d and %d." % [t, i - 1, i],
						"Deduplicate overlapping keyframes at identical timestamps."
					)
				)
	return out


func _validate_track_target(
	anim: Animation,
	t_i: int,
	np: NodePath,
	clip_name: String,
	root_node: Node,
	diags: Array[Dictionary]
) -> void:
	var label := "%s[track %d]" % [clip_name, t_i]
	if np.is_empty():
		diags.append(
			_diag(
				"empty_track_path",
				"ERROR",
				label,
				"Track #%d has an empty NodePath." % t_i,
				"Assign a target node and bone/property path or delete track."
			)
		)
		return
	if root_node == null:
		return
	var node_part := NodePath(np.get_concatenated_names())
	var target := root_node if node_part.is_empty() else root_node.get_node_or_null(node_part)
	if target == null:
		diags.append(
			_diag(
				"missing_track_target_node",
				"ERROR",
				label,
				(
					"Track '%s' target node '%s' does not exist under root."
					% [str(np), str(node_part)]
				),
				"Update track NodePath or restore missing target node."
			)
		)
		return
	var ttype := anim.track_get_type(t_i)
	if (
		ttype in [Animation.TYPE_POSITION_3D, Animation.TYPE_ROTATION_3D, Animation.TYPE_SCALE_3D]
		and target is Skeleton3D
		and np.get_subname_count() > 0
	):
		var bone_sub := str(np.get_subname(0))
		if (target as Skeleton3D).find_bone(bone_sub) == -1:
			diags.append(
				_diag(
					"missing_track_target_bone",
					"ERROR",
					label,
					(
						"Track '%s' targets missing bone '%s' on '%s'."
						% [str(np), bone_sub, str(target.name)]
					),
					"Retarget animation or fix bone subname in NodePath."
				)
			)


func _validate_track_keyframes(
	anim: Animation, t_i: int, k_cnt: int, clip_name: String, diags: Array[Dictionary]
) -> void:
	var label := "%s[track %d]" % [clip_name, t_i]
	if k_cnt == 0:
		diags.append(
			_diag(
				"zero_keyframe_track",
				"WARNING",
				label,
				"Track #%d ('%s') has 0 keyframes." % [t_i, str(anim.track_get_path(t_i))],
				"Remove empty tracks to reduce AnimationMixer evaluation overhead."
			)
		)
		return

	var times: Array[float] = []
	for k_i in range(k_cnt):
		times.append(anim.track_get_key_time(t_i, k_i))
		var val: Variant = anim.track_get_key_value(t_i, k_i)
		if typeof(val) == TYPE_VECTOR3 and not (val as Vector3).is_finite():
			diags.append(
				_diag(
					"non_finite_keyframe_value",
					"ERROR",
					label,
					"Keyframe #%d Vector3 contains NaN/Inf." % k_i,
					"Replace NaN/Inf keyframe values with finite coordinates."
				)
			)
		elif typeof(val) == TYPE_QUATERNION:
			var q := val as Quaternion
			if not q.is_finite() or not q.is_normalized():
				diags.append(
					_diag(
						"unnormalized_rotation_keyframe",
						"ERROR",
						label,
						"Keyframe #%d Quaternion is non-finite or unnormalized." % k_i,
						"Normalize rotation Quaternions before inserting keyframes."
					)
				)
	for td in validate_raw_keyframe_sequence(times, label):
		diags.append(td)


func _inspect_tree_root_node(
	root_res: AnimationRootNode,
	label: String,
	referenced_clips: Array[String],
	diags: Array[Dictionary]
) -> void:
	if root_res is AnimationNodeAnimation:
		var an := str((root_res as AnimationNodeAnimation).animation)
		if not an.is_empty() and not referenced_clips.has(an):
			referenced_clips.append(an)
	elif root_res is AnimationNodeStateMachine:
		var sm := root_res as AnimationNodeStateMachine
		var state_cnt := 0
		for prop in sm.get_property_list():
			var pname := str(prop.get("name", ""))
			if pname.begins_with("states/") and pname.ends_with("/node"):
				state_cnt += 1
				var sub := sm.get(pname) as AnimationRootNode
				if sub != null:
					_inspect_tree_root_node(sub, label, referenced_clips, diags)
		if state_cnt == 0:
			diags.append(
				_diag(
					"empty_state_machine",
					"WARNING",
					label,
					"AnimationNodeStateMachine has 0 configured states.",
					"Add locomotion/action states and transitions to the state machine."
				)
			)


func _check_root_motion_path(
	p_root: Node, rm_path: NodePath, label: String, diags: Array[Dictionary]
) -> void:
	var npart := NodePath(rm_path.get_concatenated_names())
	var skel := (p_root if npart.is_empty() else p_root.get_node_or_null(npart)) as Skeleton3D
	if skel == null:
		diags.append(
			_diag(
				"invalid_root_motion_skeleton",
				"ERROR",
				label,
				"root_motion_track '%s' does not point to a Skeleton3D." % str(rm_path),
				"Point root_motion_track to 'Skeleton3D:Root' or 'Skeleton3D:Hips'."
			)
		)
	elif rm_path.get_subname_count() == 0 or skel.find_bone(str(rm_path.get_subname(0))) == -1:
		diags.append(
			_diag(
				"invalid_root_motion_bone",
				"ERROR",
				label,
				"root_motion_track '%s' references a missing bone." % str(rm_path),
				"Use an existing root/hips bone subname in root_motion_track."
			)
		)


static func _is_root_bone_track(np: NodePath) -> bool:
	if np.get_subname_count() == 0:
		return false
	var sub := str(np.get_subname(0)).to_lower()
	return sub in ["root", "hips", "pelvis", "mixamorig:hips"]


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


static func _finalize(
	diags: Array[Dictionary],
	clip_metrics: Array[Dictionary],
	profile_name: String,
	prof: Dictionary
) -> Dictionary:
	var errs := 0
	var warns := 0
	for d in diags:
		if str(d["severity"]) == "ERROR":
			errs += 1
		elif str(d["severity"]) == "WARNING":
			warns += 1
	var fail_warn := bool(prof.get("fail_on_warnings", false))
	return {
		"valid": errs == 0 and (not fail_warn or warns == 0),
		"profile": profile_name,
		"clip_count": clip_metrics.size(),
		"error_count": errs,
		"warning_count": warns,
		"clips": clip_metrics,
		"diagnostics": diags,
	}
