# Visual Regression Toolkit — User and Integration Guide

This directory documents **Development Package 02: Visual Regression Toolkit** (`antigravity/toolkit-visual-regression`) for `NightKnight1104/Elysium-Godot-Toolkit`.

## Documentation Index

1. [**User & Integration Guide (`README.md`)**](./README.md) — Installation, integrating `addons/elysium_visual_regression` into external Godot 4 projects, and end-to-end workflow.
2. [**Architecture & Dependencies (`ARCHITECTURE.md`)**](./ARCHITECTURE.md) — Component boundaries, data schemas, future synergy with `ElysiumPerfMonitor`, and MIT dependency/provenance audit.
3. [**Metrics, Masking & Baselines (`METRICS_AND_BASELINES.md`)**](./METRICS_AND_BASELINES.md) — Exact mathematical definitions (`MAE`, `RMSE`, `PSNR`, `SSIM`), color-space/alpha handling, ROIs, PNG masks, and baseline safety rules.
4. [**CLI Reference & Exit Codes (`CLI_REFERENCE.md`)**](./CLI_REFERENCE.md) — Complete subcommand options (`capture`, `compare`, `suite`, `baseline-create`, `baseline-validate`), JSON/HTML report formats, and exit codes (`0`, `1`, `2`).
5. [**Testing & Known Limitations (`TESTING_AND_LIMITATIONS.md`)**](./TESTING_AND_LIMITATIONS.md) — Executed `2 x 2` (`Godot 4.6.3` / `4.7.2` x `gl_compatibility` / `forward_plus`) verification matrix, dual-process repeatability evidence, and software-rendering boundaries.
6. [**Development Log (`DEVELOPMENT_LOG.md`)**](./DEVELOPMENT_LOG.md) — Chronological engineering log and relationship to unmerged branches.
7. [**Team Handover & Next Steps (`HANDOVER.md`)**](./HANDOVER.md) — Handover notes for ChatGPT, Codex, and Claude Code, plus prioritized follow-ups.

---

## 1. Prerequisites and Installation

On Ubuntu 24.04 LTS (or compatible Linux CI/dev environments), run the idempotent setup script:

```bash
bash tools/setup_environment.sh
```

This verifies or installs official `godot-4.6.3` and `godot-4.7.2` binaries (SHA-512 checked), an isolated Python 3 virtual environment (`elysium-python` with `Pillow`, `NumPy`, `pytest`, `ruff`, `mypy`, `gdtoolkit`, `yamllint`), `xvfb-run`, Mesa `llvmpipe` (OpenGL Compatibility), and Mesa `Lavapipe` (Vulkan Forward+). No additional third-party Python packages (`scikit-image` / `scipy`) or paid services are required.

---

## 2. Integrating into an External Godot 4 Project

1. **Copy the Godot addon:** Copy `visual_regression/godot/addons/elysium_visual_regression/` into your target project's `res://addons/elysium_visual_regression/` directory.
2. **(Optional) Implement the deterministic scene hook:** Any target scene root can optionally implement `apply_visual_regression_context(ctx: Dictionary)` to seed procedural elements, disable non-deterministic background particle effects, or freeze gameplay state:

   ```gdscript
   func apply_visual_regression_context(ctx: Dictionary) -> void:
       var rng := RandomNumberGenerator.new()
       rng.seed = int(ctx.get("seed", 1337))
       # Configure deterministic lighting, weather, or animation frame here.
   ```

3. **Author a capture manifest JSON:** List scenes, cameras (either existing `Camera3D` node names in the scene or declarative `camera_spec` dictionaries), resolutions, graphics profiles (`low`, `medium`, `high`), warmup frames, and acceptance thresholds:

   ```json
   {
     "schema_version": 1,
     "shots": [
       {
         "id": "cathedral_nave_keylight",
         "scene_path": "res://scenes/cathedral_nave.tscn",
         "camera_name": "MainCam",
         "width": 1280,
         "height": 720,
         "graphics_profile": "high",
         "seed": 42,
         "warmup_frames": 12,
         "capture_frame": 0,
         "thresholds": {
           "pixel_tolerance": 3,
           "max_changed_pixel_ratio": 0.005,
           "max_mae": 0.75,
           "min_ssim": 0.995
         }
       }
     ]
   }
   ```

4. **Point the CLI at your project via `--project`:**

   ```bash
   elysium-python tools/run_visual_regression.py capture \
     --godot godot-4.7.2 \
     --project /path/to/your_godot_project \
     --manifest /path/to/capture_manifest.json \
     --renderer forward_plus \
     --xvfb \
     --output ./vr_captures
   ```

   `run_godot_capture` automatically copies the project (excluding `.godot/`) into an isolated temporary workspace with isolated `XDG_*` directories so your working tree and `.godot/` cache are never mutated.
