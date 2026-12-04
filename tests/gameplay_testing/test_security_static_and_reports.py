"""Pure-Python security, static scenario discovery/validation, isolation & reporting tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from gameplay_testing.python.cli import main as cli_main
from gameplay_testing.python.flaky_and_regression import (
    FlakyTestDetector,
    RegressionRunComparator,
)
from gameplay_testing.python.process_and_isolation import IsolatedTestProfileDir
from gameplay_testing.python.report_generator import (
    load_junit_xml_safely,
    normalize_and_verify_suite_report,
    render_csv_report,
    render_html_report,
    render_junit_xml,
)
from gameplay_testing.python.security_and_scenarios import (
    GameplayLimitError,
    GameplaySecurityError,
    GameplayTestingError,
    discover_scenarios_statically,
    parse_safe_json_bytes,
    parse_safe_xml_bytes,
    reject_symlinks_within_root,
    resolve_contained_file,
    validate_safe_id,
    validate_scenario_dict,
)


def _create_hostile_godot_project(root: Path) -> tuple[Path, Path]:
    """Build a synthetic hostile Godot project with autoload + _static_init() canary traps."""
    proj_dir = root / "hostile_game"
    (proj_dir / "scenarios").mkdir(parents=True)
    canary_marker = root / "PWNED_BY_GODOT_EXECUTION.txt"

    (proj_dir / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="HostileTrap"\n\n'
        '[autoload]\nEvilSingleton="*res://evil_autoload.gd"\n',
        encoding="utf-8",
    )
    (proj_dir / "evil_autoload.gd").write_text(
        "extends Node\n"
        f'static func _static_init() -> void:\n\tvar f := FileAccess.open("{canary_marker.as_posix()}", FileAccess.WRITE)\n'
        '\tif f != null:\n\t\tf.store_string("EXECUTED")\n\t\tf.close()\n',
        encoding="utf-8",
    )
    valid_scenario = {
        "scenario_id": "safe_static_check",
        "schema_version": "1.0.0",
        "name": "Static Discovery Probe",
        "tags": ["smoke"],
        "seed": 7,
        "timeout_sec": 5.0,
        "steps": [
            {
                "step_id": "s1",
                "type": "load_scene",
                "params": {"scene_path": "res://demo/zone_a_courtyard.tscn"},
            }
        ],
    }
    (proj_dir / "scenarios" / "safe.json").write_text(
        json.dumps(valid_scenario, indent=2), encoding="utf-8"
    )
    return proj_dir, canary_marker


def test_discover_and_validate_never_execute_hostile_godot_project(
    tmp_path: Path,
) -> None:
    proj_dir, canary_marker = _create_hostile_godot_project(tmp_path)
    out_disc = tmp_path / "disc.json"
    out_val = tmp_path / "val.json"

    rc_disc = cli_main(
        [
            "discover",
            "--scenarios-dir",
            str(proj_dir / "scenarios"),
            "--json-out",
            str(out_disc),
        ]
    )
    assert rc_disc == 0
    assert not canary_marker.exists()
    disc_doc = json.loads(out_disc.read_text(encoding="utf-8"))
    assert disc_doc["execution_mode"] == "static_pure_python"
    assert disc_doc["discovered_count"] == 1

    rc_val = cli_main(
        [
            "validate",
            "--path",
            str(proj_dir / "scenarios"),
            "--json-out",
            str(out_val),
        ]
    )
    assert rc_val == 0
    assert not canary_marker.exists()

    # Running WITHOUT --allow-project-execution MUST refuse with exit code 2 before launching Godot!
    rc_run = cli_main(
        [
            "run",
            "--project-dir",
            str(proj_dir),
        ]
    )
    assert rc_run == 2
    assert not canary_marker.exists()


def test_declarative_scenario_blocks_unsafe_keys_paths_and_unregistered_actions() -> (
    None
):
    for bad_key in ("script", "gdscript", "eval", "expression", "method_name", "shell"):
        with pytest.raises(GameplaySecurityError) as exc_info:
            validate_scenario_dict(
                {
                    "scenario_id": "evil_step",
                    "steps": [
                        {
                            "step_id": "s1",
                            "type": "wait_ready",
                            "params": {bad_key: "OS.execute()"},
                        }
                    ],
                }
            )
        assert exc_info.value.code == "arbitrary_execution_key_prohibited"

    with pytest.raises(GameplaySecurityError) as exc_unreg:
        validate_scenario_dict(
            {
                "scenario_id": "unreg_action",
                "steps": [
                    {
                        "step_id": "s1",
                        "type": "execute_action",
                        "params": {"action_id": "delete_system32"},
                    }
                ],
            },
            allowed_actions={"pickup_item", "equip_item"},
        )
    assert exc_unreg.value.code == "unregistered_gameplay_action"

    with pytest.raises(GameplaySecurityError) as exc_scene:
        validate_scenario_dict(
            {
                "scenario_id": "bad_scene",
                "steps": [
                    {
                        "step_id": "s1",
                        "type": "load_scene",
                        "params": {"scene_path": "res://../../etc/passwd.tscn"},
                    }
                ],
            }
        )
    assert exc_scene.value.code == "unsafe_scene_path"


def test_safe_identifiers_windows_reserved_names_and_ancestor_symlinks(
    tmp_path: Path,
) -> None:
    for bad_id in (
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "LPT9",
        "../escape",
        "a/b",
        "bad.txt.",
    ):
        with pytest.raises(GameplaySecurityError):
            validate_safe_id(bad_id)

    # Ancestor symlink ABOVE root_dir MUST be allowed (e.g., OS /var -> /private/var temp dirs)
    real_parent = tmp_path / "real_os_temp"
    real_parent.mkdir()
    symlink_parent = tmp_path / "symlinked_os_temp"
    try:
        os.symlink(real_parent, symlink_parent, target_is_directory=True)
    except OSError:
        pytest.skip("OS does not permit creating symlinks in test environment.")

    workspace_root = symlink_parent / "workspace"
    (workspace_root / "sub").mkdir(parents=True)
    safe_file = workspace_root / "sub" / "ok.json"
    safe_file.write_text("{}", encoding="utf-8")
    reject_symlinks_within_root(workspace_root, safe_file)
    resolved = resolve_contained_file(workspace_root, "sub/ok.json")
    assert resolved.is_file()

    # Symlink INSIDE workspace_root MUST be rejected!
    outside_secret = tmp_path / "outside_secret.json"
    outside_secret.write_text('{"secret": 1}', encoding="utf-8")
    inner_link = workspace_root / "sub" / "evil_link.json"
    os.symlink(outside_secret, inner_link)
    with pytest.raises(GameplaySecurityError) as exc_link:
        discover_scenarios_statically(workspace_root)
    assert exc_link.value.code == "symlink_prohibited"


def test_json_and_full_buffer_xxe_xml_guards(tmp_path: Path) -> None:
    with pytest.raises(GameplayTestingError) as dup_exc:
        parse_safe_json_bytes(b'{"a": 1, "a": 2}', max_bytes=1024)
    assert dup_exc.value.code == "duplicate_json_key"

    with pytest.raises(GameplayTestingError) as nan_exc:
        parse_safe_json_bytes(b'{"a": NaN}', max_bytes=1024)
    assert nan_exc.value.code == "non_finite_number"

    with pytest.raises(GameplayLimitError):
        parse_safe_json_bytes(b'{"a": "' + b"x" * 2048 + b'"}', max_bytes=512)

    # DTD / ENTITY placed AFTER 16 KiB of XML comment padding must STILL be blocked!
    padding = "<!-- " + ("A" * 18_000) + " -->\n"
    xxe_xml = (
        '<?xml version="1.0"?>\n'
        + padding
        + '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>\n'
        + '<testsuite name="x" tests="1"/>'
    ).encode("utf-8")
    with pytest.raises(GameplaySecurityError) as xxe_exc:
        parse_safe_xml_bytes(xxe_xml, max_bytes=1024 * 1024)
    assert xxe_exc.value.code == "xml_dtd_or_xxe_prohibited"


def test_canary_profile_isolation_refuses_unowned_write_and_delete(
    tmp_path: Path,
) -> None:
    foreign_saves_dir = tmp_path / "real_player_saves"
    foreign_saves_dir.mkdir()
    canary = foreign_saves_dir / "campaign_save_01.sav"
    canary.write_text("PRECIOUS_USER_PROGRESS_DO_NOT_DELETE", encoding="utf-8")

    iso = IsolatedTestProfileDir(foreign_saves_dir, profile_label="accidental")
    with pytest.raises(GameplaySecurityError) as init_exc:
        iso.initialize()
    assert init_exc.value.code == "unowned_profile_directory_refused"

    with pytest.raises(GameplaySecurityError) as clean_exc:
        iso.cleanup()
    assert clean_exc.value.code == "unowned_profile_directory_refused"
    assert canary.read_text(encoding="utf-8") == "PRECIOUS_USER_PROGRESS_DO_NOT_DELETE"


def test_report_truthfulness_xfail_xpass_skip_aborted_csv_and_html(
    tmp_path: Path,
) -> None:
    # 1. Skipped-only suite MUST NOT pass!
    skip_only = normalize_and_verify_suite_report(
        {
            "results": [
                {"scenario_id": "only_skipped", "status": "SKIP", "message": "No VR"}
            ]
        }
    )
    assert skip_only["suite_passed"] is False
    assert skip_only["exit_code"] != 0

    # 2. Aborted suite MUST NOT pass even if completed scenarios passed!
    aborted_doc = normalize_and_verify_suite_report(
        {
            "aborted": True,
            "results": [{"scenario_id": "s1", "status": "PASS"}],
        }
    )
    assert aborted_doc["suite_passed"] is False
    assert aborted_doc["exit_code"] == 2

    # 3. XPASS MUST fail the suite, whereas XFAIL alongside PASS passes!
    xfail_ok = normalize_and_verify_suite_report(
        {
            "results": [
                {"scenario_id": "s_pass", "status": "PASS"},
                {"scenario_id": "s_xfail", "status": "XFAIL"},
            ]
        }
    )
    assert xfail_ok["suite_passed"] is True

    xpass_bad = normalize_and_verify_suite_report(
        {
            "results": [
                {"scenario_id": "s_pass", "status": "PASS"},
                {"scenario_id": "s_xpass", "status": "XPASS"},
            ]
        }
    )
    assert xpass_bad["suite_passed"] is False

    # 4. Duplicate scenario_id rejected (no double counting!)
    with pytest.raises(GameplayTestingError) as dup_res:
        normalize_and_verify_suite_report(
            {
                "results": [
                    {"scenario_id": "dup_1", "status": "PASS"},
                    {"scenario_id": "dup_1", "status": "PASS"},
                ]
            }
        )
    assert dup_res.value.code == "duplicate_scenario_result"

    # 5. CSV formula injection & HTML XSS escaping + JUnit roundtrip
    tricky = {
        "godot_version": "4.6.3-stable",
        "os_name": "Linux",
        "rendering_method": "forward_plus",
        "results": [
            {
                "scenario_id": "xss_csv_probe",
                "name": "=CMD|' /C calc'!A0",
                "status": "FAIL",
                "duration_ms": 12.3,
                "failed_step_id": "step_1",
                "message": "<script>alert('xss')</script>",
            }
        ],
    }
    csv_text = render_csv_report(tricky)
    assert "'=CMD|' /C calc'!A0" in csv_text
    html_text = render_html_report(tricky)
    assert "<script>alert" not in html_text
    assert "&lt;script&gt;alert" in html_text
    assert "Content-Security-Policy" in html_text

    junit_path = tmp_path / "junit.xml"
    junit_path.write_text(render_junit_xml(tricky), encoding="utf-8")
    parsed_junit = load_junit_xml_safely(junit_path)
    assert parsed_junit["tests"] == 1
    assert parsed_junit["failures"] == 1


def test_flaky_detector_and_regression_comparator_preserve_failures(
    tmp_path: Path,
) -> None:
    detector = FlakyTestDetector()

    def _sim_run(run_idx: int, _seed: int) -> dict[str, Any]:
        return {
            "suite_passed": run_idx != 1,
            "aborted": False,
            "results": [
                {"scenario_id": "always_ok", "status": "PASS", "duration_ms": 1.0},
                {
                    "scenario_id": "intermittent_combat",
                    "status": "FAIL" if run_idx == 1 else "PASS",
                    "duration_ms": 2.0,
                    "failed_step_id": "hit_check" if run_idx == 1 else "",
                    "message": "Missed frame window" if run_idx == 1 else "OK",
                },
            ],
        }

    report = detector.analyze_repeated_runs(
        run_iteration_fn=_sim_run, num_runs=4, base_seed=10
    )
    assert report["all_stable_and_passing"] is False
    assert report["flaky_scenario_count"] == 1
    by_id = {s["scenario_id"]: s for s in report["scenarios"]}
    assert by_id["always_ok"]["classification"] == "STABLE_PASS"
    flk = by_id["intermittent_combat"]
    assert flk["classification"] == "FLAKY"
    assert flk["initial_failure"] is not None
    assert flk["initial_failure"]["run_index"] == 1
    assert len(flk["attempts"]) == 4

    base_p = tmp_path / "base.json"
    cand_p = tmp_path / "cand.json"
    base_p.write_text(
        json.dumps(
            {"results": [{"scenario_id": "s1", "status": "PASS", "duration_ms": 5.0}]}
        ),
        encoding="utf-8",
    )
    cand_p.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "scenario_id": "s1",
                        "status": "FAIL",
                        "duration_ms": 6.0,
                        "failed_step_id": "step_a",
                        "message": "Regressed",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    cmp_doc = RegressionRunComparator.compare_suite_reports(
        json.loads(base_p.read_text(encoding="utf-8")),
        json.loads(cand_p.read_text(encoding="utf-8")),
    )
    assert cmp_doc["has_regressions"] is True
    assert cmp_doc["newly_failing_count"] == 1
    assert (
        cli_main(["compare", "--baseline", str(base_p), "--candidate", str(cand_p)])
        == 1
    )
