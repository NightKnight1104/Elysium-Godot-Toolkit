# Comparison Metrics, Masking Rules, and Baseline Governance

## 1. Color Space, Channel Domain, and Resolution Policy

- **Color Space & Bit Depth:** Screenshots are evaluated as 8-bit unsigned integers (`uint8` in `[0, 255]`, dynamic range $L = 255.0$) in display-referred **sRGB** (`color_space = "sRGB_uint8"`, $C = 3$) when both images are opaque, or **straight (unpremultiplied) sRGBA** (`color_space = "sRGBA_uint8"`, $C = 4$) whenever either image contains an alpha channel or `--force-rgba` is enabled.
- **Why Straight RGBA Instead of Premultiplied RGB:** Evaluating straight 4-channel `RGBA` directly measures alpha-channel regressions (`alpha_mae`) even on dark or zero-RGB pixels, while `rgb_mae` is simultaneously reported for diagnostic clarity.
- **No Silent Scaling:** If `(W_ref, H_ref) != (W_cand, H_cand)`, evaluation aborts immediately with `ImageComparisonError(code="dimension_mismatch")` (`status = "execution_error"`, CLI exit code `2`). Comparison images are never resized, cropped, or stretched.

---

## 2. Mathematical Definitions of Objective Metrics

Let $I, J \in \{0, \dots, 255\}^{H \times W \times C}$ denote the reference and candidate images, let $\Omega \subseteq \{0, \dots, H-1\} \times \{0, \dots, W-1\}$ denote the set of **active (unmasked) pixel coordinates**, and let $N = |\Omega| > 0$.

1. **Per-Pixel Maximum Channel Absolute Difference (`max_channel_diff`):**
   $$\Delta_{\infty}(y, x) = \max_{c \in \{0, \dots, C-1\}} |I(y, x, c) - J(y, x, c)| \in [0, 255]$$
   Global `max_channel_diff` is $\max_{(y,x) \in \Omega} \Delta_{\infty}(y, x)$, attained at `peak_difference_pixel = (peak_x, peak_y)`.

2. **Exact Pixel Match (`exact_match`):**
   $$\text{exact\_match} \iff \max_{(y,x) \in \Omega} \Delta_{\infty}(y, x) = 0$$

3. **Changed Pixels & Ratio (`changed_pixels`, `changed_pixel_ratio`):**
   Given the effective per-pixel channel tolerance map $\tau(y, x) \in \{0, \dots, 255\}$ (initialized to global `pixel_tolerance` and overridden by any `region_tolerances`):
   $$\text{changed}(y, x) \iff (y, x) \in \Omega \;\land\; \Delta_{\infty}(y, x) > \tau(y, x)$$
   $$\text{changed\_pixel\_ratio} = \frac{|\{(y, x) \in \Omega : \text{changed}(y, x)\}|}{N} \in [0.0, 1.0]$$

4. **Mean Absolute Error (`mae` in `[0, 255]`, `mae_normalized` in `[0, 1]`):**
   $$\text{MAE} = \frac{1}{N \cdot C} \sum_{(y,x) \in \Omega} \sum_{c=0}^{C-1} |I(y, x, c) - J(y, x, c)|, \qquad \text{MAE}_{\text{norm}} = \frac{\text{MAE}}{255.0}$$

5. **Root Mean Square Error (`rmse` in `[0, 255]`, `rmse_normalized` in `[0, 1]`):**
   $$\text{MSE} = \frac{1}{N \cdot C} \sum_{(y,x) \in \Omega} \sum_{c=0}^{C-1} \bigl(I(y, x, c) - J(y, x, c)\bigr)^2, \qquad \text{RMSE} = \sqrt{\text{MSE}}, \qquad \text{RMSE}_{\text{norm}} = \frac{\text{RMSE}}{255.0}$$

6. **Peak Signal-to-Noise Ratio (`psnr_db` in dB):**
   - For $\text{MSE} > 0$:
     $$\text{PSNR} = 10 \cdot \log_{10}\!\left(\frac{255.0^2}{\text{MSE}}\right) \;\text{dB} \in [0, +\infty)$$
   - For $\text{MSE} = 0$ (exact match over $\Omega$): `psnr_is_infinite = true` and `psnr_db = null` (strict RFC 8259 JSON compliance without fabricating finite numbers or emitting non-standard `Infinity` tokens).

7. **Structural Similarity Index (`ssim` in `[-1.0, 1.0]`):**
   Implements Wang, Bovik, Sheikh & Simoncelli (2004) with an $11 \times 11$ separable normalized Gaussian window ($\sigma = 1.5$, $\sum_{u,v} w_{u,v} = 1$), $L = 255.0$, $C_1 = (0.01 \cdot L)^2 = 6.5025$, $C_2 = (0.03 \cdot L)^2 = 58.5225$:
   $$\text{SSIM}_c(y, x) = \frac{(2\mu_I \mu_J + C_1)(2\sigma_{IJ} + C_2)}{(\mu_I^2 + \mu_J^2 + C_1)(\sigma_I^2 + \sigma_J^2 + C_2)}$$
   averaged over the valid windows whose complete 11x11 footprint lies in $\Omega$ and across all $C$ channels, so excluded pixels never influence the score. If $H < 11$, $W < 11$, or no fully active 11x11 window exists, `ssim` is reported honestly as `null` with an explicit `ssim_reason` (`"image_smaller_than_11x11_window"` or `"no_fully_active_11x11_window"`); a configured `min_ssim` then fails the comparison.

---

## 3. Visual Difference Representations (Anti-Distortion Guarantees)

- **`pixel_diff.png`:** Unnormalized $|I - J|$ (`0..255`). A pixel delta of `4` has intensity `4`, never stretched to `255`.
- **`heatmap.png`:** Maps $\Delta_{\infty}(y, x) \in [0, 255]$ through a **fixed 256-entry perceptual LUT** (`0` = dark navy `#0b1021`, `1..8` = cyan/blue so 1-LSB shifts remain visible, `48` = yellow, `140` = red, `255` = white) with an embedded `0..255` scale bar at the bottom and diagonal slate stripes on excluded mask pixels. Because the LUT is fixed to `0..255`, minor 1-LSB noise never looks like a catastrophic 200-LSB failure.
- **`highlight_overlay.png`:** Desaturated 38%-luminance reference image with pixels exceeding $\tau(y, x)$ painted crimson (`#ff2e4c`) and a yellow bounding box around changed clusters.
- **`hotspot_zoom.png`:** `4x` nearest-neighbor (`Image.Resampling.NEAREST`, zero interpolation blur) crop around `(peak_x, peak_y)` with a 1-cell reticle marking the exact peak pixel.

---

## 4. Masking and Region-of-Interest (ROI) Rules

1. **Evaluation Order:**
   - Start with active mask = union of `include_rois` (if specified) or full image $H \times W$ (if `include_rois` is empty).
   - Subtract all `exclude_rois` (`active_mask[...] = False`).
   - Intersect with `mask_path` PNG if provided (`luminance > 127` and `alpha > 127` = active; `<= 127` = excluded).
   - Apply `region_tolerances` to override local $\tau(y, x)$ and evaluate regional `max_changed_pixel_ratio`, `max_mae`, and `max_rmse`.
2. **Out-of-Bounds & Dimension Validation:** Any ROI outside `0..W` / `0..H` or any PNG mask whose dimensions differ from `(W, H)` raises an immediate `ImageComparisonError` (`exit_code = 2`).
3. **Full-Mask Rejection Rule:** If masking leaves `active_pixels == 0` (or `active_pixel_ratio < min_active_pixel_ratio`, default `1e-6`), comparison **never passes** — it aborts with `code = "empty_active_mask_region"` (`exit_code = 2`). Every report records `total_pixels`, `active_pixels`, `excluded_pixels`, `active_pixel_ratio`, applied ROIs, and `png_mask_sha256`.

---

## 5. Baseline Provenance and Compatibility Rules

Every `<baseline_id>.meta.json` stores:
`baseline_id`, `scene_path`, `camera_name`, `camera_config`, `resolution`, `graphics_profile`, `seed`, `warmup_frames`, `capture_frame`, `engine_version`, `engine_build_hash`, `rendering_method`, `rendering_driver`, `os_name`, `gpu_or_adapter_name`, `is_software_renderer`, `project_commit_sha`, `image_sha256`, and `thresholds`.

- **No Automatic Baseline Mutation:** Neither `compare` nor `suite` ever creates or modifies files in `--baseline-dir`. Creating baselines requires `baseline-create`, and replacing an existing baseline additionally requires `--update-existing`.
- **Integrity Verification:** Before any comparison, `load_baseline_metadata` recomputes the SHA-256 of `<baseline_id>.png` and checks PNG dimensions against metadata; any mismatch is classified as `corrupted_baseline` (`exit_code = 2`).
- **Renderer & Environment Guard:** By default, `verify_environment_compatibility` blocks comparisons whenever `rendering_method` (e.g., `forward_plus` vs `gl_compatibility`), `rendering_driver`, `graphics_profile`, `camera_name`, or `is_software_renderer` differs (`status = "incompatible_environment"`, `exit_code = 2`). Cross-version engine checks (`4.6.3` vs `4.7.2`) can additionally be enforced via `--strict-engine-version`, or intentionally bypassed for cross-renderer diagnostic studies via `--allow-environment-mismatch`.
