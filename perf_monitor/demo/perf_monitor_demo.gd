extends Node2D
## Standalone interactive and CLI-automatable demo scene for ElysiumPerfMonitor.
##
## Keyboard controls (interactive mode):
##   Space : Toggle monitor start / stop
##   R     : Reset recorded window and counters
##   O     : Toggle debug overlay visibility
##   J     : Save JSON snapshot to user://perf_snapshot.json
##   C     : Save CSV snapshot to user://perf_snapshot.csv
##
## User CLI arguments (after `--`):
##   --auto-quit-frames=<int> : Quit automatically after N rendered frames
##   --export-json=<path>     : Write final snapshot JSON before quitting
##   --export-csv=<path>      : Write final snapshot CSV before quitting
##   --screenshot=<path>      : Save viewport PNG before quitting (non-headless)
##   --enable-gpu-timing      : Opt into viewport render-time measurement
##   --expect-renderer=<str>  : Fail with exit code 2 if active renderer mismatches

const BAR_COUNT: int = 24

var _phase: float = 0.0
var _frame_counter: int = 0
var _auto_quit_frames: int = 0
var _export_json_path: String = ""
var _export_csv_path: String = ""
var _screenshot_path: String = ""
var _expected_renderer: String = ""

@onready var _monitor: Node = $PerfMonitor
@onready var _overlay: CanvasLayer = $PerfOverlay


func _ready() -> void:
	_parse_cli_args()
	_overlay.set_monitor(_monitor)
	_overlay.refresh_now()


func _process(delta: float) -> void:
	_phase += delta * 2.2
	_frame_counter += 1
	queue_redraw()

	if _auto_quit_frames > 0 and _frame_counter >= _auto_quit_frames:
		_finish_automated_run()


func _unhandled_input(event: InputEvent) -> void:
	if not (event is InputEventKey):
		return
	var key_event: InputEventKey = event
	if not key_event.pressed or key_event.echo:
		return
	match key_event.keycode:
		KEY_SPACE:
			if _monitor.is_running():
				_monitor.stop()
			else:
				_monitor.start()
			_overlay.refresh_now()
		KEY_R:
			_monitor.reset()
			_overlay.refresh_now()
		KEY_O:
			_overlay.visible = not _overlay.visible
		KEY_J:
			_monitor.save_json("user://perf_snapshot.json", true)
		KEY_C:
			_monitor.save_csv("user://perf_snapshot.csv")


func _draw() -> void:
	var vp_size: Vector2 = get_viewport_rect().size
	draw_rect(Rect2(Vector2.ZERO, vp_size), Color(0.09, 0.11, 0.15, 1.0), true)

	var base_y: float = vp_size.y * 0.68
	var usable_w: float = maxf(vp_size.x - 160.0, 240.0)
	var bar_w: float = (usable_w / float(BAR_COUNT)) * 0.72
	var step_x: float = usable_w / float(BAR_COUNT)

	for i in range(BAR_COUNT):
		var t: float = float(i) / float(BAR_COUNT)
		var wave: float = sin(_phase + float(i) * 0.38) * 0.5 + 0.5
		var height: float = 40.0 + wave * 180.0
		var x: float = 80.0 + float(i) * step_x
		var rect: Rect2 = Rect2(Vector2(x, base_y - height), Vector2(bar_w, height))
		var col: Color = Color.from_hsv(0.55 + t * 0.25, 0.68, 0.88, 1.0)
		draw_rect(rect, col, true)


func _parse_cli_args() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--auto-quit-frames="):
			_auto_quit_frames = maxi(int(arg.get_slice("=", 1)), 1)
		elif arg.begins_with("--export-json="):
			_export_json_path = arg.substr("--export-json=".length())
		elif arg.begins_with("--export-csv="):
			_export_csv_path = arg.substr("--export-csv=".length())
		elif arg.begins_with("--screenshot="):
			_screenshot_path = arg.substr("--screenshot=".length())
		elif arg.begins_with("--expect-renderer="):
			_expected_renderer = arg.substr("--expect-renderer=".length())
		elif arg == "--enable-gpu-timing":
			_monitor.enable_viewport_gpu_timing = true


func _finish_automated_run() -> void:
	set_process(false)
	_overlay.refresh_now()
	var exit_code: int = 0

	if not _export_json_path.is_empty():
		var json_err: Error = _monitor.save_json(_export_json_path, true)
		if json_err != OK:
			push_error("Failed to export JSON snapshot (%d): %s" % [json_err, _export_json_path])
			exit_code = 2

	if not _export_csv_path.is_empty():
		var csv_err: Error = _monitor.save_csv(_export_csv_path)
		if csv_err != OK:
			push_error("Failed to export CSV snapshot (%d): %s" % [csv_err, _export_csv_path])
			exit_code = 2

	if not _screenshot_path.is_empty() and DisplayServer.get_name() != "headless":
		await RenderingServer.frame_post_draw
		var img: Image = get_viewport().get_texture().get_image()
		if img == null or img.is_empty():
			push_error("Captured viewport image was empty.")
			exit_code = 2
		else:
			var png_err: Error = img.save_png(_screenshot_path)
			if png_err != OK:
				push_error("Failed to save screenshot (%d): %s" % [png_err, _screenshot_path])
				exit_code = 2

	var snap: Dictionary = _monitor.get_snapshot()
	var env: Dictionary = snap["environment"]
	var state: Dictionary = snap["monitor_state"]
	var active_renderer: String = str(env["rendering_method"])
	if not _expected_renderer.is_empty() and active_renderer != _expected_renderer:
		push_error(
			(
				"Renderer fallback or mismatch detected: expected '%s', got '%s' (driver '%s')."
				% [_expected_renderer, active_renderer, str(env["rendering_driver"])]
			)
		)
		exit_code = 2
	print(
		(
			"DEMO_OK frames=%d samples=%d backend=%s/%s sw=%s"
			% [
				_frame_counter,
				int(state["window_sample_count"]),
				active_renderer,
				str(env["display_server"]),
				str(env["is_software_renderer"]),
			]
		)
	)
	get_tree().quit(exit_code)
