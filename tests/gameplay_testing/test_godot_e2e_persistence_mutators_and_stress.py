"""Live Godot 4.6.3 & 4.7.2 E2E, two-process restart persistence, mutators, Xvfb & stress tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from gameplay_testing.python.cli import main as cli_main
from gameplay_testing.python.process_and_isolation import (
    GodotTestProcessManager,
    IsolatedTestProfileDir,
)
from gameplay_testing.python.report_generator import (
    load_junit_xml_safely,
    write_requested_reports,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GODOT_PROJECT_DIR = REPO_ROOT / "gameplay_testing" / "godot"
HARNESS_RES = "res://demo/demo_e2e_harness.gd"


def _discover_godot_binaries() -> list[str]:
    env_bin = os.environ.get("GODOT_BIN", "").strip()
    if env_bin:
        return [env_bin]
    found = [b for b in ("godot-4.6.3", "godot-4.7.2") if shutil.which(b)]
    if found:
        return found
    fallback = shutil.which("godot")
    return [fallback] if fallback else []


GODOT_BINARIES = _discover_godot_binaries()
pytestmark = pytest.mark.skipif(
    len(GODOT_BINARIES) == 0, reason="No Godot 4 binary installed in test environment."
)


@pytest.fixture(scope="session", autouse=True)
def _ensure_godot_project_imported(tmp_path_factory: pytest.TempPathFactory) -> None:
    if not GODOT_BINARIES:
        return
    import_sb = IsolatedTestProfileDir(
        tmp_path_factory.mktemp("godot_import_sb") / "profile", profile_label="import"
    )
    import_sb.initialize()
    env = import_sb.build_isolated_os_env()
    subprocess.run(
        [GODOT_BINARIES[0], "--headless", "--path", str(GODOT_PROJECT_DIR), "--import"],
        env=env,
        cwd=str(GODOT_PROJECT_DIR),
        check=True,
        timeout=60.0,
    )


@pytest.mark.parametrize("godot_bin", GODOT_BINARIES)
def test_e2e_suite_in_engine_units_canary_safety_and_all_reports(
    godot_bin: str, tmp_path: Path
) -> None:
    canary_dir = tmp_path / "protected_user_saves"
    canary_dir.mkdir()
    canary_file = canary_dir / "DO_NOT_TOUCH_USER_SAVE.json"
    canary_file.write_text('{"hero_level": 99}', encoding="utf-8")

    sb = IsolatedTestProfileDir(tmp_path / "isolated_prof", profile_label="e2e")
    sb.initialize()
    raw_out = sb.root_dir / "reports" / "e2e_with_units.json"

    mgr = GodotTestProcessManager()
    outcome = mgr.execute_godot_script(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        profile_sandbox=sb,
        headless=True,
        user_args=[
            f"--profile-root={sb.root_dir}",
            "--mode=suite",
            "--include-units=true",
            f"--canary-dir={canary_dir}",
            f"--json-out={raw_out}",
        ],
        timeout_sec=45.0,
        expected_json_out=raw_out,
    )
    assert outcome.status == "PASS", (
        f"Stderr: {outcome.stderr_tail}\nReport: {outcome.parsed_report}"
    )
    assert outcome.parsed_report is not None
    assert canary_file.read_text(encoding="utf-8") == '{"hero_level": 99}'

    json_out = tmp_path / "out" / "report.json"
    junit_out = tmp_path / "out" / "junit.xml"
    csv_out = tmp_path / "out" / "report.csv"
    html_out = tmp_path / "out" / "report.html"
    norm = write_requested_reports(
        outcome.parsed_report,
        json_out=json_out,
        junit_out=junit_out,
        csv_out=csv_out,
        html_out=html_out,
    )
    assert norm["suite_passed"] is True
    assert norm["counts"]["PASS"] == 13
    assert norm["counts"]["XFAIL"] == 1
    assert norm["counts"]["SKIP"] == 1
    assert norm["counts"]["FAIL"] == 0
    assert norm["counts"]["ERROR"] == 0

    junit_meta = load_junit_xml_safely(junit_out)
    assert junit_meta["tests"] == 15
    assert junit_meta["failures"] == 0
    assert junit_meta["errors"] == 0
    assert html_out.is_file() and csv_out.is_file()


@pytest.mark.parametrize(
    ("mutator", "target_scenario"),
    [
        ("double_reward", "01_e2e_rpg_journey"),
        ("item_duplication", "03_inventory_storage_conservation"),
        ("item_loss", "03_inventory_storage_conservation"),
        ("leaked_orphan_node", "01_e2e_rpg_journey"),
        ("unresponsive_input", "05_ui_menu_input_and_save_reload"),
        ("invalid_state_transition", "02_combat_death_respawn"),
        ("corrupted_save", "05_ui_menu_input_and_save_reload"),
    ],
)
def test_all_seven_intentional_bug_mutators_fail_and_emit_repro_bundles(
    mutator: str, target_scenario: str, tmp_path: Path
) -> None:
    godot_bin = GODOT_BINARIES[0]
    prof_dir = tmp_path / f"prof_{mutator}"
    out_json = tmp_path / f"mut_{mutator}.json"

    rc = cli_main(
        [
            "run",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--project-dir",
            str(GODOT_PROJECT_DIR),
            "--profile-dir",
            str(prof_dir),
            "--scenario",
            target_scenario,
            "--mutator",
            mutator,
            "--json-out",
            str(out_json),
        ]
    )
    assert rc != 0, f"Intentional bug mutator '{mutator}' unexpectedly passed!"
    report = json.loads(out_json.read_text(encoding="utf-8"))
    assert report["suite_passed"] is False
    assert report["counts"]["FAIL"] >= 1

    # Verify repro bundle emission & replay CLI for scenario-level failures
    bundles = sorted((prof_dir / "repro_bundles").glob("*.repro.json"))
    if mutator != "leaked_orphan_node":
        assert len(bundles) == 1
        inspect_out = tmp_path / "repro_inspect.json"
        rc_insp = cli_main(
            [
                "replay",
                "--bundle",
                str(bundles[0]),
                "--inspect-only",
                "--json-out",
                str(inspect_out),
            ]
        )
        assert rc_insp == 0
        insp_doc = json.loads(inspect_out.read_text(encoding="utf-8"))
        assert insp_doc["scenario_id"] == target_scenario

        # Replaying without the mutator enabled must PASS cleanly!
        replay_out = tmp_path / "repro_replay_clean.json"
        rc_rep = cli_main(
            [
                "replay",
                "--allow-project-execution",
                "--godot-bin",
                godot_bin,
                "--project-dir",
                str(GODOT_PROJECT_DIR),
                "--bundle",
                str(bundles[0]),
                "--json-out",
                str(replay_out),
            ]
        )
        assert rc_rep == 0


@pytest.mark.parametrize("godot_bin", GODOT_BINARIES)
def test_real_two_process_os_restart_persistence_migration_and_backup(
    godot_bin: str, tmp_path: Path
) -> None:
    out_json = tmp_path / "two_process.json"
    rc = cli_main(
        [
            "run",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--project-dir",
            str(GODOT_PROJECT_DIR),
            "--two-process-persistence",
            "--json-out",
            str(out_json),
        ]
    )
    assert rc == 0, (
        out_json.read_text(encoding="utf-8") if out_json.is_file() else "no json"
    )
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["passed"] is True
    assert doc["distinct_os_process_runs"] is True
    assert doc["phase_1_instance_id"] != doc["phase_2_instance_id"]


def test_live_flaky_detector_catches_intermittent_seed_bug(tmp_path: Path) -> None:
    godot_bin = GODOT_BINARIES[0]
    flaky_json = tmp_path / "flaky.json"
    rc = cli_main(
        [
            "flaky",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--project-dir",
            str(GODOT_PROJECT_DIR),
            "--runs",
            "4",
            "--base-seed",
            "100",
            "--scenario",
            "01_e2e_rpg_journey",
            "--mutator",
            "flaky_every_other_seed",
            "--json-out",
            str(flaky_json),
        ]
    )
    assert rc == 1
    doc = json.loads(flaky_json.read_text(encoding="utf-8"))
    assert doc["all_stable_and_passing"] is False
    assert doc["flaky_scenario_count"] == 1
    scen = doc["scenarios"][0]
    assert scen["classification"] == "FLAKY"
    assert scen["initial_failure"] is not None
    assert len(scen["attempts"]) == 4


def test_timeout_crash_and_renderer_mismatch_never_report_green(tmp_path: Path) -> None:
    godot_bin = GODOT_BINARIES[0]
    sb = IsolatedTestProfileDir(tmp_path / "neg_prof", profile_label="neg")
    sb.initialize()
    mgr = GodotTestProcessManager()

    # 1. Process hang -> TIMEOUT (exit_code == 124)
    hang_out = mgr.execute_godot_script(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        profile_sandbox=sb,
        headless=True,
        user_args=[f"--profile-root={sb.root_dir}", "--mode=hang_simulation"],
        timeout_sec=1.0,
    )
    assert hang_out.status == "TIMEOUT"
    assert hang_out.exit_code == 124

    # 2. Abrupt runner exit without JSON output -> ERROR (missing_runner_output)
    crash_out = mgr.execute_godot_script(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        profile_sandbox=sb,
        headless=True,
        user_args=[f"--profile-root={sb.root_dir}", "--mode=crash_without_output"],
        timeout_sec=10.0,
        expected_json_out=sb.root_dir / "reports" / "never_written.json",
    )
    assert crash_out.status == "ERROR"
    assert crash_out.error_code == "missing_runner_output"
    assert crash_out.exit_code != 0

    # 3. Wrong active renderer check -> ERROR (renderer_mismatch)
    # Requesting mobile while running a report checked against forward_plus mismatch:
    mm_json = sb.root_dir / "reports" / "mm.json"
    mm_out = mgr.execute_godot_script(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        profile_sandbox=sb,
        headless=True,
        rendering_method="mobile",
        strict_renderer_check=False,
        user_args=[
            f"--profile-root={sb.root_dir}",
            "--mode=suite",
            "--scenario=03_inventory_storage_conservation",
            f"--json-out={mm_json}",
        ],
        timeout_sec=15.0,
        expected_json_out=mm_json,
    )
    assert mm_out.parsed_report is not None
    # Corrupt reported rendering_method on disk or verify mismatch when headless dummy != forward_plus:
    # Let's check what rendering_method headless reports vs mismatch:
    fake_wrapper = tmp_path / "fake_godot_renderer.py"
    fake_wrapper.write_text(
        "#!/usr/bin/env python3\nimport json, sys\n"
        "for a in sys.argv:\n"
        "    if a.startswith('--json-out='):\n"
        "        open(a.split('=',1)[1],'w').write(json.dumps({"
        "'suite_passed':True,'rendering_method':'gl_compatibility','results':[]}))\n",
        encoding="utf-8",
    )
    fake_wrapper.chmod(0o755)
    if os.name == "posix":
        mismatch_res = mgr.execute_godot_script(
            allow_project_execution=True,
            godot_bin=str(fake_wrapper),
            project_dir=GODOT_PROJECT_DIR,
            script_res_path=HARNESS_RES,
            profile_sandbox=sb,
            headless=True,
            rendering_method="forward_plus",
            strict_renderer_check=True,
            user_args=[f"--json-out={sb.root_dir / 'reports' / 'fake_mm.json'}"],
            expected_json_out=sb.root_dir / "reports" / "fake_mm.json",
        )
        assert mismatch_res.status == "ERROR"
        assert mismatch_res.error_code == "renderer_mismatch"
        assert mismatch_res.exit_code == 3


@pytest.mark.skipif(shutil.which("xvfb-run") is None, reason="xvfb-run not available")
@pytest.mark.parametrize("renderer", ["gl_compatibility", "forward_plus"])
def test_xvfb_windowed_rendering_and_real_viewport_pixel_capture(
    renderer: str, tmp_path: Path
) -> None:
    godot_bin = GODOT_BINARIES[0]
    sb = IsolatedTestProfileDir(tmp_path / f"xvfb_{renderer}", profile_label="xvfb")
    sb.initialize()
    out_json = sb.root_dir / "reports" / "xvfb_out.json"
    env = sb.build_isolated_os_env({"ELYSIUM_RENDER_TEST": "1"})

    cmd = [
        "xvfb-run",
        "-a",
        godot_bin,
        "--rendering-method",
        renderer,
        "--path",
        str(GODOT_PROJECT_DIR),
        "-s",
        HARNESS_RES,
        "--",
        f"--profile-root={sb.root_dir}",
        "--mode=suite",
        "--scenario=05_ui_menu_input_and_save_reload",
        "--include-units=true",
        f"--json-out={out_json}",
    ]
    proc = subprocess.run(
        cmd, env=env, cwd=str(GODOT_PROJECT_DIR), timeout=60.0, check=False
    )
    assert proc.returncode == 0
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["suite_passed"] is True
    assert doc["rendering_method"] == renderer


@pytest.mark.parametrize("godot_bin", GODOT_BINARIES)
@pytest.mark.parametrize("iterations", [100, 1000])
def test_stress_100_and_1000_cycles_zero_leaks(
    godot_bin: str, iterations: int, tmp_path: Path
) -> None:
    out_json = tmp_path / f"stress_{iterations}.json"
    rc = cli_main(
        [
            "stress",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--project-dir",
            str(GODOT_PROJECT_DIR),
            "--iterations",
            str(iterations),
            "--json-out",
            str(out_json),
        ]
    )
    assert rc == 0
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["suite_passed"] is True
    stress_res = doc["stress_result"]
    assert stress_res["completed_iterations"] == iterations
    assert stress_res["leaks"]["clean"] is True
    assert stress_res["leaks"]["leaked_orphan_nodes"] == 0
    assert stress_res["leaks"]["leaked_host_children"] == 0
    assert doc["performance_check"]["passed"] is True
