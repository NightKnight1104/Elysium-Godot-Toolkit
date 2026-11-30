"""Technical visual difference artifacts without misleading auto-normalization.

Generated artifacts:
1. `reference.png`: Lossless copy of the evaluated reference image.
2. `candidate.png`: Lossless copy of the evaluated candidate image.
3. `pixel_diff.png`: Unnormalized absolute difference (`0..255`, pure black = `0`).
4. `heatmap.png`: Fixed-scale `[0..255]` false-color heatmap of `max_c |I - J|` with an
   embedded `0..255` color legend bar and slate checkerboard on excluded/masked regions.
5. `highlight_overlay.png`: Desaturated reference image with pixels exceeding tolerance
   highlighted in bright crimson and a bounding box around changed pixels.
6. `side_by_side.png`: Three-panel horizontal composite (`Reference | Candidate | Heatmap`).
7. `hotspot_zoom.png`: Nearest-neighbor `4x` (`PIXELATED`) zoomed comparison centered on
   the peak difference coordinate `(peak_x, peak_y)`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw


@dataclass(frozen=True)
class DiffArtifactPaths:
    """Paths and crop metadata for generated visual diff images."""

    output_dir: Path
    reference_png: Path
    candidate_png: Path
    pixel_diff_png: Path
    heatmap_png: Path
    highlight_overlay_png: Path
    side_by_side_png: Path
    hotspot_zoom_png: Path | None
    hotspot_crop: dict[str, int] | None

    def to_relative_dict(self, base_dir: Path) -> dict[str, Any]:
        def _rel(p: Path | None) -> str | None:
            if p is None:
                return None
            try:
                return p.resolve().relative_to(base_dir.resolve()).as_posix()
            except ValueError:
                return p.name

        return {
            "reference_png": _rel(self.reference_png),
            "candidate_png": _rel(self.candidate_png),
            "pixel_diff_png": _rel(self.pixel_diff_png),
            "heatmap_png": _rel(self.heatmap_png),
            "highlight_overlay_png": _rel(self.highlight_overlay_png),
            "side_by_side_png": _rel(self.side_by_side_png),
            "hotspot_zoom_png": _rel(self.hotspot_zoom_png),
            "hotspot_crop": self.hotspot_crop,
        }


def _build_fixed_heatmap_lut() -> NDArray[np.uint8]:
    """Fixed 0..255 RGB LUT: 0 is dark navy; 1..255 maps deterministically without auto-scaling."""
    lut = np.zeros((256, 3), dtype=np.uint8)
    lut[0] = (11, 16, 33)
    stops = [
        (1, np.array([28.0, 118.0, 210.0])),
        (8, np.array([38.0, 198.0, 218.0])),
        (48, np.array([244.0, 208.0, 63.0])),
        (140, np.array([231.0, 76.0, 60.0])),
        (220, np.array([236.0, 64.0, 180.0])),
        (255, np.array([255.0, 255.0, 255.0])),
    ]
    for idx in range(len(stops) - 1):
        v0, c0 = stops[idx]
        v1, c1 = stops[idx + 1]
        for v in range(v0, v1 + 1):
            t = (v - v0) / float(max(1, v1 - v0))
            col = np.round(c0 + t * (c1 - c0)).astype(np.uint8)
            lut[v] = col
    return lut


_HEATMAP_LUT: NDArray[np.uint8] = _build_fixed_heatmap_lut()


def _composite_over_checkerboard(arr: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """Render RGBA over a neutral dark/mid checkerboard for unambiguous alpha display."""
    if arr.shape[2] == 3:
        return arr
    h, w, _ = arr.shape
    yy, xx = np.indices((h, w))
    checker = ((xx // 8) + (yy // 8)) % 2 == 0
    bg = np.where(checker[:, :, None], 58, 38).astype(np.float32)
    alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
    fg = arr[:, :, :3].astype(np.float32)
    out = np.clip(np.round(fg * alpha + bg * (1.0 - alpha)), 0, 255).astype(np.uint8)
    return out


def render_heatmap_array(
    abs_diff_u8: NDArray[np.uint8], active_mask: NDArray[np.bool_]
) -> NDArray[np.uint8]:
    """Map max-channel absolute diff `[0..255]` through the fixed perceptual LUT."""
    max_ch = np.max(abs_diff_u8, axis=2)
    heat = _HEATMAP_LUT[max_ch].copy()
    if not np.all(active_mask):
        h, w = active_mask.shape
        yy, xx = np.indices((h, w))
        stripes = ((xx + yy) // 6) % 2 == 0
        slate_a = np.array([45, 52, 54], dtype=np.uint8)
        slate_b = np.array([64, 73, 77], dtype=np.uint8)
        masked_pattern = np.where(stripes[:, :, None], slate_a, slate_b)
        heat[~active_mask] = masked_pattern[~active_mask]
    return heat


def _append_heatmap_scale_bar(heat_rgb: NDArray[np.uint8]) -> Image.Image:
    """Append a 22 px fixed 0..255 legend bar beneath the heatmap."""
    h, w, _ = heat_rgb.shape
    bar_h = 22
    canvas = np.full((h + bar_h, w, 3), 18, dtype=np.uint8)
    canvas[:h, :, :] = heat_rgb

    margin = min(24, max(4, w // 12))
    usable = max(8, w - 2 * margin)
    ramp_vals = np.linspace(0, 255, usable, dtype=np.uint8)
    ramp_rgb = _HEATMAP_LUT[ramp_vals]
    canvas[h + 5 : h + 13, margin : margin + usable, :] = ramp_rgb[None, :, :]

    img = Image.fromarray(canvas, mode="RGB")
    if w >= 120:
        draw = ImageDraw.Draw(img)
        draw.text((4, h + 4), "0", fill=(210, 216, 224))
        draw.text((max(4, w - 24), h + 4), "255", fill=(255, 255, 255))
    return img


def render_highlight_overlay(
    ref_arr: NDArray[np.uint8],
    changed_mask: NDArray[np.bool_],
    active_mask: NDArray[np.bool_],
) -> Image.Image:
    """Render dimmed grayscale reference with crimson highlights and cluster bounding box."""
    rgb = _composite_over_checkerboard(ref_arr).astype(np.float32)
    lum = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    dimmed = np.stack([lum * 0.38, lum * 0.38, lum * 0.42], axis=2).astype(np.uint8)

    if not np.all(active_mask):
        dimmed[~active_mask] = (dimmed[~active_mask].astype(np.uint16) // 2).astype(
            np.uint8
        )

    # Highlight changed pixels in high-contrast crimson
    dimmed[changed_mask] = np.array([255, 46, 76], dtype=np.uint8)
    img = Image.fromarray(dimmed, mode="RGB")

    if np.any(changed_mask):
        ys, xs = np.nonzero(changed_mask)
        x0 = max(0, int(xs.min()) - 2)
        y0 = max(0, int(ys.min()) - 2)
        x1 = min(dimmed.shape[1] - 1, int(xs.max()) + 2)
        y1 = min(dimmed.shape[0] - 1, int(ys.max()) + 2)
        draw = ImageDraw.Draw(img)
        draw.rectangle([x0, y0, x1, y1], outline=(255, 214, 10), width=2)
    return img


def render_side_by_side(
    ref_arr: NDArray[np.uint8],
    cand_arr: NDArray[np.uint8],
    heat_rgb: NDArray[np.uint8],
) -> Image.Image:
    """Create a 3-panel `Reference | Candidate | Heatmap (0..255)` composite."""
    ref_rgb = _composite_over_checkerboard(ref_arr)
    cand_rgb = _composite_over_checkerboard(cand_arr)
    h, w, _ = ref_rgb.shape
    header_h = 22
    gap = 4
    total_w = w * 3 + gap * 2
    canvas = np.full((h + header_h, total_w, 3), 20, dtype=np.uint8)

    for idx, panel in enumerate((ref_rgb, cand_rgb, heat_rgb)):
        x_off = idx * (w + gap)
        canvas[header_h : header_h + h, x_off : x_off + w, :] = panel

    img = Image.fromarray(canvas, mode="RGB")
    draw = ImageDraw.Draw(img)
    labels = ("Reference", "Candidate", "Diff Heatmap (0..255)")
    for idx, label in enumerate(labels):
        x_off = idx * (w + gap) + 6
        draw.text((x_off, 5), label, fill=(230, 236, 244))
    return img


def render_hotspot_zoom(
    ref_arr: NDArray[np.uint8],
    cand_arr: NDArray[np.uint8],
    heat_rgb: NDArray[np.uint8],
    peak_x: int,
    peak_y: int,
    crop_radius: int = 24,
    zoom_factor: int = 4,
) -> tuple[Image.Image, dict[str, int]]:
    """Create a nearest-neighbor zoomed crop around `(peak_x, peak_y)`."""
    ref_rgb = _composite_over_checkerboard(ref_arr)
    cand_rgb = _composite_over_checkerboard(cand_arr)
    h, w, _ = ref_rgb.shape

    win_w = min(w, crop_radius * 2)
    win_h = min(h, crop_radius * 2)
    x0 = max(0, min(w - win_w, peak_x - win_w // 2))
    y0 = max(0, min(h - win_h, peak_y - win_h // 2))
    x1 = x0 + win_w
    y1 = y0 + win_h

    zoom_w = win_w * zoom_factor
    zoom_h = win_h * zoom_factor
    header_h = 22
    gap = 4
    canvas = Image.new("RGB", (zoom_w * 3 + gap * 2, zoom_h + header_h), (20, 22, 28))
    draw = ImageDraw.Draw(canvas)

    panels = (
        ("Ref 4x", ref_rgb[y0:y1, x0:x1]),
        ("Cand 4x", cand_rgb[y0:y1, x0:x1]),
        ("Heat 4x", heat_rgb[y0:y1, x0:x1]),
    )
    rel_px = (peak_x - x0) * zoom_factor
    rel_py = (peak_y - y0) * zoom_factor

    for idx, (title, patch) in enumerate(panels):
        patch_img = Image.fromarray(patch, mode="RGB").resize(
            (zoom_w, zoom_h), resample=Image.Resampling.NEAREST
        )
        x_off = idx * (zoom_w + gap)
        canvas.paste(patch_img, (x_off, header_h))
        draw.text((x_off + 4, 5), title, fill=(230, 236, 244))
        # Draw reticle around the peak pixel cell
        rx0 = x_off + rel_px
        ry0 = header_h + rel_py
        draw.rectangle(
            [rx0, ry0, rx0 + zoom_factor - 1, ry0 + zoom_factor - 1],
            outline=(255, 255, 0),
            width=1,
        )

    crop_meta = {
        "x": x0,
        "y": y0,
        "width": win_w,
        "height": win_h,
        "zoom_factor": zoom_factor,
    }
    return canvas, crop_meta


def generate_diff_artifacts(
    output_dir: Path,
    ref_arr: NDArray[np.uint8],
    cand_arr: NDArray[np.uint8],
    abs_diff_u8: NDArray[np.uint8],
    active_mask: NDArray[np.bool_],
    changed_mask: NDArray[np.bool_],
    peak_x: int,
    peak_y: int,
    include_hotspot_zoom: bool = True,
) -> DiffArtifactPaths:
    """Write all standard visual comparison images to `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)

    ref_mode = "RGBA" if ref_arr.shape[2] == 4 else "RGB"
    cand_mode = "RGBA" if cand_arr.shape[2] == 4 else "RGB"
    ref_png = output_dir / "reference.png"
    cand_png = output_dir / "candidate.png"
    Image.fromarray(ref_arr, mode=ref_mode).save(ref_png, format="PNG")
    Image.fromarray(cand_arr, mode=cand_mode).save(cand_png, format="PNG")

    # Unnormalized pixel_diff.png: fold alpha diff into RGB max when 4-channel so alpha
    # regressions are directly visible without normalizing or distorting intensity scale.
    if abs_diff_u8.shape[2] == 4:
        rgb_diff = np.maximum(abs_diff_u8[:, :, :3], abs_diff_u8[:, :, 3:4]).copy()
    else:
        rgb_diff = abs_diff_u8[:, :, :3].copy()
    if not np.all(active_mask):
        rgb_diff[~active_mask] = 0
    pixel_diff_png = output_dir / "pixel_diff.png"
    Image.fromarray(rgb_diff, mode="RGB").save(pixel_diff_png, format="PNG")

    heat_rgb = render_heatmap_array(abs_diff_u8, active_mask)
    heatmap_png = output_dir / "heatmap.png"
    _append_heatmap_scale_bar(heat_rgb).save(heatmap_png, format="PNG")

    highlight_png = output_dir / "highlight_overlay.png"
    render_highlight_overlay(ref_arr, changed_mask, active_mask).save(
        highlight_png, format="PNG"
    )

    side_by_side_png = output_dir / "side_by_side.png"
    render_side_by_side(ref_arr, cand_arr, heat_rgb).save(
        side_by_side_png, format="PNG"
    )

    hotspot_png: Path | None = None
    hotspot_crop: dict[str, int] | None = None
    if include_hotspot_zoom:
        hotspot_png = output_dir / "hotspot_zoom.png"
        zoom_img, hotspot_crop = render_hotspot_zoom(
            ref_arr, cand_arr, heat_rgb, peak_x, peak_y
        )
        zoom_img.save(hotspot_png, format="PNG")

    return DiffArtifactPaths(
        output_dir=output_dir,
        reference_png=ref_png,
        candidate_png=cand_png,
        pixel_diff_png=pixel_diff_png,
        heatmap_png=heatmap_png,
        highlight_overlay_png=highlight_png,
        side_by_side_png=side_by_side_png,
        hotspot_zoom_png=hotspot_png,
        hotspot_crop=hotspot_crop,
    )
