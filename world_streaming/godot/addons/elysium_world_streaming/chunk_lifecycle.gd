@tool
class_name ElysiumChunkLifecycle
extends RefCounted

enum ChunkState {
	UNLOADED = 0,
	REQUESTED = 1,
	QUEUED = 2,
	LOADING = 3,
	RESOURCE_READY = 4,
	ACTIVATION_PENDING = 5,
	ACTIVE = 6,
	DEACTIVATION_PENDING = 7,
	RELEASE_PENDING = 8,
	FAILED = 9,
}

const STATE_NAMES := {
	ChunkState.UNLOADED: "UNLOADED",
	ChunkState.REQUESTED: "REQUESTED",
	ChunkState.QUEUED: "QUEUED",
	ChunkState.LOADING: "LOADING",
	ChunkState.RESOURCE_READY: "RESOURCE_READY",
	ChunkState.ACTIVATION_PENDING: "ACTIVATION_PENDING",
	ChunkState.ACTIVE: "ACTIVE",
	ChunkState.DEACTIVATION_PENDING: "DEACTIVATION_PENDING",
	ChunkState.RELEASE_PENDING: "RELEASE_PENDING",
	ChunkState.FAILED: "FAILED",
}

const ALLOWED_TRANSITIONS := {
	ChunkState.UNLOADED: [ChunkState.REQUESTED],
	ChunkState.REQUESTED:
	[ChunkState.QUEUED, ChunkState.RESOURCE_READY, ChunkState.UNLOADED, ChunkState.FAILED],
	ChunkState.QUEUED:
	[
		ChunkState.LOADING,
		ChunkState.RESOURCE_READY,
		ChunkState.RELEASE_PENDING,
		ChunkState.UNLOADED,
		ChunkState.FAILED
	],
	ChunkState.LOADING:
	[ChunkState.RESOURCE_READY, ChunkState.RELEASE_PENDING, ChunkState.UNLOADED, ChunkState.FAILED],
	ChunkState.RESOURCE_READY:
	[ChunkState.ACTIVATION_PENDING, ChunkState.RELEASE_PENDING, ChunkState.UNLOADED],
	ChunkState.ACTIVATION_PENDING:
	[
		ChunkState.ACTIVE,
		ChunkState.DEACTIVATION_PENDING,
		ChunkState.RELEASE_PENDING,
		ChunkState.FAILED
	],
	ChunkState.ACTIVE: [ChunkState.DEACTIVATION_PENDING],
	ChunkState.DEACTIVATION_PENDING: [ChunkState.RELEASE_PENDING, ChunkState.ACTIVATION_PENDING],
	ChunkState.RELEASE_PENDING: [ChunkState.UNLOADED, ChunkState.REQUESTED],
	ChunkState.FAILED: [ChunkState.REQUESTED, ChunkState.UNLOADED],
}

var _records := {}
var _global_generation_seq := 0
var _illegal_transitions := 0
var _stale_rejections := 0


func ensure_chunk(chunk_id: String, coords: Vector3i, resource_path: String = "") -> Dictionary:
	if _records.has(chunk_id):
		var existing: Dictionary = _records[chunk_id]
		if not resource_path.is_empty():
			existing["resource_path"] = resource_path
		return existing
	var rec := {
		"chunk_id": chunk_id,
		"coords": coords,
		"resource_path": resource_path,
		"state": ChunkState.UNLOADED,
		"generation": 0,
		"speculative": false,
		"error_reason": "",
		"retry_count": 0,
		"request_usec": 0,
		"active_since_usec": 0,
		"instance_node": null,
		"loaded_resource": null,
	}
	_records[chunk_id] = rec
	return rec


func begin_new_request(
	chunk_id: String,
	coords: Vector3i,
	resource_path: String,
	is_speculative: bool = false,
	now_usec: int = 0
) -> int:
	var rec := ensure_chunk(chunk_id, coords, resource_path)
	var cur_state := int(rec["state"])
	if not is_transition_allowed(cur_state, ChunkState.REQUESTED):
		_illegal_transitions += 1
		return -1
	_global_generation_seq += 1
	rec["generation"] = _global_generation_seq
	rec["state"] = ChunkState.REQUESTED
	rec["speculative"] = is_speculative
	rec["error_reason"] = ""
	rec["request_usec"] = now_usec
	return _global_generation_seq


func transition(chunk_id: String, target_state: int, expected_generation: int = -1) -> bool:
	if not _records.has(chunk_id):
		_illegal_transitions += 1
		return false
	var rec: Dictionary = _records[chunk_id]
	if expected_generation >= 0 and int(rec["generation"]) != expected_generation:
		_stale_rejections += 1
		return false
	var cur_state := int(rec["state"])
	if not is_transition_allowed(cur_state, target_state):
		_illegal_transitions += 1
		return false
	rec["state"] = target_state
	if target_state == ChunkState.UNLOADED:
		rec["instance_node"] = null
		rec["loaded_resource"] = null
		rec["speculative"] = false
	return true


func bump_generation_for_abort(chunk_id: String) -> int:
	if not _records.has(chunk_id):
		return -1
	var rec: Dictionary = _records[chunk_id]
	_global_generation_seq += 1
	rec["generation"] = _global_generation_seq
	return _global_generation_seq


func is_generation_current(chunk_id: String, gen: int) -> bool:
	if not _records.has(chunk_id):
		return false
	var rec: Dictionary = _records[chunk_id]
	return int(rec["generation"]) == gen


func record_stale_rejection() -> void:
	_stale_rejections += 1


func mark_failed(chunk_id: String, gen: int, reason: String) -> bool:
	if not _records.has(chunk_id):
		return false
	var rec: Dictionary = _records[chunk_id]
	if gen >= 0 and int(rec["generation"]) != gen:
		_stale_rejections += 1
		return false
	if not is_transition_allowed(int(rec["state"]), ChunkState.FAILED):
		_illegal_transitions += 1
		return false
	rec["state"] = ChunkState.FAILED
	rec["error_reason"] = reason
	rec["retry_count"] = int(rec["retry_count"]) + 1
	rec["loaded_resource"] = null
	return true


func get_record(chunk_id: String) -> Dictionary:
	return _records.get(chunk_id, {})


func get_state(chunk_id: String) -> int:
	if not _records.has(chunk_id):
		return ChunkState.UNLOADED
	return int((_records[chunk_id] as Dictionary)["state"])


func get_all_chunk_ids() -> Array[String]:
	var out: Array[String] = []
	for k in _records.keys():
		out.append(str(k))
	out.sort()
	return out


func prune_unloaded_records() -> int:
	var to_erase: Array[String] = []
	for k in _records.keys():
		var rec: Dictionary = _records[k]
		if int(rec["state"]) == ChunkState.UNLOADED and rec["instance_node"] == null:
			to_erase.append(str(k))
	for k in to_erase:
		_records.erase(k)
	return to_erase.size()


func get_state_counts() -> Dictionary:
	var counts := {}
	for st_val in STATE_NAMES.keys():
		counts[STATE_NAMES[st_val]] = 0
	for k in _records.keys():
		var st := int((_records[k] as Dictionary)["state"])
		var label := str(STATE_NAMES.get(st, "UNKNOWN"))
		counts[label] = int(counts.get(label, 0)) + 1
	counts["tracked_records"] = _records.size()
	counts["illegal_transitions"] = _illegal_transitions
	counts["stale_rejections"] = _stale_rejections
	return counts


static func is_transition_allowed(from_state: int, to_state: int) -> bool:
	if not ALLOWED_TRANSITIONS.has(from_state):
		return false
	var allowed: Array = ALLOWED_TRANSITIONS[from_state]
	return allowed.has(to_state)


static func state_to_string(state_val: int) -> String:
	return str(STATE_NAMES.get(state_val, "UNKNOWN"))
