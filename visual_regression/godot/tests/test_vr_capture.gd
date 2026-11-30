extends SceneTree
## Deterministic GDScript unit and rendering verification suite for
## ElysiumVrCaptureRig (`headless_logic` vs `rendered_viewport` modes).

const CaptureRigScript = preload("res://addons/elysium_visual_regression/vr_capture_rig.gd")

var _passed: int = 0
var _failed: int = 0
var _expected_renderer: String = ""


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--expect-renderer="):
			_expected_renderer = arg.substr("--expect-renderer=".length()).strip_edges()
	_run.call_deferred()


func _check(condition: bool, label: String) -> void:
	if condition:
		_passed += 1
	else:
		_failed += 1
		push_error("VR_ASSERTION_FAILED: " + label)


func _run() -> void:
	var env: Dictionary = CaptureRigScript.collect_environment_info()
	_check(not str(env["engine_version"]).is_empty(), "env: engine_version populated")

	if _expected_renderer == "dummy":
		_check(bool(env["is_headless_or_dummy"]), "headless_logic: dummy renderer detected")
		var reject_msg: String = CaptureRigScript.validate_active_renderer("forward_plus", false)
		_check(
			not reject_msg.is_empty(),
			"headless_logic: rejects real-render expectation in dummy mode"
		)
		var allow_msg: String = CaptureRigScript.validate_active_renderer("dummy", true)
		_check(allow_msg.is_empty(), "headless_logic: allows explicit dummy logic mode")
		_test_graphics_profiles()
		await _test_headless_capture_guard()
	else:
		var err: String = CaptureRigScript.validate_active_renderer(_expected_renderer, false)
		_check(
			err.is_empty(),
			"rendered_viewport: active renderer matches '%s' (%s)" % [_expected_renderer, err]
		)
		var mismatch_err: String = CaptureRigScript.validate_active_renderer(
			"nonexistent_backend", false
		)
		_check(not mismatch_err.is_empty(), "rendered_viewport: mismatched renderer rejected")
		_test_graphics_profiles()
		await _test_live_subviewport_capture()

	_check(
		int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)) == 0,
		"cleanup: zero orphan nodes at exit"
	)
	print("VR_TEST_SUMMARY passed=%d failed=%d" % [_passed, _failed])
	quit(0 if _failed == 0 else 1)


func _test_graphics_profiles() -> void:
	var vp: SubViewport = SubViewport.new()
	var low: Dictionary = CaptureRigScript.apply_graphics_profile(vp, "low")
	_check(int(low["msaa_3d"]) == Viewport.MSAA_DISABLED, "profile low: MSAA disabled")
	_check(bool(low["use_taa"]) == false, "profile low: TAA disabled for determinism")

	var high: Dictionary = CaptureRigScript.apply_graphics_profile(vp, "high")
	_check(int(high["msaa_3d"]) == Viewport.MSAA_4X, "profile high: MSAA 4X")
	_check(int(high["positional_shadow_atlas_size"]) == 4096, "profile high: shadow atlas 4096")
	vp.free()


func _test_headless_capture_guard() -> void:
	var rig: Node = CaptureRigScript.new()
	root.add_child(rig)
	var res: Dictionary = await rig.capture_shot(
		{"id": "dummy_shot", "scene_path": "res://scenes/material_lighting_showcase.tscn"},
		OS.get_user_data_dir()
	)
	_check(
		bool(res.get("ok", true)) == false, "headless guard: refuses fake screenshot in dummy mode"
	)
	root.remove_child(rig)
	rig.free()
	await process_frame


func _test_live_subviewport_capture() -> void:
	var out_dir: String = OS.get_user_data_dir().path_join("vr_gdtest_out")
	var rig: Node = CaptureRigScript.new()
	root.add_child(rig)

	# 1. Invalid camera error handling
	var bad_cam: Dictionary = await (
		rig
		. capture_shot(
			{
				"id": "bad_cam",
				"scene_path": "res://scenes/material_lighting_showcase.tscn",
				"camera_name": "missing_camera",
			},
			out_dir
		)
	)
	_check(bool(bad_cam.get("ok", true)) == false, "error path: missing camera rejected cleanly")

	# 2. Opaque multi-camera capture + override camera + transparent RGBA capture
	var shot_a: Dictionary = await (
		rig
		. capture_shot(
			{
				"id": "showcase_overview",
				"scene_path": "res://scenes/material_lighting_showcase.tscn",
				"camera_name": "overview",
				"width": 320,
				"height": 180,
				"warmup_frames": 4,
			},
			out_dir
		)
	)
	_check(bool(shot_a.get("ok", false)), "capture: showcase_overview succeeded")
	_check(
		int(shot_a.get("width", 0)) == 320 and int(shot_a.get("height", 0)) == 180,
		"capture: exact 320x180 size"
	)

	var shot_rgba: Dictionary = await (
		rig
		. capture_shot(
			{
				"id": "lab_rgba",
				"scene_path": "res://scenes/shader_transparency_lab.tscn",
				"transparent_bg": true,
				"camera_spec":
				{
					"name": "custom_angle",
					"projection": "perspective",
					"position": [0.0, 1.6, 4.4],
					"look_at": [0.0, 1.2, 0.0],
					"fov": 50.0,
				},
				"width": 240,
				"height": 160,
				"warmup_frames": 4,
			},
			out_dir
		)
	)
	_check(bool(shot_rgba.get("ok", false)), "capture: override camera + transparent_bg succeeded")

	root.remove_child(rig)
	rig.free()
	await process_frame
