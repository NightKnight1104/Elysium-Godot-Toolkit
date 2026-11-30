@tool
class_name ElysiumStreamingDiagnostics
extends RefCounted

const MAX_RING_SAMPLES := 1024

var _load_times_usec := PackedInt64Array()
var _activation_times_usec := PackedInt64Array()
var _release_times_usec := PackedInt64Array()
var _tick_times_usec := PackedInt64Array()
var _frame_times_usec := PackedInt64Array()
var _perf_monitor_ref: WeakRef


func attach_performance_monitor(monitor_obj: Object) -> void:
	_perf_monitor_ref = weakref(monitor_obj) if monitor_obj != null else null


func record_load_duration(usec: int) -> void:
	_append_bounded(_load_times_usec, usec)


func record_activation_duration(usec: int) -> void:
	_append_bounded(_activation_times_usec, usec)


func record_release_duration(usec: int) -> void:
	_append_bounded(_release_times_usec, usec)


func record_tick_duration(usec: int) -> void:
	_append_bounded(_tick_times_usec, usec)


func record_frame_duration(usec: int) -> void:
	_append_bounded(_frame_times_usec, usec)


func reset_samples() -> void:
	_load_times_usec.clear()
	_activation_times_usec.clear()
	_release_times_usec.clear()
	_tick_times_usec.clear()
	_frame_times_usec.clear()


func build_snapshot(
	lifecycle: ElysiumChunkLifecycle,
	queue: ElysiumResourceRequestQueue,
	cache: ElysiumStreamingResourceCache,
	budgets: ElysiumStreamingBudgetController,
	lod: ElysiumLODController,
	instancer: ElysiumChunkMultiMeshInstancer,
	predictor: ElysiumPredictiveStreamer
) -> Dictionary:
	var ext_perf: Variant = null
	if _perf_monitor_ref != null:
		var pm: Object = _perf_monitor_ref.get_ref()
		if pm != null and is_instance_valid(pm) and pm.has_method("get_snapshot"):
			ext_perf = pm.call("get_snapshot")

	return {
		"schema_version": "1.0.0",
		"chunk_states": lifecycle.get_state_counts(),
		"queue": queue.get_stats(),
		"cache": cache.get_stats(),
		"memory": cache.get_memory_snapshot(),
		"budgets": budgets.get_stats(),
		"lod": lod.get_distribution(),
		"multimesh": instancer.get_stats(),
		"predictive": predictor.get_stats(),
		"latencies_usec":
		{
			"load": _summarize(_load_times_usec),
			"activation": _summarize(_activation_times_usec),
			"release": _summarize(_release_times_usec),
			"main_thread_tick": _summarize(_tick_times_usec),
			"frame_interval": _summarize(_frame_times_usec),
		},
		"external_performance_monitor": ext_perf,
	}


func export_json_string(snapshot: Dictionary) -> String:
	return JSON.stringify(snapshot, "  ") + "\n"


func export_csv_string(snapshot: Dictionary) -> String:
	var cs: Dictionary = snapshot.get("chunk_states", {})
	var qs: Dictionary = snapshot.get("queue", {})
	var ca: Dictionary = snapshot.get("cache", {})
	var bd: Dictionary = snapshot.get("budgets", {})
	var mm: Dictionary = snapshot.get("multimesh", {})
	var lt: Dictionary = snapshot.get("latencies_usec", {})
	var tick_s: Dictionary = lt.get("main_thread_tick", {})
	var frm_s: Dictionary = lt.get("frame_interval", {})

	var headers := PackedStringArray(
		[
			"active_chunks",
			"queued_requests",
			"in_flight_loads",
			"failed_loads",
			"cancelled_queued",
			"discarded_in_flight",
			"cache_hits",
			"cache_misses",
			"batched_instances",
			"budget_overruns",
			"tick_median_usec",
			"frame_p95_usec",
		]
	)
	var vals := PackedStringArray(
		[
			_csv_cell(str(cs.get("ACTIVE", 0))),
			_csv_cell(str(qs.get("queued_count", 0))),
			_csv_cell(str(qs.get("in_flight_count", 0))),
			_csv_cell(str(qs.get("failed_count", 0))),
			_csv_cell(str(qs.get("cancelled_queued_count", 0))),
			_csv_cell(str(qs.get("discarded_in_flight_count", 0))),
			_csv_cell(str(ca.get("cache_hits", 0))),
			_csv_cell(str(ca.get("cache_misses", 0))),
			_csv_cell(str(mm.get("total_batched_instances", 0))),
			_csv_cell(str(bd.get("budget_overruns", 0))),
			_csv_cell(str(tick_s.get("median_usec", ""))),
			_csv_cell(str(frm_s.get("p95_usec", ""))),
		]
	)
	return ",".join(headers) + "\n" + ",".join(vals) + "\n"


func get_raw_samples() -> Dictionary:
	return {
		"load_usec": _to_int_array(_load_times_usec),
		"activation_usec": _to_int_array(_activation_times_usec),
		"release_usec": _to_int_array(_release_times_usec),
		"tick_usec": _to_int_array(_tick_times_usec),
		"frame_usec": _to_int_array(_frame_times_usec),
	}


func _append_bounded(arr: PackedInt64Array, val: int) -> void:
	if arr.size() >= MAX_RING_SAMPLES:
		arr.remove_at(0)
	arr.append(maxi(val, 0))


func _summarize(arr: PackedInt64Array) -> Dictionary:
	if arr.is_empty():
		return {
			"samples": 0,
			"median_usec": null,
			"p95_usec": null,
			"p99_usec": null,
			"max_usec": null,
		}
	var sorted: Array[int] = _to_int_array(arr)
	sorted.sort()
	var n := sorted.size()
	return {
		"samples": n,
		"median_usec": sorted[int(floor(float(n - 1) * 0.50))],
		"p95_usec": sorted[int(floor(float(n - 1) * 0.95))],
		"p99_usec": sorted[int(floor(float(n - 1) * 0.99))],
		"max_usec": sorted[n - 1],
	}


func _to_int_array(arr: PackedInt64Array) -> Array[int]:
	var out: Array[int] = []
	for v in arr:
		out.append(int(v))
	return out


func _csv_cell(raw: String) -> String:
	var s := raw.replace('"', '""')
	if not s.is_empty() and s[0] in ["=", "+", "-", "@", "\t", "\r", "\n"]:
		s = "'" + s
	return '"' + s + '"'
