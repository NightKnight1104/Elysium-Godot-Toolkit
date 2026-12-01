# Navigation World Management, Readiness Synchronization, Scheduler & Path Cache

## 1. Godot `NavigationServer3D` Lifecycle & Empirical Synchronization Guarantees

Godot 4's `NavigationServer3D` processes map creation, region attachment, polygon edge merging, and `free_rid()` asynchronously on an internal command queue flushed during physics synchronization steps (`_physics_process` or explicit `NavigationServer3D.map_force_update()`):

1. **Two-Iteration Cold-Start Rule (Verified on Godot `4.6.3-stable` & `4.7.2-stable`):**
   - When `map_create()` is called (`iteration_id == 0`) and an enabled `NavigationRegion3D` / `region_create()` with a `NavigationMesh` is attached in the same frame:
     - Sync iteration `1` activates the map container (`map_get_path` still returns `[]`!).
     - Sync iteration `2` merges the region's navigation polygons (`map_get_path` and `map_get_closest_point` now succeed!).
   - Calling `map_get_closest_point()` or `map_get_path()` while `iteration_id == 0` emits Godot's C++ engine error:
     `NavigationServer navigation map query failed because it was made before first map synchronization.`
2. **Deferred `free_rid()` Flushing:** Calling `NavigationServer3D.free_rid(map_rid)` queues destruction until the next server sync tick; `NavigationServer3D.get_maps()` reflects removal once the command queue flushes.

## 2. Explicit Readiness State Machine (`ElysiumNavigationReadinessController`)

`ElysiumNavigationReadinessController` prevents premature queries, infinite waits, and stale path usage across seven explicit states plus a bounded timeout state:

- `initializing` -> `registered` (map registered, `0` enabled regions)
- `sync_pending` (enabled regions > 0; waiting for `map_get_iteration_id(map_rid) >= required_min_iteration`, accounting for the `+2` cold-start iteration delta when `cur_iter == 0` and `+1` on subsequent updates)
- `ready` (map active, valid `RID`, enabled regions > 0, and `iteration_id >= required_min_iteration`)
- `updating` (a previously `ready` map had regions/links added, toggled, or rebuilt; `generation` increments monotonically)
- `disabled` (explicitly deactivated via `set_map_active(map_id, false)`)
- `released` (map `RID` freed by `release_map()` or detected as externally freed)
- `error_sync_timeout` (synchronization did not complete within `max_sync_wait_sec`, default `5.0s`, preventing deadlocks when physics processing is paused or misconfigured)

### Streaming & Teleportation Compatibility

- Dynamic region loads/unloads bump `map_generation` and transition the map through `updating -> ready`.
- `teleport_agent(agent_id, new_pos, new_map_id)` cancels any queued requests on the previous map, clears the agent's stale path, updates the spatial index atomically, and resets stuck/recovery counters.

## 3. Budgeted Pathfinding Request Scheduler (`ElysiumPathfindingScheduler`)

### Request Classes & Anti-Starvation Priority Aging

| Agent Class | Default Base Priority | Typical Role |
| --- | ---: | --- |
| `companion` | `100` | Player companions & party members |
| `active_combat` | `85` | NPCs actively fighting the player |
| `player_engaged` | `70` | Alerted guards / dialogue targets |
| `nearby_neutral` | `50` | Nearby town / ambient NPCs |
| `distant_npc` | `25` | Mid/far-range patrols |
| `background` | `10` | Ambient background simulation |

Effective priority is computed dynamically as:

$$\text{effective\_priority} = \text{base\_priority} + (\text{now\_sec} - \text{enqueued\_sec}) \times \text{aging\_priority\_per\_sec}$$

Ties break strictly by monotonic `seq` (**FIFO within equal priority**). Because waiting requests gain `aging_priority_per_sec` (`25.0/s` default), low-priority `background` NPCs steadily advance past newly submitted medium-priority requests and can **never starve**.

### Soft CPU Budgets & Honest Overrun Tracking

- `max_requests_per_frame` caps query count per tick; `soft_cpu_budget_usec` (`1500` µs default) stops pulling additional requests once elapsed time reaches the budget.
- Because an individual C++ `NavigationServer3D.map_get_path()` call over a huge navmesh is non-preemptible once started, `soft_cpu_budget_usec` is an **honest soft budget** (not a hard real-time preemption guarantee). Whenever a query causes elapsed time to exceed `soft_cpu_budget_usec`, `soft_budget_overruns` increments and a `soft_budget_overrun` diagnostic event is recorded.

### Smart Path Refresh (`should_refresh_path`)

Redundant frame-by-frame repathing toward slightly jittering targets is suppressed unless:

1. `force_blocked == true` (safety/gameplay override always wins),
2. The agent has no current path or `map_generation` changed since the path was computed, OR
3. Both `min_repath_interval_sec` has elapsed **and** the target moved at least `target_move_threshold` meters.

## 4. Bounded Path Cache (`ElysiumPathCache`) & Trade-Offs

- **Composite Isolation Key:** `(map_id, map_generation, profile_id, navigation_layers, optimize, quantized_start_cell, quantized_goal_cell)`. Different maps, generations, agent radii/profiles, or navigation layer masks **never** share entries.
- **Conservative Floor & Endpoint Validation:** Quantized cells risk false sharing across stacked floors or thin walls. Every cache lookup additionally verifies `abs(start.y - origin_start.y) <= max_vertical_reuse_delta` (`0.6m`), `start.distance_to(origin_start) <= max_endpoint_reuse_radius` (`1.25m`), and optional custom `corridor_validator` checks before adapting `[0]` and `[-1]` endpoints. If validation fails, a fresh path is computed.
- **Short-TTL Negative Caching:** Unreachable targets (`path.is_empty()`) are cached only for `negative_ttl_sec` (`1.0s`) and flushed immediately on any `map_generation` bump.
- **When Path Caching Helps vs. Hurts:** Path caching helps when squads or crowds repeatedly route between common waypoints (`patrol hubs`, `doors`, `chokepoints`). For scatter-random destinations where every query is unique, lookup overhead yields a near-0% hit rate — disable `path_cache.enabled = false` in pure random-walk scenarios.
