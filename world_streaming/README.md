# Elysium Godot Toolkit — Standalone World Streaming & LOD Toolkit

A modular, non-intrusive open-source 3D world streaming, priority async resource loading, ref-counted LRU caching, distance/screen-space LOD, chunk-scoped MultiMesh batching, Editor gizmo/inspector, and reproducible benchmark toolkit for **Godot 4** (`4.6.3-stable` and `4.7.2-stable`) and **Python 3.10+**.

## Why Use This Over Raw Native Godot Primitives Alone?

Godot 4 provides low-level building blocks (`ResourceLoader`, `GeometryInstance3D.visibility_range_*`, `MultiMeshInstance3D`, `WorkerThreadPool`), yet large 3D worlds still face recurring production hazards that require an explicit orchestration layer:

- **Explicit 10-State Chunk Lifecycle + Generation Tokens:** Eliminates duplicate chunk instantiation, zombie async completions after player teleportation, and double-free bugs.
- **Controlled Multi-Owner Priority Queue & Safe Shutdown:** Deduplicates identical `res://` requests across chunks/observers, ages lower-priority required loads to prevent starvation, avoids `ResourceLoader.load_threaded_request` exit-token pitfalls via bounded `WorkerThreadPool` slots, and distinguishes true pre-I/O `QUEUED` cancellation from safe main-thread discard of non-abortable `IN_FLIGHT` loads.
- **Owner-Pinned LRU Cache With Unload Grace Period:** Never frees shared resources while any chunk holds ownership, and suppresses boundary-oscillation thrashing via configurable cooldown timers.
- **Soft Main-Thread Frame-Time Budgets:** Caps activations, releases, and load dispatches per tick while tracking indivisible engine instantiation overruns honestly.
- **Hysteresis LOD + Interactive-Safe MultiMesh Batching:** Prevents LOD popping across band boundaries and batches decorative foliage/rocks per chunk with valid `custom_aabb` bounds while never collapsing interactive or colliding actors into visual-only `MultiMesh` instances.

## Quickstart

### 1. Drop-In Godot 4 Addon Installation

1. Copy `world_streaming/godot/addons/elysium_world_streaming/` into `res://addons/elysium_world_streaming/` in your Godot 4 project.
2. Enable **Elysium World Streaming & LOD** under **Project -> Project Settings -> Plugins**.
3. Add an `ElysiumWorldStreamingManager` node to your 3D world scene and attach an `ElysiumStreamingObserver` node to your player or `Camera3D`, then register `manager.register_observer(observer)`.

### 2. Run Automated Tests & Controlled Benchmarks

```bash
# Run Python security/manifest tests + Godot 4.6.3 & 4.7.2 integration & 1,000-transition stress tests
python3 tools/run_world_streaming_tests.py

# Run 5-scenario controlled benchmark (Static vs. Streaming vs. LOD vs. MultiMesh vs. Tight Budget)
python3 tools/run_world_streaming_benchmark.py \
  --godot-bin godot-4.6.3 \
  --mode forward_plus \
  --warmup-frames 12 \
  --measured-frames 48 \
  --output-dir /tmp/ws_benchmarks
```

## Documentation Index

- [Architecture, Installation, Quickstart & Public API](../../docs/world_streaming/README.md)
- [Chunk Lifecycle, Thread-Safety Model, Ownership & Memory Budgets](../../docs/world_streaming/LIFECYCLE_THREADING_AND_MEMORY.md)
- [Streaming Config, LOD Hysteresis, MultiMesh & Editor Plugin Guide](../../docs/world_streaming/CONFIGURATION_LOD_AND_EDITOR.md)
- [Benchmark Guide, CI Integration, Extension Hooks, Limitations & Troubleshooting](../../docs/world_streaming/BENCHMARKS_EXTENSIONS_AND_TROUBLESHOOTING.md)

## License

MIT License (`NightKnight1104/Elysium-Godot-Toolkit`).
