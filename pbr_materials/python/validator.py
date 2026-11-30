"""Color-space rules, technical PBR texture validation, and Godot 4 import guidance."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from pbr_materials.python.conventions import (
    SLOT_COLOR_SPACE,
    ColorSpacePolicy,
    DiscoveryResult,
    PbrMapSlot,
)
from pbr_materials.python.io_safety import (
    MemoryBudget,
    PbrToolkitError,
    compute_sha256,
    load_image_uint8,
    sanitize_display_path,
)
from pbr_materials.python.vram_estimator import (
    estimate_material_memory,
    estimate_texture_memory,
)


@dataclass(frozen=True)
class ValidationFinding:
    """Single validation diagnostic with explicit `error`, `warning`, or `info` severity."""

    severity: str  # "error" | "warning" | "info"
    code: str
    slot: str | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "slot": self.slot,
            "message": self.message,
        }


@dataclass(frozen=True)
class MaterialAnalysis:
    """Complete technical inspection report for a PBR material texture set."""

    material_name: str
    valid: bool
    error_count: int
    warning_count: int
    info_count: int
    findings: tuple[ValidationFinding, ...]
    textures: dict[str, dict[str, Any]]
    memory_estimate: dict[str, Any]
    godot_import_recommendations: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "material_name": self.material_name,
            "valid": self.valid,
            "counts": {
                "errors": self.error_count,
                "warnings": self.warning_count,
                "info": self.info_count,
            },
            "findings": [f.to_dict() for f in self.findings],
            "textures": self.textures,
            "memory_estimate": self.memory_estimate,
            "godot_import_recommendations": self.godot_import_recommendations,
        }


def _is_power_of_two(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def _build_godot_import_recommendation(
    slot: PbrMapSlot, has_alpha: bool
) -> dict[str, Any]:
    policy = SLOT_COLOR_SPACE[slot]
    if policy == ColorSpacePolicy.SRGB_COLOR:
        return {
            "color_space": "sRGB",
            "compress_normal_map": False,
            "mipmaps_generate": True,
            "alpha_used": has_alpha and slot == PbrMapSlot.ALBEDO,
            "godot_import_hint": (
                "Default import (Mipmaps=Enabled). Godot 4 has no sRGB import toggle: "
                "the material samples albedo/emission with source_color (sRGB decode)."
            ),
        }
    if policy == ColorSpacePolicy.TANGENT_NORMAL:
        return {
            "color_space": "Linear (Tangent Normal)",
            "compress_normal_map": True,
            "mipmaps_generate": True,
            "alpha_used": False,
            "godot_import_hint": (
                "Set compress/normal_map=Enable (RGTC/BC5 on desktop, EAC_RG11 on mobile "
                "targets); keep OpenGL +Y (or process/normal_map_invert_y for DirectX)."
            ),
        }
    return {
        "color_space": "Linear (Non-Color Data)",
        "compress_normal_map": False,
        "mipmaps_generate": True,
        "alpha_used": False,
        "godot_import_hint": (
            "Default import is linear: Godot 4 samples these maps without sRGB decode. "
            "Do not edit them as colour images (e.g. gamma-converting exports)."
        ),
    }


def _inspect_normal_map_array(
    arr: NDArray[np.uint8],
    slot_name: str,
    normal_convention: str | None,
    findings: list[ValidationFinding],
) -> dict[str, Any]:
    """Validate tangent-space normal vectors in chunks to bound transient memory."""
    rgb = arr[:, :, :3]
    h, w, _ = rgb.shape
    total_px = h * w
    neg_z_px = 0
    length_err_sum = 0.0
    chunk = 512

    for y0 in range(0, h, chunk):
        sub = rgb[y0 : min(h, y0 + chunk)].astype(np.float32) * (2.0 / 255.0) - 1.0
        norms = np.sqrt(np.sum(sub * sub, axis=2))
        neg_z_px += int(np.count_nonzero(sub[:, :, 2] <= 0.0))
        length_err_sum += float(np.sum(np.abs(norms - 1.0)))

    neg_z_ratio = neg_z_px / float(total_px)
    mean_len_dev = length_err_sum / float(total_px)

    if neg_z_ratio > 0.50:
        findings.append(
            ValidationFinding(
                severity="error",
                code="invalid_normal_z_hemisphere",
                slot=slot_name,
                message=(
                    f"Normal map has {neg_z_ratio * 100.0:.1f}% non-positive Z vectors (B <= 127); "
                    "data is not a valid tangent-space normal map."
                ),
            )
        )
    elif neg_z_ratio > 0.05:
        findings.append(
            ValidationFinding(
                severity="warning",
                code="elevated_negative_normal_z",
                slot=slot_name,
                message=(
                    f"Normal map contains {neg_z_ratio * 100.0:.1f}% non-positive Z vectors; "
                    "verify tangent-space bake."
                ),
            )
        )

    if mean_len_dev > 0.08:
        findings.append(
            ValidationFinding(
                severity="warning",
                code="unnormalized_normal_vectors",
                slot=slot_name,
                message=(
                    f"Normal vectors deviate from unit length (mean | ||n|| - 1 | = "
                    f"{mean_len_dev:.4f}); renormalization is recommended."
                ),
            )
        )

    if normal_convention == "directx":
        findings.append(
            ValidationFinding(
                severity="warning",
                code="directx_normal_map_detected",
                slot=slot_name,
                message=(
                    "DirectX (-Y) normal map convention detected; convert green channel to "
                    "OpenGL (+Y) before using in Godot 4."
                ),
            )
        )
    elif normal_convention in (None, "unknown"):
        findings.append(
            ValidationFinding(
                severity="info",
                code="unknown_normal_convention",
                slot=slot_name,
                message=(
                    "Normal map handedness (+Y OpenGL vs -Y DirectX) is not encoded in filename; "
                    "no automatic Y-flip will be applied without explicit confirmation."
                ),
            )
        )

    return {
        "negative_z_ratio": round(neg_z_ratio, 6),
        "mean_unit_length_deviation": round(mean_len_dev, 6),
        "normal_convention": normal_convention or "unknown",
    }


def _inspect_channel_statistics(
    arr: NDArray[np.uint8],
    slot: PbrMapSlot,
    has_alpha: bool,
    findings: list[ValidationFinding],
) -> dict[str, Any]:
    """Compute compact channel statistics and emit non-false-positive warnings/info."""
    slot_name = slot.value
    mins = [int(arr[:, :, c].min()) for c in range(arr.shape[2])]
    maxs = [int(arr[:, :, c].max()) for c in range(arr.shape[2])]
    means = [round(float(arr[:, :, c].mean()), 4) for c in range(arr.shape[2])]
    stds = [round(float(arr[:, :, c].std()), 4) for c in range(arr.shape[2])]

    # Unexpected alpha channel checks
    if has_alpha and arr.shape[2] == 4:
        alpha_min = mins[3]
        alpha_max = maxs[3]
        if slot not in (PbrMapSlot.ALBEDO, PbrMapSlot.OPACITY):
            findings.append(
                ValidationFinding(
                    severity="warning",
                    code="unexpected_alpha_channel",
                    slot=slot_name,
                    message=(
                        f"Slot '{slot_name}' carries a 4th alpha channel (range {alpha_min}..{alpha_max}) "
                        "which is ignored or increases VRAM cost."
                    ),
                )
            )
        elif slot == PbrMapSlot.ALBEDO and alpha_min == 255 and alpha_max == 255:
            findings.append(
                ValidationFinding(
                    severity="info",
                    code="redundant_opaque_alpha",
                    slot=slot_name,
                    message=(
                        "Albedo texture has a 4th alpha channel that is 100% opaque (255); "
                        "stripping alpha enables 4-bpp RGB compression."
                    ),
                )
            )

    # Constant channel checks -> informative note (NOT error, since e.g. uniform metallic=0 is valid!)
    if slot in (
        PbrMapSlot.ROUGHNESS,
        PbrMapSlot.GLOSSINESS,
        PbrMapSlot.METALLIC,
        PbrMapSlot.AO,
        PbrMapSlot.HEIGHT,
    ):
        if mins[0] == maxs[0]:
            findings.append(
                ValidationFinding(
                    severity="info",
                    code="constant_scalar_map",
                    slot=slot_name,
                    message=(
                        f"Map '{slot_name}' has a constant value ({mins[0]}/255); if intentional, "
                        "a scalar material parameter can replace this texture to save VRAM."
                    ),
                )
            )
        if arr.shape[2] >= 3 and (
            not np.array_equal(arr[:, :, 0], arr[:, :, 1])
            or not np.array_equal(arr[:, :, 0], arr[:, :, 2])
        ):
            findings.append(
                ValidationFinding(
                    severity="warning",
                    code="non_grayscale_scalar_map",
                    slot=slot_name,
                    message=(
                        f"Single-parameter map '{slot_name}' has differing R/G/B channels; "
                        "verify that a packed ORM/color texture was not misassigned."
                    ),
                )
            )

    if slot == PbrMapSlot.ALBEDO:
        lum_mean = (means[0] + means[1] + means[2]) / 3.0
        if lum_mean < 12.0 or lum_mean > 248.0:
            findings.append(
                ValidationFinding(
                    severity="info",
                    code="extreme_albedo_luminance",
                    slot=slot_name,
                    message=(
                        f"Albedo mean sRGB value ({lum_mean:.1f}/255) is outside typical PBR "
                        "reflectance range (~30..240 sRGB); verify lighting baked into albedo."
                    ),
                )
            )

    return {
        "channel_min": mins,
        "channel_max": maxs,
        "channel_mean": means,
        "channel_std": stds,
    }


def analyze_material_inputs(
    material_name: str,
    slot_paths: dict[PbrMapSlot, Path],
    normal_conventions: dict[PbrMapSlot, str | None] | None = None,
    discovery: DiscoveryResult | None = None,
    budget: MemoryBudget | None = None,
) -> MaterialAnalysis:
    """Validate all textures assigned to a PBR material set with strict memory budgeting."""
    active_budget = budget or MemoryBudget()
    active_budget.validate()

    findings: list[ValidationFinding] = []
    if discovery is not None:
        for amb_slot, files in discovery.ambiguous.items():
            findings.append(
                ValidationFinding(
                    severity="error",
                    code="ambiguous_texture_slot",
                    slot=amb_slot.value,
                    message=(
                        f"Ambiguous competing files for slot '{amb_slot.value}': "
                        f"{', '.join(files)}. Specify explicit mapping."
                    ),
                )
            )
        for comp_msg in discovery.competing_models:
            findings.append(
                ValidationFinding(
                    severity="error",
                    code="competing_material_workflow",
                    slot=None,
                    message=comp_msg,
                )
            )
        for unm in discovery.unmatched_files:
            findings.append(
                ValidationFinding(
                    severity="info",
                    code="unmatched_file_ignored",
                    slot=None,
                    message=f"Unmatched image file in directory was not auto-assigned: '{unm}'.",
                )
            )

    if not slot_paths and not any(f.severity == "error" for f in findings):
        findings.append(
            ValidationFinding(
                severity="error",
                code="empty_material_set",
                slot=None,
                message="No PBR textures were assigned to this material set.",
            )
        )

    if slot_paths and PbrMapSlot.ALBEDO not in slot_paths:
        findings.append(
            ValidationFinding(
                severity="warning",
                code="missing_albedo_map",
                slot="albedo",
                message="No albedo/basecolor texture assigned; material will use uniform base color.",
            )
        )

    textures_info: dict[str, dict[str, Any]] = {}
    import_recs: dict[str, dict[str, Any]] = {}
    tex_mem_list: list[dict[str, Any]] = []
    resolutions_seen: dict[tuple[int, int], list[str]] = {}
    cumulative_decode_bytes = 0
    norm_convs = normal_conventions or {}

    for slot, path in sorted(slot_paths.items(), key=lambda kv: kv[0].value):
        slot_name = slot.value
        try:
            raw_mode = None
            arr, header = load_image_uint8(
                path, target_mode=raw_mode, budget=active_budget
            )
            cumulative_decode_bytes += header.estimated_rgba_bytes
            if cumulative_decode_bytes > active_budget.max_working_set_bytes:
                findings.append(
                    ValidationFinding(
                        severity="error",
                        code="material_working_set_exceeded",
                        slot=slot_name,
                        message=(
                            f"Cumulative material working-set memory ({cumulative_decode_bytes} B) "
                            f"exceeds budget ({active_budget.max_working_set_bytes} B)."
                        ),
                    )
                )
                continue
        except PbrToolkitError as exc:
            findings.append(
                ValidationFinding(
                    severity="error",
                    code=exc.code,
                    slot=slot_name,
                    message=exc.message,
                )
            )
            continue

        res_key = (header.width, header.height)
        resolutions_seen.setdefault(res_key, []).append(slot_name)

        if not _is_power_of_two(header.width) or not _is_power_of_two(header.height):
            findings.append(
                ValidationFinding(
                    severity="warning",
                    code="non_power_of_two_resolution",
                    slot=slot_name,
                    message=(
                        f"Texture '{path.name}' ({header.width}x{header.height}) is not a power "
                        "of two; mipmap filtering or block alignment may be suboptimal."
                    ),
                )
            )

        if header.width != header.height:
            findings.append(
                ValidationFinding(
                    severity="info",
                    code="non_square_resolution",
                    slot=slot_name,
                    message=f"Texture '{path.name}' has non-square aspect ratio ({header.width}x{header.height}).",
                )
            )

        stats = _inspect_channel_statistics(arr, slot, header.has_alpha, findings)
        extra_meta: dict[str, Any] = {}

        if slot == PbrMapSlot.NORMAL:
            if header.channels < 3:
                findings.append(
                    ValidationFinding(
                        severity="error",
                        code="grayscale_normal_map",
                        slot=slot_name,
                        message=(
                            f"Normal map '{path.name}' has only {header.channels} channel(s); "
                            "tangent-space normal maps require at least 3 (RGB) channels."
                        ),
                    )
                )
            else:
                extra_meta["normal_validation"] = _inspect_normal_map_array(
                    arr, slot_name, norm_convs.get(slot), findings
                )

        if (
            slot in (PbrMapSlot.ORM, PbrMapSlot.ARM, PbrMapSlot.RMA, PbrMapSlot.MRA)
            and header.channels < 3
        ):
            findings.append(
                ValidationFinding(
                    severity="error",
                    code="invalid_packed_channel_count",
                    slot=slot_name,
                    message=(
                        f"Packed '{slot_name}' texture '{path.name}' requires >= 3 channels, "
                        f"got {header.channels}."
                    ),
                )
            )

        mem_est = estimate_texture_memory(
            width=header.width,
            height=header.height,
            channels=arr.shape[2],
            slot=slot,
            has_alpha=header.has_alpha,
            include_mipmaps=True,
            file_bytes=header.file_bytes,
        )
        tex_mem_list.append(mem_est)
        import_recs[slot_name] = _build_godot_import_recommendation(
            slot, header.has_alpha
        )

        textures_info[slot_name] = {
            "file": sanitize_display_path(path),
            "sha256": compute_sha256(path),
            "format": header.format_name,
            "mode": header.mode,
            "width": header.width,
            "height": header.height,
            "channels": header.channels,
            "has_alpha": header.has_alpha,
            "color_space_policy": SLOT_COLOR_SPACE[slot].value,
            "statistics": stats,
            "memory_estimate": mem_est,
            **extra_meta,
        }

    if len(resolutions_seen) > 1:
        desc = ", ".join(
            f"{w}x{h} ({'/'.join(s)})" for (w, h), s in resolutions_seen.items()
        )
        # Check if aspect ratios also conflict
        aspects = {round(w / float(h), 4) for (w, h) in resolutions_seen}
        sev = "error" if len(aspects) > 1 else "warning"
        findings.append(
            ValidationFinding(
                severity=sev,
                code="inconsistent_map_resolutions",
                slot=None,
                message=f"Material maps have differing resolutions: {desc}.",
            )
        )

    err_count = sum(1 for f in findings if f.severity == "error")
    warn_count = sum(1 for f in findings if f.severity == "warning")
    info_count = sum(1 for f in findings if f.severity == "info")

    return MaterialAnalysis(
        material_name=material_name,
        valid=err_count == 0,
        error_count=err_count,
        warning_count=warn_count,
        info_count=info_count,
        findings=tuple(findings),
        textures=textures_info,
        memory_estimate=estimate_material_memory(tex_mem_list),
        godot_import_recommendations=import_recs,
    )
