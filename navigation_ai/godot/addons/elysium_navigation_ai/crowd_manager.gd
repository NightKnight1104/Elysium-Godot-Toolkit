@tool
class_name ElysiumCrowdManager
extends RefCounted

const GOLDEN_ANGLE := 2.39996323

var default_slot_spacing := 1.4
var local_separation_radius := 2.2
var max_local_neighbors := 6
var congestion_neighbor_threshold := 5

var spatial_index: ElysiumSpatialIndex3D = null

var _groups := {}


func _init(p_spatial_index: ElysiumSpatialIndex3D = null) -> void:
	spatial_index = p_spatial_index


func create_crowd_group(
	group_id: String, member_spacing: float = 1.4, priority_weight: float = 1.0
) -> bool:
	if group_id.is_empty() or _groups.has(group_id) or member_spacing <= 0.1:
		return false
	_groups[group_id] = {
		"group_id": group_id,
		"spacing": member_spacing,
		"priority_weight": maxf(priority_weight, 0.1),
		"members": [],
		"shared_goal": Vector3.ZERO,
		"assigned_goals": {},
	}
	return true


func set_group_members(group_id: String, agent_ids: Array[String]) -> bool:
	if not _groups.has(group_id):
		return false
	var rec: Dictionary = _groups[group_id]
	var clean: Array[String] = []
	for aid in agent_ids:
		if not aid.is_empty() and not clean.has(aid):
			clean.append(aid)
	rec["members"] = clean
	return true


func remove_member_from_all_groups(agent_id: String) -> void:
	for gk in _groups.keys():
		var rec: Dictionary = _groups[gk]
		(rec["members"] as Array).erase(agent_id)
		(rec["assigned_goals"] as Dictionary).erase(agent_id)


func distribute_group_goal(
	group_id: String, center_goal: Vector3, map_rid: RID = RID(), map_ready: bool = false
) -> Dictionary:
	if not _groups.has(group_id) or not center_goal.is_finite():
		return {}
	var rec: Dictionary = _groups[group_id]
	rec["shared_goal"] = center_goal
	var members: Array = rec["members"]
	var spacing := float(rec["spacing"])
	var assigned := {}

	for i in range(members.size()):
		var aid := str(members[i])
		var slot_pos := center_goal
		if i > 0:
			var r := spacing * sqrt(float(i))
			var theta := float(i) * GOLDEN_ANGLE
			slot_pos = center_goal + Vector3(cos(theta) * r, 0.0, sin(theta) * r)
		if map_ready and map_rid.is_valid():
			slot_pos = NavigationServer3D.map_get_closest_point(map_rid, slot_pos)
		assigned[aid] = slot_pos

	rec["assigned_goals"] = assigned
	return assigned.duplicate()


func compute_local_separation(
	agent_id: String, position: Vector3, agent_priority: int = 50
) -> Dictionary:
	if spatial_index == null or not position.is_finite():
		return {"steering": Vector3.ZERO, "congested": false, "neighbor_count": 0}

	var neighbors := spatial_index.query_radius(
		position, local_separation_radius, max_local_neighbors, "", "", agent_id, 1.5
	)
	var push := Vector3.ZERO
	for item in neighbors:
		var npos: Vector3 = item["position"]
		var diff := position - npos
		diff.y = 0.0
		var d_len := diff.length()
		if d_len > 0.001 and d_len < local_separation_radius:
			var weight := (local_separation_radius - d_len) / local_separation_radius
			push += (diff / d_len) * weight

	var scale := 0.5 if agent_priority >= 80 else 1.0
	if push.length_squared() > 1.0:
		push = push.normalized()
	return {
		"steering": push * scale,
		"congested": neighbors.size() >= congestion_neighbor_threshold,
		"neighbor_count": neighbors.size(),
	}


func remove_group(group_id: String) -> bool:
	return _groups.erase(group_id)


func get_group_count() -> int:
	return _groups.size()


func clear_all() -> void:
	_groups.clear()
