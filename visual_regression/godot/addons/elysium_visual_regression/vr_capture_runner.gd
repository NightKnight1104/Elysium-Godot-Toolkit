extends Node
## Automated CLI batch runner for ElysiumVrCaptureRig.
##
## User CLI flags (after `--`):
##   --manifest=<path>         : Path to capture manifest JSON
##   --output-dir=<path>       : Output directory for PNGs, per-shot JSON, and summary
##   --expect-renderer=<str>   : Fail with exit code 2 if active renderer mismatches

const CaptureRigScript = preload("res://addons/elysium_visual_regression/vr_capture_rig.gd")

var _manifest_path: String = ""
var _output_dir: String = ""
var _expected_renderer: String = ""


func _ready() -> void:
	_parse_args()
	_execute_batch.call_deferred()


func _parse_args() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--manifest="):
			_manifest_path = arg.substr("--manifest=".length()).strip_edges()
		elif arg.begins_with("--output-dir="):
			_output_dir = arg.substr("--output-dir=".length()).strip_edges()
		elif arg.begins_with("--expect-renderer="):
			_expected_renderer = arg.substr("--expect-renderer=".length()).strip_edges()


func _load_shots_or_error() -> Dictionary:
	var renderer_err: String = CaptureRigScript.validate_active_renderer(_expected_renderer, false)
	if not renderer_err.is_empty():
		return {"ok": false, "error": renderer_err}
	if _manifest_path.is_empty() or _output_dir.is_empty():
		return {
			"ok": false, "error": "CLI capture requires --manifest=<path> and --output-dir=<path>."
		}
	if not FileAccess.file_exists(_manifest_path):
		return {"ok": false, "error": "Manifest file does not exist: " + _manifest_path}

	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(_manifest_path))
	if not (parsed is Dictionary) or not (parsed.get("shots") is Array):
		return {"ok": false, "error": "Invalid capture manifest JSON: expected 'shots' array."}
	var shots_in: Array = parsed["shots"]
	if shots_in.is_empty():
		return {"ok": false, "error": "Capture manifest contains zero shots."}
	return {"ok": true, "shots": shots_in}


func _fail_and_quit(msg: String, rig: Node = null) -> void:
	if rig != null and is_instance_valid(rig):
		if rig.get_parent() != null:
			rig.get_parent().remove_child(rig)
		rig.free()
	push_error(msg)
	get_tree().quit(2)


func _execute_batch() -> void:
	var loaded: Dictionary = _load_shots_or_error()
	if not bool(loaded["ok"]):
		_fail_and_quit(str(loaded["error"]))
		return

	var shots_in: Array = loaded["shots"]
	var rig: Node = CaptureRigScript.new()
	add_child(rig)

	var captured_records: Array[Dictionary] = []
	for item in shots_in:
		if not (item is Dictionary):
			_fail_and_quit("Invalid shot entry in manifest (expected Dictionary).", rig)
			return
		var res: Dictionary = await rig.capture_shot(item, _output_dir)
		if not bool(res.get("ok", false)):
			_fail_and_quit("Shot capture failed: " + str(res.get("error", "unknown")), rig)
			return
		captured_records.append(res)

	remove_child(rig)
	rig.free()
	await get_tree().process_frame

	var env: Dictionary = CaptureRigScript.collect_environment_info()
	var sum_path: String = _output_dir.path_join("capture_summary.json")
	var sf: FileAccess = FileAccess.open(sum_path, FileAccess.WRITE)
	if sf == null:
		_fail_and_quit("Failed to write capture_summary.json")
		return
	sf.store_string(
		(
			JSON.stringify(
				{"schema_version": 1, "environment": env, "shots": captured_records}, "\t"
			)
			+ "\n"
		)
	)
	sf.close()

	print(
		(
			"VR_CAPTURE_OK shots=%d renderer=%s/%s sw=%s"
			% [
				captured_records.size(),
				str(env["rendering_method"]),
				str(env["rendering_driver"]),
				str(env["is_software_renderer"]),
			]
		)
	)
	get_tree().quit(0)
