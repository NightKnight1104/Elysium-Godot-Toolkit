# Testing Matrix, Repeatability Proof, and Known Limitations

## 1. Automated Verification Architecture

The Visual Regression Toolkit separates pure logic tests from live rendered viewport executions:

1. **Pure Mathematical & Governance Unit Tests (`tests/visual_regression/test_metrics_and_masks.py`, `test_baselines_and_reports.py`):**
   - Analytical closed-form verification of `MAE`, `RMSE`, `PSNR`, and `SSIM` (`Wang et al., 2004`) on identical images (`MAE = 0`, `PSNR = inf`, `SSIM = 1.0`), single-pixel perturbations, and maximally opposing images (`0` vs `255`, `MAE = 255.0`, `PSNR = 0.0 dB`, `SSIM = C1 / (255^2 + C1) = 0.00009999`).
   - Exact boundary checks on `pixel_tolerance`, `max_changed_pixel_ratio`, `require_exact_match`, `sRGBA_uint8` straight alpha differences (`alpha_mae`), dimension mismatch rejection (`dimension_mismatch`), corrupted/missing files, rectangular `include_rois` / `exclude_rois`, PNG binary masks, regional tolerances, and **100% masked rejection** (`empty_active_mask_region`).
   - Baseline SHA-256 tamper detection, overwrite prohibition without `--update-existing`, renderer/environment incompatibility blocking (`incompatible_environment`), HTML XSS escaping (`html.escape`), host-path sanitization, and CLI exit codes (`0`, `1`, `2`).

2. **GDScript Headless-Logic vs. Rendered-Viewport Suite (`visual_regression/godot/tests/test_vr_capture.gd`):**
   - `headless_logic` (`--headless --expect-renderer=dummy`): Verifies dummy-backend detection, graphics profile mapping, and confirms `capture_shot()` **refuses** to emit fake screenshots under `--headless`.
   - `rendered_viewport` (`xvfb-run` + `gl_compatibility` and `forward_plus`): Verifies active renderer/driver match, `SubViewport` multi-camera and override-camera capture, transparent RGBA capture, and zero orphan nodes / zero `ObjectDB` leaks at exit.

3. **Live `2 x 2` Multi-Version Godot Integration & Dual-Process Repeatability (`tests/visual_regression/test_godot_integration.py`):**

   | Engine Build | Requested Renderer | Verified Driver / Adapter | Independent Processes | Multi-Scene / Multi-Camera Repeatability (`--require-exact`) |
   | :--- | :--- | :--- | :---: | :--- |
   | `godot-4.6.3` (`4.6.3.stable.official.7d41c59c4`) | `gl_compatibility` | `opengl3` / Mesa `llvmpipe` | `2` fresh OS processes (`proc1`, `proc2`) | **Passed** (`MAE = 0.0`, `PSNR = inf`, `SSIM = 1.0`) |
   | `godot-4.6.3` (`4.6.3.stable.official.7d41c59c4`) | `forward_plus` | `vulkan` / Mesa `Lavapipe` | `2` fresh OS processes (`proc1`, `proc2`) | **Passed** (`MAE = 0.0`, `PSNR = inf`, `SSIM = 1.0`) |
   | `godot-4.7.2` (`4.7.2.stable.official.ed1daf0bf`) | `gl_compatibility` | `opengl3` / Mesa `llvmpipe` | `2` fresh OS processes (`proc1`, `proc2`) | **Passed** (`MAE = 0.0`, `PSNR = inf`, `SSIM = 1.0`) |
   | `godot-4.7.2` (`4.7.2.stable.official.ed1daf0bf`) | `forward_plus` | `vulkan` / Mesa `Lavapipe` | `2` fresh OS processes (`proc1`, `proc2`) | **Passed** (`MAE = 0.0`, `PSNR = inf`, `SSIM = 1.0`) |

   In addition, `test_controlled_visual_perturbations_and_cross_renderer_guard` verifies on live Godot captures that:
   - Identical scenes pass (`exit_code = 0`).
   - Minor fill-light shifts (`minor_subthreshold`) fail `--require-exact` (`exit_code = 1`) and pass documented tolerance profiles (`exit_code = 0`).
   - Shader (`shader_regression`), lighting/shadow (`lighting_regression`), and alpha-transparency (`transparency_regression`) regressions are caught reliably (`exit_code = 1`) with generated heatmaps and `4x` hotspot zooms.
   - Comparing a `forward_plus` capture against a `gl_compatibility` baseline is blocked (`exit_code = 2`, `status = "incompatible_environment"`).

---

## 2. Known Technical Limitations and Boundaries

1. **Software Rasterization vs. Physical GPU Hardware:**
   - Cloud VM and GitHub Actions CI runs execute OpenGL (`gl_compatibility`) on Mesa `llvmpipe` and Vulkan (`forward_plus`) on Mesa `Lavapipe` inside `Xvfb`.
   - Software rasterization proves pipeline correctness, shader compilation, deterministic capture repeatability on the same software driver, and regression detection, **not** physical GPU driver behavior or hardware frame-rate performance.
2. **Cross-GPU and Cross-Driver Floating-Point Variance:**
   - Different GPU vendors (NVIDIA, AMD, Intel, Apple, Mesa `llvmpipe`/`Lavapipe`) and driver versions differ by `1–3 / 255` LSBs on shader transcendental functions, mipmap filtering, MSAA resolve, and shadow-map PCF edges.
   - Baselines must therefore be matched to their recorded rendering backend/adapter class, and cross-hardware validation profiles should use small non-zero tolerances (e.g., `pixel_tolerance = 2..4`, `max_changed_pixel_ratio = 0.005..0.015`, `min_ssim = 0.994`) rather than `require_exact_match = true`.
3. **Temporal Post-Processing Effects (TAA, Volumetric Fog, GI Probes):**
   - `ElysiumVrCaptureRig` disables `use_taa` by default for frame-exact determinism. Projects enabling temporal accumulation effects (TAA, SDFGI, temporal volumetric fog) in custom hooks must supply a sufficiently high `warmup_frames` count (typically `32–64` frames at `--fixed-fps 60`) for temporal buffers to converge.
4. **8-Bit Display-Referred PNG Output:**
   - Captures are exported as 8-bit `RGB8` / `RGBA8` PNGs matching display output after tonemapping (`TONE_MAPPER_FILMIC` in the demo showcase). Pre-tonemap linear HDR (`EXR`) buffer comparison is outside the current scope and can be added as an optional extension if HDR lightmap baking diagnostics require it.
