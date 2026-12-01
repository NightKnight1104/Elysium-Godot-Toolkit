@tool
class_name ElysiumNavigationWorldManager
extends RefCounted

var readiness := ElysiumNavigationReadinessController.new()
var diagnostics: ElysiumNavigationDiagnostics = null

var _maps := {}
var _regions := {}
var _links := {}


func _init(
	p_readiness: ElysiumNavigationReadinessController = null,
	p_diagnostics: ElysiumNavigationDiagnostics = null
) -> void:
	if p_readiness != null:
		readiness = p_readiness
	diagnostics = p_diagnostics
	readiness.diagnostics = diagnostics


func create_managed_map(
	map_id: String,
	cell_size: float = 0.25,
	cell_height: float = 0.25,
	up_vector: Vector3 = Vector3.UP,
	active: bool = true
) -> RID:
	if map_id.is_empty() or _maps.has(map_id) or cell_size <= 0.0 or cell_height <= 0.0:
		return RID()
	var rid := NavigationServer3D.map_create()
	NavigationServer3D.map_set_up(rid, up_vector.normalized())
	NavigationServer3D.map_set_cell_size(rid, cell_size)
	NavigationServer3D.map_set_cell_height(rid, cell_height)
	NavigationServer3D.map_set_active(rid, active)
	_maps[map_id] = {
		"map_id": map_id,
		"rid": rid,
		"owned": true,
		"active": active,
		"cell_size": cell_size,
		"cell_height": cell_height,
	}
	readiness.track_map(map_id, rid, active)
	return rid


func register_external_map(map_id: String, map_rid: RID, active: bool = true) -> bool:
	if map_id.is_empty() or _maps.has(map_id) or not map_rid.is_valid():
		return false
	_maps[map_id] = {
		"map_id": map_id,
		"rid": map_rid,
		"owned": false,
		"active": active,
		"cell_size": NavigationServer3D.map_get_cell_size(map_rid),
		"cell_height": NavigationServer3D.map_get_cell_height(map_rid),
	}
	return readiness.track_map(map_id, map_rid, active)


func set_map_active(map_id: String, active: bool) -> bool:
	if not _maps.has(map_id):
		return false
	var rec: Dictionary = _maps[map_id]
	var rid: RID = rec["rid"]
	if not _is_known_map_rid_alive(rid):
		readiness.mark_map_released(map_id)
		return false
	rec["active"] = active
	NavigationServer3D.map_set_active(rid, active)
	readiness.set_map_enabled_flag(map_id, active)
	return true


func create_and_register_region(
	region_id: String,
	map_id: String,
	nav_mesh: NavigationMesh,
	transform: Transform3D = Transform3D.IDENTITY,
	navigation_layers: int = 1,
	enabled: bool = true
) -> RID:
	if region_id.is_empty() or _regions.has(region_id) or not _maps.has(map_id) or nav_mesh == null:
		return RID()
	var map_rid: RID = (_maps[map_id] as Dictionary)["rid"]
	if not _is_known_map_rid_alive(map_rid):
		return RID()
	var reg_rid := NavigationServer3D.region_create()
	NavigationServer3D.region_set_enabled(reg_rid, enabled)
	NavigationServer3D.region_set_navigation_layers(reg_rid, maxi(navigation_layers, 1))
	NavigationServer3D.region_set_transform(reg_rid, transform)
	NavigationServer3D.region_set_navigation_mesh(reg_rid, nav_mesh)
	NavigationServer3D.region_set_map(reg_rid, map_rid)
	_regions[region_id] = {
		"region_id": region_id,
		"map_id": map_id,
		"rid": reg_rid,
		"owned": true,
		"enabled": enabled,
		"navigation_layers": maxi(navigation_layers, 1),
		"transform": transform,
	}
	readiness.notify_topology_mutated(map_id, _count_enabled_regions(map_id), true)
	return reg_rid


func set_region_enabled(region_id: String, enabled: bool) -> bool:
	if not _regions.has(region_id):
		return false
	var rec: Dictionary = _regions[region_id]
	var rid: RID = rec["rid"]
	if not rid.is_valid():
		return false
	rec["enabled"] = enabled
	NavigationServer3D.region_set_enabled(rid, enabled)
	var map_id := str(rec["map_id"])
	readiness.notify_topology_mutated(map_id, _count_enabled_regions(map_id), true)
	return true


func update_region_mesh(
	region_id: String, nav_mesh: NavigationMesh, transform: Transform3D = Transform3D.IDENTITY
) -> bool:
	if not _regions.has(region_id) or nav_mesh == null:
		return false
	var rec: Dictionary = _regions[region_id]
	var rid: RID = rec["rid"]
	if not rid.is_valid():
		return false
	rec["transform"] = transform
	NavigationServer3D.region_set_transform(rid, transform)
	NavigationServer3D.region_set_navigation_mesh(rid, nav_mesh)
	var map_id := str(rec["map_id"])
	readiness.notify_topology_mutated(map_id, _count_enabled_regions(map_id), true)
	return true


func unregister_region(region_id: String, free_owned_rid: bool = true) -> bool:
	if not _regions.has(region_id):
		return false
	var rec: Dictionary = _regions[region_id]
	_regions.erase(region_id)
	var rid: RID = rec["rid"]
	if rid.is_valid():
		NavigationServer3D.region_set_map(rid, RID())
		if free_owned_rid and bool(rec["owned"]):
			NavigationServer3D.free_rid(rid)
	var map_id := str(rec["map_id"])
	if _maps.has(map_id):
		readiness.notify_topology_mutated(map_id, _count_enabled_regions(map_id), true)
	return true


func create_and_register_link(
	link_id: String,
	map_id: String,
	start_pos: Vector3,
	end_pos: Vector3,
	bidirectional: bool = true,
	navigation_layers: int = 1
) -> RID:
	if link_id.is_empty() or _links.has(link_id) or not _maps.has(map_id):
		return RID()
	if not start_pos.is_finite() or not end_pos.is_finite():
		return RID()
	var map_rid: RID = (_maps[map_id] as Dictionary)["rid"]
	if not _is_known_map_rid_alive(map_rid):
		return RID()
	var link_rid := NavigationServer3D.link_create()
	NavigationServer3D.link_set_enabled(link_rid, true)
	NavigationServer3D.link_set_bidirectional(link_rid, bidirectional)
	NavigationServer3D.link_set_navigation_layers(link_rid, maxi(navigation_layers, 1))
	NavigationServer3D.link_set_start_position(link_rid, start_pos)
	NavigationServer3D.link_set_end_position(link_rid, end_pos)
	NavigationServer3D.link_set_map(link_rid, map_rid)
	_links[link_id] = {
		"link_id": link_id,
		"map_id": map_id,
		"rid": link_rid,
		"owned": true,
		"enabled": true,
	}
	readiness.notify_topology_mutated(map_id, _count_enabled_regions(map_id), true)
	return link_rid


func unregister_link(link_id: String) -> bool:
	if not _links.has(link_id):
		return false
	var rec: Dictionary = _links[link_id]
	_links.erase(link_id)
	var rid: RID = rec["rid"]
	if rid.is_valid():
		NavigationServer3D.link_set_map(rid, RID())
		if bool(rec["owned"]):
			NavigationServer3D.free_rid(rid)
	var map_id := str(rec["map_id"])
	if _maps.has(map_id):
		readiness.notify_topology_mutated(map_id, _count_enabled_regions(map_id), true)
	return true


func force_synchronize_map(map_id: String) -> bool:
	if not _maps.has(map_id):
		return false
	var rec: Dictionary = _maps[map_id]
	var rid: RID = rec["rid"]
	if not _is_known_map_rid_alive(rid) or not bool(rec["active"]):
		return false
	NavigationServer3D.map_force_update(rid)
	if NavigationServer3D.map_get_iteration_id(rid) < 2 and _count_enabled_regions(map_id) > 0:
		NavigationServer3D.map_force_update(rid)
	return readiness.mark_force_synchronized(map_id)


func release_map(map_id: String) -> bool:
	if not _maps.has(map_id):
		return false
	var reg_ids: Array[String] = []
	for rk in _regions.keys():
		if str((_regions[rk] as Dictionary)["map_id"]) == map_id:
			reg_ids.append(str(rk))
	for rk_s in reg_ids:
		unregister_region(rk_s, true)

	var link_ids: Array[String] = []
	for lk in _links.keys():
		if str((_links[lk] as Dictionary)["map_id"]) == map_id:
			link_ids.append(str(lk))
	for lk_s in link_ids:
		unregister_link(lk_s)

	var rec: Dictionary = _maps[map_id]
	_maps.erase(map_id)
	readiness.mark_map_released(map_id)
	var rid: RID = rec["rid"]
	if bool(rec["owned"]) and _is_known_map_rid_alive(rid):
		NavigationServer3D.free_rid(rid)
	return true


func get_map_rid(map_id: String) -> RID:
	if not _maps.has(map_id):
		return RID()
	var rid: RID = (_maps[map_id] as Dictionary)["rid"]
	if not _is_known_map_rid_alive(rid):
		readiness.mark_map_released(map_id)
		if diagnostics != null:
			diagnostics.record_event(
				"error",
				ElysiumNavigationDiagnostics.CODE_INVALID_AGENT_OR_RID,
				"Detected externally freed NavigationServer3D map RID for '%s'." % map_id,
				"",
				map_id
			)
		return RID()
	return rid


func step(delta: float) -> void:
	readiness.poll_synchronization(delta)


func get_world_summary() -> Dictionary:
	return {
		"map_count": _maps.size(),
		"region_count": _regions.size(),
		"link_count": _links.size(),
		"readiness": readiness.get_readiness_snapshot(),
	}


func shutdown_all() -> void:
	var map_ids := _maps.keys()
	for mid_v in map_ids:
		release_map(str(mid_v))
	_regions.clear()
	_links.clear()


static func create_rectangular_navmesh(
	half_extents_xz: Vector2, y_height: float = 0.0, cell_size: float = 0.25
) -> NavigationMesh:
	var nm := NavigationMesh.new()
	nm.cell_size = maxf(cell_size, 0.05)
	nm.cell_height = maxf(cell_size, 0.05)
	var hx := maxf(half_extents_xz.x, 0.5)
	var hz := maxf(half_extents_xz.y, 0.5)
	(
		nm
		. set_vertices(
			PackedVector3Array(
				[
					Vector3(-hx, y_height, -hz),
					Vector3(-hx, y_height, hz),
					Vector3(hx, y_height, hz),
					Vector3(hx, y_height, -hz),
				]
			)
		)
	)
	nm.add_polygon(PackedInt32Array([3, 2, 0]))
	nm.add_polygon(PackedInt32Array([2, 1, 0]))
	return nm


func _count_enabled_regions(map_id: String) -> int:
	var cnt := 0
	for rk in _regions.keys():
		var r: Dictionary = _regions[rk]
		if str(r["map_id"]) == map_id and bool(r["enabled"]) and (r["rid"] as RID).is_valid():
			cnt += 1
	return cnt


func _is_known_map_rid_alive(map_rid: RID) -> bool:
	if not map_rid.is_valid():
		return false
	return NavigationServer3D.get_maps().has(map_rid)
