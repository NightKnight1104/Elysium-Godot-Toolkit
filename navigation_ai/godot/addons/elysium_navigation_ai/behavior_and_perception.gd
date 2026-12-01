@tool
class_name ElysiumBehaviorAndPerception
extends RefCounted

var soft_behavior_budget_usec := 1500
var max_behavior_tasks_per_frame := 48
var perception_dedup_ttl_sec := 0.12

var spatial_index: ElysiumSpatialIndex3D = null

var _fsm_agents := {}
var _task_queue: Array[Dictionary] = []
var _perception_cache := {}
var _seq := 0
var _clock_sec := 0.0


func _init(p_spatial_index: ElysiumSpatialIndex3D = null) -> void:
	spatial_index = p_spatial_index


func register_fsm_agent(
	agent_id: String, initial_state: String = "idle", transition_callback: Callable = Callable()
) -> void:
	if agent_id.is_empty():
		return
	_fsm_agents[agent_id] = {
		"state": initial_state,
		"callback": transition_callback,
	}


func unregister_agent(agent_id: String) -> void:
	_fsm_agents.erase(agent_id)
	for i in range(_task_queue.size() - 1, -1, -1):
		if str((_task_queue[i] as Dictionary)["agent_id"]) == agent_id:
			_task_queue.remove_at(i)


func request_state_transition(agent_id: String, next_state: String) -> bool:
	if not _fsm_agents.has(agent_id) or next_state.is_empty():
		return false
	var rec: Dictionary = _fsm_agents[agent_id]
	var prev := str(rec["state"])
	if prev == next_state:
		return false
	rec["state"] = next_state
	var cb: Callable = rec["callback"]
	if cb.is_valid():
		cb.call(agent_id, prev, next_state)
	return true


func get_agent_state(agent_id: String) -> String:
	if not _fsm_agents.has(agent_id):
		return ""
	return str((_fsm_agents[agent_id] as Dictionary)["state"])


func enqueue_behavior_task(
	agent_id: String, task_id: String, priority: int, step_callable: Callable, max_queue: int = 1024
) -> bool:
	if agent_id.is_empty() or not step_callable.is_valid() or _task_queue.size() >= max_queue:
		return false
	_seq += 1
	(
		_task_queue
		. append(
			{
				"seq": _seq,
				"agent_id": agent_id,
				"task_id": task_id,
				"priority": priority,
				"callable": step_callable,
			}
		)
	)
	return true


func process_behavior_budget(delta: float) -> Dictionary:
	_clock_sec += maxf(delta, 0.0)
	var t0 := Time.get_ticks_usec()
	if _task_queue.is_empty():
		return {"executed": 0, "yielded": 0, "cpu_usec": 0}

	_task_queue.sort_custom(
		func(a: Dictionary, b: Dictionary) -> bool:
			if int(a["priority"]) != int(b["priority"]):
				return int(a["priority"]) > int(b["priority"])
			return int(a["seq"]) < int(b["seq"])
	)

	var executed := 0
	var yielded_tasks: Array[Dictionary] = []
	while not _task_queue.is_empty() and executed < maxi(max_behavior_tasks_per_frame, 1):
		if executed > 0 and (Time.get_ticks_usec() - t0) >= soft_behavior_budget_usec:
			break
		var task: Dictionary = _task_queue.pop_front()
		var cb: Callable = task["callable"]
		var res_v: Variant = cb.call(str(task["agent_id"]), str(task["task_id"]))
		executed += 1
		if str(res_v) == "yield":
			yielded_tasks.append(task)

	for yt in yielded_tasks:
		_task_queue.append(yt)

	return {
		"executed": executed,
		"yielded": yielded_tasks.size(),
		"cpu_usec": Time.get_ticks_usec() - t0,
	}


func query_perception_candidates(
	observer_id: String,
	origin: Vector3,
	radius: float,
	max_candidates: int = 8,
	filter_class: String = "",
	filter_group: String = "",
	space_state_physics_only: PhysicsDirectSpaceState3D = null,
	collision_mask: int = 1
) -> Array[Dictionary]:
	if spatial_index == null or not origin.is_finite() or radius <= 0.0:
		return []

	var cache_key := (
		"%s|%.1f,%.1f,%.1f|%.1f|%s|%s"
		% [observer_id, origin.x, origin.y, origin.z, radius, filter_class, filter_group]
	)
	if space_state_physics_only == null and _perception_cache.has(cache_key):
		var cached: Dictionary = _perception_cache[cache_key]
		if _clock_sec <= float(cached["expires_sec"]):
			return (cached["results"] as Array[Dictionary]).duplicate(true)

	# Stage 1: Cheap spatial pre-filter (does NOT prove visibility or nav reachability!)
	var raw_hits := spatial_index.query_radius(
		origin, radius, max_candidates, filter_class, filter_group, observer_id
	)
	var enriched: Array[Dictionary] = []
	for h in raw_hits:
		var target_pos: Vector3 = h["position"]
		var los_state := "untested"
		# Stage 2: Optional raycast ONLY when caller supplies PhysicsDirectSpaceState3D in physics step
		if space_state_physics_only != null:
			var ray := PhysicsRayQueryParameters3D.create(
				origin + Vector3(0.0, 1.0, 0.0), target_pos + Vector3(0.0, 1.0, 0.0), collision_mask
			)
			var hit_dict := space_state_physics_only.intersect_ray(ray)
			los_state = "clear" if hit_dict.is_empty() else "occluded"
		(
			enriched
			. append(
				{
					"id": str(h["id"]),
					"position": target_pos,
					"distance_sq": float(h["distance_sq"]),
					"spatially_in_range": true,
					"line_of_sight": los_state,
				}
			)
		)

	if space_state_physics_only == null:
		if _perception_cache.size() >= 256:
			_perception_cache.clear()
		_perception_cache[cache_key] = {
			"expires_sec": _clock_sec + perception_dedup_ttl_sec,
			"results": enriched.duplicate(true),
		}
	return enriched


func clear_all() -> void:
	_fsm_agents.clear()
	_task_queue.clear()
	_perception_cache.clear()
