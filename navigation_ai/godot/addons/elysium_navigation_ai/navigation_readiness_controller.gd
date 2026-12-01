@tool
class_name ElysiumNavigationReadinessController
extends RefCounted

signal map_readiness_changed(map_id: String, new_state: String, generation: int)

const STATE_INITIALIZING := "initializing"
const STATE_REGISTERED := "registered"
const STATE_SYNC_PENDING := "sync_pending"
const STATE_READY := "ready"
const STATE_UPDATING := "updating"
const STATE_DISABLED := "disabled"
const STATE_RELEASED := "released"
const STATE_ERROR_TIMEOUT := "error_sync_timeout"

var max_sync_wait_sec := 5.0
var diagnostics: ElysiumNavigationDiagnostics = null

var _maps := {}


func track_map(map_id: String, map_rid: RID, is_active: bool = true) -> bool:
	if map_id.is_empty() or not map_rid.is_valid():
		return false
	var cur_iter := NavigationServer3D.map_get_iteration_id(map_rid)
	var initial_state := STATE_REGISTERED if is_active else STATE_DISABLED
	_maps[map_id] = {
		"map_id": map_id,
		"map_rid": map_rid,
		"state": initial_state,
		"generation": 1,
		"required_min_iteration": maxi(cur_iter + 1, 1),
		"last_observed_iteration": cur_iter,
		"enabled_region_count": 0,
		"sync_wait_sec": 0.0,
		"active": is_active,
	}
	map_readiness_changed.emit(map_id, initial_state, 1)
	return true


func notify_topology_mutated(
	map_id: String, enabled_region_count: int, bump_generation: bool = true
) -> int:
	if not _maps.has(map_id):
		return -1
	var entry: Dictionary = _maps[map_id]
	if str(entry["state"]) == STATE_RELEASED:
		return -1
	var map_rid: RID = entry["map_rid"]
	if not map_rid.is_valid():
		_transition(entry, STATE_RELEASED)
		return -1

	if bump_generation:
		entry["generation"] = int(entry["generation"]) + 1
	entry["enabled_region_count"] = maxi(enabled_region_count, 0)
	entry["sync_wait_sec"] = 0.0

	var cur_iter := NavigationServer3D.map_get_iteration_id(map_rid)
	# Empirical Godot 4.6.3 / 4.7.2 rule: when cur_iter == 0 on a brand-new map,
	# iteration 1 commits map activation and iteration 2 commits region polygon merges.
	var delta_iters := 2 if cur_iter == 0 else 1
	entry["required_min_iteration"] = cur_iter + delta_iters

	if not bool(entry["active"]) or enabled_region_count <= 0:
		_transition(entry, STATE_DISABLED if not bool(entry["active"]) else STATE_REGISTERED)
	elif str(entry["state"]) == STATE_READY:
		_transition(entry, STATE_UPDATING)
	else:
		_transition(entry, STATE_SYNC_PENDING)
	return int(entry["generation"])


func set_map_enabled_flag(map_id: String, active: bool) -> void:
	if not _maps.has(map_id):
		return
	var entry: Dictionary = _maps[map_id]
	if str(entry["state"]) == STATE_RELEASED:
		return
	entry["active"] = active
	entry["sync_wait_sec"] = 0.0
	if not active:
		_transition(entry, STATE_DISABLED)
	else:
		notify_topology_mutated(map_id, int(entry["enabled_region_count"]), true)


func mark_map_released(map_id: String) -> void:
	if not _maps.has(map_id):
		return
	var entry: Dictionary = _maps[map_id]
	entry["enabled_region_count"] = 0
	entry["active"] = false
	_transition(entry, STATE_RELEASED)


func poll_synchronization(delta: float) -> void:
	var dt := maxf(delta, 0.0)
	for map_id_v in _maps.keys():
		var entry: Dictionary = _maps[map_id_v]
		var st := str(entry["state"])
		if st in [STATE_RELEASED, STATE_DISABLED, STATE_REGISTERED, STATE_ERROR_TIMEOUT]:
			continue
		var map_rid: RID = entry["map_rid"]
		if not map_rid.is_valid():
			_transition(entry, STATE_RELEASED)
			continue
		var cur_iter := NavigationServer3D.map_get_iteration_id(map_rid)
		entry["last_observed_iteration"] = cur_iter
		var req_iter := int(entry["required_min_iteration"])
		if int(entry["enabled_region_count"]) > 0 and cur_iter >= req_iter:
			entry["sync_wait_sec"] = 0.0
			_transition(entry, STATE_READY)
		elif st in [STATE_SYNC_PENDING, STATE_UPDATING]:
			var waited := float(entry["sync_wait_sec"]) + dt
			entry["sync_wait_sec"] = waited
			if waited >= max_sync_wait_sec:
				_transition(entry, STATE_ERROR_TIMEOUT)
				if diagnostics != null:
					diagnostics.record_event(
						"error",
						ElysiumNavigationDiagnostics.CODE_NAVIGATION_NOT_READY,
						"Map '%s' exceeded max_sync_wait_sec (%.2fs)." % [str(map_id_v), waited],
						"",
						str(map_id_v)
					)


func mark_force_synchronized(map_id: String) -> bool:
	if not _maps.has(map_id):
		return false
	var entry: Dictionary = _maps[map_id]
	var map_rid: RID = entry["map_rid"]
	if not map_rid.is_valid() or not bool(entry["active"]):
		return false
	var cur_iter := NavigationServer3D.map_get_iteration_id(map_rid)
	entry["last_observed_iteration"] = cur_iter
	entry["required_min_iteration"] = cur_iter
	entry["sync_wait_sec"] = 0.0
	if int(entry["enabled_region_count"]) > 0 and cur_iter > 0:
		_transition(entry, STATE_READY)
		return true
	return false


func is_map_query_ready(map_id: String) -> bool:
	if not _maps.has(map_id):
		return false
	var entry: Dictionary = _maps[map_id]
	if str(entry["state"]) != STATE_READY or not bool(entry["active"]):
		return false
	var map_rid: RID = entry["map_rid"]
	if not map_rid.is_valid() or int(entry["enabled_region_count"]) <= 0:
		return false
	return NavigationServer3D.map_get_iteration_id(map_rid) >= int(entry["required_min_iteration"])


func get_map_state(map_id: String) -> String:
	if not _maps.has(map_id):
		return "unregistered"
	return str((_maps[map_id] as Dictionary)["state"])


func get_map_generation(map_id: String) -> int:
	if not _maps.has(map_id):
		return -1
	return int((_maps[map_id] as Dictionary)["generation"])


func get_readiness_snapshot() -> Dictionary:
	var out := {}
	for k in _maps.keys():
		var e: Dictionary = _maps[k]
		out[str(k)] = {
			"state": str(e["state"]),
			"generation": int(e["generation"]),
			"enabled_region_count": int(e["enabled_region_count"]),
			"required_min_iteration": int(e["required_min_iteration"]),
			"last_observed_iteration": int(e["last_observed_iteration"]),
			"sync_wait_sec": snappedf(float(e["sync_wait_sec"]), 0.001),
		}
	return out


func on_streaming_chunk_loaded(map_id: String, active_regions_after: int) -> int:
	return notify_topology_mutated(map_id, active_regions_after, true)


func on_streaming_chunk_unloading(map_id: String, active_regions_after: int) -> int:
	return notify_topology_mutated(map_id, active_regions_after, true)


func _transition(entry: Dictionary, next_state: String) -> void:
	var prev := str(entry["state"])
	if prev == next_state:
		return
	entry["state"] = next_state
	map_readiness_changed.emit(str(entry["map_id"]), next_state, int(entry["generation"]))
