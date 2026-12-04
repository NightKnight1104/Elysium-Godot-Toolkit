# Security Model, Benchmarks, Asset Provenance, Limitations & Troubleshooting

## 1. Security Model & Trust Boundaries

Inspecting third-party character packs or untrusted Godot projects carries code-execution risk if Godot itself is spawned blindly, because Godot evaluates `project.godot` Autoloads, `@tool` `EditorPlugin`s, and `static func _static_init()` blocks during startup/resource loading.

To eliminate accidental code execution:

1. **Pure-Python Static Default:** `char-anim inspect`, `char-anim validate`, `char-anim compare`, `char-anim report`, and `char-anim preset-validate` run **100% in pure Python** by default. They parse `.tscn`, `.tres`, `.gltf`, and `.json` files as plain data and **never** invoke a Godot binary (verified continuously via a hostile `[autoload]` + `_static_init()` canary test).
2. **Explicit Execution Authorization:** Running live in-engine checks (`--live-godot`) or `char-anim benchmark` requires passing `--allow-project-execution`. Without it, the CLI exits immediately with code `2` (`execution_not_authorized`).
3. **Input, Path & Report Hardening:**
   - Enforces file size (`8 MiB`), JSON nesting depth (`28`), duplicate-key rejection, and `NaN`/`Infinity` rejection.
   - Blocks glTF external buffer path traversal (`../` or `/`) and non-object `meshes` entries.
   - Scans the **entire UTF-8 XML buffer** for `<!DOCTYPE` and `<!ENTITY` before parsing JUnit XML (blocking XXE/DTD attacks regardless of XML preamble padding).
   - Rejects Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`) and symlinks **inside** scanned roots while allowing OS-managed symlinks above temporary root directories.
   - Escapes spreadsheet formula prefixes in CSV exports and embeds a strict `Content-Security-Policy` in HTML reports.

## 2. Benchmark Methodology & Recorded Scaling Results

`./tools/run_character_animation_benchmarks.py --counts 1,8,32,64,96 --frames 30` instantiates `N` full 18-bone skinned + 8-BlendShape humanoid characters, discards 5 warmup frames, and measures monotonic CPU update frame durations (`Time.get_ticks_usec()`) across 30 frames with `max_skeleton_updates_per_frame = 32`.

Every report records `gpu_provenance`:

- `headless_or_dummy_no_gpu`: `--headless` CPU-only execution (measures GDScript/Skeleton3D/Animation pose & LOD CPU cost only; **not** GPU skinning throughput).
- `cpu_software_rasterizer`: `Xvfb` with Mesa `llvmpipe` (`gl_compatibility`) or `Lavapipe` (`forward_plus`). Validates rendering correctness and shaders, **not** physical GPU frame rates.
- `physical_or_virtualized_hardware_gpu`: Dedicated hardware GPU driver.

### Recorded Reference CPU Timings (Ubuntu 24.04 Cloud VM, `headless_or_dummy_no_gpu`, 30 Frames)

| Character Count | Godot 4.6.3 Median CPU (ms) | Godot 4.6.3 P95 CPU (ms) | Godot 4.7.2 Median CPU (ms) | Godot 4.7.2 P95 CPU (ms) | Active Skeleton Updates / Frame | Leaked Orphans |
| --- | --- | --- | --- | --- | --- | --- |
| `1` | `0.024` | `0.039` | `0.023` | `0.055` | `1` | `0` |
| `8` | `0.171` | `0.219` | `0.165` | `0.219` | `8` | `0` |
| `32` | `0.706` | `0.968` | `0.674` | `0.913` | `13` (Distance LOD) | `0` |
| `64` | `0.903` | `1.196` | `0.858` | `1.066` | `30` (Distance LOD) | `0` |
| `96` | `1.072` | `1.493` | `1.084` | `1.439` | `32` (Budget Capped) | `0` |

## 3. Asset Provenance & Licensing

- **100% Self-Authored Procedural Assets:** Every character rig, 18-bone `Skeleton3D`, skinned `ArrayMesh`, 8 BlendShape targets, 6 animation clips, mocap retargeting fixture, and deliberately invalid `.tscn`/`.json` test fixture in `character_animation/` was authored from scratch in deterministic GDScript/text for `NightKnight1104/Elysium-Godot-Toolkit`.
- **Zero Third-Party Binary Assets:** No external `.glb`, `.fbx`, `.blend`, Mixamo clip binaries, or third-party meshes are bundled. All files are licensed under **MIT**.

## 4. Known Engine & Toolkit Limitations

1. **Static vs. Binary Resources:** Pure-Python static `inspect`/`validate` parses plain-text `.tscn`, `.tres`, and `.gltf` JSON files. Binary `.scn`, `.res`, `.glb` mesh buffers, and compressed `Animation` keyframe pages require `--live-godot --allow-project-execution` to inspect vertex weight arrays and individual keyframe values.
2. **Godot `Skeleton3D` Bone Naming Constraint:** Godot 4 `Skeleton3D.add_bone()` forbids `:` and `/` in runtime bone names (importers sanitize `mixamorig:Hips` to `mixamorig_Hips`). `ElysiumSkeletonValidator` normalizes both conventions automatically.
3. **Retargeting Scope:** `ElysiumRetargetingAssistant` handles FK rotation tracks and root/hip translation scaling on humanoid/mapped rigs; IK goals, physics bones (`PhysicalBoneSimulator3D`), and non-humanoid creature topologies are not auto-retargeted.

## 5. Troubleshooting

- **Exit Code `2` (`execution_not_authorized`):** Add `--allow-project-execution` when invoking `benchmark` or `--live-godot` on a trusted project.
- **Exit Code `3` (`renderer_mismatch`):** Requested `--rendering-method forward_plus` fell back to another driver (for example, missing Vulkan ICD); install Mesa Lavapipe or use `--rendering-method gl_compatibility`.
- **Exit Code `124` (`process_timeout`):** Increase `--timeout <seconds>` for large multi-character benchmarks.
