"""Channel packing, extraction, normal-map conversion, and color-space-aware resampling."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from pbr_materials.python.conventions import (
    DEFAULT_CHANNEL_VALUES_U8,
    PACKING_PRESETS,
    SLOT_COLOR_SPACE,
    ColorSpacePolicy,
    PbrMapSlot,
)
from pbr_materials.python.io_safety import (
    MemoryBudget,
    PbrValidationError,
    atomic_save_png,
    compute_sha256,
    load_image_uint8,
    prepare_safe_output_dir,
    require_int,
    sanitize_display_path,
    sanitize_identifier,
)

SUPPORTED_TARGET_RESOLUTIONS: frozenset[int] = frozenset({512, 1024, 2048, 4096})
CHANNEL_INDEX_BY_NAME: dict[str, int] = {"r": 0, "g": 1, "b": 2, "a": 3}


def _build_srgb_to_linear_lut() -> NDArray[np.float32]:
    u = np.arange(256, dtype=np.float64) / 255.0
    lin = np.where(u <= 0.04045, u / 12.92, ((u + 0.055) / 1.055) ** 2.4)
    return lin.astype(np.float32)


_SRGB_TO_LINEAR_LUT: NDArray[np.float32] = _build_srgb_to_linear_lut()


def _linear_to_srgb_u8_chunked(
    linear_arr: NDArray[np.float32], chunk_rows: int = 512
) -> NDArray[np.uint8]:
    """Encode linear `[0.0, 1.0]` `float32` image to `uint8` sRGB in row chunks."""
    out = np.empty(linear_arr.shape, dtype=np.uint8)
    h = linear_arr.shape[0]
    for y0 in range(0, h, chunk_rows):
        y1 = min(h, y0 + chunk_rows)
        c = np.clip(linear_arr[y0:y1], 0.0, 1.0)
        srgb = np.where(
            c <= 0.0031308,
            c * 12.92,
            1.055 * np.power(np.maximum(c, 0.0031308), 1.0 / 2.4) - 0.055,
        )
        out[y0:y1] = np.clip(np.round(srgb * 255.0), 0.0, 255.0).astype(np.uint8)
    return out


def _extract_grayscale_u8(
    arr: NDArray[np.uint8], source_channel: int = 0
) -> NDArray[np.uint8]:
    if arr.ndim == 2:
        return arr
    ch = require_int(
        source_channel, "source_channel", min_val=0, max_val=arr.shape[2] - 1
    )
    return arr[:, :, ch].copy()


def invert_glossiness_to_roughness(
    gloss_arr: NDArray[np.uint8], source_channel: int = 0
) -> NDArray[np.uint8]:
    """Invert linear glossiness/smoothness `[0..255]` to linear roughness (`255 - gloss`)."""
    gray = _extract_grayscale_u8(gloss_arr, source_channel=source_channel)
    return (255 - gray).astype(np.uint8)


def extract_channel_from_image(
    packed_arr: NDArray[np.uint8],
    channel: str | int,
    preset: str | None = None,
) -> NDArray[np.uint8]:
    """Extract a single channel (`0..3`, `'r'|'g'|'b'|'a'`, or semantic role via `preset`)."""
    if packed_arr.ndim == 2:
        if channel in (0, "r", "gray"):
            return packed_arr.copy()
        raise PbrValidationError(
            "invalid_channel", "Cannot extract RGB/A channel from single-channel image."
        )

    idx: int
    if isinstance(channel, int) and not isinstance(channel, bool):
        idx = channel
    elif isinstance(channel, str):
        key = channel.strip().lower()
        if preset is not None and key in ("ao", "roughness", "metallic"):
            p_key = preset.strip().lower()
            if p_key not in PACKING_PRESETS:
                raise PbrValidationError(
                    "unknown_preset", f"Unknown packing preset: '{preset}'."
                )
            roles = PACKING_PRESETS[p_key]
            idx = roles.index(key)
        elif key in CHANNEL_INDEX_BY_NAME:
            idx = CHANNEL_INDEX_BY_NAME[key]
        else:
            raise PbrValidationError(
                "invalid_channel", f"Unsupported channel selector: '{channel}'."
            )
    else:
        raise PbrValidationError(
            "invalid_channel", f"Invalid channel selector: {channel!r}."
        )

    if not 0 <= idx < packed_arr.shape[2]:
        raise PbrValidationError(
            "channel_out_of_bounds",
            f"Channel index {idx} out of bounds for {packed_arr.shape[2]}-channel image.",
        )
    return packed_arr[:, :, idx].copy()


def pack_channels_to_image(
    ao: NDArray[np.uint8] | None = None,
    roughness: NDArray[np.uint8] | None = None,
    metallic: NDArray[np.uint8] | None = None,
    preset: str = "orm",
    dimensions: tuple[int, int] | None = None,
    default_values_u8: dict[str, int] | None = None,
) -> tuple[NDArray[np.uint8], list[str]]:
    """Pack `ao`, `roughness`, and `metallic` maps according to `preset` (`orm` = R:AO, G:Rough, B:Metal)."""
    p_key = preset.strip().lower()
    if p_key not in PACKING_PRESETS:
        raise PbrValidationError(
            "unknown_preset",
            f"Unsupported packing preset '{preset}'; choose from {sorted(PACKING_PRESETS)}.",
        )

    defaults = dict(DEFAULT_CHANNEL_VALUES_U8)
    if default_values_u8:
        for role, val in default_values_u8.items():
            defaults[role] = require_int(val, f"default_{role}", min_val=0, max_val=255)

    role_inputs: dict[str, NDArray[np.uint8] | None] = {
        "ao": ao,
        "roughness": roughness,
        "metallic": metallic,
    }
    inferred_shape: tuple[int, int] | None = (
        (dimensions[1], dimensions[0]) if dimensions is not None else None
    )
    extracted: dict[str, NDArray[np.uint8]] = {}
    audit_notes: list[str] = []

    for role, arr in role_inputs.items():
        if arr is None:
            continue
        plane = _extract_grayscale_u8(arr, 0)
        if inferred_shape is None:
            inferred_shape = (plane.shape[0], plane.shape[1])
        elif (plane.shape[0], plane.shape[1]) != inferred_shape:
            raise PbrValidationError(
                "mismatched_channel_dimensions",
                f"Cannot pack '{role}' ({plane.shape[1]}x{plane.shape[0]}) with target "
                f"({inferred_shape[1]}x{inferred_shape[0]}) without explicit resampling.",
            )
        extracted[role] = plane

    if inferred_shape is None:
        raise PbrValidationError(
            "empty_pack_inputs",
            "At least one input map or explicit dimensions must be provided to pack channels.",
        )

    h, w = inferred_shape
    roles_order = PACKING_PRESETS[p_key]
    out = np.empty((h, w, 3), dtype=np.uint8)
    for ch_idx, role in enumerate(roles_order):
        if role in extracted:
            out[:, :, ch_idx] = extracted[role]
        else:
            fill_val = defaults[role]
            out[:, :, ch_idx] = fill_val
            audit_notes.append(
                f"Omitted optional '{role}' channel filled with documented default {fill_val}/255 "
                f"({fill_val / 255.0:.3f})."
            )
    audit_notes.append(
        f"Packed channels using '{p_key.upper()}' convention "
        f"(R={roles_order[0]}, G={roles_order[1]}, B={roles_order[2]})."
    )
    return out, audit_notes


def convert_packed_preset(
    packed_arr: NDArray[np.uint8],
    source_preset: str,
    target_preset: str = "orm",
) -> tuple[NDArray[np.uint8], str]:
    """Permute RGB channels losslessly between documented packing schemas (e.g. `rma -> orm`)."""
    src_k = source_preset.strip().lower()
    dst_k = target_preset.strip().lower()
    if src_k not in PACKING_PRESETS or dst_k not in PACKING_PRESETS:
        raise PbrValidationError(
            "unknown_preset",
            f"Unsupported preset conversion '{source_preset}' -> '{target_preset}'.",
        )
    if packed_arr.ndim != 3 or packed_arr.shape[2] < 3:
        raise PbrValidationError(
            "invalid_packed_channel_count",
            "Packed preset conversion requires >= 3 channels.",
        )
    src_roles = PACKING_PRESETS[src_k]
    dst_roles = PACKING_PRESETS[dst_k]
    out = np.empty((packed_arr.shape[0], packed_arr.shape[1], 3), dtype=np.uint8)
    for dst_idx, role in enumerate(dst_roles):
        src_idx = src_roles.index(role)
        out[:, :, dst_idx] = packed_arr[:, :, src_idx]
    note = f"Converted packed texture preset '{src_k.upper()}' -> '{dst_k.upper()}'."
    return out, note


def renormalize_normal_map(
    normal_arr: NDArray[np.uint8], chunk_rows: int = 512
) -> NDArray[np.uint8]:
    """Renormalize tangent-space XYZ vectors to unit length `||n||_2 = 1` in row chunks."""
    if normal_arr.ndim != 3 or normal_arr.shape[2] < 3:
        raise PbrValidationError(
            "grayscale_normal_map", "Normal map renormalization requires >= 3 channels."
        )
    h, w, c = normal_arr.shape
    out = np.empty((h, w, 3), dtype=np.uint8)
    for y0 in range(0, h, chunk_rows):
        y1 = min(h, y0 + chunk_rows)
        vec = normal_arr[y0:y1, :, :3].astype(np.float32) * (2.0 / 255.0) - 1.0
        lengths = np.sqrt(np.sum(vec * vec, axis=2, keepdims=True))
        degenerate = lengths < 1e-6
        safe_len = np.where(degenerate, 1.0, lengths)
        unit = vec / safe_len
        unit = np.where(
            degenerate, np.array([[[0.0, 0.0, 1.0]]], dtype=np.float32), unit
        )
        out[y0:y1] = np.clip(np.round((unit * 0.5 + 0.5) * 255.0), 0.0, 255.0).astype(
            np.uint8
        )
    if c == 4:
        alpha = normal_arr[:, :, 3:4].copy()
        return np.concatenate((out, alpha), axis=2)
    return out


def convert_normal_map_handedness(
    normal_arr: NDArray[np.uint8],
    source_convention: str,
    target_convention: str = "opengl",
    renormalize: bool = False,
    chunk_rows: int = 512,
) -> tuple[NDArray[np.uint8], str]:
    """Explicitly convert normal-map handedness (`directx` -Y <-> `opengl` +Y).

    Refuses to modify `"unknown"` conventions fail-closed.
    """
    src = source_convention.strip().lower()
    dst = target_convention.strip().lower()
    if src not in ("opengl", "directx"):
        raise PbrValidationError(
            "unknown_normal_convention",
            f"Refusing automatic normal conversion for source_convention='{source_convention}'; "
            "explicitly specify 'directx' or 'opengl'.",
        )
    if dst not in ("opengl", "directx"):
        raise PbrValidationError(
            "invalid_target_convention",
            f"Unsupported target normal convention '{target_convention}'.",
        )
    if normal_arr.ndim != 3 or normal_arr.shape[2] < 3:
        raise PbrValidationError(
            "grayscale_normal_map", "Normal map conversion requires >= 3 channels."
        )

    out = normal_arr.copy()
    if src != dst:
        out[:, :, 1] = (255 - out[:, :, 1]).astype(np.uint8)
        action = f"Inverted normal green channel ({src} -> {dst})."
    else:
        action = f"Normal map already in '{dst}' convention (no Y-inversion needed)."

    if renormalize:
        out = renormalize_normal_map(out, chunk_rows=chunk_rows)
        action += " Renormalized tangent vectors to unit length."
    return out, action


def _resize_float32_plane(
    plane: NDArray[np.float32], target_w: int, target_h: int
) -> NDArray[np.float32]:
    """Resize a 2D `float32` plane with high-quality area/bicubic filtering via Pillow `'F'` mode."""
    pil_f = Image.fromarray(plane, mode="F")
    # BOX / BILINEAR / BICUBIC: BICUBIC with clamping or BOX for exact area downsampling.
    # Pillow's Resampling.BOX performs exact area-averaging for downsampling without ringing overshoot!
    src_w, src_h = pil_f.size
    resample_filter = (
        Image.Resampling.BOX
        if (target_w <= src_w and target_h <= src_h)
        else Image.Resampling.BILINEAR
    )
    resized = pil_f.resize((target_w, target_h), resample=resample_filter)
    return np.asarray(resized, dtype=np.float32)


def resample_pbr_map(
    arr: NDArray[np.uint8],
    slot: PbrMapSlot,
    target_max_dim: int,
    allow_upscale: bool = False,
    chunk_rows: int = 512,
) -> tuple[NDArray[np.uint8], str]:
    """Resample a PBR map respecting its physical domain (sRGB color, linear scalar, or 3D normal)."""
    req_dim = require_int(target_max_dim, "target_max_dim", min_val=16, max_val=8192)
    h, w = arr.shape[0], arr.shape[1]
    cur_max = max(w, h)

    if cur_max == req_dim:
        if slot == PbrMapSlot.NORMAL:
            return renormalize_normal_map(arr, chunk_rows=chunk_rows), (
                f"Kept native {w}x{h} resolution and renormalized normal vectors."
            )
        return arr.copy(), f"Kept native {w}x{h} resolution."

    if req_dim > cur_max and not allow_upscale:
        raise PbrValidationError(
            "upscale_prohibited",
            f"Refusing to upscale '{slot.value}' from {w}x{h} to {req_dim}px without "
            "explicit allow_upscale=True (--allow-upscale).",
        )

    scale = req_dim / float(cur_max)
    target_w = max(1, round(w * scale))
    target_h = max(1, round(h * scale))
    policy = SLOT_COLOR_SPACE[slot]

    if policy == ColorSpacePolicy.SRGB_COLOR:
        # Decode sRGB -> linear light, premultiply by linear alpha if RGBA to avoid dark fringes,
        # area-resample in linear light, unpremultiply, and re-encode to sRGB!
        if arr.ndim == 2:
            lin = _SRGB_TO_LINEAR_LUT[arr]
            res_lin = _resize_float32_plane(lin, target_w, target_h)
            return _linear_to_srgb_u8_chunked(res_lin, chunk_rows), (
                f"Resampled '{slot.value}' {w}x{h} -> {target_w}x{target_h} in linearized sRGB."
            )

        # Linearize one channel at a time so only one full-size float32 plane is alive.
        has_a = arr.shape[2] == 4
        if has_a:
            alpha_f = arr[:, :, 3].astype(np.float32) / 255.0
            res_a = np.clip(
                _resize_float32_plane(alpha_f, target_w, target_h), 0.0, 1.0
            )
            res_rgb = np.empty((target_h, target_w, 3), dtype=np.float32)
            for ch in range(3):
                premult = _SRGB_TO_LINEAR_LUT[arr[:, :, ch]] * alpha_f
                r_pre = _resize_float32_plane(premult, target_w, target_h)
                res_rgb[:, :, ch] = np.where(
                    res_a > 1e-6, r_pre / np.maximum(res_a, 1e-6), 0.0
                )
            srgb_u8 = _linear_to_srgb_u8_chunked(res_rgb, chunk_rows)
            alpha_u8 = np.clip(np.round(res_a * 255.0), 0.0, 255.0).astype(np.uint8)[
                :, :, None
            ]
            return np.concatenate((srgb_u8, alpha_u8), axis=2), (
                f"Resampled '{slot.value}' {w}x{h} -> {target_w}x{target_h} in alpha-premultiplied "
                "linearized sRGB."
            )

        res_rgb_no_a = np.empty((target_h, target_w, 3), dtype=np.float32)
        for ch in range(3):
            res_rgb_no_a[:, :, ch] = _resize_float32_plane(
                _SRGB_TO_LINEAR_LUT[arr[:, :, ch]], target_w, target_h
            )
        return _linear_to_srgb_u8_chunked(res_rgb_no_a, chunk_rows), (
            f"Resampled '{slot.value}' {w}x{h} -> {target_w}x{target_h} in linearized sRGB."
        )

    if policy == ColorSpacePolicy.TANGENT_NORMAL:
        if arr.ndim != 3 or arr.shape[2] < 3:
            raise PbrValidationError(
                "grayscale_normal_map", "Normal map resampling requires >= 3 channels."
            )
        vec_out = np.empty((target_h, target_w, 3), dtype=np.float32)
        for ch in range(3):
            component = arr[:, :, ch].astype(np.float32) * (2.0 / 255.0) - 1.0
            vec_out[:, :, ch] = _resize_float32_plane(component, target_w, target_h)
        lengths = np.sqrt(np.sum(vec_out * vec_out, axis=2, keepdims=True))
        degenerate = lengths < 1e-6
        unit = np.where(
            degenerate,
            np.array([[[0.0, 0.0, 1.0]]], dtype=np.float32),
            vec_out / np.where(degenerate, 1.0, lengths),
        )
        norm_u8 = np.clip(np.round((unit * 0.5 + 0.5) * 255.0), 0.0, 255.0).astype(
            np.uint8
        )
        return norm_u8, (
            f"Resampled '{slot.value}' {w}x{h} -> {target_w}x{target_h} in 3D tangent vector "
            "space and renormalized unit vectors."
        )

    # Linear scalar or linear packed channels (Roughness, Metallic, AO, Height, Opacity, ORM)
    if arr.ndim == 2:
        lin_s = arr.astype(np.float32) / 255.0
        res_s = np.clip(_resize_float32_plane(lin_s, target_w, target_h), 0.0, 1.0)
        return np.clip(np.round(res_s * 255.0), 0.0, 255.0).astype(np.uint8), (
            f"Resampled '{slot.value}' {w}x{h} -> {target_w}x{target_h} in linear scalar space."
        )

    ch_count = arr.shape[2]
    out_lin = np.empty((target_h, target_w, ch_count), dtype=np.uint8)
    for ch in range(ch_count):
        plane_f = arr[:, :, ch].astype(np.float32) / 255.0
        res_f = np.clip(_resize_float32_plane(plane_f, target_w, target_h), 0.0, 1.0)
        out_lin[:, :, ch] = np.clip(np.round(res_f * 255.0), 0.0, 255.0).astype(
            np.uint8
        )
    return out_lin, (
        f"Resampled '{slot.value}' {w}x{h} -> {target_w}x{target_h} in linear channel space."
    )


def prepare_material_set(
    material_name: str,
    slot_paths: dict[PbrMapSlot, Path],
    output_dir: Path,
    source_dirs: list[Path] | tuple[Path, ...] = (),
    normal_convention: str | None = None,
    target_resolution: int | None = None,
    allow_upscale: bool = False,
    pack_orm: bool = True,
    overwrite: bool = False,
    budget: MemoryBudget | None = None,
    scalar_parameters: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Prepare a complete Godot-ready PBR texture set into a separate safe output directory.

    `scalar_parameters` may hold validated `metallic` / `roughness` values in `[0, 1]`.
    `ORMMaterial3D` ignores these scalars and reads both values from the ORM texture only,
    so a scalar is baked into the ORM channel when no per-texel map exists for it, and
    reported as not applied when a map (or a pre-packed ORM texture) already defines it.
    """
    safe_name = sanitize_identifier(material_name, "material_name")
    active_budget = budget or MemoryBudget()
    active_budget.validate()
    if (
        target_resolution is not None
        and target_resolution not in SUPPORTED_TARGET_RESOLUTIONS
    ):
        raise PbrValidationError(
            "unsupported_target_resolution",
            f"target_resolution must be one of {sorted(SUPPORTED_TARGET_RESOLUTIONS)}, "
            f"got {target_resolution}.",
        )

    inferred_src_dirs = list(source_dirs) + [p.parent for p in slot_paths.values()]
    out_resolved = prepare_safe_output_dir(
        output_dir, source_dirs=inferred_src_dirs, overwrite=overwrite
    )
    tex_out_dir = out_resolved / "textures"
    tex_out_dir.mkdir(parents=True, exist_ok=True)

    loaded: dict[PbrMapSlot, NDArray[np.uint8]] = {}
    transformations: list[str] = []
    input_records: list[dict[str, Any]] = []

    for slot, src_path in sorted(slot_paths.items(), key=lambda kv: kv[0].value):
        arr, hdr = load_image_uint8(src_path, budget=active_budget)
        input_records.append(
            {
                "slot": slot.value,
                "file": sanitize_display_path(src_path),
                "sha256": compute_sha256(src_path),
                "bytes": hdr.file_bytes,
                "width": hdr.width,
                "height": hdr.height,
            }
        )
        if target_resolution is not None:
            arr, note = resample_pbr_map(
                arr,
                slot=slot,
                target_max_dim=target_resolution,
                allow_upscale=allow_upscale,
                chunk_rows=active_budget.chunk_rows,
            )
            transformations.append(note)
        loaded[slot] = arr

    # Handle Glossiness -> Roughness conversion if glossiness provided without roughness
    if PbrMapSlot.GLOSSINESS in loaded and PbrMapSlot.ROUGHNESS not in loaded:
        loaded[PbrMapSlot.ROUGHNESS] = invert_glossiness_to_roughness(
            loaded.pop(PbrMapSlot.GLOSSINESS)
        )
        transformations.append(
            "Inverted linear glossiness map to roughness (255 - gloss)."
        )

    # Handle alternate packed presets (ARM, RMA, MRA) -> canonical Godot ORM
    for alt_slot in (PbrMapSlot.ARM, PbrMapSlot.RMA, PbrMapSlot.MRA):
        if alt_slot in loaded and PbrMapSlot.ORM not in loaded:
            orm_arr, conv_note = convert_packed_preset(
                loaded.pop(alt_slot), alt_slot.value, "orm"
            )
            loaded[PbrMapSlot.ORM] = orm_arr
            transformations.append(conv_note)

    # Handle explicit DirectX -> OpenGL normal conversion (never guess unknown!)
    if PbrMapSlot.NORMAL in loaded:
        if normal_convention in ("directx", "opengl"):
            conv_norm, norm_note = convert_normal_map_handedness(
                loaded[PbrMapSlot.NORMAL],
                source_convention=normal_convention,
                target_convention="opengl",
                renormalize=True,
                chunk_rows=active_budget.chunk_rows,
            )
            loaded[PbrMapSlot.NORMAL] = conv_norm
            transformations.append(norm_note)
        else:
            transformations.append(
                "Preserved normal map green channel as-is (source convention not explicitly "
                "declared as 'directx')."
            )

    # Merge separate Opacity map into Albedo alpha if present
    has_transparency = False
    if PbrMapSlot.OPACITY in loaded:
        op_gray = _extract_grayscale_u8(loaded.pop(PbrMapSlot.OPACITY), 0)
        if PbrMapSlot.ALBEDO in loaded:
            alb = loaded[PbrMapSlot.ALBEDO]
            if (alb.shape[0], alb.shape[1]) != (op_gray.shape[0], op_gray.shape[1]):
                raise PbrValidationError(
                    "mismatched_channel_dimensions",
                    "Albedo and Opacity maps must share dimensions to merge alpha.",
                )
            loaded[PbrMapSlot.ALBEDO] = np.concatenate(
                (alb[:, :, :3], op_gray[:, :, None]), axis=2
            )
            transformations.append(
                "Merged linear opacity map into albedo alpha channel."
            )
            has_transparency = bool(np.any(op_gray < 255))
        else:
            rgba_white = np.full(
                (op_gray.shape[0], op_gray.shape[1], 4), 255, dtype=np.uint8
            )
            rgba_white[:, :, 3] = op_gray
            loaded[PbrMapSlot.ALBEDO] = rgba_white
            transformations.append(
                "Created white albedo with merged opacity alpha channel."
            )
            has_transparency = bool(np.any(op_gray < 255))
    elif PbrMapSlot.ALBEDO in loaded and loaded[PbrMapSlot.ALBEDO].shape[2] == 4:
        alpha_plane = loaded[PbrMapSlot.ALBEDO][:, :, 3]
        if bool(np.all(alpha_plane == 255)):
            loaded[PbrMapSlot.ALBEDO] = loaded[PbrMapSlot.ALBEDO][:, :, :3].copy()
            transformations.append(
                "Stripped redundant 100%-opaque alpha channel from albedo."
            )
        else:
            has_transparency = True

    # Pack separate AO / Roughness / Metallic into ORM when requested
    scalars = scalar_parameters or {}
    baked_scalars: set[str] = set()
    if pack_orm and PbrMapSlot.ORM not in loaded:
        has_any_arm = any(
            s in loaded
            for s in (PbrMapSlot.AO, PbrMapSlot.ROUGHNESS, PbrMapSlot.METALLIC)
        )
        if has_any_arm:
            fill_values: dict[str, int] = {}
            for role, role_slot in (
                ("roughness", PbrMapSlot.ROUGHNESS),
                ("metallic", PbrMapSlot.METALLIC),
            ):
                if role in scalars and role_slot not in loaded:
                    fill_values[role] = round(scalars[role] * 255.0)
                    baked_scalars.add(role)
            orm_packed, pack_notes = pack_channels_to_image(
                ao=loaded.pop(PbrMapSlot.AO, None),
                roughness=loaded.pop(PbrMapSlot.ROUGHNESS, None),
                metallic=loaded.pop(PbrMapSlot.METALLIC, None),
                preset="orm",
                default_values_u8=fill_values or None,
            )
            loaded[PbrMapSlot.ORM] = orm_packed
            transformations.extend(pack_notes)
            for role in sorted(baked_scalars):
                transformations.append(
                    f"Baked scalar parameter '{role}'={scalars[role]} into the ORM channel "
                    "(ORMMaterial3D ignores scalar metallic/roughness)."
                )

    if PbrMapSlot.ORM in loaded:
        for role in ("metallic", "roughness"):
            if role in scalars and role not in baked_scalars:
                transformations.append(
                    f"Scalar parameter '{role}'={scalars[role]} not applied: ORMMaterial3D "
                    f"reads {role} only from the ORM texture, which already defines it."
                )

    output_textures: dict[str, str] = {}
    generated_records: list[dict[str, Any]] = []
    for slot, arr_out in sorted(loaded.items(), key=lambda kv: kv[0].value):
        save_arr = (
            _extract_grayscale_u8(arr_out, 0)
            if slot
            in (
                PbrMapSlot.ROUGHNESS,
                PbrMapSlot.METALLIC,
                PbrMapSlot.AO,
                PbrMapSlot.HEIGHT,
            )
            else arr_out
        )
        suffix = (
            "nor_gl"
            if (
                slot == PbrMapSlot.NORMAL and normal_convention in ("directx", "opengl")
            )
            else slot.value
        )
        out_filename = f"{safe_name}_{suffix}.png"
        out_file = tex_out_dir / out_filename
        atomic_save_png(out_file, save_arr)
        rel_tex = f"textures/{out_filename}"
        output_textures[slot.value] = rel_tex
        generated_records.append(
            {
                "slot": slot.value,
                "relative_path": rel_tex,
                "sha256": compute_sha256(out_file),
                "bytes": out_file.stat().st_size,
                "width": int(save_arr.shape[1]),
                "height": int(save_arr.shape[0]),
                "channels": 1 if save_arr.ndim == 2 else int(save_arr.shape[2]),
            }
        )

    return {
        "material_name": safe_name,
        "material_type": "ORMMaterial3D"
        if "orm" in output_textures
        else "StandardMaterial3D",
        "has_transparency": has_transparency,
        "textures": output_textures,
        "input_files": input_records,
        "generated_files": generated_records,
        "transformations": transformations,
    }
