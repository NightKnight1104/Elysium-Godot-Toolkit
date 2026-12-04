@tool
class_name ElysiumCharacterRuntime
extends RefCounted


class LocomotionStateMachine:
	extends RefCounted
	const STATE_IDLE := "IDLE"
	const STATE_WALK := "WALK"
	const STATE_RUN := "RUN"
	const STATE_SPRINT := "SPRINT"
	const STATE_JUMP := "JUMP"
	const STATE_FALL := "FALL"
	const STATE_LAND := "LAND"

	var walk_speed_threshold := 0.25
	var run_speed_threshold := 2.6
	var sprint_speed_threshold := 5.2
	var landing_recovery_sec := 0.14
	var crossfade_duration_sec := 0.15

	var current_state := STATE_IDLE
	var previous_state := STATE_IDLE
	var blend_alpha := 1.0
	var transition_count := 0

	var _landing_timer := 0.0
	var _was_airborne := false

	func step_locomotion(
		horizontal_speed: float,
		vertical_velocity: float,
		is_grounded: bool,
		jump_just_pressed: bool,
		sprint_held: bool,
		delta_sec: float
	) -> Dictionary:
		var dt := maxf(delta_sec, 0.0)
		var next_st := _decide_target_state(
			horizontal_speed, vertical_velocity, is_grounded, jump_just_pressed, sprint_held, dt
		)
		if next_st != current_state:
			previous_state = current_state
			current_state = next_st
			blend_alpha = 0.0
			transition_count += 1
		else:
			blend_alpha = clampf(blend_alpha + dt / maxf(crossfade_duration_sec, 0.001), 0.0, 1.0)
		_was_airborne = not is_grounded
		return {
			"state": current_state,
			"previous_state": previous_state,
			"blend_alpha": snappedf(blend_alpha, 0.001),
			"transition_count": transition_count,
		}

	func _decide_target_state(
		h_speed: float, v_vel: float, grounded: bool, jump_pressed: bool, sprint: bool, dt: float
	) -> String:
		if not grounded:
			_landing_timer = 0.0
			return STATE_JUMP if v_vel > 0.1 else STATE_FALL
		if jump_pressed:
			_landing_timer = 0.0
			return STATE_JUMP
		if _was_airborne:
			_landing_timer = landing_recovery_sec
			return STATE_LAND
		if _landing_timer > 0.0:
			_landing_timer = maxf(_landing_timer - dt, 0.0)
			if _landing_timer > 0.0 and h_speed < run_speed_threshold:
				return STATE_LAND

		var out_st := STATE_WALK
		if h_speed < walk_speed_threshold:
			out_st = STATE_IDLE
		elif sprint and h_speed >= sprint_speed_threshold:
			out_st = STATE_SPRINT
		elif h_speed >= run_speed_threshold:
			out_st = STATE_RUN
		return out_st


class AnimationLayerBlender:
	extends RefCounted
	var upper_body_bones := [
		"Spine",
		"Chest",
		"UpperChest",
		"Neck",
		"Head",
		"LeftShoulder",
		"LeftUpperArm",
		"LeftLowerArm",
		"LeftHand",
		"RightShoulder",
		"RightUpperArm",
		"RightLowerArm",
		"RightHand",
	]
	var upper_action_clip := ""
	var upper_layer_weight := 0.0
	var _target_upper_weight := 0.0
	var _fade_speed := 6.0

	func set_upper_body_action(
		clip_name: String, target_weight: float = 1.0, fade_speed: float = 6.0
	) -> void:
		upper_action_clip = clip_name
		_target_upper_weight = clampf(target_weight, 0.0, 1.0)
		_fade_speed = maxf(fade_speed, 0.1)

	func clear_upper_body_action(fade_speed: float = 6.0) -> void:
		_target_upper_weight = 0.0
		_fade_speed = maxf(fade_speed, 0.1)

	func step_weights(delta_sec: float) -> float:
		upper_layer_weight = move_toward(
			upper_layer_weight, _target_upper_weight, maxf(delta_sec, 0.0) * _fade_speed
		)
		if upper_layer_weight <= 0.0001 and _target_upper_weight == 0.0:
			upper_action_clip = ""
		return upper_layer_weight

	func apply_layered_pose(
		skeleton: Skeleton3D,
		base_anim: Animation,
		base_time: float,
		upper_anim: Animation,
		upper_time: float
	) -> int:
		if skeleton == null or not is_instance_valid(skeleton) or base_anim == null:
			return 0
		var updated := 0
		for t_i in range(base_anim.get_track_count()):
			if base_anim.track_get_type(t_i) != Animation.TYPE_ROTATION_3D:
				continue
			var np := base_anim.track_get_path(t_i)
			if np.get_subname_count() == 0:
				continue
			var bname := str(np.get_subname(0))
			var b_idx := skeleton.find_bone(bname)
			if b_idx == -1:
				continue
			var q_base := base_anim.rotation_track_interpolate(t_i, base_time)
			if upper_anim != null and upper_layer_weight > 0.001 and upper_body_bones.has(bname):
				var ut_idx := upper_anim.find_track(np, Animation.TYPE_ROTATION_3D)
				if ut_idx != -1:
					var q_up := upper_anim.rotation_track_interpolate(ut_idx, upper_time)
					q_base = q_base.slerp(q_up, upper_layer_weight).normalized()
			skeleton.set_bone_pose_rotation(b_idx, q_base)
			updated += 1
		return updated


class AnimationEventDispatcher:
	extends RefCounted
	var _events_by_clip := {}

	func register_event(
		clip_name: String, trigger_time_sec: float, event_id: String, payload: Dictionary = {}
	) -> void:
		if not _events_by_clip.has(clip_name):
			_events_by_clip[clip_name] = []
		(
			(_events_by_clip[clip_name] as Array)
			. append(
				{
					"trigger_time": maxf(trigger_time_sec, 0.0),
					"event_id": event_id,
					"payload": payload.duplicate(true),
				}
			)
		)

	func advance_and_collect(
		clip_name: String,
		prev_time: float,
		curr_time: float,
		clip_length: float,
		is_looping: bool = true
	) -> Array[Dictionary]:
		var fired: Array[Dictionary] = []
		if not _events_by_clip.has(clip_name) or is_equal_approx(prev_time, curr_time):
			return fired
		var defs: Array = _events_by_clip[clip_name]
		var wrapped := is_looping and curr_time < prev_time and clip_length > 0.0
		for ev_v in defs:
			var ev: Dictionary = ev_v
			var t := float(ev["trigger_time"])
			var hit := false
			if not wrapped:
				hit = t > prev_time and t <= curr_time
			else:
				hit = (t > prev_time and t <= clip_length) or (t >= 0.0 and t <= curr_time)
			if hit:
				(
					fired
					. append(
						{
							"clip": clip_name,
							"event_id": ev["event_id"],
							"trigger_time": t,
							"payload": (ev["payload"] as Dictionary).duplicate(true),
						}
					)
				)
		return fired


class RootMotionCoordinator:
	extends RefCounted
	const MODE_CONTROLLER := "controller_driven"
	const MODE_ROOT_MOTION := "root_motion"

	var mode := MODE_CONTROLLER
	var fallback_warning_count := 0

	func compute_step_displacement(
		controller_velocity: Vector3, delta_sec: float, mixer: AnimationMixer = null
	) -> Dictionary:
		var dt := maxf(delta_sec, 0.0)
		if mode == MODE_ROOT_MOTION:
			if (
				mixer != null
				and is_instance_valid(mixer)
				and not mixer.root_motion_track.is_empty()
			):
				return {
					"mode_used": MODE_ROOT_MOTION,
					"delta_position": mixer.get_root_motion_position(),
					"delta_rotation": mixer.get_root_motion_rotation(),
				}
			fallback_warning_count += 1
		return {
			"mode_used": MODE_CONTROLLER,
			"delta_position": controller_velocity * dt,
			"delta_rotation": Quaternion.IDENTITY,
		}


class AnimationLODBudgeter:
	extends RefCounted
	const LOD0_FULL := 0
	const LOD1_HALF := 1
	const LOD2_QUARTER := 2
	const LOD3_OFFSCREEN := 3

	var lod1_distance := 15.0
	var lod2_distance := 35.0
	var lod3_distance := 65.0
	var max_skeleton_updates_per_frame := 24

	var _agents := {}
	var _last_frame_stats := {
		"registered_count": 0,
		"updated_this_frame": 0,
		"throttled_this_frame": 0,
	}

	func register_character(char_id: String) -> void:
		if char_id.is_empty():
			return
		_agents[char_id] = {
			"char_id": char_id,
			"lod_tier": LOD0_FULL,
			"frames_since_update": 0,
			"accumulated_delta": 0.0,
		}

	func unregister_character(char_id: String) -> void:
		_agents.erase(char_id)

	func clear() -> void:
		_agents.clear()

	func classify_lod_tier(distance_to_camera: float, is_visible_in_frustum: bool) -> int:
		if not is_visible_in_frustum or distance_to_camera >= lod3_distance:
			return LOD3_OFFSCREEN
		if distance_to_camera >= lod2_distance:
			return LOD2_QUARTER
		if distance_to_camera >= lod1_distance:
			return LOD1_HALF
		return LOD0_FULL

	func plan_frame_updates(
		observations: Array[Dictionary], frame_delta_sec: float
	) -> Array[Dictionary]:
		var dt := maxf(frame_delta_sec, 0.0)
		var candidates: Array[Dictionary] = []

		for obs in observations:
			var cid := str(obs.get("char_id", ""))
			if not _agents.has(cid):
				register_character(cid)
			var st: Dictionary = _agents[cid]
			var tier := classify_lod_tier(
				float(obs.get("distance", 0.0)), bool(obs.get("visible", true))
			)
			st["lod_tier"] = tier
			st["frames_since_update"] = int(st["frames_since_update"]) + 1
			st["accumulated_delta"] = float(st["accumulated_delta"]) + dt

			var stride := _stride_for_tier(tier)
			if int(st["frames_since_update"]) >= stride:
				var priority := float(st["frames_since_update"]) * float(4 - tier + 1)
				candidates.append({"char_id": cid, "priority": priority, "tier": tier})

		candidates.sort_custom(
			func(a: Dictionary, b: Dictionary) -> bool:
				if not is_equal_approx(float(a["priority"]), float(b["priority"])):
					return float(a["priority"]) > float(b["priority"])
				return str(a["char_id"]) < str(b["char_id"])
		)

		var budget := maxi(max_skeleton_updates_per_frame, 1)
		var granted: Array[Dictionary] = []
		for i in range(mini(candidates.size(), budget)):
			var cid := str(candidates[i]["char_id"])
			var st: Dictionary = _agents[cid]
			var eff_dt := float(st["accumulated_delta"])
			st["frames_since_update"] = 0
			st["accumulated_delta"] = 0.0
			(
				granted
				. append(
					{
						"char_id": cid,
						"lod_tier": int(st["lod_tier"]),
						"effective_delta_sec": snappedf(eff_dt, 0.0001),
					}
				)
			)

		_last_frame_stats = {
			"registered_count": _agents.size(),
			"eligible_count": candidates.size(),
			"updated_this_frame": granted.size(),
			"throttled_this_frame": maxi(candidates.size() - granted.size(), 0),
		}
		return granted

	func get_diagnostics() -> Dictionary:
		return _last_frame_stats.duplicate(true)

	static func _stride_for_tier(tier: int) -> int:
		if tier == LOD0_FULL:
			return 1
		if tier == LOD1_HALF:
			return 2
		if tier == LOD2_QUARTER:
			return 4
		return 12
