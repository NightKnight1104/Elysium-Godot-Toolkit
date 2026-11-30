# Visual Regression Toolkit — Architecture, Synergy, and Dependencies

## 1. Architectural Overview and Isolation Strategy

To guarantee zero merge conflicts with concurrent open Pull Requests against `main` (`87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`) — specifically Draft PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) (`codex/toolkit-diagnostic-validation`), Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) (`antigravity/toolkit-performance-monitor`), and Draft PR [#5](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/5) (`codex/toolkit-upstream-history`) — the Visual Regression Toolkit is organized into self-contained module directories:

```text
Elysium-Godot-Toolkit/
├── .github/workflows/
│   └── visual-regression-ci.yml      # Dedicated GitHub Actions pipeline (minimal permissions)
├── tools/
│   ├── setup_environment.sh          # Byte-identical environment installer shared with PR #4
│   └── run_visual_regression.py      # Standalone CLI entrypoint
├── visual_regression/
│   ├── __init__.py                   # Public Python package API
│   ├── README.md                     # Module quickstart
│   ├── python/
│   │   ├── metrics.py                # Objective RGB/RGBA math, SSIM, ROIs, PNG masks & tolerances
│   │   ├── diff_visuals.py           # Unnormalized diffs, fixed 0..255 heatmaps, overlays & 4x zooms
│   │   ├── baseline.py               # SHA-256 verified baselines, metadata & compatibility rules
│   │   ├── runner.py                 # Isolated Godot 4 capture & GDScript test runner
│   │   ├── report.py                 # Sanitized JSON, console, and offline escaped HTML reports
│   │   └── cli.py                    # User-facing CLI subcommands and exit-code router
│   ├── godot/                        # Standalone Godot 4.6.3 / 4.7.2 demo & capture project
│   │   ├── project.godot
│   │   ├── addons/elysium_visual_regression/
│   │   │   ├── plugin.cfg
│   │   │   ├── plugin.gd
│   │   │   ├── vr_capture_rig.gd     # ElysiumVrCaptureRig (isolated SubViewport capture Node)
│   │   │   ├── vr_capture_runner.gd  # Automated CLI batch runner script
│   │   │   └── vr_capture_runner.tscn
│   │   ├── scenes/
│   │   │   ├── material_lighting_showcase.{tscn,gd}
│   │   │   └── shader_transparency_lab.{tscn,gd}
│   │   └── tests/
│   │       └── test_vr_capture.gd    # Headless-logic vs rendered-viewport GDScript suite
│   └── examples/
│       ├── capture_suite_default.json
│       └── comparison_rules_example.json
├── tests/visual_regression/
│   ├── test_metrics_and_masks.py
│   ├── test_baselines_and_reports.py
│   └── test_godot_integration.py
└── docs/visual_regression/
    ├── README.md
    ├── ARCHITECTURE.md
    ├── METRICS_AND_BASELINES.md
    ├── CLI_REFERENCE.md
    ├── TESTING_AND_LIMITATIONS.md
    ├── DEVELOPMENT_LOG.md
    └── HANDOVER.md
```

---

## 2. Core Component Responsibilities

### 2.1 Godot 4 Capture Layer (`addons/elysium_visual_regression`)

- **`ElysiumVrCaptureRig` (`vr_capture_rig.gd`):**
  - Renders each requested shot inside an isolated `SubViewport` (`own_world_3d = true`, `render_target_clear_mode = CLEAR_MODE_ALWAYS`, `render_target_update_mode = UPDATE_ALWAYS`, `use_taa = false`) so output pixel dimensions are exact and completely independent of window-manager decorations or virtual display borders.
  - Disables temporal anti-aliasing (`use_taa = false`) and enforces `--fixed-fps 60` in the CLI runner so frame deltas, shader `TIME` uniforms, and seeded `RandomNumberGenerator` sequences remain deterministic across independent OS processes.
  - Invokes `apply_visual_regression_context(ctx)` on the target scene root **before** adding the scene to the `SceneTree`, avoiding duplicate `_ready()` scene rebuilds and allowing scenes to configure deterministic seeds, graphics profiles (`low`, `medium`, `high`), or controlled test perturbations.
  - Supports both scene-authored `Camera3D` nodes (selected by name) and declarative `camera_spec` overrides (`perspective` or `orthogonal`), waiting `warmup_frames + capture_frame` `RenderingServer.frame_post_draw` signals before reading back the viewport texture and writing lossless `.png` + `.capture.json` files.
  - Strictly validates the active renderer (`validate_active_renderer`): rejects `--headless` / dummy backends for visual captures and aborts immediately if `--rendering-method forward_plus` silently falls back to `opengl3` / `gl_compatibility`.

### 2.2 Python Comparison, Baseline & Reporting Layer (`visual_regression/python/`)

- **`metrics.py`:** Pure `Pillow` + `NumPy` evaluator operating in 8-bit `sRGB_uint8` (`C = 3`) or straight unpremultiplied `sRGBA_uint8` (`C = 4`), with bounded image-dimension checks (`MAX_IMAGE_PIXELS = 64,000,000`), rectangular `include_rois` / `exclude_rois`, PNG binary masks, regional pixel-tolerance overrides, and separable `O(K * H * W)` 11x11 Gaussian SSIM.
- **`diff_visuals.py`:** Generates lossless `reference.png`, `candidate.png`, unnormalized `pixel_diff.png`, fixed-scale `[0..255]` `heatmap.png` (with embedded `0..255` color legend bar and hatched slate masking), `highlight_overlay.png`, `side_by_side.png`, and nearest-neighbor `4x` `hotspot_zoom.png`.
- **`baseline.py`:** Enforces cryptographic SHA-256 verification on baseline PNGs, validates environment/renderer compatibility before image comparison, and prohibits automatic baseline creation or overwrite unless `baseline-create` (with `--update-existing` when replacing) is invoked explicitly.
- **`report.py`:** Produces machine-readable `report.json`, concise terminal summaries, and a self-contained offline `report.html` with strict `html.escape(..., quote=True)` sanitization and relative-only asset paths.

---

## 3. Future Synergy with `ElysiumPerfMonitor` (Post-Merge Design)

In accordance with project rules, `antigravity/toolkit-visual-regression` has **zero code dependency** on the unmerged Performance Monitor branch (Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4)). However, both modules were designed with compatible JSON metadata and non-intrusive `Node` lifecycles so they can be combined seamlessly once both land on `main`:

1. **Shared Scene & Environment Metadata:** Both `ElysiumPerfMonitor.get_snapshot()["environment"]` and `ElysiumVrCaptureRig.collect_environment_info()` record identical Godot version, `rendering_method`, `rendering_driver`, `video_adapter_name`, and `is_software_renderer` fields.
2. **Combined Quality + Frame-Time Gate:** After warmup frames complete inside a benchmark scene, a unified harness can record an `ElysiumPerfMonitor` rolling window over `N` unthrottled frames **and** capture a deterministic `ElysiumVrCaptureRig` screenshot from the same camera/profile, verifying simultaneously that a shader or LOD optimization neither degraded visual quality beyond `ComparisonThresholds` nor regressed `P95`/`P99` frame intervals.

---

## 4. Dependency and License Audit

All code and procedural demo scenes in `visual_regression/` are original MIT-licensed toolkit code. No external 3D models, textures, fonts, or paid services are used.

| Dependency | Version (Verified) | License | Role & Rationale |
| :--- | :--- | :--- | :--- |
| **Godot Engine** (`4.6.3-stable`, `4.7.2-stable`) | Official Linux `x86_64` | MIT | Target game engine & `SubViewport` renderer |
| **Python Standard Library** | Python `3.10+` (`3.12.16` in CI) | PSF-2.0 | CLI, JSON, SHA-256, HTML escaping, subprocess isolation |
| **Pillow (`PIL`)** | `13.0.0` | MIT-CMU | Safe PNG decoding/encoding, decompression-bomb guard, nearest-neighbor zoom & drawing |
| **NumPy** | `2.5.5` | BSD-3-Clause | Vectorized `MAE`/`RMSE`/`PSNR`, separable 1D sliding-window Gaussian `SSIM`, LUT color mapping |

*Why `scikit-image` / `scipy` were intentionally omitted:* Canonical Wang et al. (2004) `11x11` ($\sigma = 1.5$) Gaussian SSIM is mathematically separable into two 1D 11-tap passes (`_separable_valid_convolve2d` in `metrics.py`). Implementing it directly in `NumPy` avoids ~80+ MiB of transitive `scipy`/`scikit-image` wheel downloads in CI while preserving exact analytical SSIM behavior.
