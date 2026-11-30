@tool
class_name ElysiumSpatialGrid
extends RefCounted

const MAX_COORD_ABS := 1000000
const MAX_MANIFEST_CHUNKS := 100000

var chunk_size := 64.0
var use_3d_partitioning := false
var has_world_bounds := false
var min_chunk := Vector3i(-16, 0, -16)
var max_chunk := Vector3i(16, 0, 16)

var _manifest_by_id := {}


func configure(
	new_chunk_size: float,
	enable_3d: bool = false,
	enable_bounds: bool = false,
	bounds_min: Vector3i = Vector3i(-16, 0, -16),
	bounds_max: Vector3i = Vector3i(16, 0, 16)
) -> bool:
	if is_nan(new_chunk_size) or is_inf(new_chunk_size) or new_chunk_size < 1.0:
		return false
	if enable_bounds:
		if (
			bounds_min.x > bounds_max.x
			or bounds_min.y > bounds_max.y
			or bounds_min.z > bounds_max.z
		):
			return false
	chunk_size = clampf(new_chunk_size, 1.0, 100000.0)
	use_3d_partitioning = enable_3d
	has_world_bounds = enable_bounds
	min_chunk = bounds_min
	max_chunk = bounds_max
	return true


func world_to_chunk(world_pos: Vector3) -> Vector3i:
	if (
		is_nan(world_pos.x)
		or is_nan(world_pos.y)
		or is_nan(world_pos.z)
		or is_inf(world_pos.x)
		or is_inf(world_pos.y)
		or is_inf(world_pos.z)
	):
		return Vector3i.ZERO
	var cx := clampi(floori(world_pos.x / chunk_size), -MAX_COORD_ABS, MAX_COORD_ABS)
	var cy := (
		clampi(floori(world_pos.y / chunk_size), -MAX_COORD_ABS, MAX_COORD_ABS)
		if use_3d_partitioning
		else 0
	)
	var cz := clampi(floori(world_pos.z / chunk_size), -MAX_COORD_ABS, MAX_COORD_ABS)
	return Vector3i(cx, cy, cz)


func chunk_to_world_origin(coords: Vector3i) -> Vector3:
	var y_val := float(coords.y) * chunk_size if use_3d_partitioning else 0.0
	return Vector3(float(coords.x) * chunk_size, y_val, float(coords.z) * chunk_size)


func chunk_to_world_center(coords: Vector3i) -> Vector3:
	var half := chunk_size * 0.5
	var y_center := (float(coords.y) * chunk_size + half) if use_3d_partitioning else 0.0
	return Vector3(
		float(coords.x) * chunk_size + half, y_center, float(coords.z) * chunk_size + half
	)


func get_chunk_aabb(coords: Vector3i, vertical_height: float = 64.0) -> AABB:
	var origin := chunk_to_world_origin(coords)
	var size_y := chunk_size if use_3d_partitioning else maxf(vertical_height, 1.0)
	var pos_y := origin.y if use_3d_partitioning else -size_y * 0.5
	return AABB(Vector3(origin.x, pos_y, origin.z), Vector3(chunk_size, size_y, chunk_size))


func is_within_bounds(coords: Vector3i) -> bool:
	if not has_world_bounds:
		return true
	if not use_3d_partitioning:
		return (
			coords.x >= min_chunk.x
			and coords.x <= max_chunk.x
			and coords.z >= min_chunk.z
			and coords.z <= max_chunk.z
		)
	return (
		coords.x >= min_chunk.x
		and coords.x <= max_chunk.x
		and coords.y >= min_chunk.y
		and coords.y <= max_chunk.y
		and coords.z >= min_chunk.z
		and coords.z <= max_chunk.z
	)


func format_chunk_id(coords: Vector3i) -> String:
	if use_3d_partitioning:
		return "chunk_%d_%d_%d" % [coords.x, coords.y, coords.z]
	return "chunk_%d_%d" % [coords.x, coords.z]


func parse_chunk_id(chunk_id: String) -> Dictionary:
	if not chunk_id.begins_with("chunk_"):
		return {"valid": false}
	var parts := chunk_id.trim_prefix("chunk_").split("_")
	if parts.size() == 2 and parts[0].is_valid_int() and parts[1].is_valid_int():
		var cx := int(parts[0])
		var cz := int(parts[1])
		return {"valid": true, "coords": Vector3i(cx, 0, cz), "is_3d": false}
	if (
		parts.size() == 3
		and parts[0].is_valid_int()
		and parts[1].is_valid_int()
		and parts[2].is_valid_int()
	):
		var cx3 := int(parts[0])
		var cy3 := int(parts[1])
		var cz3 := int(parts[2])
		return {"valid": true, "coords": Vector3i(cx3, cy3, cz3), "is_3d": true}
	return {"valid": false}


func select_chunks_for_observers(
	observer_positions: Array[Vector3], active_radius: int, unload_margin: int
) -> Dictionary:
	var r_act := clampi(active_radius, 0, 64)
	var r_ret := clampi(active_radius + maxi(unload_margin, 0), r_act, 96)
	var required_map := {}
	var retained_map := {}

	for obs_pos in observer_positions:
		var center_c := world_to_chunk(obs_pos)
		var y_min := -r_ret if use_3d_partitioning else 0
		var y_max := r_ret if use_3d_partitioning else 0
		for dy in range(y_min, y_max + 1):
			for dz in range(-r_ret, r_ret + 1):
				for dx in range(-r_ret, r_ret + 1):
					var c := Vector3i(center_c.x + dx, center_c.y + dy, center_c.z + dz)
					if not is_within_bounds(c):
						continue
					var chebyshev := maxi(maxi(absi(dx), absi(dz)), absi(dy))
					var cid := format_chunk_id(c)
					var w_center := chunk_to_world_center(c)
					var dist_sq := obs_pos.distance_squared_to(w_center)
					_record_candidate(retained_map, cid, c, dist_sq)
					if chebyshev <= r_act:
						_record_candidate(required_map, cid, c, dist_sq)

	return {
		"required": required_map,
		"retained": retained_map,
	}


func load_manifest_dict(manifest: Dictionary) -> Dictionary:
	var errors: Array[String] = []
	if not manifest.has("chunks") or typeof(manifest["chunks"]) != TYPE_ARRAY:
		return {"valid": false, "errors": ["Missing 'chunks' array in manifest."]}
	var raw_chunks: Array = manifest["chunks"]
	if raw_chunks.size() > MAX_MANIFEST_CHUNKS:
		return {"valid": false, "errors": ["Manifest chunk count exceeds limit."]}

	var parsed := {}
	for idx in range(raw_chunks.size()):
		if typeof(raw_chunks[idx]) != TYPE_DICTIONARY:
			errors.append("Chunk %d is not a dictionary." % idx)
			continue
		var entry: Dictionary = raw_chunks[idx]
		var coords_arr: Variant = entry.get("coords", null)
		if typeof(coords_arr) != TYPE_ARRAY or (coords_arr as Array).size() != 3:
			errors.append("Chunk %d invalid coords." % idx)
			continue
		var ca: Array = coords_arr
		var c := Vector3i(int(ca[0]), int(ca[1]), int(ca[2]))
		var cid := format_chunk_id(c)
		if parsed.has(cid):
			errors.append("Duplicate chunk ID: " + cid)
			continue
		var rpath_v: Variant = entry.get("resource_path", "")
		var rpath := str(rpath_v) if typeof(rpath_v) == TYPE_STRING else ""
		if not rpath.is_empty() and not is_safe_res_uri(rpath):
			errors.append("Unsafe resource_path in %s: %s" % [cid, rpath])
			continue
		parsed[cid] = {
			"chunk_id": cid,
			"coords": c,
			"resource_path": rpath,
			"estimated_bytes": maxi(int(entry.get("estimated_bytes", 65536)), 0),
			"instances": entry.get("instances", []),
			"lod_variants": entry.get("lod_variants", []),
		}

	if not errors.is_empty():
		return {"valid": false, "errors": errors}
	_manifest_by_id = parsed
	return {"valid": true, "chunk_count": _manifest_by_id.size(), "errors": errors}


func get_manifest_entry(chunk_id: String) -> Dictionary:
	return _manifest_by_id.get(chunk_id, {})


func clear_manifest() -> void:
	_manifest_by_id.clear()


static func is_safe_res_uri(uri: String) -> bool:
	if not uri.begins_with("res://") or uri.contains("\\") or uri.find(char(0)) >= 0:
		return false
	var sub := uri.trim_prefix("res://")
	if sub.is_empty():
		return false
	for seg in sub.split("/"):
		if seg.is_empty() or seg == "." or seg == "..":
			return false
	return true


func _record_candidate(bucket: Dictionary, cid: String, coords: Vector3i, dist_sq: float) -> void:
	if bucket.has(cid):
		var cur: Dictionary = bucket[cid]
		if dist_sq < float(cur["min_distance_sq"]):
			cur["min_distance_sq"] = dist_sq
	else:
		bucket[cid] = {
			"chunk_id": cid,
			"coords": coords,
			"min_distance_sq": dist_sq,
		}
