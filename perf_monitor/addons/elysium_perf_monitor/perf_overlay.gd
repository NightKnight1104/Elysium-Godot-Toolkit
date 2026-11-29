class_name ElysiumPerfOverlay
extends CanvasLayer
## Optional, non-interactive debug HUD for ElysiumPerfMonitor.
##
## Uses a `WeakRef` + `is_instance_valid()` guard so freeing a bound monitor
## never causes dangling-object errors, and throttles HUD text refreshes via
## `Time.get_ticks_usec()` so `Engine.time_scale = 0` never stalls UI updates.

@export var monitor_path: NodePath = NodePath("")
@export_range(0.05, 5.0, 0.05) var refresh_interval_sec: float = 0.25

var _monitor_ref: WeakRef = null
var _panel: PanelContainer = null
var _label: Label = null
var _last_refresh_usec: int = -1


func _init() -> void:
	layer = 100


func _ready() -> void:
	_build_ui()
	if get_monitor() == null and not monitor_path.is_empty():
		var candidate: Node = get_node_or_null(monitor_path)
		if candidate != null and is_instance_valid(candidate):
			set_monitor(candidate)
	refresh_now()


func _exit_tree() -> void:
	_monitor_ref = null


func _process(_delta: float) -> void:
	if not visible:
		return
	var now_usec: int = Time.get_ticks_usec()
	var interval_usec: int = maxi(int(refresh_interval_sec * 1000000.0), 1000)
	if _last_refresh_usec < 0 or (now_usec - _last_refresh_usec) >= interval_usec:
		_last_refresh_usec = now_usec
		refresh_now()


func set_monitor(monitor_node: Variant) -> void:
	if monitor_node != null and is_instance_valid(monitor_node) and monitor_node is Node:
		_monitor_ref = weakref(monitor_node)
	else:
		_monitor_ref = null
	if is_inside_tree():
		refresh_now()


func get_monitor() -> Node:
	if _monitor_ref == null:
		return null
	var target: Variant = _monitor_ref.get_ref()
	if target == null or not is_instance_valid(target):
		_monitor_ref = null
		return null
	return target as Node


func get_overlay_text() -> String:
	return _label.text if _label != null else ""


func refresh_now() -> void:
	if _label == null:
		return
	var monitor: Node = get_monitor()
	if monitor == null or not monitor.has_method("get_snapshot"):
		_label.text = "Elysium Perf Monitor\nStatus: no monitor bound"
		return

	var snap: Dictionary = monitor.get_snapshot()
	_label.text = format_snapshot_text(snap)
	_last_refresh_usec = Time.get_ticks_usec()


static func format_snapshot_text(snap: Dictionary) -> String:
	if snap.is_empty():
		return "Elysium Perf Monitor\nStatus: empty snapshot"

	var state: Dictionary = snap.get("monitor_state", {})
	var env: Dictionary = snap.get("environment", {})
	var interval: Dictionary = snap.get("frame_interval_metrics", {})
	var sim: Dictionary = snap.get("simulation_metrics", {})
	var slow: Dictionary = snap.get("slow_frames", {})
	var eng: Dictionary = snap.get("engine_metrics", {})
	var cpu_proc: Dictionary = eng.get("cpu_processing", {})
	var mem: Dictionary = eng.get("memory", {})
	var rnd: Dictionary = eng.get("rendering", {})
	var gpu: Dictionary = snap.get("gpu_metrics", {})

	var status_str: String = "RUNNING" if bool(state.get("running", false)) else "STOPPED"
	var win_str: String = (
		"%d/%d" % [int(state.get("window_sample_count", 0)), int(state.get("window_capacity", 0))]
	)

	var lines: PackedStringArray = PackedStringArray()
	lines.append("Elysium Perf Monitor [%s] (window %s)" % [status_str, win_str])
	lines.append(
		(
			"Backend: %s / %s"
			% [str(env.get("rendering_method", "?")), str(env.get("display_server", "?"))]
		)
	)

	if bool(interval.get("has_samples", false)):
		(
			lines
			. append(
				(
					"Wall FPS (monotonic): %s cur | %s avg"
					% [
						_fmt_num(interval.get("current_fps"), "%.1f"),
						_fmt_num(interval.get("average_fps"), "%.1f"),
					]
				)
			)
		)
		(
			lines
			. append(
				(
					"Wall Frame (ms): %s cur | %s avg | %s..%s"
					% [
						_fmt_num(interval.get("current_frame_time_ms"), "%.2f"),
						_fmt_num(interval.get("average_frame_time_ms"), "%.2f"),
						_fmt_num(interval.get("min_frame_time_ms"), "%.2f"),
						_fmt_num(interval.get("max_frame_time_ms"), "%.2f"),
					]
				)
			)
		)
		(
			lines
			. append(
				(
					"Wall Percentiles (ms): P50 %s | P95 %s | P99 %s"
					% [
						_fmt_num(interval.get("p50_frame_time_ms"), "%.2f"),
						_fmt_num(interval.get("p95_frame_time_ms"), "%.2f"),
						_fmt_num(interval.get("p99_frame_time_ms"), "%.2f"),
					]
				)
			)
		)
	else:
		lines.append("Wall Frame (monotonic): no samples recorded")

	(
		lines
		. append(
			(
				"Sim Delta: %s ms (scale %.2fx) | CPU Step: %s ms"
				% [
					_fmt_num(sim.get("last_simulation_delta_ms"), "%.2f"),
					float(sim.get("engine_time_scale", 1.0)),
					_fmt_num(cpu_proc.get("process_step_ms"), "%.2f"),
				]
			)
		)
	)

	var thresholds: Array = slow.get("thresholds_ms", [])
	var win_counts: Array = slow.get("window_counts", [])
	if not thresholds.is_empty() and thresholds.size() == win_counts.size():
		var parts: PackedStringArray = PackedStringArray()
		for i in range(thresholds.size()):
			parts.append(">%.1fms: %d" % [float(thresholds[i]), int(win_counts[i])])
		lines.append("Slow Frames (window): " + ", ".join(parts))

	if bool(mem.get("available", false)):
		var mb: float = float(mem.get("static_bytes", 0)) / (1024.0 * 1024.0)
		lines.append("Engine Static RAM: %.2f MiB" % mb)
	else:
		lines.append("Engine Static RAM: unavailable (%s)" % str(mem.get("reason", "n/a")))

	if bool(rnd.get("available", false)):
		var draw_calls: int = int(rnd.get("total_draw_calls_in_frame", 0))
		var prims: int = int(rnd.get("total_primitives_in_frame", 0))
		var tag: String = " [SW]" if bool(env.get("is_software_renderer", false)) else ""
		lines.append("Engine Render%s: %d draws | %d prims" % [tag, draw_calls, prims])
	else:
		lines.append("Engine Render: unavailable (%s)" % str(rnd.get("reason", "n/a")))

	if bool(gpu.get("available", false)):
		lines.append("Hardware GPU Frame: %s ms" % _fmt_num(gpu.get("gpu_frame_time_ms"), "%.2f"))
	else:
		lines.append("Hardware GPU Frame: unavailable (%s)" % str(gpu.get("reason", "n/a")))

	return "\n".join(lines)


static func _fmt_num(val: Variant, pattern: String) -> String:
	if val == null:
		return "n/a"
	var f: float = float(val)
	if is_nan(f) or is_inf(f):
		return "n/a"
	return pattern % f


func _build_ui() -> void:
	if _panel != null:
		return
	_panel = PanelContainer.new()
	_panel.name = "PerfOverlayPanel"
	_panel.position = Vector2(12.0, 12.0)
	_panel.mouse_filter = Control.MOUSE_FILTER_IGNORE

	var style: StyleBoxFlat = StyleBoxFlat.new()
	style.bg_color = Color(0.06, 0.08, 0.12, 0.84)
	style.border_color = Color(0.28, 0.52, 0.78, 0.90)
	style.set_border_width_all(1)
	style.set_corner_radius_all(4)
	_panel.add_theme_stylebox_override("panel", style)

	var margin: MarginContainer = MarginContainer.new()
	margin.mouse_filter = Control.MOUSE_FILTER_IGNORE
	margin.add_theme_constant_override("margin_left", 10)
	margin.add_theme_constant_override("margin_top", 8)
	margin.add_theme_constant_override("margin_right", 10)
	margin.add_theme_constant_override("margin_bottom", 8)
	_panel.add_child(margin)

	_label = Label.new()
	_label.name = "PerfOverlayLabel"
	_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_label.add_theme_color_override("font_color", Color(0.92, 0.96, 1.0, 1.0))
	_label.add_theme_font_size_override("font_size", 13)
	margin.add_child(_label)

	add_child(_panel)
