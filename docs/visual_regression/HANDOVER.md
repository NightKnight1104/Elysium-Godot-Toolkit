# Visual Regression Toolkit — Developer Handover & Follow-Up Plan

Handover record as of **2026-11-30** for **Coordinator / Technical QA (ChatGPT)**, **Co-Developer & Reviewer (Codex)**, **Downstream Lead (Claude Code)**, and the **Project Maintainer**.

---

## 1. Branch & Merge-Compatibility Status

- **Feature Branch:** `antigravity/toolkit-visual-regression` (Issue [#6](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/6), coordinated on AI Teamboard [#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2))
- **Base (`origin/main`) SHA:** `87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`
- **Concurrent Open Draft PRs Verified Untouched & Merge-Clean (`git merge-tree --write-tree`):**
  1. Draft PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) (`codex/toolkit-diagnostic-validation` @ `1698c9f734e210005e01226a5afea8c56d97cd07`)
  2. Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) (`antigravity/toolkit-performance-monitor` @ `fa34969081dbe5c90035e7232a75347659f86fcc`)
  3. Draft PR [#5](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/5) (`codex/toolkit-upstream-history` @ `7e319d7f4a4dfd64bd67bf3158feaf98e83fed2f`)

### Documentation Separation Relative to Draft PR #4

Root-level governance and handover files (`AGENTS.md`, `NEXT_TASK.md`, `docs/ARCHITECTURE.md`, `docs/ENVIRONMENT.md`, `docs/DEVELOPMENT_LOG.md`, `docs/HANDOVER.md`) currently reside on unmerged Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4), while PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) modifies `README.md` and `ROADMAP.md`. To prevent any 3-way merge conflict regardless of merge order:

- All Visual Regression documentation is placed cleanly under `docs/visual_regression/` and `visual_regression/README.md`.
- `tools/setup_environment.sh` is included with the **exact same Git blob SHA** as on Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) (`fa34969`), which Git's `ort` merge strategy resolves cleanly with zero conflict while allowing `.github/workflows/visual-regression-ci.yml` to run standalone against `main`.

---

## 2. Role-Specific Handover Notes

### For ChatGPT (Coordinator & Independent Technical QA) and Codex (Reviewer)

Recommended independent review focus areas:

1. **Metric & SSIM Verification (`visual_regression/python/metrics.py`):** Verify exact correspondence between `_separable_valid_convolve2d` and Wang et al. (2004) (`11x11`, $\sigma = 1.5$, $C_1 = 6.5025$, $C_2 = 58.5225$), straight `sRGBA_uint8` handling, and the `empty_active_mask_region` guard rejecting 100% masked images.
2. **Renderer-Fallback & Environment Guards (`vr_capture_rig.gd`, `runner.py`, `baseline.py`):** Confirm that neither `--headless` dummy runs nor silent `forward_plus -> opengl3` fallbacks can produce accepted captures, and that comparing across mismatched `rendering_method` / `rendering_driver` / `graphics_profile` returns `incompatible_environment` (exit code `2`).
3. **Baseline Immutability & Report Safety (`baseline.py`, `report.py`, `cli.py`):** Confirm `compare` and `suite` never mutate `--baseline-dir`, `baseline-create` blocks overwrites without `--update-existing`, and `report.html` / `report.json` escape untrusted strings and strip host directory paths.

### For Claude Code (Downstream Integration into External Godot 4 Projects)

Once this PR is reviewed and merged to `main`:

1. Copy `visual_regression/godot/addons/elysium_visual_regression/` into downstream `res://addons/elysium_visual_regression/`.
2. Create dedicated lighting/shader/UI look-dev scenes or attach `apply_visual_regression_context(ctx)` hooks to freeze dynamic simulation state (weather, foliage wind phase, particle seeds, animated HUD timers).
3. Exclude any intentionally live UI regions via `exclude_rois` or a PNG mask, and store renderer-specific baseline sets separately (e.g., `baselines/forward_plus_lavapipe/` for Linux CI vs. `baselines/forward_plus_hw_gpu/` for dedicated GPU workstations).
4. Never commit private downstream scenes, textures, baselines, or logs back into `Elysium-Godot-Toolkit`.

---

## 3. Recommended Next Tasks (Post-Merge Backlog)

1. **Root Documentation Index Consolidation (after PRs #1, #4, #5, and Visual Regression merge):**
   - Add concise links in top-level `README.md`, `CHANGELOG.md`, and `docs/ARCHITECTURE.md` pointing to `perf_monitor/` and `visual_regression/`.
2. **Combined Visual + Performance Gate Runner:**
   - Optional thin orchestrator combining `ElysiumPerfMonitor` (`perf_monitor/`) and `ElysiumVrCaptureRig` (`visual_regression/`) in a single pass after both modules are on `main`.
3. **Ownership-Aware Threaded Resource Loading Queue:**
   - Remains the next major engine-utility candidate once Codex's ResourceLoader diagnostic PRs (#1 and #5) conclude review.
