# AI-LOD, Spatial Index, Crowd Management, Avoidance, Stuck Detection & Recovery

## 1. AI Level of Detail (`ElysiumAILodController`) & Budgeted Simulation

### Simulation Tiers & Multi-Factor Relevance

| Tier | Constant | Interval Multiplier | Behavior Policy |
| --- | --- | ---: | --- |
| **LOD 0** | `LOD_0_FULL` (`0`) | `1.0x` | Full high-frequency perception, tactical decisions, RVO avoidance (`10` neighbors) |
| **LOD 1** | `LOD_1_REDUCED` (`1`) | `2.5x` | Reduced decision frequency, RVO avoidance (`4` neighbors) |
| **LOD 2** | `LOD_2_SIMPLIFIED` (`2`) | `5.0x` | Simplified decisions (skips expensive `environment_scan`), direct path steering |
| **LOD 3** | `LOD_3_BACKGROUND` (`3`) | `12.0x` | Coarse background simulation |
| **Dormant** | `LOD_DORMANT` (`4`) | Paused | Optional controlled hibernation beyond `dormant_min_dist` when `enable_dormant_state = true` |

- **Gameplay Relevance Overrides Distance:** Agents flagged with `in_combat = true`, `mission_critical = true`, or `is_interacting = true` immediately promote to `LOD_0_FULL` regardless of distance to observers.
- **Multi-Observer, Hysteresis & Dwell Protection:** Distance is measured to the closest registered observer (`set_observers()`). Stepping down requires crossing `boundary + hysteresis_margin` **and** remaining in the current tier for at least `min_dwell_sec` (`0.5s`), eliminating visible boundary oscillation. Persistent blackboard dictionaries (`set_blackboard_value` / `get_blackboard_value`) survive all LOD transitions without state loss.
- **Physics & Collision Decoupling (`ElysiumAISimulationScheduler`):** Reduced AI decision intervals only throttle high-level cognitive callbacks (`target_selection`, `perception`, `strategic_decision`, `path_refresh`). Continuous velocity integration and physics collisions run uninterrupted every physics step so distant NPCs never tunnel through walls or freeze mid-step.

## 2. 3D & XZ Spatial Hash Index (`ElysiumSpatialIndex3D`)

- **Capabilities:** Supports full 3D `(cx, cy, cz)` cells (`cell_size = 8.0m`, `vertical_cell_size = 4.0m`) and optional `xz_only` mode, negative coordinates via `floor()`, multi-floor height filters (`max_vertical_diff`), dynamic updates, instant teleports, empty-bucket pruning, and filtered radius / $k$-nearest queries.
- **Validated Against Exact Linear Search:** Both GDScript (`query_radius_linear_reference`) and Python (`SpatialHashIndex3DRef.query_linear_reference`) validate results against an exact $O(N)$ scan.
- **When Spatial Indexing Wins vs. Offers No Advantage:**
  - **Strong Advantage:** `>= 100` agents spread across medium/large worlds querying local radii (`r <= 2 * cell_size`).
  - **No Advantage (Explicitly Benchmarked):** Very small populations (`<= 20` agents, where hash-bucket lookup exceeds scanning a 15-element array) or whole-map query radii (`r` spanning every populated cell).

## 3. Crowd Management & Local Avoidance vs. Global Pathfinding

Understanding the four distinct layers of NPC movement prevents common Godot navigation bugs:

1. **Global Pathfinding (`NavigationServer3D.map_get_path`):** Computes static topological corridors across merged `NavigationMesh` polygons and `NavigationLink3D` connectors. Does **not** account for moving NPCs.
2. **Crowd Goal Distribution (`ElysiumCrowdManager`):** Spreads shared group destinations across Phyllotaxis spiral slots snapped onto the navmesh (`map_get_closest_point`) and computes bounded $O(k)$ separation vectors via `ElysiumSpatialIndex3D`.
3. **Local Collision Avoidance (`ElysiumAvoidanceController` / `NavigationServer3D` RVO):** Adjusts horizontal velocities between nearby `LOD_0` / `LOD_1` agents (`agent_set_velocity`). **Avoidance is soft velocity steering — it does NOT enforce physical wall or static-body collision!**
4. **Physical Collision & Locomotion (`CharacterBody3D.move_and_slide` / kinematic integration):** Resolves actual physics geometry constraints each physics frame.

## 4. Perception Pre-Filtering (`ElysiumBehaviorAndPerception`)

`query_perception_candidates()` separates perception into two explicit stages:

1. **Cheap Spatial Pre-Filter (`spatially_in_range: true`):** Queries `ElysiumSpatialIndex3D` with short-window deduplication (`perception_dedup_ttl_sec = 0.12s`). A spatial hit **does not** imply line-of-sight visibility or navigable reachability (e.g., an enemy behind a locked gate).
2. **Physics-Context Raycast (`line_of_sight: "clear" | "occluded"`):** Runs `PhysicsDirectSpaceState3D.intersect_ray()` **only** on the pre-filtered top-$k$ candidates when called inside `_physics_process()`.

## 5. Stuck Detection & Bounded Recovery (`ElysiumStuckDetector` & `ElysiumRecoveryController`)

- **Zero False Positives on Non-Moving Gameplay States:** Agents in `intentional_idle`, `waiting`, `combat_or_animation`, or `navigation_unready` are explicitly exempt and reset their stall anchors.
- **Stall Confirmation:** Moving agents (`activity_mode == "moving"`) track displacement and goal-closing progress over `min_observation_sec` (`1.2s`), distinguishing brief `temporary_obstruction` (`>= 0.5s`) from `confirmed_stuck` (`>= 1.2s` or `>= max_failed_repaths`).
- **Loop-Free Escalation Ladder:**
  1. `recheck_navigation_status`
  2. `realign_local_steering` (lateral tangent nudge)
  3. `boost_priority_and_repath` (priority `+30` forced repath)
  4. `select_alternate_navigable_target` (projected onto valid navmesh via `map_get_closest_point`)
  5. `brief_exponential_backoff_wait` (`base_cooldown_sec * 2^(attempt-1)`, capped at `max_cooldown_sec`)
  6. `opt_in_validated_navmesh_snap` (**disabled by default**; runs only if `allow_opt_in_teleport = true` and snaps strictly within `max_teleport_snap_distance` on the navmesh)
  7. `enter_controlled_error_state` (halts automatic retries once `max_recovery_attempts` is exhausted, emitting `agent_recovery_exhausted`).
