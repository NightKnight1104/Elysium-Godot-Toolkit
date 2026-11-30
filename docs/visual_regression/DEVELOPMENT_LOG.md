# Development Log — Package 02: Visual Regression Toolkit

Chronological engineering log for `antigravity/toolkit-visual-regression` (Issue [#6](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/6)).

> **Relationship to Earlier Logs:** Package 01 engineering records (`docs/DEVELOPMENT_LOG.md`) currently reside on unmerged Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) (`antigravity/toolkit-performance-monitor` @ `fa34969081dbe5c90035e7232a75347659f86fcc`). To avoid any 3-way merge conflict on `main` (`87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`), Package 02 logs are recorded here in `docs/visual_regression/DEVELOPMENT_LOG.md` while keeping PR #4 completely untouched.

---

## 2026-11-30 — Visual Regression Toolkit Implementation & Multi-Engine Verification (Antigravity)

### 1. Pre-Flight & Coordination

- **Verified `origin/main` HEAD:** `87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`
- **Verified Open Pull Requests:**
  - Draft PR [#1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) (`codex/toolkit-diagnostic-validation` @ `1698c9f734e210005e01226a5afea8c56d97cd07`)
  - Draft PR [#4](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/4) (`antigravity/toolkit-performance-monitor` @ `fa34969081dbe5c90035e7232a75347659f86fcc`, CI runs `46309156587` & `46309156589` green)
  - Draft PR [#5](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/5) (`codex/toolkit-upstream-history` @ `7e319d7f4a4dfd64bd67bf3158feaf98e83fed2f`, CI run `46307355825` green)
- **Reservation:** Opened Issue [#6](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/6) and posted reservation on AI Teamboard [#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2#issuecomment-7276168757) before creating `antigravity/toolkit-visual-regression` from `origin/main`.
- **Environment Verification:** Checked out `tools/setup_environment.sh` (identical blob SHA to PR #4) and ran `bash tools/setup_environment.sh --check-only` — all tools (`godot-4.6.3`, `godot-4.7.2`, `elysium-python`, `Pillow 13.0.0`, `NumPy 2.5.5`, `pytest 9.2.0`, `ruff 0.17.6`, `mypy 2.4.1`, `gdtoolkit 4.5.0`, `xvfb-run`, Mesa `llvmpipe`, Mesa `Lavapipe`, `shellcheck`, `actionlint`, `yamllint`, `markdownlint-cli2`) verified functional with zero re-downloads.

### 2. Key Technical Decisions

1. **Zero Extra Dependencies (`Pillow` + `NumPy` Separable SSIM):**
   - Evaluated `scikit-image` vs. pure `NumPy`: `scikit-image` adds `scipy` and ~80+ MiB of transitive wheels and would require mutating `tools/setup_environment.sh` (creating a merge conflict with PR #4). Implemented canonical Wang et al. (2004) `11x11` ($\sigma = 1.5$) Gaussian SSIM via two 1D separable `sliding_window_view` passes in `visual_regression/python/metrics.py`, verified against closed-form analytical solutions.
2. **Deterministic `SubViewport` Capture (`ElysiumVrCaptureRig`):**
   - Renders each shot inside an isolated `SubViewport` (`own_world_3d = true`, `use_taa = false`) with `--fixed-fps 60`, deterministic RNG seeding, configurable graphics profiles (`low`, `medium`, `high`), and `RenderingServer.frame_post_draw` warmup frames so viewport pixel dimensions and temporal states are 100% deterministic across independent OS processes.
3. **Fixed-Scale Non-Distorting Visual Diffs:**
   - Used unnormalized `0..255` absolute differences for `pixel_diff.png`, a fixed `0..255` 256-entry perceptual LUT with an embedded scale bar for `heatmap.png`, crimson cluster highlights for `highlight_overlay.png`, and `4x` nearest-neighbor (`PIXELATED`) crops for `hotspot_zoom.png`.

### 3. Issues Found & Fixed During Development

1. **Module Name Collision under `mypy --strict`:**
   - *Symptom:* Naming the CLI wrapper `tools/visual_regression.py` and adding `tests/visual_regression/__init__.py` collided with top-level package `visual_regression/` under `mypy --strict`.
   - *Fix:* Renamed the CLI wrapper to `tools/run_visual_regression.py` (matching `tools/run_probe.py`) and removed `tests/visual_regression/__init__.py`. `mypy --strict` passed with 0 issues across all 12 Python files.
2. **GDScript Linter Structural Limits (`gdlint`):**
   - *Symptom:* Initial `gdlint` pass flagged `max-returns` (> 6) in `capture_shot` and `_execute_batch`, plus `function-arguments-number` (> 10) in `_write_shot_outputs`.
   - *Fix:* Extracted `_prepare_shot_spec()` and `_load_shots_or_error()` and grouped write context into a `Dictionary`. Subsequent `gdformat --check` and `gdlint` runs passed with 0 warnings.
3. **Duplicate Scene Build & Sky Radiance Cost on CPU `Lavapipe`:**
   - *Observation:* Calling `apply_visual_regression_context()` after `add_child()` caused scenes to construct geometry/sky shaders twice per shot, and default `256` sky radiance convolution added ~20 s per cold `forward_plus` process on 2 vCPUs.
   - *Fix:* Invoked `apply_visual_regression_context()` before `sub_vp.add_child(scene_inst)` and set `sky.radiance_size = Sky.RADIANCE_SIZE_64` in `material_lighting_showcase.gd`, preserving indirect sky lighting and reflections while cutting `forward_plus` capture startup cost significantly.
4. **HTML XSS Test Coverage Refinement:**
   - *Observation:* In `test_baselines_and_reports.py`, placing an XSS payload only in `baseline` metadata did not exercise `env_summary["graphics_profile"]` when `candidate` metadata overrode it with `"medium"`.
   - *Fix:* Placed XSS payloads in both `--title` and candidate `graphics_profile`, confirming both `&lt;img src=x onerror=alert(1)&gt;` and `&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;` are escaped in `report.html` and zero host `/tmp/...` paths appear in `report.json` or `report.html`.

### 4. Executed Verification Matrix & Concrete Results

- `bash tools/setup_environment.sh --check-only`: exit `0`.
- `shellcheck tools/setup_environment.sh`, `actionlint`, `yamllint`, `markdownlint-cli2` (8 markdown files), `gdformat --check` & `gdlint` (6 `.gd` files), `ruff check`, `ruff format --check`, `mypy --strict` (12 Python files): all exited `0` with `0` warnings/errors.
- `PYTHONPATH=. elysium-python -m pytest -v`: **`28 passed, 10 subtests passed`** (`536.45 s` on 2-vCPU cloud VM):
  - `tests/test_run_probe.py`: 11/11 passed.
  - `tests/visual_regression/test_metrics_and_masks.py`: 10/10 passed (analytical closed-form `MAE`/`RMSE`/`PSNR`/`SSIM`, tolerances, dimension mismatch, `sRGBA` alpha, ROIs, PNG masks, 100% mask rejection, unnormalized diff artifacts).
  - `tests/visual_regression/test_baselines_and_reports.py`: 4/4 + 3 subtests passed (SHA-256 baseline tamper detection, overwrite guard, cross-renderer incompatibility guard, XSS HTML escaping, host-path stripping, CLI exit codes `0`/`1`/`2`).
  - `tests/visual_regression/test_godot_integration.py`: 3/3 + 7 subtests passed (`headless_logic` vs `rendered_viewport` on `4.6.3` & `4.7.2`, dual-process `--require-exact` repeatability across all 4 `{4.6.3, 4.7.2} x {gl_compatibility, forward_plus}` configs, `minor_subthreshold` tolerance behavior, `shader_regression` / `lighting_regression` / `transparency_regression` detection, and cross-renderer rejection).
- CLI end-to-end report generation check (`capture` -> `baseline-create` -> `baseline-validate` -> `suite`):
  - Controlled `shader_regression` on `showcase_overview` (`480x270`) exited with code `1` (`MAE = 4.0471`, `RMSE = 26.7196`, `PSNR = 19.59 dB`, `SSIM = 0.971247`, `changed_pixel_ratio = 2.968%`, peak `(70, 100)` with `max_channel_diff = 234`).
