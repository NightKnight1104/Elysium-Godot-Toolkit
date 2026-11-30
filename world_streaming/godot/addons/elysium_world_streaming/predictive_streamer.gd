@tool
class_name ElysiumPredictiveStreamer
extends RefCounted

var enabled := true
var lookahead_seconds := 1.25
var min_speed_threshold := 2.0
var max_lookahead_distance := 192.0
var max_speculative_chunks := 6
var cone_radius_chunks := 1

var _active_speculative_ids: Array[String] = []
var _invalidations_count := 0
var _last_primary_observer_id := ""


func compute_speculative_chunks(
	grid: ElysiumSpatialGrid, observer_snapshots: Array[Dictionary], already_required: Dictionary
) -> Dictionary:
	if not enabled or max_speculative_chunks <= 0 or observer_snapshots.is_empty():
		_clear_speculative_if_any()
		return {}

	var primary := _pick_primary_observer(observer_snapshots)
	if primary.is_empty():
		_clear_speculative_if_any()
		return {}

	var obs_id := str(primary.get("observer_id", ""))
	var did_teleport := bool(primary.get("teleported", false))
	var did_reverse := bool(primary.get("direction_reversed", false))
	var switched_obs := (
		not _last_primary_observer_id.is_empty() and obs_id != _last_primary_observer_id
	)
	_last_primary_observer_id = obs_id

	if did_teleport or did_reverse or switched_obs:
		_invalidations_count += 1
		_active_speculative_ids.clear()
		if did_teleport:
			return {}

	var speed := float(primary.get("speed", 0.0))
	if speed < min_speed_threshold:
		_active_speculative_ids.clear()
		return {}

	var pos: Vector3 = primary["position"]
	var dir: Vector3 = primary["direction"]
	var look_dist := clampf(
		speed * lookahead_seconds, grid.chunk_size * 0.5, max_lookahead_distance
	)
	var target_pos := pos + dir.normalized() * look_dist
	var target_chunk := grid.world_to_chunk(target_pos)

	var candidates: Array[Dictionary] = []
	var y_span := cone_radius_chunks if grid.use_3d_partitioning else 0
	for dy in range(-y_span, y_span + 1):
		for dz in range(-cone_radius_chunks, cone_radius_chunks + 1):
			for dx in range(-cone_radius_chunks, cone_radius_chunks + 1):
				var c := Vector3i(target_chunk.x + dx, target_chunk.y + dy, target_chunk.z + dz)
				if not grid.is_within_bounds(c):
					continue
				var cid := grid.format_chunk_id(c)
				if already_required.has(cid):
					continue
				var w_center := grid.chunk_to_world_center(c)
				var to_chunk := w_center - pos
				if to_chunk.length_squared() > 0.01 and to_chunk.normalized().dot(dir) < 0.0:
					continue
				(
					candidates
					. append(
						{
							"chunk_id": cid,
							"coords": c,
							"dist_to_target_sq": target_pos.distance_squared_to(w_center),
						}
					)
				)

	candidates.sort_custom(
		func(a: Dictionary, b: Dictionary) -> bool:
			return float(a["dist_to_target_sq"]) < float(b["dist_to_target_sq"])
	)

	var out := {}
	var next_ids: Array[String] = []
	var cap := mini(max_speculative_chunks, candidates.size())
	for i in range(cap):
		var item: Dictionary = candidates[i]
		var cid := str(item["chunk_id"])
		out[cid] = item
		next_ids.append(cid)

	_active_speculative_ids = next_ids
	return out


func invalidate_all() -> void:
	if not _active_speculative_ids.is_empty():
		_invalidations_count += 1
	_active_speculative_ids.clear()


func get_stats() -> Dictionary:
	return {
		"enabled": enabled,
		"active_speculative_count": _active_speculative_ids.size(),
		"max_speculative_chunks": max_speculative_chunks,
		"invalidations_count": _invalidations_count,
	}


func _clear_speculative_if_any() -> void:
	_active_speculative_ids.clear()


func _pick_primary_observer(snapshots: Array[Dictionary]) -> Dictionary:
	var best := {}
	var best_weight := -1.0
	for s in snapshots:
		if not bool(s.get("enabled", true)):
			continue
		var w := float(s.get("priority_weight", 1.0))
		if w > best_weight:
			best_weight = w
			best = s
	return best
