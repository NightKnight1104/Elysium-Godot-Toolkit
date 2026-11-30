"""Baseline vs. candidate asset audit regression comparator with schema compatibility guards."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from asset_pipeline import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from asset_pipeline.python.safety import (
    AssetPipelineError,
    reject_symlinks_in_chain,
    require_int,
)


@dataclass(frozen=True)
class RegressionThresholds:
    """Configurable CI regression fail rules when comparing two audit JSON reports."""

    fail_on_new_errors: bool = True
    fail_on_new_budget_breaches: bool = True
    fail_on_new_undocumented_provenance: bool = False
    max_triangle_increase_total: int | None = None
    max_estimated_vram_increase_bytes: int | None = None

    def validate(self) -> None:
        if self.max_triangle_increase_total is not None:
            require_int(
                self.max_triangle_increase_total, "max_triangle_increase_total", 0
            )
        if self.max_estimated_vram_increase_bytes is not None:
            require_int(
                self.max_estimated_vram_increase_bytes,
                "max_estimated_vram_increase_bytes",
                0,
            )


def load_audit_report_json(path: Path) -> dict[str, Any]:
    reject_symlinks_in_chain(path)
    if not path.is_file():
        raise AssetPipelineError(
            "missing_audit_report", f"Audit report not found: '{path.name}'."
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AssetPipelineError(
            "corrupted_audit_report", f"Malformed audit JSON in '{path.name}': {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise AssetPipelineError(
            "invalid_audit_report",
            f"Audit JSON root in '{path.name}' must be an object.",
        )
    return raw


def _validate_report_schema(report: dict[str, Any], label: str) -> str:
    schema_ver = report.get("schema_version")
    if not isinstance(schema_ver, str) or "." not in schema_ver:
        raise AssetPipelineError(
            "incompatible_schema_version",
            f"{label} report is missing a valid 'schema_version'.",
        )
    expected_major = REPORT_SCHEMA_VERSION.split(".", 1)[0]
    actual_major = schema_ver.split(".", 1)[0]
    if actual_major != expected_major:
        raise AssetPipelineError(
            "incompatible_schema_version",
            f"{label} report schema_version '{schema_ver}' is incompatible with "
            f"supported major schema '{REPORT_SCHEMA_VERSION}'.",
        )
    if "assets" not in report or "summary" not in report:
        raise AssetPipelineError(
            "invalid_audit_report",
            f"{label} report is missing required 'assets' or 'summary' sections.",
        )
    return schema_ver


def _asset_est_vram(asset_obj: dict[str, Any]) -> int:
    tex = asset_obj.get("texture")
    if not isinstance(tex, dict):
        return 0
    vram = tex.get("memory", {}).get("estimated_gpu_vram")
    if not isinstance(vram, dict):
        return 0
    val = vram.get("selected_estimated_vram_bytes")
    return int(val) if isinstance(val, int) else 0


def _asset_triangles(asset_obj: dict[str, Any]) -> int | None:
    geom = asset_obj.get("geometry")
    if not isinstance(geom, dict):
        return None
    val = geom.get("triangle_count")
    return int(val) if isinstance(val, int) else None


def compare_audit_reports(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    thresholds: RegressionThresholds | None = None,
) -> dict[str, Any]:
    """Compare two audit JSON payloads, separating tool/config drift from asset regressions."""
    rules = thresholds or RegressionThresholds()
    rules.validate()

    base_schema = _validate_report_schema(baseline, "Baseline")
    cand_schema = _validate_report_schema(candidate, "Candidate")

    base_tk = str(baseline.get("toolkit_version", "unknown"))
    cand_tk = str(candidate.get("toolkit_version", "unknown"))
    base_prof = str(baseline.get("budget_policy", {}).get("profile_name", "unknown"))
    cand_prof = str(candidate.get("budget_policy", {}).get("profile_name", "unknown"))
    base_godot = bool(baseline.get("godot_inspection", {}).get("available", False))
    cand_godot = bool(candidate.get("godot_inspection", {}).get("available", False))

    metadata_drift = {
        "schema_version_changed": base_schema != cand_schema,
        "toolkit_version_changed": base_tk != cand_tk,
        "budget_profile_changed": base_prof != cand_prof,
        "godot_inspection_availability_changed": base_godot != cand_godot,
        "baseline_toolkit_version": base_tk,
        "candidate_toolkit_version": cand_tk,
        "baseline_budget_profile": base_prof,
        "candidate_budget_profile": cand_prof,
    }

    base_assets = {
        str(a["relative_path"]): a
        for a in baseline.get("assets", [])
        if isinstance(a, dict) and "relative_path" in a
    }
    cand_assets = {
        str(a["relative_path"]): a
        for a in candidate.get("assets", [])
        if isinstance(a, dict) and "relative_path" in a
    }

    added_paths = sorted(set(cand_assets) - set(base_assets))
    removed_paths = sorted(set(base_assets) - set(cand_assets))
    common_paths = sorted(set(base_assets) & set(cand_assets))

    modified_assets: list[dict[str, Any]] = []
    geometry_regressions: list[dict[str, Any]] = []
    vram_regressions: list[dict[str, Any]] = []

    for rel_p in common_paths:
        ba = base_assets[rel_p]
        ca = cand_assets[rel_p]
        b_sha = ba.get("sha256")
        c_sha = ca.get("sha256")
        b_tris = _asset_triangles(ba)
        c_tris = _asset_triangles(ca)
        b_vram = _asset_est_vram(ba)
        c_vram = _asset_est_vram(ca)

        tri_delta = (
            (c_tris - b_tris) if (b_tris is not None and c_tris is not None) else None
        )
        vram_delta = c_vram - b_vram
        size_delta = int(ca.get("size_bytes", 0)) - int(ba.get("size_bytes", 0))

        if b_sha != c_sha:
            modified_assets.append(
                {
                    "relative_path": rel_p,
                    "baseline_sha256": b_sha,
                    "candidate_sha256": c_sha,
                    "disk_bytes_delta": size_delta,
                    "triangle_delta": tri_delta,
                    "estimated_vram_delta_bytes": vram_delta,
                }
            )
        if tri_delta is not None and tri_delta > 0:
            geometry_regressions.append(
                {
                    "relative_path": rel_p,
                    "baseline_triangles": b_tris,
                    "candidate_triangles": c_tris,
                    "triangle_increase": tri_delta,
                }
            )
        if vram_delta > 0:
            vram_regressions.append(
                {
                    "relative_path": rel_p,
                    "baseline_estimated_vram_bytes": b_vram,
                    "candidate_estimated_vram_bytes": c_vram,
                    "estimated_vram_increase_bytes": vram_delta,
                }
            )

    # Also account for newly added assets with triangles or VRAM
    for rel_p in added_paths:
        ca = cand_assets[rel_p]
        c_tris = _asset_triangles(ca)
        c_vram = _asset_est_vram(ca)
        if c_tris is not None and c_tris > 0:
            geometry_regressions.append(
                {
                    "relative_path": rel_p,
                    "baseline_triangles": 0,
                    "candidate_triangles": c_tris,
                    "triangle_increase": c_tris,
                }
            )
        if c_vram > 0:
            vram_regressions.append(
                {
                    "relative_path": rel_p,
                    "baseline_estimated_vram_bytes": 0,
                    "candidate_estimated_vram_bytes": c_vram,
                    "estimated_vram_increase_bytes": c_vram,
                }
            )

    base_sum = baseline.get("summary", {})
    cand_sum = candidate.get("summary", {})
    total_tri_delta = int(cand_sum.get("total_triangles_exact", 0)) - int(
        base_sum.get("total_triangles_exact", 0)
    )
    total_vram_delta = int(cand_sum.get("total_estimated_gpu_vram_bytes", 0)) - int(
        base_sum.get("total_estimated_gpu_vram_bytes", 0)
    )
    total_disk_delta = int(cand_sum.get("total_disk_bytes", 0)) - int(
        base_sum.get("total_disk_bytes", 0)
    )

    # Findings diff keyed by `(severity, code, asset_path, message)`
    def _finding_key(f: dict[str, Any]) -> tuple[str, str, str, str]:
        return (
            str(f.get("severity", "")),
            str(f.get("code", "")),
            str(f.get("asset_path") or ""),
            str(f.get("message", "")),
        )

    base_f_map = {
        _finding_key(f): f for f in baseline.get("findings", []) if isinstance(f, dict)
    }
    cand_f_map = {
        _finding_key(f): f for f in candidate.get("findings", []) if isinstance(f, dict)
    }

    new_findings = [cand_f_map[k] for k in sorted(set(cand_f_map) - set(base_f_map))]
    resolved_findings = [
        base_f_map[k] for k in sorted(set(base_f_map) - set(cand_f_map))
    ]
    new_errors = [f for f in new_findings if f.get("severity") == "error"]
    new_budget_breaches = [
        f for f in new_findings if str(f.get("code", "")).startswith("budget_")
    ]

    # Dependency graph diff
    base_edges = {
        (str(e.get("source")), str(e.get("target")), str(e.get("kind")))
        for e in baseline.get("dependencies", {}).get("edges", [])
        if isinstance(e, dict)
    }
    cand_edges = {
        (str(e.get("source")), str(e.get("target")), str(e.get("kind")))
        for e in candidate.get("dependencies", {}).get("edges", [])
        if isinstance(e, dict)
    }
    added_edges = [
        {"source": s, "target": t, "kind": k}
        for s, t, k in sorted(cand_edges - base_edges)
    ]
    removed_edges = [
        {"source": s, "target": t, "kind": k}
        for s, t, k in sorted(base_edges - cand_edges)
    ]

    # Provenance diff
    base_prov_recs = {
        str(r.get("relative_path")): r
        for r in baseline.get("provenance", {}).get("records", [])
        if isinstance(r, dict)
    }
    cand_prov_recs = {
        str(r.get("relative_path")): r
        for r in candidate.get("provenance", {}).get("records", [])
        if isinstance(r, dict)
    }
    license_changes: list[dict[str, Any]] = []
    for rp in sorted(set(base_prov_recs) & set(cand_prov_recs)):
        bl = base_prov_recs[rp].get("license_id")
        cl = cand_prov_recs[rp].get("license_id")
        if bl != cl:
            license_changes.append(
                {"relative_path": rp, "baseline_license": bl, "candidate_license": cl}
            )
    newly_undocumented = [
        f["asset_path"]
        for f in new_findings
        if f.get("code") == "missing_provenance_record" and f.get("asset_path")
    ]

    failure_reasons: list[str] = []
    if rules.fail_on_new_errors and new_errors:
        failure_reasons.append(f"Introduced {len(new_errors)} new validation error(s).")
    if rules.fail_on_new_budget_breaches and new_budget_breaches:
        failure_reasons.append(
            f"Introduced {len(new_budget_breaches)} new budget threshold breach(es)."
        )
    if rules.fail_on_new_undocumented_provenance and newly_undocumented:
        failure_reasons.append(
            f"Introduced {len(newly_undocumented)} undocumented asset(s) without provenance."
        )
    if (
        rules.max_triangle_increase_total is not None
        and total_tri_delta > rules.max_triangle_increase_total
    ):
        failure_reasons.append(
            f"Project triangle increase ({total_tri_delta}) exceeds "
            f"max_triangle_increase_total ({rules.max_triangle_increase_total})."
        )
    if (
        rules.max_estimated_vram_increase_bytes is not None
        and total_vram_delta > rules.max_estimated_vram_increase_bytes
    ):
        failure_reasons.append(
            f"Project estimated VRAM increase ({total_vram_delta} B) exceeds "
            f"max_estimated_vram_increase_bytes ({rules.max_estimated_vram_increase_bytes} B)."
        )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "passed": len(failure_reasons) == 0,
        "failure_reasons": failure_reasons,
        "metadata_and_config_drift": metadata_drift,
        "summary_deltas": {
            "added_asset_count": len(added_paths),
            "removed_asset_count": len(removed_paths),
            "modified_asset_count": len(modified_assets),
            "disk_bytes_delta": total_disk_delta,
            "total_triangles_delta": total_tri_delta,
            "total_estimated_gpu_vram_delta_bytes": total_vram_delta,
            "new_finding_count": len(new_findings),
            "new_error_count": len(new_errors),
            "resolved_finding_count": len(resolved_findings),
            "new_budget_breach_count": len(new_budget_breaches),
        },
        "added_assets": added_paths,
        "removed_assets": removed_paths,
        "modified_assets": modified_assets,
        "geometry_regressions": geometry_regressions,
        "vram_regressions": vram_regressions,
        "new_findings": new_findings,
        "resolved_findings": resolved_findings,
        "dependency_changes": {
            "added_edges": added_edges,
            "removed_edges": removed_edges,
        },
        "provenance_changes": {
            "newly_undocumented_assets": sorted({str(x) for x in newly_undocumented}),
            "license_changes": license_changes,
        },
    }
