@tool
class_name ElysiumAvoidanceController
extends RefCounted

var max_lod_for_avoidance := ElysiumAILodController.LOD_1_REDUCED
var lod0_max_neighbors := 10
var lod1_max_neighbors := 4
var default_neighbor_distance := 6.0

var _rvo_agents := {}


func register_avoidance_agent(
	agent_id: String,
	map_rid: RID,
	position: Vector3,
	radius: float = 0.5,
	priority: float = 0.5,
	avoidance_layers: int = 1,
	avoidance_mask: int = 1,
	safe_velocity_callback: Callable = Callable()
) -> RID:
	if agent_id.is_empty() or _rvo_agents.has(agent_id) or not map_rid.is_valid():
		return RID()
	if not position.is_finite() or radius <= 0.0:
		return RID()

	var rid := NavigationServer3D.agent_create()
	NavigationServer3D.agent_set_map(rid, map_rid)
	NavigationServer3D.agent_set_position(rid, position)
	NavigationServer3D.agent_set_radius(rid, radius)
	NavigationServer3D.agent_set_neighbor_distance(rid, default_neighbor_distance)
	NavigationServer3D.agent_set_max_neighbors(rid, lod0_max_neighbors)
	NavigationServer3D.agent_set_avoidance_layers(rid, maxi(avoidance_layers, 1))
	NavigationServer3D.agent_set_avoidance_mask(rid, maxi(avoidance_mask, 1))
	NavigationServer3D.agent_set_avoidance_priority(rid, clampf(priority, 0.0, 1.0))
	NavigationServer3D.agent_set_avoidance_enabled(rid, true)
	if safe_velocity_callback.is_valid():
		NavigationServer3D.agent_set_avoidance_callback(rid, safe_velocity_callback)

	_rvo_agents[agent_id] = {
		"rid": rid,
		"enabled": true,
		"lod": 0,
		"last_safe_velocity": Vector3.ZERO,
	}
	return rid


func update_agent_avoidance(
	agent_id: String, position: Vector3, desired_velocity: Vector3, ai_lod: int
) -> bool:
	if not _rvo_agents.has(agent_id):
		return false
	if not position.is_finite() or not desired_velocity.is_finite():
		return false
	var rec: Dictionary = _rvo_agents[agent_id]
	var rid: RID = rec["rid"]
	if not rid.is_valid():
		return false

	var should_enable := ai_lod <= max_lod_for_avoidance
	if bool(rec["enabled"]) != should_enable:
		rec["enabled"] = should_enable
		NavigationServer3D.agent_set_avoidance_enabled(rid, should_enable)

	if should_enable:
		var max_n := lod0_max_neighbors if ai_lod == 0 else lod1_max_neighbors
		NavigationServer3D.agent_set_max_neighbors(rid, max_n)
		NavigationServer3D.agent_set_position(rid, position)
		NavigationServer3D.agent_set_velocity(rid, desired_velocity)
	rec["lod"] = ai_lod
	rec["last_safe_velocity"] = desired_velocity
	return true


func switch_agent_map(agent_id: String, new_map_rid: RID) -> bool:
	if not _rvo_agents.has(agent_id) or not new_map_rid.is_valid():
		return false
	var rid: RID = (_rvo_agents[agent_id] as Dictionary)["rid"]
	if not rid.is_valid():
		return false
	NavigationServer3D.agent_set_map(rid, new_map_rid)
	return true


func release_agent(agent_id: String) -> bool:
	if not _rvo_agents.has(agent_id):
		return false
	var rec: Dictionary = _rvo_agents[agent_id]
	_rvo_agents.erase(agent_id)
	var rid: RID = rec["rid"]
	if rid.is_valid():
		NavigationServer3D.agent_set_avoidance_enabled(rid, false)
		NavigationServer3D.agent_set_map(rid, RID())
		NavigationServer3D.free_rid(rid)
	return true


func get_active_avoidance_count() -> int:
	var c := 0
	for k in _rvo_agents.keys():
		if bool((_rvo_agents[k] as Dictionary)["enabled"]):
			c += 1
	return c


func get_registered_count() -> int:
	return _rvo_agents.size()


func shutdown_all() -> void:
	var ids := _rvo_agents.keys()
	for k_v in ids:
		release_agent(str(k_v))
	_rvo_agents.clear()
