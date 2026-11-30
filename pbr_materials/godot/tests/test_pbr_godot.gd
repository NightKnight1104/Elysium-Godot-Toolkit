extends SceneTree
## Deterministic GDScript unit and rendering suite for ElysiumPbrMaterialBuilder
## and PbrPreviewStudio (`headless_logic` vs `rendered_preview`).

const BuilderScript = preload("res://addons/elysium_pbr_materials/pbr_material_builder.gd")
const StudioScene = preload("res://scenes/pbr_preview_studio.tscn")

var _passed: int = 0
var _failed: int = 0
var _expected_renderer: String = ""


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--expect-renderer="):
			_expected_renderer = arg.substr("--expect-renderer=".length()).strip_edges()
	_run.call_deferred()


func _check(cond: bool, label: String) -> void:
	if cond:
		_passed += 1
	else:
		_failed += 1
		push_error("PBR_ASSERTION_FAILED: " + label)


func _run() -> void:
	var is_dummy_mode: bool = _expected_renderer == "dummy"
	var rnd_err: String = BuilderScript.validate_renderer_expectation(
		_expected_renderer, not is_dummy_mode
	)
	_check(
		rnd_err.is_empty(), "renderer validation matches '%s' (%s)" % [_expected_renderer, rnd_err]
	)

	_test_standard_and_orm_tres_roundtrip()
	if not is_dummy_mode:
		await _test_rendered_studio_preview()

	_check(
		int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)) == 0,
		"zero orphan nodes at exit"
	)
	print("PBR_TEST_SUMMARY passed=%d failed=%d" % [_passed, _failed])
	quit(0 if _failed == 0 else 1)


func _write_synthetic_textures(tex_dir: String) -> void:
	DirAccess.make_dir_recursive_absolute(tex_dir)
	var alb: Image = Image.create_empty(32, 32, false, Image.FORMAT_RGBA8)
	var orm: Image = Image.create_empty(32, 32, false, Image.FORMAT_RGB8)
	var nrm: Image = Image.create_empty(32, 32, false, Image.FORMAT_RGB8)
	var hgt: Image = Image.create_empty(32, 32, false, Image.FORMAT_L8)
	for y in range(32):
		for x in range(32):
			alb.set_pixel(x, y, Color(0.8, 0.4, 0.2, 0.75))
			orm.set_pixel(x, y, Color(0.95, 0.35, 1.0))  # R=AO, G=Roughness, B=Metallic
			nrm.set_pixel(x, y, Color(0.5, 0.5, 1.0))
			hgt.set_pixel(x, y, Color(0.5, 0.5, 0.5))
	alb.save_png(tex_dir.path_join("alb.png"))
	orm.save_png(tex_dir.path_join("orm.png"))
	nrm.save_png(tex_dir.path_join("nrm.png"))
	hgt.save_png(tex_dir.path_join("hgt.png"))


func _test_standard_and_orm_tres_roundtrip() -> void:
	var work_dir: String = "user://pbr_unit"
	var abs_work: String = ProjectSettings.globalize_path(work_dir)
	_write_synthetic_textures(abs_work)

	var orm_spec: Dictionary = {
		"material_name": "synth_orm",
		"material_type": "ORMMaterial3D",
		"has_transparency": true,
		"textures":
		{"albedo": "alb.png", "orm": "orm.png", "normal": "nrm.png", "height": "hgt.png"},
		"parameters": {"normal_scale": 1.25, "uv1_scale": [2.0, 2.0, 1.0], "texture_repeat": true},
	}
	var res_orm: Dictionary = BuilderScript.build_material_from_spec(orm_spec, work_dir)
	_check(bool(res_orm["ok"]), "ORMMaterial3D built cleanly")
	var orm_mat: ORMMaterial3D = res_orm["material"]
	_check(orm_mat != null and orm_mat.orm_texture != null, "ORMMaterial3D orm_texture assigned")
	_check(
		orm_mat.ao_enabled and orm_mat.normal_enabled and orm_mat.heightmap_enabled,
		"ORM detail flags enabled"
	)
	_check(orm_mat.transparency == BaseMaterial3D.TRANSPARENCY_ALPHA, "ORM auto alpha transparency")

	var save_orm: Dictionary = BuilderScript.save_and_verify_tres(
		orm_mat, work_dir + "/synth_orm.tres"
	)
	_check(bool(save_orm["ok"]), "ORMMaterial3D .tres saved and reloaded cleanly")

	var std_spec: Dictionary = {
		"material_name": "synth_std",
		"material_type": "StandardMaterial3D",
		"textures":
		{"albedo": "alb.png", "orm": "orm.png", "normal": "nrm.png", "emission": "hgt.png"},
		"parameters": {"transparency_mode": "alpha_scissor", "alpha_scissor_threshold": 0.4},
	}
	var res_std: Dictionary = BuilderScript.build_material_from_spec(std_spec, work_dir)
	_check(bool(res_std["ok"]), "StandardMaterial3D built cleanly")
	var std_mat: StandardMaterial3D = res_std["material"]
	_check(
		(
			std_mat.emission_enabled
			and std_mat.emission_operator == BaseMaterial3D.EMISSION_OP_MULTIPLY
			and std_mat.emission == Color(1.0, 1.0, 1.0, 1.0)
		),
		"emission map is multiplied by white (texture * energy), not added to it"
	)
	_check(
		(
			std_mat.ao_texture_channel == BaseMaterial3D.TEXTURE_CHANNEL_RED
			and std_mat.roughness_texture_channel == BaseMaterial3D.TEXTURE_CHANNEL_GREEN
			and std_mat.metallic_texture_channel == BaseMaterial3D.TEXTURE_CHANNEL_BLUE
		),
		"StandardMaterial3D maps R=AO, G=Roughness, B=Metallic channels"
	)
	_check(
		std_mat.transparency == BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR,
		"StandardMaterial3D alpha_scissor configured"
	)
	var save_std: Dictionary = BuilderScript.save_and_verify_tres(
		std_mat, work_dir + "/synth_std.tres"
	)
	_check(bool(save_std["ok"]), "StandardMaterial3D .tres saved and reloaded cleanly")


func _test_rendered_studio_preview() -> void:
	var vp: SubViewport = SubViewport.new()
	vp.size = Vector2i(320, 180)
	vp.own_world_3d = true
	vp.use_taa = false
	vp.render_target_clear_mode = SubViewport.CLEAR_MODE_ALWAYS
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(vp)

	var studio: Node3D = StudioScene.instantiate()
	vp.add_child(studio)
	_check(
		bool(studio.call("activate_camera", "hero_turntable")), "studio activates hero_turntable"
	)
	for _i in range(5):
		await RenderingServer.frame_post_draw

	var img: Image = vp.get_texture().get_image()
	_check(
		img != null and not img.is_empty() and img.get_width() == 320 and img.get_height() == 180,
		"rendered studio produces non-empty 320x180 image"
	)
	root.remove_child(vp)
	vp.free()
	await process_frame
