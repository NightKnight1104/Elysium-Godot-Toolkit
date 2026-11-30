# World Streaming & LOD Toolkit — Architecture, Installation & Public API

## 1. Strategic Overview & Added Value Over Native Godot Primitives

While Godot 4 ships native building blocks (`ResourceLoader`, `WorkerThreadPool`, `GeometryInstance3D.visibility_range_begin/end`, and `MultiMeshInstance3D`), assembling an open-world streaming runtime directly from raw primitives leaves critical gaps:

| Challenge in Large 3D Worlds | Native Godot 4 Alone | Elysium World Streaming & LOD Toolkit |
| --- | --- | --- |
| **Chunk State & Teleport Races** | Manual scene dictionaries; stale background loads can instantiate after player teleports away. | Explicit 10-state `ElysiumChunkLifecycle` guarded by monotonic `generation` tokens. |
| **Async Loading & Exit Leaks** | `ResourceLoader.load_threaded_request` offers no cancel API and uncollected tokens risk exit warnings. | Bounded `ElysiumResourceRequestQueue` over `WorkerThreadPool`, path deduplication, starvation aging, and clean `shutdown()` draining. |
| **Shared Resource Ownership** | Global `Resource` ref-count or manual `CACHE_MODE_REUSE` without eviction grace periods. | `ElysiumStreamingResourceCache` pins active owners (`owners.size() > 0`), applies LRU + `unload_grace_msec`, and emits budget warnings. |
| **Main-Thread Frame Spikes** | Unbounded `instantiate()` + `add_child()` bursts in a single frame. | `ElysiumStreamingBudgetController` caps activations/releases/dispatches per tick and measures soft microsecond overruns. |
| **LOD Flickering & Prop Counts** | Distance thresholds without multi-observer logic or interactive-object batch safety. | `ElysiumLODController` hysteresis + screen-size mode + `ElysiumChunkMultiMeshInstancer` interactive-actor exclusion guard. |

## 2. Modular Component Architecture (Zero Singletons)

Every component is a regular `RefCounted` or `Node3D` class that can be instantiated independently without autoloads or global state:

```mermaid
flowchart TD
    Obs["ElysiumStreamingObserver (1..N)"] --> Mgr["ElysiumWorldStreamingManager (Node3D)"]
    Mgr --> Grid["ElysiumSpatialGrid (2D XZ / 3D XYZ + Safe Manifests)"]
    Mgr --> Pred["ElysiumPredictiveStreamer (Velocity Lookahead + Cap)"]
    Mgr --> Life["ElysiumChunkLifecycle (10-State FSM + Generations)"]
    Mgr --> Queue["ElysiumResourceRequestQueue (Priority + Multi-Owner + WorkerPool)"]
    Mgr --> Cache["ElysiumStreamingResourceCache (Owner Pinning + Grace LRU)"]
    Mgr --> Budget["ElysiumStreamingBudgetController (Per-Tick Caps + Soft us Budget)"]
    Mgr --> LOD["ElysiumLODController (Distance / Screen Ratio + Hysteresis)"]
    Mgr --> MM["ElysiumChunkMultiMeshInstancer (Batching + Interactive Guard)"]
    Mgr --> Store["ElysiumChunkStateStore (Serializable Delta Persistence)"]
    Mgr --> Diag["ElysiumStreamingDiagnostics (Percentiles + JSON/CSV Export)"]
```

## 3. Installation & Minimal GDScript Quickstart

Copy `world_streaming/godot/addons/elysium_world_streaming/` to `res://addons/elysium_world_streaming/`. You can use the full manager or individual components directly:

```gdscript
extends Node3D

var manager: ElysiumWorldStreamingManager
var player_observer: ElysiumStreamingObserver

func _ready() -> void:
    manager = ElysiumWorldStreamingManager.new()
    manager.chunk_size = 64.0
    manager.active_radius_chunks = 2
    manager.unload_margin_chunks = 1
    add_child(manager)

    var f := FileAccess.open("res://demo/world_manifest.json", FileAccess.READ)
    manager.grid.load_manifest_dict(JSON.parse_string(f.get_as_text()) as Dictionary)

    player_observer = ElysiumStreamingObserver.new()
    add_child(player_observer)
    manager.register_observer(player_observer)
```

## 4. Public API Summary

| Class | Base | Key Public Methods |
| --- | --- | --- |
| `ElysiumWorldStreamingManager` | `Node3D` | `register_observer()`, `unregister_observer()`, `step_streaming()`, `apply_config_dict()`, `export_config_dict()`, `get_diagnostics_snapshot()`, `shutdown_streaming()` |
| `ElysiumSpatialGrid` | `RefCounted` | `configure()`, `world_to_chunk()`, `chunk_to_world_origin()`, `format_chunk_id()`, `parse_chunk_id()`, `select_chunks_for_observers()`, `load_manifest_dict()`, `is_safe_res_uri()` |
| `ElysiumStreamingObserver` | `Node3D` | `sample_motion()`, `sample_external_position()`, `notify_explicit_teleport()`, `reset_tracking()` |
| `ElysiumChunkLifecycle` | `RefCounted` | `begin_new_request()`, `transition()`, `bump_generation_for_abort()`, `is_generation_current()`, `mark_failed()`, `get_state_counts()`, `prune_unloaded_records()` |
| `ElysiumResourceRequestQueue` | `RefCounted` | `enqueue_request()`, `update_owner_priority()`, `cancel_owner()`, `pump()`, `shutdown()`, `get_stats()` |
| `ElysiumStreamingResourceCache` | `RefCounted` | `try_acquire_existing()`, `store_and_acquire()`, `release_owner()`, `evict_within_budget()`, `sweep_expired_unreferenced()`, `get_memory_snapshot()` |
| `ElysiumStreamingBudgetController` | `RefCounted` | `should_step()`, `begin_tick()`, `can_activate_another()`, `can_release_another()`, `end_tick()`, `get_stats()` |
| `ElysiumLODController` | `RefCounted` | `configure_bands()`, `register_lod_group()`, `evaluate_level_for_distance()`, `update_all_groups()`, `get_distribution()` |
| `ElysiumChunkMultiMeshInstancer` | `RefCounted` | `build_chunk_batches()`, `release_chunk_batches()`, `clear_all_batches()`, `get_stats()` |
| `ElysiumPredictiveStreamer` | `RefCounted` | `compute_speculative_chunks()`, `invalidate_all()`, `get_stats()` |
| `ElysiumChunkStateStore` | `RefCounted` | `set_chunk_value()`, `mark_entity_removed()`, `capture_from_chunk_node()`, `apply_to_chunk_node()`, `export_serializable_dict()`, `import_serializable_dict()` |
| `ElysiumStreamingDiagnostics` | `RefCounted` | `attach_performance_monitor()`, `build_snapshot()`, `export_json_string()`, `export_csv_string()` |
