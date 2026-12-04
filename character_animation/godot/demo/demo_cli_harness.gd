extends SceneTree

var _warmup := 0
var _done := false


func _process(_delta: float) -> bool:
	if _done:
		return false
	_warmup += 1
	if _warmup < 2:
		return false
	_done = true
	var rc := _dispatch_cli_mode()
	quit(rc)
	return true


func _dispatch_cli_mode() -> int:
	var opts := _parse_args(OS.get_cmdline_user_args())
	var mode := str(opts.get("mode", "full_test_suite"))
	if mode == "crash_without_output":
		return 2
	if mode == "hang_simulation":
		OS.delay_msec(15000)
		return 0

	var out_path := str(opts.get("json-out", ""))
	var payload := {}
	if mode == "inspect":
		payload = _run_live_inspect()
	elif mode == "validate":
		payload = _run_live_validate(str(opts.get("profile", "standard")))
	elif mode == "benchmark":
		payload = _run_scaling_benchmark(
			str(opts.get("counts", "1,8,32,64")), int(opts.get("frames", "30"))
		)
	else:
		payload = _run_full_suite(str(opts.get("export-dir", "")))

	_attach_engine_metadata(payload)
	_write_json(out_path, payload)
	return 0 if bool(payload.get("passed", true)) else 1


func _run_live_inspect() -> Dictionary:
	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("InspectHero")
	var char_root := bundle["root"] as Node3D
	root.add_child(char_root)

	var sk_val := ElysiumSkeletonValidator.new()
	var meshes: Array[MeshInstance3D] = [bundle["mesh_instance"] as MeshInstance3D]
	var sk_rep := sk_val.validate_character_rig(bundle["skeleton"] as Skeleton3D, meshes, true)

	var an_ins := ElysiumAnimationInspector.new()
	var an_rep := an_ins.inspect_and_validate_player(bundle["anim_player"] as AnimationPlayer)

	var cust := ElysiumMorphCustomizer.new()
	var morph_disc := cust.bind_meshes(meshes)

	root.remove_child(char_root)
	char_root.free()

	return {
		"passed": true,
		"execution_mode": "live_godot_authorized",
		"skeleton": sk_rep,
		"animations": an_rep,
		"morph_targets": morph_disc,
	}


func _run_live_validate(profile_name: String) -> Dictionary:
	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("ValidateHero")
	var char_root := bundle["root"] as Node3D
	root.add_child(char_root)

	var sk_val := ElysiumSkeletonValidator.new()
	var meshes: Array[MeshInstance3D] = [bundle["mesh_instance"] as MeshInstance3D]
	var sk_rep := sk_val.validate_character_rig(
		bundle["skeleton"] as Skeleton3D, meshes, true, char_root
	)
	var an_ins := ElysiumAnimationInspector.new()
	var an_rep := an_ins.inspect_and_validate_player(
		bundle["anim_player"] as AnimationPlayer, profile_name
	)
	var tr_rep := an_ins.validate_animation_tree(bundle["anim_tree"] as AnimationTree)

	root.remove_child(char_root)
	char_root.free()

	var all_diags: Array[Dictionary] = []
	for d in sk_rep["diagnostics"]:
		all_diags.append(d as Dictionary)
	for d in an_rep["diagnostics"]:
		all_diags.append(d as Dictionary)
	for d in tr_rep["diagnostics"]:
		all_diags.append(d as Dictionary)

	var ok := bool(sk_rep["valid"]) and bool(an_rep["valid"]) and bool(tr_rep["valid"])
	return {
		"passed": ok,
		"execution_mode": "live_godot_authorized",
		"validation_profile": profile_name,
		"summary":
		{
			"scanned_files": 1,
			"bone_count": sk_rep["bone_count"],
			"clip_count": an_rep["clip_count"],
		},
		"diagnostics": all_diags,
	}


func _run_full_suite(export_dir: String) -> Dictionary:
	var suite_res := ElysiumDemoVerificationSuite.run_all_checks(root, export_dir)
	suite_res["execution_mode"] = "live_godot_authorized"
	suite_res["viewport_rendered_pixels_verified"] = _verify_viewport_if_windowed()
	suite_res["summary"] = {"scanned_files": suite_res["total_checks"]}
	return suite_res


func _run_scaling_benchmark(counts_csv: String, measured_frames: int) -> Dictionary:
	var counts: Array[int] = []
	for tok in counts_csv.split(","):
		var n := int(tok.strip_edges())
		if n > 0:
			counts.append(n)
	if counts.is_empty():
		counts.append(1)

	var f_count := maxi(measured_frames, 5)
	var base_orphans := int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
	var tiers: Array[Dictionary] = []

	for char_count in counts:
		tiers.append(_benchmark_single_count(char_count, f_count))

	var post_orphans := int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
	var leaked_orphans := maxi(post_orphans - base_orphans, 0)
	return {
		"passed": leaked_orphans == 0 and not tiers.is_empty(),
		"execution_mode": "live_godot_authorized",
		"measurement_note":
		(
			"CPU frame update timings measured via monotonic Time.get_ticks_usec(). "
			+ "Check gpu_provenance to distinguish CPU software rasterizers from physical GPUs."
		),
		"leaked_orphan_nodes": leaked_orphans,
		"summary": {"scanned_files": tiers.size()},
		"diagnostics": [],
		"benchmarks": tiers,
	}


func _benchmark_single_count(char_count: int, f_count: int) -> Dictionary:
	var stage := Node3D.new()
	stage.name = "BenchmarkStage_%d" % char_count
	root.add_child(stage)

	var budgeter := ElysiumCharacterRuntime.AnimationLODBudgeter.new()
	budgeter.max_skeleton_updates_per_frame = 32
	var actors: Array[Dictionary] = []

	for i in range(char_count):
		var b := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("BChar_%d" % i)
		stage.add_child(b["root"] as Node3D)
		var cust := ElysiumMorphCustomizer.new()
		var meshes: Array[MeshInstance3D] = [b["mesh_instance"] as MeshInstance3D]
		cust.bind_meshes(meshes)
		cust.randomize_character(1000 + i, true)
		(
			actors
			. append(
				{
					"char_id": "c_%d" % i,
					"distance": float(i) * 1.2,
					"skeleton": b["skeleton"],
					"library": b["anim_library"],
					"loco": ElysiumCharacterRuntime.LocomotionStateMachine.new(),
					"blender": ElysiumCharacterRuntime.AnimationLayerBlender.new(),
				}
			)
		)

	var samples_ms: Array[float] = []
	for f_idx in range(f_count + 5):
		var t0 := Time.get_ticks_usec()
		var obs: Array[Dictionary] = []
		for ac in actors:
			obs.append({"char_id": ac["char_id"], "distance": ac["distance"], "visible": true})
		var granted := budgeter.plan_frame_updates(obs, 1.0 / 60.0)
		for g in granted:
			var idx := int(str(g["char_id"]).substr(2))
			var ac: Dictionary = actors[idx]
			(ac["loco"] as ElysiumCharacterRuntime.LocomotionStateMachine).step_locomotion(
				3.4, 0.0, true, false, false, float(g["effective_delta_sec"])
			)
			var lib := ac["library"] as AnimationLibrary
			var bl := ac["blender"] as ElysiumCharacterRuntime.AnimationLayerBlender
			bl.set_upper_body_action("upper_wave", 0.5)
			bl.step_weights(float(g["effective_delta_sec"]))
			bl.apply_layered_pose(
				ac["skeleton"] as Skeleton3D,
				lib.get_animation("run"),
				float(f_idx % 10) * 0.05,
				lib.get_animation("upper_wave"),
				0.2
			)
		if f_idx >= 5:
			samples_ms.append(float(Time.get_ticks_usec() - t0) / 1000.0)

	var lod_diag := budgeter.get_diagnostics()
	root.remove_child(stage)
	stage.free()

	samples_ms.sort()
	var n := samples_ms.size()
	var sum_v := 0.0
	for v in samples_ms:
		sum_v += v
	return {
		"character_count": char_count,
		"measured_frames": n,
		"min_cpu_ms": snappedf(samples_ms[0], 0.001),
		"median_cpu_ms": snappedf(samples_ms[n / 2], 0.001),
		"p95_cpu_ms": snappedf(samples_ms[clampi(int(ceil(0.95 * float(n))) - 1, 0, n - 1)], 0.001),
		"p99_cpu_ms": snappedf(samples_ms[clampi(int(ceil(0.99 * float(n))) - 1, 0, n - 1)], 0.001),
		"mean_cpu_ms": snappedf(sum_v / float(n), 0.001),
		"lod_diagnostics": lod_diag,
	}


func _verify_viewport_if_windowed() -> bool:
	if (
		DisplayServer.get_name() == "headless"
		or RenderingServer.get_current_rendering_method() == "dummy"
	):
		return false
	var packed := load("res://demo/demo_showcase_scene.tscn") as PackedScene
	if packed == null:
		return false
	var sc := packed.instantiate()
	root.add_child(sc)
	RenderingServer.force_draw(false)
	var img := root.get_texture().get_image() if root.get_texture() != null else null
	root.remove_child(sc)
	sc.free()
	return img != null and not img.is_empty()


static func _attach_engine_metadata(doc: Dictionary) -> void:
	doc["godot_version"] = str(Engine.get_version_info().get("string", "unknown"))
	doc["os_name"] = OS.get_name()
	doc["display_driver"] = DisplayServer.get_name()
	doc["rendering_method"] = RenderingServer.get_current_rendering_method()
	doc["video_adapter_name"] = RenderingServer.get_video_adapter_name()


static func _parse_args(raw: PackedStringArray) -> Dictionary:
	var out := {}
	for item in raw:
		if item.begins_with("--") and item.contains("="):
			var eq := item.find("=")
			out[item.substr(2, eq - 2)] = item.substr(eq + 1)
	return out


static func _write_json(path: String, doc: Dictionary) -> void:
	if path.is_empty():
		return
	var base := path.get_base_dir()
	if not base.is_empty() and not DirAccess.dir_exists_absolute(base):
		DirAccess.make_dir_recursive_absolute(base)
	var wf := FileAccess.open(path, FileAccess.WRITE)
	if wf != null:
		wf.store_string(JSON.stringify(doc, "  "))
		wf.close()
