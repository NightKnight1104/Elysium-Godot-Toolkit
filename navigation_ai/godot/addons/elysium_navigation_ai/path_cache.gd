@tool
class_name ElysiumPathCache
extends RefCounted

var enabled := true
var max_entries := 512
var max_estimated_bytes := 4194304
var ttl_sec := 5.0
var negative_ttl_sec := 1.0
var cache_negative_results := true
var cell_quantization := 2.0
var max_vertical_reuse_delta := 0.6
var max_endpoint_reuse_radius := 1.25

var _entries := {}
var _lru_order: Array[String] = []
var _estimated_bytes := 0
var _hits := 0
var _misses := 0
var _evictions := 0


func lookup_path(
	map_id: String,
	map_generation: int,
	profile_id: String,
	navigation_layers: int,
	optimize: bool,
	start_pos: Vector3,
	goal_pos: Vector3,
	now_sec: float,
	corridor_validator: Callable = Callable()
) -> Dictionary:
	if not enabled or max_entries <= 0 or max_estimated_bytes <= 0:
		_misses += 1
		return {"hit": false}

	var key := _make_key(
		map_id, map_generation, profile_id, navigation_layers, optimize, start_pos, goal_pos
	)
	if not _entries.has(key):
		_misses += 1
		return {"hit": false}

	var rec: Dictionary = _entries[key]
	if now_sec > float(rec["expires_at_sec"]):
		_remove_key(key)
		_misses += 1
		return {"hit": false}

	# Conservative 3D height & endpoint proximity check: prevent cross-floor or cross-wall reuse!
	var orig_s: Vector3 = rec["origin_start"]
	var orig_g: Vector3 = rec["origin_goal"]
	var valid_endpoints := (
		absf(start_pos.y - orig_s.y) <= max_vertical_reuse_delta
		and absf(goal_pos.y - orig_g.y) <= max_vertical_reuse_delta
		and start_pos.distance_to(orig_s) <= max_endpoint_reuse_radius
		and goal_pos.distance_to(orig_g) <= max_endpoint_reuse_radius
	)
	if not valid_endpoints:
		_misses += 1
		return {"hit": false}

	var cached_path: PackedVector3Array = rec["path"]
	if corridor_validator.is_valid() and not cached_path.is_empty():
		var ok_corridor := bool(corridor_validator.call(start_pos, goal_pos, cached_path))
		if not ok_corridor:
			_misses += 1
			return {"hit": false}

	_touch_lru(key)
	_hits += 1
	var adapted := cached_path.duplicate()
	if adapted.size() >= 2:
		adapted[0] = start_pos
		adapted[adapted.size() - 1] = goal_pos
	return {
		"hit": true,
		"is_negative": bool(rec["is_negative"]),
		"path": adapted,
	}


func store_path(
	map_id: String,
	map_generation: int,
	profile_id: String,
	navigation_layers: int,
	optimize: bool,
	start_pos: Vector3,
	goal_pos: Vector3,
	path: PackedVector3Array,
	now_sec: float
) -> void:
	if not enabled or max_entries <= 0 or max_estimated_bytes <= 0:
		return
	var is_neg := path.is_empty()
	if is_neg and not cache_negative_results:
		return

	var key := _make_key(
		map_id, map_generation, profile_id, navigation_layers, optimize, start_pos, goal_pos
	)
	if _entries.has(key):
		_remove_key(key)

	var est := _estimate_entry_bytes(key, path)
	if est > max_estimated_bytes:
		return

	while (
		(_entries.size() >= max_entries or (_estimated_bytes + est) > max_estimated_bytes)
		and not _lru_order.is_empty()
	):
		var victim: String = _lru_order[0]
		_remove_key(victim)
		_evictions += 1

	var life := negative_ttl_sec if is_neg else ttl_sec
	_entries[key] = {
		"map_id": map_id,
		"map_generation": map_generation,
		"origin_start": start_pos,
		"origin_goal": goal_pos,
		"is_negative": is_neg,
		"path": path.duplicate(),
		"expires_at_sec": now_sec + maxf(life, 0.05),
		"est_bytes": est,
	}
	_lru_order.append(key)
	_estimated_bytes += est


func invalidate_map(map_id: String) -> int:
	var to_drop: Array[String] = []
	for k_v in _entries.keys():
		var k := str(k_v)
		if str((_entries[k] as Dictionary)["map_id"]) == map_id:
			to_drop.append(k)
	for k in to_drop:
		_remove_key(k)
	return to_drop.size()


func invalidate_stale_generations(map_id: String, min_valid_generation: int) -> int:
	var to_drop: Array[String] = []
	for k_v in _entries.keys():
		var k := str(k_v)
		var rec: Dictionary = _entries[k]
		if str(rec["map_id"]) == map_id and int(rec["map_generation"]) < min_valid_generation:
			to_drop.append(k)
	for k in to_drop:
		_remove_key(k)
	return to_drop.size()


func clear() -> void:
	_entries.clear()
	_lru_order.clear()
	_estimated_bytes = 0


func get_stats() -> Dictionary:
	var total := _hits + _misses
	return {
		"enabled": enabled,
		"entry_count": _entries.size(),
		"max_entries": max_entries,
		"estimated_bytes": _estimated_bytes,
		"max_estimated_bytes": max_estimated_bytes,
		"hits": _hits,
		"misses": _misses,
		"evictions": _evictions,
		"hit_rate": snappedf(float(_hits) / float(total), 0.0001) if total > 0 else 0.0,
	}


func _make_key(
	map_id: String,
	map_generation: int,
	profile_id: String,
	navigation_layers: int,
	optimize: bool,
	start_pos: Vector3,
	goal_pos: Vector3
) -> String:
	var q := maxf(cell_quantization, 0.25)
	var sx := int(floor(start_pos.x / q))
	var sy := int(floor(start_pos.y / maxf(max_vertical_reuse_delta, 0.25)))
	var sz := int(floor(start_pos.z / q))
	var gx := int(floor(goal_pos.x / q))
	var gy := int(floor(goal_pos.y / maxf(max_vertical_reuse_delta, 0.25)))
	var gz := int(floor(goal_pos.z / q))
	return (
		"%s|%d|%s|%d|%d|%d,%d,%d->%d,%d,%d"
		% [
			map_id,
			map_generation,
			profile_id,
			navigation_layers,
			1 if optimize else 0,
			sx,
			sy,
			sz,
			gx,
			gy,
			gz,
		]
	)


func _estimate_entry_bytes(key: String, path: PackedVector3Array) -> int:
	return 160 + key.length() * 2 + path.size() * 24


func _touch_lru(key: String) -> void:
	_lru_order.erase(key)
	_lru_order.append(key)


func _remove_key(key: String) -> void:
	if _entries.has(key):
		var rec: Dictionary = _entries[key]
		_estimated_bytes = maxi(_estimated_bytes - int(rec["est_bytes"]), 0)
		_entries.erase(key)
	_lru_order.erase(key)
