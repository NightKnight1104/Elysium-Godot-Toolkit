"""PBR texture slot conventions, suffix discovery, ambiguity detection, and packing presets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from pbr_materials.python.io_safety import (
    SUPPORTED_EXTENSIONS,
    PbrValidationError,
    reject_symlinks_in_chain,
)


class PbrMapSlot(str, Enum):
    """Canonical PBR texture slots supported by the toolkit."""

    ALBEDO = "albedo"
    NORMAL = "normal"
    ROUGHNESS = "roughness"
    GLOSSINESS = "glossiness"
    METALLIC = "metallic"
    AO = "ao"
    HEIGHT = "height"
    EMISSION = "emission"
    OPACITY = "opacity"
    ORM = "orm"  # R=AO, G=Roughness, B=Metallic (Godot 4 ORMMaterial3D native)
    ARM = "arm"  # R=AO, G=Roughness, B=Metallic (PolyHaven/Blender alias for ORM)
    RMA = "rma"  # R=Roughness, G=Metallic, B=AO (Unreal/common alternative)
    MRA = "mra"  # R=Metallic, G=Roughness, B=AO


class ColorSpacePolicy(str, Enum):
    """Required color-space / data interpretation per PBR slot."""

    SRGB_COLOR = "srgb_color"
    LINEAR_SCALAR = "linear_scalar"
    LINEAR_PACKED = "linear_packed"
    TANGENT_NORMAL = "tangent_normal"
    LINEAR_MASK = "linear_mask"


SLOT_COLOR_SPACE: dict[PbrMapSlot, ColorSpacePolicy] = {
    PbrMapSlot.ALBEDO: ColorSpacePolicy.SRGB_COLOR,
    PbrMapSlot.EMISSION: ColorSpacePolicy.SRGB_COLOR,
    PbrMapSlot.NORMAL: ColorSpacePolicy.TANGENT_NORMAL,
    PbrMapSlot.ROUGHNESS: ColorSpacePolicy.LINEAR_SCALAR,
    PbrMapSlot.GLOSSINESS: ColorSpacePolicy.LINEAR_SCALAR,
    PbrMapSlot.METALLIC: ColorSpacePolicy.LINEAR_SCALAR,
    PbrMapSlot.AO: ColorSpacePolicy.LINEAR_SCALAR,
    PbrMapSlot.HEIGHT: ColorSpacePolicy.LINEAR_SCALAR,
    PbrMapSlot.OPACITY: ColorSpacePolicy.LINEAR_MASK,
    PbrMapSlot.ORM: ColorSpacePolicy.LINEAR_PACKED,
    PbrMapSlot.ARM: ColorSpacePolicy.LINEAR_PACKED,
    PbrMapSlot.RMA: ColorSpacePolicy.LINEAR_PACKED,
    PbrMapSlot.MRA: ColorSpacePolicy.LINEAR_PACKED,
}

# Documented default scalar values (in 0..255 uint8) when optional channels are omitted during packing:
# - Ambient Occlusion = 255 (1.0 = unoccluded white, neutral in multiplicative AO)
# - Roughness         = 255 (1.0 = rough dielectric fallback; multiplied by material scalar)
# - Metallic          = 0   (0.0 = non-metallic dielectric default)
DEFAULT_CHANNEL_VALUES_U8: dict[str, int] = {
    "ao": 255,
    "roughness": 255,
    "metallic": 0,
}

# Packing presets mapping (R, G, B) channel roles:
PACKING_PRESETS: dict[str, tuple[str, str, str]] = {
    "orm": ("ao", "roughness", "metallic"),
    "arm": ("ao", "roughness", "metallic"),
    "rma": ("roughness", "metallic", "ao"),
    "mra": ("metallic", "roughness", "ao"),
}

# Ordered longest-token-first suffix rules; returns (slot, detected_normal_convention | None).
_SUFFIX_RULES: tuple[tuple[tuple[str, ...], PbrMapSlot, str | None], ...] = (
    (
        ("_nor_gl", "_normal_gl", "_normal_opengl", "_nrm_gl", "-nor_gl"),
        PbrMapSlot.NORMAL,
        "opengl",
    ),
    (
        ("_nor_dx", "_normal_dx", "_normal_directx", "_nrm_dx", "-nor_dx"),
        PbrMapSlot.NORMAL,
        "directx",
    ),
    (
        ("_basecolor", "_base_color", "_albedo", "_diffuse", "_color", "_col", "_diff"),
        PbrMapSlot.ALBEDO,
        None,
    ),
    (("_normal", "_norm", "_nrm", "_nor"), PbrMapSlot.NORMAL, "unknown"),
    (("_roughness", "_rough", "_rgh"), PbrMapSlot.ROUGHNESS, None),
    (("_glossiness", "_gloss", "_gls", "_smoothness"), PbrMapSlot.GLOSSINESS, None),
    (("_metallic", "_metalness", "_metal", "_met", "_mtl"), PbrMapSlot.METALLIC, None),
    (
        ("_ambientocclusion", "_ambient_occlusion", "_occlusion", "_ao"),
        PbrMapSlot.AO,
        None,
    ),
    (
        ("_displacement", "_heightmap", "_height", "_disp", "_bump"),
        PbrMapSlot.HEIGHT,
        None,
    ),
    (("_emissive", "_emission", "_emit"), PbrMapSlot.EMISSION, None),
    (("_opacity", "_alpha", "_mask"), PbrMapSlot.OPACITY, None),
    (("_orm",), PbrMapSlot.ORM, None),
    (("_arm",), PbrMapSlot.ARM, None),
    (("_rma",), PbrMapSlot.RMA, None),
    (("_mra",), PbrMapSlot.MRA, None),
)

_TRAILING_RESOLUTION_RE = re.compile(
    r"(?:[_-](?:1k|2k|4k|8k|512|1024|2048|4096|8192))$", re.IGNORECASE
)


@dataclass(frozen=True)
class DiscoveredTexture:
    """Single file matched (or unmatched) during directory or filename inspection."""

    filename: str
    slot: PbrMapSlot | None
    normal_convention: str | None  # "opengl", "directx", "unknown", or None
    matched_suffix: str | None


@dataclass(frozen=True)
class DiscoveryResult:
    """Outcome of automatic filename-convention discovery, including explicit ambiguities."""

    material_prefix: str
    assigned: dict[PbrMapSlot, DiscoveredTexture]
    ambiguous: dict[PbrMapSlot, tuple[str, ...]]
    unmatched_files: tuple[str, ...]
    competing_models: tuple[str, ...]

    @property
    def has_ambiguities(self) -> bool:
        return bool(self.ambiguous) or bool(self.competing_models)

    def to_dict(self) -> dict[str, Any]:
        return {
            "material_prefix": self.material_prefix,
            "assigned": {
                slot.value: {
                    "filename": tex.filename,
                    "normal_convention": tex.normal_convention,
                    "matched_suffix": tex.matched_suffix,
                }
                for slot, tex in sorted(
                    self.assigned.items(), key=lambda kv: kv[0].value
                )
            },
            "ambiguous": {k.value: list(v) for k, v in self.ambiguous.items()},
            "competing_models": list(self.competing_models),
            "unmatched_files": list(self.unmatched_files),
        }


def classify_texture_filename(
    filename: str,
) -> tuple[PbrMapSlot | None, str | None, str | None, str]:
    """Return `(slot, normal_convention, matched_suffix, stem_prefix)` for `filename`."""
    p = Path(filename)
    if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return None, None, None, p.stem

    stem = p.stem
    normalized = _TRAILING_RESOLUTION_RE.sub("", stem)
    lower = normalized.lower()

    for suffixes, slot, norm_conv in _SUFFIX_RULES:
        for suf in suffixes:
            if lower.endswith(suf) and len(lower) > len(suf):
                prefix = normalized[: len(normalized) - len(suf)].rstrip("_-.")
                return slot, norm_conv, suf, prefix
            # Also support bare slot filenames like `albedo.png` or `nor_gl.png`
            bare = suf.lstrip("_-")
            if lower == bare:
                return slot, norm_conv, suf, "material"

    return None, None, None, normalized


def discover_textures_in_directory(
    directory: Path,
    material_prefix: str | None = None,
) -> DiscoveryResult:
    """Scan `directory` (non-recursively, rejecting symlinks) and classify PBR textures fail-closed."""
    reject_symlinks_in_chain(directory)
    if not directory.is_dir():
        raise PbrValidationError(
            "missing_directory",
            f"Texture directory does not exist: '{directory.name}'.",
        )

    candidates_by_slot: dict[PbrMapSlot, list[DiscoveredTexture]] = {}
    unmatched: list[str] = []
    detected_prefixes: list[str] = []

    for entry in sorted(directory.iterdir(), key=lambda p: p.name):
        if entry.is_symlink():
            raise PbrValidationError(
                "symlink_prohibited",
                f"Symlink file rejected in texture directory: '{entry.name}'.",
            )
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        slot, norm_conv, matched_suf, stem_prefix = classify_texture_filename(
            entry.name
        )
        if (
            material_prefix is not None
            and stem_prefix.lower() != material_prefix.lower()
        ):
            continue

        if slot is None:
            unmatched.append(entry.name)
            continue

        detected_prefixes.append(stem_prefix)
        tex = DiscoveredTexture(
            filename=entry.name,
            slot=slot,
            normal_convention=norm_conv,
            matched_suffix=matched_suf,
        )
        candidates_by_slot.setdefault(slot, []).append(tex)

    assigned: dict[PbrMapSlot, DiscoveredTexture] = {}
    ambiguous: dict[PbrMapSlot, tuple[str, ...]] = {}
    for slot, items in candidates_by_slot.items():
        if len(items) == 1:
            assigned[slot] = items[0]
        else:
            # Fail closed: never guess between e.g. `wood_nor_gl.png` and `wood_nor_dx.png`!
            ambiguous[slot] = tuple(t.filename for t in items)

    competing_models: list[str] = []
    # Check competing roughness vs glossiness maps
    if (
        PbrMapSlot.ROUGHNESS in candidates_by_slot
        and PbrMapSlot.GLOSSINESS in candidates_by_slot
    ):
        competing_models.append(
            "Both 'roughness' and 'glossiness' textures are present; specify explicit mapping."
        )
    # Check multiple competing packed ORM/ARM/RMA/MRA maps
    packed_present = [
        s
        for s in (PbrMapSlot.ORM, PbrMapSlot.ARM, PbrMapSlot.RMA, PbrMapSlot.MRA)
        if s in candidates_by_slot
    ]
    if len(packed_present) > 1:
        names = ", ".join(s.value for s in packed_present)
        competing_models.append(
            f"Multiple competing packed channel maps found ({names}); specify explicit mapping."
        )

    inferred_prefix = material_prefix or (
        detected_prefixes[0] if detected_prefixes else directory.name
    )
    return DiscoveryResult(
        material_prefix=inferred_prefix,
        assigned=assigned,
        ambiguous=ambiguous,
        unmatched_files=tuple(unmatched),
        competing_models=tuple(competing_models),
    )
