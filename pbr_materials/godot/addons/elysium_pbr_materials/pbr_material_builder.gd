class_name ElysiumPbrMaterialBuilder
extends RefCounted
## Builds, saves, and reload-verifies Godot 4 `StandardMaterial3D` and `ORMMaterial3D`
## `.tres` resources from prepared PBR material specifications.


static func collect_environment_info() -> Dictionary:
	var ver: Dictionary = Engine.get_version_info()
	var display_srv: String = DisplayServer.get_name()
	var raw_method: String = RenderingServer.get_current_rendering_method()
	var raw_driver: String = RenderingServer.get_current_rendering_driver_name()
	var adapter_name: String = RenderingServer.get_video_adapter_name()
	var adapter_type: int = RenderingServer.get_video_adapter_type()

	var is_dummy: bool = (
		display_srv == "headless"
		or raw_method == "dummy"
		or raw_driver == "dummy"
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
		"engine_version": str(ver.get("string", "")),
		"engine_build_hash": str(ver.get("hash", "")),
		"os_name": OS.get_name(),
		"display_server": display_srv,
		"rendering_method": "dummy" if is_dummy else raw_method,
		"rendering_driver": "dummy" if is_dummy else raw_driver,
		"video_adapter_name": adapter_name,
		"is_headless_or_dummy": is_dummy,
		"is_software_renderer": is_software,
	}


static func validate_renderer_expectation(expected: String, require_real_render: bool) -> String:
	var env: Dictionary = collect_environment_info()
	if require_real_render and bool(env["is_headless_or_dummy"]):
		return "Real rendering backend required, but active backend is headless/dummy."
	var active_method: String = str(env["rendering_method"])
	var active_driver: String = str(env["rendering_driver"])
	if not expected.is_empty() and active_method != expected:
		return (
			"Renderer mismatch: expected '%s', got '%s' (driver='%s')."
			% [expected, active_method, active_driver]
		)
	if (
		expected == "forward_plus"
		and (active_driver.is_empty() or active_driver == "dummy" or active_driver == "opengl3")
	):
		return "Invalid driver '%s' for forward_plus." % active_driver
	if expected == "gl_compatibility" and active_driver != "opengl3":
		return "Unexpected driver '%s' for gl_compatibility." % active_driver
	return ""


static func build_material_from_spec(spec: Dictionary, res_base_dir: String) -> Dictionary:
	var textures: Dictionary = (
		spec["textures"] if (spec.has("textures") and spec["textures"] is Dictionary) else {}
	)
	var params: Dictionary = (
		spec["parameters"] if (spec.has("parameters") and spec["parameters"] is Dictionary) else {}
	)
	var requested_type: String = str(spec.get("material_type", ""))
	var use_orm_class: bool = (
		requested_type == "ORMMaterial3D" or (requested_type.is_empty() and textures.has("orm"))
	)

	var mat: BaseMaterial3D = ORMMaterial3D.new() if use_orm_class else StandardMaterial3D.new()
	mat.resource_name = str(spec.get("material_name", "pbr_material"))

	var load_err: String = _assign_textures(mat, use_orm_class, textures, res_base_dir)
	if not load_err.is_empty():
		return {"ok": false, "error": load_err}

	_apply_scalar_and_uv_parameters(mat, use_orm_class, spec, params, textures)
	return {
		"ok": true,
		"material": mat,
		"material_class": "ORMMaterial3D" if use_orm_class else "StandardMaterial3D",
	}


static func save_and_verify_tres(material: BaseMaterial3D, tres_res_path: String) -> Dictionary:
	var save_err: Error = ResourceSaver.save(material, tres_res_path)
	if save_err != OK:
		return {
			"ok": false,
			"error": "ResourceSaver.save failed (%d) for '%s'." % [save_err, tres_res_path],
		}

	var reloaded: Resource = ResourceLoader.load(
		tres_res_path, "", ResourceLoader.CACHE_MODE_IGNORE
	)
	if reloaded == null or not (reloaded is BaseMaterial3D):
		return {
			"ok": false,
			"error": "Reload verification failed for '%s'." % tres_res_path,
		}
	return {"ok": true, "reloaded": reloaded}


static func _load_tex2d(res_base_dir: String, rel_path: String) -> Texture2D:
	var full_res: String = res_base_dir.rstrip("/") + "/" + rel_path.lstrip("/")
	if ResourceLoader.exists(full_res):
		var loaded: Resource = ResourceLoader.load(full_res)
		if loaded is Texture2D:
			return loaded
	var abs_p: String = ProjectSettings.globalize_path(full_res)
	if FileAccess.file_exists(abs_p):
		var img: Image = Image.load_from_file(abs_p)
		if img != null and not img.is_empty():
			return ImageTexture.create_from_image(img)
	return null


static func _assign_textures(
	mat: BaseMaterial3D, use_orm_class: bool, textures: Dictionary, res_base_dir: String
) -> String:
	if textures.has("albedo"):
		var alb_tex: Texture2D = _load_tex2d(res_base_dir, str(textures["albedo"]))
		if alb_tex == null:
			return "Failed to load albedo texture: " + str(textures["albedo"])
		mat.albedo_texture = alb_tex

	if use_orm_class:
		var orm_mat: ORMMaterial3D = mat as ORMMaterial3D
		if textures.has("orm"):
			var orm_tex: Texture2D = _load_tex2d(res_base_dir, str(textures["orm"]))
			if orm_tex == null:
				return "Failed to load ORM texture: " + str(textures["orm"])
			orm_mat.orm_texture = orm_tex
			orm_mat.ao_enabled = true
	else:
		var std_mat: StandardMaterial3D = mat as StandardMaterial3D
		var std_err: String = _assign_standard_surface_textures(std_mat, textures, res_base_dir)
		if not std_err.is_empty():
			return std_err

	return _assign_detail_textures(mat, textures, res_base_dir)


static func _assign_standard_surface_textures(
	std_mat: StandardMaterial3D, textures: Dictionary, res_base_dir: String
) -> String:
	if textures.has("orm"):
		var shared_orm: Texture2D = _load_tex2d(res_base_dir, str(textures["orm"]))
		if shared_orm == null:
			return "Failed to load ORM texture for StandardMaterial3D: " + str(textures["orm"])
		std_mat.ao_enabled = true
		std_mat.ao_texture = shared_orm
		std_mat.ao_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_RED
		std_mat.roughness_texture = shared_orm
		std_mat.roughness_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_GREEN
		std_mat.metallic = 1.0
		std_mat.metallic_texture = shared_orm
		std_mat.metallic_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_BLUE
		return ""

	if textures.has("ao"):
		var ao_t: Texture2D = _load_tex2d(res_base_dir, str(textures["ao"]))
		if ao_t == null:
			return "Failed to load AO texture: " + str(textures["ao"])
		std_mat.ao_enabled = true
		std_mat.ao_texture = ao_t
		std_mat.ao_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_RED

	if textures.has("roughness"):
		var r_t: Texture2D = _load_tex2d(res_base_dir, str(textures["roughness"]))
		if r_t == null:
			return "Failed to load roughness texture: " + str(textures["roughness"])
		std_mat.roughness_texture = r_t
		std_mat.roughness_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_RED

	if textures.has("metallic"):
		var m_t: Texture2D = _load_tex2d(res_base_dir, str(textures["metallic"]))
		if m_t == null:
			return "Failed to load metallic texture: " + str(textures["metallic"])
		std_mat.metallic = 1.0
		std_mat.metallic_texture = m_t
		std_mat.metallic_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_RED
	return ""


static func _assign_detail_textures(
	mat: BaseMaterial3D, textures: Dictionary, res_base_dir: String
) -> String:
	if textures.has("normal"):
		var n_tex: Texture2D = _load_tex2d(res_base_dir, str(textures["normal"]))
		if n_tex == null:
			return "Failed to load normal texture: " + str(textures["normal"])
		mat.normal_enabled = true
		mat.normal_texture = n_tex

	if textures.has("emission"):
		var e_tex: Texture2D = _load_tex2d(res_base_dir, str(textures["emission"]))
		if e_tex == null:
			return "Failed to load emission texture: " + str(textures["emission"])
		mat.emission_enabled = true
		# Godot's default EMISSION_OP_ADD computes (emission + texture) * energy, so a white
		# emission color would make the whole surface glow. MULTIPLY yields texture * energy.
		mat.emission = Color(1.0, 1.0, 1.0, 1.0)
		mat.emission_operator = BaseMaterial3D.EMISSION_OP_MULTIPLY
		mat.emission_texture = e_tex

	if textures.has("height"):
		var h_tex: Texture2D = _load_tex2d(res_base_dir, str(textures["height"]))
		if h_tex == null:
			return "Failed to load height texture: " + str(textures["height"])
		mat.heightmap_enabled = true
		mat.heightmap_texture = h_tex
	return ""


static func _apply_scalar_and_uv_parameters(
	mat: BaseMaterial3D,
	use_orm_class: bool,
	spec: Dictionary,
	params: Dictionary,
	textures: Dictionary
) -> void:
	if params.has("albedo_color") and params["albedo_color"] is Array:
		var c: Array = params["albedo_color"]
		if c.size() >= 4:
			mat.albedo_color = Color(float(c[0]), float(c[1]), float(c[2]), float(c[3]))

	if not use_orm_class:
		var std_mat: StandardMaterial3D = mat as StandardMaterial3D
		if params.has("metallic"):
			std_mat.metallic = float(params["metallic"])
		if params.has("roughness"):
			std_mat.roughness = float(params["roughness"])

	if params.has("normal_scale") and mat.normal_enabled:
		mat.normal_scale = float(params["normal_scale"])
	if params.has("ao_light_affect") and mat.ao_enabled:
		mat.ao_light_affect = float(params["ao_light_affect"])
	if params.has("emission_energy") and mat.emission_enabled:
		mat.emission_energy_multiplier = float(params["emission_energy"])
	if params.has("heightmap_scale") and mat.heightmap_enabled:
		mat.heightmap_scale = float(params["heightmap_scale"])

	if params.has("uv1_scale") and params["uv1_scale"] is Array:
		var uv: Array = params["uv1_scale"]
		if uv.size() == 3:
			mat.uv1_scale = Vector3(float(uv[0]), float(uv[1]), float(uv[2]))

	if params.has("texture_repeat"):
		mat.texture_repeat = bool(params["texture_repeat"])

	var tmode: String = str(params.get("transparency_mode", ""))
	if tmode.is_empty() and bool(spec.get("has_transparency", false)):
		tmode = "alpha"
	match tmode:
		"alpha":
			mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		"alpha_scissor":
			mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR
			mat.alpha_scissor_threshold = float(params.get("alpha_scissor_threshold", 0.5))
		"alpha_hash":
			mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA_HASH
		_:
			if not textures.is_empty():
				mat.transparency = BaseMaterial3D.TRANSPARENCY_DISABLED
