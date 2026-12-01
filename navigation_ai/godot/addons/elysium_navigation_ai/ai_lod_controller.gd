@tool
class_name ElysiumAILodController
extends RefCounted

signal agent_lod_changed(agent_id: String, previous_lod: int, new_lod: int)

const LOD_0_FULL := 0
const LOD_1_REDUCED := 1
const LOD_2_SIMPLIFIED := 2
const LOD_3_BACKGROUND := 3
const LOD_DORMANT := 4

var lod0_max_dist := 20.0
var lod1_max_dist := 45.0
var lod2_max_dist := 90.0
var dormant_min_dist := 160.0
var enable_dormant_state := false
var hysteresis_margin := 3.0
var min_dwell_sec := 0.5
var high_priority_threshold := 85
var custom_relevance_rule: Callable = Callable()

var _observers: Array[Vector3] = []
var _agent_states := {}


func set_observers(observer_positions: Array[Vector3]) -> void:
	_observers.clear()
	for pos in observer_positions:
		if pos.is_finite():
			_observers.append(pos)


func register_agent_state(agent_id: String, initial_lod: int = LOD_0_FULL) -> void:
	if agent_id.is_empty():
		return
	var clamped := clampi(initial_lod, LOD_0_FULL, LOD_DORMANT)
	_agent_states[agent_id] = {
		"lod": clamped,
		"dwell_sec": min_dwell_sec,
		"in_combat": false,
		"is_interacting": false,
		"mission_critical": false,
		"is_visible": true,
		"manual_override": -1,
		"preserved_blackboard": {},
	}


func unregister_agent_state(agent_id: String) -> void:
	_agent_states.erase(agent_id)


func set_agent_relevance(agent_id: String, relevance: Dictionary) -> void:
	if not _agent_states.has(agent_id):
		register_agent_state(agent_id)
	var st: Dictionary = _agent_states[agent_id]
	for k in ["in_combat", "is_interacting", "mission_critical", "is_visible"]:
		if relevance.has(k):
			st[k] = bool(relevance[k])
	if relevance.has("manual_override"):
		st["manual_override"] = int(relevance["manual_override"])


func set_blackboard_value(agent_id: String, key: String, val: Variant) -> void:
	if not _agent_states.has(agent_id):
		register_agent_state(agent_id)
	var bb: Dictionary = (_agent_states[agent_id] as Dictionary)["preserved_blackboard"]
	bb[key] = val


func get_blackboard_value(agent_id: String, key: String, default_val: Variant = null) -> Variant:
	if not _agent_states.has(agent_id):
		return default_val
	var bb: Dictionary = (_agent_states[agent_id] as Dictionary)["preserved_blackboard"]
	return bb.get(key, default_val)


func evaluate_agent_lod(
	agent_id: String, agent_pos: Vector3, agent_priority: int, delta: float
) -> int:
	if not _agent_states.has(agent_id):
		register_agent_state(agent_id)
	var st: Dictionary = _agent_states[agent_id]
	var cur_lod := int(st["lod"])
	st["dwell_sec"] = float(st["dwell_sec"]) + maxf(delta, 0.0)

	var manual := int(st["manual_override"])
	if manual >= LOD_0_FULL and manual <= LOD_DORMANT:
		return _apply_lod_if_changed(agent_id, st, cur_lod, manual)

	# Critical gameplay promotions always override distance immediately!
	if bool(st["in_combat"]) or bool(st["mission_critical"]) or bool(st["is_interacting"]):
		return _apply_lod_if_changed(agent_id, st, cur_lod, LOD_0_FULL)

	var min_dist := _min_distance_to_observers(agent_pos)
	var desired := _compute_hysteresis_band(cur_lod, min_dist)

	if not bool(st["is_visible"]) and desired >= LOD_1_REDUCED and desired < LOD_3_BACKGROUND:
		desired = mini(desired + 1, LOD_3_BACKGROUND)
	if agent_priority >= high_priority_threshold:
		desired = mini(desired, LOD_1_REDUCED)
	if custom_relevance_rule.is_valid():
		desired = clampi(
			int(custom_relevance_rule.call(agent_id, st, min_dist, desired)),
			LOD_0_FULL,
			LOD_DORMANT
		)

	# Stepping down to lower detail requires min_dwell_sec to prevent visible LOD thrashing
	if desired > cur_lod and float(st["dwell_sec"]) < min_dwell_sec:
		return cur_lod
	return _apply_lod_if_changed(agent_id, st, cur_lod, desired)


func get_agent_lod(agent_id: String) -> int:
	if not _agent_states.has(agent_id):
		return LOD_0_FULL
	return int((_agent_states[agent_id] as Dictionary)["lod"])


func get_lod_distribution() -> Dictionary:
	var counts := {
		"lod_0": 0,
		"lod_1": 0,
		"lod_2": 0,
		"lod_3": 0,
		"dormant": 0,
	}
	for k in _agent_states.keys():
		var lv := int((_agent_states[k] as Dictionary)["lod"])
		if lv == LOD_0_FULL:
			counts["lod_0"] = int(counts["lod_0"]) + 1
		elif lv == LOD_1_REDUCED:
			counts["lod_1"] = int(counts["lod_1"]) + 1
		elif lv == LOD_2_SIMPLIFIED:
			counts["lod_2"] = int(counts["lod_2"]) + 1
		elif lv == LOD_3_BACKGROUND:
			counts["lod_3"] = int(counts["lod_3"]) + 1
		else:
			counts["dormant"] = int(counts["dormant"]) + 1
	return counts


func clear_all() -> void:
	_observers.clear()
	_agent_states.clear()


func _min_distance_to_observers(pos: Vector3) -> float:
	if _observers.is_empty() or not pos.is_finite():
		return 0.0
	var best := INF
	for obs in _observers:
		var d := pos.distance_to(obs)
		if d < best:
			best = d
	return best


func _compute_hysteresis_band(cur_lod: int, dist: float) -> int:
	var raw_band := LOD_3_BACKGROUND
	if dist <= lod0_max_dist:
		raw_band = LOD_0_FULL
	elif dist <= lod1_max_dist:
		raw_band = LOD_1_REDUCED
	elif dist <= lod2_max_dist:
		raw_band = LOD_2_SIMPLIFIED
	elif enable_dormant_state and dist >= dormant_min_dist:
		raw_band = LOD_DORMANT

	if raw_band == cur_lod:
		return cur_lod

	var boundaries := [lod0_max_dist, lod1_max_dist, lod2_max_dist, dormant_min_dist]
	if raw_band > cur_lod and cur_lod < boundaries.size():
		if dist < float(boundaries[cur_lod]) + hysteresis_margin:
			return cur_lod
	elif raw_band < cur_lod and (cur_lod - 1) < boundaries.size():
		if dist > float(boundaries[cur_lod - 1]) - hysteresis_margin:
			return cur_lod
	return raw_band


func _apply_lod_if_changed(agent_id: String, st: Dictionary, cur_lod: int, next_lod: int) -> int:
	if cur_lod == next_lod:
		return cur_lod
	st["lod"] = next_lod
	st["dwell_sec"] = 0.0
	agent_lod_changed.emit(agent_id, cur_lod, next_lod)
	return next_lod
