class_name ElysiumVrCaptureRig
extends Node
## Deterministic multi-scene and multi-camera screenshot capture component for Godot 4.
##
## Renders target scenes inside an isolated `SubViewport` (`own_world_3d = true`,
## `use_taa = false`) with fixed RNG seeds, configurable graphics profiles, shader/shadow
## warmup frames, explicit active-renderer verification, and lossless PNG + JSON metadata export.

const CAPTURE_SCHEMA_VERSION: int = 1
const MIN_VIEWPORT_DIM: int = 16
const MAX_VIEWPORT_DIM: int = 4096


static func collect_environment_info() -> Dictionary:
	var ver: Dictionary = Engine.get_version_info()
	var display_srv: String = DisplayServer.get_name()
	var raw_method: String = RenderingServer.get_current_rendering_method()
	var raw_driver: String = RenderingServer.get_current_rendering_driver_name()
	var adapter_name: String = RenderingServer.get_video_adapter_name()
	var adapter_vendor: String = RenderingServer.get_video_adapter_vendor()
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
		"video_adapter_vendor": adapter_vendor,
		"video_adapter_type": adapter_type,
		"is_headless_or_dummy": is_dummy,
		"is_software_renderer": is_software,
	}


static func validate_active_renderer(
	expected_renderer: String, allow_headless_dummy: bool = false
) -> String:
	var env: Dictionary = collect_environment_info()
	if bool(env["is_headless_or_dummy"]) and not allow_headless_dummy:
		return "Real rendering backend required; active backend is headless/dummy."

	var active_method: String = str(env["rendering_method"])
	var active_driver: String = str(env["rendering_driver"])
	if not expected_renderer.is_empty() and active_method != expected_renderer:
		return (
			"Renderer fallback or mismatch: expected '%s', got '%s' (driver='%s')."
			% [expected_renderer, active_method, active_driver]
		)
	if (
		expected_renderer == "forward_plus"
		and (active_driver.is_empty() or active_driver == "dummy" or active_driver == "opengl3")
	):
		return "Invalid driver '%s' for forward_plus (OpenGL/dummy fallback)." % active_driver
	if expected_renderer == "gl_compatibility" and active_driver != "opengl3":
		return "Unexpected driver '%s' for gl_compatibility (expected 'opengl3')." % active_driver
	return ""


static func apply_graphics_profile(viewport: SubViewport, profile_name: String) -> Dictionary:
	viewport.use_taa = false
	viewport.scaling_3d_scale = 1.0
	match profile_name:
		"low":
			viewport.msaa_3d = Viewport.MSAA_DISABLED
			viewport.screen_space_aa = Viewport.SCREEN_SPACE_AA_DISABLED
			viewport.positional_shadow_atlas_size = 1024
		"high":
			viewport.msaa_3d = Viewport.MSAA_4X
			viewport.screen_space_aa = Viewport.SCREEN_SPACE_AA_FXAA
			viewport.positional_shadow_atlas_size = 4096
		_:
			viewport.msaa_3d = Viewport.MSAA_2X
			viewport.screen_space_aa = Viewport.SCREEN_SPACE_AA_DISABLED
			viewport.positional_shadow_atlas_size = 2048
	return {
		"profile": profile_name,
		"msaa_3d": int(viewport.msaa_3d),
		"screen_space_aa": int(viewport.screen_space_aa),
		"positional_shadow_atlas_size": int(viewport.positional_shadow_atlas_size),
		"use_taa": bool(viewport.use_taa),
	}


func capture_shot(shot_spec: Dictionary, output_dir: String) -> Dictionary:
	var env: Dictionary = collect_environment_info()
	var prep: Dictionary = _prepare_shot_spec(shot_spec, env)
	if not bool(prep["ok"]):
		return prep

	var packed: PackedScene = prep["packed_scene"]
	var rng_seed: int = int(prep["seed"])
	var profile: String = str(prep["graphics_profile"])
	var warmup_frames: int = int(prep["warmup_frames"])
	var capture_frame: int = int(prep["capture_frame"])
	var variant: String = str(prep["variant"])
	var transparent_bg: bool = bool(prep["transparent_bg"])

	seed(rng_seed)
	var sub_vp: SubViewport = _create_capture_viewport(
		int(prep["width"]), int(prep["height"]), transparent_bg
	)
	var profile_applied: Dictionary = apply_graphics_profile(sub_vp, profile)
	add_child(sub_vp)

	var scene_inst: Node = packed.instantiate()
	if scene_inst.has_method("apply_visual_regression_context"):
		(
			scene_inst
			. call(
				"apply_visual_regression_context",
				{
					"seed": rng_seed,
					"variant": variant,
					"graphics_profile": profile,
					"capture_frame": capture_frame,
				}
			)
		)
	sub_vp.add_child(scene_inst)

	var cam_result: Dictionary = _activate_camera(scene_inst, sub_vp, shot_spec)
	if not bool(cam_result["ok"]):
		_cleanup_viewport(sub_vp)
		return cam_result

	for _i in range(warmup_frames + capture_frame):
		await RenderingServer.frame_post_draw

	var img: Image = sub_vp.get_texture().get_image()
	_cleanup_viewport(sub_vp)
	await get_tree().process_frame

	if img == null or img.is_empty():
		return {
			"ok": false,
			"error": "Captured viewport image is null or empty for " + str(prep["shot_id"]),
		}
	if not transparent_bg and img.detect_alpha() == Image.ALPHA_NONE:
		img.convert(Image.FORMAT_RGB8)

	return _write_shot_outputs(
		img,
		output_dir,
		{
			"shot_id": prep["shot_id"],
			"baseline_id": prep["baseline_id"],
			"scene_path": prep["scene_path"],
			"cam_result": cam_result,
			"profile": profile,
			"profile_applied": profile_applied,
			"seed": rng_seed,
			"warmup_frames": warmup_frames,
			"capture_frame": capture_frame,
			"variant": variant,
			"transparent_bg": transparent_bg,
			"shot_spec": shot_spec,
			"env": env,
		}
	)


func _prepare_shot_spec(shot_spec: Dictionary, env: Dictionary) -> Dictionary:
	if bool(env["is_headless_or_dummy"]):
		return {"ok": false, "error": "Cannot capture rendered screenshot in headless/dummy mode."}

	var shot_id: String = str(shot_spec.get("id", "shot")).strip_edges()
	var scene_path: String = str(shot_spec.get("scene_path", "")).strip_edges()
	if shot_id.is_empty() or scene_path.is_empty():
		return {
			"ok": false, "error": "Shot specification requires non-empty 'id' and 'scene_path'."
		}
	if not ResourceLoader.exists(scene_path):
		return {"ok": false, "error": "Scene resource does not exist: " + scene_path}

	var packed: PackedScene = load(scene_path) as PackedScene
	if packed == null:
		return {"ok": false, "error": "Failed to load PackedScene: " + scene_path}

	return {
		"ok": true,
		"shot_id": shot_id,
		"baseline_id": str(shot_spec.get("baseline_id", shot_id)).strip_edges(),
		"scene_path": scene_path,
		"packed_scene": packed,
		"width": clampi(int(shot_spec.get("width", 640)), MIN_VIEWPORT_DIM, MAX_VIEWPORT_DIM),
		"height": clampi(int(shot_spec.get("height", 360)), MIN_VIEWPORT_DIM, MAX_VIEWPORT_DIM),
		"graphics_profile": str(shot_spec.get("graphics_profile", "medium")),
		"seed": int(shot_spec.get("seed", 1337)),
		"warmup_frames": maxi(1, int(shot_spec.get("warmup_frames", 8))),
		"capture_frame": maxi(0, int(shot_spec.get("capture_frame", 0))),
		"variant": str(shot_spec.get("variant", "baseline")),
		"transparent_bg": bool(shot_spec.get("transparent_bg", false)),
	}


func _create_capture_viewport(width: int, height: int, transparent_bg: bool) -> SubViewport:
	var vp: SubViewport = SubViewport.new()
	vp.size = Vector2i(width, height)
	vp.own_world_3d = true
	vp.transparent_bg = transparent_bg
	vp.render_target_clear_mode = SubViewport.CLEAR_MODE_ALWAYS
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	return vp


func _cleanup_viewport(vp: SubViewport) -> void:
	if is_instance_valid(vp):
		if vp.get_parent() != null:
			vp.get_parent().remove_child(vp)
		vp.free()


func _activate_camera(scene_root: Node, sub_vp: SubViewport, shot_spec: Dictionary) -> Dictionary:
	var all_cams: Array[Camera3D] = []
	_collect_cameras_3d(scene_root, all_cams)
	for cam in all_cams:
		cam.current = false

	var cam_name: String = str(shot_spec.get("camera_name", "overview"))
	var selected: Camera3D = null

	if shot_spec.has("camera_spec") and shot_spec["camera_spec"] is Dictionary:
		selected = _build_override_camera(shot_spec["camera_spec"])
		sub_vp.add_child(selected)
		cam_name = str(shot_spec["camera_spec"].get("name", cam_name))
	else:
		for cam in all_cams:
			if cam.name == cam_name:
				selected = cam
				break
		if selected == null and not all_cams.is_empty() and cam_name == "default":
			selected = all_cams[0]
			cam_name = selected.name

	if selected == null:
		return {
			"ok": false,
			"error": "Camera '%s' not found in scene '%s'." % [cam_name, scene_root.name],
		}

	selected.current = true
	selected.make_current()
	var pos: Vector3 = selected.global_position
	var rot: Vector3 = selected.global_rotation_degrees
	var proj_str: String = (
		"orthogonal" if selected.projection == Camera3D.PROJECTION_ORTHOGONAL else "perspective"
	)
	return {
		"ok": true,
		"camera_name": cam_name,
		"camera_config":
		{
			"projection": proj_str,
			"position": [snappedf(pos.x, 0.0001), snappedf(pos.y, 0.0001), snappedf(pos.z, 0.0001)],
			"rotation_deg":
			[snappedf(rot.x, 0.0001), snappedf(rot.y, 0.0001), snappedf(rot.z, 0.0001)],
			"fov": snappedf(selected.fov, 0.001),
			"size": snappedf(selected.size, 0.001),
			"near": snappedf(selected.near, 0.0001),
			"far": snappedf(selected.far, 0.001),
		},
	}


func _collect_cameras_3d(node: Node, out_cams: Array[Camera3D]) -> void:
	if node is Camera3D:
		out_cams.append(node)
	for child in node.get_children():
		_collect_cameras_3d(child, out_cams)


func _build_override_camera(spec: Dictionary) -> Camera3D:
	var cam: Camera3D = Camera3D.new()
	cam.name = str(spec.get("name", "override_camera"))
	var proj: String = str(spec.get("projection", "perspective"))
	if proj == "orthogonal":
		cam.projection = Camera3D.PROJECTION_ORTHOGONAL
		cam.size = float(spec.get("size", 6.0))
	else:
		cam.projection = Camera3D.PROJECTION_PERSPECTIVE
		cam.fov = float(spec.get("fov", 52.0))
	cam.near = float(spec.get("near", 0.1))
	cam.far = float(spec.get("far", 120.0))

	var pos_arr: Array = spec.get("position", [0.0, 2.5, 6.0])
	var pos_vec: Vector3 = Vector3(float(pos_arr[0]), float(pos_arr[1]), float(pos_arr[2]))
	if spec.has("look_at") and spec["look_at"] is Array:
		var tgt_arr: Array = spec["look_at"]
		var tgt_vec: Vector3 = Vector3(float(tgt_arr[0]), float(tgt_arr[1]), float(tgt_arr[2]))
		cam.look_at_from_position(pos_vec, tgt_vec, Vector3.UP)
	else:
		cam.position = pos_vec
		if spec.has("rotation_deg") and spec["rotation_deg"] is Array:
			var r_arr: Array = spec["rotation_deg"]
			cam.rotation_degrees = Vector3(float(r_arr[0]), float(r_arr[1]), float(r_arr[2]))
	return cam


func _write_shot_outputs(img: Image, output_dir: String, ctx: Dictionary) -> Dictionary:
	var dir_err: Error = DirAccess.make_dir_recursive_absolute(output_dir)
	if dir_err != OK and not DirAccess.dir_exists_absolute(output_dir):
		return {"ok": false, "error": "Failed to create output directory (%d)" % dir_err}

	var shot_id: String = str(ctx["shot_id"])
	var baseline_id: String = str(ctx["baseline_id"])
	var scene_path: String = str(ctx["scene_path"])
	var cam_result: Dictionary = ctx["cam_result"]
	var shot_spec: Dictionary = ctx["shot_spec"]

	var png_file: String = shot_id + ".png"
	var meta_file: String = shot_id + ".capture.json"
	var png_path: String = output_dir.path_join(png_file)
	var meta_path: String = output_dir.path_join(meta_file)

	var save_err: Error = img.save_png(png_path)
	if save_err != OK:
		return {"ok": false, "error": "Failed to save PNG (%d): %s" % [save_err, png_file]}

	var meta_payload: Dictionary = {
		"schema_version": CAPTURE_SCHEMA_VERSION,
		"id": shot_id,
		"baseline_id": baseline_id,
		"scene_path": scene_path,
		"camera_name": cam_result["camera_name"],
		"camera_config": cam_result["camera_config"],
		"resolution": {"width": img.get_width(), "height": img.get_height()},
		"graphics_profile": ctx["profile"],
		"graphics_profile_settings": ctx["profile_applied"],
		"seed": ctx["seed"],
		"warmup_frames": ctx["warmup_frames"],
		"capture_frame": ctx["capture_frame"],
		"variant": ctx["variant"],
		"transparent_bg": ctx["transparent_bg"],
		"environment": ctx["env"],
	}
	if shot_spec.has("thresholds") and shot_spec["thresholds"] is Dictionary:
		meta_payload["thresholds"] = shot_spec["thresholds"]

	var f: FileAccess = FileAccess.open(meta_path, FileAccess.WRITE)
	if f == null:
		return {"ok": false, "error": "Failed to write capture metadata: " + meta_file}
	f.store_string(JSON.stringify(meta_payload, "\t") + "\n")
	f.close()

	return {
		"ok": true,
		"id": shot_id,
		"baseline_id": baseline_id,
		"image_file": png_file,
		"meta_file": meta_file,
		"scene_path": scene_path,
		"camera_name": cam_result["camera_name"],
		"width": img.get_width(),
		"height": img.get_height(),
		"variant": ctx["variant"],
		"thresholds": shot_spec.get("thresholds", null),
	}
