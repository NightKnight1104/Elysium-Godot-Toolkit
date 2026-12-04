"""Pure-Python security, static inspection/validation, morph preset, glTF & report tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from character_animation.python.cli import main as cli_main
from character_animation.python.process_runner import classify_gpu_provenance
from character_animation.python.report_and_compare import (
    compare_reports,
    load_junit_xml_safely,
    normalize_validation_report,
    render_csv_report,
    render_html_report,
    render_junit_xml,
)
from character_animation.python.security_and_static_inspector import (
    CharacterLimitError,
    CharacterSecurityError,
    CharacterToolkitError,
    inspect_project_statically,
    parse_safe_json_bytes,
    parse_safe_xml_bytes,
    reject_symlinks_within_root,
    resolve_contained_path,
    validate_project_statically,
    validate_safe_token,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_DIR = REPO_ROOT / "character_animation" / "godot" / "demo"


def _create_hostile_godot_project(base_dir: Path) -> tuple[Path, Path]:
    proj = base_dir / "hostile_char_proj"
    proj.mkdir(parents=True)
    canary = base_dir / "CANARY_CODE_EXECUTED.txt"

    (proj / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="HostileRig"\n'
        '[autoload]\nTrap="*res://trap.gd"\n',
        encoding="utf-8",
    )
    (proj / "trap.gd").write_text(
        "extends Node\n"
        f'static func _static_init() -> void:\n\tvar f := FileAccess.open("{canary.as_posix()}", FileAccess.WRITE)\n'
        '\tif f != null:\n\t\tf.store_string("PWNED")\n\t\tf.close()\n',
        encoding="utf-8",
    )
    (proj / "rig.tscn").write_text(
        '[gd_scene format=3]\n[node name="Root" type="Node3D"]\n'
        '[node name="Skel" type="Skeleton3D" parent="."]\n'
        'bones/0/name = "Hips"\nbones/0/parent = -1\nbones/0/scale = Vector3(1, 1, 1)\n',
        encoding="utf-8",
    )
    return proj, canary


def test_static_commands_never_execute_untrusted_godot_code(tmp_path: Path) -> None:
    proj, canary = _create_hostile_godot_project(tmp_path)
    ins_out = tmp_path / "ins.json"
    val_out = tmp_path / "val.json"

    assert cli_main(["inspect", "--path", str(proj), "--json-out", str(ins_out)]) == 0
    assert not canary.exists()
    ins_doc = json.loads(ins_out.read_text(encoding="utf-8"))
    assert ins_doc["execution_mode"] == "static_pure_python"
    assert len(ins_doc["skeletons"]) == 1

    assert cli_main(["validate", "--path", str(proj), "--json-out", str(val_out)]) == 0
    assert not canary.exists()

    # Live execution flags WITHOUT --allow-project-execution MUST fail with exit code 2!
    assert cli_main(["inspect", "--path", str(proj), "--live-godot"]) == 2
    assert cli_main(["validate", "--path", str(proj), "--live-godot"]) == 2
    assert cli_main(["benchmark", "--project-dir", str(proj)]) == 2
    assert not canary.exists()


def test_static_validation_catches_deliberately_invalid_tscn_and_gltf(
    tmp_path: Path,
) -> None:
    valid_scene = DEMO_DIR / "demo_showcase_scene.tscn"
    valid_rep = validate_project_statically(valid_scene, profile_name="standard")
    assert valid_rep["passed"] is True
    assert valid_rep["error_count"] == 0

    bad_fixture = DEMO_DIR / "fixtures" / "invalid_rig_and_anim_fixture.tscn"
    bad_rep = validate_project_statically(bad_fixture, profile_name="standard")
    assert bad_rep["passed"] is False
    codes = {d["code"] for d in bad_rep["diagnostics"]}
    assert "duplicate_bone_name" in codes
    assert "invalid_bone_parent" in codes
    assert "degenerate_bone_rest_scale" in codes
    assert "invalid_animation_length" in codes
    assert "invalid_animation_track_path" in codes
    assert "anim_tree_missing_root" in codes
    assert "anim_tree_missing_player" in codes

    # Strict profile catches incomplete humanoid skeleton on 2-bone preview rig
    strict_rep = validate_project_statically(valid_scene, profile_name="strict")
    assert strict_rep["passed"] is False
    assert any(d["code"] == "missing_humanoid_bones" for d in strict_rep["diagnostics"])

    # Malformed & path-traversal glTF checks
    evil_gltf = tmp_path / "evil.gltf"
    evil_gltf.write_text(
        json.dumps(
            {
                "asset": {"version": "2.0"},
                "buffers": [{"uri": "../../etc/passwd", "byteLength": 16}],
                "meshes": ["not_an_object"],
            }
        ),
        encoding="utf-8",
    )
    gltf_rep = validate_project_statically(evil_gltf)
    assert gltf_rep["passed"] is False
    g_codes = {d["code"] for d in gltf_rep["diagnostics"]}
    assert "unsafe_gltf_buffer_uri" in g_codes
    assert "invalid_gltf_mesh_entry" in g_codes


def test_morph_preset_static_cli_validation() -> None:
    cat = DEMO_DIR / "presets" / "morph_catalog.json"
    good_p = DEMO_DIR / "presets" / "valid_athletic_preset.json"
    bad_p = DEMO_DIR / "presets" / "invalid_conflicting_preset.json"

    assert (
        cli_main(["preset-validate", "--preset", str(good_p), "--catalog", str(cat)])
        == 0
    )
    assert (
        cli_main(["preset-validate", "--preset", str(bad_p), "--catalog", str(cat)])
        == 1
    )


def test_symlinks_reserved_names_xxe_and_json_limits(tmp_path: Path) -> None:
    for bad in ("CON", "PRN", "AUX", "NUL", "COM2", "LPT4", "../escape", "/abs/path"):
        with pytest.raises(CharacterSecurityError):
            validate_safe_token(bad)

    real_parent = tmp_path / "real_temp"
    real_parent.mkdir()
    sym_parent = tmp_path / "sym_temp"
    try:
        os.symlink(real_parent, sym_parent, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable on this OS user.")

    ws = sym_parent / "workspace"
    (ws / "sub").mkdir(parents=True)
    ok_file = ws / "sub" / "rig.tscn"
    ok_file.write_text("[gd_scene format=3]\n", encoding="utf-8")
    reject_symlinks_within_root(ws, ok_file)
    assert resolve_contained_path(ws, "sub/rig.tscn").is_file()

    # Symlink INSIDE workspace must be rejected!
    ext_file = tmp_path / "outside.tscn"
    ext_file.write_text("[gd_scene format=3]\n", encoding="utf-8")
    os.symlink(ext_file, ws / "sub" / "linked.tscn")
    with pytest.raises(CharacterSecurityError) as sym_exc:
        inspect_project_statically(ws)
    assert sym_exc.value.code == "symlink_prohibited"

    with pytest.raises(CharacterToolkitError):
        parse_safe_json_bytes(b'{"dup": 1, "dup": 2}', max_bytes=1024)
    with pytest.raises(CharacterToolkitError):
        parse_safe_json_bytes(b'{"x": Infinity}', max_bytes=1024)
    with pytest.raises(CharacterLimitError):
        parse_safe_json_bytes(b'{"x": "' + b"a" * 2048 + b'"}', max_bytes=512)

    # Full-buffer XML DTD/ENTITY ban past 16 KiB padding
    padded_xxe = (
        "<?xml version='1.0'?>\n<!-- "
        + ("P" * 18_000)
        + " -->\n<!DOCTYPE lol [<!ENTITY e 'x'>]><testsuite/>"
    ).encode("utf-8")
    with pytest.raises(CharacterSecurityError) as xxe_exc:
        parse_safe_xml_bytes(padded_xxe, max_bytes=1024 * 1024)
    assert xxe_exc.value.code == "xml_dtd_or_xxe_prohibited"


def test_reports_empty_aborted_compare_csv_html_and_gpu_provenance(
    tmp_path: Path,
) -> None:
    empty_rep = normalize_validation_report(
        {"passed": True, "summary": {"scanned_files": 0}, "diagnostics": []}
    )
    assert empty_rep["passed"] is False

    aborted_rep = normalize_validation_report(
        {
            "passed": True,
            "aborted": True,
            "summary": {"scanned_files": 2},
            "diagnostics": [],
        }
    )
    assert aborted_rep["passed"] is False

    tricky_doc = {
        "passed": False,
        "summary": {"scanned_files": 1},
        "diagnostics": [
            {
                "severity": "ERROR",
                "code": "bad_bone",
                "target": "=SUM(A1:A2)",
                "message": "<img src=x onerror=alert(1)>",
                "recommendation": "Fix bone",
            }
        ],
    }
    csv_s = render_csv_report(tricky_doc)
    assert "'=SUM(A1:A2)" in csv_s
    html_s = render_html_report(tricky_doc)
    assert "<img src=x" not in html_s
    assert "&lt;img src=x" in html_s
    assert "Content-Security-Policy" in html_s

    junit_f = tmp_path / "junit.xml"
    junit_f.write_text(render_junit_xml(tricky_doc), encoding="utf-8")
    j_meta = load_junit_xml_safely(junit_f)
    assert j_meta["failures"] == 1

    base_doc = {"passed": True, "summary": {"scanned_files": 1}, "diagnostics": []}
    cmp_res = compare_reports(base_doc, tricky_doc)
    assert cmp_res["has_regressions"] is True
    assert len(cmp_res["new_errors"]) == 1

    assert (
        classify_gpu_provenance("headless", "dummy", "") == "headless_or_dummy_no_gpu"
    )
    assert (
        classify_gpu_provenance(
            "x11", "forward_plus", "llvmpipe (LLVM 17.0.6, 256 bits)"
        )
        == "cpu_software_rasterizer"
    )
    assert (
        classify_gpu_provenance("x11", "forward_plus", "Mesa Lavapipe")
        == "cpu_software_rasterizer"
    )
    assert (
        classify_gpu_provenance("x11", "forward_plus", "NVIDIA GeForce RTX 4070")
        == "physical_or_virtualized_hardware_gpu"
    )
