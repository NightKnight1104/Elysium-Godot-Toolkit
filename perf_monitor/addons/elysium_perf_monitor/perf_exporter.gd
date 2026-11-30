class_name ElysiumPerfExporter
extends RefCounted
## Stateless CSV and JSON serialization and file export helpers for
## ElysiumPerfMonitor snapshots and sample buffers.
##
## Unavailable metrics remain `null` in JSON and empty cells (`""`) in CSV;
## they are never coerced into synthetic zeros.

const CSV_COLUMNS: PackedStringArray = [
	"timestamp_utc",
	"schema_version",
	"engine_version",
	"display_server",
	"rendering_method",
	"rendering_driver",
	"video_adapter_name",
	"is_headless_or_dummy",
	"is_software_renderer",
	"running",
	"window_capacity",
	"window_sample_count",
	"total_frames_recorded",
	"rejected_samples",
	"current_fps",
	"average_fps",
	"current_frame_time_ms",
	"average_frame_time_ms",
	"min_frame_time_ms",
	"max_frame_time_ms",
	"p50_frame_time_ms",
	"p95_frame_time_ms",
	"p99_frame_time_ms",
	"engine_time_scale",
	"last_simulation_delta_ms",
	"cumulative_simulation_time_sec",
	"slow_frame_thresholds_ms",
	"slow_frames_window",
	"slow_frames_window_evaluated",
	"slow_frames_cumulative",
	"slow_frames_cumulative_evaluated",
	"slow_frames_threshold_epoch",
	"cpu_process_step_ms",
	"cpu_physics_step_ms",
	"cpu_navigation_step_ms",
	"viewport_render_cpu_ms",
	"memory_available",
	"memory_static_bytes",
	"memory_static_max_bytes",
	"memory_message_buffer_max_bytes",
	"object_count",
	"resource_count",
	"node_count",
	"orphan_node_count",
	"rendering_available",
	"render_objects_in_frame",
	"render_primitives_in_frame",
	"render_draw_calls_in_frame",
	"render_video_mem_bytes",
	"render_texture_mem_bytes",
	"render_buffer_mem_bytes",
	"gpu_available",
	"gpu_reason",
	"gpu_frame_time_ms",
]


static func snapshot_to_json(
	snapshot: Dictionary,
	include_samples: bool = false,
	ordered_samples_ms: PackedFloat64Array = PackedFloat64Array()
) -> String:
	if snapshot.is_empty():
		return ""
	var payload: Dictionary = _sanitize_variant(snapshot)
	if include_samples:
		var sample_list: Array[Variant] = []
		sample_list.resize(ordered_samples_ms.size())
		for i in range(ordered_samples_ms.size()):
			var v: float = ordered_samples_ms[i]
			sample_list[i] = null if (is_nan(v) or is_inf(v)) else v
		payload["window_samples_ms"] = sample_list
	return JSON.stringify(payload, "  ", true) + "\n"


static func snapshot_to_csv(snapshot: Dictionary) -> String:
	if snapshot.is_empty():
		return ""
	var list: Array[Dictionary] = [snapshot]
	return snapshots_to_csv(list)


static func snapshots_to_csv(snapshots: Array[Dictionary]) -> String:
	if snapshots.is_empty():
		return ""
	var lines: PackedStringArray = PackedStringArray()
	lines.append(",".join(CSV_COLUMNS))
	for snap in snapshots:
		if snap.is_empty():
			continue
		lines.append(_format_snapshot_csv_row(snap))
	if lines.size() <= 1:
		return ""
	return "\n".join(lines) + "\n"


static func samples_to_csv(ordered_samples_ms: PackedFloat64Array) -> String:
	var lines: PackedStringArray = PackedStringArray()
	lines.append("sample_index,frame_time_ms,instantaneous_fps")
	for i in range(ordered_samples_ms.size()):
		var ms: float = ordered_samples_ms[i]
		if is_nan(ms) or is_inf(ms) or ms < 0.0:
			lines.append("%d,," % i)
		elif ms > 0.0:
			lines.append("%d,%.6f,%.6f" % [i, ms, 1000.0 / ms])
		else:
			lines.append("%d,0.000000," % i)
	return "\n".join(lines) + "\n"


static func write_text_file(file_path: String, content: String) -> Error:
	var trimmed: String = file_path.strip_edges()
	if trimmed.is_empty():
		return ERR_INVALID_PARAMETER
	if content.is_empty():
		return ERR_INVALID_DATA
	var global_target: String = ProjectSettings.globalize_path(trimmed)
	if DirAccess.dir_exists_absolute(global_target):
		return ERR_FILE_BAD_PATH
	var handle: FileAccess = FileAccess.open(trimmed, FileAccess.WRITE)
	if handle == null:
		var err: Error = FileAccess.get_open_error()
		return err if err != OK else ERR_CANT_OPEN
	handle.store_string(content)
	handle.flush()
	var write_err: Error = handle.get_error()
	handle.close()
	return write_err


static func _format_snapshot_csv_row(snap: Dictionary) -> String:
	var env: Dictionary = snap.get("environment", {})
	var state: Dictionary = snap.get("monitor_state", {})
	var interval: Dictionary = snap.get("frame_interval_metrics", {})
	var sim: Dictionary = snap.get("simulation_metrics", {})
	var slow: Dictionary = snap.get("slow_frames", {})
	var eng: Dictionary = snap.get("engine_metrics", {})
	var cpu_proc: Dictionary = eng.get("cpu_processing", {})
	var mem: Dictionary = eng.get("memory", {})
	var obj: Dictionary = eng.get("objects", {})
	var rnd: Dictionary = eng.get("rendering", {})
	var gpu: Dictionary = snap.get("gpu_metrics", {})

	var cells: PackedStringArray = PackedStringArray(
		[
			_csv_text(snap.get("timestamp_utc", "")),
			_csv_scalar(snap.get("schema_version", null)),
			_csv_text(env.get("engine_version", "")),
			_csv_text(env.get("display_server", "")),
			_csv_text(env.get("rendering_method", "")),
			_csv_text(env.get("rendering_driver", "")),
			_csv_text(env.get("video_adapter_name", "")),
			_csv_scalar(env.get("is_headless_or_dummy", null)),
			_csv_scalar(env.get("is_software_renderer", null)),
			_csv_scalar(state.get("running", null)),
			_csv_scalar(state.get("window_capacity", null)),
			_csv_scalar(state.get("window_sample_count", null)),
			_csv_scalar(state.get("total_frames_recorded", null)),
			_csv_scalar(state.get("rejected_samples", null)),
			_csv_float(interval.get("current_fps", null)),
			_csv_float(interval.get("average_fps", null)),
			_csv_float(interval.get("current_frame_time_ms", null)),
			_csv_float(interval.get("average_frame_time_ms", null)),
			_csv_float(interval.get("min_frame_time_ms", null)),
			_csv_float(interval.get("max_frame_time_ms", null)),
			_csv_float(interval.get("p50_frame_time_ms", null)),
			_csv_float(interval.get("p95_frame_time_ms", null)),
			_csv_float(interval.get("p99_frame_time_ms", null)),
			_csv_float(sim.get("engine_time_scale", null)),
			_csv_float(sim.get("last_simulation_delta_ms", null)),
			_csv_float(sim.get("cumulative_simulation_time_sec", null)),
			_csv_array(slow.get("thresholds_ms", [])),
			_csv_array(slow.get("window_counts", [])),
			_csv_scalar(slow.get("window_frames_evaluated", null)),
			_csv_array(slow.get("cumulative_counts", [])),
			_csv_scalar(slow.get("cumulative_frames_evaluated", null)),
			_csv_scalar(slow.get("threshold_epoch", null)),
			_csv_float(cpu_proc.get("process_step_ms", null)),
			_csv_float(cpu_proc.get("physics_step_ms", null)),
			_csv_float(cpu_proc.get("navigation_step_ms", null)),
			_csv_float(cpu_proc.get("viewport_render_cpu_ms", null)),
			_csv_scalar(mem.get("available", null)),
			_csv_scalar(mem.get("static_bytes", null)),
			_csv_scalar(mem.get("static_max_bytes", null)),
			_csv_scalar(mem.get("message_buffer_max_bytes", null)),
			_csv_scalar(obj.get("object_count", null)),
			_csv_scalar(obj.get("resource_count", null)),
			_csv_scalar(obj.get("node_count", null)),
			_csv_scalar(obj.get("orphan_node_count", null)),
			_csv_scalar(rnd.get("available", null)),
			_csv_scalar(rnd.get("total_objects_in_frame", null)),
			_csv_scalar(rnd.get("total_primitives_in_frame", null)),
			_csv_scalar(rnd.get("total_draw_calls_in_frame", null)),
			_csv_scalar(rnd.get("video_mem_used_bytes", null)),
			_csv_scalar(rnd.get("texture_mem_used_bytes", null)),
			_csv_scalar(rnd.get("buffer_mem_used_bytes", null)),
			_csv_scalar(gpu.get("available", null)),
			_csv_text(gpu.get("reason", "")),
			_csv_float(gpu.get("gpu_frame_time_ms", null)),
		]
	)
	return ",".join(cells)


static func _csv_scalar(value: Variant) -> String:
	if value == null:
		return ""
	if typeof(value) == TYPE_BOOL:
		return "true" if bool(value) else "false"
	if typeof(value) == TYPE_INT:
		return str(int(value))
	if typeof(value) == TYPE_FLOAT:
		return _csv_float(value)
	return _csv_text(str(value))


static func _csv_float(value: Variant) -> String:
	if value == null:
		return ""
	var num: float = float(value)
	if is_nan(num) or is_inf(num):
		return ""
	return "%.6f" % num


static func _csv_array(values: Variant) -> String:
	if values == null or typeof(values) != TYPE_ARRAY:
		return ""
	var arr: Array = values
	if arr.is_empty():
		return ""
	var parts: PackedStringArray = PackedStringArray()
	for item in arr:
		if typeof(item) == TYPE_FLOAT:
			parts.append("%.4f" % float(item))
		else:
			parts.append(str(item))
	return _csv_text(";".join(parts))


static func _csv_text(raw: Variant) -> String:
	if raw == null:
		return ""
	var text: String = str(raw)
	if text.is_empty():
		return ""
	# Guard against spreadsheet formula injection on untrusted adapter/text strings.
	var first_char: String = text.substr(0, 1)
	if first_char == "=" or first_char == "+" or first_char == "-" or first_char == "@":
		text = "'" + text
	if (
		text.contains(",")
		or text.contains('"')
		or text.contains("\n")
		or text.contains("\r")
		or text.contains(";")
	):
		return '"' + text.replace('"', '""') + '"'
	return text


static func _sanitize_variant(value: Variant) -> Variant:
	var t: int = typeof(value)
	if t == TYPE_FLOAT:
		var f: float = float(value)
		return null if (is_nan(f) or is_inf(f)) else f
	if t == TYPE_DICTIONARY:
		var src: Dictionary = value
		var out: Dictionary = {}
		for k in src.keys():
			out[str(k)] = _sanitize_variant(src[k])
		return out
	if t == TYPE_ARRAY:
		var arr: Array = value
		var out_arr: Array = []
		out_arr.resize(arr.size())
		for i in range(arr.size()):
			out_arr[i] = _sanitize_variant(arr[i])
		return out_arr
	return value
