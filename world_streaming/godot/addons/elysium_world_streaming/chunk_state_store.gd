@tool
class_name ElysiumChunkStateStore
extends RefCounted

## Genre-agnostic serializable chunk state delta store.
##
## Preserves custom per-chunk modifications (removed/collected object IDs, custom key-value data)
## across chunk unload/reload cycles without imposing any game-specific savegame schema.

signal chunk_state_saved(chunk_id: String, state_dict: Dictionary)
signal chunk_state_applied(chunk_id: String, state_dict: Dictionary)

const MAX_TRACKED_CHUNKS := 50000

var _states_by_chunk := {}


func has_chunk_state(chunk_id: String) -> bool:
	return _states_by_chunk.has(chunk_id)


func set_chunk_value(chunk_id: String, key: String, value: Variant) -> bool:
	if chunk_id.is_empty() or key.is_empty():
		return false
	if not _states_by_chunk.has(chunk_id) and _states_by_chunk.size() >= MAX_TRACKED_CHUNKS:
		return false
	var st := _ensure_entry(chunk_id)
	(st["custom_data"] as Dictionary)[key] = value
	return true


func mark_entity_removed(chunk_id: String, entity_id: String) -> bool:
	if chunk_id.is_empty() or entity_id.is_empty():
		return false
	if not _states_by_chunk.has(chunk_id) and _states_by_chunk.size() >= MAX_TRACKED_CHUNKS:
		return false
	var st := _ensure_entry(chunk_id)
	var rem: Dictionary = st["removed_entities"]
	rem[entity_id] = true
	return true


func is_entity_removed(chunk_id: String, entity_id: String) -> bool:
	if not _states_by_chunk.has(chunk_id):
		return false
	var st: Dictionary = _states_by_chunk[chunk_id]
	return (st["removed_entities"] as Dictionary).has(entity_id)


func get_chunk_state(chunk_id: String) -> Dictionary:
	if not _states_by_chunk.has(chunk_id):
		return {}
	return (_states_by_chunk[chunk_id] as Dictionary).duplicate(true)


func capture_from_chunk_node(chunk_id: String, chunk_node: Node) -> void:
	if chunk_node == null or not is_instance_valid(chunk_node):
		return
	if chunk_node.has_method("extract_streaming_chunk_state"):
		var extracted: Variant = chunk_node.call("extract_streaming_chunk_state")
		if typeof(extracted) == TYPE_DICTIONARY:
			var st := _ensure_entry(chunk_id)
			var ext_d: Dictionary = extracted
			if ext_d.has("custom_data") and typeof(ext_d["custom_data"]) == TYPE_DICTIONARY:
				st["custom_data"] = (ext_d["custom_data"] as Dictionary).duplicate(true)
			if ext_d.has("removed_entities") and typeof(ext_d["removed_entities"]) == TYPE_ARRAY:
				var rem: Dictionary = st["removed_entities"]
				for eid in ext_d["removed_entities"] as Array:
					rem[str(eid)] = true
			chunk_state_saved.emit(chunk_id, st.duplicate(true))


func apply_to_chunk_node(chunk_id: String, chunk_node: Node) -> void:
	if (
		chunk_node == null
		or not is_instance_valid(chunk_node)
		or not _states_by_chunk.has(chunk_id)
	):
		return
	var st: Dictionary = (_states_by_chunk[chunk_id] as Dictionary).duplicate(true)
	var rem: Dictionary = st["removed_entities"]
	for eid_key in rem.keys():
		var child := chunk_node.find_child(str(eid_key), true, false)
		if child != null:
			child.get_parent().remove_child(child)
			child.free()
	if chunk_node.has_method("apply_streaming_chunk_state"):
		chunk_node.call("apply_streaming_chunk_state", st)
	chunk_state_applied.emit(chunk_id, st)


func export_serializable_dict() -> Dictionary:
	var chunks_out := {}
	for cid_v in _states_by_chunk.keys():
		var cid := str(cid_v)
		var st: Dictionary = _states_by_chunk[cid]
		var rem_arr: Array[String] = []
		for rk in (st["removed_entities"] as Dictionary).keys():
			rem_arr.append(str(rk))
		rem_arr.sort()
		chunks_out[cid] = {
			"removed_entities": rem_arr,
			"custom_data": (st["custom_data"] as Dictionary).duplicate(true),
		}
	return {"schema_version": "1.0.0", "chunks": chunks_out}


func import_serializable_dict(payload: Dictionary) -> bool:
	if not payload.has("chunks") or typeof(payload["chunks"]) != TYPE_DICTIONARY:
		return false
	var raw_chunks: Dictionary = payload["chunks"]
	if raw_chunks.size() > MAX_TRACKED_CHUNKS:
		return false
	_states_by_chunk.clear()
	for cid_v in raw_chunks.keys():
		var cid := str(cid_v)
		if typeof(raw_chunks[cid_v]) != TYPE_DICTIONARY:
			continue
		var entry: Dictionary = raw_chunks[cid_v]
		var rem_map := {}
		if entry.has("removed_entities") and typeof(entry["removed_entities"]) == TYPE_ARRAY:
			for rk in entry["removed_entities"] as Array:
				rem_map[str(rk)] = true
		var cdata := {}
		if entry.has("custom_data") and typeof(entry["custom_data"]) == TYPE_DICTIONARY:
			cdata = (entry["custom_data"] as Dictionary).duplicate(true)
		_states_by_chunk[cid] = {
			"removed_entities": rem_map,
			"custom_data": cdata,
		}
	return true


func clear_all() -> void:
	_states_by_chunk.clear()


func _ensure_entry(chunk_id: String) -> Dictionary:
	if not _states_by_chunk.has(chunk_id):
		_states_by_chunk[chunk_id] = {
			"removed_entities": {},
			"custom_data": {},
		}
	return _states_by_chunk[chunk_id]
