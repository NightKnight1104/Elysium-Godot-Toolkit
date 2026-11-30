# Mathematical Foundations, Color-Space Rules, VRAM Estimation, and Security

## 1. Color-Space Transfer Equations (IEC 61966-2-1 sRGB)

For 8-bit encoded channel values $u \in \{0, \dots, 255\}$ with $c_{\text{srgb}} = u / 255.0$:

- **sRGB to Linear Light (`_SRGB_TO_LINEAR_LUT`):**
  $$c_{\text{lin}} = \begin{cases} \dfrac{c_{\text{srgb}}}{12.92} & \text{if } c_{\text{srgb}} \le 0.04045 \\[8pt] \left(\dfrac{c_{\text{srgb}} + 0.055}{1.055}\right)^{2.4} & \text{if } c_{\text{srgb}} > 0.04045 \end{cases}$$

- **Linear Light to sRGB (`_linear_to_srgb_u8_chunked`):**
  $$c_{\text{srgb}} = \begin{cases} 12.92 \, c_{\text{lin}} & \text{if } c_{\text{lin}} \le 0.0031308 \\[6pt] 1.055 \, c_{\text{lin}}^{1/2.4} - 0.055 & \text{if } c_{\text{lin}} > 0.0031308 \end{cases}$$

### Domain-Aware Resampling (`resample_pbr_map`)

1. **`srgb_color` (`albedo`, `emission`):** Decoded to linear light prior to area (`BOX`) downsampling and re-encoded to sRGB afterward. For `RGBA` albedo textures, linear RGB is premultiplied by linear alpha $\alpha \in [0, 1]$ before resampling and unpremultiplied ($\text{RGB}' / \max(\alpha', 10^{-6})$) afterward so transparent `(0, 0, 0, 0)` texels never bleed dark fringes into opaque silhouettes.
2. **`linear_scalar` / `linear_packed` (`roughness`, `metallic`, `ao`, `height`, `opacity`, `orm`):** Resampled directly in linear `[0, 1]` space without gamma distortion.
3. **`tangent_normal` (`normal`):** Decoded from `[0, 255]^3` to signed tangent vectors $n = \frac{2}{255} u - 1 \in [-1, 1]^3$, resampled per component in `float32`, and **renormalized** at every output texel:
   $$\hat{n} = \begin{cases} (0, 0, 1) & \text{if } \|n\|_2 < 10^{-6} \\ \dfrac{n}{\|n\|_2} & \text{otherwise} \end{cases}$$
   before encoding back to $\text{round}\bigl((\hat{n} \cdot 0.5 + 0.5) \cdot 255\bigr)$.
4. **DirectX (`-Y`) <-> OpenGL (`+Y`) Handedness Conversion:** Explicitly inverts the green channel ($G' = 255 - G$, equivalent to $n_y' = -n_y$), optionally followed by unit-vector renormalization. Unknown source conventions are never flipped silently.

---

## 2. Analytical Texture and GPU VRAM Estimation (`vram_estimator.py`)

All memory numbers include `"is_estimate": true` because actual GPU driver allocations may add row-pitch or page alignment.

Given base dimensions $(W_0, H_0)$, the mipmap pyramid dimensions are $(W_k, H_k) = (\max(1, W_0 \gg k), \max(1, H_0 \gg k))$ for $k = 0, \dots, \lfloor \log_2 \max(W_0, H_0) \rfloor$:

- **Uncompressed Base Bytes:** $W_0 \cdot H_0 \cdot C$
- **Uncompressed + Mipmaps Bytes:** $\sum_{k} W_k \cdot H_k \cdot C$ ($\approx \frac{4}{3} W_0 H_0 C$ for power-of-two textures)
- **Block-Compressed GPU VRAM Bytes** (block size $B_w \times B_h$, $S_{\text{block}}$ bytes per block):
  $$\text{VRAM}_{\text{est}} = \sum_{k} \left\lceil \frac{W_k}{B_w} \right\rceil \left\lceil \frac{H_k}{B_h} \right\rceil S_{\text{block}}$$
  - `BPTC_BC7`, `RGTC_BC5` (2-ch normal), `S3TC_BC3`, `ETC2_RGBA8`, `EAC_RG11`, `ASTC_4x4`: $4 \times 4$ blocks, $16\text{ B/block}$ (`8 bpp` = `1 B/px`)
  - `RGTC_BC4` (1-ch scalar), `S3TC_BC1`, `ETC2_RGB8`, `EAC_R11`: $4 \times 4$ blocks, $8\text{ B/block}$ (`4 bpp` = `0.5 B/px`)
  - `ASTC_6x6`: $6 \times 6$ blocks, $16\text{ B/block}$ (`3.56 bpp`)

---

## 3. Security, Data Integrity, and Memory Bounds (`io_safety.py`)

1. **Header-First Budget Enforcement:** `inspect_image_header()` checks compressed file size (`max_file_bytes = 128 MiB`), configures `Image.MAX_IMAGE_PIXELS` (`max_pixels_per_image = 16,777,216` = `4096x4096` default) and validates dimensions (`max_dimension = 8192`) **before** decoding pixel streams. `analyze_material_inputs()` additionally sums the estimated decoded `RGBA8` size of all inputs against `max_working_set_bytes = 512 MiB`.
2. **Compact Types & Chunked Processing:** Decoded images are stored as compact `uint8` arrays. Nonlinear/vector passes (`_linear_to_srgb_u8_chunked`, `renormalize_normal_map`, `_inspect_normal_map_array`) run in `512`-row `float32` slices; resampling converts one channel at a time, so one full-size `float32` plane (`64 MiB` at `4096x4096`) is alive per pass.
3. **The budget is not a process ceiling:** `max_working_set_bytes` bounds the decoded input estimate, not peak RSS. Measured peak RSS of one `prepare` run with five `4096x4096` inputs (`RGBA` albedo, `RGB` normal, three scalar maps; Python 3.13, NumPy, Pillow, Linux): `~517 MiB` at native size, `~438 MiB` with `--target-resolution 2048`. Plan for roughly the budget plus interpreter overhead per concurrent job.
4. **Path Containment & Symlink Rejection:** `resolve_contained_path()` and `reject_symlinks_in_chain()` reject null bytes, absolute path escapes, `..` traversal, and any symbolic link in source or output trees.
5. **Source Immutability & Atomic Writes:** `prepare_safe_output_dir()` prohibits output directories that overlap or nest with source directories, refuses non-empty outputs without `--overwrite-output`, and writes all PNG/JSON/`.tres` outputs via temporary staging files + `os.replace()`.
6. **Strict Finite JSON (`allow_nan=False`):** `require_int()` and `require_finite_float()` reject Python `bool`, `NaN`, and `Infinity`, and `dumps_strict_json()` enforces `json.dumps(..., allow_nan=False)`.
