"""Starter customizable budget profiles (JSON/TOML) and non-destructive LOD group validation."""

from __future__ import annotations

import fnmatch
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from asset_pipeline.python.safety import (
    AssetPipelineError,
    reject_symlinks_in_chain,
    require_finite_float,
    require_int,
)

PROFILE_DISCLAIMER: str = (
    "Starter customizable example profile — NOT a universal hardware performance rule. "
    "Tune thresholds for your target platform, camera distance, and art direction."
)

_LOD_NAME_RE = re.compile(r"^(?P<base>.+?)(?P<sep>[_.-])(?P<tag>lod|LOD)(?P<idx>\d+)$")


def _parse_minimal_toml(text: str) -> dict[str, Any]:
    """Fallback TOML subset parser used only if Python < 3.11 lacks stdlib `tomllib`."""
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        # Strip comments outside quotes
        in_str = False
        clean_chars: list[str] = []
        for ch in raw_line:
            if ch == '"':
                in_str = not in_str
            if ch == "#" and not in_str:
                break
            clean_chars.append(ch)
        line = "".join(clean_chars).strip()
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            sec_path = [p.strip().strip('"') for p in line[2:-2].split(".")]
            node = root
            for part in sec_path[:-1]:
                nxt = node.setdefault(part, {})
                if not isinstance(nxt, dict):
                    raise AssetPipelineError(
                        "invalid_toml", f"TOML conflict at line {line_no}."
                    )
                node = nxt
            arr = node.setdefault(sec_path[-1], [])
            if not isinstance(arr, list):
                raise AssetPipelineError(
                    "invalid_toml", f"TOML array conflict at line {line_no}."
                )
            new_obj: dict[str, Any] = {}
            arr.append(new_obj)
            current = new_obj
        elif line.startswith("[") and line.endswith("]"):
            sec_path = [p.strip().strip('"') for p in line[1:-1].split(".")]
            node = root
            for part in sec_path:
                nxt = node.setdefault(part, {})
                if not isinstance(nxt, dict):
                    raise AssetPipelineError(
                        "invalid_toml", f"TOML conflict at line {line_no}."
                    )
                node = nxt
            current = node
        elif "=" in line:
            k_raw, v_raw = line.split("=", 1)
            key = k_raw.strip().strip('"')
            val_s = v_raw.strip()
            try:
                current[key] = json.loads(val_s)
            except json.JSONDecodeError as exc:
                raise AssetPipelineError(
                    "invalid_toml", f"Unsupported TOML value at line {line_no}: {exc}"
                ) from exc
        else:
            raise AssetPipelineError(
                "invalid_toml", f"Invalid TOML syntax at line {line_no}."
            )
    return root


def load_structured_config(path: Path) -> dict[str, Any]:
    """Load a `.json` or `.toml` budget configuration safely."""
    reject_symlinks_in_chain(path)
    if not path.is_file():
        raise AssetPipelineError(
            "missing_config", f"Config file not found: '{path.name}'."
        )
    raw_text = path.read_text(encoding="utf-8", errors="strict")
    ext = path.suffix.lower()
    if ext == ".json":
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise AssetPipelineError(
                "invalid_json_config", f"Malformed JSON in '{path.name}': {exc}"
            ) from exc
    elif ext == ".toml":
        try:
            import tomllib

            parsed = tomllib.loads(raw_text)
        except ModuleNotFoundError:
            parsed = _parse_minimal_toml(raw_text)
        except Exception as exc:
            raise AssetPipelineError(
                "invalid_toml_config", f"Malformed TOML in '{path.name}': {exc}"
            ) from exc
    else:
        raise AssetPipelineError(
            "unsupported_config_extension",
            f"Unsupported config format '{ext}' in '{path.name}'; use .json or .toml.",
        )

    if not isinstance(parsed, dict):
        raise AssetPipelineError(
            "invalid_config_root", f"Root of '{path.name}' must be a mapping."
        )
    return parsed


@dataclass(frozen=True)
class ThresholdSet:
    """Per-asset and project-level budget thresholds."""

    max_triangles_per_asset: int = 25_000
    max_vertices_per_asset: int = 35_000
    max_surfaces_per_asset: int = 8
    max_materials_per_asset: int = 6
    max_bones_per_rig: int = 128
    max_morph_targets_per_asset: int = 32
    max_texture_dimension: int = 2048
    max_estimated_vram_per_asset_bytes: int = 16_777_216  # 16 MiB
    max_project_estimated_vram_bytes: int = 268_435_456  # 256 MiB
    max_asset_disk_bytes: int = 33_554_432  # 32 MiB
    lod_expected_levels: int | None = None
    lod_min_reduction_ratio: float = 0.25
    lod_max_origin_drift: float = 0.10
    lod_max_extent_drift_ratio: float = 0.15

    def validate(self) -> None:
        require_int(self.max_triangles_per_asset, "max_triangles_per_asset", 1)
        require_int(self.max_vertices_per_asset, "max_vertices_per_asset", 1)
        require_int(self.max_surfaces_per_asset, "max_surfaces_per_asset", 1)
        require_int(self.max_materials_per_asset, "max_materials_per_asset", 0)
        require_int(self.max_bones_per_rig, "max_bones_per_rig", 0)
        require_int(self.max_morph_targets_per_asset, "max_morph_targets_per_asset", 0)
        require_int(self.max_texture_dimension, "max_texture_dimension", 16)
        require_int(
            self.max_estimated_vram_per_asset_bytes,
            "max_estimated_vram_per_asset_bytes",
            1024,
        )
        require_int(
            self.max_project_estimated_vram_bytes,
            "max_project_estimated_vram_bytes",
            1024,
        )
        require_int(self.max_asset_disk_bytes, "max_asset_disk_bytes", 256)
        if self.lod_expected_levels is not None:
            require_int(self.lod_expected_levels, "lod_expected_levels", 1, 16)
        require_finite_float(
            self.lod_min_reduction_ratio, "lod_min_reduction_ratio", 0.0, 0.99
        )
        require_finite_float(
            self.lod_max_origin_drift, "lod_max_origin_drift", 0.0, 10_000.0
        )
        require_finite_float(
            self.lod_max_extent_drift_ratio, "lod_max_extent_drift_ratio", 0.0, 10.0
        )

    def with_overrides(self, patch: dict[str, Any]) -> ThresholdSet:
        merged = self.to_dict()
        for k, v in patch.items():
            if k not in merged:
                raise AssetPipelineError(
                    "unknown_budget_field", f"Unknown budget threshold key: '{k}'."
                )
            merged[k] = v
        inst = ThresholdSet(
            max_triangles_per_asset=require_int(
                merged["max_triangles_per_asset"], "max_triangles_per_asset", 1
            ),
            max_vertices_per_asset=require_int(
                merged["max_vertices_per_asset"], "max_vertices_per_asset", 1
            ),
            max_surfaces_per_asset=require_int(
                merged["max_surfaces_per_asset"], "max_surfaces_per_asset", 1
            ),
            max_materials_per_asset=require_int(
                merged["max_materials_per_asset"], "max_materials_per_asset", 0
            ),
            max_bones_per_rig=require_int(
                merged["max_bones_per_rig"], "max_bones_per_rig", 0
            ),
            max_morph_targets_per_asset=require_int(
                merged["max_morph_targets_per_asset"], "max_morph_targets_per_asset", 0
            ),
            max_texture_dimension=require_int(
                merged["max_texture_dimension"], "max_texture_dimension", 16
            ),
            max_estimated_vram_per_asset_bytes=require_int(
                merged["max_estimated_vram_per_asset_bytes"],
                "max_estimated_vram_per_asset_bytes",
                1024,
            ),
            max_project_estimated_vram_bytes=require_int(
                merged["max_project_estimated_vram_bytes"],
                "max_project_estimated_vram_bytes",
                1024,
            ),
            max_asset_disk_bytes=require_int(
                merged["max_asset_disk_bytes"], "max_asset_disk_bytes", 256
            ),
            lod_expected_levels=(
                require_int(merged["lod_expected_levels"], "lod_expected_levels", 1, 16)
                if merged["lod_expected_levels"] is not None
                else None
            ),
            lod_min_reduction_ratio=require_finite_float(
                merged["lod_min_reduction_ratio"], "lod_min_reduction_ratio", 0.0, 0.99
            ),
            lod_max_origin_drift=require_finite_float(
                merged["lod_max_origin_drift"], "lod_max_origin_drift", 0.0, 10_000.0
            ),
            lod_max_extent_drift_ratio=require_finite_float(
                merged["lod_max_extent_drift_ratio"],
                "lod_max_extent_drift_ratio",
                0.0,
                10.0,
            ),
        )
        inst.validate()
        return inst

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_triangles_per_asset": self.max_triangles_per_asset,
            "max_vertices_per_asset": self.max_vertices_per_asset,
            "max_surfaces_per_asset": self.max_surfaces_per_asset,
            "max_materials_per_asset": self.max_materials_per_asset,
            "max_bones_per_rig": self.max_bones_per_rig,
            "max_morph_targets_per_asset": self.max_morph_targets_per_asset,
            "max_texture_dimension": self.max_texture_dimension,
            "max_estimated_vram_per_asset_bytes": self.max_estimated_vram_per_asset_bytes,
            "max_project_estimated_vram_bytes": self.max_project_estimated_vram_bytes,
            "max_asset_disk_bytes": self.max_asset_disk_bytes,
            "lod_expected_levels": self.lod_expected_levels,
            "lod_min_reduction_ratio": self.lod_min_reduction_ratio,
            "lod_max_origin_drift": self.lod_max_origin_drift,
            "lod_max_extent_drift_ratio": self.lod_max_extent_drift_ratio,
        }


STARTER_PROFILES: dict[str, ThresholdSet] = {
    "low_spec": ThresholdSet(
        max_triangles_per_asset=5_000,
        max_vertices_per_asset=8_000,
        max_surfaces_per_asset=4,
        max_materials_per_asset=3,
        max_bones_per_rig=64,
        max_morph_targets_per_asset=8,
        max_texture_dimension=1024,
        max_estimated_vram_per_asset_bytes=4_194_304,
        max_project_estimated_vram_bytes=67_108_864,
        max_asset_disk_bytes=8_388_608,
    ),
    "balanced": ThresholdSet(
        max_triangles_per_asset=25_000,
        max_vertices_per_asset=35_000,
        max_surfaces_per_asset=8,
        max_materials_per_asset=6,
        max_bones_per_rig=128,
        max_morph_targets_per_asset=32,
        max_texture_dimension=2048,
        max_estimated_vram_per_asset_bytes=16_777_216,
        max_project_estimated_vram_bytes=268_435_456,
        max_asset_disk_bytes=33_554_432,
    ),
    "high_detail": ThresholdSet(
        max_triangles_per_asset=100_000,
        max_vertices_per_asset=150_000,
        max_surfaces_per_asset=16,
        max_materials_per_asset=12,
        max_bones_per_rig=256,
        max_morph_targets_per_asset=64,
        max_texture_dimension=4096,
        max_estimated_vram_per_asset_bytes=67_108_864,
        max_project_estimated_vram_bytes=1_073_741_824,
        max_asset_disk_bytes=134_217_728,
    ),
    "custom": ThresholdSet(),
}


@dataclass(frozen=True)
class BudgetPolicy:
    """Resolved budget policy with category, directory, and per-asset overrides."""

    profile_name: str = "balanced"
    base_thresholds: ThresholdSet = field(
        default_factory=lambda: STARTER_PROFILES["balanced"]
    )
    category_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    directory_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    asset_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    explicit_lod_groups: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_profile_and_config(
        cls,
        profile_name: str = "balanced",
        config_path: Path | None = None,
    ) -> BudgetPolicy:
        raw_cfg: dict[str, Any] = {}
        if config_path is not None:
            raw_cfg = load_structured_config(config_path)
            if "base_profile" in raw_cfg and profile_name == "balanced":
                profile_name = str(raw_cfg["base_profile"])

        if profile_name not in STARTER_PROFILES:
            raise AssetPipelineError(
                "unknown_budget_profile",
                f"Unknown budget profile '{profile_name}'; choose from {sorted(STARTER_PROFILES)}.",
            )
        base = STARTER_PROFILES[profile_name]
        thresholds_patch = raw_cfg.get("thresholds", {})
        if isinstance(thresholds_patch, dict) and thresholds_patch:
            base = base.with_overrides(thresholds_patch)

        cat_ov = raw_cfg.get("category_overrides", {})
        dir_ov = raw_cfg.get("directory_overrides", {})
        ast_ov = raw_cfg.get("asset_overrides", {})
        lod_grps = raw_cfg.get("lod_groups", [])

        if (
            not isinstance(cat_ov, dict)
            or not isinstance(dir_ov, dict)
            or not isinstance(ast_ov, dict)
        ):
            raise AssetPipelineError(
                "invalid_budget_overrides",
                "category_overrides, directory_overrides, and asset_overrides must be mappings.",
            )
        # Validate override patches early
        for mapping in (cat_ov, dir_ov, ast_ov):
            for pat, patch in mapping.items():
                if not isinstance(patch, dict):
                    raise AssetPipelineError(
                        "invalid_budget_overrides",
                        f"Override for '{pat}' must be a mapping.",
                    )
                base.with_overrides(patch)

        return cls(
            profile_name=profile_name,
            base_thresholds=base,
            category_overrides={str(k): dict(v) for k, v in cat_ov.items()},
            directory_overrides={str(k): dict(v) for k, v in dir_ov.items()},
            asset_overrides={str(k): dict(v) for k, v in ast_ov.items()},
            explicit_lod_groups=tuple(lod_grps) if isinstance(lod_grps, list) else (),
        )

    def resolve_for_asset(self, relative_path: str, category: str) -> ThresholdSet:
        active = self.base_thresholds
        if category in self.category_overrides:
            active = active.with_overrides(self.category_overrides[category])
        for dir_pat, patch in sorted(self.directory_overrides.items()):
            norm_pat = dir_pat.rstrip("/")
            if fnmatch.fnmatchcase(relative_path, dir_pat) or relative_path.startswith(
                norm_pat + "/"
            ):
                active = active.with_overrides(patch)
        for ast_pat, patch in sorted(self.asset_overrides.items()):
            if relative_path == ast_pat or fnmatch.fnmatchcase(relative_path, ast_pat):
                active = active.with_overrides(patch)
        return active

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "is_starter_example": True,
            "disclaimer": PROFILE_DISCLAIMER,
            "base_thresholds": self.base_thresholds.to_dict(),
            "category_overrides": self.category_overrides,
            "directory_overrides": self.directory_overrides,
            "asset_overrides": self.asset_overrides,
        }


def evaluate_asset_budget(
    relative_path: str,
    category: str,
    size_bytes: int,
    geometry_report: dict[str, Any] | None,
    texture_report: dict[str, Any] | None,
    policy: BudgetPolicy,
) -> list[dict[str, Any]]:
    """Evaluate per-asset budget thresholds and return structured findings."""
    lim = policy.resolve_for_asset(relative_path, category)
    findings: list[dict[str, Any]] = []

    if size_bytes > lim.max_asset_disk_bytes:
        findings.append(
            {
                "severity": "warning",
                "code": "budget_disk_size_exceeded",
                "message": (
                    f"Disk size ({size_bytes} B) exceeds budget max_asset_disk_bytes "
                    f"({lim.max_asset_disk_bytes} B)."
                ),
            }
        )

    if geometry_report is not None:
        tris = geometry_report.get("triangle_count")
        verts = geometry_report.get("vertex_count")
        surfs = geometry_report.get("surface_or_primitive_count")
        mats = geometry_report.get("material_count")
        bones = geometry_report.get("total_bone_count")
        morphs = geometry_report.get("morph_target_count")

        if isinstance(tris, int) and tris > lim.max_triangles_per_asset:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_triangles_exceeded",
                    "message": (
                        f"Triangle count ({tris}) exceeds budget max_triangles_per_asset "
                        f"({lim.max_triangles_per_asset})."
                    ),
                }
            )
        if isinstance(verts, int) and verts > lim.max_vertices_per_asset:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_vertices_exceeded",
                    "message": (
                        f"Vertex count ({verts}) exceeds budget max_vertices_per_asset "
                        f"({lim.max_vertices_per_asset})."
                    ),
                }
            )
        if isinstance(surfs, int) and surfs > lim.max_surfaces_per_asset:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_surfaces_exceeded",
                    "message": (
                        f"Surface/primitive count ({surfs}) exceeds budget max_surfaces_per_asset "
                        f"({lim.max_surfaces_per_asset})."
                    ),
                }
            )
        if isinstance(mats, int) and mats > lim.max_materials_per_asset:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_materials_exceeded",
                    "message": (
                        f"Material count ({mats}) exceeds budget max_materials_per_asset "
                        f"({lim.max_materials_per_asset})."
                    ),
                }
            )
        if isinstance(bones, int) and bones > lim.max_bones_per_rig:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_bones_exceeded",
                    "message": (
                        f"Skeleton bone count ({bones}) exceeds budget max_bones_per_rig "
                        f"({lim.max_bones_per_rig})."
                    ),
                }
            )
        if isinstance(morphs, int) and morphs > lim.max_morph_targets_per_asset:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_morph_targets_exceeded",
                    "message": (
                        f"Morph target count ({morphs}) exceeds budget max_morph_targets_per_asset "
                        f"({lim.max_morph_targets_per_asset})."
                    ),
                }
            )

    if texture_report is not None and texture_report.get("kind") == "raster_texture":
        w = texture_report.get("width", 0)
        h = texture_report.get("height", 0)
        if max(w, h) > lim.max_texture_dimension:
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_texture_dimension_exceeded",
                    "message": (
                        f"Texture size ({w}x{h}) exceeds budget max_texture_dimension "
                        f"({lim.max_texture_dimension}px)."
                    ),
                }
            )
        est_vram = (
            texture_report.get("memory", {})
            .get("estimated_gpu_vram", {})
            .get("selected_estimated_vram_bytes")
        )
        if (
            isinstance(est_vram, int)
            and est_vram > lim.max_estimated_vram_per_asset_bytes
        ):
            findings.append(
                {
                    "severity": "warning",
                    "code": "budget_asset_vram_exceeded",
                    "message": (
                        f"Estimated GPU VRAM ({est_vram} B) exceeds budget "
                        f"max_estimated_vram_per_asset_bytes ({lim.max_estimated_vram_per_asset_bytes} B)."
                    ),
                }
            )

    return findings


def validate_lod_groups(
    geometry_by_path: dict[str, dict[str, Any]],
    policy: BudgetPolicy,
) -> dict[str, Any]:
    """Non-destructively validate explicit and naming-inferred LOD chains."""
    groups_out: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    claimed_paths: set[str] = set()

    # 1. Explicit manifest LOD groups
    for raw_grp in policy.explicit_lod_groups:
        if not isinstance(raw_grp, dict):
            continue
        grp_name = str(raw_grp.get("group_name", "unnamed_lod_group"))
        level_paths = raw_grp.get("levels", [])
        if not isinstance(level_paths, list) or not level_paths:
            continue
        expected_lvls = raw_grp.get(
            "expected_levels", policy.base_thresholds.lod_expected_levels
        )
        levels_meta: list[tuple[int, str, str]] = []
        for idx, rel_p in enumerate(level_paths):
            rp = str(rel_p)
            claimed_paths.add(rp)
            levels_meta.append((idx, rp, "explicit"))
        grp_res, grp_findings = _evaluate_single_lod_chain(
            grp_name,
            levels_meta,
            geometry_by_path,
            policy.base_thresholds,
            expected_levels_override=int(expected_lvls)
            if isinstance(expected_lvls, int)
            else None,
        )
        groups_out.append(grp_res)
        findings.extend(grp_findings)

    # 2. Automatic naming discovery (`<dir>/<base>_lod<N>.<ext>`)
    auto_buckets: dict[str, list[tuple[int, str, str]]] = {}
    for rel_path in sorted(geometry_by_path):
        if rel_path in claimed_paths:
            continue
        p = Path(rel_path)
        m = _LOD_NAME_RE.match(p.stem)
        if not m:
            continue
        base_key = (p.parent / m.group("base")).as_posix().lstrip("./")
        style = f"{m.group('sep')}{m.group('tag')}"
        lvl_idx = int(m.group("idx"))
        auto_buckets.setdefault(base_key, []).append((lvl_idx, rel_path, style))

    for base_key, items in sorted(auto_buckets.items()):
        sample_path = items[0][1]
        lim = policy.resolve_for_asset(sample_path, "model_3d")
        grp_res, grp_findings = _evaluate_single_lod_chain(
            base_key,
            sorted(items, key=lambda t: (t[0], t[1])),
            geometry_by_path,
            lim,
            expected_levels_override=lim.lod_expected_levels,
        )
        groups_out.append(grp_res)
        findings.extend(grp_findings)

    return {
        "lod_group_count": len(groups_out),
        "groups": groups_out,
        "findings": findings,
    }


def _evaluate_single_lod_chain(
    group_name: str,
    levels: list[tuple[int, str, str]],
    geometry_by_path: dict[str, dict[str, Any]],
    lim: ThresholdSet,
    expected_levels_override: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    styles = {st for _, _, st in levels if st != "explicit"}
    if len(styles) > 1:
        findings.append(
            {
                "severity": "warning",
                "code": "inconsistent_lod_naming",
                "asset_path": levels[0][1],
                "message": (
                    f"LOD group '{group_name}' mixes naming conventions: {sorted(styles)}."
                ),
            }
        )

    present_indices = sorted({idx for idx, _, _ in levels})
    max_idx = present_indices[-1] if present_indices else -1
    expected_max = (
        max(max_idx, expected_levels_override - 1)
        if expected_levels_override is not None
        else max_idx
    )
    missing_indices = [i for i in range(expected_max + 1) if i not in present_indices]
    if missing_indices:
        findings.append(
            {
                "severity": "warning",
                "code": "missing_lod_level",
                "asset_path": levels[0][1],
                "message": (
                    f"LOD group '{group_name}' is missing expected LOD level(s): {missing_indices}."
                ),
            }
        )

    level_summaries: list[dict[str, Any]] = []
    prev_tris: int | None = None
    prev_mats: int | None = None
    lod0_center: list[float] | None = None
    lod0_extent: float | None = None

    for lvl_idx, rel_p, _ in levels:
        geom = geometry_by_path.get(rel_p)
        if geom is None:
            findings.append(
                {
                    "severity": "error",
                    "code": "missing_lod_file",
                    "asset_path": rel_p,
                    "message": f"LOD group '{group_name}' level {lvl_idx} file '{rel_p}' is missing.",
                }
            )
            level_summaries.append({"level": lvl_idx, "path": rel_p, "present": False})
            continue

        tris = geom.get("triangle_count")
        mats = geom.get("active_material_slots", geom.get("material_count"))
        bbox = geom.get("bounding_box")

        reduction_from_prev: float | None = None
        if isinstance(tris, int) and prev_tris is not None:
            if tris >= prev_tris:
                findings.append(
                    {
                        "severity": "error",
                        "code": "lod_non_decreasing_triangles",
                        "asset_path": rel_p,
                        "message": (
                            f"LOD{lvl_idx} ('{rel_p}', {tris} tris) does not reduce triangle count "
                            f"below preceding LOD ({prev_tris} tris)."
                        ),
                    }
                )
            elif prev_tris > 0:
                reduction_from_prev = round(1.0 - (tris / float(prev_tris)), 4)
                if reduction_from_prev < lim.lod_min_reduction_ratio:
                    findings.append(
                        {
                            "severity": "warning",
                            "code": "lod_insufficient_reduction",
                            "asset_path": rel_p,
                            "message": (
                                f"LOD{lvl_idx} ('{rel_p}') reduces triangles by "
                                f"{reduction_from_prev * 100.0:.1f}%, below target "
                                f"{lim.lod_min_reduction_ratio * 100.0:.1f}%."
                            ),
                        }
                    )

        if isinstance(mats, int) and prev_mats is not None and mats > prev_mats:
            findings.append(
                {
                    "severity": "warning",
                    "code": "lod_increasing_material_slots",
                    "asset_path": rel_p,
                    "message": (
                        f"LOD{lvl_idx} ('{rel_p}') uses {mats} material slots, exceeding "
                        f"preceding LOD ({prev_mats})."
                    ),
                }
            )

        if isinstance(bbox, dict):
            bmin = bbox.get("aabb_min")
            bmax = bbox.get("aabb_max")
            ext = bbox.get("max_extent")
            if (
                isinstance(bmin, list)
                and isinstance(bmax, list)
                and len(bmin) == 3
                and len(bmax) == 3
            ):
                center = [(bmin[i] + bmax[i]) * 0.5 for i in range(3)]
                if lod0_center is None:
                    lod0_center = center
                    lod0_extent = float(ext) if isinstance(ext, (int, float)) else None
                else:
                    dist = math.sqrt(
                        sum((center[i] - lod0_center[i]) ** 2 for i in range(3))
                    )
                    extent_drift = (
                        abs(float(ext) - lod0_extent) / lod0_extent
                        if (
                            isinstance(ext, (int, float))
                            and lod0_extent
                            and lod0_extent > 1e-6
                        )
                        else 0.0
                    )
                    if (
                        dist > lim.lod_max_origin_drift
                        or extent_drift > lim.lod_max_extent_drift_ratio
                    ):
                        findings.append(
                            {
                                "severity": "warning",
                                "code": "lod_bounds_or_origin_mismatch",
                                "asset_path": rel_p,
                                "message": (
                                    f"LOD{lvl_idx} ('{rel_p}') bounds drift from LOD0 "
                                    f"(center_shift={dist:.4f}, extent_drift={extent_drift * 100.0:.1f}%)."
                                ),
                            }
                        )

        if isinstance(tris, int):
            prev_tris = tris
        if isinstance(mats, int):
            prev_mats = mats

        level_summaries.append(
            {
                "level": lvl_idx,
                "path": rel_p,
                "present": True,
                "triangle_count": tris,
                "active_material_slots": mats,
                "reduction_ratio_from_prev": reduction_from_prev,
            }
        )

    return (
        {
            "group_name": group_name,
            "levels": level_summaries,
            "missing_levels": missing_indices,
            "status": "valid" if not findings else "issues_detected",
        },
        findings,
    )
