"""Explicitly labeled analytical RAM and GPU VRAM footprint estimators for PBR textures.

All memory figures returned by this module are mathematical estimates based on pixel
dimensions, channel counts, exact mipmap pyramid dimensions, and 4x4/6x6 GPU block
compression layouts — NOT live hardware driver allocations.
"""

from __future__ import annotations

import math
from typing import Any

from pbr_materials.python.conventions import PbrMapSlot
from pbr_materials.python.io_safety import require_int


def _mip_dimensions(
    width: int, height: int, include_mipmaps: bool
) -> list[tuple[int, int]]:
    levels = [(width, height)]
    if not include_mipmaps:
        return levels
    w, h = width, height
    while w > 1 or h > 1:
        w = max(1, w >> 1)
        h = max(1, h >> 1)
        levels.append((w, h))
    return levels


def _uncompressed_bytes(levels: list[tuple[int, int]], bytes_per_pixel: int) -> int:
    return sum(w * h * bytes_per_pixel for w, h in levels)


def _block_compressed_bytes(
    levels: list[tuple[int, int]],
    block_w: int,
    block_h: int,
    bytes_per_block: int,
) -> int:
    total = 0
    for w, h in levels:
        blocks_x = math.ceil(w / float(block_w))
        blocks_y = math.ceil(h / float(block_h))
        total += blocks_x * blocks_y * bytes_per_block
    return total


def _recommended_gpu_formats(slot: PbrMapSlot, has_alpha: bool) -> tuple[str, str]:
    """Return `(desktop_forward_plus_format, compatibility_mobile_format)` for `slot`."""
    if slot == PbrMapSlot.NORMAL:
        return "RGTC_BC5", "EAC_RG11"
    if slot in (
        PbrMapSlot.ROUGHNESS,
        PbrMapSlot.GLOSSINESS,
        PbrMapSlot.METALLIC,
        PbrMapSlot.AO,
        PbrMapSlot.HEIGHT,
        PbrMapSlot.OPACITY,
    ):
        return "RGTC_BC4", "EAC_R11"
    if slot in (PbrMapSlot.ORM, PbrMapSlot.ARM, PbrMapSlot.RMA, PbrMapSlot.MRA):
        return "BPTC_BC7", "ETC2_RGB8"
    # Color maps (Albedo / Emission)
    if has_alpha:
        return "BPTC_BC7_SRGB", "ETC2_RGBA8_SRGB"
    return "BPTC_BC7_SRGB", "ETC2_RGB8_SRGB"


_FORMAT_SPECS: dict[str, tuple[int, int, int]] = {
    # format_name: (block_w, block_h, bytes_per_block)
    "BPTC_BC7": (4, 4, 16),
    "BPTC_BC7_SRGB": (4, 4, 16),
    "RGTC_BC5": (4, 4, 16),
    "RGTC_BC4": (4, 4, 8),
    "S3TC_BC1": (4, 4, 8),
    "S3TC_BC3": (4, 4, 16),
    "ETC2_RGB8": (4, 4, 8),
    "ETC2_RGB8_SRGB": (4, 4, 8),
    "ETC2_RGBA8": (4, 4, 16),
    "ETC2_RGBA8_SRGB": (4, 4, 16),
    "EAC_RG11": (4, 4, 16),
    "EAC_R11": (4, 4, 8),
    "ASTC_4x4": (4, 4, 16),
    "ASTC_6x6": (6, 6, 16),
}


def estimate_texture_memory(
    width: int,
    height: int,
    channels: int,
    slot: PbrMapSlot = PbrMapSlot.ALBEDO,
    has_alpha: bool = False,
    include_mipmaps: bool = True,
    file_bytes: int | None = None,
) -> dict[str, Any]:
    """Compute analytical uncompressed, mipmap, and block-compressed VRAM estimates."""
    w = require_int(width, "width", min_val=1, max_val=16384)
    h = require_int(height, "height", min_val=1, max_val=16384)
    ch = require_int(channels, "channels", min_val=1, max_val=4)

    base_levels = _mip_dimensions(w, h, False)
    mip_levels = _mip_dimensions(w, h, include_mipmaps)

    uncomp_base = _uncompressed_bytes(base_levels, ch)
    uncomp_with_mips = _uncompressed_bytes(mip_levels, ch)
    mip_overhead_bytes = uncomp_with_mips - uncomp_base

    desktop_fmt, mobile_fmt = _recommended_gpu_formats(slot, has_alpha)
    estimates_by_format: dict[str, int] = {}
    for fmt_name, (bw, bh, bpb) in _FORMAT_SPECS.items():
        estimates_by_format[fmt_name] = _block_compressed_bytes(mip_levels, bw, bh, bpb)

    return {
        "is_estimate": True,
        "estimation_note": (
            "Analytical byte estimate from pixel dimensions, mipmap pyramid, and GPU block "
            "layouts; actual driver allocation may add alignment padding."
        ),
        "dimensions": {
            "width": w,
            "height": h,
            "channels": ch,
            "mip_levels": len(mip_levels),
        },
        "disk_file_bytes": file_bytes,
        "uncompressed_base_bytes": uncomp_base,
        "mipmap_overhead_bytes": mip_overhead_bytes,
        "uncompressed_with_mipmaps_bytes": uncomp_with_mips,
        "recommended_desktop_format": desktop_fmt,
        "estimated_desktop_vram_bytes": estimates_by_format[desktop_fmt],
        "recommended_compatibility_mobile_format": mobile_fmt,
        "estimated_compatibility_mobile_vram_bytes": estimates_by_format[mobile_fmt],
        "compressed_format_estimates_bytes": estimates_by_format,
    }


def estimate_material_memory(textures: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum analytical RAM and GPU VRAM estimates across all textures in a material set."""
    disk_total = 0
    disk_known = True
    uncomp_total = 0
    desktop_vram_total = 0
    mobile_vram_total = 0

    for tex_est in textures:
        fb = tex_est.get("disk_file_bytes")
        if isinstance(fb, int):
            disk_total += fb
        else:
            disk_known = False
        uncomp_total += int(tex_est["uncompressed_with_mipmaps_bytes"])
        desktop_vram_total += int(tex_est["estimated_desktop_vram_bytes"])
        mobile_vram_total += int(tex_est["estimated_compatibility_mobile_vram_bytes"])

    return {
        "is_estimate": True,
        "estimation_note": (
            "Sum of analytical per-texture estimates; excludes engine material struct overhead "
            "and driver page alignment."
        ),
        "texture_count": len(textures),
        "total_disk_file_bytes": disk_total if disk_known else None,
        "total_uncompressed_with_mipmaps_bytes": uncomp_total,
        "total_estimated_desktop_vram_bytes": desktop_vram_total,
        "total_estimated_compatibility_mobile_vram_bytes": mobile_vram_total,
    }
