@tool
class_name ElysiumNavigationAgentRegistry
extends RefCounted

signal agent_registered(agent_id: String)
signal agent_unregistered(agent_id: String)

const CLASS_COMPANION := "companion"
const CLASS_ACTIVE_COMBAT := "active_combat"
const CLASS_PLAYER_ENGAGED := "player_engaged"
const CLASS_NEARBY_NEUTRAL := "nearby_neutral"
const CLASS_DISTANT_NPC := "distant_npc"
const CLASS_BACKGROUND := "background"

const DEFAULT_CLASS_PRIORITIES := {
	CLASS_COMPANION: 100,
	CLASS_ACTIVE_COMBAT: 85,
	CLASS_PLAYER_ENGAGED: 70,
	CLASS_NEARBY_NEUTRAL: 50,
	CLASS_DISTANT_NPC: 25,
	CLASS_BACKGROUND: 10,
}

var max_registered_agents := 20000
var diagnostics: ElysiumNavigationDiagnostics = null

var _profiles := {}
var _agents := {}
var _groups := {}


func _init(p_diagnostics: ElysiumNavigationDiagnostics = null) -> void:
	diagnostics = p_diagnostics
	register_profile("standard_humanoid", 0.5, 4.5, 1, 0.5, 0.35, 1.0)
	register_profile("heavy_construct", 1.1, 2.8, 1, 0.8, 0.5, 1.5)
	register_profile("fast_scout", 0.35, 7.0, 1, 0.4, 0.2, 0.75)


func register_profile(
	profile_id: String,
	radius: float = 0.5,
	max_speed: float = 4.5,
	navigation_layers: int = 1,
	avoidance_priority: float = 0.5,
	min_repath_interval_sec: float = 0.35,
	target_move_threshold: float = 1.0
) -> bool:
	if profile_id.is_empty() or radius <= 0.0 or max_speed <= 0.0:
		return false
	if is_nan(radius) or is_inf(radius) or is_nan(max_speed) or is_inf(max_speed):
		return false
	_profiles[profile_id] = {
		"profile_id": profile_id,
		"radius": radius,
		"max_speed": max_speed,
		"navigation_layers": maxi(navigation_layers, 1),
		"avoidance_priority": clampf(avoidance_priority, 0.0, 1.0),
		"min_repath_interval_sec": maxf(min_repath_interval_sec, 0.0),
		"target_move_threshold": maxf(target_move_threshold, 0.05),
	}
	return true


func get_profile(profile_id: String) -> Dictionary:
	if _profiles.has(profile_id):
		return (_profiles[profile_id] as Dictionary).duplicate(true)
	return (_profiles["standard_humanoid"] as Dictionary).duplicate(true)


func register_agent(
	agent_id: String,
	map_id: String,
	initial_position: Vector3 = Vector3.ZERO,
	profile_id: String = "standard_humanoid",
	agent_class: String = CLASS_NEARBY_NEUTRAL,
	owner_node: Object = null,
	groups: Array[String] = []
) -> bool:
	if agent_id.is_empty() or map_id.is_empty() or _agents.has(agent_id):
		return false
	if _agents.size() >= maxi(max_registered_agents, 1):
		return false
	if not initial_position.is_finite():
		return false

	var prof := get_profile(profile_id)
	var base_prio := int(DEFAULT_CLASS_PRIORITIES.get(agent_class, 50))
	var has_owner := owner_node != null and is_instance_valid(owner_node)
	var wref: WeakRef = weakref(owner_node) if has_owner else null

	_agents[agent_id] = {
		"agent_id": agent_id,
		"map_id": map_id,
		"profile_id": str(prof["profile_id"]),
		"agent_class": agent_class,
		"priority": base_prio,
		"active": true,
		"position": initial_position,
		"velocity": Vector3.ZERO,
		"radius": float(prof["radius"]),
		"max_speed": float(prof["max_speed"]),
		"navigation_layers": int(prof["navigation_layers"]),
		"avoidance_priority": float(prof["avoidance_priority"]),
		"has_owner": has_owner,
		"owner_wref": wref,
		"groups": [],
		"current_path": PackedVector3Array(),
		"last_path_goal": Vector3.INF,
		"last_path_time_sec": -999.0,
		"last_path_map_gen": -1,
	}
	for g in groups:
		add_agent_to_group(agent_id, g)
	agent_registered.emit(agent_id)
	return true


func unregister_agent(agent_id: String) -> bool:
	if not _agents.has(agent_id):
		return false
	var rec: Dictionary = _agents[agent_id]
	var gs: Array = (rec["groups"] as Array).duplicate()
	for g_v in gs:
		remove_agent_from_group(agent_id, str(g_v))
	_agents.erase(agent_id)
	agent_unregistered.emit(agent_id)
	return true


func set_agent_active(agent_id: String, active: bool) -> bool:
	if not _agents.has(agent_id):
		return false
	(_agents[agent_id] as Dictionary)["active"] = active
	return true


func set_agent_map(agent_id: String, new_map_id: String) -> bool:
	if not _agents.has(agent_id) or new_map_id.is_empty():
		return false
	var rec: Dictionary = _agents[agent_id]
	rec["map_id"] = new_map_id
	rec["current_path"] = PackedVector3Array()
	rec["last_path_map_gen"] = -1
	return true


func set_agent_priority(agent_id: String, priority: int) -> bool:
	if not _agents.has(agent_id):
		return false
	(_agents[agent_id] as Dictionary)["priority"] = clampi(priority, 1, 1000)
	return true


func update_agent_kinematics(
	agent_id: String, new_position: Vector3, new_velocity: Vector3 = Vector3.ZERO
) -> bool:
	if not _agents.has(agent_id) or not new_position.is_finite() or not new_velocity.is_finite():
		return false
	var rec: Dictionary = _agents[agent_id]
	rec["position"] = new_position
	rec["velocity"] = new_velocity
	return true


func record_assigned_path(
	agent_id: String, path: PackedVector3Array, goal: Vector3, now_sec: float, map_gen: int
) -> void:
	if not _agents.has(agent_id):
		return
	var rec: Dictionary = _agents[agent_id]
	rec["current_path"] = path
	rec["last_path_goal"] = goal
	rec["last_path_time_sec"] = now_sec
	rec["last_path_map_gen"] = map_gen


func add_agent_to_group(agent_id: String, group_name: String) -> bool:
	if not _agents.has(agent_id) or group_name.is_empty():
		return false
	var rec: Dictionary = _agents[agent_id]
	var g_arr: Array = rec["groups"]
	if not g_arr.has(group_name):
		g_arr.append(group_name)
	if not _groups.has(group_name):
		_groups[group_name] = {}
	(_groups[group_name] as Dictionary)[agent_id] = true
	return true


func remove_agent_from_group(agent_id: String, group_name: String) -> void:
	if _agents.has(agent_id):
		((_agents[agent_id] as Dictionary)["groups"] as Array).erase(group_name)
	if _groups.has(group_name):
		var gd: Dictionary = _groups[group_name]
		gd.erase(agent_id)
		if gd.is_empty():
			_groups.erase(group_name)


func get_group_agent_ids(group_name: String) -> Array[String]:
	var out: Array[String] = []
	if not _groups.has(group_name):
		return out
	var gd: Dictionary = _groups[group_name]
	for k in gd.keys():
		out.append(str(k))
	out.sort()
	return out


func prune_invalid_owners() -> Array[String]:
	var pruned: Array[String] = []
	for aid_v in _agents.keys():
		var rec: Dictionary = _agents[aid_v]
		if bool(rec["has_owner"]):
			var wref: WeakRef = rec["owner_wref"]
			var obj: Variant = wref.get_ref() if wref != null else null
			if obj == null or not is_instance_valid(obj):
				pruned.append(str(aid_v))
	for aid in pruned:
		unregister_agent(aid)
	return pruned


func has_agent(agent_id: String) -> bool:
	return _agents.has(agent_id)


func is_agent_active(agent_id: String) -> bool:
	if not _agents.has(agent_id):
		return false
	var rec: Dictionary = _agents[agent_id]
	if bool(rec["has_owner"]):
		var wref: WeakRef = rec["owner_wref"]
		var obj: Variant = wref.get_ref() if wref != null else null
		if obj == null or not is_instance_valid(obj):
			return false
	return bool(rec["active"])


func get_agent_record(agent_id: String) -> Dictionary:
	if not _agents.has(agent_id):
		return {}
	return _agents[agent_id] as Dictionary


func get_all_agent_ids() -> Array[String]:
	var out: Array[String] = []
	for k in _agents.keys():
		out.append(str(k))
	out.sort()
	return out


func get_counts() -> Dictionary:
	var active_c := 0
	for k in _agents.keys():
		if is_agent_active(str(k)):
			active_c += 1
	return {
		"registered_agents": _agents.size(),
		"active_agents": active_c,
		"group_count": _groups.size(),
		"profile_count": _profiles.size(),
	}


func to_savegame_identities_snapshot() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for aid in get_all_agent_ids():
		var rec: Dictionary = _agents[aid]
		var pos: Vector3 = rec["position"]
		(
			out
			. append(
				{
					"object_id": aid,
					"map_id": str(rec["map_id"]),
					"profile_id": str(rec["profile_id"]),
					"agent_class": str(rec["agent_class"]),
					"active": bool(rec["active"]),
					"position": [pos.x, pos.y, pos.z],
				}
			)
		)
	return out


func clear_all() -> void:
	var ids := get_all_agent_ids()
	for aid in ids:
		unregister_agent(aid)
	_agents.clear()
	_groups.clear()
