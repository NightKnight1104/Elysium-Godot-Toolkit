"""Budgets (JSON/TOML), LOD chains, dependency graphs, SPDX provenance, and comparison tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PIL import Image

from asset_pipeline.python.audit_engine import AuditConfig, run_project_audit
from asset_pipeline.python.budgets_and_lod import (
    BudgetPolicy,
    _parse_minimal_toml,
    validate_lod_groups,
)
from asset_pipeline.python.comparison import (
    RegressionThresholds,
    compare_audit_reports,
)
from asset_pipeline.python.gltf_inspector import inspect_gltf_or_glb
from asset_pipeline.python.provenance_db import (
    render_attribution_csv,
    render_attribution_markdown,
    validate_provenance,
)
from asset_pipeline.python.safety import AssetPipelineError
from asset_pipeline.python.scanner import scan_asset_directory
from asset_pipeline.python.synthetic_fixtures import build_box_glb, build_uv_sphere_glb


def test_budget_profiles_json_and_toml_parity() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    json_pol = BudgetPolicy.from_profile_and_config(
        config_path=repo_root / "asset_pipeline" / "examples" / "budgets_example.json"
    )
    toml_pol = BudgetPolicy.from_profile_and_config(
        config_path=repo_root / "asset_pipeline" / "examples" / "budgets_example.toml"
    )
    assert json_pol.to_dict() == toml_pol.to_dict()
    assert json_pol.to_dict()["is_starter_example"] is True

    # Also verify Python 3.10 fallback minimal TOML parser on the example file
    raw_toml = (
        repo_root / "asset_pipeline" / "examples" / "budgets_example.toml"
    ).read_text(encoding="utf-8")
    fallback_parsed = _parse_minimal_toml(raw_toml)
    assert fallback_parsed["thresholds"]["max_triangles_per_asset"] == 20000

    # Verify asset > directory > category > base override precedence
    char_lim = json_pol.resolve_for_asset("demo_assets/characters/hero.glb", "model_3d")
    assert char_lim.max_triangles_per_asset == 45000
    statue_lim = json_pol.resolve_for_asset(
        "demo_assets/models/statue_highpoly_overbudget.glb", "model_3d"
    )
    assert statue_lim.max_triangles_per_asset == 500


def test_lod_group_validation_good_and_bad_chains(tmp_path: Path) -> None:
    # Good chain: rock_lod0 (168 tris), rock_lod1 (80 tris), rock_lod2 (12 tris)
    p0 = tmp_path / "rock_lod0.glb"
    p1 = tmp_path / "rock_lod1.glb"
    p2 = tmp_path / "rock_lod2.glb"
    p0.write_bytes(build_uv_sphere_glb(8, 12, 0.5))
    p1.write_bytes(build_uv_sphere_glb(6, 8, 0.5))
    p2.write_bytes(build_box_glb((1.0, 1.0, 1.0)))

    # Bad chain: crate_lod0 (12 tris, 1 mat), crate_LOD2 (80 tris, shifted origin, missing lod1, mixed case)
    b0 = tmp_path / "crate_lod0.glb"
    b2 = tmp_path / "crate_LOD2.glb"
    b0.write_bytes(
        build_box_glb((1.0, 1.0, 1.0), offset=(0.0, 0.0, 0.0), material_count=1)
    )
    b2.write_bytes(
        build_box_glb((1.0, 1.0, 1.0), offset=(5.0, 0.0, 0.0), material_count=1)
    )

    geom_map = {
        p.name: inspect_gltf_or_glb(p, scan_root=tmp_path) for p in (p0, p1, p2, b0, b2)
    }
    res = validate_lod_groups(geom_map, BudgetPolicy())
    assert res["lod_group_count"] == 2
    codes = {f["code"] for f in res["findings"]}
    assert "inconsistent_lod_naming" in codes
    assert "missing_lod_level" in codes
    assert "lod_non_decreasing_triangles" in codes
    assert "lod_bounds_or_origin_mismatch" in codes


def test_dependency_graph_cycles_case_mismatch_uids_and_uncertain_orphans(
    tmp_path: Path,
) -> None:
    proj = tmp_path / "dep_proj"
    (proj / "textures").mkdir(parents=True)
    Image.new("RGB", (16, 16), (255, 0, 0)).save(
        proj / "textures" / "albedo.png", format="PNG"
    )
    Image.new("RGB", (16, 16), (0, 255, 0)).save(
        proj / "textures" / "orphan_hint.png", format="PNG"
    )

    # Duplicate UID + circular dependency between mat_a.tres <-> mat_b.tres
    (proj / "mat_a.tres").write_text(
        '[gd_resource type="StandardMaterial3D" format=3 uid="uid://dup001"]\n'
        '[ext_resource type="Resource" path="res://mat_b.tres" id="1"]\n'
        '[ext_resource type="Texture2D" path="res://Textures/Albedo.png" id="2"]\n',
        encoding="utf-8",
    )
    (proj / "mat_b.tres").write_text(
        '[gd_resource type="StandardMaterial3D" format=3 uid="uid://dup001"]\n'
        '[ext_resource type="Resource" path="res://mat_a.tres" id="1"]\n'
        '[ext_resource type="Texture2D" path="res://missing.png" id="2"]\n'
        '[ext_resource type="Texture2D" path="user://illegal_runtime.png" id="3"]\n',
        encoding="utf-8",
    )

    report = run_project_audit(proj, AuditConfig())
    dep = report["dependencies"]
    dep_codes = {f["code"] for f in dep["findings"]}

    assert "circular_resource_dependency" in dep_codes
    assert "duplicate_resource_uid" in dep_codes
    assert "case_sensitivity_path_mismatch" in dep_codes
    assert "missing_external_dependency" in dep_codes
    assert "invalid_resource_uri" in dep_codes
    assert "potentially_unreferenced_asset" in dep_codes

    # Potential orphans MUST NEVER be classified as confirmed errors
    orphan_findings = [
        f for f in dep["findings"] if f["code"] == "potentially_unreferenced_asset"
    ]
    assert all(f["severity"] == "info" for f in orphan_findings)
    assert all(
        o["certainty"] == "potential_orphan_dynamic_load_possible"
        for o in dep["potential_orphans"]
    )


def test_provenance_validation_and_attribution_exports(tmp_path: Path) -> None:
    proj = tmp_path / "prov_proj"
    proj.mkdir()
    a_p = proj / "hero.glb"
    b_p = proj / "cc_by_tex.png"
    c_p = proj / "undocumented.png"
    a_p.write_bytes(build_box_glb())
    Image.new("RGB", (16, 16), (1, 2, 3)).save(b_p, format="PNG")
    Image.new("RGB", (16, 16), (4, 5, 6)).save(c_p, format="PNG")

    a_sha = hashlib.sha256(a_p.read_bytes()).hexdigest()
    inv = scan_asset_directory(proj)

    records = [
        {
            "asset_name": "=FormulaInjectHero",
            "relative_path": "hero.glb",
            "source_url": "https://example.org/hero",
            "author": "Alice",
            "source_version": "1.0",
            "license_id": "MIT",
            "attribution_requirements": "Copyright 2026 Alice (MIT)",
            "acquired_date": "2026-11-30",
            "original_sha256": "0" * 64,
            "current_sha256": "f" * 64,  # Intentional mismatch with disk!
            "modification_history": [],  # Missing modification history despite orig != actual!
            "verification_status": "verified",
            "redistribution_confirmed": True,
            "notes": "",
        },
        {
            "asset_name": "CC-BY Texture",
            "relative_path": "cc_by_tex.png",
            "source_url": "https://example.org/tex",
            "author": "Bob",
            "source_version": "1.0",
            "license_id": "CC-BY-NC-4.0",
            "attribution_requirements": "",  # Missing attribution on CC-BY!
            "acquired_date": "2026-11-30",
            "original_sha256": a_sha,
            "current_sha256": hashlib.sha256(b_p.read_bytes()).hexdigest(),
            "modification_history": ["Resized"],
            "verification_status": "pending_review",
            "redistribution_confirmed": False,
            "notes": "",
        },
        {
            "asset_name": "Deleted Old Asset",
            "relative_path": "deleted.glb",
            "source_url": "",
            "author": "Alice",
            "source_version": "1.0",
            "license_id": "CC0-1.0",
            "attribution_requirements": "",
            "acquired_date": "2026-11-30",
            "original_sha256": a_sha,
            "current_sha256": a_sha,
            "modification_history": [],
            "verification_status": "verified",
            "redistribution_confirmed": True,
            "notes": "",
        },
    ]

    prov = validate_provenance(inv, records, strict_provenance=True)
    codes = {f["code"] for f in prov["findings"]}
    assert "missing_provenance_record" in codes
    assert "provenance_checksum_mismatch" in codes
    assert "unrecorded_asset_modification" in codes
    assert "missing_attribution_requirements" in codes
    assert "restricted_spdx_license" in codes
    assert "redistribution_not_confirmed" in codes
    assert "stale_provenance_record" in codes

    md = render_attribution_markdown(prov)
    csv_txt = render_attribution_csv(prov)
    assert "NOT legal advice" in md
    assert "'=FormulaInjectHero" in csv_txt


def test_audit_regression_comparison_and_schema_guard(tmp_path: Path) -> None:
    p_base = tmp_path / "base"
    p_cand = tmp_path / "cand"
    p_base.mkdir()
    p_cand.mkdir()

    (p_base / "prop.glb").write_bytes(build_box_glb())  # 12 tris
    (p_cand / "prop.glb").write_bytes(build_uv_sphere_glb(20, 24, 0.5))  # 912 tris
    Image.new("RGBA", (64, 64), (10, 10, 10, 255)).save(
        p_cand / "new_tex.png", format="PNG"
    )
    (p_cand / "broken.glb").write_bytes(b"glTF_broken")

    base_rep = run_project_audit(p_base, AuditConfig())
    cand_rep = run_project_audit(p_cand, AuditConfig())

    cmp = compare_audit_reports(
        base_rep,
        cand_rep,
        thresholds=RegressionThresholds(
            fail_on_new_errors=True,
            max_triangle_increase_total=100,
            max_estimated_vram_increase_bytes=1024,
        ),
    )
    assert cmp["passed"] is False
    assert cmp["summary_deltas"]["added_asset_count"] == 2
    assert cmp["summary_deltas"]["modified_asset_count"] == 1
    assert cmp["summary_deltas"]["total_triangles_delta"] > 100
    assert cmp["summary_deltas"]["new_error_count"] >= 1

    # Incompatible major schema_version must raise AssetPipelineError (exit code 2)
    bad_schema = {**base_rep, "schema_version": "2.0.0"}
    with pytest.raises(AssetPipelineError):
        compare_audit_reports(bad_schema, cand_rep)
