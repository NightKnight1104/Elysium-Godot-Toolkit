#!/usr/bin/env python3
"""Generate deterministic, MIT-licensed synthetic PBR example texture sets for testing and CI.

Produces two distinct example material sets inside `--output`:
1. `brushed_steel/` (`512x512`):
   - `brushed_steel_basecolor.png` (sRGB directional brushed metal streaks)
   - `brushed_steel_nor_dx.png` (DirectX `-Y` normal map with riveted bevel grooves)
   - `brushed_steel_roughness.png` (linear micro-streak roughness)
   - `brushed_steel_metallic.png` (high metallic `240`, dark `20` inside oxidized grooves)
   - `brushed_steel_ao.png` (rivet/groove ambient occlusion)
   - `brushed_steel_height.png` (bevel heightmap)
   - `manifest.json` (with complete MIT synthetic provenance)
2. `etched_copper_glass/` (`512x512`):
   - `etched_copper_glass_albedo.png` (copper lattice + teal glass panes)
   - `etched_copper_glass_nor_gl.png` (OpenGL `+Y` lattice bevel normals)
   - `etched_copper_glass_gloss.png` (glossiness map to demonstrate `1 - gloss` inversion)
   - `etched_copper_glass_metal.png` (metallic lattice, dielectric glass)
   - `etched_copper_glass_opacity.png` (translucent glass panes `120/255`, opaque copper `255/255`)
   - `etched_copper_glass_emission.png` (subtle warm emissive rune core)
   - `manifest.json` (with complete MIT synthetic provenance)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pbr_materials.python.io_safety import (
    atomic_save_png,
    atomic_write_json,
    prepare_safe_output_dir,
)


def generate_examples(
    output_root: Path, size: int = 512, overwrite: bool = False
) -> tuple[Path, Path]:
    out = prepare_safe_output_dir(output_root, overwrite=overwrite)
    yy, xx = np.indices((size, size), dtype=np.float32)
    u = xx / float(size)
    v = yy / float(size)

    # 1. Brushed Steel (with DirectX normal map)
    steel_dir = out / "brushed_steel"
    steel_dir.mkdir(parents=True, exist_ok=True)
    streaks = 0.5 + 0.5 * np.sin(v * 96.0 * np.pi + np.sin(u * 8.0 * np.pi) * 0.35)
    groove = (np.abs(u - 0.5) < 0.035) | (np.abs(v - 0.5) < 0.035)

    base_val = np.where(groove, 72.0, 178.0 + streaks * 36.0)
    albedo_steel = np.stack(
        [base_val * 0.96, base_val * 0.98, np.minimum(255.0, base_val * 1.03)], axis=2
    ).astype(np.uint8)
    rough_steel = np.where(groove, 210, np.clip(58 + streaks * 42, 0, 255)).astype(
        np.uint8
    )
    metal_steel = np.where(groove, 25, 242).astype(np.uint8)
    ao_steel = np.where(groove, 118, 250).astype(np.uint8)
    height_steel = np.where(groove, 48, 212).astype(np.uint8)

    # Compute height gradient -> DirectX (-Y) normal map
    h_f = height_steel.astype(np.float32) / 255.0
    dx = np.roll(h_f, -1, axis=1) - np.roll(h_f, 1, axis=1)
    dy = np.roll(h_f, -1, axis=0) - np.roll(h_f, 1, axis=0)
    nx = -dx * 2.5
    ny_gl = dy * 2.5
    ny_dx = -ny_gl  # DirectX (-Y) green channel convention!
    nz = np.ones_like(nx)
    norm_len = np.sqrt(nx * nx + ny_dx * ny_dx + nz * nz)
    nor_dx = np.clip(
        np.round(
            (
                np.stack([nx / norm_len, ny_dx / norm_len, nz / norm_len], axis=2) * 0.5
                + 0.5
            )
            * 255.0
        ),
        0,
        255,
    ).astype(np.uint8)

    atomic_save_png(steel_dir / "brushed_steel_basecolor.png", albedo_steel)
    atomic_save_png(steel_dir / "brushed_steel_nor_dx.png", nor_dx)
    atomic_save_png(steel_dir / "brushed_steel_roughness.png", rough_steel)
    atomic_save_png(steel_dir / "brushed_steel_metallic.png", metal_steel)
    atomic_save_png(steel_dir / "brushed_steel_ao.png", ao_steel)
    atomic_save_png(steel_dir / "brushed_steel_height.png", height_steel)
    atomic_write_json(
        steel_dir / "manifest.json",
        {
            "material_name": "brushed_steel",
            "normal_convention": "directx",
            "textures": {
                "albedo": "brushed_steel_basecolor.png",
                "normal": "brushed_steel_nor_dx.png",
                "roughness": "brushed_steel_roughness.png",
                "metallic": "brushed_steel_metallic.png",
                "ao": "brushed_steel_ao.png",
                "height": "brushed_steel_height.png",
            },
            "parameters": {
                "normal_scale": 1.2,
                "ao_light_affect": 0.65,
                "heightmap_scale": 3.5,
                "uv1_scale": [2.0, 2.0, 1.0],
                "texture_repeat": True,
            },
            "provenance": {
                "asset_name": "Procedural Brushed Steel",
                "author": "Elysium Godot Toolkit Contributors",
                "source_name": "Elysium-Godot-Toolkit Synthetic Procedural Generator",
                "license_id": "MIT",
                "license_url": "https://opensource.org/licenses/MIT",
            },
        },
    )

    # 2. Etched Copper Glass (Glossiness + Opacity + Emission + OpenGL Normal)
    glass_dir = out / "etched_copper_glass"
    glass_dir.mkdir(parents=True, exist_ok=True)
    grid_frame = ((xx.astype(np.int32) % 64) < 10) | ((yy.astype(np.int32) % 64) < 10)
    center_ring = np.abs(np.hypot(u - 0.5, v - 0.5) - 0.24) < 0.03

    alb_glass = np.where(
        grid_frame[:, :, None],
        np.array([[[214, 124, 72]]], dtype=np.uint8),
        np.array([[[48, 178, 196]]], dtype=np.uint8),
    )
    gloss_glass = np.where(grid_frame, 185, 240).astype(np.uint8)
    metal_glass = np.where(grid_frame, 250, 0).astype(np.uint8)
    opacity_glass = np.where(grid_frame | center_ring, 255, 128).astype(np.uint8)
    emit_glass = np.where(
        center_ring[:, :, None],
        np.array([[[255, 168, 64]]], dtype=np.uint8),
        np.zeros((1, 1, 3), dtype=np.uint8),
    )
    nor_gl = np.full((size, size, 3), (128, 128, 255), dtype=np.uint8)

    atomic_save_png(glass_dir / "etched_copper_glass_albedo.png", alb_glass)
    atomic_save_png(glass_dir / "etched_copper_glass_nor_gl.png", nor_gl)
    atomic_save_png(glass_dir / "etched_copper_glass_gloss.png", gloss_glass)
    atomic_save_png(glass_dir / "etched_copper_glass_metal.png", metal_glass)
    atomic_save_png(glass_dir / "etched_copper_glass_opacity.png", opacity_glass)
    atomic_save_png(glass_dir / "etched_copper_glass_emission.png", emit_glass)
    atomic_write_json(
        glass_dir / "manifest.json",
        {
            "material_name": "etched_copper_glass",
            "normal_convention": "opengl",
            "textures": {
                "albedo": "etched_copper_glass_albedo.png",
                "normal": "etched_copper_glass_nor_gl.png",
                "glossiness": "etched_copper_glass_gloss.png",
                "metallic": "etched_copper_glass_metal.png",
                "opacity": "etched_copper_glass_opacity.png",
                "emission": "etched_copper_glass_emission.png",
            },
            "parameters": {
                "transparency_mode": "alpha",
                "emission_energy": 1.6,
                "uv1_scale": [1.0, 1.0, 1.0],
                "texture_repeat": True,
            },
            "provenance": {
                "asset_name": "Procedural Etched Copper Glass",
                "author": "Elysium Godot Toolkit Contributors",
                "source_name": "Elysium-Godot-Toolkit Synthetic Procedural Generator",
                "license_id": "MIT",
                "license_url": "https://opensource.org/licenses/MIT",
            },
        },
    )
    return steel_dir, glass_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--overwrite-output", action="store_true")
    args = parser.parse_args(argv)
    generate_examples(args.output, size=args.size, overwrite=args.overwrite_output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
