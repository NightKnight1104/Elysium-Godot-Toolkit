@tool
class_name ElysiumStuckDetector
extends RefCounted

signal agent_stuck(agent_id: String, details: Dictionary)

const ACTIVITY_MOVING := "moving"
const ACTIVITY_INTENTIONAL_IDLE := "intentional_idle"
const ACTIVITY_WAITING := "waiting"
const ACTIVITY_COMBAT_OR_ANIMATION := "combat_or_animation"
const ACTIVITY_NAVIGATION_UNREADY := "navigation_unready"

const STATUS_OK := "ok"
const STATUS_EXEMPT := "exempt_non_moving_state"
const STATUS_TEMPORARY_OBSTRUCTION := "temporary_obstruction"
const STATUS_CONFIRMED_STUCK := "confirmed_stuck"

var min_observation_sec := 1.2
var temporary_obstruction_sec := 0.5
var min_progress_speed_ratio := 0.18
var min_goal_closing_epsilon := 0.15
var max_failed_repaths := 3
var diagnostics: ElysiumNavigationDiagnostics = null

var _states := {}


func register_agent(agent_id: String, initial_pos: Vector3 = Vector3.ZERO) -> void:
	if agent_id.is_empty():
		return
	_states[agent_id] = {
		"anchor_pos": initial_pos,
		"anchor_goal_dist": INF,
		"stall_sec": 0.0,
		"failed_repaths": 0,
		"status": STATUS_OK,
	}


func unregister_agent(agent_id: String) -> void:
	_states.erase(agent_id)


func record_failed_repath(agent_id: String) -> void:
	if not _states.has(agent_id):
		register_agent(agent_id)
	var st: Dictionary = _states[agent_id]
	st["failed_repaths"] = int(st["failed_repaths"]) + 1


func reset_agent_stuck_state(agent_id: String, current_pos: Vector3) -> void:
	if not _states.has(agent_id):
		return
	var st: Dictionary = _states[agent_id]
	st["anchor_pos"] = current_pos
	st["stall_sec"] = 0.0
	st["failed_repaths"] = 0
	st["status"] = STATUS_OK


func evaluate_step(
	agent_id: String,
	current_pos: Vector3,
	goal_pos: Vector3,
	expected_speed: float,
	activity_mode: String,
	delta: float
) -> Dictionary:
	if not _states.has(agent_id):
		register_agent(agent_id, current_pos)
	var st: Dictionary = _states[agent_id]

	# Intentional idle, waiting, combat/animation, or unready navigation NEVER count as stuck!
	if activity_mode != ACTIVITY_MOVING or expected_speed <= 0.05 or not goal_pos.is_finite():
		st["anchor_pos"] = current_pos
		st["anchor_goal_dist"] = current_pos.distance_to(goal_pos) if goal_pos.is_finite() else INF
		st["stall_sec"] = 0.0
		st["status"] = STATUS_EXEMPT
		return {"stuck": false, "status": STATUS_EXEMPT, "stall_sec": 0.0}

	var dt := maxf(delta, 0.0)
	var moved_dist := current_pos.distance_to(st["anchor_pos"] as Vector3)
	var cur_goal_dist := current_pos.distance_to(goal_pos)
	var prev_goal_dist := float(st["anchor_goal_dist"])
	var next_stall := float(st["stall_sec"]) + dt
	var min_expected_disp := expected_speed * next_stall * min_progress_speed_ratio
	var made_goal_progress := (
		is_inf(prev_goal_dist) or (prev_goal_dist - cur_goal_dist) >= min_goal_closing_epsilon
	)

	if moved_dist >= maxf(min_expected_disp, 0.25) and made_goal_progress:
		st["anchor_pos"] = current_pos
		st["anchor_goal_dist"] = cur_goal_dist
		st["stall_sec"] = 0.0
		st["failed_repaths"] = 0
		st["status"] = STATUS_OK
		return {"stuck": false, "status": STATUS_OK, "stall_sec": 0.0}

	st["stall_sec"] = next_stall
	var repath_fails := int(st["failed_repaths"])
	var is_confirmed := (
		next_stall >= min_observation_sec or repath_fails >= maxi(max_failed_repaths, 1)
	)
	var out_status := (
		STATUS_CONFIRMED_STUCK
		if is_confirmed
		else (
			STATUS_TEMPORARY_OBSTRUCTION if next_stall >= temporary_obstruction_sec else STATUS_OK
		)
	)
	var newly_stuck := is_confirmed and str(st["status"]) != STATUS_CONFIRMED_STUCK
	st["status"] = out_status

	var details := {
		"stuck": is_confirmed,
		"status": out_status,
		"stall_sec": snappedf(next_stall, 0.001),
		"failed_repaths": repath_fails,
		"moved_distance": snappedf(moved_dist, 0.001),
	}
	if newly_stuck:
		if diagnostics != null:
			diagnostics.increment_counter("stuck_detections", 1)
			diagnostics.record_event(
				"warning",
				ElysiumNavigationDiagnostics.CODE_AGENT_STUCK,
				(
					"Agent '%s' confirmed stuck (stall=%.2fs, failed_repaths=%d)."
					% [agent_id, next_stall, repath_fails]
				),
				agent_id
			)
		agent_stuck.emit(agent_id, details)
	return details


func get_stuck_agent_ids() -> Array[String]:
	var out: Array[String] = []
	for k in _states.keys():
		if str((_states[k] as Dictionary)["status"]) == STATUS_CONFIRMED_STUCK:
			out.append(str(k))
	out.sort()
	return out


func clear_all() -> void:
	_states.clear()
