@tool
class_name ElysiumSavegameDiagnostics
extends RefCounted

var _serialize_usec: Array[int] = []
var _deserialize_usec: Array[int] = []
var _write_io_usec: Array[int] = []
var _read_io_usec: Array[int] = []
var _migration_usec: Array[int] = []
var _error_events := 0
var _recovery_events := 0
var _perf_monitor_ref: WeakRef


func attach_performance_monitor(monitor_obj: Object) -> void:
	_perf_monitor_ref = weakref(monitor_obj) if monitor_obj != null else null


func record_save_metrics(cpu_ser_usec: int, io_w_usec: int) -> void:
	_serialize_usec.append(maxi(cpu_ser_usec, 0))
	_write_io_usec.append(maxi(io_w_usec, 0))


func record_load_metrics(cpu_deser_usec: int, io_r_usec: int) -> void:
	_deserialize_usec.append(maxi(cpu_deser_usec, 0))
	_read_io_usec.append(maxi(io_r_usec, 0))


func record_migration_duration(usec: int) -> void:
	_migration_usec.append(maxi(usec, 0))


func record_error() -> void:
	_error_events += 1


func record_recovery() -> void:
	_recovery_events += 1


func build_snapshot(autosave_stats: Dictionary = {}) -> Dictionary:
	var ext_perf: Variant = null
	if _perf_monitor_ref != null:
		var pm: Object = _perf_monitor_ref.get_ref()
		if pm != null and is_instance_valid(pm) and pm.has_method("get_snapshot"):
			ext_perf = pm.call("get_snapshot")
	return {
		"cpu_serialize_usec": _summarize(_serialize_usec),
		"cpu_deserialize_usec": _summarize(_deserialize_usec),
		"fs_write_io_usec": _summarize(_write_io_usec),
		"fs_read_io_usec": _summarize(_read_io_usec),
		"migration_usec": _summarize(_migration_usec),
		"error_events": _error_events,
		"recovery_events": _recovery_events,
		"autosave": autosave_stats,
		"external_performance_monitor": ext_perf,
	}


func _summarize(samples: Array[int]) -> Dictionary:
	if samples.is_empty():
		return {"samples": 0, "median_usec": null, "p95_usec": null, "max_usec": null}
	var sorted := samples.duplicate()
	sorted.sort()
	var n := sorted.size()
	return {
		"samples": n,
		"median_usec": sorted[int(floor(float(n - 1) * 0.50))],
		"p95_usec": sorted[int(floor(float(n - 1) * 0.95))],
		"max_usec": sorted[n - 1],
	}
