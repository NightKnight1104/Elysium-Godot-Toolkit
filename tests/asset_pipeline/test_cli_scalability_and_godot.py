"""CLI subcommand exit codes, bounded 250-asset scalability, and Godot 4.6.3 & 4.7.2 live tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import tracemalloc
from pathlib import Path

import pytest
from PIL import Image

from asset_pipeline.python.audit_engine import AuditConfig, run_project_audit
from asset_pipeline.python.cli import main as cli_main
from asset_pipeline.python.scanner import ScanOptions
from asset_pipeline.python.synthetic_fixtures import build_box_glb

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_PROJECT = REPO_ROOT / "asset_pipeline" / "godot"


def test_cli_all_subcommands_and_exit_codes(tmp_path: Path) -> None:
    scan_json = tmp_path / "scan_out.json"
    cache_json = tmp_path / "cache.json"
    assert (
        cli_main(
            [
                "scan",
                "--project-root",
                str(DEMO_PROJECT),
                "--cache-file",
                str(cache_json),
                "--output-json",
                str(scan_json),
            ]
        )
        == 0
    )
    assert scan_json.is_file()

    # Valid demo project passes `validate` (exit code 0) when warnings are allowed
    val_dir = tmp_path / "val_bundle"
    assert (
        cli_main(
            [
                "validate",
                "--project-root",
                str(DEMO_PROJECT),
                "--output-dir",
                str(val_dir),
            ]
        )
        == 0
    )
    assert (val_dir / "audit_report.json").is_file()
    assert (val_dir / "inventory.csv").is_file()
    assert (val_dir / "findings.csv").is_file()
    assert (val_dir / "report.html").is_file()
    assert (val_dir / "ATTRIBUTION.md").is_file()

    # Including quarantined invalid fixtures triggers validation errors -> exit code 1
    bad_json = tmp_path / "cand_bad.json"
    assert (
        cli_main(
            [
                "validate",
                "--project-root",
                str(DEMO_PROJECT),
                "--include-quarantined",
                "--output-json",
                str(bad_json),
            ]
        )
        == 1
    )

    # `inventory`, `dependencies`, `provenance`, `report`, and `compare`
    inv_csv = tmp_path / "inv.csv"
    assert (
        cli_main(
            [
                "inventory",
                "--project-root",
                str(DEMO_PROJECT),
                "--output-csv",
                str(inv_csv),
            ]
        )
        == 0
    )
    assert inv_csv.is_file()

    dep_json = tmp_path / "deps.json"
    assert (
        cli_main(
            [
                "dependencies",
                "--project-root",
                str(DEMO_PROJECT),
                "--output-json",
                str(dep_json),
            ]
        )
        == 0
    )

    prov_dir = tmp_path / "prov_out"
    assert (
        cli_main(
            [
                "provenance",
                "--project-root",
                str(DEMO_PROJECT),
                "--strict-provenance",
                "--output-dir",
                str(prov_dir),
            ]
        )
        == 0
    )
    assert (prov_dir / "ATTRIBUTION.md").is_file()

    rep_dir = tmp_path / "from_json_report"
    assert (
        cli_main(
            [
                "report",
                "--input-json",
                str(val_dir / "audit_report.json"),
                "--output-dir",
                str(rep_dir),
            ]
        )
        == 0
    )
    assert (rep_dir / "report.html").is_file()

    # Self-comparison passes (exit 0); baseline vs broken candidate fails (exit 1)
    cmp_ok = tmp_path / "cmp_ok.json"
    cmp_html = tmp_path / "cmp_fail.html"
    assert (
        cli_main(
            [
                "compare",
                "--baseline",
                str(val_dir / "audit_report.json"),
                "--candidate",
                str(val_dir / "audit_report.json"),
                "--output-json",
                str(cmp_ok),
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "compare",
                "--baseline",
                str(val_dir / "audit_report.json"),
                "--candidate",
                str(bad_json),
                "--output-html",
                str(cmp_html),
            ]
        )
        == 1
    )
    assert cmp_html.is_file()

    # Technical / security errors return exit code 2
    assert (
        cli_main(
            [
                "validate",
                "--project-root",
                str(DEMO_PROJECT),
                "--require-godot",
                "--godot-bin",
                "/nonexistent/godot-binary",
            ]
        )
        == 2
    )
    assert (
        cli_main(
            [
                "validate",
                "--project-root",
                str(DEMO_PROJECT),
                "--output-dir",
                str(DEMO_PROJECT / "inside_scan_root"),
            ]
        )
        == 2
    )


def test_headless_unavailable_honesty_without_godot(tmp_path: Path) -> None:
    proj = tmp_path / "bin_proj"
    proj.mkdir()
    (proj / "opaque_mesh.res").write_bytes(b"RSRC_BINARY_PLACEHOLDER")
    rep = run_project_audit(proj, AuditConfig(godot_bin=""))
    assert rep["godot_inspection"]["available"] is False
    assert rep["godot_inspection"]["measurement_precision"] == "unavailable"
    asset_geom = rep["assets"][0]["geometry"]
    assert asset_geom["measurement_precision"] == "unavailable"
    assert asset_geom["triangle_count"] is None


def test_bounded_scalability_250_synthetic_assets(tmp_path: Path) -> None:
    lib = tmp_path / "scale_250"
    (lib / "models").mkdir(parents=True)
    (lib / "textures").mkdir(parents=True)

    glb_blob = build_box_glb((1.0, 1.0, 1.0))
    for i in range(125):
        (lib / "models" / f"prop_{i:03d}.glb").write_bytes(glb_blob)
        img = Image.new("RGBA", (32, 32), ((i * 7) % 255, (i * 13) % 255, 90, 255))
        img.save(lib / "textures" / f"tex_{i:03d}.png", format="PNG")

    cache_p = tmp_path / "scale_cache.json"
    tracemalloc.start()
    t0 = time.perf_counter()
    rep1 = run_project_audit(
        lib,
        AuditConfig(scan_options=ScanOptions(), cache_path=cache_p),
    )
    elapsed_cold_s = time.perf_counter() - t0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    t1 = time.perf_counter()
    rep2 = run_project_audit(
        lib,
        AuditConfig(scan_options=ScanOptions(), cache_path=cache_p),
    )
    elapsed_warm_s = time.perf_counter() - t1

    assert rep1["summary"]["total_files"] == 250
    assert rep1["summary"]["total_triangles_exact"] == 125 * 12
    assert rep2["inventory"]["cache_stats"]["hits"] == 250
    assert elapsed_cold_s < 15.0
    assert elapsed_warm_s <= elapsed_cold_s + 1.0
    assert peak_bytes < 128 * 1024 * 1024


@pytest.mark.parametrize("godot_exe", ["godot-4.6.3", "godot-4.7.2"])
def test_python_godot_headless_bridge_both_versions(
    godot_exe: str, tmp_path: Path
) -> None:
    resolved = shutil.which(godot_exe)
    if resolved is None:
        pytest.skip(f"{godot_exe} not installed in environment")

    rep = run_project_audit(
        DEMO_PROJECT,
        AuditConfig(godot_bin=resolved, require_godot=True),
    )
    assert rep["godot_inspection"]["available"] is True
    assert rep["godot_inspection"]["inspected_count"] >= 2
    scene_entry = next(
        a
        for a in rep["assets"]
        if a["relative_path"] == "demo_assets/scenes/showcase_valid.tscn"
    )
    assert (
        scene_entry["godot_native"]["scene_metrics"]["inspected_via"]
        == "SceneState_non_instantiating"
    )
    assert scene_entry["godot_native"]["scene_metrics"]["embedded_triangle_count"] == 12


@pytest.mark.parametrize("godot_exe", ["godot-4.6.3", "godot-4.7.2"])
@pytest.mark.parametrize("mode", ["headless", "gl_compatibility", "forward_plus"])
def test_godot_editor_plugin_and_panel_across_versions_and_renderers(
    godot_exe: str, mode: str, tmp_path: Path
) -> None:
    resolved = shutil.which(godot_exe)
    if resolved is None:
        pytest.skip(f"{godot_exe} not installed in environment")
    if mode != "headless" and shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run not installed in environment")

    proj_copy = tmp_path / f"proj_{godot_exe}_{mode}"
    shutil.copytree(DEMO_PROJECT, proj_copy)
    home_dir = tmp_path / f"home_{godot_exe}_{mode}"
    home_dir.mkdir()

    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["XDG_DATA_HOME"] = str(home_dir / ".local" / "share")
    env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
    env["XDG_CACHE_HOME"] = str(home_dir / ".cache")

    imp = subprocess.run(
        [resolved, "--headless", "--path", str(proj_copy), "--import"],
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert imp.returncode == 0, imp.stderr

    export_dir = tmp_path / f"export_{godot_exe}_{mode}"
    if mode == "headless":
        cmd = [
            resolved,
            "--headless",
            "--path",
            str(proj_copy),
            "--script",
            "res://tests/test_asset_pipeline_godot.gd",
            "--",
            "--export-dir",
            str(export_dir),
        ]
    elif mode == "gl_compatibility":
        cmd = [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1280x720x24",
            resolved,
            "--path",
            str(proj_copy),
            "--rendering-method",
            "gl_compatibility",
            "--rendering-driver",
            "opengl3",
            "--script",
            "res://tests/test_asset_pipeline_godot.gd",
            "--",
            "--expect-renderer",
            "gl_compatibility",
            "--export-dir",
            str(export_dir),
        ]
    else:
        cmd = [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1280x720x24",
            resolved,
            "--path",
            str(proj_copy),
            "--rendering-method",
            "forward_plus",
            "--rendering-driver",
            "vulkan",
            "--script",
            "res://tests/test_asset_pipeline_godot.gd",
            "--",
            "--expect-renderer",
            "forward_plus",
            "--export-dir",
            str(export_dir),
        ]

    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "SCRIPT ERROR" not in proc.stderr, proc.stderr
    assert "Compile Error" not in proc.stderr, proc.stderr
    assert "[PASS] All Godot Asset Pipeline & Editor Panel tests passed." in proc.stdout

    # Verify exported JSON, CSV, and HTML from the panel
    exported_json = export_dir / "audit_report.json"
    assert exported_json.is_file()
    assert (export_dir / "findings.csv").is_file()
    assert (export_dir / "report.html").is_file()
    parsed = json.loads(exported_json.read_text(encoding="utf-8"))
    assert parsed["schema_version"] == "1.0.0"


def test_native_resource_screening_rules(tmp_path: Path) -> None:
    from asset_pipeline.python.godot_bridge import screen_native_resource

    plain = tmp_path / "plain.tres"
    plain.write_text('[gd_resource type="Resource" format=3]\n\n[resource]\n')
    embedded = tmp_path / "embedded.tres"
    embedded.write_text(
        '[gd_resource type="Resource" format=3]\n\n'
        '[sub_resource type="GDScript" id="s"]\nscript/source = "extends Resource"\n\n'
        '[resource]\nscript = SubResource("s")\n'
    )
    compressed = tmp_path / "packed.scn"
    compressed.write_bytes(b"RSCC" + b"\x00" * 32)
    assert screen_native_resource(plain) is None
    assert screen_native_resource(embedded) == "embedded_script_not_loaded"
    assert (
        screen_native_resource(compressed)
        == "compressed_binary_resource_not_screenable"
    )


@pytest.mark.parametrize("godot_exe", ["godot-4.6.3", "godot-4.7.2"])
def test_godot_bridge_never_executes_scanned_project_code(
    godot_exe: str, tmp_path: Path
) -> None:
    """Negative regression: untrusted embedded scripts and autoloads must never run."""
    resolved = shutil.which(godot_exe)
    if resolved is None:
        pytest.skip(f"{godot_exe} not installed in environment")

    marker_dir = tmp_path / "markers"
    marker_dir.mkdir()
    static_marker = (marker_dir / "static_init.txt").as_posix()
    autoload_marker = (marker_dir / "autoload.txt").as_posix()

    proj = tmp_path / "untrusted"
    proj.mkdir()
    (proj / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="Untrusted"\n\n'
        '[autoload]\nProbe="*res://probe_scene.tscn"\n',
        encoding="utf-8",
    )
    (proj / "probe_item.tres").write_text(
        '[gd_resource type="Resource" load_steps=2 format=3]\n\n'
        '[sub_resource type="GDScript" id="s1"]\n'
        'script/source = "extends Resource\n'
        "static var _probe = _mark()\n"
        "static func _mark():\n"
        f'\tFileAccess.open(\\"{static_marker}\\", FileAccess.WRITE).store_string(\\"x\\")\n'
        '\treturn 1\n"\n\n'
        '[resource]\nscript = SubResource("s1")\n',
        encoding="utf-8",
    )
    (proj / "probe_scene.tscn").write_text(
        "[gd_scene load_steps=2 format=3]\n\n"
        '[sub_resource type="GDScript" id="s1"]\n'
        'script/source = "extends Node\n'
        "func _init():\n"
        f'\tFileAccess.open(\\"{autoload_marker}\\", FileAccess.WRITE).store_string(\\"x\\")\n'
        '"\n\n'
        '[node name="Probe" type="Node"]\nscript = SubResource("s1")\n',
        encoding="utf-8",
    )
    (proj / "plain.tres").write_text(
        '[gd_resource type="Resource" format=3]\n\n[resource]\n', encoding="utf-8"
    )

    rep = run_project_audit(proj, AuditConfig(godot_bin=resolved, require_godot=True))

    assert not (marker_dir / "static_init.txt").exists()
    assert not (marker_dir / "autoload.txt").exists()
    assert rep["godot_inspection"]["available"] is True
    # The script-free resource is still inspected natively.
    assert rep["godot_inspection"]["inspected_count"] == 1
    skipped = {
        a["relative_path"]
        for a in rep["assets"]
        for f in a["findings"]
        if f["code"] == "native_inspection_skipped"
    }
    assert skipped == {"probe_item.tres", "probe_scene.tscn"}
