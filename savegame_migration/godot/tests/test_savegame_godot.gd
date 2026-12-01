extends SceneTree


func _initialize() -> void:
	var user_args := OS.get_cmdline_user_args()
	var work_dir := ""
	var py_save := ""
	var gd_out := ""
	var exp_renderer := ""
	var idx := 0
	while idx < user_args.size():
		var tok := user_args[idx]
		if tok == "--work-dir" and idx + 1 < user_args.size():
			work_dir = user_args[idx + 1]
			idx += 2
		elif tok == "--py-save" and idx + 1 < user_args.size():
			py_save = user_args[idx + 1]
			idx += 2
		elif tok == "--gd-out" and idx + 1 < user_args.size():
			gd_out = user_args[idx + 1]
			idx += 2
		elif tok == "--expect-renderer" and idx + 1 < user_args.size():
			exp_renderer = user_args[idx + 1]
			idx += 2
		else:
			idx += 1

	var failures: Array[String] = []
	_verify_renderer(exp_renderer, failures)
	_test_cross_language_codec(py_save, gd_out, failures)
	_test_storage_autosave_and_snapshot_isolation(work_dir, failures)
	_test_demo_and_editor_panel(work_dir, failures)

	var summary := {
		"ok": failures.is_empty(),
		"godot_version": Engine.get_version_info().get("string", "unknown"),
		"rendering_method": RenderingServer.get_current_rendering_method(),
		"failures": failures,
	}
	print("SAVEGAME_GODOT_TEST_JSON:" + JSON.stringify(summary))
	quit(0 if failures.is_empty() else 1)


func _verify_renderer(expected: String, failures: Array[String]) -> void:
	if expected.is_empty():
		return
	var actual := RenderingServer.get_current_rendering_method()
	if actual != expected:
		failures.append("Renderer mismatch: expected '%s', got '%s'" % [expected, actual])


func _test_cross_language_codec(
	py_save_path: String, gd_out_path: String, failures: Array[String]
) -> void:
	if py_save_path.is_empty() or gd_out_path.is_empty():
		failures.append("Missing --py-save or --gd-out path")
		return
	var ser := ElysiumSaveSerializer.new()
	var parsed := ser.parse_strict_json(FileAccess.get_file_as_string(py_save_path))
	if not bool(parsed["ok"]):
		failures.append("Failed to parse Python save: " + str(parsed["error"]))
		return
	var doc: Dictionary = parsed["value"]
	var ver := ser.verify_container_integrity(doc)
	if not bool(ver["valid"]):
		failures.append("Python->Godot SHA-256 mismatch: " + str(ver.get("error", "invalid")))
		return

	var dec := ser.decode_domain_value(doc["payload"])
	if not bool(dec["ok"]):
		failures.append("Decode failed: " + str(dec["error"]))
		return
	var p: Dictionary = dec["value"]
	if int(p["int_max64"]) != 9223372036854775807:
		failures.append("INT64_MAX precision lost in GDScript")
	if int(p["int_min64"]) != (-9223372036854775807 - 1):
		failures.append("INT64_MIN precision lost in GDScript")
	if (
		typeof(p["vec3"]) != TYPE_VECTOR3
		or not (p["vec3"] as Vector3).is_equal_approx(Vector3(1.25, -2.5, 3.75))
	):
		failures.append("Vector3 decode mismatch")
	if typeof(p["xform3d"]) != TYPE_TRANSFORM3D:
		failures.append("Transform3D decode mismatch")

	# Duplicate JSON key must be rejected by StrictJsonReader!
	var dup_check := ser.parse_strict_json('{"a": 1, "a": 2}')
	if bool(dup_check["ok"]) or str(dup_check["error"]) != "duplicate_json_key":
		failures.append("Duplicate JSON key was not rejected in GDScript")

	# Mutate in Godot and write container back for Python SHA-256 verification!
	p["godot_roundtrip_ok"] = true
	p["vec2"] = Vector2(64.0, -32.5)
	var storage := ElysiumTransactionalStorage.new()
	storage.configure_root(gd_out_path.get_base_dir().path_join("gd_repo"))
	var saved := (
		storage
		. save_slot(
			{
				"profile_id": "cross_prof",
				"slot_id": "from_godot",
				"payload": p,
				"schema_version": 3,
				"display_name": "Saved By Godot",
			}
		)
	)
	if not bool(saved["ok"]):
		failures.append("Godot save_slot failed: " + str(saved.get("error", "")))
		return
	var gd_slot_p := storage.slot_path("cross_prof", "from_godot")
	DirAccess.copy_absolute(gd_slot_p, gd_out_path)


func _test_storage_autosave_and_snapshot_isolation(
	work_dir: String, failures: Array[String]
) -> void:
	var storage := ElysiumTransactionalStorage.new()
	storage.configure_root(work_dir.path_join("sched_saves"))

	# Reject Windows reserved names in GDScript too
	var bad_res := storage.save_slot({"profile_id": "CON", "slot_id": "slot1", "payload": {"x": 1}})
	if bool(bad_res["ok"]):
		failures.append("GDScript allowed Windows reserved profile_id CON")

	var sched := ElysiumAutosaveScheduler.new()
	sched.min_cooldown_sec = 10.0

	# Snapshot isolation: mutate caller dictionary AFTER queueing autosave!
	var live_gameplay_state := {"gold": 500, "inventory": ["sword"]}
	var q1 := sched.request_event_autosave("p1", live_gameplay_state, 1, "autosave_01")
	var q2 := sched.request_event_autosave("p1", live_gameplay_state, 1, "autosave_01")
	if q1 != "queued" or q2 != "deduplicated_updated_snapshot":
		failures.append("Autosave deduplication failed: %s / %s" % [q1, q2])

	# Mutate live dictionary BEFORE scheduler executes step()!
	live_gameplay_state["gold"] = 999999
	(live_gameplay_state["inventory"] as Array).append("corrupted_mutation")

	# Enqueue manual save -> must preempt autosave even during cooldown!
	sched.enqueue_manual_save("p1", "manual_01", {"gold": 120}, 1, "Manual Preempt")
	var ran_first := sched.step(0.1, storage)
	if ran_first != 1:
		failures.append("Manual save did not execute first")

	# Cooldown is now 10s, so autosave waits until cooldown elapses
	if sched.step(1.0, storage) != 0:
		failures.append("Autosave ignored min_cooldown_sec")
	if sched.step(10.0, storage) != 1:
		failures.append("Autosave did not run after cooldown elapsed")

	var loaded_auto := storage.load_slot("p1", "autosave_01", true)
	var auto_payload: Dictionary = (loaded_auto["container"] as Dictionary)["payload"]
	if int(auto_payload["gold"]) != 500 or (auto_payload["inventory"] as Array).size() != 1:
		failures.append("Snapshot isolation failed: live mutation leaked into autosave")


func _test_demo_and_editor_panel(work_dir: String, failures: Array[String]) -> void:
	var demo := ElysiumDemoSavegameController.new()
	root.add_child(demo)
	var demo_out := demo.run_synthetic_workflow(work_dir.path_join("demo_saves"))
	if not bool(demo_out.get("ok", false)):
		failures.append("Demo workflow failed: " + JSON.stringify(demo_out))

	var panel := ElysiumSavegameEditorPanel.new()
	panel.schema_validators = demo.validators
	panel.migrator = demo.migrator
	root.add_child(panel)
	panel._build_ui()
	panel.configure_save_root(work_dir.path_join("demo_saves"))

	var slot_file := work_dir.path_join("demo_saves").path_join(
		"profiles/hero_profile/slots/slot_01.esav.json"
	)
	var ins := panel.inspect_save_file(slot_file)
	if not bool(ins.get("ok", false)) or not bool(ins.get("read_only", false)):
		failures.append("Editor panel inspection failed: " + JSON.stringify(ins))
	if panel.get_rendered_tree_node_count() <= 0:
		failures.append("Editor panel Tree rendered 0 nodes")

	var v1_sample := ProjectSettings.globalize_path(
		"res://demo/sample_saves/v1_legacy_flat.esav.json"
	)
	var dry := panel.run_dry_migration_preview(v1_sample, 3)
	if not bool(dry.get("ok", false)) or not bool(dry.get("dry_run", false)):
		failures.append("Editor dry-run migration failed")

	var exp_ok := panel.export_inspection_report("user://test_panel_export.json", "json")
	if not exp_ok:
		failures.append("Editor report export to user:// failed")
	else:
		DirAccess.remove_absolute(ProjectSettings.globalize_path("user://test_panel_export.json"))

	panel.free()
	demo.manager.free()
	demo.free()
