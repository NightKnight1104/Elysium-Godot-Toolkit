"""End-to-end project asset audit orchestrator combining all Python and optional Godot inspectors."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from asset_pipeline import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from asset_pipeline.python.budgets_and_lod import (
    BudgetPolicy,
    evaluate_asset_budget,
    validate_lod_groups,
)
from asset_pipeline.python.dependencies import build_dependency_graph
from asset_pipeline.python.gltf_inspector import inspect_gltf_or_glb
from asset_pipeline.python.godot_bridge import inspect_native_godot_resources
from asset_pipeline.python.provenance_db import (
    load_provenance_database,
    validate_provenance,
)
from asset_pipeline.python.safety import (
    AssetLimitError,
    AssetPipelineError,
    AssetSecurityError,
)
from asset_pipeline.python.scanner import ScanOptions, scan_asset_directory
from asset_pipeline.python.texture_and_import import (
    inspect_texture_or_svg,
    parse_godot_import_file,
)


@dataclass(frozen=True)
class AuditConfig:
    """Configuration for `run_project_audit`."""

    scan_options: ScanOptions = field(default_factory=ScanOptions)
    budget_policy: BudgetPolicy = field(default_factory=BudgetPolicy)
    provenance_db_path: Path | None = None
    strict_provenance: bool = False
    recommend_power_of_two: bool = True
    godot_bin: str | Path | None = None
    require_godot: bool = False
    cache_path: Path | None = None
    fail_on_warnings: bool = False


def _tag_finding(
    raw: dict[str, Any], default_category: str, default_asset_path: str | None = None
) -> dict[str, Any]:
    return {
        "severity": str(raw.get("severity", "warning")),
        "category": str(raw.get("category", default_category)),
        "code": str(raw.get("code", "unspecified")),
        "asset_path": raw.get("asset_path", default_asset_path),
        "message": str(raw.get("message", "")),
    }


def run_project_audit(
    scan_root: Path, config: AuditConfig | None = None
) -> dict[str, Any]:
    """Execute a complete, deterministic, non-destructive audit of `scan_root`."""
    cfg = config or AuditConfig()
    t0 = time.perf_counter()

    inventory = scan_asset_directory(
        scan_root, options=cfg.scan_options, cache_path=cfg.cache_path
    )
    all_findings: list[dict[str, Any]] = []

    # 1. Duplicate byte-identical file findings
    for dup in inventory.duplicate_groups:
        files_list = dup["files"]
        all_findings.append(
            {
                "severity": "warning",
                "category": "inventory",
                "code": "duplicate_asset_checksum",
                "asset_path": files_list[0],
                "message": (
                    f"Exact SHA-256 duplicate across {len(files_list)} files "
                    f"(reclaimable={dup['reclaimable_disk_bytes']} B): {files_list}."
                ),
            }
        )

    # 2. Parse `.import` files first so raster textures can inspect their import sidecars
    import_meta_by_import_path: dict[str, dict[str, Any]] = {}
    import_meta_by_source_asset: dict[str, dict[str, Any]] = {}
    import_errors_by_path: dict[str, str] = {}

    for entry in inventory.entries:
        if entry.category == "godot_import":
            if entry.read_error is not None:
                import_errors_by_path[entry.relative_path] = entry.read_error
                continue
            try:
                meta = parse_godot_import_file(
                    scan_root / entry.relative_path, limits=cfg.scan_options.limits
                )
                import_meta_by_import_path[entry.relative_path] = meta
                if entry.relative_path.endswith(".import"):
                    paired = entry.relative_path[: -len(".import")]
                    import_meta_by_source_asset[paired] = meta
            except (AssetPipelineError, AssetSecurityError, AssetLimitError) as exc:
                import_errors_by_path[entry.relative_path] = exc.message

    # 3. Optional isolated headless Godot native resource inspection
    godot_report = inspect_native_godot_resources(
        scan_root=scan_root,
        inventory=inventory,
        godot_bin=cfg.godot_bin,
        require_godot=cfg.require_godot,
    )
    native_res_map: dict[str, Any] = godot_report.get("resources", {})
    native_deps_by_path: dict[str, list[str]] = {}
    for rel_p, g_info in native_res_map.items():
        if isinstance(g_info, dict) and isinstance(g_info.get("dependencies"), list):
            native_deps_by_path[rel_p] = [str(d) for d in g_info["dependencies"]]

    # 4. Per-asset inspection (3D models, textures, SVGs, native Godot resources, unsupported files)
    geometry_by_path: dict[str, dict[str, Any]] = {}
    gltf_ext_refs_by_path: dict[str, list[str]] = {}
    assets_out: list[dict[str, Any]] = []

    total_triangles_exact = 0
    total_vertices_exact = 0
    total_decoded_ram_bytes = 0
    total_estimated_vram_bytes = 0

    pixel_hash_buckets: dict[str, list[tuple[str, str | None]]] = {}

    for entry in inventory.entries:
        asset_findings: list[dict[str, Any]] = []
        geom_report: dict[str, Any] | None = None
        tex_report: dict[str, Any] | None = None
        godot_native_info: dict[str, Any] | None = native_res_map.get(
            entry.relative_path
        )

        if entry.read_error is not None:
            f_err = _tag_finding(
                {
                    "severity": "error",
                    "code": "unreadable_asset_file",
                    "message": f"Failed to read '{entry.relative_path}': {entry.read_error}",
                },
                "inventory",
                entry.relative_path,
            )
            asset_findings.append(f_err)
        elif not entry.supported:
            asset_findings.append(
                _tag_finding(
                    {
                        "severity": "warning",
                        "code": "unsupported_asset_format",
                        "message": (
                            f"Unsupported file extension '{entry.extension or '(none)'}' "
                            f"on '{entry.relative_path}'."
                        ),
                    },
                    "inventory",
                    entry.relative_path,
                )
            )
        elif entry.category == "model_3d":
            try:
                geom_report = inspect_gltf_or_glb(
                    scan_root / entry.relative_path,
                    scan_root=scan_root,
                    limits=cfg.scan_options.limits,
                )
                geometry_by_path[entry.relative_path] = geom_report
                gltf_ext_refs_by_path[entry.relative_path] = list(
                    geom_report.get("external_references", [])
                )
                if geom_report.get("measurement_precision") == "exact":
                    total_triangles_exact += int(geom_report.get("triangle_count") or 0)
                    total_vertices_exact += int(geom_report.get("vertex_count") or 0)
                for gf in geom_report.get("findings", []):
                    asset_findings.append(
                        _tag_finding(gf, "geometry", entry.relative_path)
                    )
            except (AssetPipelineError, AssetSecurityError, AssetLimitError) as exc:
                cat_name = (
                    "security"
                    if isinstance(exc, (AssetSecurityError, AssetLimitError))
                    else "geometry"
                )
                asset_findings.append(
                    _tag_finding(
                        {"severity": "error", "code": exc.code, "message": exc.message},
                        cat_name,
                        entry.relative_path,
                    )
                )
        elif entry.category in ("texture", "vector_svg"):
            lim_for_tex = cfg.budget_policy.resolve_for_asset(
                entry.relative_path, entry.category
            )
            try:
                tex_report = inspect_texture_or_svg(
                    scan_root / entry.relative_path,
                    import_meta=import_meta_by_source_asset.get(entry.relative_path),
                    compute_fingerprint=cfg.scan_options.compute_pixel_fingerprints,
                    recommend_power_of_two=cfg.recommend_power_of_two,
                    max_recommended_dimension=lim_for_tex.max_texture_dimension,
                    limits=cfg.scan_options.limits,
                )
                mem = tex_report.get("memory", {})
                if isinstance(mem.get("decoded_ram_bytes"), int):
                    total_decoded_ram_bytes += int(mem["decoded_ram_bytes"])
                est_vram_obj = mem.get("estimated_gpu_vram")
                if isinstance(est_vram_obj, dict) and isinstance(
                    est_vram_obj.get("selected_estimated_vram_bytes"), int
                ):
                    total_estimated_vram_bytes += int(
                        est_vram_obj["selected_estimated_vram_bytes"]
                    )
                fp = tex_report.get("pixel_fingerprint")
                if isinstance(fp, dict) and isinstance(
                    fp.get("decoded_rgba_sha256"), str
                ):
                    pixel_hash_buckets.setdefault(fp["decoded_rgba_sha256"], []).append(
                        (entry.relative_path, entry.sha256)
                    )
                for tf in tex_report.get("findings", []):
                    asset_findings.append(
                        _tag_finding(tf, "texture", entry.relative_path)
                    )
            except (AssetPipelineError, AssetSecurityError, AssetLimitError) as exc:
                cat_name = (
                    "security"
                    if isinstance(exc, (AssetSecurityError, AssetLimitError))
                    else "texture"
                )
                asset_findings.append(
                    _tag_finding(
                        {"severity": "error", "code": exc.code, "message": exc.message},
                        cat_name,
                        entry.relative_path,
                    )
                )
        elif entry.category in (
            "godot_resource_binary",
            "godot_scene_binary",
            "godot_resource_text",
            "godot_scene",
        ):
            if isinstance(godot_native_info, dict) and godot_native_info.get("loaded"):
                if "mesh_metrics" in godot_native_info:
                    geom_report = dict(godot_native_info["mesh_metrics"])
                    geometry_by_path[entry.relative_path] = geom_report
                    total_triangles_exact += int(geom_report.get("triangle_count") or 0)
                    total_vertices_exact += int(geom_report.get("vertex_count") or 0)
            elif entry.category in ("godot_resource_binary", "godot_scene_binary"):
                if not godot_report.get("available"):
                    geom_report = {
                        "measurement_precision": "unavailable",
                        "unavailable_reasons": ["godot_binary_not_configured"],
                        "vertex_count": None,
                        "triangle_count": None,
                    }
                elif isinstance(godot_native_info, dict) and not godot_native_info.get(
                    "loaded"
                ):
                    asset_findings.append(
                        _tag_finding(
                            {
                                "severity": "error",
                                "code": "corrupted_godot_binary_resource",
                                "message": (
                                    f"Godot failed to load binary resource '{entry.relative_path}' "
                                    f"({godot_native_info.get('error')})."
                                ),
                            },
                            "godot_resource",
                            entry.relative_path,
                        )
                    )

        skip_reason = godot_report.get("skipped", {}).get(entry.relative_path)
        if skip_reason is not None:
            asset_findings.append(
                _tag_finding(
                    {
                        "severity": "warning"
                        if skip_reason == "embedded_script_not_loaded"
                        else "info",
                        "code": "native_inspection_skipped",
                        "message": (
                            f"Native Godot inspection skipped for '{entry.relative_path}' "
                            f"({skip_reason}): loading it could execute embedded code."
                        ),
                    },
                    "security",
                    entry.relative_path,
                )
            )

        # Evaluate per-asset budget rules
        if entry.supported and entry.read_error is None:
            b_findings = evaluate_asset_budget(
                relative_path=entry.relative_path,
                category=entry.category,
                size_bytes=entry.size_bytes,
                geometry_report=geom_report,
                texture_report=tex_report,
                policy=cfg.budget_policy,
            )
            for bf in b_findings:
                # Avoid double-reporting texture dimension if `oversized_texture_resolution` fired
                if bf["code"] == "budget_texture_dimension_exceeded" and any(
                    af["code"] == "oversized_texture_resolution"
                    for af in asset_findings
                ):
                    # Keep the explicit `budget_*` code so budget regression tracking is uniform
                    asset_findings = [
                        af
                        for af in asset_findings
                        if af["code"] != "oversized_texture_resolution"
                    ]
                asset_findings.append(_tag_finding(bf, "budget", entry.relative_path))

        all_findings.extend(asset_findings)
        assets_out.append(
            {
                **entry.to_dict(),
                "geometry": geom_report,
                "texture": tex_report,
                "godot_native": godot_native_info,
                "findings": asset_findings,
            }
        )

    # 5. Cross-format decoded pixel duplicate detection (when enabled)
    pixel_dup_groups: list[dict[str, Any]] = []
    for rgba_sha, items in sorted(
        pixel_hash_buckets.items(), key=lambda kv: kv[1][0][0]
    ):
        distinct_disk_shas = {d_sha for _, d_sha in items}
        if len(items) > 1 and len(distinct_disk_shas) > 1:
            paths = sorted(p for p, _ in items)
            pixel_dup_groups.append({"decoded_rgba_sha256": rgba_sha, "files": paths})
            all_findings.append(
                {
                    "severity": "info",
                    "category": "texture",
                    "code": "duplicate_decoded_texture_pixels",
                    "asset_path": paths[0],
                    "message": (
                        f"Textures share identical decoded RGBA pixels across different encodings: "
                        f"{paths}."
                    ),
                }
            )

    # 6. Project-wide estimated GPU VRAM budget check
    proj_vram_limit = cfg.budget_policy.base_thresholds.max_project_estimated_vram_bytes
    if total_estimated_vram_bytes > proj_vram_limit:
        all_findings.append(
            {
                "severity": "warning",
                "category": "budget",
                "code": "budget_project_vram_exceeded",
                "asset_path": None,
                "message": (
                    f"Cumulative estimated GPU VRAM ({total_estimated_vram_bytes} B) exceeds "
                    f"max_project_estimated_vram_bytes ({proj_vram_limit} B)."
                ),
            }
        )

    # 7. Non-destructive LOD group validation
    lod_report = validate_lod_groups(geometry_by_path, cfg.budget_policy)
    for lf in lod_report.get("findings", []):
        all_findings.append(_tag_finding(lf, "lod", lf.get("asset_path")))

    # 8. Resource dependency graph validation
    dep_report = build_dependency_graph(
        scan_root=scan_root,
        inventory=inventory,
        import_meta_by_import_path=import_meta_by_import_path,
        import_errors_by_path=import_errors_by_path,
        gltf_external_refs_by_path=gltf_ext_refs_by_path,
        native_godot_deps_by_path=native_deps_by_path
        if godot_report.get("available")
        else None,
    )
    for df in dep_report.get("findings", []):
        all_findings.append(_tag_finding(df, "dependencies", df.get("asset_path")))

    # 9. Asset Provenance & License validation
    prov_path = cfg.provenance_db_path
    if prov_path is None and (scan_root / "provenance_db.json").is_file():
        prov_path = scan_root / "provenance_db.json"

    prov_records = (
        load_provenance_database(prov_path) if prov_path is not None else None
    )
    prov_report = validate_provenance(
        inventory=inventory,
        records=prov_records,
        strict_provenance=cfg.strict_provenance,
    )
    for pf in prov_report.get("findings", []):
        all_findings.append(_tag_finding(pf, "provenance", pf.get("asset_path")))

    # Deterministic finding order: severity priority (error -> warning -> info), path, code
    sev_rank = {"error": 0, "warning": 1, "info": 2}
    all_findings.sort(
        key=lambda f: (
            sev_rank.get(str(f.get("severity")), 9),
            str(f.get("asset_path") or ""),
            str(f.get("code", "")),
            str(f.get("message", "")),
        )
    )

    err_cnt = sum(1 for f in all_findings if f["severity"] == "error")
    warn_cnt = sum(1 for f in all_findings if f["severity"] == "warning")
    info_cnt = sum(1 for f in all_findings if f["severity"] == "info")
    passed = (err_cnt == 0) and (not cfg.fail_on_warnings or warn_cnt == 0)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    inv_dict = inventory.to_dict()
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "summary": {
            "passed": passed,
            "error_count": err_cnt,
            "warning_count": warn_cnt,
            "info_count": info_cnt,
            "total_files": inv_dict["total_files"],
            "unsupported_files": inv_dict["unsupported_files"],
            "category_counts": inv_dict["category_counts"],
            "exact_duplicate_groups": len(inventory.duplicate_groups),
            "decoded_pixel_duplicate_groups": len(pixel_dup_groups),
            "total_disk_bytes": inv_dict["total_disk_bytes"],
            "total_decoded_ram_bytes": total_decoded_ram_bytes,
            "total_estimated_gpu_vram_bytes": total_estimated_vram_bytes,
            "estimated_gpu_vram_is_estimate": True,
            "measured_hardware_vram_bytes": None,
            "total_vertices_exact": total_vertices_exact,
            "total_triangles_exact": total_triangles_exact,
            "audit_duration_ms": elapsed_ms,
        },
        "budget_policy": cfg.budget_policy.to_dict(),
        "godot_inspection": {
            "available": godot_report["available"],
            "measurement_precision": godot_report["measurement_precision"],
            "reason": godot_report["reason"],
            "godot_version": godot_report["godot_version"],
            "inspected_count": godot_report["inspected_count"],
        },
        "inventory": {
            "duplicate_groups": list(inventory.duplicate_groups),
            "pixel_duplicate_groups": pixel_dup_groups,
            "excluded_count": len(inventory.excluded_paths),
            "excluded_paths": list(inventory.excluded_paths),
            "cache_stats": inv_dict["cache_stats"],
        },
        "lod_validation": lod_report,
        "dependencies": dep_report,
        "provenance": prov_report,
        "assets": assets_out,
        "findings": all_findings,
    }
