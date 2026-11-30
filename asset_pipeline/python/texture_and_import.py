"""Texture metadata, SVG metadata, Godot `.import` inspection, and analytical VRAM estimates.

Strictly distinguishes four memory categories:
1. `disk_bytes` (`exact`)
2. `decoded_ram_bytes` (`exact` for raster images, `unavailable` for vector SVG)
3. `estimated_gpu_vram` (`is_estimate = True` for documented GPU block formats)
4. `measured_hardware_vram_bytes` (`None` — static/headless audits never claim live GPU VRAM)
"""

from __future__ import annotations

import configparser
import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, UnidentifiedImageError

from asset_pipeline.python.safety import (
    AssetLimitError,
    AssetPipelineError,
    AuditLimits,
    parse_safe_svg_metadata,
    reject_symlinks_in_chain,
)

# Godot 4 `.import` compress/mode integer codes (Texture2D importer):
GODOT_COMPRESS_MODES: dict[int, str] = {
    0: "lossless",
    1: "lossy",
    2: "vram_compressed",
    3: "vram_uncompressed",
    4: "basis_universal",
}

_BLOCK_FORMATS: dict[str, tuple[int, int, int]] = {
    "BPTC_BC7": (4, 4, 16),
    "RGTC_BC5": (4, 4, 16),
    "RGTC_BC4": (4, 4, 8),
    "S3TC_BC1": (4, 4, 8),
    "S3TC_BC3": (4, 4, 16),
    "ETC2_RGB8": (4, 4, 8),
    "ETC2_RGBA8": (4, 4, 16),
    "ASTC_4x4": (4, 4, 16),
    "ASTC_6x6": (6, 6, 16),
}


def is_power_of_two(val: int) -> bool:
    return val > 0 and (val & (val - 1)) == 0


def _mip_chain(width: int, height: int, mipmaps: bool) -> list[tuple[int, int]]:
    levels = [(width, height)]
    if not mipmaps:
        return levels
    w, h = width, height
    while w > 1 or h > 1:
        w = max(1, w >> 1)
        h = max(1, h >> 1)
        levels.append((w, h))
    return levels


def _compute_gpu_estimates(
    width: int, height: int, channels: int, mipmaps: bool, active_format: str
) -> dict[str, Any]:
    mip_levels = _mip_chain(width, height, mipmaps)

    uncomp_base = width * height * channels
    uncomp_mips = sum(w * h * channels for w, h in mip_levels)
    mip_delta_uncomp = uncomp_mips - uncomp_base

    by_format: dict[str, dict[str, int]] = {}
    for fmt, (bw, bh, bpb) in _BLOCK_FORMATS.items():
        base_b = math.ceil(width / float(bw)) * math.ceil(height / float(bh)) * bpb
        mips_b = sum(
            math.ceil(w / float(bw)) * math.ceil(h / float(bh)) * bpb
            for w, h in mip_levels
        )
        by_format[fmt] = {
            "base_bytes": base_b,
            "mipmap_overhead_bytes": mips_b - base_b,
            "total_bytes": mips_b,
        }

    if active_format in by_format:
        selected_bytes = by_format[active_format]["total_bytes"]
        selected_mip_delta = by_format[active_format]["mipmap_overhead_bytes"]
    else:
        selected_bytes = uncomp_mips
        selected_mip_delta = mip_delta_uncomp

    return {
        "is_estimate": True,
        "measurement_precision": "estimated",
        "mipmaps_assumed": mipmaps,
        "mip_level_count": len(mip_levels),
        "selected_format": active_format,
        "selected_estimated_vram_bytes": selected_bytes,
        "selected_mipmap_overhead_bytes": selected_mip_delta,
        "uncompressed_base_bytes": uncomp_base,
        "uncompressed_with_mipmaps_bytes": uncomp_mips,
        "uncompressed_mipmap_overhead_bytes": mip_delta_uncomp,
        "supported_compressed_formats": by_format,
    }


def parse_godot_import_file(
    path: Path, limits: AuditLimits | None = None
) -> dict[str, Any]:
    """Parse a Godot `.import` INI file safely and report structural/quality findings."""
    active_limits = limits or AuditLimits()
    reject_symlinks_in_chain(path)
    if path.stat().st_size <= 0:
        raise AssetPipelineError(
            "corrupted_import", f"Empty .import file: '{path.name}'."
        )
    if path.stat().st_size > active_limits.max_gltf_json_bytes:
        raise AssetLimitError(
            "import_size_exceeded", f"Oversized .import file: '{path.name}'."
        )

    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        raw_text = path.read_text(encoding="utf-8", errors="strict")
        cp.read_string(raw_text)
    except (OSError, UnicodeDecodeError, configparser.Error) as exc:
        raise AssetPipelineError(
            "corrupted_import", f"Malformed Godot .import file '{path.name}': {exc}"
        ) from exc

    if "remap" not in cp or "deps" not in cp:
        raise AssetPipelineError(
            "corrupted_import",
            f"Godot .import '{path.name}' is missing required [remap] or [deps] sections.",
        )

    def _strip_quotes(val: str) -> str:
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            return s[1:-1]
        return s

    importer = _strip_quotes(cp["remap"].get("importer", ""))
    res_type = _strip_quotes(cp["remap"].get("type", ""))
    uid = _strip_quotes(cp["remap"].get("uid", ""))
    source_file = _strip_quotes(cp["deps"].get("source_file", ""))
    raw_dest = cp["deps"].get("dest_files", "[]")
    dest_files = [
        _strip_quotes(tok)
        for tok in raw_dest.strip().lstrip("[").rstrip("]").split(",")
        if _strip_quotes(tok)
    ]

    params: dict[str, Any] = {}
    if "params" in cp:
        for k, v in cp["params"].items():
            clean_v = _strip_quotes(v)
            if clean_v.lower() in ("true", "false"):
                params[k] = clean_v.lower() == "true"
            else:
                try:
                    params[k] = int(clean_v)
                except ValueError:
                    try:
                        params[k] = float(clean_v)
                    except ValueError:
                        params[k] = clean_v

    return {
        "importer": importer,
        "resource_type": res_type,
        "uid": uid or None,
        "source_file": source_file or None,
        "dest_files": dest_files,
        "params": params,
    }


def _compute_bounded_pixel_fingerprint(img: Image.Image) -> dict[str, str]:
    """Compute exact decoded RGBA8 SHA-256 and a compact 64-bit 9x8 horizontal gradient dHash."""
    rgba = np.asarray(img.convert("RGBA"), dtype=np.uint8)
    decoded_sha = hashlib.sha256(rgba.tobytes()).hexdigest()

    small = np.asarray(
        img.convert("L").resize((9, 8), resample=Image.Resampling.BILINEAR),
        dtype=np.int16,
    )
    diff_bits = (small[:, 1:] > small[:, :-1]).flatten()
    bit_val = 0
    for b in diff_bits:
        bit_val = (bit_val << 1) | int(bool(b))
    return {
        "decoded_rgba_sha256": decoded_sha,
        "dhash_64_hex": f"{bit_val:016x}",
    }


def _looks_like_normal_map_name(stem: str) -> bool:
    low = stem.lower()
    return any(tok in low for tok in ("_normal", "_nor", "_nrm", "_norm"))


def inspect_texture_or_svg(
    path: Path,
    import_meta: dict[str, Any] | None = None,
    compute_fingerprint: bool = False,
    recommend_power_of_two: bool = True,
    max_recommended_dimension: int = 4096,
    limits: AuditLimits | None = None,
) -> dict[str, Any]:
    """Inspect raster textures (`.png`, `.jpg`, `.webp`) or `.svg` metadata and `.import` settings."""
    active_limits = limits or AuditLimits()
    active_limits.validate()
    reject_symlinks_in_chain(path)

    disk_bytes = path.stat().st_size
    ext = path.suffix.lower()
    findings: list[dict[str, Any]] = []

    if ext == ".svg":
        svg_meta = parse_safe_svg_metadata(path, active_limits)
        if svg_meta["contains_embedded_script"]:
            findings.append(
                {
                    "severity": "error",
                    "code": "svg_embedded_script_prohibited",
                    "message": f"SVG '{path.name}' contains embedded <script> content.",
                }
            )
        w_f = svg_meta["width"]
        h_f = svg_meta["height"]
        aspect = round(w_f / h_f, 4) if (w_f and h_f and h_f > 0) else None
        return {
            "kind": "vector_svg",
            "format": "SVG",
            "width": w_f,
            "height": h_f,
            "aspect_ratio": aspect,
            "color_mode": "SVG_VECTOR",
            "channels": None,
            "has_alpha": True,
            "is_power_of_two": None,
            "svg_metadata": svg_meta,
            "import_settings": import_meta,
            "memory": {
                "disk_bytes": disk_bytes,
                "decoded_ram_bytes": None,
                "decoded_ram_precision": "unavailable_vector_until_rasterized",
                "estimated_gpu_vram": None,
                "measured_hardware_vram_bytes": None,
            },
            "pixel_fingerprint": None,
            "findings": findings,
        }

    if disk_bytes <= 0:
        raise AssetPipelineError(
            "corrupted_texture", f"Texture file is empty: '{path.name}'."
        )
    if disk_bytes > active_limits.max_file_bytes:
        raise AssetLimitError(
            "file_size_exceeded", f"Texture '{path.name}' exceeds max_file_bytes."
        )

    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = active_limits.max_image_pixels
    try:
        with Image.open(path) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            mode = img.mode
            channels = len(img.getbands())
            has_alpha = mode in ("RGBA", "LA", "PA", "RGBa", "La") or (
                "transparency" in img.info
            )

            if width <= 0 or height <= 0:
                raise AssetPipelineError(
                    "corrupted_texture", f"Invalid size in '{path.name}'."
                )
            if (
                width > active_limits.max_image_dimension
                or height > active_limits.max_image_dimension
            ):
                raise AssetLimitError(
                    "image_dimension_exceeded",
                    f"Texture '{path.name}' ({width}x{height}) exceeds max_image_dimension "
                    f"({active_limits.max_image_dimension}).",
                )
            if width * height * 4 > active_limits.max_working_memory_bytes:
                raise AssetLimitError(
                    "memory_budget_exceeded",
                    f"Decoding '{path.name}' exceeds working memory budget.",
                )

            # Verify stream integrity by decoding once within budget
            img.load()
            fingerprint = (
                _compute_bounded_pixel_fingerprint(img) if compute_fingerprint else None
            )
    except Image.DecompressionBombError as exc:
        raise AssetLimitError(
            "image_pixels_exceeded",
            f"Texture '{path.name}' exceeds max_image_pixels ({active_limits.max_image_pixels}): {exc}",
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise AssetPipelineError(
            "corrupted_texture", f"Corrupted or unreadable image '{path.name}': {exc}"
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = old_max

    pot = is_power_of_two(width) and is_power_of_two(height)
    if recommend_power_of_two and not pot:
        findings.append(
            {
                "severity": "info",
                "code": "non_power_of_two_texture",
                "message": (
                    f"Texture '{path.name}' ({width}x{height}) is non-power-of-two; acceptable "
                    "for UI/2D sprites, suboptimal for mipmapped 3D surfaces."
                ),
            }
        )

    if width > max_recommended_dimension or height > max_recommended_dimension:
        findings.append(
            {
                "severity": "warning",
                "code": "oversized_texture_resolution",
                "message": (
                    f"Texture '{path.name}' ({width}x{height}) exceeds recommended max dimension "
                    f"({max_recommended_dimension}px)."
                ),
            }
        )

    # Evaluate Godot `.import` settings if present
    mipmaps_enabled = True
    active_gpu_fmt = "BPTC_BC7" if channels >= 3 else "RGTC_BC4"
    is_normal_name = _looks_like_normal_map_name(path.stem)
    if is_normal_name:
        active_gpu_fmt = "RGTC_BC5"

    if import_meta is not None:
        params = import_meta.get("params", {})
        c_mode = params.get("compress/mode")
        mips_param = params.get("mipmaps/generate")
        norm_param = params.get("compress/normal_map")

        if isinstance(mips_param, bool):
            mipmaps_enabled = mips_param
            if not mipmaps_enabled and max(width, height) >= 256:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "mipmaps_disabled_on_large_texture",
                        "message": (
                            f".import disables mipmaps on {width}x{height} texture '{path.name}'; "
                            "causes aliasing and texture-cache thrashing if used in 3D."
                        ),
                    }
                )

        if isinstance(c_mode, int):
            if c_mode in (0, 3):  # lossless / vram_uncompressed
                active_gpu_fmt = "UNCOMPRESSED"
                if max(width, height) >= 512:
                    findings.append(
                        {
                            "severity": "warning",
                            "code": "uncompressed_vram_import_mode",
                            "message": (
                                f".import uses '{GODOT_COMPRESS_MODES.get(c_mode)}' (mode={c_mode}) "
                                f"on {width}x{height} texture '{path.name}', inflating GPU VRAM ~4x."
                            ),
                        }
                    )
            elif c_mode not in GODOT_COMPRESS_MODES:
                findings.append(
                    {
                        "severity": "error",
                        "code": "invalid_import_compress_mode",
                        "message": f".import specifies unknown compress/mode={c_mode}.",
                    }
                )

        if (
            is_normal_name and norm_param == 2
        ):  # 0=Detect, 1=Enable, 2=Disable in Godot 4!
            findings.append(
                {
                    "severity": "warning",
                    "code": "normal_map_import_disabled",
                    "message": (
                        f"Normal-named texture '{path.name}' has compress/normal_map=2 (Disabled) "
                        "in .import; RGTC/BC5 normal compression and sRGB-disable may be bypassed."
                    ),
                }
            )

    decoded_ram = width * height * channels
    gpu_est = _compute_gpu_estimates(
        width, height, channels, mipmaps_enabled, active_gpu_fmt
    )

    return {
        "kind": "raster_texture",
        "format": fmt,
        "width": width,
        "height": height,
        "aspect_ratio": round(width / float(height), 4),
        "color_mode": mode,
        "channels": channels,
        "has_alpha": has_alpha,
        "is_power_of_two": pot,
        "import_settings": import_meta,
        "memory": {
            "disk_bytes": disk_bytes,
            "decoded_ram_bytes": decoded_ram,
            "decoded_ram_precision": "exact",
            "estimated_gpu_vram": gpu_est,
            "measured_hardware_vram_bytes": None,
        },
        "pixel_fingerprint": fingerprint,
        "findings": findings,
    }
