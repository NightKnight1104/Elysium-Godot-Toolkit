class_name ElysiumPerfMonitor
extends Node
## Standalone, bounded-memory performance monitor for Godot 4.
##
## Separates three distinct measurement domains:
##   1. `cpu_frame_metrics`: Measured wall-clock CPU frame deltas (`_process(delta)`
##      or manual sample injection) stored in a fixed-capacity ring buffer.
##   2. `engine_metrics`: Engine-reported counters from Godot's `Performance`
##      singleton (process step durations, static memory, ObjectDB counts, and
##      rasterizer draw/VRAM counters when a real or software renderer is active).
##   3. `gpu_metrics`: Hardware GPU viewport render time via `RenderingServer`
##      timestamp queries, reported ONLY when enabled, supported by the active
##      backend, and running on a non-software GPU adapter. Unavailable metrics
##      are always `null` with an explicit reason string.

const RingBufferScript = preload("res://addons/elysium_perf_monitor/perf_ring_buffer.gd")
const ExporterScript = preload("res://addons/elysium_perf_monitor/perf_exporter.gd")

const SCHEMA_VERSION: int = 1
const DEFAULT_WINDOW_SIZE: int = 300
const DEFAULT_SLOW_THRESHOLDS_MS: PackedFloat64Array = [16.6667, 33.3333]

@export var autostart: bool = true

@export_range(1, 360000, 1) var window_size: int = DEFAULT_WINDOW_SIZE:
	get:
		return _ring_buffer.get_capacity() if _ring_buffer != null else DEFAULT_WINDOW_SIZE
	set(value):
		set_window_size(value)

@export
var slow_frame_thresholds_ms: PackedFloat64Array = PackedFloat64Array(DEFAULT_SLOW_THRESHOLDS_MS):
	get:
		return _thresholds_ms.duplicate()
	set(value):
		set_slow_frame_thresholds_ms(value)

@export var enable_viewport_gpu_timing: bool = false:
	get:
		return _viewport_gpu_timing_enabled
	set(value):
		_set_viewport_gpu_timing_enabled(value)

var _ring_buffer: RefCounted = RingBufferScript.new(DEFAULT_WINDOW_SIZE)
var _thresholds_ms: PackedFloat64Array = PackedFloat64Array()
var _cumulative_slow_counts: PackedInt64Array = PackedInt64Array()
var _running: bool = false
var _total_frames_recorded: int = 0
var _rejected_samples: int = 0
var _viewport_gpu_timing_enabled: bool = false
var _tracked_viewport_rid: RID = RID()


func _init() -> void:
	_apply_thresholds(PackedFloat64Array(DEFAULT_SLOW_THRESHOLDS_MS))
	set_process(false)


func _ready() -> void:
	_sync_viewport_timing_registration()
	if autostart:
		start()


func _exit_tree() -> void:
	_disable_tracked_viewport_timing()


func _process(delta: float) -> void:
	if _running:
		record_frame_delta_sec(delta)


func start() -> void:
	_running = true
	_sync_viewport_timing_registration()
	set_process(true)


func stop() -> void:
	_running = false
	set_process(false)


func reset() -> void:
	_ring_buffer.clear()
	_total_frames_recorded = 0
	_rejected_samples = 0
	_cumulative_slow_counts.fill(0)


func is_running() -> bool:
	return _running


func set_window_size(new_size: int) -> bool:
	if _ring_buffer == null:
		_ring_buffer = RingBufferScript.new(DEFAULT_WINDOW_SIZE)
	return _ring_buffer.resize_capacity(new_size)


func get_sample_count() -> int:
	return _ring_buffer.get_count()


func get_total_frames_recorded() -> int:
	return _total_frames_recorded


func get_rejected_sample_count() -> int:
	return _rejected_samples


func set_slow_frame_thresholds_ms(thresholds: PackedFloat64Array) -> bool:
	var validated: PackedFloat64Array = PackedFloat64Array()
	for value in thresholds:
		if is_nan(value) or is_inf(value) or value <= 0.0:
			return false
		validated.append(value)
	validated.sort()
	_apply_thresholds(validated)
	return true


func record_frame_delta_sec(delta_sec: float) -> bool:
	if is_nan(delta_sec) or is_inf(delta_sec) or delta_sec < 0.0:
		_rejected_samples += 1
		return false
	return record_frame_time_ms(delta_sec * 1000.0)


func record_frame_time_ms(frame_time_ms: float) -> bool:
	if not _ring_buffer.push_sample_ms(frame_time_ms):
		_rejected_samples += 1
		return false
	_total_frames_recorded += 1
	var count: int = _thresholds_ms.size()
	for i in range(count):
		if frame_time_ms > _thresholds_ms[i]:
			_cumulative_slow_counts[i] += 1
	return true


func get_window_samples_ms() -> PackedFloat64Array:
	return _ring_buffer.get_ordered_samples_ms()


func get_percentile_ms(percentile: float) -> Variant:
	return _ring_buffer.get_percentile_ms(percentile)


func get_snapshot() -> Dictionary:
	var env: Dictionary = _collect_environment_info()
	var ring_summary: Dictionary = _ring_buffer.compute_summary()
	var cpu_metrics: Dictionary = {
		"source": "measured_cpu_wall_delta",
		"has_samples": ring_summary["has_samples"],
		"current_fps": ring_summary["current_fps"],
		"average_fps": ring_summary["average_fps"],
		"current_frame_time_ms": ring_summary["current_frame_time_ms"],
		"average_frame_time_ms": ring_summary["average_frame_time_ms"],
		"min_frame_time_ms": ring_summary["min_frame_time_ms"],
		"max_frame_time_ms": ring_summary["max_frame_time_ms"],
		"p50_frame_time_ms": ring_summary["p50_frame_time_ms"],
		"p95_frame_time_ms": ring_summary["p95_frame_time_ms"],
		"p99_frame_time_ms": ring_summary["p99_frame_time_ms"],
	}

	var thresholds_arr: Array[float] = []
	var window_slow_arr: Array[int] = []
	var cumulative_slow_arr: Array[int] = []
	for i in range(_thresholds_ms.size()):
		var threshold: float = _thresholds_ms[i]
		thresholds_arr.append(threshold)
		window_slow_arr.append(_ring_buffer.count_above_threshold_ms(threshold))
		cumulative_slow_arr.append(_cumulative_slow_counts[i])

	var viewport_timings: Dictionary = _collect_viewport_timings(env)
	var engine_metrics: Dictionary = _collect_engine_metrics(env, viewport_timings)
	var gpu_metrics: Dictionary = _build_gpu_metrics(env, viewport_timings)

	return {
		"schema_version": SCHEMA_VERSION,
		"timestamp_utc": Time.get_datetime_string_from_system(true, false) + "Z",
		"monitor_state":
		{
			"running": _running,
			"window_capacity": _ring_buffer.get_capacity(),
			"window_sample_count": _ring_buffer.get_count(),
			"total_frames_recorded": _total_frames_recorded,
			"rejected_samples": _rejected_samples,
		},
		"environment": env,
		"cpu_frame_metrics": cpu_metrics,
		"slow_frames":
		{
			"thresholds_ms": thresholds_arr,
			"window_counts": window_slow_arr,
			"cumulative_counts": cumulative_slow_arr,
		},
		"engine_metrics": engine_metrics,
		"gpu_metrics": gpu_metrics,
	}


func export_json_string(include_window_samples: bool = false) -> String:
	var samples: PackedFloat64Array = (
		_ring_buffer.get_ordered_samples_ms() if include_window_samples else PackedFloat64Array()
	)
	return ExporterScript.snapshot_to_json(get_snapshot(), include_window_samples, samples)


func export_csv_string() -> String:
	return ExporterScript.snapshot_to_csv(get_snapshot())


func save_json(file_path: String, include_window_samples: bool = false) -> Error:
	var trimmed: String = file_path.strip_edges()
	if trimmed.is_empty():
		return ERR_INVALID_PARAMETER
	var content: String = export_json_string(include_window_samples)
	return ExporterScript.write_text_file(trimmed, content)


func save_csv(file_path: String) -> Error:
	var trimmed: String = file_path.strip_edges()
	if trimmed.is_empty():
		return ERR_INVALID_PARAMETER
	var content: String = export_csv_string()
	return ExporterScript.write_text_file(trimmed, content)


func _set_viewport_gpu_timing_enabled(enabled: bool) -> void:
	_viewport_gpu_timing_enabled = enabled
	_sync_viewport_timing_registration()


func _apply_thresholds(sorted_thresholds: PackedFloat64Array) -> void:
	_thresholds_ms = sorted_thresholds
	_cumulative_slow_counts.resize(_thresholds_ms.size())
	_cumulative_slow_counts.fill(0)
	if _ring_buffer != null and not _ring_buffer.is_empty():
		for i in range(_thresholds_ms.size()):
			_cumulative_slow_counts[i] = _ring_buffer.count_above_threshold_ms(_thresholds_ms[i])


func _collect_environment_info() -> Dictionary:
	var version_info: Dictionary = Engine.get_version_info()
	var display_srv: String = DisplayServer.get_name()
	var render_method: String = RenderingServer.get_current_rendering_method()
	var render_driver: String = RenderingServer.get_current_rendering_driver_name()
	var adapter_name: String = RenderingServer.get_video_adapter_name()
	var adapter_vendor: String = RenderingServer.get_video_adapter_vendor()
	var adapter_type: int = RenderingServer.get_video_adapter_type()

	var is_dummy: bool = (
		display_srv == "headless"
		or render_method == "dummy"
		or render_driver == "dummy"
		or adapter_name.is_empty()
	)
	var lower_adapter: String = adapter_name.to_lower()
	var is_software: bool = (
		not is_dummy
		and (
			adapter_type == RenderingDevice.DEVICE_TYPE_CPU
			or lower_adapter.contains("llvmpipe")
			or lower_adapter.contains("lavapipe")
			or lower_adapter.contains("softpipe")
			or lower_adapter.contains("swiftshader")
			or lower_adapter.contains("software")
		)
	)

	return {
		"engine_version": str(version_info.get("string", "")),
		"display_server": display_srv,
		"rendering_method": "dummy" if is_dummy else render_method,
		"rendering_driver": "dummy" if is_dummy else render_driver,
		"video_adapter_name": adapter_name,
		"video_adapter_vendor": adapter_vendor,
		"video_adapter_type": adapter_type,
		"is_headless_or_dummy": is_dummy,
		"is_software_renderer": is_software,
		"engine_time_scale": Engine.time_scale,
	}


func _collect_viewport_timings(env: Dictionary) -> Dictionary:
	var result: Dictionary = {
		"render_cpu_ms": null,
		"render_gpu_raw_ms": null,
		"status": "viewport_gpu_timing_disabled",
	}
	if env["is_headless_or_dummy"]:
		result["status"] = "headless_or_dummy_renderer"
		return result
	if not _viewport_gpu_timing_enabled:
		result["status"] = "viewport_gpu_timing_disabled"
		return result

	var vp: Viewport = get_viewport() if is_inside_tree() else null
	if vp == null:
		result["status"] = "no_viewport_available"
		return result

	_sync_viewport_timing_registration()
	var vp_rid: RID = vp.get_viewport_rid()
	if not vp_rid.is_valid():
		result["status"] = "invalid_viewport_rid"
		return result

	var cpu_ms: float = RenderingServer.viewport_get_measured_render_time_cpu(vp_rid)
	if not is_nan(cpu_ms) and not is_inf(cpu_ms) and cpu_ms >= 0.0:
		result["render_cpu_ms"] = cpu_ms

	var method: String = str(env["rendering_method"])
	if method == "gl_compatibility":
		result["status"] = "compatibility_renderer_no_gpu_timestamps"
		return result

	var gpu_ms: float = RenderingServer.viewport_get_measured_render_time_gpu(vp_rid)
	if not is_nan(gpu_ms) and not is_inf(gpu_ms) and gpu_ms >= 0.0:
		result["render_gpu_raw_ms"] = gpu_ms
		result["status"] = "ok"
	else:
		result["status"] = "gpu_timestamp_unavailable"
	return result


func _collect_engine_metrics(env: Dictionary, viewport_timings: Dictionary) -> Dictionary:
	var proc_sec: float = Performance.get_monitor(Performance.TIME_PROCESS)
	var phys_sec: float = Performance.get_monitor(Performance.TIME_PHYSICS_PROCESS)
	var nav_sec: float = Performance.get_monitor(Performance.TIME_NAVIGATION_PROCESS)

	var static_mem: float = Performance.get_monitor(Performance.MEMORY_STATIC)
	var static_max: float = Performance.get_monitor(Performance.MEMORY_STATIC_MAX)
	var msg_buf_max: float = Performance.get_monitor(Performance.MEMORY_MESSAGE_BUFFER_MAX)
	var mem_available: bool = not is_nan(static_mem) and static_mem > 0.0

	var memory_dict: Dictionary = {
		"available": mem_available,
		"reason": "ok" if mem_available else "static_memory_tracking_unavailable_in_build",
		"static_bytes": int(static_mem) if mem_available else null,
		"static_max_bytes": int(static_max) if (mem_available and static_max > 0.0) else null,
		"message_buffer_max_bytes": int(msg_buf_max) if msg_buf_max >= 0.0 else null,
	}

	var objects_dict: Dictionary = {
		"object_count": int(Performance.get_monitor(Performance.OBJECT_COUNT)),
		"resource_count": int(Performance.get_monitor(Performance.OBJECT_RESOURCE_COUNT)),
		"node_count": int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT)),
		"orphan_node_count": int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)),
	}

	var rendering_dict: Dictionary
	if env["is_headless_or_dummy"]:
		rendering_dict = {
			"available": false,
			"reason": "headless_or_dummy_renderer",
			"total_objects_in_frame": null,
			"total_primitives_in_frame": null,
			"total_draw_calls_in_frame": null,
			"video_mem_used_bytes": null,
			"texture_mem_used_bytes": null,
			"buffer_mem_used_bytes": null,
		}
	else:
		var rnd_reason: String = (
			"software_rasterizer" if bool(env["is_software_renderer"]) else "ok"
		)
		rendering_dict = {
			"available": true,
			"reason": rnd_reason,
			"total_objects_in_frame":
			int(Performance.get_monitor(Performance.RENDER_TOTAL_OBJECTS_IN_FRAME)),
			"total_primitives_in_frame":
			int(Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME)),
			"total_draw_calls_in_frame":
			int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)),
			"video_mem_used_bytes": int(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED)),
			"texture_mem_used_bytes":
			int(Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED)),
			"buffer_mem_used_bytes":
			int(Performance.get_monitor(Performance.RENDER_BUFFER_MEM_USED)),
		}

	return {
		"source": "godot_performance_singleton",
		"timing":
		{
			"process_time_ms": proc_sec * 1000.0 if proc_sec >= 0.0 else null,
			"physics_process_time_ms": phys_sec * 1000.0 if phys_sec >= 0.0 else null,
			"navigation_process_time_ms": nav_sec * 1000.0 if nav_sec >= 0.0 else null,
			"viewport_render_cpu_time_ms": viewport_timings["render_cpu_ms"],
		},
		"memory": memory_dict,
		"objects": objects_dict,
		"rendering": rendering_dict,
	}


func _build_gpu_metrics(env: Dictionary, viewport_timings: Dictionary) -> Dictionary:
	if env["is_headless_or_dummy"]:
		return {
			"source": "rendering_server_viewport_gpu_timestamp",
			"available": false,
			"reason": "headless_or_dummy_renderer",
			"gpu_frame_time_ms": null,
			"software_rasterizer_frame_time_ms": null,
		}

	var status: String = str(viewport_timings["status"])
	var raw_gpu_ms: Variant = viewport_timings["render_gpu_raw_ms"]

	if bool(env["is_software_renderer"]):
		return {
			"source": "rendering_server_viewport_gpu_timestamp",
			"available": false,
			"reason": "software_rasterizer_not_hardware_gpu",
			"gpu_frame_time_ms": null,
			"software_rasterizer_frame_time_ms": raw_gpu_ms,
		}

	if status != "ok" or raw_gpu_ms == null:
		return {
			"source": "rendering_server_viewport_gpu_timestamp",
			"available": false,
			"reason": status,
			"gpu_frame_time_ms": null,
			"software_rasterizer_frame_time_ms": null,
		}

	return {
		"source": "rendering_server_viewport_gpu_timestamp",
		"available": true,
		"reason": "ok",
		"gpu_frame_time_ms": raw_gpu_ms,
		"software_rasterizer_frame_time_ms": null,
	}


func _sync_viewport_timing_registration() -> void:
	if not is_inside_tree():
		return
	var vp: Viewport = get_viewport()
	if vp == null:
		return
	var vp_rid: RID = vp.get_viewport_rid()
	if not vp_rid.is_valid():
		return
	if _viewport_gpu_timing_enabled:
		if _tracked_viewport_rid.is_valid() and _tracked_viewport_rid != vp_rid:
			RenderingServer.viewport_set_measure_render_time(_tracked_viewport_rid, false)
		RenderingServer.viewport_set_measure_render_time(vp_rid, true)
		_tracked_viewport_rid = vp_rid
	else:
		_disable_tracked_viewport_timing()


func _disable_tracked_viewport_timing() -> void:
	if _tracked_viewport_rid.is_valid():
		RenderingServer.viewport_set_measure_render_time(_tracked_viewport_rid, false)
		_tracked_viewport_rid = RID()
