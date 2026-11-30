# Visual Regression CLI Reference

Entrypoint: `elysium-python tools/run_visual_regression.py <subcommand> [options]`

## 1. Exit Codes

| Exit Code | Meaning | Trigger Conditions |
| :---: | :--- | :--- |
| **`0`** | **Passed** | All captures succeeded, baselines validated cleanly, or all visual comparisons met configured thresholds on compatible environments. |
| **`1`** | **Visual Regression** | One or more valid, environment-compatible image comparisons exceeded configured thresholds (`require_exact_match`, `max_changed_pixel_ratio`, `max_mae`, `max_rmse`, `min_psnr_db`, `min_ssim`, or regional thresholds), with zero technical errors. |
| **`2`** | **Technical / Governance Error** | Invalid CLI options, non-empty output directory without `--overwrite-output`, missing/corrupted image or baseline SHA-256 mismatch, dimension mismatch, 100% masked image, incompatible renderer/environment metadata, or Godot capture/renderer-fallback failure. |

---

## 2. Subcommands

### 2.1 `capture` — Deterministic Godot 4 Screenshot Capture

Captures either a full JSON manifest (`--manifest`) or a single scene/camera (`--scene`) inside an isolated temporary project copy.

```bash
# Multi-scene, multi-camera batch capture
elysium-python tools/run_visual_regression.py capture \
  --godot godot-4.7.2 \
  --manifest visual_regression/examples/capture_suite_default.json \
  --renderer forward_plus \
  --xvfb \
  --output evidence/captures_fp

# Single-scene capture with controlled perturbation variant
elysium-python tools/run_visual_regression.py capture \
  --godot godot-4.6.3 \
  --scene res://scenes/material_lighting_showcase.tscn \
  --camera overview \
  --shot-id showcase_overview \
  --width 640 --height 360 \
  --profile high \
  --seed 1337 \
  --warmup-frames 8 \
  --variant shader_regression \
  --renderer gl_compatibility \
  --xvfb \
  --output evidence/capture_single
```

Key options:

- `--godot <bin>` *(required)*: Godot 4 executable (`godot-4.6.3`, `godot-4.7.2`, or path).
- `--project <dir>`: Target Godot 4 project directory (default: `visual_regression/godot`).
- `--renderer {gl_compatibility,forward_plus,mobile}`: Requested renderer; verified against active engine backend/driver (silent fallbacks abort with exit code `2`).
- `--xvfb`: Wrap Godot inside `xvfb-run -a -s "-screen 0 1920x1080x24"`.
- `--overwrite-output`: Allow writing into an existing non-empty `--output` directory.

---

### 2.2 `baseline-create` — Explicit Baseline Registration

Creates `<id>.png` and `<id>.meta.json` entries from a completed `--capture-dir`. Refuses to overwrite existing baselines unless `--update-existing` is explicitly passed.

```bash
elysium-python tools/run_visual_regression.py baseline-create \
  --baseline-dir evidence/baselines_fp \
  --capture-dir evidence/captures_fp \
  --commit-sha "$(git rev-parse HEAD)"
```

---

### 2.3 `baseline-validate` — Baseline Integrity Audit

Verifies metadata schema, PNG readability, resolution agreement, and SHA-256 checksums across all baselines in `--baseline-dir`.

```bash
elysium-python tools/run_visual_regression.py baseline-validate \
  --baseline-dir evidence/baselines_fp \
  --json-output evidence/baseline_audit.json
```

---

### 2.4 `compare` — Single-Pair or Single-Baseline Comparison

Compares `--candidate` against either `--reference <png>` or `--baseline-dir <dir> --baseline-id <id>`, producing `report.json`, `report.html`, and visual diff PNGs under `--output`.

With `--baseline-dir`, `--candidate-meta <shot>.capture.json` is mandatory: renderer method/driver, software-renderer class, headless state, scene, camera name and configuration, graphics profile and applied settings, seed, warmup and capture frame must match the baseline. Missing or malformed fields fail closed as `incompatible_environment` (exit 2) unless `--allow-environment-mismatch` is passed explicitly.

```bash
elysium-python tools/run_visual_regression.py compare \
  --reference evidence/baselines_fp/showcase_overview.png \
  --candidate evidence/capture_single/showcase_overview.png \
  --pixel-tolerance 2 \
  --max-changed-ratio 0.005 \
  --min-ssim 0.995 \
  --exclude-roi hud_clock:0,0,48,24 \
  --output evidence/single_diff_report
```

---

### 2.5 `suite` — Batch Visual Regression Evaluation & Reporting

Evaluates all shots in `--capture-dir` (or runs live Godot capture first when `--godot` and `--manifest` are supplied) against `--baseline-dir`, generating `report.json`, `report.html`, and `diffs/<shot_id>/*.png`.

`image_file`/`meta_file` entries in `capture_summary.json` must be plain file names inside `--capture-dir` (no separators, `..`, absolute paths or symlinks); duplicate shot ids are reported as `execution_error`. Baselines in `--baseline-dir` without a captured candidate are listed under `metadata.baselines_not_captured`; `--require-all-baselines` turns them into failing `missing_candidate` entries (exit 2). `baseline-create` validates every shot (unique ids, contained paths, complete renderer/camera/seed/profile metadata) before writing anything and writes PNG/metadata atomically, never through symlinks. `capture` rejects manifests with unsafe or duplicate ids, unknown graphics profiles or out-of-range sizes/frames before starting Godot, and checks that the summary lists exactly the manifest shots.

```bash
elysium-python tools/run_visual_regression.py suite \
  --baseline-dir evidence/baselines_fp \
  --capture-dir evidence/captures_fp \
  --rules-json visual_regression/examples/comparison_rules_example.json \
  --diff-mode always \
  --title "Godot 4.7.2 Forward+ Regression Gate" \
  --output evidence/suite_report
```

Shared comparison & masking flags (`compare` and `suite`):

- `--require-exact`: Require `max_channel_diff == 0`.
- `--pixel-tolerance <0..255>`, `--max-changed-ratio <0..1>`, `--max-mae <float>`, `--max-rmse <float>`, `--min-psnr <float>`, `--min-ssim <-1..1>`.
- `--no-ssim`: Skip SSIM calculation.
- `--force-rgba`: Evaluate 4-channel RGBA even when both images are opaque RGB.
- `--include-roi <[name:]x,y,w,h>` / `--exclude-roi <[name:]x,y,w,h>` *(repeatable)*.
- `--mask <path.png>`: Binary mask PNG (`luminance > 127` & `alpha > 127` = evaluated).
- `--rules-json <path.json>`: Load thresholds, ROIs, and `region_tolerances` from JSON.
- `--diff-mode {always,on-failure,never}`: Control diff image generation (default: `always`).
- `--strict-engine-version`: Require exact `engine_version` match in addition to renderer/driver/profile.
- `--allow-environment-mismatch`: Intentionally permit comparing across different renderers/drivers for diagnostic experiments.
