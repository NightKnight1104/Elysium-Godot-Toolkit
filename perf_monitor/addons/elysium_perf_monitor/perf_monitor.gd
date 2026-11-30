class_name ElysiumPerfMonitor
extends Node
## Standalone, bounded-memory performance monitor for Godot 4.
##
## Strictly separates four distinct measurement domains:
##   1. `frame_interval_metrics` (`monotonic_ticks_usec`): Real wall-clock
##      inter-frame intervals measured via `Time.get_ticks_usec()` across
##      consecutive active process frames (`Engine.get_process_frames()`),
##      unaffected by `Engine.time_scale` or `--fixed-fps` delta clamping.
##   2. `simulation_metrics` (`scene_tree_process_delta`): Engine simulation
##      `delta` passed to `_process(delta)`, `Engine.time_scale`, and cumulative
##      simulated seconds.
##   3. `engine_metrics` (`godot_performance_singleton`): CPU step processing
##      durations (`TIME_PROCESS`, `TIME_PHYSICS_PROCESS`), static memory,
##      ObjectDB counts, and active renderer statistics.
##   4. `gpu_metrics` (`rendering_server_viewport_gpu_timestamp`): Hardware GPU
##      viewport render time, reported ONLY when enabled on a supported
##      non-software GPU backend. Unavailable metrics are always `null`.
##      Godot reports `0.0` until the first timestamps of a newly measured
##      viewport are read back (observed: two frames) and the Compatibility
##      renderer never measures viewport times; both cases are `null` with an
##      explicit status, never a synthetic `0.0`.
##
## Slow-frame counter semantics:
##   - `window_counts` always reflects frames currently inside the rolling ring
##     buffer (`window_frames_evaluated`).
##   - `cumulative_counts` counts all recorded frames exceeding each threshold
##     within the current threshold epoch (`cumulative_frames_evaluated`).
##     Assigning a different threshold set starts a new cumulative epoch at 0
##     (re-assigning identical thresholds is a no-op).

const RingBufferScript = preload("res://addons/elysium_perf_monitor/perf_ring_buffer.gd")
const ExporterScript = preload("res://addons/elysium_perf_monitor/perf_exporter.gd")

const SCHEMA_VERSION: int = 2
const DEFAULT_WINDOW_SIZE: int = 300
const DEFAULT_SLOW_THRESHOLDS_MS: PackedFloat64Array = [16.6667, 33.3333]
# Frames after enabling measurement during which RenderingServer still returns
# the placeholder `0.0` (two frames observed with Vulkan/Lavapipe on 4.7.2; one
# extra frame of margin).
const VIEWPORT_TIMING_WARMUP_FRAMES: int = 3

# Shared reference counts (`RID -> int`) so multiple ElysiumPerfMonitor instances
# attached to the same Viewport never disable measurement while another active
# monitor still claims it.
static var _viewport_timing_refcounts: Dictionary = {}
# `RID -> Engine.get_frames_drawn()` when measurement was switched on, so the
# readback latency is honoured for every monitor sharing the viewport.
static var _viewport_timing_enabled_frame: Dictionary = {}

@export var autostart: bool = true
## When true, intervals spanning a SceneTree pause are discarded. When false,
## frames keep being recorded while the tree is paused. The monitor defaults to
## PROCESS_MODE_ALWAYS so this flag decides; with an inherited/pausable process
## mode Godot would skip `_process` during pauses and the flag had no effect.
@export var pause_when_tree_paused: bool = true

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
var _cumulative_threshold_frames: int = 0
var _threshold_epoch: int = 1
var _running: bool = false
var _total_frames_recorded: int = 0
var _rejected_samples: int = 0
var _last_tick_usec: int = -1
var _last_process_frame: int = -1
var _last_simulation_delta_ms: float = NAN
var _cumulative_simulation_time_sec: float = 0.0
var _viewport_gpu_timing_enabled: bool = false
var _claimed_viewport_rid: RID = RID()


func _init() -> void:
	_apply_thresholds(PackedFloat64Array(DEFAULT_SLOW_THRESHOLDS_MS), false)
	# Pause handling is explicit via pause_when_tree_paused (scene files may override).
	process_mode = Node.PROCESS_MODE_ALWAYS
	set_process(false)


func _enter_tree() -> void:
	_reset_frame_anchor()
	if _running:
		set_process(true)
		_sync_viewport_timing_registration()


func _ready() -> void:
	if autostart and not _running:
		start()
	else:
		_sync_viewport_timing_registration()


func _exit_tree() -> void:
	_reset_frame_anchor()
	_release_viewport_timing_claim()


func _notification(what: int) -> void:
	if what == NOTIFICATION_PREDELETE:
		_release_viewport_timing_claim()


func _process(delta: float) -> void:
	if not _running:
		return
	var tree: SceneTree = get_tree()
	if pause_when_tree_paused and tree != null and tree.paused:
		_reset_frame_anchor()
		return

	var now_usec: int = Time.get_ticks_usec()
	var cur_frame: int = Engine.get_process_frames()
	if (
		_last_tick_usec >= 0
		and cur_frame == _last_process_frame + 1
		and now_usec >= _last_tick_usec
	):
		var wall_interval_ms: float = float(now_usec - _last_tick_usec) / 1000.0
		if record_frame_time_ms(wall_interval_ms):
			if not is_nan(delta) and not is_inf(delta) and delta >= 0.0:
				_last_simulation_delta_ms = delta * 1000.0
				_cumulative_simulation_time_sec += delta
	_last_tick_usec = now_usec
	_last_process_frame = cur_frame


func start() -> void:
	if _running:
		_sync_viewport_timing_registration()
		return
	_running = true
	_reset_frame_anchor()
	set_process(true)
	_sync_viewport_timing_registration()


func stop() -> void:
	_running = false
	_reset_frame_anchor()
	set_process(false)
	_release_viewport_timing_claim()


func reset() -> void:
	_ring_buffer.clear()
	_total_frames_recorded = 0
	_rejected_samples = 0
	_cumulative_slow_counts.fill(0)
	_cumulative_threshold_frames = 0
	_last_simulation_delta_ms = NAN
	_cumulative_simulation_time_sec = 0.0
	_reset_frame_anchor()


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
	if validated == _thresholds_ms:
		return true
	_apply_thresholds(validated, true)
	return true


func record_frame_delta_sec(interval_sec: float) -> bool:
	if is_nan(interval_sec) or is_inf(interval_sec) or interval_sec < 0.0:
		_rejected_samples += 1
		return false
	return record_frame_time_ms(interval_sec * 1000.0)


func record_frame_time_ms(frame_time_ms: float) -> bool:
	if not _ring_buffer.push_sample_ms(frame_time_ms):
		_rejected_samples += 1
		return false
	_total_frames_recorded += 1
	_cumulative_threshold_frames += 1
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
	var interval_metrics: Dictionary = {
		"source": "monotonic_ticks_usec",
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

	var sim_delta_val: Variant = (
		null if is_nan(_last_simulation_delta_ms) else _last_simulation_delta_ms
	)
	var simulation_metrics: Dictionary = {
		"source": "scene_tree_process_delta",
		"engine_time_scale": Engine.time_scale,
		"physics_ticks_per_second": Engine.physics_ticks_per_second,
		"max_fps_cap": Engine.max_fps,
		"last_simulation_delta_ms": sim_delta_val,
		"cumulative_simulation_time_sec": _cumulative_simulation_time_sec,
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
		"frame_interval_metrics": interval_metrics,
		"simulation_metrics": simulation_metrics,
		"slow_frames":
		{
			"thresholds_ms": thresholds_arr,
			"window_counts": window_slow_arr,
			"window_frames_evaluated": _ring_buffer.get_count(),
			"cumulative_counts": cumulative_slow_arr,
			"cumulative_frames_evaluated": _cumulative_threshold_frames,
			"threshold_epoch": _threshold_epoch,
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


static func get_active_viewport_timing_refcount(viewport_rid: RID) -> int:
	if not viewport_rid.is_valid():
		return 0
	return int(_viewport_timing_refcounts.get(viewport_rid, 0))


func _reset_frame_anchor() -> void:
	_last_tick_usec = -1
	_last_process_frame = -1


func _set_viewport_gpu_timing_enabled(enabled: bool) -> void:
	if _viewport_gpu_timing_enabled == enabled:
		return
	_viewport_gpu_timing_enabled = enabled
	_sync_viewport_timing_registration()


func _apply_thresholds(sorted_thresholds: PackedFloat64Array, bump_epoch: bool) -> void:
	_thresholds_ms = sorted_thresholds
	_cumulative_slow_counts.resize(_thresholds_ms.size())
	_cumulative_slow_counts.fill(0)
	_cumulative_threshold_frames = 0
	if bump_epoch:
		_threshold_epoch += 1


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
	}


func _collect_viewport_timings(env: Dictionary) -> Dictionary:
	var result: Dictionary = {
		"render_cpu_ms": null,
		"render_gpu_raw_ms": null,
		"status": "viewport_gpu_timing_disabled",
	}
	var guard_status: String = _get_viewport_timing_guard_status(env)
	if not guard_status.is_empty():
		result["status"] = guard_status
		return result

	var vp: Viewport = get_viewport()
	if vp == null:
		result["status"] = "no_viewport_available"
		return result

	_sync_viewport_timing_registration()
	var vp_rid: RID = vp.get_viewport_rid()
	if not vp_rid.is_valid():
		result["status"] = "invalid_viewport_rid"
		return result

	if str(env["rendering_method"]) == "gl_compatibility":
		# The Compatibility renderer does not measure viewport render times; its
		# constant 0.0 is a placeholder, not a measurement.
		result["status"] = "compatibility_renderer_no_gpu_timestamps"
		return result

	var enabled_frame: int = int(
		_viewport_timing_enabled_frame.get(vp_rid, Engine.get_frames_drawn())
	)
	if Engine.get_frames_drawn() - enabled_frame < VIEWPORT_TIMING_WARMUP_FRAMES:
		result["status"] = "viewport_timing_warming_up"
		return result

	var cpu_ms: float = RenderingServer.viewport_get_measured_render_time_cpu(vp_rid)
	if _is_measured_duration(cpu_ms):
		result["render_cpu_ms"] = cpu_ms

	var gpu_ms: float = RenderingServer.viewport_get_measured_render_time_gpu(vp_rid)
	if _is_measured_duration(gpu_ms):
		result["render_gpu_raw_ms"] = gpu_ms
		result["status"] = "ok"
	else:
		result["status"] = "gpu_timestamp_unavailable"
	return result


static func _is_measured_duration(value_ms: float) -> bool:
	# Exactly 0.0 is RenderingServer's "no timestamp yet" placeholder.
	return not is_nan(value_ms) and not is_inf(value_ms) and value_ms > 0.0


func _get_viewport_timing_guard_status(env: Dictionary) -> String:
	if env["is_headless_or_dummy"]:
		return "headless_or_dummy_renderer"
	if not _viewport_gpu_timing_enabled:
		return "viewport_gpu_timing_disabled"
	if not _running:
		return "monitor_stopped"
	if not is_inside_tree():
		return "not_in_scene_tree"
	return ""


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
		"cpu_processing":
		{
			"process_step_ms": proc_sec * 1000.0 if proc_sec >= 0.0 else null,
			"physics_step_ms": phys_sec * 1000.0 if phys_sec >= 0.0 else null,
			"navigation_step_ms": nav_sec * 1000.0 if nav_sec >= 0.0 else null,
			"viewport_render_cpu_ms": viewport_timings["render_cpu_ms"],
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
		var sw_reason: String = "software_rasterizer_not_hardware_gpu" if status == "ok" else status
		return {
			"source": "rendering_server_viewport_gpu_timestamp",
			"available": false,
			"reason": sw_reason,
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
	var desired_rid: RID = RID()
	if (
		_running
		and _viewport_gpu_timing_enabled
		and is_inside_tree()
		and DisplayServer.get_name() != "headless"
	):
		var vp: Viewport = get_viewport()
		if vp != null:
			var cand_rid: RID = vp.get_viewport_rid()
			if cand_rid.is_valid():
				desired_rid = cand_rid

	if desired_rid == _claimed_viewport_rid:
		return

	_release_viewport_timing_claim()

	if desired_rid.is_valid():
		var prev_count: int = int(_viewport_timing_refcounts.get(desired_rid, 0))
		_viewport_timing_refcounts[desired_rid] = prev_count + 1
		if prev_count == 0:
			RenderingServer.viewport_set_measure_render_time(desired_rid, true)
			_viewport_timing_enabled_frame[desired_rid] = Engine.get_frames_drawn()
		_claimed_viewport_rid = desired_rid


func _release_viewport_timing_claim() -> void:
	if not _claimed_viewport_rid.is_valid():
		return
	var rid: RID = _claimed_viewport_rid
	_claimed_viewport_rid = RID()
	var current_count: int = int(_viewport_timing_refcounts.get(rid, 0))
	if current_count <= 1:
		_viewport_timing_refcounts.erase(rid)
		_viewport_timing_enabled_frame.erase(rid)
		RenderingServer.viewport_set_measure_render_time(rid, false)
	else:
		_viewport_timing_refcounts[rid] = current_count - 1
