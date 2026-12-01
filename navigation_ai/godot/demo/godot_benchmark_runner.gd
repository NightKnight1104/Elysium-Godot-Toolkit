extends SceneTree

const FIXED_DT := 1.0 / 60.0

var _world: ElysiumSyntheticNavWorld3D = null
var _agent_count := 100
var _mode := "D"
var _warmup_frames := 8
var _measure_frames := 30
var _seed := 42
var _out_path := ""

var _phase := "sync_navmesh"
var _phase_frame := 0
var _measure_wall_t0_usec := 0
var _sim_tasks_measured := 0
var _paths_computed_unbudgeted := 0
var _goals_at_start := 0
var _dist_at_start := 0.0


func _initialize() -> void:
	_parse_cli_args()
	_world = ElysiumSyntheticNavWorld3D.new()
	_world.include_blocked_test_agent = false
	_world.ensure_world_initialized(_seed, _agent_count)
	_configure_mode(_mode)


func _process(_delta: float) -> bool:
	var coord := _world.coordinator
	if _phase == "sync_navmesh":
		coord.world_manager.step(FIXED_DT)
		_phase_frame += 1
		if coord.readiness.is_map_query_ready(ElysiumSyntheticNavWorld3D.MAP_MAIN):
			_seed_initial_requests()
			_phase = "warmup"
			_phase_frame = 0
		elif _phase_frame > 30:
			_emit_and_finish(false, "navmesh_sync_timeout")
			return true
		return false

	if _phase == "warmup":
		_step_selected_mode(FIXED_DT, false)
		_phase_frame += 1
		var min_w := maxi(_warmup_frames, 1)
		var spawn_drained := (
			_mode == "A"
			or coord.path_scheduler.get_pending_count() == 0
			or _phase_frame >= (min_w + 40)
		)
		if _phase_frame >= min_w and spawn_drained:
			coord.diagnostics.reset()
			_sim_tasks_measured = 0
			_paths_computed_unbudgeted = 0
			_goals_at_start = _world.get_goals_reached()
			_dist_at_start = _world.get_total_distance_moved()
			_measure_wall_t0_usec = Time.get_ticks_usec()
			_phase = "measure"
			_phase_frame = 0
		return false

	_step_selected_mode(FIXED_DT, true)
	_phase_frame += 1
	if _phase_frame >= maxi(_measure_frames, 1):
		_emit_and_finish(true, "")
		return true
	return false


func _parse_cli_args() -> void:
	var args := OS.get_cmdline_user_args()
	var i := 0
	while i < args.size():
		var k := args[i]
		if k == "--agents" and i + 1 < args.size():
			_agent_count = maxi(int(args[i + 1]), 1)
			i += 2
		elif k == "--mode" and i + 1 < args.size():
			_mode = args[i + 1].to_upper()
			i += 2
		elif k == "--warmup" and i + 1 < args.size():
			_warmup_frames = maxi(int(args[i + 1]), 1)
			i += 2
		elif k == "--frames" and i + 1 < args.size():
			_measure_frames = maxi(int(args[i + 1]), 1)
			i += 2
		elif k == "--seed" and i + 1 < args.size():
			_seed = int(args[i + 1])
			i += 2
		elif k == "--output" and i + 1 < args.size():
			_out_path = args[i + 1]
			i += 2
		else:
			i += 1


func _configure_mode(m: String) -> void:
	var coord := _world.coordinator
	var scaled_req := maxi(_agent_count / 12, 8)
	var scaled_sim := maxi(_agent_count / 4, 24)
	coord.path_scheduler.max_requests_per_frame = scaled_req
	coord.path_scheduler.soft_cpu_budget_usec = 4000
	coord.sim_scheduler.max_agent_slices_per_frame = scaled_sim
	coord.sim_scheduler.soft_cpu_budget_usec = 4000
	coord.path_cache.enabled = (m == "E")
	if m == "E":
		var crowd_ids := coord.agent_registry.get_all_agent_ids()
		var sub_ids: Array[String] = []
		for idx in range(mini(crowd_ids.size(), 24)):
			sub_ids.append(crowd_ids[idx])
		coord.crowd_manager.set_group_members("patrol_squad", sub_ids)


func _seed_initial_requests() -> void:
	var coord := _world.coordinator
	for aid in coord.agent_registry.get_all_agent_ids():
		var g: Vector3 = _world._agent_goals.get(aid, Vector3(24.0, 0.0, 18.0))
		if _mode == "A":
			var m_rid := coord.world_manager.get_map_rid(ElysiumSyntheticNavWorld3D.MAP_MAIN)
			var s_pos: Vector3 = coord.agent_registry.get_agent_record(aid)["position"]
			var p := NavigationServer3D.map_get_path(m_rid, s_pos, g, true, 1)
			coord.agent_registry.record_assigned_path(aid, p, g, 0.0, 1)
		else:
			coord.path_scheduler.request_path(aid, g, true)


func _step_selected_mode(dt: float, record_metrics: bool) -> void:
	if _mode == "A":
		_step_unbudgeted_baseline(dt, record_metrics)
		return

	var use_lod := _mode in ["C", "D", "E"]
	var use_spatial := _mode in ["D", "E"]
	var frame_t0 := Time.get_ticks_usec()
	var coord := _world.coordinator

	var step_res := _world.step_demo_world(dt, use_lod)
	var neighbor_t0 := Time.get_ticks_usec()
	_run_periodic_neighbor_queries(use_spatial)
	var neighbor_usec := Time.get_ticks_usec() - neighbor_t0

	if record_metrics:
		_sim_tasks_measured += int(step_res["sim_tasks_executed"])
		var total_usec := Time.get_ticks_usec() - frame_t0
		coord.diagnostics.record_frame_step_metrics(
			float(total_usec),
			float(step_res["path_cpu_usec"]),
			float(int(step_res["ai_cpu_usec"]) + neighbor_usec)
		)


func _step_unbudgeted_baseline(dt: float, record_metrics: bool) -> void:
	var t0 := Time.get_ticks_usec()
	var coord := _world.coordinator
	var m_rid := coord.world_manager.get_map_rid(ElysiumSyntheticNavWorld3D.MAP_MAIN)
	var ids := coord.agent_registry.get_all_agent_ids()

	var path_t0 := Time.get_ticks_usec()
	for idx in range(ids.size()):
		# Unbudgeted periodic every-5th-frame synchronized spike + linear scan every frame
		if (_phase_frame % 5) == 0:
			var aid := ids[idx]
			var s_pos: Vector3 = coord.agent_registry.get_agent_record(aid)["position"]
			var g_pos: Vector3 = _world._agent_goals.get(aid, Vector3(24.0, 0.0, 18.0))
			var p := NavigationServer3D.map_get_path(m_rid, s_pos, g_pos, true, 1)
			coord.agent_registry.record_assigned_path(aid, p, g_pos, 0.0, 1)
			if record_metrics and not p.is_empty():
				_paths_computed_unbudgeted += 1
	var path_usec := Time.get_ticks_usec() - path_t0

	var ai_t0 := Time.get_ticks_usec()
	_run_periodic_neighbor_queries(false)
	var ai_usec := Time.get_ticks_usec() - ai_t0

	_world._integrate_agent_movement(dt, Vector3(24.0, 0.0, 18.0))
	if record_metrics:
		_sim_tasks_measured += ids.size()
		coord.diagnostics.record_frame_step_metrics(
			float(Time.get_ticks_usec() - t0), float(path_usec), float(ai_usec)
		)


func _run_periodic_neighbor_queries(use_spatial: bool) -> void:
	var coord := _world.coordinator
	var ids := coord.agent_registry.get_all_agent_ids()
	var probe_limit := mini(ids.size(), 32)
	for i in range(probe_limit):
		var aid := ids[(i + _phase_frame * 7) % ids.size()]
		var pos: Vector3 = coord.agent_registry.get_agent_record(aid)["position"]
		if use_spatial:
			coord.spatial_index.query_radius(pos, 10.0, 6, "", "", aid)
		else:
			coord.spatial_index.query_radius_linear_reference(pos, 10.0, 6, "", "", aid)


func _emit_and_finish(ok: bool, err: String) -> void:
	var coord := _world.coordinator
	var wall_sec := maxf(float(Time.get_ticks_usec() - _measure_wall_t0_usec) / 1_000_000.0, 0.0001)
	var diag := coord.build_full_diagnostics_snapshot()
	var counters: Dictionary = diag["counters"]
	var completed_paths := (
		_paths_computed_unbudgeted if _mode == "A" else int(counters["path_requests_completed"])
	)
	var sim_sec := float(_measure_frames) * FIXED_DT

	var payload := {
		"ok": ok,
		"error": err,
		"execution_source": "godot_engine",
		"godot_version": Engine.get_version_info().get("string", "unknown"),
		"mode": _mode,
		"agent_count": _agent_count,
		"seed": _seed,
		"warmup_frames": _warmup_frames,
		"measured_frames": _measure_frames,
		"simulated_duration_sec": snappedf(sim_sec, 0.001),
		"measured_wall_sec": snappedf(wall_sec, 0.0001),
		"paths_per_simulated_sec": snappedf(float(completed_paths) / maxf(sim_sec, 0.001), 0.01),
		"metrics":
		{
			"frame_time_usec": diag["frame_time_usec"],
			"pathfinding_cpu_usec": diag["pathfinding_cpu_usec"],
			"ai_simulation_cpu_usec": diag["ai_simulation_cpu_usec"],
			"request_wait_usec": diag["request_wait_usec"],
			"spatial_query_usec": diag["spatial_query_usec"],
			"soft_budget_overruns": int(counters["soft_budget_overruns"]),
			"cache_hit_ratio": float(diag["cache_hit_ratio"]),
			"estimated_cache_bytes":
			int((diag["live_state"] as Dictionary)["path_cache"]["estimated_bytes"]),
		},
		"correctness":
		{
			"goals_reached_in_window": _world.get_goals_reached() - _goals_at_start,
			"total_distance_moved_m":
			snappedf(_world.get_total_distance_moved() - _dist_at_start, 0.01),
			"successful_path_computations": completed_paths,
			"remaining_queue_size": coord.path_scheduler.get_pending_count(),
			"max_request_wait_usec": float((diag["request_wait_usec"] as Dictionary)["max"]),
			"unwanted_stuck_agents": coord.stuck_detector.get_stuck_agent_ids().size(),
			"cancelled_requests": int(counters["path_requests_cancelled"]),
			"simulation_tasks_executed": _sim_tasks_measured,
		},
	}
	var json_str := JSON.stringify(payload, "  ") + "\n"
	if not _out_path.is_empty():
		DirAccess.make_dir_recursive_absolute(_out_path.get_base_dir())
		var f := FileAccess.open(_out_path, FileAccess.WRITE)
		if f != null:
			f.store_string(json_str)
			f.flush()
			f.close()
	print("NAV_BENCHMARK_JSON:" + JSON.stringify(payload))
	_world.shutdown_world()
	_world.free()
	quit(0 if ok else 1)
