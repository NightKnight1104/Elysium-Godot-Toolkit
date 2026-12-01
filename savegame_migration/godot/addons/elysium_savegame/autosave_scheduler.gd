@tool
class_name ElysiumAutosaveScheduler
extends RefCounted

signal save_completed(slot_id: String, kind: String, generation: int)
signal save_failed(slot_id: String, reason: String)

var enabled := true
var periodic_interval_sec := 120.0
var min_cooldown_sec := 5.0
var max_pending_queue := 8
var max_retries := 1
var default_autosave_slot := "autosave_01"

var _elapsed_periodic := 0.0
var _cooldown_remaining := 0.0
var _queue: Array[Dictionary] = []
var _dedup_hits := 0
var _completed_count := 0
var _failed_count := 0
var _shutting_down := false


func enqueue_manual_save(
	profile_id: String,
	slot_id: String,
	payload: Dictionary,
	schema_version: int = 1,
	display_name: String = ""
) -> bool:
	if _shutting_down:
		return false
	# Capture deep immutable snapshot immediately so gameplay mutations never race serialization!
	var snap := payload.duplicate(true)
	var req := {
		"profile_id": profile_id,
		"slot_id": slot_id,
		"slot_kind": "manual",
		"payload": snap,
		"schema_version": schema_version,
		"display_name": display_name,
		"priority": 100,
		"retries": 0,
	}
	# Manual saves preempt pending autosaves at the head of the queue
	_queue.push_front(req)
	while _queue.size() > maxi(max_pending_queue, 1):
		_queue.pop_back()
	return true


func request_event_autosave(
	profile_id: String, payload: Dictionary, schema_version: int = 1, slot_id: String = ""
) -> String:
	if not enabled or _shutting_down:
		return "disabled_or_shutting_down"
	var target_slot := slot_id if not slot_id.is_empty() else default_autosave_slot
	var snap := payload.duplicate(true)

	# Deduplicate against an already queued autosave for the same (profile, slot), updating snapshot!
	for item in _queue:
		if (
			str(item["profile_id"]) == profile_id
			and str(item["slot_id"]) == target_slot
			and str(item["slot_kind"]) == "autosave"
		):
			item["payload"] = snap
			item["schema_version"] = schema_version
			_dedup_hits += 1
			return "deduplicated_updated_snapshot"

	if _queue.size() >= maxi(max_pending_queue, 1):
		return "queue_full"

	(
		_queue
		. append(
			{
				"profile_id": profile_id,
				"slot_id": target_slot,
				"slot_kind": "autosave",
				"payload": snap,
				"schema_version": schema_version,
				"display_name": "Autosave",
				"priority": 10,
				"retries": 0,
			}
		)
	)
	return "queued"


func step(
	delta: float,
	storage: ElysiumTransactionalStorage,
	periodic_state_provider: Callable = Callable()
) -> int:
	if _shutting_down:
		return 0
	_cooldown_remaining = maxf(_cooldown_remaining - maxf(delta, 0.0), 0.0)
	if enabled and periodic_interval_sec > 0.0 and periodic_state_provider.is_valid():
		_elapsed_periodic += maxf(delta, 0.0)
		if _elapsed_periodic >= periodic_interval_sec:
			_elapsed_periodic = 0.0
			var state_v: Variant = periodic_state_provider.call()
			if typeof(state_v) == TYPE_DICTIONARY:
				var sd: Dictionary = state_v
				request_event_autosave(
					str(sd.get("profile_id", "default")),
					sd.get("payload", {}) as Dictionary,
					int(sd.get("schema_version", 1))
				)

	if _queue.is_empty():
		return 0

	var head: Dictionary = _queue[0]
	var is_manual := str(head["slot_kind"]) == "manual"
	if not is_manual and _cooldown_remaining > 0.0:
		return 0

	_queue.remove_at(0)
	var res := storage.save_slot(head)
	if bool(res.get("ok", false)):
		_completed_count += 1
		_cooldown_remaining = min_cooldown_sec
		save_completed.emit(
			str(head["slot_id"]), str(head["slot_kind"]), int(res["transaction_generation"])
		)
		return 1

	var used_r := int(head["retries"])
	if used_r < max_retries and _queue.size() < max_pending_queue:
		head["retries"] = used_r + 1
		_queue.append(head)
		return 0

	_failed_count += 1
	save_failed.emit(str(head["slot_id"]), str(res.get("error", "save_error")))
	return 0


func flush_and_shutdown(storage: ElysiumTransactionalStorage) -> void:
	_shutting_down = true
	while not _queue.is_empty():
		var item: Dictionary = _queue.pop_front()
		if str(item["slot_kind"]) == "manual":
			storage.save_slot(item)
	_queue.clear()


func get_stats() -> Dictionary:
	return {
		"pending_count": _queue.size(),
		"deduplicated_hits": _dedup_hits,
		"completed_count": _completed_count,
		"failed_count": _failed_count,
		"cooldown_remaining_sec": _cooldown_remaining,
	}
