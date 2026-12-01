@tool
class_name ElysiumAISimulationScheduler
extends RefCounted

const TASK_TARGET_SELECTION := "target_selection"
const TASK_PERCEPTION := "perception"
const TASK_ENVIRONMENT_SCAN := "environment_scan"
const TASK_STRATEGIC_DECISION := "strategic_decision"
const TASK_STATE_TRANSITION := "state_transition"
const TASK_PATH_REFRESH := "path_refresh"
const TASK_BACKGROUND_SIM := "background_sim"

const DEFAULT_BASE_INTERVALS := {
	TASK_TARGET_SELECTION: 0.25,
	TASK_PERCEPTION: 0.2,
	TASK_ENVIRONMENT_SCAN: 0.5,
	TASK_STRATEGIC_DECISION: 0.4,
	TASK_STATE_TRANSITION: 0.1,
	TASK_PATH_REFRESH: 0.35,
	TASK_BACKGROUND_SIM: 1.0,
}

const LOD_INTERVAL_MULTIPLIERS := {
	0: 1.0,
	1: 2.5,
	2: 5.0,
	3: 12.0,
	4: 60.0,
}

var max_agent_slices_per_frame := 64
var soft_cpu_budget_usec := 2000

var _base_intervals := DEFAULT_BASE_INTERVALS.duplicate()
var _agent_schedules := {}
var _sorted_agent_ids: Array[String] = []
var _cursor := 0
var _clock_sec := 0.0


func set_task_base_interval(task_kind: String, interval_sec: float) -> void:
	if interval_sec > 0.0 and not is_nan(interval_sec) and not is_inf(interval_sec):
		_base_intervals[task_kind] = interval_sec


func register_agent(
	agent_id: String, enabled_tasks: Array[String] = [], phase_seed: int = -1
) -> void:
	if agent_id.is_empty() or _agent_schedules.has(agent_id):
		return
	var default_tasks: Array[String] = [
		TASK_PERCEPTION,
		TASK_TARGET_SELECTION,
		TASK_STATE_TRANSITION,
		TASK_PATH_REFRESH,
	]
	var tasks: Array[String] = enabled_tasks if not enabled_tasks.is_empty() else default_tasks
	var seed_val := phase_seed if phase_seed >= 0 else _deterministic_hash(agent_id)
	var next_due := {}
	for i in range(tasks.size()):
		var tk := str(tasks[i])
		var base_iv := float(_base_intervals.get(tk, 0.25))
		var offset := fmod(float((seed_val + i * 31) % 997) / 997.0, 1.0) * base_iv
		next_due[tk] = _clock_sec + offset
	_agent_schedules[agent_id] = {
		"tasks": tasks.duplicate(),
		"next_due": next_due,
	}
	_rebuild_sorted_ids()


func unregister_agent(agent_id: String) -> void:
	if _agent_schedules.erase(agent_id):
		_rebuild_sorted_ids()


func step_simulation_slice(
	delta: float, lod_controller: ElysiumAILodController = null, task_runner: Callable = Callable()
) -> Dictionary:
	_clock_sec += maxf(delta, 0.0)
	var t0_usec := Time.get_ticks_usec()
	var total_agents := _sorted_agent_ids.size()
	if total_agents == 0:
		return {"agents_checked": 0, "tasks_executed": 0, "cpu_usec": 0}

	var checked := 0
	var executed := 0
	var max_checks := mini(total_agents, maxi(max_agent_slices_per_frame, 1))

	while checked < max_checks:
		if checked > 0 and (Time.get_ticks_usec() - t0_usec) >= soft_cpu_budget_usec:
			break
		if _cursor >= total_agents:
			_cursor = 0
		var aid: String = _sorted_agent_ids[_cursor]
		_cursor += 1
		checked += 1

		var lod := (
			lod_controller.get_agent_lod(aid)
			if lod_controller != null
			else ElysiumAILodController.LOD_0_FULL
		)
		if lod == ElysiumAILodController.LOD_DORMANT:
			continue
		executed += _run_due_tasks_for_agent(aid, lod, task_runner)

	return {
		"agents_checked": checked,
		"tasks_executed": executed,
		"cpu_usec": Time.get_ticks_usec() - t0_usec,
	}


func clear_all() -> void:
	_agent_schedules.clear()
	_sorted_agent_ids.clear()
	_cursor = 0


func _run_due_tasks_for_agent(agent_id: String, lod: int, task_runner: Callable) -> int:
	var rec: Dictionary = _agent_schedules[agent_id]
	var next_due: Dictionary = rec["next_due"]
	var mult := float(LOD_INTERVAL_MULTIPLIERS.get(lod, 1.0))
	var ran := 0
	for tk_v in rec["tasks"]:
		var tk := str(tk_v)
		if lod >= ElysiumAILodController.LOD_2_SIMPLIFIED and tk == TASK_ENVIRONMENT_SCAN:
			continue
		var due_t := float(next_due.get(tk, 0.0))
		if _clock_sec >= due_t:
			var interval := float(_base_intervals.get(tk, 0.25)) * mult
			next_due[tk] = _clock_sec + interval
			if task_runner.is_valid():
				task_runner.call(agent_id, tk, lod)
			ran += 1
	return ran


func _rebuild_sorted_ids() -> void:
	_sorted_agent_ids.clear()
	for k in _agent_schedules.keys():
		_sorted_agent_ids.append(str(k))
	_sorted_agent_ids.sort()
	if _cursor >= _sorted_agent_ids.size():
		_cursor = 0


static func _deterministic_hash(text: String) -> int:
	var h := 2166136261
	for i in range(text.length()):
		h = int((h ^ text.unicode_at(i)) * 16777619) & 0x7FFFFFFF
	return h
