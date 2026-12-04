"""Live Godot 4.6.3 & 4.7.2 verification, retargeting, morphs, Xvfb renderers & benchmarks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from character_animation.python.cli import main as cli_main
from character_animation.python.process_runner import GodotCharacterRunner
from character_animation.python.report_and_compare import load_junit_xml_safely

REPO_ROOT = Path(__file__).resolve().parents[2]
GODOT_PROJECT_DIR = REPO_ROOT / "character_animation" / "godot"
HARNESS_RES = "res://demo/demo_cli_harness.gd"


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
def _import_godot_project_once() -> None:
    if not GODOT_BINARIES:
        return
    with tempfile.TemporaryDirectory(prefix="elysium_char_imp_") as tmp_s:
        env = dict(os.environ)
        env["XDG_DATA_HOME"] = tmp_s
        env["XDG_CONFIG_HOME"] = tmp_s
        env["APPDATA"] = tmp_s
        env["LOCALAPPDATA"] = tmp_s
        subprocess.run(
            [
                GODOT_BINARIES[0],
                "--headless",
                "--path",
                str(GODOT_PROJECT_DIR),
                "--import",
            ],
            env=env,
            cwd=str(GODOT_PROJECT_DIR),
            check=True,
            timeout=60.0,
        )


@pytest.mark.parametrize("godot_bin", GODOT_BINARIES)
def test_full_in_engine_verification_suite_and_leak_checks(
    godot_bin: str, tmp_path: Path
) -> None:
    runner = GodotCharacterRunner()
    res = runner.run_harness(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        headless=True,
        user_args=["--mode=full_test_suite", f"--export-dir={tmp_path}"],
        timeout_sec=45.0,
    )
    assert res.status == "PASS", f"Stderr: {res.stderr_tail}\nJSON: {res.parsed_json}"
    assert res.parsed_json is not None
    assert res.parsed_json["passed"] is True
    assert res.parsed_json["total_checks"] == 8
    assert res.parsed_json["failed_checks"] == 0
    assert (tmp_path / "dock_export.json").is_file()


@pytest.mark.parametrize("godot_bin", GODOT_BINARIES)
def test_live_cli_inspect_validate_and_multi_format_reports(
    godot_bin: str, tmp_path: Path
) -> None:
    ins_json = tmp_path / "live_inspect.json"
    rc_ins = cli_main(
        [
            "inspect",
            "--path",
            str(GODOT_PROJECT_DIR),
            "--live-godot",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--json-out",
            str(ins_json),
        ]
    )
    assert rc_ins == 0
    ins_doc = json.loads(ins_json.read_text(encoding="utf-8"))
    assert ins_doc["skeleton"]["bone_count"] == 18
    assert ins_doc["morph_targets"]["discovered_morph_count"] == 8

    val_json = tmp_path / "live_val.json"
    junit_xml = tmp_path / "live_junit.xml"
    csv_out = tmp_path / "live_val.csv"
    html_out = tmp_path / "live_val.html"
    rc_val = cli_main(
        [
            "validate",
            "--path",
            str(GODOT_PROJECT_DIR),
            "--profile",
            "strict",
            "--live-godot",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--json-out",
            str(val_json),
            "--junit-out",
            str(junit_xml),
            "--csv-out",
            str(csv_out),
            "--html-out",
            str(html_out),
        ]
    )
    assert rc_val == 0
    j_meta = load_junit_xml_safely(junit_xml)
    assert j_meta["failures"] == 0
    assert csv_out.is_file() and html_out.is_file()


@pytest.mark.parametrize("godot_bin", GODOT_BINARIES)
def test_deterministic_scaling_benchmarks_and_gpu_provenance(
    godot_bin: str, tmp_path: Path
) -> None:
    bmk_json = tmp_path / "bmk.json"
    rc = cli_main(
        [
            "benchmark",
            "--allow-project-execution",
            "--godot-bin",
            godot_bin,
            "--project-dir",
            str(GODOT_PROJECT_DIR),
            "--counts",
            "1,8,32,64,96",
            "--frames",
            "20",
            "--json-out",
            str(bmk_json),
        ]
    )
    assert rc == 0
    doc = json.loads(bmk_json.read_text(encoding="utf-8"))
    assert doc["passed"] is True
    assert doc["leaked_orphan_nodes"] == 0
    assert doc["gpu_provenance"] == "headless_or_dummy_no_gpu"
    tiers = doc["benchmarks"]
    assert [t["character_count"] for t in tiers] == [1, 8, 32, 64, 96]
    # At 96 characters with max_skeleton_updates_per_frame=32, updates cap at 32 & excess are throttled!
    lod_96 = tiers[-1]["lod_diagnostics"]
    assert lod_96["updated_this_frame"] == 32
    assert lod_96["throttled_this_frame"] > 0


@pytest.mark.skipif(shutil.which("xvfb-run") is None, reason="xvfb-run not available")
@pytest.mark.parametrize("renderer", ["gl_compatibility", "forward_plus"])
def test_xvfb_native_compatibility_and_forward_plus_with_renderer_verification(
    renderer: str, tmp_path: Path
) -> None:
    godot_bin = GODOT_BINARIES[0]
    out_json = tmp_path / f"xvfb_{renderer}.json"
    env = dict(os.environ)
    env["XDG_DATA_HOME"] = str(tmp_path / "xdg_d")
    env["XDG_CONFIG_HOME"] = str(tmp_path / "xdg_c")
    Path(env["XDG_DATA_HOME"]).mkdir(parents=True, exist_ok=True)
    Path(env["XDG_CONFIG_HOME"]).mkdir(parents=True, exist_ok=True)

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
        "--mode=full_test_suite",
        f"--json-out={out_json}",
    ]
    proc = subprocess.run(
        cmd, env=env, cwd=str(GODOT_PROJECT_DIR), timeout=60.0, check=False
    )
    assert proc.returncode == 0
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["passed"] is True
    assert doc["rendering_method"] == renderer
    assert doc["viewport_rendered_pixels_verified"] is True


def test_timeout_crash_and_renderer_mismatch_guards(tmp_path: Path) -> None:
    godot_bin = GODOT_BINARIES[0]
    runner = GodotCharacterRunner()

    # 1. Timeout -> TIMEOUT (exit_code == 124)
    t_res = runner.run_harness(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        headless=True,
        user_args=["--mode=hang_simulation"],
        timeout_sec=1.0,
    )
    assert t_res.status == "TIMEOUT"
    assert t_res.exit_code == 124

    # 2. Abrupt exit without output -> ERROR (missing_runner_output)
    c_res = runner.run_harness(
        allow_project_execution=True,
        godot_bin=godot_bin,
        project_dir=GODOT_PROJECT_DIR,
        script_res_path=HARNESS_RES,
        headless=True,
        user_args=["--mode=crash_without_output"],
        timeout_sec=10.0,
    )
    assert c_res.status == "ERROR"
    assert c_res.error_code == "missing_runner_output"
    assert c_res.exit_code != 0

    # 3. Renderer fallback mismatch -> ERROR (exit_code == 3)
    if os.name == "posix":
        fake_bin = tmp_path / "fake_godot.py"
        fake_bin.write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            "for a in sys.argv:\n"
            "    if a.startswith('--json-out='):\n"
            "        open(a.split('=',1)[1],'w').write(json.dumps({"
            "'passed':True,'rendering_method':'gl_compatibility'}))\n",
            encoding="utf-8",
        )
        fake_bin.chmod(0o755)
        mm_res = runner.run_harness(
            allow_project_execution=True,
            godot_bin=str(fake_bin),
            project_dir=GODOT_PROJECT_DIR,
            script_res_path=HARNESS_RES,
            headless=True,
            rendering_method="forward_plus",
            strict_renderer_check=True,
        )
        assert mm_res.status == "ERROR"
        assert mm_res.error_code == "renderer_mismatch"
        assert mm_res.exit_code == 3
