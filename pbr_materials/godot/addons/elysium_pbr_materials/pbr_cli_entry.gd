extends Node
## CLI entrypoint for building `.tres` PBR materials and rendering optional studio previews.

const BuilderScript = preload("res://addons/elysium_pbr_materials/pbr_material_builder.gd")
const StudioScene = preload("res://scenes/pbr_preview_studio.tscn")

var _spec_path: String = ""
var _output_dir: String = ""
var _expected_renderer: String = ""
var _render_preview: bool = false


func _ready() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--spec="):
			_spec_path = arg.substr("--spec=".length()).strip_edges()
		elif arg.begins_with("--output-dir="):
			_output_dir = arg.substr("--output-dir=".length()).strip_edges()
		elif arg.begins_with("--expect-renderer="):
			_expected_renderer = arg.substr("--expect-renderer=".length()).strip_edges()
		elif arg == "--render-preview":
			_render_preview = true
	_execute.call_deferred()


func _abort(msg: String) -> void:
	push_error(msg)
	get_tree().quit(2)


func _load_and_build_material() -> Dictionary:
	var rnd_err: String = BuilderScript.validate_renderer_expectation(
		_expected_renderer, _render_preview
	)
	if not rnd_err.is_empty():
		return {"ok": false, "error": rnd_err}
	if _spec_path.is_empty() or _output_dir.is_empty() or not FileAccess.file_exists(_spec_path):
		return {"ok": false, "error": "Missing or unreadable --spec / --output-dir."}

	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(_spec_path))
	if not (parsed is Dictionary):
		return {"ok": false, "error": "Invalid material build spec JSON."}

	var spec: Dictionary = parsed
	var mat_name: String = str(spec.get("material_name", "material"))
	var stage_res_base: String = str(spec.get("stage_res_base", "res://"))
	var build_res: Dictionary = BuilderScript.build_material_from_spec(spec, stage_res_base)
	if not bool(build_res["ok"]):
		return build_res

	var tres_file: String = mat_name + ".tres"
	var verify_res: Dictionary = BuilderScript.save_and_verify_tres(
		build_res["material"], stage_res_base.rstrip("/") + "/" + tres_file
	)
	if not bool(verify_res["ok"]):
		return verify_res
	return {
		"ok": true,
		"material_name": mat_name,
		"material_class": build_res["material_class"],
		"tres_file": tres_file,
		"reloaded": verify_res["reloaded"],
	}


func _execute() -> void:
	var built: Dictionary = _load_and_build_material()
	if not bool(built["ok"]):
		_abort(str(built["error"]))
		return

	var mat_name: String = str(built["material_name"])
	var build_res: Dictionary = {"material_class": built["material_class"]}
	var tres_file: String = str(built["tres_file"])
	var reloaded_mat: BaseMaterial3D = built["reloaded"]
	var previews: Array[Dictionary] = []
	if _render_preview:
		previews = await _capture_studio_previews(reloaded_mat, mat_name)
		if previews.is_empty():
			_abort("Failed to capture studio preview PNGs.")
			return

	var env: Dictionary = BuilderScript.collect_environment_info()
	var out_json: String = _output_dir.path_join("godot_material_result.json")
	var f: FileAccess = FileAccess.open(out_json, FileAccess.WRITE)
	if f == null:
		_abort("Cannot open godot_material_result.json for writing.")
		return
	(
		f
		. store_string(
			(
				(
					JSON
					. stringify(
						{
							"schema_version": 1,
							"material_name": mat_name,
							"material_class": build_res["material_class"],
							"tres_file": tres_file,
							"reload_verified": true,
							"environment": env,
							"previews": previews,
						},
						"\t"
					)
				)
				+ "\n"
			)
		)
	)
	f.close()

	var mode_label: String = "rendered_preview" if _render_preview else "headless_logic"
	print(
		(
			"PBR_GODOT_OK mode=%s materials=1 renderer=%s/%s"
			% [mode_label, str(env["rendering_method"]), str(env["rendering_driver"])]
		)
	)
	get_tree().quit(0)


func _capture_studio_previews(mat: BaseMaterial3D, mat_name: String) -> Array[Dictionary]:
	var vp: SubViewport = SubViewport.new()
	vp.size = Vector2i(480, 270)
	vp.own_world_3d = true
	vp.use_taa = false
	vp.msaa_3d = Viewport.MSAA_2X
	vp.render_target_clear_mode = SubViewport.CLEAR_MODE_ALWAYS
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	add_child(vp)

	var studio: Node3D = StudioScene.instantiate()
	studio.call("set_preview_material", mat)
	vp.add_child(studio)

	var results: Array[Dictionary] = []
	for cam_name in ["hero_turntable", "normal_comparison"]:
		studio.call("activate_camera", cam_name)
		for _i in range(6):
			await RenderingServer.frame_post_draw
		var img: Image = vp.get_texture().get_image()
		if img == null or img.is_empty():
			remove_child(vp)
			vp.free()
			return []
		img.convert(Image.FORMAT_RGB8)
		var fname: String = "%s_%s.png" % [mat_name, cam_name]
		if img.save_png(_output_dir.path_join(fname)) != OK:
			remove_child(vp)
			vp.free()
			return []
		results.append({"camera": cam_name, "file": fname})

	remove_child(vp)
	vp.free()
	await get_tree().process_frame
	return results
