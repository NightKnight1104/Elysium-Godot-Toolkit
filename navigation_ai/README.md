# Elysium Navigation & AI Performance Toolkit

Standalone, MIT-licensed navigation lifecycle, readiness synchronization, budgeted pathfinding, bounded path caching, multi-observer AI-LOD, 3D/XZ spatial hash indexing, crowd separation, RVO avoidance management, stuck detection, bounded recovery, `@tool` Godot 4 editor plugin + 3D gizmos, and Python CLI/benchmark toolkit (`Godot 4.6.3-stable` and `4.7.2-stable`, typed GDScript & Python 3.10+).

## When to Use This Toolkit vs. Standard Godot Navigation

- **When Standard Godot `NavigationAgent3D` / `NavigationServer3D` Already Suffices:** Small scenes (`<= 25` active NPCs) on a single static `NavigationRegion3D` loaded once at startup without dynamic world streaming or synchronized crowd repathing rarely need custom scheduling or caching.
- **When This Toolkit Provides Clear Engineering Value:**
  1. **Dynamic Streaming & Multi-Map Worlds:** Prevents Godot C++ `map_get_path` / `get_closest_point` pre-synchronization errors (`iteration_id == 0` or mid-merge region updates) via `ElysiumNavigationReadinessController`.
  2. **50 to 1,000+ Active NPCs:** Eliminates synchronized frame-time spikes when dozens of NPCs repath or scan neighbors simultaneously via `ElysiumPathfindingScheduler` (priority + FIFO + anti-starvation aging + soft CPU microsecond budgets), `ElysiumAISimulationScheduler`, `ElysiumAILodController`, and $O(k)$ `ElysiumSpatialIndex3D` neighborhood queries.
  3. **Long-Running Open Worlds & Complex Geometry:** Detects genuinely stalled agents (`ElysiumStuckDetector`) without false positives on waiting/combat NPCs and executes bounded, loop-free recovery (`ElysiumRecoveryController`).

## Quick Start

### Typed GDScript (`addons/elysium_navigation_ai`)

```gdscript
var coord := ElysiumNavigationCoordinator.new()
coord.world_manager.create_managed_map("overworld", 0.25, 0.25, Vector3.UP, true)

var nav_mesh := ElysiumNavigationWorldManager.create_rectangular_navmesh(Vector2(40.0, 40.0))
coord.world_manager.create_and_register_region("plaza", "overworld", nav_mesh)

coord.register_managed_agent(
    "guard_01",
    "overworld",
    Vector3(-12.0, 0.0, -8.0),
    "standard_humanoid",
    ElysiumNavigationAgentRegistry.CLASS_ACTIVE_COMBAT,
    true
)
coord.path_scheduler.request_path("guard_01", Vector3(18.0, 0.0, 10.0))

# Inside _physics_process(delta):
var step_metrics := coord.step_frame(delta)
```

### Python CLI & Reproducible Godot Benchmarks

```bash
# Validate external configuration JSON
./navigation_ai/navigation_cli.py validate-config --config path/to/nav_config.json

# Run controlled A-E benchmarks inside an actual Godot 4 engine process
./tools/run_navigation_ai_benchmark.py \
  --godot godot-4.6.3 \
  --agents 25,100,250,500,1000 \
  --modes A,B,C,D,E \
  --output-dir /tmp/nav_bench

# Run full automated lifecycle, security, 1,000-cycle stress & multi-engine test suite
./tools/run_navigation_ai_tests.py
```

## Documentation Index

- [Architecture, Public APIs, Thread-Safety Model & Ecosystem Bridges](../docs/navigation_ai/README.md)
- [Navigation World Management, Readiness Synchronization, Scheduler & Path Cache](../docs/navigation_ai/WORLD_READINESS_SCHEDULING_AND_CACHE.md)
- [AI-LOD, Spatial Index, Crowd Management, Avoidance, Stuck Detection & Recovery](../docs/navigation_ai/AI_LOD_SPATIAL_CROWD_AND_RECOVERY.md)
- [Editor Plugin & 3D Gizmos, CLI Reference, Benchmarks & Troubleshooting](../docs/navigation_ai/CLI_EDITOR_BENCHMARKS_AND_TROUBLESHOOTING.md)
