@tool
class_name ElysiumLODController
extends RefCounted

enum Representation {
	MESH_LOD = 0,
	IMPOSTOR = 1,
	CULLED = 2,
}

var lod_distances := PackedFloat32Array([45.0, 95.0, 160.0])
var hysteresis_distance := 4.0
var cull_distance := 240.0
var use_screen_size_selection := false
var screen_ratio_thresholds := PackedFloat32Array([0.18, 0.08, 0.03])
var camera_fov_degrees := 75.0
var enable_impostor_band := false
var impostor_start_distance := 175.0

var _groups := {}
var _switch_count := 0


func configure_bands(
	distances: PackedFloat32Array, new_hysteresis: float = 4.0, new_cull_distance: float = 240.0
) -> bool:
	if distances.is_empty() or new_hysteresis < 0.0 or new_cull_distance <= 0.0:
		return false
	var prev := 0.0
	for d in distances:
		if is_nan(d) or is_inf(d) or d <= prev or d > new_cull_distance:
			return false
		prev = d
	lod_distances = distances.duplicate()
	hysteresis_distance = new_hysteresis
	cull_distance = new_cull_distance
	return true


func register_lod_group(
	group_id: String,
	world_pos: Vector3,
	lod_nodes: Array[Node3D],
	impostor_node: Node3D = null,
	world_height: float = 4.0
) -> void:
	if group_id.is_empty():
		return
	var safe_nodes := []
	for nd in lod_nodes:
		safe_nodes.append(nd)
	_groups[group_id] = {
		"group_id": group_id,
		"world_pos": world_pos,
		"lod_nodes": safe_nodes,
		"impostor_node": impostor_node,
		"world_height": maxf(world_height, 0.1),
		"current_level": 0,
		"representation": Representation.MESH_LOD,
	}
	_apply_visibility(_groups[group_id])


func unregister_lod_group(group_id: String) -> void:
	_groups.erase(group_id)


func unregister_prefix(prefix: String) -> void:
	var to_remove: Array[String] = []
	for k in _groups.keys():
		if str(k).begins_with(prefix):
			to_remove.append(str(k))
	for k in to_remove:
		_groups.erase(k)


func clear_all_groups() -> void:
	_groups.clear()


func evaluate_level_for_distance(
	dist: float, prev_level: int, prev_rep: int, world_height: float = 4.0
) -> Dictionary:
	var c_in := cull_distance - hysteresis_distance
	var c_out := cull_distance + hysteresis_distance
	if prev_rep == Representation.CULLED:
		if dist >= c_in:
			return {"level": -1, "representation": Representation.CULLED}
	elif dist > c_out:
		return {"level": -1, "representation": Representation.CULLED}

	if enable_impostor_band:
		var imp_in := impostor_start_distance - hysteresis_distance
		var imp_out := impostor_start_distance + hysteresis_distance
		if prev_rep == Representation.IMPOSTOR:
			if dist >= imp_in:
				return {"level": lod_distances.size(), "representation": Representation.IMPOSTOR}
		elif dist > imp_out:
			return {"level": lod_distances.size(), "representation": Representation.IMPOSTOR}

	if use_screen_size_selection and not screen_ratio_thresholds.is_empty():
		var safe_d := maxf(dist, 0.05)
		var half_fov_rad := deg_to_rad(clampf(camera_fov_degrees, 10.0, 150.0) * 0.5)
		var proj_ratio := world_height / (2.0 * safe_d * tan(half_fov_rad))
		var s_lvl := 0
		for i in range(screen_ratio_thresholds.size()):
			if proj_ratio < screen_ratio_thresholds[i]:
				s_lvl = i + 1
		return {"level": s_lvl, "representation": Representation.MESH_LOD}

	var band_cnt := lod_distances.size()
	var cur := clampi(prev_level, 0, band_cnt)
	# Coarsen if distance exceeds upper hysteresis boundary
	while cur < band_cnt and dist > (lod_distances[cur] + hysteresis_distance):
		cur += 1
	# Refine if distance drops below lower hysteresis boundary
	while cur > 0 and dist < (lod_distances[cur - 1] - hysteresis_distance):
		cur -= 1
	return {"level": cur, "representation": Representation.MESH_LOD}


func update_all_groups(observer_positions: Array[Vector3]) -> Dictionary:
	if observer_positions.is_empty():
		return get_distribution()

	for k in _groups.keys():
		var grp: Dictionary = _groups[k]
		var gpos: Vector3 = grp["world_pos"]
		var min_d := INF
		for opos in observer_positions:
			min_d = minf(min_d, gpos.distance_to(opos))

		var prev_lvl := int(grp["current_level"])
		var prev_rep := int(grp["representation"])
		var next_eval := evaluate_level_for_distance(
			min_d, prev_lvl, prev_rep, float(grp["world_height"])
		)
		var next_lvl := int(next_eval["level"])
		var next_rep := int(next_eval["representation"])
		var nodes: Array = grp["lod_nodes"]
		if next_rep == Representation.MESH_LOD and not nodes.is_empty():
			next_lvl = clampi(next_lvl, 0, nodes.size() - 1)
		if next_lvl != prev_lvl or next_rep != prev_rep:
			grp["current_level"] = next_lvl
			grp["representation"] = next_rep
			_switch_count += 1
			_apply_visibility(grp)

	return get_distribution()


func get_distribution() -> Dictionary:
	var dist_map := {
		"lod0": 0,
		"lod1": 0,
		"lod2": 0,
		"lod3_plus": 0,
		"impostor": 0,
		"culled": 0,
		"total_groups": _groups.size(),
		"switch_count": _switch_count,
	}
	for k in _groups.keys():
		var grp: Dictionary = _groups[k]
		var rep := int(grp["representation"])
		var lvl := int(grp["current_level"])
		if rep == Representation.CULLED:
			dist_map["culled"] = int(dist_map["culled"]) + 1
		elif rep == Representation.IMPOSTOR:
			dist_map["impostor"] = int(dist_map["impostor"]) + 1
		elif lvl == 0:
			dist_map["lod0"] = int(dist_map["lod0"]) + 1
		elif lvl == 1:
			dist_map["lod1"] = int(dist_map["lod1"]) + 1
		elif lvl == 2:
			dist_map["lod2"] = int(dist_map["lod2"]) + 1
		else:
			dist_map["lod3_plus"] = int(dist_map["lod3_plus"]) + 1
	return dist_map


func _apply_visibility(grp: Dictionary) -> void:
	var rep := int(grp["representation"])
	var lvl := int(grp["current_level"])
	var nodes: Array = grp["lod_nodes"]
	for i in range(nodes.size()):
		if is_instance_valid(nodes[i]) and nodes[i] is Node3D:
			(nodes[i] as Node3D).visible = (rep == Representation.MESH_LOD and i == lvl)
	var imp: Variant = grp["impostor_node"]
	if is_instance_valid(imp) and imp is Node3D:
		(imp as Node3D).visible = (rep == Representation.IMPOSTOR)
