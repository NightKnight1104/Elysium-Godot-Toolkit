extends SceneTree

var _warmup_frames := 0
var _executed := false


func _process(_delta: float) -> bool:
	if _executed:
		return false
	_warmup_frames += 1
	if _warmup_frames < 2:
		return false
	_executed = true
	var exit_code := _run_requested_mode()
	quit(exit_code)
	return true


func _run_requested_mode() -> int:
	var opts := _parse_user_args(OS.get_cmdline_user_args())
	var mode := str(opts.get("mode", "suite"))
	if mode == "crash_without_output":
		return 2
	if mode == "hang_simulation":
		OS.delay_msec(15000)
		return 0

	var profile_root := str(opts.get("profile-root", ""))
	var isolator := ElysiumProfileAndSaveTesting.TestProfileIsolator.new()
	var iso_res := isolator.initialize_isolated_profile(profile_root, "harness")
	if not bool(iso_res.get("ok", false)):
		push_error("Profile isolation refused: " + str(iso_res))
		return 2

	var rc := 0
	if mode == "persistence_phase1":
		rc = _run_persistence_phase1(opts, isolator)
	elif mode == "persistence_phase2":
		rc = _run_persistence_phase2(opts, isolator)
	elif mode == "stress":
		rc = _run_stress_mode(opts, isolator)
	else:
		rc = _run_suite_mode(opts, isolator)
	return rc


func _run_suite_mode(
	opts: Dictionary, isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator
) -> int:
	var mutator := str(opts.get("mutator", ""))
	var tag_filter := str(opts.get("tag", ""))
	var scen_filter := str(opts.get("scenario", ""))
	var seed_override := int(opts.get("seed", "0"))
	var retries := int(opts.get("retries", "0"))
	var include_units := str(opts.get("include-units", "false")) == "true"
	var canary_dir := str(opts.get("canary-dir", ""))

	var host_node := Node3D.new()
	host_node.name = "GameplayTestHost"
	root.add_child(host_node)

	var world := ElysiumDemoGameWorld.new()
	world.active_mutator = mutator
	world.host_parent = host_node
	world.save_adapter = ElysiumProfileAndSaveTesting.SavegameTestAdapter.new(isolator)

	var registry := ElysiumScenarioAndContext.new()
	var adapter := ElysiumGameplayActionAdapter.new()
	world.register_all_demo_actions(adapter, registry)
	_load_demo_scenarios_into(registry, seed_override)

	var input_ctrl := ElysiumInputSimulationController.new()
	input_ctrl.target_viewport = root
	var event_eng := ElysiumEventAssertionEngine.new()
	var recorder := ElysiumFailureAndRegression.FailureReproductionRecorder.new(isolator)
	var runner := ElysiumGameplayTestRunner.new()
	runner.max_retries = retries

	var current_baseline := [{}]
	var leak_failure_msg := [""]

	runner.setup_callback = func(
		ctx: ElysiumScenarioAndContext.GameplayTestContext, doc: Dictionary
	) -> bool:
		var s_val := int(doc.get("seed", 42))
		world.reset_world(s_val)
		event_eng.clear_events()
		event_eng.watch_signal(world, "enemy_defeated", "enemy_defeated", 1)
		event_eng.watch_signal(world, "reward_granted", "reward_granted", 1)
		event_eng.watch_signal(world, "player_died", "player_died", 0)
		event_eng.watch_signal(world, "player_respawned", "player_respawned", 0)
		ctx.state_provider = func() -> Dictionary: return world.get_snapshot()
		current_baseline[0] = world.lifecycle.capture_baseline(host_node, event_eng)
		leak_failure_msg[0] = ""
		return true

	runner.step_executor = func(
		ctx: ElysiumScenarioAndContext.GameplayTestContext, step: Dictionary
	) -> Dictionary:
		return _execute_demo_step(ctx, step, world, adapter, input_ctrl, event_eng)

	runner.on_failure_recorder = func(
		ctx: ElysiumScenarioAndContext.GameplayTestContext,
		doc: Dictionary,
		failed_step: String,
		status: String,
		msg: String,
		attempt: int
	) -> void:
		ctx.input_trace = input_ctrl.get_trace()
		ctx.event_trace = event_eng.get_events()
		recorder.record_failure_bundle(ctx, doc, failed_step, status, msg, attempt, root)

	runner.teardown_callback = func(
		_ctx: ElysiumScenarioAndContext.GameplayTestContext, _doc: Dictionary
	) -> void:
		input_ctrl.release_all_inputs()
		event_eng.disconnect_all()
		world.lifecycle.teardown_active_scene()
		var leaks := world.lifecycle.detect_leaks(
			current_baseline[0] as Dictionary, host_node, event_eng
		)
		if not bool(leaks["clean"]):
			leak_failure_msg[0] = "Resource/orphan leak detected: " + JSON.stringify(leaks)
		world.cleanup_intentional_leaks()

	var selected := registry.select_scenarios(tag_filter, scen_filter)
	var results: Array[Dictionary] = []
	var t0_usec := Time.get_ticks_usec()
	for doc in selected:
		var r := runner.run_scenario_with_retries(doc)
		if not str(leak_failure_msg[0]).is_empty() and str(r["status"]) == "PASS":
			r["status"] = "FAIL"
			r["failed_step_id"] = "teardown_leak_check"
			r["message"] = str(leak_failure_msg[0])
		results.append(r)

	if include_units:
		for u_res in ElysiumDemoUnitChecks.run_all_in_engine_checks(root, isolator, canary_dir):
			results.append(u_res)

	root.remove_child(host_node)
	host_node.free()

	var summary := ElysiumGameplayTestRunner.summarize_suite_results(
		results, float(Time.get_ticks_usec() - t0_usec) / 1000.0, false
	)
	summary["repro_bundles"] = recorder.get_recorded_bundle_paths()
	_write_json_file(str(opts.get("json-out", "")), summary)
	return int(summary["exit_code"])


func _run_persistence_phase1(
	opts: Dictionary, isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator
) -> int:
	opts["scenario"] = "01_e2e_rpg_journey"
	var rc := _run_suite_mode(opts, isolator)
	if rc != 0:
		return rc

	var save_ad := ElysiumProfileAndSaveTesting.SavegameTestAdapter.new(isolator)
	var loaded := save_ad.load_state("e2e_hero", "slot_01")
	if not bool(loaded.get("ok", false)):
		return 1

	# Save a second distinct profile (`profile_beta`) to prove zero cross-profile contamination!
	(
		save_ad
		. save_state(
			"profile_beta",
			"slot_01",
			{
				"zone_id": "zone_a",
				"player_pos": [9.0, 0.9, 9.0],
				"attributes": {"hp": 55.0, "max_hp": 100.0, "gold": 777},
				"inventory": ["beta_exclusive_ring"],
				"equipped_weapon": "",
				"storage_chest": [],
				"quests": {},
				"persistent_world_ids": [],
			}
		)
	)
	# Also write a v1.0 legacy test save & backup-protected save before exiting Process #1!
	var v1_slot := isolator.resolve_profile_slot_path("legacy_hero", "slot_v1", ".sav.json")
	_write_json_file(
		str(v1_slot["path"]),
		{
			"schema_version": "1.0",
			"profile_id": "legacy_hero",
			"saved_by_pid": OS.get_process_id(),
			"legacy_state":
			{
				"zone": "zone_a",
				"pos": [1.0, 0.9, 2.0],
				"hp": 88.0,
				"gold": 120,
				"items_csv": "copper_key, torch",
				"weapon": "rusty_dagger",
			},
		}
	)
	save_ad.save_state("backup_hero", "slot_bak", loaded["state"] as Dictionary)
	# Overwrite a second time so `.sav.bak.json` exists, then corrupt the primary `.sav.json`!
	var second_save := save_ad.save_state("backup_hero", "slot_bak", loaded["state"] as Dictionary)
	var corrupt_path := str(second_save["path"])
	var wf := FileAccess.open(corrupt_path, FileAccess.WRITE)
	if wf != null:
		wf.store_string("{corrupted_json_across_restart")
		wf.close()

	var meta_path := isolator.root_dir.path_join("phase1_expected_snapshot.json")
	_write_json_file(
		meta_path,
		{
			"phase1_pid": OS.get_process_id(),
			"phase1_instance_id": OS.get_environment("ELYSIUM_PROCESS_INSTANCE_ID"),
			"hero_state": loaded["state"],
		}
	)
	return 0


func _run_persistence_phase2(
	opts: Dictionary, isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator
) -> int:
	var meta_path := isolator.root_dir.path_join("phase1_expected_snapshot.json")
	if not FileAccess.file_exists(meta_path):
		return 2
	var j := JSON.new()
	if j.parse(FileAccess.get_file_as_string(meta_path)) != OK:
		return 2
	var meta := j.data as Dictionary
	var p1_inst := str(meta.get("phase1_instance_id", "p1"))
	var p2_inst := OS.get_environment("ELYSIUM_PROCESS_INSTANCE_ID")

	var host_node := Node3D.new()
	root.add_child(host_node)
	var world := ElysiumDemoGameWorld.new()
	world.reset_world(101)
	world.host_parent = host_node
	world.save_adapter = ElysiumProfileAndSaveTesting.SavegameTestAdapter.new(isolator)

	var load_res := world.load_from_profile("e2e_hero", "slot_01")
	var cmp := ElysiumProfileAndSaveTesting.SavegameTestAdapter.compare_persisted_states(
		meta["hero_state"] as Dictionary, world.get_snapshot()
	)
	# Post-restart gameplay continuation: re-claiming reward must remain idempotent (count == 1)
	var adapter := ElysiumGameplayActionAdapter.new()
	var reg := ElysiumScenarioAndContext.new()
	world.register_all_demo_actions(adapter, reg)
	adapter.execute_action("claim_reward", {"reward_id": "courtyard_bounty"})
	adapter.execute_action("enter_portal", {"scene_path": "res://demo/zone_a_courtyard.tscn"})
	var post_snap := world.get_snapshot()

	# Verify multi-profile isolation, v1->v2 migration, corrupted-save rejection & backup fallback
	var beta_load := world.save_adapter.load_state("profile_beta", "slot_01")
	var v1_migrated := world.save_adapter.load_state("legacy_hero", "slot_v1")
	var corrupt_rejected := world.save_adapter.load_state("backup_hero", "slot_bak", false)
	var backup_recovered := world.save_adapter.load_state("backup_hero", "slot_bak", true)

	world.lifecycle.teardown_active_scene()
	root.remove_child(host_node)
	host_node.free()

	var hero_inv: Array = post_snap["inventory"]
	var p_ids: Array = post_snap["persistent_world_ids"]
	var all_ok := (
		p1_inst != p2_inst
		and bool(load_res.get("ok", false))
		and bool(cmp["passed"])
		and not hero_inv.has("beta_exclusive_ring")
		and int((post_snap["reward_grant_counts"] as Dictionary).get("courtyard_bounty", 0)) == 1
		and p_ids.has("enemy_guard_01_defeated")
		and bool(beta_load.get("ok", false))
		and bool(v1_migrated.get("ok", false))
		and str(v1_migrated.get("migrated_from", "")) == "1.0"
		and not bool(corrupt_rejected.get("ok", true))
		and bool(backup_recovered.get("ok", false))
		and bool(backup_recovered.get("restored_from_backup", false))
	)

	var res_entry := {
		"scenario_id": "persistence_phase2_restart_verification",
		"name": "Cross-Process Restart Persistence, Migration & Backup Recovery",
		"status": "PASS" if all_ok else "FAIL",
		"duration_ms": 2.5,
		"failed_step_id": "" if all_ok else "phase2_assert",
		"message": "Verified real OS process restart persistence" if all_ok else str(cmp),
	}
	var summary := ElysiumGameplayTestRunner.summarize_suite_results([res_entry], 2.5, false)
	_write_json_file(str(opts.get("json-out", "")), summary)
	return 0 if all_ok else 1


func _run_stress_mode(
	opts: Dictionary, isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator
) -> int:
	var iters := maxi(int(opts.get("iterations", "100")), 1)
	var host_node := Node3D.new()
	root.add_child(host_node)

	var world := ElysiumDemoGameWorld.new()
	world.reset_world(900)
	world.host_parent = host_node
	world.save_adapter = ElysiumProfileAndSaveTesting.SavegameTestAdapter.new(isolator)
	var adapter := ElysiumGameplayActionAdapter.new()
	var reg := ElysiumScenarioAndContext.new()
	world.register_all_demo_actions(adapter, reg)
	adapter.execute_action("gather_resource", {"item_id": "sunleaf_herb", "resource_id": "h1"})
	world.load_or_switch_zone("res://demo/zone_a_courtyard.tscn")

	var stress := ElysiumUIStressAndPerf.StressTestRunner.new()
	var perf := ElysiumUIStressAndPerf.PerformanceAssertions.new()
	var ev_eng := ElysiumEventAssertionEngine.new()

	var loop_res := stress.run_stress_loop(
		"combined_gameplay_stress",
		iters,
		host_node,
		func(idx: int) -> bool:
			var f_t0 := Time.get_ticks_usec()
			if idx % 20 == 0:
				var sc := (
					"res://demo/zone_b_vault.tscn"
					if (idx % 40 == 0)
					else "res://demo/zone_a_courtyard.tscn"
				)
				world.load_or_switch_zone(sc)
			var transient := Node3D.new()
			host_node.add_child(transient)
			host_node.remove_child(transient)
			transient.free()

			adapter.execute_action("deposit_to_container", {"item_id": "sunleaf_herb"})
			adapter.execute_action("withdraw_from_container", {"item_id": "sunleaf_herb"})
			adapter.execute_action("open_menu")
			adapter.execute_action("close_menu")
			if idx % 25 == 0:
				world.save_to_profile("stress_prof", "slot_s")
				world.load_from_profile("stress_prof", "slot_s")
			perf.record_frame_cpu_ms(float(Time.get_ticks_usec() - f_t0) / 1000.0)
			return true,
		ev_eng
	)
	world.lifecycle.teardown_active_scene()
	var final_leaks := stress.lifecycle.detect_leaks(
		{"host_child_count": 0, "orphan_node_count": 0, "active_signal_bindings": 0},
		host_node,
		ev_eng
	)
	root.remove_child(host_node)
	host_node.free()

	var p95_check := perf.assert_frame_p95_budget_ms(50.0, "stress_iter_p95")
	var all_ok := (
		bool(loop_res["passed"])
		and int(final_leaks["leaked_host_children"]) == 0
		and bool(p95_check["passed"])
	)
	var summary := {
		"suite_passed": all_ok,
		"aborted": false,
		"complete": true,
		"exit_code": 0 if all_ok else 1,
		"rendering_method": RenderingServer.get_current_rendering_method(),
		"godot_version": Engine.get_version_info().get("string", "unknown"),
		"os_name": OS.get_name(),
		"stress_result": loop_res,
		"performance_check": p95_check,
	}
	_write_json_file(str(opts.get("json-out", "")), summary)
	return 0 if all_ok else 1


func _execute_demo_step(
	ctx: ElysiumScenarioAndContext.GameplayTestContext,
	step: Dictionary,
	world: ElysiumDemoGameWorld,
	adapter: ElysiumGameplayActionAdapter,
	input_ctrl: ElysiumInputSimulationController,
	event_eng: ElysiumEventAssertionEngine
) -> Dictionary:
	var stype := str(step["type"])
	var step_id := str(step["step_id"])
	var params: Dictionary = step.get("params", {})
	var out := {}

	if stype in ["load_scene", "switch_scene"]:
		var l_res := world.load_or_switch_zone(str(params.get("scene_path", "")))
		out = {
			"status": "PASS" if bool(l_res.get("ok", false)) else "ERROR",
			"message": str(l_res.get("error", "Scene loaded")),
		}
	elif stype == "wait_ready":
		var sc := world.lifecycle.active_test_scene
		var ok_ready := sc != null and is_instance_valid(sc) and sc.is_node_ready()
		out = {"status": "PASS" if ok_ready else "FAIL", "message": "Scene ready check"}
	elif stype == "move_actor":
		world.move_player_to(params.get("target_pos", [0.0, 0.9, 0.0]) as Array)
		out = {"status": "PASS", "message": "Moved actor"}
	elif stype == "simulate_input":
		var in_res := input_ctrl.execute_declarative_input(params)
		out = {
			"status": "PASS" if bool(in_res.get("ok", false)) else "FAIL",
			"message": str(in_res.get("error", "Simulated input")),
		}
	elif stype == "execute_action":
		out = adapter.execute_action(str(params.get("action_id", "")), params, ctx)
	elif stype == "expect_event":
		var ev_res := event_eng.evaluate_declarative_event_expectation(params, step_id)
		out = {
			"status": "PASS" if bool(ev_res["passed"]) else "FAIL",
			"message": str(ev_res["message"]),
		}
	else:
		out = _execute_persistence_step(stype, params, world)
	return out


func _execute_persistence_step(
	stype: String, params: Dictionary, world: ElysiumDemoGameWorld
) -> Dictionary:
	var prof := str(params.get("profile_id", "default_prof"))
	var slot := str(params.get("slot_id", "slot_01"))
	if stype == "save_game":
		var s_res := world.save_to_profile(prof, slot)
		return {
			"status": "PASS" if bool(s_res.get("ok", false)) else "FAIL",
			"message": str(s_res.get("error", "Saved")),
		}
	if stype == "load_game":
		var l_res := world.load_from_profile(prof, slot)
		return {
			"status": "PASS" if bool(l_res.get("ok", false)) else "FAIL",
			"message": str(l_res.get("error", "Loaded")),
		}
	return {"status": "ERROR", "message": "Unhandled step type: " + stype}


func _load_demo_scenarios_into(registry: ElysiumScenarioAndContext, seed_override: int) -> void:
	var dir_p := ProjectSettings.globalize_path("res://demo/scenarios")
	var da := DirAccess.open(dir_p)
	if da == null:
		return
	var files: Array[String] = []
	da.list_dir_begin()
	var fn := da.get_next()
	while not fn.is_empty():
		if not da.current_is_dir() and fn.ends_with(".json"):
			files.append(fn)
		fn = da.get_next()
	da.list_dir_end()
	files.sort()
	for f in files:
		var res := registry.load_scenario_json_file(dir_p.path_join(f), true)
		if bool(res.get("ok", false)) and seed_override > 0:
			var sid := str(res["scenario_id"])
			var doc := registry.get_scenario(sid)
			doc["seed"] = seed_override
			registry.register_scenario(doc, true)


static func _parse_user_args(raw_args: PackedStringArray) -> Dictionary:
	var out := {}
	for item in raw_args:
		if item.begins_with("--") and item.contains("="):
			var eq := item.find("=")
			var k := item.substr(2, eq - 2)
			var v := item.substr(eq + 1)
			out[k] = v
	return out


static func _write_json_file(path: String, doc: Dictionary) -> void:
	if path.is_empty():
		return
	var base := path.get_base_dir()
	if not base.is_empty() and not DirAccess.dir_exists_absolute(base):
		DirAccess.make_dir_recursive_absolute(base)
	var wf := FileAccess.open(path, FileAccess.WRITE)
	if wf != null:
		wf.store_string(JSON.stringify(doc, "  "))
		wf.close()
