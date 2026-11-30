# Benchmarks, CI Integration, Extension Interfaces & Troubleshooting

## 1. Reproducible Benchmark Runner (`tools/run_world_streaming_benchmark.py`)

The benchmark suite compares five controlled configurations over an identical synthetic $7 \times 7$ (`49`-chunk, `20` props/chunk) 3D world and an identical deterministic observer trajectory (orbital traversal + mid-run cross-world teleport):

1. `full_static_world` — All 49 chunks and discrete prop nodes instantiated up front.
2. `streaming_only` — Dynamic chunk streaming (`active_radius_chunks = 1`), discrete props, LOD off.
3. `streaming_with_lod` — Dynamic chunk streaming + 3-band distance LOD + hysteresis.
4. `streaming_with_lod_and_multimesh` — Dynamic chunk streaming + LOD + chunk-scoped `MultiMesh` batching.
5. `streaming_tight_frame_budget` — Streaming + LOD + `MultiMesh` under a stricter `max_activations_per_frame = 1`, `500 us` soft tick budget.

### Phase Separation & Measurement Honesty

- **Import Phase (`import_duration_ms`):** Executed in a separate `godot --headless --import` invocation prior to measurement.
- **Warm-Up Phase (`--warmup-frames`):** Drives the scene and shader/pipeline setup before calling `diagnostics.reset_samples()`.
- **Measurement Phase (`--measured-frames`):** Captures `initial_setup_usec`, frame-time `median`/`P95`/`P99`/`max`, chunk activation/release latencies, `peak_active_chunks`, `peak_active_render_nodes`, `multimesh_batched_instances`, and `Performance.MEMORY_STATIC_MAX`.
- **Important Disclaimer:** Headless runs and `Xvfb` + Mesa `llvmpipe` / `Lavapipe` software-rendered runs validate algorithmic scaling and active-node reduction only; they are **never** presented as hardware GPU benchmarks or guaranteed FPS targets.

```bash
python3 tools/run_world_streaming_benchmark.py \
  --godot-bin godot-4.6.3 \
  --mode forward_plus \
  --warmup-frames 12 \
  --measured-frames 48 \
  --output-dir /tmp/ws_bench_out
```

---

## 2. CI Integration (`.github/workflows/world-streaming-ci.yml`)

- **Standard PR / Push Job (`world-streaming-qa`):** Runs Ruff, `mypy --strict`, `gdformat --check`, `gdlint`, `shellcheck`, `actionlint`, `yamllint -s`, `markdownlint-cli2`, the full Python + Godot `4.6.3` & `4.7.2` (`headless`, `gl_compatibility`, `forward_plus` Lavapipe) integration & 1,000-transition stress suite (`ObjectDB` leak checks enforced), and a bounded 24-frame Forward+ benchmark smoke run uploaded as `world-streaming-benchmark-reports`.
- **Optional Extended Benchmark Job (`extended-benchmark`):** Triggered manually via `workflow_dispatch` for longer 120-frame cross-version comparisons without slowing routine PR checks.

---

## 3. Optional Cross-Module & Persistence Extension Interfaces

The toolkit has **zero mandatory dependencies** on other open PRs or modules, while providing clean optional integration seams:

1. **Performance Monitor Bridge (`ElysiumStreamingDiagnostics.attach_performance_monitor`):** Accepts any object exposing `get_snapshot() -> Dictionary` via a `WeakRef` and embeds live telemetry under `external_performance_monitor`.
2. **Asset Pipeline Manifest Adapter (`build_asset_pipeline_manifest_hints`):** Cross-references `world_manifest.json` chunk `resource_path` entries against an `audit_report.json` payload to surface triangle counts and disk sizes per chunk.
3. **Visual Regression & PBR Material Compatibility:** Deterministic `step_streaming(delta, true)` + `SYNCHRONOUS_BUDGETED` queue mode produces repeatable chunk & LOD states suitable for visual regression capture scenes, while standard `.tres` `StandardMaterial3D` assets authored by the PBR Material Toolkit load seamlessly via `ResourceLoader` and `MultiMesh` material slots.
4. **Chunk State Persistence Hooks (`ElysiumChunkStateStore`):** Chunk root scripts may implement `extract_streaming_chunk_state() -> Dictionary` and `apply_streaming_chunk_state(state: Dictionary) -> void` to persist harvested props or switches across chunk unloads without coupling the toolkit to a specific savegame format.

---

## 4. Known Limitations

1. **Non-Abortable In-Flight `ResourceLoader` Calls:** Godot 4 cannot interrupt an already-executing `ResourceLoader.load()` mid-parse; cancelled in-flight loads are safely discarded upon worker completion rather than preempted on the worker thread.
2. **Soft Microsecond Budgets:** `main_thread_budget_usec` gates subsequent operations within a tick, not indivisible single-node `PackedScene.instantiate()` calls.
3. **Finite Concurrency Testing:** `test_repeated_worker_pool_shutdown_race_probe` runs repeated multi-process shutdown stress checks with `ObjectDB` verification, which raises confidence but cannot mathematically prove the absence of all OS-scheduler race conditions.
4. **No Automatic Mesh Simplification / Impostor Baking:** `ElysiumLODController` switches pre-authored LOD meshes and impostor nodes; offline mesh decimation belongs to external DCC/import pipelines.

---

## 5. Troubleshooting

- **Chunks remain in `FAILED` state:** Verify `chunk_load_failed` signal reason; ensure `resource_path` starts with `res://` (no `..` or symlinks) or register `set_procedural_chunk_builder(...)` for procedural chunks.
- **LOD bands switch too frequently near boundaries:** Increase `lod_controller.hysteresis_distance` (e.g., from `4.0` to `8.0` units).
- **`MultiMesh` instances disappear at certain camera angles:** Ensure instance transforms are passed in chunk-local coordinates so `ElysiumChunkMultiMeshInstancer` computes an accurate merged `custom_aabb`.
- **`ObjectDB instances leaked at exit` in custom scenes:** Ensure `manager.shutdown_streaming()` (automatically called in `_exit_tree()`) runs before freeing custom external `Node` references held outside the scene tree.
