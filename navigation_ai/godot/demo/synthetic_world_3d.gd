class_name ElysiumSyntheticNavWorld3D
extends Node3D

const MAP_MAIN := "synthetic_world_3d"

var coordinator: ElysiumNavigationCoordinator = null
var controllable_agent_count := 32
var include_blocked_test_agent := true
var dynamic_annex_enabled := true

var _agent_goals := {}
var _agent_waypoints := {}
var _goals_reached := 0
var _total_distance_moved := 0.0
var _moving_beacon_phase := 0.0
var _initialized := false


func _ready() -> void:
	ensure_world_initialized()


func _exit_tree() -> void:
	shutdown_world()


func ensure_world_initialized(seed_val: int = 42, agent_count_override: int = -1) -> void:
	if _initialized:
		return
	_initialized = true
	if agent_count_override > 0:
		controllable_agent_count = agent_count_override

	coordinator = ElysiumNavigationCoordinator.new()
	var wm := coordinator.world_manager
	wm.create_managed_map(MAP_MAIN, 0.25, 0.25, Vector3.UP, true)

	# 1. West Open Plaza ([-40..-8, -30..30] at y=0)
	var plaza_nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(16.0, 30.0))
	wm.create_and_register_region(
		"reg_west_plaza", MAP_MAIN, plaza_nm, Transform3D(Basis.IDENTITY, Vector3(-24.0, 0.0, 0.0))
	)

	# 2. Narrow Chokepoint Bridge ([-8..8, -3..3] at y=0)
	var bridge_nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(8.5, 3.0))
	wm.create_and_register_region(
		"reg_chokepoint_bridge", MAP_MAIN, bridge_nm, Transform3D.IDENTITY
	)

	# 3. East Courtyard split into North & South lanes around a central obstacle ([8..40])
	var lane_nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(16.0, 10.0))
	wm.create_and_register_region(
		"reg_east_north_lane",
		MAP_MAIN,
		lane_nm,
		Transform3D(Basis.IDENTITY, Vector3(24.0, 0.0, -18.0))
	)
	wm.create_and_register_region(
		"reg_east_south_lane",
		MAP_MAIN,
		lane_nm,
		Transform3D(Basis.IDENTITY, Vector3(24.0, 0.0, 18.0))
	)
	var east_connector := ElysiumNavigationWorldManager.create_rectangular_navmesh(
		Vector2(4.0, 28.0)
	)
	wm.create_and_register_region(
		"reg_east_hub",
		MAP_MAIN,
		east_connector,
		Transform3D(Basis.IDENTITY, Vector3(11.0, 0.0, 0.0))
	)

	# 4. Upper Mezzanine Platform (y=5.0) connected via bidirectional NavigationLink!
	var upper_nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(
		Vector2(10.0, 10.0), 5.0
	)
	wm.create_and_register_region(
		"reg_upper_mezzanine",
		MAP_MAIN,
		upper_nm,
		Transform3D(Basis.IDENTITY, Vector3(26.0, 0.0, 0.0))
	)
	wm.create_and_register_link(
		"link_mezzanine_ramp", MAP_MAIN, Vector3(13.0, 0.0, 0.0), Vector3(17.0, 5.0, 0.0), true, 1
	)

	# 5. Dynamic Streamable Annex Region
	var annex_nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(10.0, 10.0))
	wm.create_and_register_region(
		"reg_dynamic_annex",
		MAP_MAIN,
		annex_nm,
		Transform3D(Basis.IDENTITY, Vector3(-24.0, 0.0, 39.0)),
		1,
		dynamic_annex_enabled
	)

	# Isolated unreachable obstacle pocket for intentional blocked-agent testing
	var island_nm := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(2.0, 2.0))
	wm.create_and_register_region(
		"reg_isolated_pocket",
		MAP_MAIN,
		island_nm,
		Transform3D(Basis.IDENTITY, Vector3(-90.0, 0.0, -90.0))
	)

	coordinator.lod_controller.set_observers([Vector3(-20.0, 0.0, 0.0), Vector3(12.0, 0.0, 0.0)])
	coordinator.crowd_manager.create_crowd_group("patrol_squad", 1.5, 1.0)
	_spawn_synthetic_agents(seed_val)


func toggle_dynamic_annex(enabled: bool) -> bool:
	ensure_world_initialized()
	dynamic_annex_enabled = enabled
	return coordinator.world_manager.set_region_enabled("reg_dynamic_annex", enabled)


func step_demo_world(delta: float, enable_lod: bool = true) -> Dictionary:
	ensure_world_initialized()
	_moving_beacon_phase += delta
	var moving_goal := Vector3(
		24.0 + cos(_moving_beacon_phase) * 6.0, 0.0, -18.0 + sin(_moving_beacon_phase) * 4.0
	)

	var frame_res := coordinator.step_frame(
		delta,
		enable_lod,
		func(aid: String, task_kind: String, _lod: int) -> void:
			if task_kind == ElysiumAISimulationScheduler.TASK_PATH_REFRESH:
				var g: Vector3 = _agent_goals.get(aid, moving_goal)
				coordinator.path_scheduler.request_path(aid, g, false)
	)
	_integrate_agent_movement(delta, moving_goal)
	frame_res["goals_reached"] = _goals_reached
	frame_res["total_distance_moved"] = snappedf(_total_distance_moved, 0.01)
	return frame_res


func get_goals_reached() -> int:
	return _goals_reached


func get_total_distance_moved() -> float:
	return _total_distance_moved


func shutdown_world() -> void:
	if coordinator != null:
		coordinator.shutdown()
		coordinator = null
	_agent_goals.clear()
	_agent_waypoints.clear()
	_initialized = false


func _spawn_synthetic_agents(seed_val: int) -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = seed_val
	var squad_ids: Array[String] = []
	var classes := [
		ElysiumNavigationAgentRegistry.CLASS_COMPANION,
		ElysiumNavigationAgentRegistry.CLASS_ACTIVE_COMBAT,
		ElysiumNavigationAgentRegistry.CLASS_NEARBY_NEUTRAL,
		ElysiumNavigationAgentRegistry.CLASS_DISTANT_NPC,
		ElysiumNavigationAgentRegistry.CLASS_BACKGROUND,
	]

	for i in range(controllable_agent_count):
		var aid := "npc_%04d" % i
		var cls := str(classes[i % classes.size()])
		var start_p := Vector3(rng.randf_range(-36.0, -12.0), 0.0, rng.randf_range(-24.0, 24.0))
		var goal_p := (
			Vector3(26.0, 5.0, 0.0)
			if (i % 7 == 0)
			else Vector3(rng.randf_range(16.0, 34.0), 0.0, -18.0 if (i % 2 == 0) else 18.0)
		)
		var groups: Array[String] = []
		groups.append("patrol_squad" if (i < 8) else "citizens")
		coordinator.register_managed_agent(
			aid, MAP_MAIN, start_p, "standard_humanoid", cls, i < 16, null, groups
		)
		if cls == ElysiumNavigationAgentRegistry.CLASS_ACTIVE_COMBAT:
			coordinator.lod_controller.set_agent_relevance(aid, {"in_combat": true})
		if i < 8:
			squad_ids.append(aid)
		_agent_goals[aid] = goal_p
		_agent_waypoints[aid] = 0

	coordinator.crowd_manager.set_group_members("patrol_squad", squad_ids)

	if include_blocked_test_agent:
		var blocked_id := "npc_blocked_probe"
		coordinator.register_managed_agent(
			blocked_id,
			MAP_MAIN,
			Vector3(-90.0, 0.0, -90.0),
			"standard_humanoid",
			ElysiumNavigationAgentRegistry.CLASS_NEARBY_NEUTRAL
		)
		_agent_goals[blocked_id] = Vector3(24.0, 0.0, 18.0)
		_agent_waypoints[blocked_id] = 0


func _integrate_agent_movement(delta: float, fallback_goal: Vector3) -> void:
	var dt := maxf(delta, 0.0)
	var map_ready := coordinator.readiness.is_map_query_ready(MAP_MAIN)
	var map_rid := coordinator.world_manager.get_map_rid(MAP_MAIN)

	for aid in coordinator.agent_registry.get_all_agent_ids():
		if not coordinator.agent_registry.is_agent_active(aid):
			continue
		var rec := coordinator.agent_registry.get_agent_record(aid)
		var pos: Vector3 = rec["position"]
		var goal: Vector3 = _agent_goals.get(aid, fallback_goal)
		var speed := float(rec["max_speed"])
		var path: PackedVector3Array = rec["current_path"]

		if not map_ready:
			coordinator.stuck_detector.evaluate_step(
				aid, pos, goal, speed, ElysiumStuckDetector.ACTIVITY_NAVIGATION_UNREADY, dt
			)
			continue

		if path.size() >= 2:
			pos = _advance_along_path(aid, pos, path, speed, dt)
			if pos.distance_to(goal) <= 1.25:
				_goals_reached += 1
				var flipped := Vector3(-goal.x * 0.8, 0.0, -goal.z * 0.8)
				_agent_goals[aid] = flipped
				_agent_waypoints[aid] = 0
				coordinator.path_scheduler.request_path(aid, flipped, true)

		var stuck_info := coordinator.stuck_detector.evaluate_step(
			aid, pos, goal, speed, ElysiumStuckDetector.ACTIVITY_MOVING, dt
		)
		if bool(stuck_info["stuck"]):
			var rec_act := coordinator.recovery.request_recovery(aid, pos, goal, map_rid, map_ready)
			if str(rec_act.get("action", "")) == ElysiumRecoveryController.ACTION_PRIORITY_REPATH:
				coordinator.path_scheduler.request_path(aid, goal, true, 120)


func _advance_along_path(
	aid: String, pos: Vector3, path: PackedVector3Array, speed: float, dt: float
) -> Vector3:
	var wp_idx := clampi(int(_agent_waypoints.get(aid, 1)), 1, path.size() - 1)
	var target_wp: Vector3 = path[wp_idx]
	var to_wp := target_wp - pos
	var dist := to_wp.length()
	var step_len := speed * dt
	var next_pos := pos
	var vel := Vector3.ZERO
	if dist <= step_len:
		next_pos = target_wp
		if wp_idx + 1 < path.size():
			_agent_waypoints[aid] = wp_idx + 1
	elif dist > 0.0001:
		vel = (to_wp / dist) * speed
		next_pos = pos + vel * dt

	var moved := next_pos.distance_to(pos)
	_total_distance_moved += moved
	coordinator.agent_registry.update_agent_kinematics(aid, next_pos, vel)
	coordinator.spatial_index.upsert_entry(aid, next_pos)
	var lod := coordinator.lod_controller.get_agent_lod(aid)
	coordinator.avoidance.update_agent_avoidance(aid, next_pos, vel, lod)
	return next_pos
