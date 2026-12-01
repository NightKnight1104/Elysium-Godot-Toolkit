@tool
class_name ElysiumNavigationCoordinator
extends RefCounted

var diagnostics := ElysiumNavigationDiagnostics.new()
var readiness := ElysiumNavigationReadinessController.new()
var world_manager: ElysiumNavigationWorldManager = null
var agent_registry: ElysiumNavigationAgentRegistry = null
var path_cache := ElysiumPathCache.new()
var path_scheduler: ElysiumPathfindingScheduler = null
var lod_controller := ElysiumAILodController.new()
var spatial_index := ElysiumSpatialIndex3D.new()
var sim_scheduler := ElysiumAISimulationScheduler.new()
var crowd_manager: ElysiumCrowdManager = null
var avoidance := ElysiumAvoidanceController.new()
var stuck_detector := ElysiumStuckDetector.new()
var recovery := ElysiumRecoveryController.new()
var behavior_perception: ElysiumBehaviorAndPerception = null


func _init() -> void:
	readiness.diagnostics = diagnostics
	spatial_index.diagnostics = diagnostics
	stuck_detector.diagnostics = diagnostics
	recovery.diagnostics = diagnostics
	world_manager = ElysiumNavigationWorldManager.new(readiness, diagnostics)
	agent_registry = ElysiumNavigationAgentRegistry.new(diagnostics)
	path_scheduler = ElysiumPathfindingScheduler.new(
		world_manager, agent_registry, path_cache, diagnostics
	)
	crowd_manager = ElysiumCrowdManager.new(spatial_index)
	behavior_perception = ElysiumBehaviorAndPerception.new(spatial_index)
	agent_registry.agent_unregistered.connect(_on_agent_unregistered)


func register_managed_agent(
	agent_id: String,
	map_id: String,
	initial_pos: Vector3,
	profile_id: String = "standard_humanoid",
	agent_class: String = ElysiumNavigationAgentRegistry.CLASS_NEARBY_NEUTRAL,
	enable_avoidance: bool = false,
	owner_node: Object = null,
	groups: Array[String] = []
) -> bool:
	if not agent_registry.register_agent(
		agent_id, map_id, initial_pos, profile_id, agent_class, owner_node, groups
	):
		return false
	lod_controller.register_agent_state(agent_id)
	spatial_index.upsert_entry(agent_id, initial_pos, agent_class, groups)
	sim_scheduler.register_agent(agent_id)
	stuck_detector.register_agent(agent_id, initial_pos)
	behavior_perception.register_fsm_agent(agent_id, "idle")
	if enable_avoidance:
		var m_rid := world_manager.get_map_rid(map_id)
		var prof := agent_registry.get_profile(profile_id)
		if m_rid.is_valid():
			avoidance.register_avoidance_agent(
				agent_id,
				m_rid,
				initial_pos,
				float(prof["radius"]),
				float(prof["avoidance_priority"])
			)
	return true


func teleport_agent(agent_id: String, new_pos: Vector3, new_map_id: String = "") -> bool:
	if not agent_registry.has_agent(agent_id) or not new_pos.is_finite():
		return false
	if not new_map_id.is_empty():
		path_scheduler.cancel_agent_requests(agent_id)
		agent_registry.set_agent_map(agent_id, new_map_id)
		var m_rid := world_manager.get_map_rid(new_map_id)
		if m_rid.is_valid():
			avoidance.switch_agent_map(agent_id, m_rid)
	agent_registry.update_agent_kinematics(agent_id, new_pos, Vector3.ZERO)
	spatial_index.teleport_entry(agent_id, new_pos)
	stuck_detector.reset_agent_stuck_state(agent_id, new_pos)
	recovery.reset_agent_recovery(agent_id)
	return true


func step_frame(
	delta: float, enable_lod: bool = true, ai_task_callback: Callable = Callable()
) -> Dictionary:
	var frame_t0 := Time.get_ticks_usec()
	agent_registry.prune_invalid_owners()
	world_manager.step(delta)
	recovery.step_cooldowns(delta)

	if enable_lod:
		for aid in agent_registry.get_all_agent_ids():
			if agent_registry.is_agent_active(aid):
				var rec := agent_registry.get_agent_record(aid)
				lod_controller.evaluate_agent_lod(
					aid, rec["position"] as Vector3, int(rec["priority"]), delta
				)

	var path_out := path_scheduler.process_budget(delta)
	var sim_out := sim_scheduler.step_simulation_slice(
		delta, lod_controller if enable_lod else null, ai_task_callback
	)
	var beh_out := behavior_perception.process_behavior_budget(delta)

	var frame_usec := Time.get_ticks_usec() - frame_t0
	var ai_usec := int(sim_out["cpu_usec"]) + int(beh_out["cpu_usec"])
	diagnostics.record_frame_step_metrics(
		float(frame_usec), float(path_out["cpu_usec"]), float(ai_usec)
	)
	return {
		"frame_total_usec": frame_usec,
		"path_cpu_usec": int(path_out["cpu_usec"]),
		"ai_cpu_usec": ai_usec,
		"paths_processed": int(path_out["processed"]),
		"sim_tasks_executed": int(sim_out["tasks_executed"]),
		"pending_paths": path_scheduler.get_pending_count(),
	}


func build_full_diagnostics_snapshot() -> Dictionary:
	return (
		diagnostics
		. build_metrics_report(
			{
				"world": world_manager.get_world_summary(),
				"agents": agent_registry.get_counts(),
				"lod_distribution": lod_controller.get_lod_distribution(),
				"pending_path_requests": path_scheduler.get_pending_count(),
				"path_cache": path_cache.get_stats(),
				"spatial_index": spatial_index.get_stats(),
				"active_avoidance_agents": avoidance.get_active_avoidance_count(),
				"stuck_agents": stuck_detector.get_stuck_agent_ids(),
			}
		)
	)


func shutdown() -> void:
	path_scheduler.clear_all()
	sim_scheduler.clear_all()
	behavior_perception.clear_all()
	crowd_manager.clear_all()
	avoidance.shutdown_all()
	stuck_detector.clear_all()
	recovery.clear_all()
	lod_controller.clear_all()
	spatial_index.clear()
	path_cache.clear()
	agent_registry.clear_all()
	world_manager.shutdown_all()


func _on_agent_unregistered(agent_id: String) -> void:
	path_scheduler.cancel_agent_requests(agent_id)
	lod_controller.unregister_agent_state(agent_id)
	spatial_index.remove_entry(agent_id)
	sim_scheduler.unregister_agent(agent_id)
	crowd_manager.remove_member_from_all_groups(agent_id)
	avoidance.release_agent(agent_id)
	stuck_detector.unregister_agent(agent_id)
	recovery.unregister_agent(agent_id)
	behavior_perception.unregister_agent(agent_id)
