"""Elysium Godot Toolkit — Standalone PBR Material Toolkit."""

from __future__ import annotations

from pbr_materials.python.conventions import (
    PACKING_PRESETS,
    PbrMapSlot,
    discover_textures_in_directory,
)
from pbr_materials.python.io_safety import (
    MemoryBudget,
    PbrSecurityError,
    PbrValidationError,
)
from pbr_materials.python.processor import (
    convert_normal_map_handedness,
    extract_channel_from_image,
    invert_glossiness_to_roughness,
    pack_channels_to_image,
    prepare_material_set,
    resample_pbr_map,
)
from pbr_materials.python.provenance import AssetProvenance, build_provenance_record
from pbr_materials.python.validator import MaterialAnalysis, analyze_material_inputs
from pbr_materials.python.vram_estimator import (
    estimate_material_memory,
    estimate_texture_memory,
)

__all__ = [
    "PACKING_PRESETS",
    "AssetProvenance",
    "MaterialAnalysis",
    "MemoryBudget",
    "PbrMapSlot",
    "PbrSecurityError",
    "PbrValidationError",
    "analyze_material_inputs",
    "build_provenance_record",
    "convert_normal_map_handedness",
    "discover_textures_in_directory",
    "estimate_material_memory",
    "estimate_texture_memory",
    "extract_channel_from_image",
    "invert_glossiness_to_roughness",
    "pack_channels_to_image",
    "prepare_material_set",
    "resample_pbr_map",
]
