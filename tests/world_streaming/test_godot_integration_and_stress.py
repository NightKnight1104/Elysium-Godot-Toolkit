"""Live Godot 4.6.3 & 4.7.2 integration, 100/1000-transition stress, ObjectDB leak, and benchmark tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from world_streaming.python.benchmark_runner_cli import main as bench_cli_main

REPO_ROOT = Path(__file__).resolve().parents[2]
GODOT_PROJECT = REPO_ROOT / "world_streaming" / "godot"


def _run_godot_suite(
    godot_exe: str,
    mode: str,
    tmp_path: Path,
    stress_transitions: int = 1000,
    run_idx: int = 0,
) -> subprocess.CompletedProcess[str]:
    resolved = shutil.which(godot_exe)
    if resolved is None:
        pytest.skip(f"{godot_exe} not installed")
    if mode != "headless" and shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run not installed")

    proj_copy = tmp_path / f"proj_{godot_exe}_{mode}_{run_idx}"
    home_dir = tmp_path / f"home_{godot_exe}_{mode}_{run_idx}"
    home_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(GODOT_PROJECT, proj_copy)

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

    if mode == "headless":
        cmd = [
            resolved,
            "--headless",
            "--path",
            str(proj_copy),
            "--script",
            "res://tests/test_world_streaming_godot.gd",
            "--",
            "--stress-transitions",
            str(stress_transitions),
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
            "res://tests/test_world_streaming_godot.gd",
            "--",
            "--expect-renderer",
            "gl_compatibility",
            "--stress-transitions",
            str(stress_transitions),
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
            "res://tests/test_world_streaming_godot.gd",
            "--",
            "--expect-renderer",
            "forward_plus",
            "--stress-transitions",
            str(stress_transitions),
        ]

    return subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _assert_clean_godot_exit(proc: subprocess.CompletedProcess[str]) -> None:
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "[PASS] All Godot World Streaming & LOD tests passed." in proc.stdout
    assert "SCRIPT ERROR" not in combined, combined
    assert "Compile Error" not in combined, combined
    assert "ObjectDB instances leaked at exit" not in combined, combined
    assert "Orphan StringName" not in combined, combined


@pytest.mark.parametrize("godot_exe", ["godot-4.6.3", "godot-4.7.2"])
@pytest.mark.parametrize("mode", ["headless", "gl_compatibility", "forward_plus"])
def test_world_streaming_across_godot_versions_and_renderers(
    godot_exe: str, mode: str, tmp_path: Path
) -> None:
    proc = _run_godot_suite(godot_exe, mode, tmp_path, stress_transitions=1000)
    _assert_clean_godot_exit(proc)


@pytest.mark.parametrize("godot_exe", ["godot-4.6.3", "godot-4.7.2"])
def test_repeated_worker_pool_shutdown_race_probe(
    godot_exe: str, tmp_path: Path
) -> None:
    """Execute multiple independent process runs to check for intermittent exit/ObjectDB leaks.

    Note: Passing finite repeated runs increases confidence but cannot mathematically prove
    universal absence of concurrency races on all OS schedulers.
    """
    for repeat_i in range(3):
        proc = _run_godot_suite(
            godot_exe, "headless", tmp_path, stress_transitions=200, run_idx=repeat_i
        )
        _assert_clean_godot_exit(proc)


@pytest.mark.parametrize("godot_exe", ["godot-4.6.3", "godot-4.7.2"])
def test_automated_benchmark_runner_end_to_end(godot_exe: str, tmp_path: Path) -> None:
    if shutil.which(godot_exe) is None:
        pytest.skip(f"{godot_exe} not installed")
    out_dir = tmp_path / f"bench_{godot_exe}"
    rc = bench_cli_main(
        [
            "--godot-bin",
            godot_exe,
            "--mode",
            "headless",
            "--warmup-frames",
            "4",
            "--measured-frames",
            "12",
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    rep = json.loads((out_dir / "benchmark_report.json").read_text(encoding="utf-8"))
    scenarios = {s["scenario_id"]: s for s in rep["scenarios"]}
    assert "full_static_world" in scenarios
    assert "streaming_only" in scenarios
    assert "streaming_with_lod" in scenarios
    assert "streaming_with_lod_and_multimesh" in scenarios
    assert "streaming_tight_frame_budget" in scenarios

    # Streaming radius=1 (9 chunks) must keep far fewer active chunks & render nodes than full 49-chunk world!
    assert (
        scenarios["streaming_with_lod_and_multimesh"]["peak_active_chunks"]
        < scenarios["full_static_world"]["peak_active_chunks"]
    )
    assert (
        scenarios["streaming_with_lod_and_multimesh"]["peak_active_render_nodes"]
        < scenarios["streaming_only"]["peak_active_render_nodes"]
    )
    assert (out_dir / "benchmark_summary.csv").is_file()
    assert (out_dir / "BENCHMARK_SUMMARY.md").is_file()
