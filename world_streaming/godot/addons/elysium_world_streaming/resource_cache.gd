@tool
class_name ElysiumStreamingResourceCache
extends RefCounted

signal cache_budget_warning(reason: String, current_bytes: int, limit_bytes: int)

var max_cached_resources := 64
var max_estimated_cache_bytes := 134217728
var unload_grace_msec := 1500

var _entries := {}
var _touch_seq := 0
var _cache_hits := 0
var _cache_misses := 0
var _evictions := 0
var _budget_warnings := 0


func has_cached(res_path: String) -> bool:
	return _entries.has(res_path)


func try_acquire_existing(res_path: String, owner_id: String, now_msec: int = 0) -> Resource:
	if not _entries.has(res_path):
		_cache_misses += 1
		return null
	var entry: Dictionary = _entries[res_path]
	var owners: Dictionary = entry["owners"]
	owners[owner_id] = true
	_touch_seq += 1
	entry["last_touch_seq"] = _touch_seq
	entry["last_touch_msec"] = now_msec
	entry["unreferenced_since_msec"] = -1
	_cache_hits += 1
	return entry["resource"] as Resource


func store_and_acquire(
	res_path: String,
	resource: Resource,
	owner_id: String,
	estimated_bytes: int = 65536,
	now_msec: int = 0
) -> void:
	if resource == null or res_path.is_empty():
		return
	var safe_est := maxi(estimated_bytes, 0)
	_touch_seq += 1
	if _entries.has(res_path):
		var cur: Dictionary = _entries[res_path]
		cur["resource"] = resource
		cur["estimated_bytes"] = safe_est
		cur["last_touch_seq"] = _touch_seq
		cur["unreferenced_since_msec"] = -1
		if not owner_id.is_empty():
			(cur["owners"] as Dictionary)[owner_id] = true
	else:
		var owners := {}
		if not owner_id.is_empty():
			owners[owner_id] = true
		_entries[res_path] = {
			"res_path": res_path,
			"resource": resource,
			"estimated_bytes": safe_est,
			"owners": owners,
			"last_touch_seq": _touch_seq,
			"unreferenced_since_msec": -1 if not owners.is_empty() else now_msec,
		}
	evict_within_budget(now_msec, false)
	_check_budget_warnings()


func release_owner(res_path: String, owner_id: String, now_msec: int = 0) -> int:
	if not _entries.has(res_path):
		return 0
	var entry: Dictionary = _entries[res_path]
	var owners: Dictionary = entry["owners"]
	owners.erase(owner_id)
	if owners.is_empty() and int(entry["unreferenced_since_msec"]) < 0:
		entry["unreferenced_since_msec"] = now_msec
	return owners.size()


func get_owner_count(res_path: String) -> int:
	if not _entries.has(res_path):
		return 0
	return ((_entries[res_path] as Dictionary)["owners"] as Dictionary).size()


func evict_within_budget(now_msec: int, ignore_grace_period: bool = false) -> int:
	var evicted_now := 0
	while _is_over_budget():
		var victim := _select_lru_evictable_key(now_msec, ignore_grace_period)
		if victim.is_empty():
			break
		_entries.erase(victim)
		_evictions += 1
		evicted_now += 1
	return evicted_now


func sweep_expired_unreferenced(now_msec: int) -> int:
	var removed := 0
	var candidates: Array[String] = []
	for k in _entries.keys():
		var entry: Dictionary = _entries[k]
		var owners: Dictionary = entry["owners"]
		var unref_t := int(entry["unreferenced_since_msec"])
		if owners.is_empty() and unref_t >= 0 and (now_msec - unref_t) >= unload_grace_msec:
			candidates.append(str(k))
	while _is_over_budget() and not candidates.is_empty():
		var victim := _select_lru_evictable_key(now_msec, false)
		if victim.is_empty():
			break
		_entries.erase(victim)
		candidates.erase(victim)
		_evictions += 1
		removed += 1
	return removed


func clear_all_unowned() -> int:
	var to_drop: Array[String] = []
	for k in _entries.keys():
		var entry: Dictionary = _entries[k]
		if (entry["owners"] as Dictionary).is_empty():
			to_drop.append(str(k))
	for k in to_drop:
		_entries.erase(k)
	_evictions += to_drop.size()
	return to_drop.size()


func force_clear_for_shutdown() -> void:
	_entries.clear()


func get_estimated_cache_bytes() -> int:
	var total := 0
	for k in _entries.keys():
		total += int((_entries[k] as Dictionary)["estimated_bytes"])
	return total


func get_stats() -> Dictionary:
	var pinned := 0
	for k in _entries.keys():
		if not ((_entries[k] as Dictionary)["owners"] as Dictionary).is_empty():
			pinned += 1
	return {
		"cached_entry_count": _entries.size(),
		"pinned_entry_count": pinned,
		"evictable_entry_count": _entries.size() - pinned,
		"estimated_cache_bytes": get_estimated_cache_bytes(),
		"estimated_cache_bytes_is_estimate": true,
		"cache_hits": _cache_hits,
		"cache_misses": _cache_misses,
		"evictions": _evictions,
		"budget_warnings": _budget_warnings,
	}


func get_memory_snapshot() -> Dictionary:
	var rss_bytes: Variant = null
	if FileAccess.file_exists("/proc/self/statm"):
		var f := FileAccess.open("/proc/self/statm", FileAccess.READ)
		if f != null:
			var parts := f.get_as_text().strip_edges().split(" ")
			f.close()
			if parts.size() >= 2 and parts[1].is_valid_int():
				rss_bytes = int(parts[1]) * 4096
	return {
		"engine_static_mem_bytes": int(Performance.get_monitor(Performance.MEMORY_STATIC)),
		"engine_static_mem_peak_bytes": int(Performance.get_monitor(Performance.MEMORY_STATIC_MAX)),
		"os_process_rss_bytes": rss_bytes,
		"estimated_cache_bytes": get_estimated_cache_bytes(),
		"estimated_cache_is_estimate": true,
		"hardware_gpu_vram_bytes": null,
	}


func _is_over_budget() -> bool:
	return (
		_entries.size() > maxi(max_cached_resources, 1)
		or get_estimated_cache_bytes() > maxi(max_estimated_cache_bytes, 1024)
	)


func _select_lru_evictable_key(now_msec: int, ignore_grace: bool) -> String:
	var best_key := ""
	var oldest_seq := 2147483647
	for k in _entries.keys():
		var entry: Dictionary = _entries[k]
		if not (entry["owners"] as Dictionary).is_empty():
			continue
		var unref_t := int(entry["unreferenced_since_msec"])
		if not ignore_grace and unref_t >= 0 and (now_msec - unref_t) < unload_grace_msec:
			continue
		var seq := int(entry["last_touch_seq"])
		if best_key.is_empty() or seq < oldest_seq:
			oldest_seq = seq
			best_key = str(k)
	return best_key


func _check_budget_warnings() -> void:
	var cur_b := get_estimated_cache_bytes()
	if cur_b > max_estimated_cache_bytes or _entries.size() > max_cached_resources:
		_budget_warnings += 1
		cache_budget_warning.emit(
			"active_owners_exceed_soft_cache_budget", cur_b, max_estimated_cache_bytes
		)
