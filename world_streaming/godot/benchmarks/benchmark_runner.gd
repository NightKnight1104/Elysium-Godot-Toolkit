extends SceneTree

var _warmup_frames := 12
var _measured_frames := 48
var _expected_renderer := ""
var _output_json_path := ""


func _initialize() -> void:
	call_deferred("_run_benchmarks")


func _run_benchmarks() -> void:
	_parse_args()
	if not _expected_renderer.is_empty():
		var actual := str(RenderingServer.get_current_rendering_method())
		if actual != _expected_renderer:
			printerr("Renderer mismatch: expected '%s', got '%s'." % [_expected_renderer, actual])
			quit(2)
			return

	var scenarios: Array[Dictionary] = []
	scenarios.append(await _run_full_static_scenario())
	scenarios.append(await _run_streaming_scenario("streaming_only", false, false, 4, 2500))
	scenarios.append(await _run_streaming_scenario("streaming_with_lod", true, false, 4, 2500))
	scenarios.append(
		await _run_streaming_scenario("streaming_with_lod_and_multimesh", true, true, 4, 2500)
	)
	scenarios.append(
		await _run_streaming_scenario("streaming_tight_frame_budget", true, true, 1, 500)
	)

	var rd := RenderingServer.get_rendering_device()
	var payload := {
		"environment":
		{
			"godot_version": str(Engine.get_version_info().get("string", "unknown")),
			"rendering_method": str(RenderingServer.get_current_rendering_method()),
			"rendering_device": rd.get_device_name() if rd != null else "headless_or_opengl",
			"os_name": OS.get_name(),
			"processor_name": OS.get_processor_name(),
			"processor_count": OS.get_processor_count(),
		},
		"scenarios": scenarios,
	}

	var json_txt := JSON.stringify(payload, "  ") + "\n"
	if not _output_json_path.is_empty():
		DirAccess.make_dir_recursive_absolute(_output_json_path.get_base_dir())
		var f := FileAccess.open(_output_json_path, FileAccess.WRITE)
		if f == null:
			printerr("Cannot write benchmark JSON: " + _output_json_path)
			quit(2)
			return
		f.store_string(json_txt)
		f.close()
	else:
		print(json_txt)
	quit(0)


func _parse_args() -> void:
	var args := OS.get_cmdline_user_args()
	for i in range(args.size()):
		if args[i] == "--warmup-frames" and i + 1 < args.size():
			_warmup_frames = maxi(int(args[i + 1]), 1)
		elif args[i] == "--measured-frames" and i + 1 < args.size():
			_measured_frames = maxi(int(args[i + 1]), 4)
		elif args[i] == "--expect-renderer" and i + 1 < args.size():
			_expected_renderer = args[i + 1]
		elif args[i] == "--output-json" and i + 1 < args.size():
			_output_json_path = args[i + 1]


func _trajectory_position(step_idx: int, total_steps: int) -> Vector3:
	var t := float(step_idx) / float(maxi(total_steps - 1, 1))
	if step_idx == int(total_steps / 2):
		# Mid-run teleport jump across world quadrants
		return Vector3(160.0, 20.0, -160.0)
	var angle := t * TAU * 1.25
	return Vector3(cos(angle) * 150.0, 20.0, sin(angle) * 150.0)


func _count_render_nodes(node: Node) -> int:
	var cnt := 1 if (node is VisualInstance3D and (node as VisualInstance3D).visible) else 0
	for ch in node.get_children():
		cnt += _count_render_nodes(ch)
	return cnt


func _run_full_static_scenario() -> Dictionary:
	var t0 := Time.get_ticks_usec()
	var holder := Node3D.new()
	holder.name = "FullStaticWorld"
	root.add_child(holder)

	for cz in range(-3, 4):
		for cx in range(-3, 4):
			var cnode := ElysiumSyntheticWorldFactory.build_chunk_node(
				"chunk_%d_%d" % [cx, cz], Vector3i(cx, 0, cz), 64.0, 20
			)
			cnode.position = Vector3(float(cx) * 64.0, 0.0, float(cz) * 64.0)
			holder.add_child(cnode)

	var cam := Camera3D.new()
	cam.current = true
	holder.add_child(cam)
	var setup_usec := Time.get_ticks_usec() - t0

	for w in range(_warmup_frames):
		cam.position = _trajectory_position(w, _warmup_frames)
		await process_frame

	var frame_times: Array[int] = []
	var peak_nodes := _count_render_nodes(holder)
	var last_t := Time.get_ticks_usec()
	for m in range(_measured_frames):
		cam.position = _trajectory_position(m, _measured_frames)
		await process_frame
		var now_t := Time.get_ticks_usec()
		frame_times.append(now_t - last_t)
		last_t = now_t

	var mem_peak := int(Performance.get_monitor(Performance.MEMORY_STATIC_MAX))
	holder.get_parent().remove_child(holder)
	holder.free()
	await process_frame

	return {
		"scenario_id": "full_static_world",
		"description": "All 49 chunks (7x7) and discrete prop nodes instantiated upfront.",
		"warmup_frames": _warmup_frames,
		"measured_frames": _measured_frames,
		"initial_setup_usec": setup_usec,
		"frame_times_usec": frame_times,
		"activation_times_usec": [],
		"release_times_usec": [],
		"peak_active_chunks": 49,
		"peak_active_render_nodes": peak_nodes,
		"multimesh_batched_instances": 0,
		"lod_distribution_last_frame": {},
		"budget_overruns": 0,
		"engine_static_peak_bytes": mem_peak,
		"estimated_cache_peak_bytes": 0,
	}


func _run_streaming_scenario(
	scenario_id: String,
	use_lod: bool,
	use_multimesh: bool,
	max_act_per_frame: int,
	budget_usec: int
) -> Dictionary:
	var t0 := Time.get_ticks_usec()
	var mgr := ElysiumWorldStreamingManager.new()
	mgr.auto_step_in_process = false
	mgr.chunk_size = 64.0
	mgr.active_radius_chunks = 1
	mgr.unload_margin_chunks = 1
	mgr.enable_lod = use_lod
	mgr.enable_multimesh_instancing = use_multimesh
	mgr.budgets.update_interval_sec = 0.0
	mgr.budgets.max_activations_per_frame = max_act_per_frame
	mgr.budgets.main_thread_budget_usec = budget_usec

	var mesh_lib := ElysiumSyntheticWorldFactory.create_shared_mesh_library()
	var manifest := ElysiumSyntheticWorldFactory.build_manifest_for_grid(-3, 3, -3, 3, 64.0, 20)
	mgr.grid.load_manifest_dict(manifest)
	var discrete_cnt := 0 if use_multimesh else 20
	mgr.set_procedural_chunk_builder(
		func(cid: String, coords: Vector3i) -> Node3D:
			return ElysiumSyntheticWorldFactory.build_chunk_node(cid, coords, 64.0, discrete_cnt),
		mesh_lib
	)
	root.add_child(mgr)

	var obs := ElysiumStreamingObserver.new()
	obs.position = _trajectory_position(0, _measured_frames)
	root.add_child(obs)
	var cam := Camera3D.new()
	cam.current = true
	obs.add_child(cam)
	mgr.register_observer(obs)
	mgr.step_streaming(0.016, true)
	var setup_usec := Time.get_ticks_usec() - t0

	for w in range(_warmup_frames):
		obs.position = _trajectory_position(w, _warmup_frames)
		mgr.step_streaming(0.016, true)
		await process_frame

	mgr.diagnostics.reset_samples()
	var frame_times: Array[int] = []
	var peak_chunks := 0
	var peak_nodes := 0
	var peak_mm := 0
	var peak_cache_est := 0
	var last_t := Time.get_ticks_usec()

	for m in range(_measured_frames):
		obs.position = _trajectory_position(m, _measured_frames)
		mgr.step_streaming(0.016, true)
		await process_frame
		var now_t := Time.get_ticks_usec()
		frame_times.append(now_t - last_t)
		last_t = now_t
		peak_chunks = maxi(peak_chunks, mgr.get_active_chunk_count())
		peak_nodes = maxi(peak_nodes, _count_render_nodes(mgr))
		peak_mm = maxi(peak_mm, int(mgr.multimesh_instancer.get_stats()["total_batched_instances"]))
		peak_cache_est = maxi(peak_cache_est, mgr.resource_cache.get_estimated_cache_bytes())

	var raw_s := mgr.diagnostics.get_raw_samples()
	var lod_dist := mgr.lod_controller.get_distribution() if use_lod else {}
	var overruns := int(mgr.budgets.get_stats()["budget_overruns"])
	var mem_peak := int(Performance.get_monitor(Performance.MEMORY_STATIC_MAX))

	mgr.shutdown_streaming()
	obs.get_parent().remove_child(obs)
	obs.free()
	mgr.get_parent().remove_child(mgr)
	mgr.free()
	await process_frame

	return {
		"scenario_id": scenario_id,
		"description":
		(
			"Streaming radius=1, lod=%s, multimesh=%s, max_act=%d, budget=%d us"
			% [str(use_lod), str(use_multimesh), max_act_per_frame, budget_usec]
		),
		"warmup_frames": _warmup_frames,
		"measured_frames": _measured_frames,
		"initial_setup_usec": setup_usec,
		"frame_times_usec": frame_times,
		"activation_times_usec": raw_s["activation_usec"],
		"release_times_usec": raw_s["release_usec"],
		"peak_active_chunks": peak_chunks,
		"peak_active_render_nodes": peak_nodes,
		"multimesh_batched_instances": peak_mm,
		"lod_distribution_last_frame": lod_dist,
		"budget_overruns": overruns,
		"engine_static_peak_bytes": mem_peak,
		"estimated_cache_peak_bytes": peak_cache_est,
	}
