@tool
class_name ElysiumRecoveryController
extends RefCounted

signal recovery_step_triggered(agent_id: String, action: String, attempt: int)
signal recovery_exhausted(agent_id: String)

const ACTION_RECHECK_READINESS := "recheck_navigation_status"
const ACTION_REALIGN_STEERING := "realign_local_steering"
const ACTION_PRIORITY_REPATH := "boost_priority_and_repath"
const ACTION_ALTERNATE_TARGET := "select_alternate_navigable_target"
const ACTION_BACKOFF_WAIT := "brief_exponential_backoff_wait"
const ACTION_OPT_IN_TELEPORT := "opt_in_validated_navmesh_snap"
const ACTION_ERROR_HALT := "enter_controlled_error_state"

var max_recovery_attempts := 5
var base_cooldown_sec := 0.6
var max_cooldown_sec := 6.0
var alternate_target_radius := 2.5
var allow_opt_in_teleport := false
var max_teleport_snap_distance := 4.0
var custom_recovery_callback: Callable = Callable()
var diagnostics: ElysiumNavigationDiagnostics = null

var _records := {}


func step_cooldowns(delta: float) -> void:
	var dt := maxf(delta, 0.0)
	for k in _records.keys():
		var rec: Dictionary = _records[k]
		rec["cooldown_remaining"] = maxf(float(rec["cooldown_remaining"]) - dt, 0.0)


func reset_agent_recovery(agent_id: String) -> void:
	_records.erase(agent_id)


func unregister_agent(agent_id: String) -> void:
	_records.erase(agent_id)


func request_recovery(
	agent_id: String,
	current_pos: Vector3,
	goal_pos: Vector3,
	map_rid: RID = RID(),
	map_ready: bool = false
) -> Dictionary:
	if not _records.has(agent_id):
		_records[agent_id] = {
			"attempts": 0,
			"cooldown_remaining": 0.0,
			"in_error_state": false,
		}
	var rec: Dictionary = _records[agent_id]
	if bool(rec["in_error_state"]):
		return {"action": ACTION_ERROR_HALT, "halted": true, "attempt": int(rec["attempts"])}
	if float(rec["cooldown_remaining"]) > 0.0:
		return {
			"action": "cooldown_active",
			"halted": false,
			"cooldown_remaining": float(rec["cooldown_remaining"]),
		}

	var attempt := int(rec["attempts"]) + 1
	rec["attempts"] = attempt

	if custom_recovery_callback.is_valid():
		var custom_out: Variant = custom_recovery_callback.call(
			agent_id, attempt, current_pos, goal_pos
		)
		if typeof(custom_out) == TYPE_DICTIONARY and not (custom_out as Dictionary).is_empty():
			_apply_backoff(rec, attempt)
			return custom_out as Dictionary

	if attempt > maxi(max_recovery_attempts, 1):
		rec["in_error_state"] = true
		if diagnostics != null:
			diagnostics.increment_counter("recovery_exhausted", 1)
			diagnostics.record_event(
				"error",
				ElysiumNavigationDiagnostics.CODE_RECOVERY_EXHAUSTED,
				(
					"Recovery attempts (%d) exhausted for '%s'; entering controlled error state."
					% [max_recovery_attempts, agent_id]
				),
				agent_id
			)
		recovery_exhausted.emit(agent_id)
		return {"action": ACTION_ERROR_HALT, "halted": true, "attempt": attempt}

	var decision := _select_escalation_step(attempt, current_pos, goal_pos, map_rid, map_ready)
	_apply_backoff(rec, attempt)
	if diagnostics != null:
		diagnostics.increment_counter("recovery_attempts", 1)
		diagnostics.record_event(
			"info",
			ElysiumNavigationDiagnostics.CODE_RECOVERY_ACTION,
			(
				"Recovery step %d ('%s') executed for '%s'."
				% [attempt, str(decision["action"]), agent_id]
			),
			agent_id
		)
	recovery_step_triggered.emit(agent_id, str(decision["action"]), attempt)
	return decision


func is_agent_in_error_state(agent_id: String) -> bool:
	if not _records.has(agent_id):
		return false
	return bool((_records[agent_id] as Dictionary)["in_error_state"])


func clear_all() -> void:
	_records.clear()


func _select_escalation_step(
	attempt: int, current_pos: Vector3, goal_pos: Vector3, map_rid: RID, map_ready: bool
) -> Dictionary:
	var result := {"action": ACTION_BACKOFF_WAIT, "halted": false, "attempt": attempt}
	if attempt == 1:
		result["action"] = ACTION_RECHECK_READINESS
	elif attempt == 2:
		var dir := goal_pos - current_pos
		dir.y = 0.0
		var tangent := (
			Vector3(-dir.z, 0.0, dir.x).normalized()
			if dir.length_squared() > 0.001
			else Vector3.RIGHT
		)
		result["action"] = ACTION_REALIGN_STEERING
		result["steering_nudge"] = tangent
	elif attempt == 3:
		result["action"] = ACTION_PRIORITY_REPATH
		result["priority_boost"] = 30
	elif attempt == 4:
		var candidate := goal_pos + Vector3(alternate_target_radius, 0.0, 0.0)
		if map_ready and map_rid.is_valid():
			candidate = NavigationServer3D.map_get_closest_point(map_rid, candidate)
		result["action"] = ACTION_ALTERNATE_TARGET
		result["alternate_goal"] = candidate
	elif allow_opt_in_teleport and map_ready and map_rid.is_valid():
		var snapped := NavigationServer3D.map_get_closest_point(map_rid, current_pos)
		if current_pos.distance_to(snapped) <= max_teleport_snap_distance:
			result["action"] = ACTION_OPT_IN_TELEPORT
			result["validated_snap_position"] = snapped
	return result


func _apply_backoff(rec: Dictionary, attempt: int) -> void:
	var exp_mult := pow(2.0, float(maxi(attempt - 1, 0)))
	rec["cooldown_remaining"] = minf(base_cooldown_sec * exp_mult, max_cooldown_sec)
