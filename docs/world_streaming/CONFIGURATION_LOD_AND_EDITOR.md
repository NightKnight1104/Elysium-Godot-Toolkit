# Streaming Configuration, LOD Hysteresis, MultiMesh & Editor Plugin

## 1. Streaming & Frame-Time Budget Configuration

`ElysiumWorldStreamingManager` configurations can be validated offline in Python via [`StreamingConfigSpec`](../../world_streaming/python/safety_and_manifest.py) or imported/exported at runtime and in the Godot Editor as JSON (see [`streaming_config_balanced.json`](../../world_streaming/godot/demo/streaming_config_balanced.json)):

| Parameter | Default | Purpose |
| --- | ---: | --- |
| `chunk_size` | `64.0` | World-space side length of each regular chunk (`>= 1.0`). |
| `use_3d_partitioning` | `false` | `false` = 2D XZ terrain grid (`chunk_x_z`); `true` = 3D XYZ volumetric grid (`chunk_x_y_z`). |
| `active_radius_chunks` | `2` | Chebyshev chunk radius around each active observer (`(2R+1)^2` chunks in 2D). |
| `unload_margin_chunks` | `1` | Additional outer retention ring before chunks transition to `DEACTIVATION_PENDING`. |
| `max_active_chunks` | `64` | Hard ceiling on simultaneously instantiated `ACTIVE` chunks. |
| `max_queued_requests` | `128` | Bounded request queue size protecting against unbounded backlog growth. |
| `max_concurrent_loads` | `2` | Maximum simultaneous `WorkerThreadPool` resource-loading tasks. |
| `max_activations_per_frame` | `2` | Maximum chunks instantiated & attached to `SceneTree` per streaming tick. |
| `max_releases_per_frame` | `4` | Maximum chunks torn down & freed per streaming tick. |
| `main_thread_budget_usec` | `2000` | Soft target budget (`2.0 ms`) checked between atomic main-thread steps. |
| `update_interval_sec` | `0.05` | Minimum interval between streaming ticks (`0.0` = every frame). |
| `max_speculative_chunks` | `6` | Hard cap on velocity-predicted lookahead chunks (`ElysiumPredictiveStreamer`). |

### Soft Budget Honesty & Anti-Starvation

- **Interruptibility Boundary:** `ElysiumStreamingBudgetController` checks elapsed microseconds *between* individual chunk activations and releases. A single indivisible engine call (such as instantiating a very heavy `PackedScene`) cannot be preempted mid-call and may exceed `main_thread_budget_usec`; when this happens, `budget_overruns` increments and remaining pending activations yield to the next tick. A configured time budget is therefore **not** a hard upper bound on frame time.
- **Anti-Starvation Aging:** Every tick, queued requests gain `age_ticks * starvation_boost_per_tick` effective priority so distant but still-required chunks are never indefinitely starved by nearby churn.

---

## 2. Distance & Screen-Space LOD Configuration (`ElysiumLODController`)

- **Hysteresis Stability:** Given band thresholds $[d_0, d_1, d_2]$ and `hysteresis_distance` $h$:
  - Coarsening $\text{LOD}_k \to \text{LOD}_{k+1}$ requires $\text{distance} > d_k + h$.
  - Refining $\text{LOD}_{k+1} \to \text{LOD}_k$ requires $\text{distance} < d_k - h$.
- **Screen-Space Mode (`use_screen_size_selection = true`):** Evaluates projected vertical screen coverage $\text{world\_height} / (2 \cdot d \cdot \tan(\text{FOV}/2))$ against `screen_ratio_thresholds`.
- **Multi-Observer Evaluation:** Uses the minimum distance across all enabled `ElysiumStreamingObserver` instances so objects near *any* active camera/player render at full detail.
- **Prepared Impostor & Cull Bands:** Supports optional pre-authored billboard/impostor nodes (`enable_impostor_band = true`, `impostor_start_distance`) and full visibility culling beyond `cull_distance + h` without claiming automatic impostor texture baking.

---

## 3. Chunk-Scoped MultiMesh Instancing (`ElysiumChunkMultiMeshInstancer`)

- Batches recurring decorative props (`pine_prop`, `boulder_prop`, grass, debris) per chunk by `mesh_key`, computing an exact merged `custom_aabb` across all instance `Transform3D` bounds so Godot's frustum culler never prematurely hides off-origin instances.
- **Interactive & Collision Safety Guard:** Descriptors marked `"interactive": true` or `"has_collision": true` are **never** merged into visual-only `MultiMesh` batches; they are returned in `excluded_interactive` so doors, pickups, physics bodies, and scripted NPCs retain discrete nodes.

---

## 4. Godot 4 Editor Plugin & 3D Gizmos (`addons/elysium_world_streaming/`)

Enabling `res://addons/elysium_world_streaming/plugin.cfg` adds:

1. **`ElysiumWorldStreamingGizmoPlugin` (3D Viewport):** Draws cyan wireframes for `active_radius_chunks`, amber wireframes for `active_radius_chunks + unload_margin_chunks`, and red wireframes for `world_bounds` whenever an `ElysiumWorldStreamingManager` is selected.
2. **`World Streaming` Bottom Panel (`ElysiumWorldStreamingPanel`):**
   - Edits chunk size, radii, active-chunk limits, microsecond budgets, and starter LOD presets via Godot's **`EditorUndoRedoManager`** (`Ctrl+Z` / `Ctrl+Y` supported).
   - Validates `res://` chunk manifest JSON files non-destructively.
   - Exports and imports streaming configuration JSON files and inspects live queue/cache/MultiMesh diagnostics.
   - **Non-Intrusive Guarantee:** Never modifies scenes or `project.godot` without explicit user action.
