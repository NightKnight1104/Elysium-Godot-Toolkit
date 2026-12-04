@tool
class_name ElysiumDemoVerificationSuite
extends RefCounted


static func run_all_checks(host_root: Window, export_dir: String = "") -> Dictionary:
	var results: Array[Dictionary] = []
	results.append(_test_positive_skeleton_skin_and_weights(host_root))
	results.append(_test_defective_skeleton_skin_and_weights(host_root))
	results.append(_test_positive_and_negative_animation_inspection(host_root))
	results.append(_test_retargeting_nondestructive_and_incompatible_rig(host_root))
	results.append(_test_morph_customizer_symmetry_exclusivity_presets_and_rng(host_root))
	results.append(_test_locomotion_layering_events_rootmotion_and_lod(host_root))
	results.append(_test_editor_dock_undo_redo_and_export(host_root, export_dir))
	results.append(_test_repeated_spawn_destroy_leak_diagnostics(host_root))

	var failed := 0
	var diags: Array[Dictionary] = []
	for r in results:
		if not bool(r["passed"]):
			failed += 1
			(
				diags
				. append(
					{
						"code": str(r["test_id"]),
						"severity": "ERROR",
						"target": str(r["test_id"]),
						"message": str(r["detail"]),
						"recommendation": "Inspect failing check in ElysiumDemoVerificationSuite.",
					}
				)
			)
	return {
		"passed": failed == 0,
		"total_checks": results.size(),
		"passed_checks": results.size() - failed,
		"failed_checks": failed,
		"diagnostics": diags,
		"results": results,
	}


static func _test_positive_skeleton_skin_and_weights(host_root: Window) -> Dictionary:
	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("ValidHero")
	var char_root := bundle["root"] as Node3D
	host_root.add_child(char_root)

	var validator := ElysiumSkeletonValidator.new()
	var meshes: Array[MeshInstance3D] = [bundle["mesh_instance"] as MeshInstance3D]
	var rep := validator.validate_character_rig(
		bundle["skeleton"] as Skeleton3D, meshes, true, char_root
	)
	host_root.remove_child(char_root)
	char_root.free()

	var ok := (
		bool(rep["valid"])
		and int(rep["error_count"]) == 0
		and int(rep["bone_count"]) == 18
		and int(rep["humanoid_mapped_count"]) >= 17
	)
	return _rec("01_positive_skeleton_skin_weights", ok, str(rep["error_count"]) + " errors")


static func _test_defective_skeleton_skin_and_weights(host_root: Window) -> Dictionary:
	var bad := ElysiumProceduralCharacterFactory.build_deliberately_defective_rig()
	var root_n := bad["root"] as Node3D
	host_root.add_child(root_n)

	var validator := ElysiumSkeletonValidator.new()
	var meshes: Array[MeshInstance3D] = [bad["mesh"] as MeshInstance3D]
	var rep := validator.validate_character_rig(bad["skeleton"] as Skeleton3D, meshes, true, root_n)
	host_root.remove_child(root_n)
	root_n.free()

	var codes: Array[String] = []
	for d in rep["diagnostics"]:
		codes.append(str((d as Dictionary)["code"]))

	var required_codes := [
		"empty_bone_name",
		"zero_or_negative_rest_scale",
		"mirrored_bone_rest_basis",
		"unapplied_character_scale",
		"incomplete_humanoid_mapping",
		"skin_bind_missing_bone",
		"invalid_vertex_bone_index",
		"unnormalized_vertex_weights",
	]
	var all_caught := not bool(rep["valid"])
	for rc in required_codes:
		if not codes.has(rc):
			all_caught = false
	return _rec("02_defective_rig_catches_all_faults", all_caught, str(codes))


static func _test_positive_and_negative_animation_inspection(host_root: Window) -> Dictionary:
	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("AnimHero")
	var char_root := bundle["root"] as Node3D
	host_root.add_child(char_root)

	var inspector := ElysiumAnimationInspector.new()
	var tree_rep := inspector.validate_animation_tree(bundle["anim_tree"] as AnimationTree)
	var refs: Array[String] = []
	for r in tree_rep["referenced_clips"]:
		refs.append(str(r))
	# upper_wave is intentionally layered outside state machine -> expect 1 unused warning, 0 errors
	var pos_rep := inspector.inspect_and_validate_player(
		bundle["anim_player"] as AnimationPlayer, "standard", refs
	)

	# Inject broken clip & test unsorted raw keyframe detector
	var broken := Animation.new()
	broken.length = 1.0
	var tr1 := broken.add_track(Animation.TYPE_ROTATION_3D)
	broken.track_set_path(tr1, NodePath("Skeleton3D:NonExistentGhostBone"))
	broken.rotation_track_insert_key(tr1, 0.0, Quaternion(2.0, 0.0, 0.0, 2.0))
	var tr2 := broken.add_track(Animation.TYPE_POSITION_3D)
	broken.track_set_path(tr2, NodePath("GhostChildNode:position"))
	broken.position_track_insert_key(tr2, 0.0, Vector3(NAN, 0.0, 0.0))

	var neg_diags: Array[Dictionary] = []
	inspector.inspect_single_animation(broken, "broken_clip", char_root, {}, neg_diags)
	var raw_seq := ElysiumAnimationInspector.validate_raw_keyframe_sequence(
		[0.0, 0.5, 0.2, 0.2], "unsorted_probe"
	)

	host_root.remove_child(char_root)
	char_root.free()

	var ok := (
		bool(tree_rep["valid"])
		and bool(pos_rep["valid"])
		and int(pos_rep["error_count"]) == 0
		and neg_diags.size() >= 3
		and raw_seq.size() >= 2
	)
	return _rec("03_animation_and_tree_validation", ok, "neg_diags=%d" % neg_diags.size())


static func _test_retargeting_nondestructive_and_incompatible_rig(host_root: Window) -> Dictionary:
	var src_fix := ElysiumProceduralCharacterFactory.build_mocap_source_fixture()
	var dst_bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("TargetRig")
	var src_root := src_fix["root"] as Node3D
	var dst_root := dst_bundle["root"] as Node3D
	host_root.add_child(src_root)
	host_root.add_child(dst_root)

	var src_anim := src_fix["animation"] as Animation
	var orig_path_0 := str(src_anim.track_get_path(0))
	var assistant := ElysiumRetargetingAssistant.new()
	var ret := assistant.retarget_animation_nondestructive(
		src_anim,
		src_fix["skeleton"] as Skeleton3D,
		dst_bundle["skeleton"] as Skeleton3D,
		dst_root,
		"Skeleton3D"
	)

	# Non-humanoid 2-bone turret rig must be rejected without explicit overrides!
	var turret_skel := Skeleton3D.new()
	turret_skel.name = "TurretRig"
	turret_skel.add_bone("TurretBase")
	turret_skel.add_bone("Barrel")
	turret_skel.set_bone_parent(1, 0)
	var incompat := assistant.analyze_compatibility(
		turret_skel, dst_bundle["skeleton"] as Skeleton3D
	)
	turret_skel.free()

	host_root.remove_child(src_root)
	host_root.remove_child(dst_root)
	src_root.free()
	dst_root.free()

	var source_unmodified := str(src_anim.track_get_path(0)) == orig_path_0
	var ok := (
		bool(ret.get("ok", false))
		and int(ret.get("remapped_track_count", 0)) == 2
		and int((ret["after_report"] as Dictionary)["error_count"]) == 0
		and source_unmodified
		and not bool(incompat["compatible"])
	)
	return _rec(
		"04_retargeting_nondestructive_and_limits", ok, "source_intact=%s" % str(source_unmodified)
	)


static func _test_morph_customizer_symmetry_exclusivity_presets_and_rng(
	host_root: Window
) -> Dictionary:
	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("MorphHero")
	var char_root := bundle["root"] as Node3D
	host_root.add_child(char_root)

	var cust := ElysiumMorphCustomizer.new()
	var meshes: Array[MeshInstance3D] = [bundle["mesh_instance"] as MeshInstance3D]
	var disc := cust.bind_meshes(meshes)
	cust.link_symmetric_pair("cheek_puff_l", "cheek_puff_r")
	var excl_group: Array[String] = ["visor_closed", "brow_ridge"]
	cust.add_exclusive_group("visor_brow", excl_group)
	cust.add_dependency_rule("torso_taper", "body_bulk", 0.2)

	# Symmetry test
	cust.set_morph_value("cheek_puff_l", 0.65)
	var sym_ok := is_equal_approx(cust.get_morph_value("cheek_puff_r"), 0.65)

	# Asymmetry test
	cust.symmetry_enabled = false
	cust.set_morph_value("cheek_puff_r", 0.15)
	var asym_ok := (
		is_equal_approx(cust.get_morph_value("cheek_puff_l"), 0.65)
		and is_equal_approx(cust.get_morph_value("cheek_puff_r"), 0.15)
	)
	cust.symmetry_enabled = true

	# Exclusivity auto-resolution
	cust.set_morph_value("brow_ridge", 0.8)
	cust.set_morph_value("visor_closed", 0.9)
	var excl_ok := is_equal_approx(cust.get_morph_value("brow_ridge"), 0.0)

	# Deterministic seeded generation & preset round-trip + Undo/Redo
	var seed_a := cust.randomize_character(777, true)
	var seed_b := cust.randomize_character(777, true)
	var seed_det := (
		JSON.stringify(seed_a["values"], "", true) == JSON.stringify(seed_b["values"], "", true)
	)

	cust.set_morph_value("jaw_width", 0.77)
	var exported := cust.export_preset_dict("jaw_test")
	cust.undo()
	var undo_ok := not is_equal_approx(cust.get_morph_value("jaw_width"), 0.77)
	cust.redo()
	var redo_ok := is_equal_approx(cust.get_morph_value("jaw_width"), 0.77)

	cust.reset_all()
	var restore_res := cust.apply_preset_dict(exported, true)
	var roundtrip_ok := (
		bool(restore_res["ok"]) and is_equal_approx(cust.get_morph_value("jaw_width"), 0.77)
	)

	# Strict missing morph rejection
	var bad_preset := {"schema_version": "1.0.0", "values": {"ghost_morph": 0.5}}
	var bad_res := cust.apply_preset_dict(bad_preset, true)

	host_root.remove_child(char_root)
	char_root.free()

	var ok := (
		int(disc["discovered_morph_count"]) == 8
		and sym_ok
		and asym_ok
		and excl_ok
		and seed_det
		and undo_ok
		and redo_ok
		and roundtrip_ok
		and not bool(bad_res["ok"])
	)
	return _rec("05_morph_customization_full_matrix", ok, "morphs=8 seed_det=%s" % str(seed_det))


static func _test_locomotion_layering_events_rootmotion_and_lod(host_root: Window) -> Dictionary:
	var loco := ElysiumCharacterRuntime.LocomotionStateMachine.new()
	var s_idle := str(loco.step_locomotion(0.0, 0.0, true, false, false, 0.016)["state"])
	var s_walk := str(loco.step_locomotion(1.2, 0.0, true, false, false, 0.016)["state"])
	var s_run := str(loco.step_locomotion(3.5, 0.0, true, false, false, 0.016)["state"])
	var s_sprint := str(loco.step_locomotion(6.0, 0.0, true, false, true, 0.016)["state"])
	var s_jump := str(loco.step_locomotion(3.0, 4.5, false, true, false, 0.016)["state"])
	var s_fall := str(loco.step_locomotion(3.0, -2.0, false, false, false, 0.016)["state"])
	var s_land := str(loco.step_locomotion(0.5, 0.0, true, false, false, 0.016)["state"])

	# Layer blender + event dispatcher wraparound + LOD budgeter
	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("RuntimeHero")
	var char_root := bundle["root"] as Node3D
	host_root.add_child(char_root)
	var lib := bundle["anim_library"] as AnimationLibrary
	var blender := ElysiumCharacterRuntime.AnimationLayerBlender.new()
	blender.set_upper_body_action("upper_wave", 1.0, 20.0)
	blender.step_weights(0.1)
	var posed_bones := blender.apply_layered_pose(
		bundle["skeleton"] as Skeleton3D,
		lib.get_animation("walk"),
		0.3,
		lib.get_animation("upper_wave"),
		0.2
	)
	var rm := ElysiumCharacterRuntime.RootMotionCoordinator.new()
	var ctrl_disp := rm.compute_step_displacement(Vector3(0.0, 0.0, 2.0), 0.5)

	host_root.remove_child(char_root)
	char_root.free()

	var ev := ElysiumCharacterRuntime.AnimationEventDispatcher.new()
	ev.register_event("walk", 0.25, "footstep_l")
	ev.register_event("walk", 0.75, "footstep_r")
	var wrap_hits := ev.advance_and_collect("walk", 0.70, 0.30, 1.0, true)

	var lod := ElysiumCharacterRuntime.AnimationLODBudgeter.new()
	lod.max_skeleton_updates_per_frame = 2
	var obs: Array[Dictionary] = [
		{"char_id": "c1", "distance": 3.0, "visible": true},
		{"char_id": "c2", "distance": 5.0, "visible": true},
		{"char_id": "c3", "distance": 8.0, "visible": true},
	]
	var f1 := lod.plan_frame_updates(obs, 0.016)
	var f2 := lod.plan_frame_updates(obs, 0.016)

	var ok := (
		s_idle == "IDLE"
		and s_walk == "WALK"
		and s_run == "RUN"
		and s_sprint == "SPRINT"
		and s_jump == "JUMP"
		and s_fall == "FALL"
		and s_land == "LAND"
		and posed_bones >= 4
		and (ctrl_disp["delta_position"] as Vector3).is_equal_approx(Vector3(0.0, 0.0, 1.0))
		and wrap_hits.size() == 2
		and f1.size() == 2
		and f2.size() == 2
	)
	return _rec("06_locomotion_layers_events_and_lod", ok, "transitions=%d" % loco.transition_count)


static func _test_editor_dock_undo_redo_and_export(
	host_root: Window, export_dir: String
) -> Dictionary:
	var dock := ElysiumCharacterAnimationDock.new()
	dock._ready()
	var mock_ur := _MockEditorUndoRedo.new()
	dock.set_undo_redo(mock_ur)

	var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character("DockHero")
	var char_root := bundle["root"] as Node3D
	host_root.add_child(char_root)

	var meshes: Array[MeshInstance3D] = [bundle["mesh_instance"] as MeshInstance3D]
	var sk_rep := dock.inspect_skeleton_node(bundle["skeleton"] as Skeleton3D, meshes, true)
	dock.inspect_animation_setup(
		bundle["anim_player"] as AnimationPlayer, bundle["anim_tree"] as AnimationTree
	)

	dock.set_bone_override_with_undo("clavicle_l", "LeftShoulder")
	var after_do := dock.get_retarget_overrides().has("clavicle_l")
	mock_ur.undo_last()
	var after_undo := not dock.get_retarget_overrides().has("clavicle_l")

	var cust := ElysiumMorphCustomizer.new()
	cust.bind_meshes(meshes)
	dock.bind_morph_customizer(cust)
	dock.set_morph_with_undo("body_bulk", 0.8)
	var morph_do := is_equal_approx(cust.get_morph_value("body_bulk"), 0.8)
	mock_ur.undo_last()
	var morph_undo := is_equal_approx(cust.get_morph_value("body_bulk"), 0.0)

	var exported_ok := true
	if not export_dir.is_empty():
		exported_ok = dock.export_last_report_json(export_dir.path_join("dock_export.json"))

	var startup_auto := dock.auto_executed_on_startup
	host_root.remove_child(char_root)
	char_root.free()
	dock.free()

	var ok := (
		(not startup_auto)
		and bool(sk_rep["valid"])
		and after_do
		and after_undo
		and morph_do
		and morph_undo
		and exported_ok
	)
	return _rec("07_editor_dock_undo_redo_and_export", ok, "undo_verified=true")


static func _test_repeated_spawn_destroy_leak_diagnostics(host_root: Window) -> Dictionary:
	var base_orphans := int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
	var base_children := host_root.get_child_count()

	for i in range(100):
		var bundle := ElysiumProceduralCharacterFactory.build_valid_humanoid_character(
			"CycleChar_%d" % i
		)
		var c_root := bundle["root"] as Node3D
		host_root.add_child(c_root)
		host_root.remove_child(c_root)
		c_root.free()

	var post_orphans := int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
	var post_children := host_root.get_child_count()
	var leaked_orphans := maxi(post_orphans - base_orphans, 0)
	var leaked_children := maxi(post_children - base_children, 0)
	var ok := leaked_orphans == 0 and leaked_children == 0
	return _rec(
		"08_spawn_destroy_100_cycles_zero_leaks",
		ok,
		"leaked_orphans=%d leaked_children=%d" % [leaked_orphans, leaked_children]
	)


static func _rec(test_id: String, passed: bool, detail: String) -> Dictionary:
	return {"test_id": test_id, "passed": passed, "detail": detail}


class _MockEditorUndoRedo:
	extends RefCounted
	var _do_fn: Callable = Callable()
	var _undo_fn: Callable = Callable()

	func create_action(_name: String) -> void:
		pass

	func add_do_method(obj: Object, method: String, a: Variant, b: Variant) -> void:
		_do_fn = func() -> void: obj.call(method, a, b)

	func add_undo_method(obj: Object, method: String, a: Variant, b: Variant) -> void:
		_undo_fn = func() -> void: obj.call(method, a, b)

	func commit_action() -> void:
		if _do_fn.is_valid():
			_do_fn.call()

	func undo_last() -> void:
		if _undo_fn.is_valid():
			_undo_fn.call()
