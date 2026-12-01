# Navigation & AI Performance Toolkit — Architecture, APIs & Thread-Safety

## 1. Architectural Overview & Zero-Singleton Modularity

The toolkit augments Godot 4's native `NavigationServer3D` rather than reimplementing polygon navmesh A* or low-level RVO solvers. Every subsystem is an independent `RefCounted` or `Node` component with documented public methods and **no mandatory Autoload/singleton dependencies**:

```mermaid
flowchart TD
    WM["ElysiumNavigationWorldManager"] --> RC["ElysiumNavigationReadinessController"]
    AR["ElysiumNavigationAgentRegistry"] --> PS["ElysiumPathfindingScheduler"]
    RC --> PS
    PC["ElysiumPathCache"] --> PS
    PS -->|"NavigationServer3D.map_get_path"| NS["Godot NavigationServer3D"]
    LOD["ElysiumAILodController"] --> SIM["ElysiumAISimulationScheduler"]
    SP["ElysiumSpatialIndex3D"] --> CM["ElysiumCrowdManager"]
    SP --> BP["ElysiumBehaviorAndPerception"]
    AV["ElysiumAvoidanceController"] -->|"agent_create / RVO"| NS
    SD["ElysiumStuckDetector"] --> REC["ElysiumRecoveryController"]
    DIAG["ElysiumNavigationDiagnostics"] --- PS
    DIAG --- SD
    DIAG --- REC
```

Developers can instantiate individual classes (e.g., `ElysiumSpatialIndex3D` or `ElysiumPathfindingScheduler` alone) or use the optional [`ElysiumNavigationCoordinator`](../../navigation_ai/godot/addons/elysium_navigation_ai/navigation_coordinator.gd) facade.

## 2. Public Component Summary

| Component | Script | Primary Public Interface |
| --- | --- | --- |
| **World Manager** | `navigation_world_manager.gd` | `create_managed_map()`, `register_external_map()`, `create_and_register_region()`, `set_region_enabled()`, `update_region_mesh()`, `create_and_register_link()`, `force_synchronize_map()`, `release_map()`, `shutdown_all()` |
| **Readiness Controller** | `navigation_readiness_controller.gd` | `track_map()`, `notify_topology_mutated()`, `poll_synchronization()`, `is_map_query_ready()`, `get_map_state()`, `get_map_generation()`, `on_streaming_chunk_loaded()` |
| **Agent Registry** | `navigation_agent_registry.gd` | `register_profile()`, `register_agent()`, `unregister_agent()`, `set_agent_active()`, `set_agent_map()`, `update_agent_kinematics()`, `prune_invalid_owners()` |
| **Pathfinding Scheduler** | `pathfinding_request_scheduler.gd` | `should_refresh_path()`, `request_path()`, `cancel_agent_requests()`, `cancel_map_requests()`, `process_budget()` |
| **Path Cache** | `path_cache.gd` | `lookup_path()`, `store_path()`, `invalidate_map()`, `invalidate_stale_generations()`, `get_stats()` |
| **AI-LOD Controller** | `ai_lod_controller.gd` | `set_observers()`, `set_agent_relevance()`, `evaluate_agent_lod()`, `set_blackboard_value()`, `get_lod_distribution()` |
| **AI Simulation Scheduler** | `ai_simulation_scheduler.gd` | `set_task_base_interval()`, `register_agent()`, `step_simulation_slice()` |
| **Spatial Index 3D** | `spatial_index_3d.gd` | `configure()`, `upsert_entry()`, `teleport_entry()`, `remove_entry()`, `query_radius()`, `query_k_nearest()`, `query_radius_linear_reference()` |
| **Crowd Manager** | `crowd_manager.gd` | `create_crowd_group()`, `set_group_members()`, `distribute_group_goal()`, `compute_local_separation()` |
| **Avoidance Controller** | `avoidance_controller.gd` | `register_avoidance_agent()`, `update_agent_avoidance()`, `switch_agent_map()`, `release_agent()`, `shutdown_all()` |
| **Stuck Detector** | `stuck_detector.gd` | `evaluate_step()`, `record_failed_repath()`, `reset_agent_stuck_state()`, `get_stuck_agent_ids()` |
| **Recovery Controller** | `recovery_controller.gd` | `step_cooldowns()`, `request_recovery()`, `reset_agent_recovery()`, `is_agent_in_error_state()` |
| **Behavior & Perception** | `behavior_and_perception.gd` | `register_fsm_agent()`, `request_state_transition()`, `enqueue_behavior_task()`, `process_behavior_budget()`, `query_perception_candidates()` |
| **Diagnostics & Metrics** | `navigation_diagnostics.gd` | `record_event()`, `record_frame_step_metrics()`, `build_metrics_report()`, `to_performance_monitor_payload()`, `get_test_event_trace()` |
| **Editor Tools** | `navigation_editor_panel.gd`, `navigation_agent_gizmo_3d.gd` | `attach_live_coordinator()`, `apply_config_parameter()`, `export_report_to_user_dir()`, `ElysiumNavDebugMarker3D` |

## 3. Thread-Safety & Asynchronous Execution Model

Godot `4.6.3-stable` and `4.7.2-stable` impose strict threading rules on `SceneTree` nodes, `PhysicsDirectSpaceState3D`, and `RID` lifecycle mutations:

1. **Budgeted Main/Physics-Thread Scheduling Preferred Over Unsafe Threading:** Rather than spawning per-agent OS threads or mutating shared GDScript `Dictionary`/`Array` state across worker threads, `ElysiumPathfindingScheduler`, `ElysiumAISimulationScheduler`, and `ElysiumBehaviorAndPerception` amortize work deterministically across frames using bounded item caps and microsecond soft budgets.
2. **Safe Node Ownership (`WeakRef`):** `ElysiumNavigationAgentRegistry` never holds strong references to scene `Node` owners; `prune_invalid_owners()` verifies `is_instance_valid()` before any access and automatically purges pending path requests, spatial buckets, and avoidance RIDs when an owner node is freed.
3. **Physics Context Enforcement:** Raycast line-of-sight checks in `ElysiumBehaviorAndPerception.query_perception_candidates()` execute **only** when the caller explicitly passes `PhysicsDirectSpaceState3D` from `_physics_process()`.
4. **Stale Result Guarding:** Every path request records `(agent_id, map_id, map_generation)`. If an agent unregisters, switches maps, or a streaming chunk mutates the map generation before delivery, stale results are discarded (`path_results_stale_discarded`).

## 4. Optional Cross-Toolkit Interfaces (Loose Coupling)

The module runs completely standalone while offering pure-Dictionary integration hooks:

- **Performance Monitor Toolkit:** `diagnostics.to_performance_monitor_payload(active_agents, pending_requests, cache_bytes)` exports measured CPU pathfinding/AI means and P95s (`gpu_time_ms: null`).
- **World Streaming & LOD Toolkit:** Call `readiness.on_streaming_chunk_loaded(map_id, active_regions)` / `on_streaming_chunk_unloading(...)` whenever world chunks register or unload `NavigationRegion3D` resources — zero dependency on PR `#13`.
- **Savegame & Migration Toolkit:** `agent_registry.to_savegame_identities_snapshot()` exports stable `object_id` records (`agent_id`, `map_id`, `profile_id`, `[x, y, z]`) compatible with persistent identity validation — zero dependency on PR `#15`.
- **Automated Gameplay Testing Toolkit (Future Extension):** `diagnostics.get_test_event_trace()` exposes bounded, timestamped, machine-readable navigation/stuck/recovery events for deterministic test assertions.
