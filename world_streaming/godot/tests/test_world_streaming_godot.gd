extends SceneTree

var _failures := 0


func _initialize() -> void:
	call_deferred("_run_all")


func _run_all() -> void:
	var expected_renderer := ""
	var stress_transitions := 1000
	var args := OS.get_cmdline_user_args()
	for i in range(args.size()):
		if args[i] == "--expect-renderer" and i + 1 < args.size():
			expected_renderer = args[i + 1]
		elif args[i] == "--stress-transitions" and i + 1 < args.size():
			stress_transitions = maxi(int(args[i + 1]), 10)

	if not expected_renderer.is_empty():
		var actual := str(RenderingServer.get_current_rendering_method())
		_assert_true(
			actual == expected_renderer,
			"Renderer mismatch: expected '%s', got '%s'." % [expected_renderer, actual]
		)

	_test_spatial_grid_and_manifests()
	_test_chunk_lifecycle_and_generations()
	_test_queue_dedup_owners_retries_and_revival()
	_test_cache_pinning_lru_and_memory_honesty()
	_test_lod_hysteresis_screen_and_multimesh_guard()
	await _test_manager_teleport_state_restore_and_scene_switch()
	await _test_shutdown_during_active_worker_loads()
	_test_deterministic_region_transition_stress(100)
	_test_deterministic_region_transition_stress(stress_transitions)
	await _test_editor_panel_undo_redo_and_gizmo()

	if _failures > 0:
		printerr("[FAIL] test_world_streaming_godot failed with %d error(s)." % _failures)
		quit(1)
		return
	print("[PASS] All Godot World Streaming & LOD tests passed.")
	quit(0)


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		_failures += 1
		printerr("ASSERTION FAILED: " + msg)


func _test_spatial_grid_and_manifests() -> void:
	var grid := ElysiumSpatialGrid.new()
	_assert_true(
		grid.configure(64.0, false, true, Vector3i(-4, 0, -4), Vector3i(4, 0, 4)),
		"Grid config valid"
	)
	_assert_true(
		grid.world_to_chunk(Vector3(0.0, 10.0, 0.0)) == Vector3i(0, 0, 0), "Origin -> (0,0,0)"
	)
	_assert_true(
		grid.world_to_chunk(Vector3(-0.1, 99.0, -64.1)) == Vector3i(-1, 0, -2),
		"Negative coords floor accurately in 2D XZ"
	)
	_assert_true(grid.format_chunk_id(Vector3i(-1, 0, -2)) == "chunk_-1_-2", "2D chunk ID format")
	var parsed := grid.parse_chunk_id("chunk_-1_-2")
	_assert_true(
		bool(parsed["valid"]) and parsed["coords"] == Vector3i(-1, 0, -2), "Parse 2D chunk ID"
	)

	# 3D XYZ partitioning check
	var grid3 := ElysiumSpatialGrid.new()
	grid3.configure(32.0, true)
	var c3 := grid3.world_to_chunk(Vector3(35.0, -10.0, 65.0))
	_assert_true(c3 == Vector3i(1, -1, 2), "3D XYZ partitioning negative Y floor")
	_assert_true(grid3.format_chunk_id(c3) == "chunk_1_-1_2", "3D chunk ID format")

	# Multi-observer deduplication
	var sel := grid.select_chunks_for_observers(
		[Vector3(10.0, 0.0, 10.0), Vector3(12.0, 0.0, 12.0)], 1, 1
	)
	var req_map: Dictionary = sel["required"]
	_assert_true(req_map.size() == 9, "Overlapping observers deduplicate 3x3 active chunks to 9")

	# Reject unsafe manifest paths
	var bad_man := grid.load_manifest_dict(
		{"chunks": [{"coords": [0, 0, 0], "resource_path": "res://../escape.tscn"}]}
	)
	_assert_true(not bool(bad_man["valid"]), "Unsafe path traversal rejected in manifest")


func _test_chunk_lifecycle_and_generations() -> void:
	var lc := ElysiumChunkLifecycle.new()
	var g1 := lc.begin_new_request("chunk_0_0", Vector3i.ZERO, "res://demo/demo_world.tscn")
	_assert_true(g1 == 1, "Initial generation is 1")
	_assert_true(
		not lc.transition("chunk_0_0", ElysiumChunkLifecycle.ChunkState.ACTIVE, g1),
		"Illegal jump REQUESTED->ACTIVE blocked"
	)
	_assert_true(
		lc.transition("chunk_0_0", ElysiumChunkLifecycle.ChunkState.QUEUED, g1),
		"REQUESTED->QUEUED valid"
	)
	_assert_true(
		lc.transition("chunk_0_0", ElysiumChunkLifecycle.ChunkState.LOADING, g1),
		"QUEUED->LOADING valid"
	)

	var g2 := lc.bump_generation_for_abort("chunk_0_0")
	_assert_true(g2 > g1, "Generation increments on abort")
	_assert_true(
		not lc.transition("chunk_0_0", ElysiumChunkLifecycle.ChunkState.RESOURCE_READY, g1),
		"Stale generation g1 completion rejected"
	)
	_assert_true(int(lc.get_state_counts()["stale_rejections"]) >= 1, "Stale rejection recorded")


func _test_queue_dedup_owners_retries_and_revival() -> void:
	var q := ElysiumResourceRequestQueue.new()
	q.execution_mode = ElysiumResourceRequestQueue.ExecutionMode.SYNCHRONOUS_BUDGETED
	q.max_concurrent_loads = 2
	q.max_retries = 1

	var load_calls := {"count": 0}
	q.set_custom_loader(
		func(p: String) -> Resource:
			load_calls["count"] = int(load_calls["count"]) + 1
			if p.contains("missing"):
				return null
			var m := BoxMesh.new()
			return m
	)

	# Overlapping owners deduplicate to 1 queued request
	var r1 := q.enqueue_request("res://demo/shared.tres", "chunk_0_0", 10.0, 1)
	var r2 := q.enqueue_request("res://demo/shared.tres", "chunk_1_0", 50.0, 1)
	_assert_true(str(r1["status"]) == "queued", "First owner queues request")
	_assert_true(str(r2["status"]) == "deduplicated_queued", "Second owner deduplicates")

	# Removing one owner keeps request alive for remaining owner
	var c1 := q.cancel_owner("res://demo/shared.tres", "chunk_0_0")
	_assert_true(c1 == "owner_removed_still_queued", "Remaining owner keeps queued item alive")

	# Adding and cancelling a sole owner truly cancels before I/O
	q.enqueue_request("res://demo/unused.tres", "chunk_9_9", 5.0, 1)
	var c2 := q.cancel_owner("res://demo/unused.tres", "chunk_9_9")
	_assert_true(c2 == "cancelled_queued", "Unstarted request truly cancelled")

	var evs := q.pump(4)
	var completed := evs.filter(func(e: Dictionary) -> bool: return str(e["type"]) == "completed")
	_assert_true(
		completed.size() == 1 and int(load_calls["count"]) == 1, "Shared load executed once"
	)

	# Failed load retries boundedly then reports failed
	q.enqueue_request("res://demo/missing_chunk.tres", "chunk_2_2", 20.0, 1)
	q.pump(2)  # initial attempt fails -> retry 1 re-queued
	var fail_evs := q.pump(2)  # retry fails -> final failed event
	_assert_true(
		fail_evs.any(func(e: Dictionary) -> bool: return str(e["type"]) == "failed"),
		"Missing resource emits failed event after bounded retry"
	)
	q.shutdown()


func _test_cache_pinning_lru_and_memory_honesty() -> void:
	var cache := ElysiumStreamingResourceCache.new()
	cache.max_cached_resources = 2
	cache.unload_grace_msec = 100

	var m_a := BoxMesh.new()
	var m_b := BoxMesh.new()
	var m_c := BoxMesh.new()
	cache.store_and_acquire("res://a.tres", m_a, "owner_1", 4096, 1000)
	cache.store_and_acquire("res://b.tres", m_b, "owner_2", 4096, 1000)
	# Release b at t=1000; keep a pinned by owner_1
	cache.release_owner("res://b.tres", "owner_2", 1000)

	# Before grace period (t=1050), b is protected unless ignore_grace; at t=1200 b is LRU-evicted
	cache.store_and_acquire("res://c.tres", m_c, "owner_3", 4096, 1200)
	_assert_true(cache.has_cached("res://a.tres"), "Pinned resource NEVER evicted")
	_assert_true(
		not cache.has_cached("res://b.tres"), "Unowned resource evicted after grace period"
	)

	var mem := cache.get_memory_snapshot()
	_assert_true(mem["hardware_gpu_vram_bytes"] == null, "Hardware GPU VRAM honestly null")
	_assert_true(bool(mem["estimated_cache_is_estimate"]), "Estimated cache flagged as estimate")
	cache.force_clear_for_shutdown()


func _test_lod_hysteresis_screen_and_multimesh_guard() -> void:
	var lod := ElysiumLODController.new()
	lod.configure_bands(PackedFloat32Array([50.0, 100.0]), 5.0, 200.0)
	lod.enable_impostor_band = true
	lod.impostor_start_distance = 150.0

	# At d=53 (inside 50 +/- 5 hysteresis band), LOD0 stays LOD0!
	var r_stay := lod.evaluate_level_for_distance(
		53.0, 0, ElysiumLODController.Representation.MESH_LOD
	)
	_assert_true(int(r_stay["level"]) == 0, "Hysteresis prevents premature coarsening at d=53")
	# At d=56 (> 50 + 5), transitions to LOD1
	var r_coarse := lod.evaluate_level_for_distance(
		56.0, 0, ElysiumLODController.Representation.MESH_LOD
	)
	_assert_true(int(r_coarse["level"]) == 1, "Transitions to LOD1 beyond upper hysteresis")
	# Moving back to d=47 (still >= 50 - 5 = 45), stays LOD1!
	var r_hold := lod.evaluate_level_for_distance(
		47.0, 1, ElysiumLODController.Representation.MESH_LOD
	)
	_assert_true(int(r_hold["level"]) == 1, "Hysteresis prevents flickering back at d=47")
	# Moving to d=44 (< 45), refines back to LOD0
	var r_fine := lod.evaluate_level_for_distance(
		44.0, 1, ElysiumLODController.Representation.MESH_LOD
	)
	_assert_true(int(r_fine["level"]) == 0, "Refines to LOD0 below lower hysteresis")

	# Impostor & Cull checks
	var r_imp := lod.evaluate_level_for_distance(
		160.0, 2, ElysiumLODController.Representation.MESH_LOD
	)
	_assert_true(
		int(r_imp["representation"]) == ElysiumLODController.Representation.IMPOSTOR,
		"Switches to prepared impostor representation"
	)
	var r_cull := lod.evaluate_level_for_distance(
		210.0, 2, ElysiumLODController.Representation.IMPOSTOR
	)
	_assert_true(
		int(r_cull["representation"]) == ElysiumLODController.Representation.CULLED,
		"Culls beyond cull_distance + hysteresis"
	)

	# MultiMesh interactive exclusion guard
	var mm_inst := ElysiumChunkMultiMeshInstancer.new()
	var holder := Node3D.new()
	var lib := ElysiumSyntheticWorldFactory.create_shared_mesh_library()
	var res := (
		mm_inst
		. build_chunk_batches(
			"chunk_0_0",
			holder,
			[
				{
					"instance_id": "tree1",
					"mesh_key": "pine_prop",
					"position": [2.0, 0.0, 2.0],
					"interactive": false
				},
				{
					"instance_id": "door1",
					"mesh_key": "boulder_prop",
					"position": [5.0, 0.0, 5.0],
					"interactive": true
				},
			],
			lib
		)
	)
	_assert_true(
		int(res["batched_instances"]) == 1, "Only non-interactive prop batched into MultiMesh"
	)
	_assert_true(
		(res["excluded_interactive"] as Array).size() == 1,
		"Interactive actor excluded from MultiMesh"
	)
	mm_inst.clear_all_batches()
	holder.free()


func _test_manager_teleport_state_restore_and_scene_switch() -> void:
	var mgr := ElysiumWorldStreamingManager.new()
	mgr.auto_step_in_process = false
	mgr.chunk_size = 64.0
	mgr.active_radius_chunks = 1
	mgr.unload_margin_chunks = 0
	mgr.budgets.update_interval_sec = 0.0
	mgr.budgets.max_activations_per_frame = 2
	mgr.budgets.max_releases_per_frame = 16
	mgr.budgets.main_thread_budget_usec = 250000

	var lib := ElysiumSyntheticWorldFactory.create_shared_mesh_library()
	mgr.grid.load_manifest_dict(
		ElysiumSyntheticWorldFactory.build_manifest_for_grid(-10, 10, -10, 10, 64.0, 6)
	)
	mgr.set_procedural_chunk_builder(
		func(cid: String, coords: Vector3i) -> Node3D:
			return ElysiumSyntheticWorldFactory.build_chunk_node(cid, coords, 64.0, 0),
		lib
	)
	root.add_child(mgr)

	var obs := ElysiumStreamingObserver.new()
	obs.position = Vector3(10.0, 0.0, 10.0)
	root.add_child(obs)
	mgr.register_observer(obs)

	# First step honours max_activations_per_frame = 2; raising cap converges all 9 chunks
	mgr.step_streaming(0.016, true)
	_assert_true(
		mgr.get_active_chunk_count() == 2, "Per-frame budget caps initial step to 2 chunks"
	)
	mgr.budgets.max_activations_per_frame = 16
	mgr.step_streaming(0.016, true)
	_assert_true(mgr.get_active_chunk_count() == 9, "Initial 3x3 chunks active")
	mgr.state_store.mark_entity_removed("chunk_0_0", "InteractiveBeacon")
	mgr.state_store.set_chunk_value("chunk_0_0", "visited_flag", true)

	# Teleport far away to (500, 0, 500) -> unloads chunk_0_0
	obs.notify_explicit_teleport(Vector3(500.0, 0.0, 500.0))
	mgr.step_streaming(0.016, true)
	_assert_true(
		mgr.lifecycle.get_state("chunk_0_0") == ElysiumChunkLifecycle.ChunkState.UNLOADED,
		"chunk_0_0 unloaded after teleport"
	)

	# Teleport back to (10, 0, 10) -> reloads chunk_0_0 and restores removed InteractiveBeacon!
	obs.notify_explicit_teleport(Vector3(10.0, 0.0, 10.0))
	mgr.step_streaming(0.016, true)
	var rec := mgr.lifecycle.get_record("chunk_0_0")
	var cnode := rec["instance_node"] as Node3D
	_assert_true(
		cnode != null and cnode.find_child("InteractiveBeacon", true, false) == null,
		"Removed InteractiveBeacon stays removed after reload"
	)

	# Export/import state store dictionary round-trip
	var exported_state := mgr.state_store.export_serializable_dict()
	var clone_store := ElysiumChunkStateStore.new()
	_assert_true(
		clone_store.import_serializable_dict(exported_state),
		"ChunkStateStore imports exported dict"
	)
	_assert_true(
		clone_store.is_entity_removed("chunk_0_0", "InteractiveBeacon"),
		"Imported state preserves removed entity"
	)

	# Simulate scene switch (removing manager from SceneTree triggers _exit_tree -> shutdown_streaming)
	obs.get_parent().remove_child(obs)
	obs.free()
	mgr.get_parent().remove_child(mgr)
	_assert_true(mgr.get_active_chunk_count() == 0, "Scene removal cleanly deactivates all chunks")
	mgr.free()
	await process_frame


func _test_shutdown_during_active_worker_loads() -> void:
	var q := ElysiumResourceRequestQueue.new()
	q.execution_mode = ElysiumResourceRequestQueue.ExecutionMode.WORKER_POOL
	q.max_concurrent_loads = 3
	q.set_custom_loader(
		func(_p: String) -> Resource:
			OS.delay_msec(15)
			return BoxMesh.new()
	)
	for i in range(8):
		q.enqueue_request("res://demo/async_chunk_%d.tres" % i, "chunk_%d_0" % i, float(i), 1)
	q.pump(3)
	# Cancel one in-flight item and immediately shut down while workers are executing
	q.cancel_owner("res://demo/async_chunk_7.tres", "chunk_7_0")
	q.shutdown()
	_assert_true(q.is_idle(), "Queue is completely idle and drained after shutdown()")


func _test_deterministic_region_transition_stress(transitions: int) -> void:
	var mgr := ElysiumWorldStreamingManager.new()
	mgr.auto_step_in_process = false
	mgr.chunk_size = 64.0
	mgr.active_radius_chunks = 1
	mgr.unload_margin_chunks = 0
	mgr.enable_multimesh_instancing = false
	mgr.budgets.update_interval_sec = 0.0
	mgr.budgets.max_activations_per_frame = 12
	mgr.budgets.max_releases_per_frame = 12
	mgr.set_procedural_chunk_builder(
		func(cid: String, _coords: Vector3i) -> Node3D:
			var n := Node3D.new()
			n.name = cid
			return n
	)
	root.add_child(mgr)

	var obs := ElysiumStreamingObserver.new()
	root.add_child(obs)
	mgr.register_observer(obs)

	for step_i in range(transitions):
		var ring_x := float((step_i % 25) - 12) * 64.0 + 16.0
		var ring_z := float(((step_i / 5) % 25) - 12) * 64.0 + 16.0
		obs.position = Vector3(ring_x, 0.0, ring_z)
		mgr.step_streaming(0.016, true)
		if step_i % 50 == 0:
			mgr.lifecycle.prune_unloaded_records()

	mgr.lifecycle.prune_unloaded_records()
	var counts := mgr.lifecycle.get_state_counts()
	_assert_true(
		int(counts["ACTIVE"]) <= 9 and int(counts["illegal_transitions"]) == 0,
		"Stress (%d transitions): active chunks bounded (<=9) & 0 illegal transitions" % transitions
	)
	_assert_true(
		int(counts["tracked_records"]) <= 32,
		"Stress (%d transitions): internal lifecycle table bounded after prune" % transitions
	)

	mgr.shutdown_streaming()
	obs.get_parent().remove_child(obs)
	obs.free()
	mgr.get_parent().remove_child(mgr)
	mgr.free()


func _test_editor_panel_undo_redo_and_gizmo() -> void:
	var mgr := ElysiumWorldStreamingManager.new()
	root.add_child(mgr)

	var panel := ElysiumWorldStreamingPanel.new()
	root.add_child(panel)
	await process_frame

	var mock_ur := MockUndoRedo.new()
	panel.bind_undo_redo(mock_ur)
	panel.set_target_manager(mgr)
	panel.apply_ui_changes_to_manager()
	_assert_true(mock_ur.committed_actions == 1, "Editor panel commits changes via Undo/Redo")

	var man_check := panel.validate_manifest_path("res://demo/world_manifest.json")
	_assert_true(bool(man_check["valid"]), "Editor panel validates res://demo/world_manifest.json")

	var lines := ElysiumWorldStreamingGizmoPlugin.build_wire_box_lines(
		Vector3.ZERO, Vector3(64.0, 16.0, 64.0)
	)
	_assert_true(lines.size() == 24, "Gizmo wire box produces 12 edges (24 vertices)")

	panel.get_parent().remove_child(panel)
	panel.free()
	mgr.get_parent().remove_child(mgr)
	mgr.free()
	await process_frame


class MockUndoRedo:
	extends RefCounted
	var committed_actions := 0
	var _do_props: Array[Array] = []

	func create_action(_name: String) -> void:
		_do_props.clear()

	func add_do_property(obj: Object, prop: String, val: Variant) -> void:
		_do_props.append([obj, prop, val])

	func add_undo_property(_obj: Object, _prop: String, _val: Variant) -> void:
		pass

	func add_do_method(_obj: Object, _method: String) -> void:
		pass

	func add_undo_method(_obj: Object, _method: String) -> void:
		pass

	func commit_action() -> void:
		for item in _do_props:
			(item[0] as Object).set(StringName(str(item[1])), item[2])
		committed_actions += 1
