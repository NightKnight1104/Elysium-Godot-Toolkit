@tool
class_name ElysiumResourceRequestQueue
extends RefCounted

## Controlled priority resource request queue with multi-owner deduplication.
##
## Thread-safety & cancellation honesty:
## - `QUEUED` items not yet started are truly cancelled before I/O (`cancelled_queued`).
## - `IN_FLIGHT` tasks on `WorkerThreadPool` cannot be aborted mid-parse by `ResourceLoader`.
##   When all owners cancel an in-flight item, `discard_on_complete = true` drops the result
##   on the main thread (`discarded_in_flight`) unless re-requested before completion.
## - Bounded `WorkerThreadPool` slots drain cleanly during `shutdown()` without ObjectDB leaks.

enum ExecutionMode {
	WORKER_POOL = 0,
	SYNCHRONOUS_BUDGETED = 1,
}

var execution_mode := ExecutionMode.WORKER_POOL
var max_queued_requests := 128
var max_concurrent_loads := 2
var max_retries := 1
var starvation_boost_per_tick := 0.25

var _queued_by_path := {}
var _in_flight_by_path := {}
var _completed_mailbox: Array[Dictionary] = []
var _mutex := Mutex.new()
var _custom_loader: Callable

var _cancelled_queued_count := 0
var _discarded_in_flight_count := 0
var _deduplicated_hits := 0
var _failed_count := 0
var _completed_count := 0
var _rejected_overflow_count := 0
var _shutting_down := false


func set_custom_loader(loader_fn: Callable) -> void:
	_custom_loader = loader_fn


func enqueue_request(
	res_path: String, owner_id: String, priority: float, owner_generation: int = 0
) -> Dictionary:
	if _shutting_down or not ElysiumSpatialGrid.is_safe_res_uri(res_path) or owner_id.is_empty():
		return {"accepted": false, "reason": "invalid_or_shutting_down"}

	# 1. Deduplicate against already in-flight request (revives if previously marked discard!)
	if _in_flight_by_path.has(res_path):
		var inf: Dictionary = _in_flight_by_path[res_path]
		var owners: Dictionary = inf["owners"]
		owners[owner_id] = {"priority": priority, "generation": owner_generation}
		inf["discard_on_complete"] = false
		inf["base_priority"] = maxf(float(inf["base_priority"]), priority)
		_deduplicated_hits += 1
		return {"accepted": true, "status": "deduplicated_in_flight"}

	# 2. Deduplicate against already queued request
	if _queued_by_path.has(res_path):
		var qd: Dictionary = _queued_by_path[res_path]
		var q_owners: Dictionary = qd["owners"]
		q_owners[owner_id] = {"priority": priority, "generation": owner_generation}
		qd["base_priority"] = _recompute_max_priority(q_owners)
		_deduplicated_hits += 1
		return {"accepted": true, "status": "deduplicated_queued"}

	if _queued_by_path.size() >= maxi(max_queued_requests, 1):
		_rejected_overflow_count += 1
		return {"accepted": false, "reason": "queue_full"}

	var owners_map := {}
	owners_map[owner_id] = {"priority": priority, "generation": owner_generation}
	_queued_by_path[res_path] = {
		"res_path": res_path,
		"owners": owners_map,
		"base_priority": priority,
		"age_ticks": 0,
		"retries_used": 0,
		"enqueued_usec": Time.get_ticks_usec(),
	}
	return {"accepted": true, "status": "queued"}


func update_owner_priority(res_path: String, owner_id: String, new_priority: float) -> bool:
	if _queued_by_path.has(res_path):
		var qd: Dictionary = _queued_by_path[res_path]
		var owners: Dictionary = qd["owners"]
		if owners.has(owner_id):
			var orec: Dictionary = owners[owner_id]
			orec["priority"] = new_priority
			qd["base_priority"] = _recompute_max_priority(owners)
			return true
	return false


func cancel_owner(res_path: String, owner_id: String) -> String:
	if _queued_by_path.has(res_path):
		var qd: Dictionary = _queued_by_path[res_path]
		var owners: Dictionary = qd["owners"]
		owners.erase(owner_id)
		if owners.is_empty():
			_queued_by_path.erase(res_path)
			_cancelled_queued_count += 1
			return "cancelled_queued"
		qd["base_priority"] = _recompute_max_priority(owners)
		return "owner_removed_still_queued"

	if _in_flight_by_path.has(res_path):
		var inf: Dictionary = _in_flight_by_path[res_path]
		var i_owners: Dictionary = inf["owners"]
		i_owners.erase(owner_id)
		if i_owners.is_empty():
			inf["discard_on_complete"] = true
			return "marked_discard_in_flight"
		return "owner_removed_still_in_flight"

	return "not_found"


func pump(max_dispatches: int = 4) -> Array[Dictionary]:
	var events: Array[Dictionary] = []
	_collect_finished_tasks(events)
	if _shutting_down:
		return events

	# Age queued requests to prevent starvation of lower-priority required chunks
	for k in _queued_by_path.keys():
		var item: Dictionary = _queued_by_path[k]
		item["age_ticks"] = int(item["age_ticks"]) + 1

	var available_slots := maxi(max_concurrent_loads - _in_flight_by_path.size(), 0)
	var limit := mini(maxi(max_dispatches, 0), available_slots)
	var dispatched := 0

	while dispatched < limit and not _queued_by_path.is_empty():
		var best_path := _select_highest_effective_priority_path()
		if best_path.is_empty():
			break
		var req: Dictionary = _queued_by_path[best_path]
		_queued_by_path.erase(best_path)
		_dispatch_single(req, events)
		dispatched += 1

	_collect_finished_tasks(events)
	return events


func shutdown() -> void:
	_shutting_down = true
	_cancelled_queued_count += _queued_by_path.size()
	_queued_by_path.clear()

	# Wait boundedly for any active WorkerThreadPool tasks so zero tasks outlive SceneTree exit
	for k in _in_flight_by_path.keys():
		var inf: Dictionary = _in_flight_by_path[k]
		inf["discard_on_complete"] = true
		var tid := int(inf.get("task_id", -1))
		if tid >= 0:
			WorkerThreadPool.wait_for_task_completion(tid)
			inf["task_id"] = -1

	var drain_events: Array[Dictionary] = []
	_collect_finished_tasks(drain_events)
	_in_flight_by_path.clear()


func reset_after_shutdown() -> void:
	shutdown()
	_shutting_down = false


func get_stats() -> Dictionary:
	return {
		"queued_count": _queued_by_path.size(),
		"in_flight_count": _in_flight_by_path.size(),
		"completed_count": _completed_count,
		"failed_count": _failed_count,
		"cancelled_queued_count": _cancelled_queued_count,
		"discarded_in_flight_count": _discarded_in_flight_count,
		"deduplicated_hits": _deduplicated_hits,
		"rejected_overflow_count": _rejected_overflow_count,
	}


func is_idle() -> bool:
	return _queued_by_path.is_empty() and _in_flight_by_path.is_empty()


func _dispatch_single(req: Dictionary, immediate_events: Array[Dictionary]) -> void:
	var rpath := str(req["res_path"])
	var start_usec := Time.get_ticks_usec()
	req["dispatch_usec"] = start_usec
	req["discard_on_complete"] = (req["owners"] as Dictionary).is_empty()

	(
		immediate_events
		. append(
			{
				"type": "started",
				"res_path": rpath,
				"owners": (req["owners"] as Dictionary).duplicate(true),
			}
		)
	)

	if execution_mode == ExecutionMode.SYNCHRONOUS_BUDGETED:
		var loaded := _execute_blocking_load(rpath)
		_in_flight_by_path[rpath] = req
		_push_completion(rpath, loaded, Time.get_ticks_usec() - start_usec)
		return

	_in_flight_by_path[rpath] = req
	var task_id := WorkerThreadPool.add_task(
		func() -> void:
			var t0 := Time.get_ticks_usec()
			var res_obj := _execute_blocking_load(rpath)
			_push_completion(rpath, res_obj, Time.get_ticks_usec() - t0),
		false,
		"ElysiumStreamLoad:" + rpath.get_file()
	)
	req["task_id"] = task_id


func _execute_blocking_load(res_path: String) -> Resource:
	if _custom_loader.is_valid():
		var custom_res: Variant = _custom_loader.call(res_path)
		return custom_res as Resource if custom_res is Resource else null
	if not ResourceLoader.exists(res_path):
		return null
	return ResourceLoader.load(res_path, "", ResourceLoader.CACHE_MODE_IGNORE)


func _push_completion(res_path: String, res_obj: Resource, duration_usec: int) -> void:
	_mutex.lock()
	(
		_completed_mailbox
		. append(
			{
				"res_path": res_path,
				"resource": res_obj,
				"duration_usec": duration_usec,
			}
		)
	)
	_mutex.unlock()


func _collect_finished_tasks(events: Array[Dictionary]) -> void:
	_mutex.lock()
	var batch := _completed_mailbox.duplicate()
	_completed_mailbox.clear()
	_mutex.unlock()

	for raw_item in batch:
		var item: Dictionary = raw_item
		var rpath := str(item["res_path"])
		if not _in_flight_by_path.has(rpath):
			continue
		var inf: Dictionary = _in_flight_by_path[rpath]
		var tid := int(inf.get("task_id", -1))
		if tid >= 0:
			WorkerThreadPool.wait_for_task_completion(tid)
		_in_flight_by_path.erase(rpath)

		var owners: Dictionary = inf["owners"]
		var discard := (
			bool(inf.get("discard_on_complete", false)) or owners.is_empty() or _shutting_down
		)
		if discard:
			_discarded_in_flight_count += 1
			(
				events
				. append(
					{
						"type": "discarded_in_flight",
						"res_path": rpath,
						"duration_usec": int(item["duration_usec"]),
					}
				)
			)
			continue

		var res_obj: Resource = item["resource"] as Resource
		if res_obj == null:
			var retries := int(inf.get("retries_used", 0))
			if retries < max_retries and _queued_by_path.size() < max_queued_requests:
				inf["retries_used"] = retries + 1
				inf["age_ticks"] = 0
				inf.erase("task_id")
				_queued_by_path[rpath] = inf
				continue
			_failed_count += 1
			(
				events
				. append(
					{
						"type": "failed",
						"res_path": rpath,
						"owners": owners.duplicate(true),
						"duration_usec": int(item["duration_usec"]),
					}
				)
			)
			continue

		_completed_count += 1
		(
			events
			. append(
				{
					"type": "completed",
					"res_path": rpath,
					"resource": res_obj,
					"owners": owners.duplicate(true),
					"duration_usec": int(item["duration_usec"]),
				}
			)
		)


func _select_highest_effective_priority_path() -> String:
	var best_key := ""
	var best_score := -INF
	for k in _queued_by_path.keys():
		var item: Dictionary = _queued_by_path[k]
		var score := (
			float(item["base_priority"]) + float(item["age_ticks"]) * starvation_boost_per_tick
		)
		if best_key.is_empty() or score > best_score or (score == best_score and str(k) < best_key):
			best_score = score
			best_key = str(k)
	return best_key


func _recompute_max_priority(owners: Dictionary) -> float:
	var best := -INF
	for ok in owners.keys():
		var orec: Dictionary = owners[ok]
		best = maxf(best, float(orec["priority"]))
	return best if best > -INF else 0.0
