@tool
class_name ElysiumSpatialIndex3D
extends RefCounted

var cell_size := 8.0
var vertical_cell_size := 4.0
var xz_only := false
var diagnostics: ElysiumNavigationDiagnostics = null

var _cells := {}
var _items := {}


func configure(
	p_cell_size: float = 8.0, p_vertical_cell_size: float = 4.0, p_xz_only: bool = false
) -> bool:
	if p_cell_size <= 0.0 or p_vertical_cell_size <= 0.0:
		return false
	if is_nan(p_cell_size) or is_inf(p_cell_size):
		return false
	cell_size = p_cell_size
	vertical_cell_size = p_vertical_cell_size
	xz_only = p_xz_only
	rebuild_cells()
	return true


func upsert_entry(
	entry_id: String, position: Vector3, agent_class: String = "", groups: Array[String] = []
) -> bool:
	if entry_id.is_empty() or not position.is_finite():
		return false
	var new_cell := _pos_to_cell(position)
	if _items.has(entry_id):
		var existing: Dictionary = _items[entry_id]
		var old_cell: Vector3i = existing["cell"]
		if old_cell != new_cell:
			_remove_from_bucket(old_cell, entry_id)
			_add_to_bucket(new_cell, entry_id)
		existing["position"] = position
		existing["cell"] = new_cell
		existing["agent_class"] = agent_class
		existing["groups"] = groups.duplicate()
	else:
		_items[entry_id] = {
			"id": entry_id,
			"position": position,
			"cell": new_cell,
			"agent_class": agent_class,
			"groups": groups.duplicate(),
		}
		_add_to_bucket(new_cell, entry_id)
	return true


func teleport_entry(entry_id: String, new_position: Vector3) -> bool:
	if not _items.has(entry_id) or not new_position.is_finite():
		return false
	var rec: Dictionary = _items[entry_id]
	var gs: Array[String] = []
	for g in rec["groups"]:
		gs.append(str(g))
	return upsert_entry(entry_id, new_position, str(rec["agent_class"]), gs)


func remove_entry(entry_id: String) -> bool:
	if not _items.has(entry_id):
		return false
	var rec: Dictionary = _items[entry_id]
	_remove_from_bucket(rec["cell"] as Vector3i, entry_id)
	_items.erase(entry_id)
	return true


func query_radius(
	origin: Vector3,
	radius: float,
	max_results: int = 0,
	filter_class: String = "",
	filter_group: String = "",
	exclude_id: String = "",
	max_vertical_diff: float = -1.0
) -> Array[Dictionary]:
	var t0 := Time.get_ticks_usec()
	var results: Array[Dictionary] = []
	if not origin.is_finite() or radius < 0.0 or is_nan(radius) or is_inf(radius):
		return results

	var r_sq := radius * radius
	var min_c := _pos_to_cell(origin - Vector3(radius, radius, radius))
	var max_c := _pos_to_cell(origin + Vector3(radius, radius, radius))
	var y_start := 0 if xz_only else min_c.y
	var y_end := 0 if xz_only else max_c.y

	for cx in range(min_c.x, max_c.x + 1):
		for cy in range(y_start, y_end + 1):
			for cz in range(min_c.z, max_c.z + 1):
				var bucket_v: Variant = _cells.get(Vector3i(cx, cy, cz), null)
				if bucket_v == null:
					continue
				_collect_matching_from_bucket(
					bucket_v as Dictionary,
					origin,
					r_sq,
					filter_class,
					filter_group,
					exclude_id,
					max_vertical_diff,
					results
				)

	_sort_hits(results)
	if max_results > 0 and results.size() > max_results:
		results.resize(max_results)
	if diagnostics != null:
		diagnostics.record_spatial_query_usec(float(Time.get_ticks_usec() - t0))
	return results


func query_k_nearest(
	origin: Vector3,
	k: int,
	max_search_radius: float,
	filter_class: String = "",
	filter_group: String = "",
	exclude_id: String = ""
) -> Array[Dictionary]:
	if k <= 0:
		return []
	return query_radius(origin, max_search_radius, k, filter_class, filter_group, exclude_id, -1.0)


func query_radius_linear_reference(
	origin: Vector3,
	radius: float,
	max_results: int = 0,
	filter_class: String = "",
	filter_group: String = "",
	exclude_id: String = "",
	max_vertical_diff: float = -1.0
) -> Array[Dictionary]:
	var results: Array[Dictionary] = []
	if not origin.is_finite() or radius < 0.0:
		return results
	var r_sq := radius * radius
	for eid_v in _items.keys():
		var eid := str(eid_v)
		if eid == exclude_id:
			continue
		var rec: Dictionary = _items[eid]
		if not _passes_filters(rec, origin, filter_class, filter_group, max_vertical_diff):
			continue
		var pos: Vector3 = rec["position"]
		var d_sq := _dist_sq_mode(origin, pos)
		if d_sq <= r_sq + 1e-6:
			results.append({"id": eid, "position": pos, "distance_sq": d_sq})
	_sort_hits(results)
	if max_results > 0 and results.size() > max_results:
		results.resize(max_results)
	return results


func rebuild_cells() -> void:
	_cells.clear()
	for eid_v in _items.keys():
		var eid := str(eid_v)
		var rec: Dictionary = _items[eid]
		var c := _pos_to_cell(rec["position"] as Vector3)
		rec["cell"] = c
		_add_to_bucket(c, eid)


func get_stats() -> Dictionary:
	var total_bucket_refs := 0
	for ck in _cells.keys():
		total_bucket_refs += (_cells[ck] as Dictionary).size()
	return {
		"item_count": _items.size(),
		"non_empty_cells": _cells.size(),
		"total_bucket_refs": total_bucket_refs,
		"cell_size": cell_size,
		"xz_only": xz_only,
	}


func clear() -> void:
	_cells.clear()
	_items.clear()


func _collect_matching_from_bucket(
	bucket: Dictionary,
	origin: Vector3,
	r_sq: float,
	filter_class: String,
	filter_group: String,
	exclude_id: String,
	max_vertical_diff: float,
	results: Array[Dictionary]
) -> void:
	for eid_v in bucket.keys():
		var eid := str(eid_v)
		if eid == exclude_id or not _items.has(eid):
			continue
		var rec: Dictionary = _items[eid]
		if not _passes_filters(rec, origin, filter_class, filter_group, max_vertical_diff):
			continue
		var pos: Vector3 = rec["position"]
		var d_sq := _dist_sq_mode(origin, pos)
		if d_sq <= r_sq + 1e-6:
			results.append({"id": eid, "position": pos, "distance_sq": d_sq})


func _passes_filters(
	rec: Dictionary,
	origin: Vector3,
	filter_class: String,
	filter_group: String,
	max_vertical_diff: float
) -> bool:
	if not filter_class.is_empty() and str(rec["agent_class"]) != filter_class:
		return false
	if not filter_group.is_empty() and not (rec["groups"] as Array).has(filter_group):
		return false
	if max_vertical_diff >= 0.0:
		var pos: Vector3 = rec["position"]
		if absf(pos.y - origin.y) > max_vertical_diff:
			return false
	return true


func _dist_sq_mode(a: Vector3, b: Vector3) -> float:
	if xz_only:
		var dx := a.x - b.x
		var dz := a.z - b.z
		return dx * dx + dz * dz
	return a.distance_squared_to(b)


func _pos_to_cell(pos: Vector3) -> Vector3i:
	var cx := int(floor(pos.x / cell_size))
	var cy := 0 if xz_only else int(floor(pos.y / vertical_cell_size))
	var cz := int(floor(pos.z / cell_size))
	return Vector3i(cx, cy, cz)


func _add_to_bucket(cell: Vector3i, entry_id: String) -> void:
	if not _cells.has(cell):
		_cells[cell] = {}
	(_cells[cell] as Dictionary)[entry_id] = true


func _remove_from_bucket(cell: Vector3i, entry_id: String) -> void:
	if not _cells.has(cell):
		return
	var b: Dictionary = _cells[cell]
	b.erase(entry_id)
	if b.is_empty():
		_cells.erase(cell)


func _sort_hits(arr: Array[Dictionary]) -> void:
	arr.sort_custom(
		func(a: Dictionary, b: Dictionary) -> bool:
			var da := float(a["distance_sq"])
			var db := float(b["distance_sq"])
			if not is_equal_approx(da, db):
				return da < db
			return str(a["id"]) < str(b["id"])
	)
