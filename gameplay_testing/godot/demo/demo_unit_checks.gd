@tool
class_name ElysiumDemoUnitChecks
extends RefCounted


static func run_all_in_engine_checks(
	host_root: Window,
	isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator,
	canary_dir: String
) -> Array[Dictionary]:
	var results: Array[Dictionary] = []
	results.append(_check_state_assertions())
	results.append(_check_input_provenance_and_release_on_failure(host_root))
	results.append(_check_event_assertions_and_signal_cleanup())
	results.append(_check_canary_profile_protection(canary_dir))
	results.append(_check_ui_three_tiers(host_root))
	results.append(_check_editor_panel_no_autorun_and_undo())
	results.append(_check_failure_bundle_redaction(isolator))
	results.append(_check_regression_registry())
	return results


static func _check_state_assertions() -> Dictionary:
	var eng := ElysiumStateAssertionEngine.new()
	eng.assert_equals(42, 42, "s1")
	eng.assert_not_equals("zone_a", "zone_b", "s2")
	eng.assert_approx(10.004, 10.0, 0.01, "s3")
	eng.assert_in_range(75.0, 0.0, 100.0, "s4")
	eng.assert_not_null({"hp": 100}, "s5")

	var temp_node := Node3D.new()
	eng.assert_node_alive(temp_node, "s6_alive")
	temp_node.free()

	eng.assert_state_transition("ALIVE", "EQUIPPED", {"ALIVE": ["EQUIPPED"]}, "s7")
	eng.assert_collection_contains(["herb", "blade"], "blade", "s8")
	eng.assert_disjoint_sets(["blade"], ["herb"], "s9")
	eng.assert_distance_3d_lte(Vector3.ZERO, Vector3(1.0, 0.0, 0.0), 1.5, "s10")
	eng.assert_distance_2d_lte(Vector2.ZERO, Vector2(0.5, 0.5), 1.0, "s11")
	eng.assert_vital_bounds(80.0, 100.0, 50.0, 100.0, "s12")
	eng.assert_single_reward_grant({"bounty_1": 1}, "bounty_1", "s13")
	eng.assert_freed_npc_no_pending_tasks(null, {"npc_01": 0}, "npc_01", "s14")
	eng.assert_custom(func() -> bool: return 2 + 2 == 4, "s15")

	var failures := eng.get_failures()
	return _make_result(
		"unit_01_state_assertion_engine",
		failures.is_empty(),
		"Verified 15 state assertion types" if failures.is_empty() else str(failures[0]["message"])
	)


static func _check_input_provenance_and_release_on_failure(host_root: Window) -> Dictionary:
	var ctrl := ElysiumInputSimulationController.new()
	ctrl.target_viewport = host_root
	ctrl.press_key(KEY_W, true, false)
	ctrl.press_mouse_button(MOUSE_BUTTON_LEFT, Vector2(32.0, 32.0))
	var ev_res := ctrl.trigger_action_event("test_sprint_ev", true, 0.8)
	var dir_res := ctrl.trigger_action_direct("test_crouch_dir", true, 1.0)
	ctrl.press_joypad_button(JOY_BUTTON_A, true, 0)
	ctrl.set_joypad_axis(JOY_AXIS_LEFT_X, 2.5, 0)
	ctrl.hold_action_for_duration("test_timed_hold", 0.2, true)

	var before_held := int(ctrl.get_held_summary()["total_held"])
	ctrl.step_timers(0.25)
	# Simulate an aborted/failed scenario teardown releasing all remaining held inputs!
	var released := ctrl.release_all_inputs()
	var after_held := int(ctrl.get_held_summary()["total_held"])
	var action_still_pressed := (
		Input.is_action_pressed("test_sprint_ev") or Input.is_action_pressed("test_crouch_dir")
	)
	var ok := (
		str(ev_res["delivery_mode"]) == ElysiumInputSimulationController.DELIVERY_GODOT_EVENT
		and str(dir_res["delivery_mode"]) == ElysiumInputSimulationController.DELIVERY_DIRECT_ACTION
		and before_held >= 6
		and released >= 5
		and after_held == 0
		and not action_still_pressed
	)
	return _make_result(
		"unit_02_input_provenance_and_teardown_release",
		ok,
		"Held=%d -> Released=%d -> Remaining=%d" % [before_held, released, after_held]
	)


static func _check_event_assertions_and_signal_cleanup() -> Dictionary:
	var ev := ElysiumEventAssertionEngine.new()
	var world := ElysiumDemoGameWorld.new()
	world.reset_world(42)
	var watched := ev.watch_signal(world, "reward_granted", "sig_reward", 1)
	var counter := [0]
	var poll_res := ev.poll_until(
		func() -> bool: return int(counter[0]) >= 3,
		func() -> void: counter[0] = int(counter[0]) + 1,
		5,
		"poll_step"
	)
	ev.record_event("quest_started")
	world.reward_granted.emit("bounty_1")
	ev.record_event("quest_finished")

	var r_once := ev.assert_event_exactly_once("sig_reward", "ev_once")
	var r_abs := ev.assert_event_absent("unexpected_crash", "ev_absent")
	var order_list: Array[String] = ["quest_started", "sig_reward", "quest_finished"]
	var r_ord := ev.assert_events_in_order(order_list, "ev_order")
	var r_stab := ev.assert_stable_for_frames(
		func() -> bool: return true, func() -> void: pass, 3, "ev_stable"
	)
	ev.disconnect_all()
	var remaining_bindings := ev.get_active_signal_binding_count()
	var ok := (
		watched
		and bool(poll_res["passed"])
		and bool(r_once["passed"])
		and bool(r_abs["passed"])
		and bool(r_ord["passed"])
		and bool(r_stab["passed"])
		and remaining_bindings == 0
	)
	return _make_result(
		"unit_03_event_assertions_and_listener_cleanup",
		ok,
		"Active signal bindings after disconnect_all: %d" % remaining_bindings
	)


static func _check_canary_profile_protection(canary_dir: String) -> Dictionary:
	if canary_dir.is_empty():
		return _make_result("unit_04_canary_profile_isolation", true, "No external canary_dir arg")
	var probe := ElysiumProfileAndSaveTesting.TestProfileIsolator.new()
	var init_res := probe.initialize_isolated_profile(canary_dir, "hostile_attempt")
	var clean_res := probe.cleanup_isolated_profile()
	var canary_file := canary_dir.path_join("DO_NOT_TOUCH_USER_SAVE.json")
	var canary_intact := FileAccess.file_exists(canary_file)
	var ok := (
		not bool(init_res.get("ok", true)) and not bool(clean_res.get("ok", true)) and canary_intact
	)
	return _make_result(
		"unit_04_canary_profile_isolation",
		ok,
		"Protected canary refused write/delete and remained intact=%s" % str(canary_intact)
	)


static func _check_ui_three_tiers(host_root: Window) -> Dictionary:
	var helper := ElysiumUIStressAndPerf.UITestHelper.new()
	var btn := Button.new()
	btn.name = "TestMenuButton"
	btn.text = "Confirm"
	btn.size = Vector2(120.0, 36.0)
	host_root.add_child(btn)

	var st_info := helper.inspect_control_state(btn)
	var click_info := helper.click_control_via_viewport(host_root, btn)
	var pix_info := helper.capture_rendered_viewport_stats(host_root)

	host_root.remove_child(btn)
	btn.free()

	var is_headless := (
		DisplayServer.get_name() == "headless"
		or RenderingServer.get_current_rendering_method() == "dummy"
	)
	var pix_ok := (not bool(pix_info["ok"])) if is_headless else bool(pix_info["ok"])
	var ok := bool(st_info["ok"]) and bool(click_info["ok"]) and pix_ok
	return _make_result(
		"unit_05_ui_three_tier_verification",
		ok,
		"headless=%s pixel_capture_ok=%s" % [str(is_headless), str(pix_info["ok"])]
	)


static func _check_editor_panel_no_autorun_and_undo() -> Dictionary:
	var panel := ElysiumGameplayTestEditorPanel.new()
	panel._ready()
	var auto_ran := panel.auto_executed_on_open
	var scen_dir := ProjectSettings.globalize_path("res://demo/scenarios")
	var loaded_cnt := panel.load_scenarios_from_dir_static(scen_dir)

	var mock_ur := _MockUndoRedo.new()
	panel.set_undo_redo(mock_ur)
	var edited := panel.apply_skip_reason_with_undo("02_combat_death_respawn", "TempSkip")
	var after_do := str(
		panel.get_registry().get_scenario("02_combat_death_respawn").get("skip_reason", "")
	)
	mock_ur.undo_last()
	var after_undo := str(
		panel.get_registry().get_scenario("02_combat_death_respawn").get("skip_reason", "")
	)
	panel.free()

	var ok := (
		(not auto_ran)
		and loaded_cnt >= 5
		and edited
		and after_do == "TempSkip"
		and after_undo == ""
	)
	return _make_result(
		"unit_06_editor_panel_static_and_undo_redo",
		ok,
		"loaded=%d after_do='%s' after_undo='%s'" % [loaded_cnt, after_do, after_undo]
	)


static func _check_failure_bundle_redaction(
	isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator
) -> Dictionary:
	var rec := ElysiumFailureAndRegression.FailureReproductionRecorder.new(isolator)
	var ctx := ElysiumScenarioAndContext.GameplayTestContext.new()
	ctx.scenario_id = "redaction_probe"
	ctx.variables = {
		"player_hp": 50,
		"github_token": "ghp_SUPER_SECRET_VALUE",
		"api_secret_key": "sk_LIVE_DO_NOT_LEAK",
	}
	var doc := {
		"scenario_id": "redaction_probe",
		"steps": [{"step_id": "s1", "type": "wait_ready", "params": {}}],
	}
	var res := rec.record_failure_bundle(ctx, doc, "s1", "FAIL", "Simulated failure", 1)
	if not bool(res.get("ok", false)):
		return _make_result("unit_07_repro_bundle_secret_redaction", false, str(res))
	var raw := FileAccess.get_file_as_string(str(res["bundle_path"]))
	var leaked := raw.contains("ghp_SUPER_SECRET_VALUE") or raw.contains("sk_LIVE_DO_NOT_LEAK")
	var has_redacted := raw.contains("<REDACTED>")
	return _make_result(
		"unit_07_repro_bundle_secret_redaction",
		(not leaked) and has_redacted,
		"Secrets redacted=%s leaked=%s" % [str(has_redacted), str(leaked)]
	)


static func _check_regression_registry() -> Dictionary:
	var reg := ElysiumFailureAndRegression.RegressionTestRegistry.new()
	reg.register_regression("BUG-101", "04_npc_cancel_and_idempotent_reward", "quests", "P0")
	var buggy := {
		"results": [{"scenario_id": "04_npc_cancel_and_idempotent_reward", "status": "FAIL"}]
	}
	var fixed := {
		"results": [{"scenario_id": "04_npc_cancel_and_idempotent_reward", "status": "PASS"}]
	}
	var cmp := reg.compare_buggy_vs_fixed(buggy, fixed)
	var ok := bool(cmp["all_regressions_verified"])
	return _make_result("unit_08_regression_registry_before_after", ok, "Verified BUG-101")


static func _make_result(sid: String, ok: bool, msg: String) -> Dictionary:
	return {
		"scenario_id": sid,
		"name": sid,
		"status": "PASS" if ok else "FAIL",
		"duration_ms": 0.2,
		"failed_step_id": "" if ok else "assertion",
		"message": msg,
		"seed": 42,
		"attempt_count": 1,
		"attempt_history": ["PASS" if ok else "FAIL"],
		"initial_failure": "" if ok else msg,
	}


class _MockUndoRedo:
	extends RefCounted
	var _do_cb: Callable = Callable()
	var _undo_cb: Callable = Callable()

	func create_action(_name: String) -> void:
		pass

	func add_do_method(obj: Object, method: String, a: Variant, b: Variant) -> void:
		_do_cb = func() -> void: obj.call(method, a, b)

	func add_undo_method(obj: Object, method: String, a: Variant, b: Variant) -> void:
		_undo_cb = func() -> void: obj.call(method, a, b)

	func commit_action() -> void:
		if _do_cb.is_valid():
			_do_cb.call()

	func undo_last() -> void:
		if _undo_cb.is_valid():
			_undo_cb.call()
