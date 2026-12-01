extends SceneTree

var _coord: ElysiumNavigationCoordinator = null
var _demo_world: ElysiumSyntheticNavWorld3D = null
var _exp_renderer := ""
var _stress_cycles := 100
var _frame := 0
var _failures: Array[String] = []


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	var i := 0
	while i < args.size():
		if args[i] == "--expect-renderer" and i + 1 < args.size():
			_exp_renderer = args[i + 1]
			i += 2
		elif args[i] == "--stress-cycles" and i + 1 < args.size():
			_stress_cycles = maxi(int(args[i + 1]), 10)
			i += 2
		else:
			i += 1

	_check_renderer()
	_test_pure_components_synchronously()

	_coord = ElysiumNavigationCoordinator.new()
	_coord.world_manager.create_managed_map("map_a", 0.25, 0.25, Vector3.UP, true)
	var nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(25.0, 25.0))
	_coord.world_manager.create_and_register_region("reg_a", "map_a", nm)
	if _coord.readiness.is_map_query_ready("map_a"):
		_failures.append("Map reported READY prematurely before first server sync")
	_coord.register_managed_agent("ag_early", "map_a", Vector3(-10.0, 0.0, -10.0))
	# Request before first physics sync stays queued safely without C++ sync errors.
	_coord.path_scheduler.request_path("ag_early", Vector3(10.0, 0.0, 10.0), true)

	# Register external map and free its RID so server flushes it before frame 6.
	var ext_rid := NavigationServer3D.map_create()
	_coord.world_manager.register_external_map("ext_map", ext_rid, true)
	NavigationServer3D.free_rid(ext_rid)

	_demo_world = ElysiumSyntheticNavWorld3D.new()
	_demo_world.controllable_agent_count = 16
	_demo_world.ensure_world_initialized(77, 16)


func _process(_delta: float) -> bool:
	_frame += 1
	_coord.step_frame(1.0 / 60.0)
	_demo_world.step_demo_world(1.0 / 60.0, true)

	if _frame < 6:
		return false

	_verify_live_navigation_and_demo_after_sync()
	_test_freed_rid_and_readiness_timeout()
	_test_editor_panel_and_undo_redo()
	_run_lifecycle_stress_transitions(_stress_cycles)

	_coord.shutdown()
	_verify_zero_post_shutdown_remnants(_coord)
	_demo_world.shutdown_world()
	_demo_world.free()

	var out := {
		"ok": _failures.is_empty(),
		"godot_version": Engine.get_version_info().get("string", "unknown"),
		"rendering_method": RenderingServer.get_current_rendering_method(),
		"stress_cycles": _stress_cycles,
		"failures": _failures,
	}
	print("NAV_AI_GODOT_TEST_JSON:" + JSON.stringify(out))
	return true


func _check_renderer() -> void:
	if _exp_renderer.is_empty():
		return
	var actual := RenderingServer.get_current_rendering_method()
	if actual != _exp_renderer:
		_failures.append("Renderer mismatch: expected '%s', got '%s'" % [_exp_renderer, actual])


func _test_pure_components_synchronously() -> void:
	_test_priority_fifo_dedup_and_starvation_aging()
	_test_path_cache_floors_profiles_and_lru()
	_test_ai_lod_hysteresis_multi_observer_and_combat()
	_test_spatial_index_negative_multifloor_and_teleport()
	_test_stuck_exemptions_and_bounded_recovery()
	_test_crowd_behavior_perception_and_owner_pruning()


func _test_priority_fifo_dedup_and_starvation_aging() -> void:
	var diag := ElysiumNavigationDiagnostics.new()
	var wm := ElysiumNavigationWorldManager.new(null, diag)
	var reg := ElysiumNavigationAgentRegistry.new(diag)
	var sched := ElysiumPathfindingScheduler.new(wm, reg, null, diag)
	sched.max_queue_size = 3
	sched.aging_priority_per_sec = 30.0

	wm.create_managed_map("m_q")
	reg.register_agent(
		"bg_1",
		"m_q",
		Vector3.ZERO,
		"standard_humanoid",
		ElysiumNavigationAgentRegistry.CLASS_BACKGROUND
	)
	reg.register_agent(
		"neu_1",
		"m_q",
		Vector3.ZERO,
		"standard_humanoid",
		ElysiumNavigationAgentRegistry.CLASS_NEARBY_NEUTRAL
	)
	reg.register_agent(
		"neu_2",
		"m_q",
		Vector3.ZERO,
		"standard_humanoid",
		ElysiumNavigationAgentRegistry.CLASS_NEARBY_NEUTRAL
	)
	reg.register_agent(
		"over_4",
		"m_q",
		Vector3.ZERO,
		"standard_humanoid",
		ElysiumNavigationAgentRegistry.CLASS_COMPANION
	)

	var r1 := sched.request_path("bg_1", Vector3(5, 0, 5), true)
	var r1_dup := sched.request_path("bg_1", Vector3(6, 0, 6), true)
	if r1 != "queued" or r1_dup != "deduplicated":
		_failures.append("Scheduler deduplication failed: %s / %s" % [r1, r1_dup])

	# Advance clock 2.0s so bg_1 (prio 10 + 60 = 70) ages above fresh neu_1/neu_2 (prio 50)!
	sched._clock_sec += 2.0
	sched.request_path("neu_1", Vector3(4, 0, 4), true)
	sched.request_path("neu_2", Vector3(3, 0, 3), true)
	var r_over := sched.request_path("over_4", Vector3(2, 0, 2), true)
	if r_over != "queue_full":
		_failures.append("Queue cap did not reject overflow request")

	sched._sort_queue_by_aged_priority()
	var order: Array[String] = []
	for item in sched._queue:
		order.append(str((item as Dictionary)["agent_id"]))
	if order != ["bg_1", "neu_1", "neu_2"]:
		_failures.append("Anti-starvation aging or FIFO tie-break failed: " + str(order))

	sched.clear_all()
	reg.clear_all()
	wm.shutdown_all()


func _test_path_cache_floors_profiles_and_lru() -> void:
	var cache := ElysiumPathCache.new()
	cache.max_entries = 2
	var sample := PackedVector3Array([Vector3(0, 0, 0), Vector3(10, 0, 10)])
	cache.store_path(
		"m1", 1, "standard_humanoid", 1, true, Vector3(0, 0, 0), Vector3(10, 0, 10), sample, 0.0
	)

	# Same XZ on upper floor y=5.0 MUST NOT hit y=0.0 cached path!
	var wrong_floor := cache.lookup_path(
		"m1", 1, "standard_humanoid", 1, true, Vector3(0, 5.0, 0), Vector3(10, 5.0, 10), 0.1
	)
	var wrong_prof := cache.lookup_path(
		"m1", 1, "heavy_construct", 1, true, Vector3(0, 0, 0), Vector3(10, 0, 10), 0.1
	)
	var wrong_gen := cache.lookup_path(
		"m1", 2, "standard_humanoid", 1, true, Vector3(0, 0, 0), Vector3(10, 0, 10), 0.1
	)
	var exact_hit := cache.lookup_path(
		"m1", 1, "standard_humanoid", 1, true, Vector3(0.2, 0.0, 0.2), Vector3(10.2, 0.0, 10.2), 0.1
	)
	if (
		bool(wrong_floor["hit"])
		or bool(wrong_prof["hit"])
		or bool(wrong_gen["hit"])
		or not bool(exact_hit["hit"])
	):
		_failures.append("PathCache floor/profile/generation isolation failed")

	# Negative result expires after negative_ttl_sec (1.0s)
	cache.store_path(
		"m1",
		1,
		"standard_humanoid",
		1,
		true,
		Vector3(-20, 0, -20),
		Vector3(99, 0, 99),
		PackedVector3Array(),
		0.0
	)
	var neg_hit := cache.lookup_path(
		"m1", 1, "standard_humanoid", 1, true, Vector3(-20, 0, -20), Vector3(99, 0, 99), 0.5
	)
	var neg_exp := cache.lookup_path(
		"m1", 1, "standard_humanoid", 1, true, Vector3(-20, 0, -20), Vector3(99, 0, 99), 1.5
	)
	if not bool(neg_hit["hit"]) or not bool(neg_hit["is_negative"]) or bool(neg_exp["hit"]):
		_failures.append("PathCache negative TTL behavior failed")


func _test_ai_lod_hysteresis_multi_observer_and_combat() -> void:
	var lod := ElysiumAILodController.new()
	lod.lod0_max_dist = 20.0
	lod.lod1_max_dist = 45.0
	lod.hysteresis_margin = 3.0
	lod.min_dwell_sec = 0.5
	lod.set_observers([Vector3(0, 0, 0), Vector3(100, 0, 0)])

	lod.register_agent_state("npc_a", ElysiumAILodController.LOD_0_FULL)
	lod.set_blackboard_value("npc_a", "quest_stage", 3)

	# At x=21.5m (inside 20 + 3 hysteresis band), must remain LOD_0!
	if lod.evaluate_agent_lod("npc_a", Vector3(21.5, 0, 0), 50, 1.0) != 0:
		_failures.append("AI-LOD hysteresis failed at 21.5m")
	# At x=25m with delta=0.1s (< min_dwell_sec 0.5s after reset), check dwell & step-down
	if lod.evaluate_agent_lod("npc_a", Vector3(25.0, 0, 0), 50, 1.0) != 1:
		_failures.append("AI-LOD failed to step down to LOD_1 outside hysteresis")
	# Near second observer at (100, 0, 0) -> x=95m is 5m from observer 2 -> promotes to LOD_0!
	if lod.evaluate_agent_lod("npc_a", Vector3(95.0, 0, 0), 50, 0.1) != 0:
		_failures.append("AI-LOD multi-observer promotion failed")
	# Far away at (-500, 0, 0) BUT in_combat=true -> MUST stay LOD_0 and preserve blackboard!
	lod.set_agent_relevance("npc_a", {"in_combat": true})
	if lod.evaluate_agent_lod("npc_a", Vector3(-500.0, 0, 0), 50, 2.0) != 0:
		_failures.append("AI-LOD combat promotion failed")
	if int(lod.get_blackboard_value("npc_a", "quest_stage", 0)) != 3:
		_failures.append("AI-LOD lost preserved blackboard value")


func _test_spatial_index_negative_multifloor_and_teleport() -> void:
	var sp := ElysiumSpatialIndex3D.new()
	sp.configure(6.0, 3.0, false)
	sp.upsert_entry("neg_floor0", Vector3(-12.5, 0.0, -12.5), "guard", ["alpha"])
	sp.upsert_entry("neg_floor2", Vector3(-12.5, 8.0, -12.5), "guard", ["alpha"])
	sp.upsert_entry("pos_scout", Vector3(14.0, 0.0, 14.0), "scout", ["beta"])

	var q_f0 := sp.query_radius(Vector3(-12.0, 0.0, -12.0), 3.0)
	var ref_f0 := sp.query_radius_linear_reference(Vector3(-12.0, 0.0, -12.0), 3.0)
	if q_f0.size() != 1 or q_f0.size() != ref_f0.size() or str(q_f0[0]["id"]) != "neg_floor0":
		_failures.append("SpatialIndex3D negative/multi-floor query mismatch")

	sp.teleport_entry("neg_floor0", Vector3(14.2, 0.0, 14.2))
	var old_spot := sp.query_radius(Vector3(-12.5, 0.0, -12.5), 2.0)
	var new_spot := sp.query_radius(Vector3(14.0, 0.0, 14.0), 2.0)
	if not old_spot.is_empty() or new_spot.size() != 2:
		_failures.append("SpatialIndex3D teleport left stale entry or missed destination")


func _test_stuck_exemptions_and_bounded_recovery() -> void:
	var stuck := ElysiumStuckDetector.new()
	stuck.min_observation_sec = 1.0
	# Waiting & combat agents standing completely still for 10s MUST NOT be flagged stuck!
	var w_out := stuck.evaluate_step(
		"guard_wait",
		Vector3.ZERO,
		Vector3(20, 0, 0),
		4.0,
		ElysiumStuckDetector.ACTIVITY_WAITING,
		10.0
	)
	var c_out := stuck.evaluate_step(
		"guard_combat",
		Vector3.ZERO,
		Vector3(20, 0, 0),
		4.0,
		ElysiumStuckDetector.ACTIVITY_COMBAT_OR_ANIMATION,
		10.0
	)
	if bool(w_out["stuck"]) or bool(c_out["stuck"]):
		_failures.append("StuckDetector falsely flagged waiting or combat agent")

	var s_out := stuck.evaluate_step(
		"runner_blocked",
		Vector3.ZERO,
		Vector3(20, 0, 0),
		4.5,
		ElysiumStuckDetector.ACTIVITY_MOVING,
		1.5
	)
	if not bool(s_out["stuck"]):
		_failures.append("StuckDetector missed stalled moving agent")

	var rec := ElysiumRecoveryController.new()
	rec.max_recovery_attempts = 4
	rec.allow_opt_in_teleport = false
	var actions: Array[String] = []
	for _step in range(6):
		rec.step_cooldowns(10.0)
		var d := rec.request_recovery("runner_blocked", Vector3.ZERO, Vector3(20, 0, 0))
		actions.append(str(d["action"]))
	if actions.has(ElysiumRecoveryController.ACTION_OPT_IN_TELEPORT):
		_failures.append("RecoveryController used teleport without opt-in")
	if not rec.is_agent_in_error_state("runner_blocked"):
		_failures.append("RecoveryController did not halt in controlled error state")


func _test_crowd_behavior_perception_and_owner_pruning() -> void:
	var sp := ElysiumSpatialIndex3D.new()
	sp.upsert_entry("a1", Vector3(0, 0, 0), "npc", ["g1"])
	sp.upsert_entry("a2", Vector3(1.0, 0, 0), "npc", ["g1"])
	var crowd := ElysiumCrowdManager.new(sp)
	crowd.create_crowd_group("squad", 1.5)
	crowd.set_group_members("squad", ["a1", "a2", "a3"])
	var goals := crowd.distribute_group_goal("squad", Vector3(10, 0, 10))
	if goals.size() != 3 or (goals["a1"] as Vector3).is_equal_approx(goals["a2"] as Vector3):
		_failures.append("CrowdManager failed to distribute distinct member goals")

	var bp := ElysiumBehaviorAndPerception.new(sp)
	bp.register_fsm_agent("a1", "patrol")
	bp.request_state_transition("a1", "alert")
	var ticks := [0]
	bp.enqueue_behavior_task(
		"a1",
		"scan_step",
		50,
		func(_aid: String, _tid: String) -> String:
			ticks[0] = int(ticks[0]) + 1
			return "yield" if int(ticks[0]) == 1 else "done"
	)
	bp.process_behavior_budget(0.016)
	bp.process_behavior_budget(0.016)
	var cands := bp.query_perception_candidates("a1", Vector3.ZERO, 5.0)
	if bp.get_agent_state("a1") != "alert" or int(ticks[0]) != 2 or cands.size() != 1:
		_failures.append("BehaviorAndPerception FSM/yield/perception check failed")

	# Owner WeakRef pruning when Node is freed
	var reg := ElysiumNavigationAgentRegistry.new()
	var temp_node := Node3D.new()
	reg.register_agent(
		"temp_owned", "m1", Vector3.ZERO, "standard_humanoid", "nearby_neutral", temp_node
	)
	temp_node.free()
	var pruned := reg.prune_invalid_owners()
	if not pruned.has("temp_owned") or reg.has_agent("temp_owned"):
		_failures.append("AgentRegistry failed to prune freed owner node")


func _verify_live_navigation_and_demo_after_sync() -> void:
	if not _coord.readiness.is_map_query_ready("map_a"):
		_failures.append("map_a did not reach READY state after 6 physics frames")
		return
	var rec := _coord.agent_registry.get_agent_record("ag_early")
	var assigned_path: PackedVector3Array = rec["current_path"]
	if assigned_path.size() < 2:
		_failures.append("Deferred early path request did not resolve once map_a became READY")

	# Map switch + teleport cancels old requests cleanly
	_coord.world_manager.create_managed_map("map_b", 0.25, 0.25, Vector3.UP, true)
	_coord.path_scheduler.request_path("ag_early", Vector3(15.0, 0.0, 15.0), true)
	_coord.teleport_agent("ag_early", Vector3(2.0, 0.0, 2.0), "map_b")
	if _coord.path_scheduler.get_pending_count() != 0:
		_failures.append("Teleport/map switch did not cancel pending path requests")

	if _demo_world.get_total_distance_moved() <= 0.0:
		_failures.append("Synthetic 3D demo world agents did not move after sync")
	_demo_world.toggle_dynamic_annex(false)
	_demo_world.toggle_dynamic_annex(true)


func _test_freed_rid_and_readiness_timeout() -> void:
	var checked_rid := _coord.world_manager.get_map_rid("ext_map")
	if (
		checked_rid.is_valid()
		or (
			_coord.readiness.get_map_state("ext_map")
			!= ElysiumNavigationReadinessController.STATE_RELEASED
		)
	):
		_failures.append("Externally freed NavigationServer3D map RID was not detected")

	# Bounded readiness timeout (no infinite wait)
	var rc := ElysiumNavigationReadinessController.new()
	rc.max_sync_wait_sec = 0.25
	var dummy_map := NavigationServer3D.map_create()
	rc.track_map("stalled_map", dummy_map, true)
	rc.notify_topology_mutated("stalled_map", 1, true)
	rc.poll_synchronization(0.5)
	if rc.get_map_state("stalled_map") != ElysiumNavigationReadinessController.STATE_ERROR_TIMEOUT:
		_failures.append("ReadinessController did not enter bounded error_sync_timeout")
	NavigationServer3D.free_rid(dummy_map)


class _MockUndoRedo:
	extends RefCounted
	var _do_fn: Callable
	var _undo_fn: Callable

	func create_action(_name: String) -> void:
		pass

	func add_do_method(obj: Object, method: String, k: String, v: Variant) -> void:
		_do_fn = func() -> void: obj.call(method, k, v)

	func add_undo_method(obj: Object, method: String, k: String, v: Variant) -> void:
		_undo_fn = func() -> void: obj.call(method, k, v)

	func commit_action() -> void:
		_do_fn.call()

	func undo() -> void:
		_undo_fn.call()


func _test_editor_panel_and_undo_redo() -> void:
	var panel := ElysiumNavigationEditorPanel.new()
	var mock_ur := _MockUndoRedo.new()
	panel.undo_redo = mock_ur
	panel._build_ui()

	var static_snap := panel.build_panel_snapshot()
	if (
		bool(static_snap["live_connected"])
		or str(static_snap["data_source"]) != "static_editor_configuration"
	):
		_failures.append("EditorPanel claimed live connection while detached")

	panel.apply_config_parameter("lod0_max_dist", 32.0)
	if not is_equal_approx(float(panel.config_state["lod0_max_dist"]), 32.0):
		_failures.append("EditorPanel do action failed")
	mock_ur.undo()
	if not is_equal_approx(float(panel.config_state["lod0_max_dist"]), 20.0):
		_failures.append("EditorPanel undo action failed")

	panel.attach_live_coordinator(_coord)
	var live_snap := panel.build_panel_snapshot()
	if not bool(live_snap["live_connected"]):
		_failures.append("EditorPanel failed to attach live coordinator")

	var exp_ok := panel.export_report_to_user_dir("user://nav_panel_test_report.json", "json")
	if not exp_ok:
		_failures.append("EditorPanel user:// report export failed")
	else:
		DirAccess.remove_absolute(
			ProjectSettings.globalize_path("user://nav_panel_test_report.json")
		)
	panel.free()


func _run_lifecycle_stress_transitions(cycles: int) -> void:
	var nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(10.0, 10.0))
	for i in range(cycles):
		var reg_id := "stress_reg_%d" % (i % 4)
		if _coord.world_manager._regions.has(reg_id):
			_coord.world_manager.unregister_region(reg_id, true)
		_coord.world_manager.create_and_register_region(reg_id, "map_a", nm)

		var aid := "stress_ag_%d" % i
		_coord.register_managed_agent(
			aid,
			"map_a",
			Vector3(float(i % 10), 0.0, float((i * 3) % 10)),
			"standard_humanoid",
			ElysiumNavigationAgentRegistry.CLASS_NEARBY_NEUTRAL,
			i % 5 == 0
		)
		_coord.path_scheduler.request_path(aid, Vector3(4.0, 0.0, 4.0), true)
		if i % 2 == 0:
			_coord.agent_registry.unregister_agent(aid)


func _verify_zero_post_shutdown_remnants(c: ElysiumNavigationCoordinator) -> void:
	if int(c.agent_registry.get_counts()["registered_agents"]) != 0:
		_failures.append("Post-shutdown leak: registered_agents != 0")
	if c.path_scheduler.get_pending_count() != 0:
		_failures.append("Post-shutdown leak: pending_path_requests != 0")
	if c.avoidance.get_registered_count() != 0:
		_failures.append("Post-shutdown leak: avoidance agents != 0")
	if int(c.path_cache.get_stats()["entry_count"]) != 0:
		_failures.append("Post-shutdown leak: path_cache != 0")
	var sp_stats := c.spatial_index.get_stats()
	if int(sp_stats["item_count"]) != 0 or int(sp_stats["non_empty_cells"]) != 0:
		_failures.append("Post-shutdown leak: spatial_index not empty")
	var w_sum := c.world_manager.get_world_summary()
	if (
		int(w_sum["map_count"]) != 0
		or int(w_sum["region_count"]) != 0
		or int(w_sum["link_count"]) != 0
	):
		_failures.append("Post-shutdown leak: world_manager maps/regions/links != 0")
