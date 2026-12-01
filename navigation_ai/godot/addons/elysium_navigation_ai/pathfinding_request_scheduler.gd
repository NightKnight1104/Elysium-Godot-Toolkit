@tool
class_name ElysiumPathfindingScheduler
extends RefCounted

signal path_ready(agent_id: String, path: PackedVector3Array, from_cache: bool)
signal path_failed(agent_id: String, reason_code: String)

var max_queue_size := 2048
var max_requests_per_frame := 16
var soft_cpu_budget_usec := 1500
var request_timeout_sec := 3.0
var max_retries := 2
var aging_priority_per_sec := 25.0
var optimize_paths := true

var world_manager: ElysiumNavigationWorldManager = null
var agent_registry: ElysiumNavigationAgentRegistry = null
var path_cache: ElysiumPathCache = null
var diagnostics: ElysiumNavigationDiagnostics = null

var _queue: Array[Dictionary] = []
var _pending_by_agent := {}
var _seq_counter := 0
var _clock_sec := 0.0


func _init(
	p_world: ElysiumNavigationWorldManager = null,
	p_registry: ElysiumNavigationAgentRegistry = null,
	p_cache: ElysiumPathCache = null,
	p_diagnostics: ElysiumNavigationDiagnostics = null
) -> void:
	world_manager = p_world
	agent_registry = p_registry
	path_cache = p_cache
	diagnostics = p_diagnostics
	if agent_registry != null:
		agent_registry.agent_unregistered.connect(cancel_agent_requests)


func should_refresh_path(
	agent_id: String, desired_goal: Vector3, force_blocked: bool = false
) -> bool:
	if (
		agent_registry == null
		or not agent_registry.is_agent_active(agent_id)
		or not desired_goal.is_finite()
	):
		return false
	if force_blocked:
		return true

	var rec := agent_registry.get_agent_record(agent_id)
	var cur_path: PackedVector3Array = rec["current_path"]
	var map_id := str(rec["map_id"])
	var gen_stale := (
		world_manager != null
		and world_manager.readiness.get_map_generation(map_id) != int(rec["last_path_map_gen"])
	)
	if cur_path.is_empty() or gen_stale:
		return true

	var prof := agent_registry.get_profile(str(rec["profile_id"]))
	var elapsed := _clock_sec - float(rec["last_path_time_sec"])
	var last_goal: Vector3 = rec["last_path_goal"]
	var refresh := false
	if elapsed >= float(prof["min_repath_interval_sec"]):
		refresh = (
			not last_goal.is_finite()
			or desired_goal.distance_to(last_goal) >= float(prof["target_move_threshold"])
		)
	return refresh


func request_path(
	agent_id: String,
	goal_position: Vector3,
	force_refresh: bool = false,
	priority_override: int = -1
) -> String:
	if agent_registry == null or world_manager == null:
		return "unconfigured"
	if not agent_registry.is_agent_active(agent_id) or not goal_position.is_finite():
		_inc("path_requests_failed_invalid")
		return "invalid_agent_or_goal"
	if not force_refresh and not should_refresh_path(agent_id, goal_position, false):
		return "skipped_redundant"

	var rec := agent_registry.get_agent_record(agent_id)
	var map_id := str(rec["map_id"])
	var map_gen := world_manager.readiness.get_map_generation(map_id)
	var base_prio := priority_override if priority_override > 0 else int(rec["priority"])
	var status := "queued"

	if map_gen < 0:
		_inc("path_requests_failed_invalid")
		status = "unregistered_map"
	elif _pending_by_agent.has(agent_id):
		var existing: Dictionary = _pending_by_agent[agent_id]
		existing["start_pos"] = rec["position"]
		existing["goal_pos"] = goal_position
		existing["map_id"] = map_id
		existing["map_generation"] = map_gen
		existing["base_priority"] = maxi(int(existing["base_priority"]), base_prio)
		status = "deduplicated"
	elif _queue.size() >= maxi(max_queue_size, 1):
		_inc("path_requests_cancelled")
		if diagnostics != null:
			diagnostics.record_event(
				"warning",
				ElysiumNavigationDiagnostics.CODE_QUEUE_OVERFLOW,
				(
					"Pathfinding queue capacity (%d) reached; rejecting '%s'."
					% [max_queue_size, agent_id]
				),
				agent_id,
				map_id
			)
		status = "queue_full"
	else:
		_enqueue_new_request(agent_id, rec, map_id, map_gen, goal_position, base_prio)
	return status


func cancel_agent_requests(agent_id: String) -> int:
	if not _pending_by_agent.has(agent_id):
		return 0
	_pending_by_agent.erase(agent_id)
	var removed := 0
	for i in range(_queue.size() - 1, -1, -1):
		if str((_queue[i] as Dictionary)["agent_id"]) == agent_id:
			_queue.remove_at(i)
			removed += 1
			_inc("path_requests_cancelled")
	return removed


func cancel_map_requests(map_id: String) -> int:
	var removed := 0
	for i in range(_queue.size() - 1, -1, -1):
		var req: Dictionary = _queue[i]
		if str(req["map_id"]) == map_id:
			_pending_by_agent.erase(str(req["agent_id"]))
			_queue.remove_at(i)
			removed += 1
			_inc("path_requests_cancelled")
	return removed


func process_budget(delta: float) -> Dictionary:
	_clock_sec += maxf(delta, 0.0)
	var t0_usec := Time.get_ticks_usec()
	if _queue.is_empty() or world_manager == null or agent_registry == null:
		return {"processed": 0, "cpu_usec": 0, "remaining_queue": _queue.size()}

	_sort_queue_by_aged_priority()
	var processed := 0
	var requeue_buffer: Array[Dictionary] = []

	while not _queue.is_empty() and processed < maxi(max_requests_per_frame, 1):
		if processed > 0 and (Time.get_ticks_usec() - t0_usec) >= soft_cpu_budget_usec:
			break
		var req: Dictionary = _queue.pop_front()
		_pending_by_agent.erase(str(req["agent_id"]))
		if _execute_single_request(req, requeue_buffer) == "executed":
			processed += 1

	for rq in requeue_buffer:
		if _queue.size() < maxi(max_queue_size, 1):
			_queue.append(rq)
			_pending_by_agent[str(rq["agent_id"])] = rq

	var elapsed_usec := Time.get_ticks_usec() - t0_usec
	if elapsed_usec > soft_cpu_budget_usec and processed > 0:
		_inc("soft_budget_overruns")
		if diagnostics != null:
			diagnostics.record_event(
				"info",
				ElysiumNavigationDiagnostics.CODE_BUDGET_OVERRUN,
				(
					"Soft pathfinding budget (%d usec) exceeded (%d usec across %d queries)."
					% [soft_cpu_budget_usec, elapsed_usec, processed]
				)
			)
	return {
		"processed": processed,
		"cpu_usec": elapsed_usec,
		"remaining_queue": _queue.size(),
	}


func get_pending_count() -> int:
	return _queue.size()


func clear_all() -> void:
	_queue.clear()
	_pending_by_agent.clear()


func _enqueue_new_request(
	agent_id: String,
	rec: Dictionary,
	map_id: String,
	map_gen: int,
	goal_position: Vector3,
	base_prio: int
) -> void:
	_seq_counter += 1
	var req := {
		"seq": _seq_counter,
		"agent_id": agent_id,
		"map_id": map_id,
		"map_generation": map_gen,
		"profile_id": str(rec["profile_id"]),
		"navigation_layers": int(rec["navigation_layers"]),
		"start_pos": rec["position"],
		"goal_pos": goal_position,
		"base_priority": base_prio,
		"enqueued_sec": _clock_sec,
		"enqueued_usec": Time.get_ticks_usec(),
		"retries": 0,
	}
	_queue.append(req)
	_pending_by_agent[agent_id] = req
	_inc("path_requests_submitted")


func _execute_single_request(req: Dictionary, requeue_buffer: Array[Dictionary]) -> String:
	var aid := str(req["agent_id"])
	var map_id := str(req["map_id"])
	var precheck := _validate_request_before_query(aid, map_id, req, requeue_buffer)
	if precheck != "ready":
		return precheck

	var rec := agent_registry.get_agent_record(aid)
	var live_gen := world_manager.readiness.get_map_generation(map_id)
	var start_p: Vector3 = rec["position"]
	var goal_p: Vector3 = req["goal_pos"]
	var prof_id := str(req["profile_id"])
	var layers := int(req["navigation_layers"])
	if diagnostics != null:
		diagnostics.record_request_wait_usec(
			float(Time.get_ticks_usec() - int(req["enqueued_usec"]))
		)

	if path_cache != null and path_cache.enabled:
		var hit := path_cache.lookup_path(
			map_id, live_gen, prof_id, layers, optimize_paths, start_p, goal_p, _clock_sec
		)
		if bool(hit.get("hit", false)):
			_inc("cache_hits")
			_deliver_result(aid, live_gen, hit["path"] as PackedVector3Array, goal_p, true)
			return "executed"
		_inc("cache_misses")

	var map_rid := world_manager.get_map_rid(map_id)
	if not map_rid.is_valid():
		_inc("path_requests_failed_invalid")
		path_failed.emit(aid, ElysiumNavigationDiagnostics.CODE_INVALID_AGENT_OR_RID)
		return "skipped"

	var computed := NavigationServer3D.map_get_path(
		map_rid, start_p, goal_p, optimize_paths, layers
	)
	if path_cache != null and path_cache.enabled:
		path_cache.store_path(
			map_id, live_gen, prof_id, layers, optimize_paths, start_p, goal_p, computed, _clock_sec
		)
	if (
		not agent_registry.is_agent_active(aid)
		or world_manager.readiness.get_map_generation(map_id) != live_gen
	):
		_inc("path_results_stale_discarded")
	else:
		_deliver_result(aid, live_gen, computed, goal_p, false)
	return "executed"


func _validate_request_before_query(
	aid: String, map_id: String, req: Dictionary, requeue_buffer: Array[Dictionary]
) -> String:
	var verdict := "ready"
	if not agent_registry.is_agent_active(aid):
		_inc("path_requests_cancelled")
		verdict = "skipped"
	elif (_clock_sec - float(req["enqueued_sec"])) > request_timeout_sec:
		_inc("path_requests_cancelled")
		path_failed.emit(aid, ElysiumNavigationDiagnostics.CODE_CANCELLED_OR_STALE)
		verdict = "skipped"
	elif str(agent_registry.get_agent_record(aid)["map_id"]) != map_id:
		_inc("path_results_stale_discarded")
		verdict = "skipped"
	elif not world_manager.readiness.is_map_query_ready(map_id):
		var map_st := world_manager.readiness.get_map_state(map_id)
		var actively_syncing := (
			map_st
			in [
				ElysiumNavigationReadinessController.STATE_SYNC_PENDING,
				ElysiumNavigationReadinessController.STATE_UPDATING,
			]
		)
		var used_r := int(req["retries"])
		if actively_syncing or used_r < max_retries:
			if not actively_syncing:
				req["retries"] = used_r + 1
			req["map_generation"] = world_manager.readiness.get_map_generation(map_id)
			requeue_buffer.append(req)
		else:
			_inc("path_requests_failed_unready")
			path_failed.emit(aid, ElysiumNavigationDiagnostics.CODE_NAVIGATION_NOT_READY)
		verdict = "deferred"
	return verdict


func _deliver_result(
	aid: String, live_gen: int, path: PackedVector3Array, goal_p: Vector3, from_cache: bool
) -> void:
	if path.is_empty():
		_inc("path_requests_failed_unreachable")
		path_failed.emit(aid, ElysiumNavigationDiagnostics.CODE_UNREACHABLE_TARGET)
		return
	agent_registry.record_assigned_path(aid, path, goal_p, _clock_sec, live_gen)
	_inc("path_requests_completed")
	path_ready.emit(aid, path, from_cache)


func _sort_queue_by_aged_priority() -> void:
	var now_s := _clock_sec
	var aging := aging_priority_per_sec
	_queue.sort_custom(
		func(a: Dictionary, b: Dictionary) -> bool:
			var eff_a := float(a["base_priority"]) + (now_s - float(a["enqueued_sec"])) * aging
			var eff_b := float(b["base_priority"]) + (now_s - float(b["enqueued_sec"])) * aging
			if not is_equal_approx(eff_a, eff_b):
				return eff_a > eff_b
			return int(a["seq"]) < int(b["seq"])
	)


func _inc(counter_name: String) -> void:
	if diagnostics != null:
		diagnostics.increment_counter(counter_name, 1)
