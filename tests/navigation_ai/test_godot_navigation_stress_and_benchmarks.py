"""Multi-engine Godot 4.6.3 & 4.7.2 integration, 100/1000-cycle stress, and A-E benchmark tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from navigation_ai.python.godot_benchmark_driver import (
    ensure_godot_project_imported,
    run_godot_navigation_benchmark_suite,
)


def _find_godot_binaries() -> list[str]:
    bins: list[str] = []
    for candidate in ("godot-4.6.3", "godot-4.7.2"):
        resolved = shutil.which(candidate)
        if resolved:
            bins.append(resolved)
    return bins


@pytest.mark.parametrize("godot_bin", _find_godot_binaries())
@pytest.mark.parametrize(
    ("mode", "rendering_method", "stress_cycles"),
    [
        ("headless_100", "", 100),
        ("headless_1000_stress", "", 1000),
        ("xvfb_compat", "gl_compatibility", 100),
        ("xvfb_forward_plus", "forward_plus", 100),
    ],
)
def test_godot_463_and_472_lifecycle_renderers_and_1000_stress(
    repo_root: Path,
    godot_bin: str,
    mode: str,
    rendering_method: str,
    stress_cycles: int,
) -> None:
    if mode.startswith("xvfb") and shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run not installed on this runner.")

    project_dir = repo_root / "navigation_ai" / "godot"
    ensure_godot_project_imported(godot_bin, project_dir)

    if mode.startswith("headless"):
        cmd = [godot_bin, "--headless", "--path", str(project_dir)]
    else:
        cmd = [
            "xvfb-run",
            "-a",
            godot_bin,
            "--audio-driver",
            "Dummy",
            "--rendering-method",
            rendering_method,
            "--path",
            str(project_dir),
        ]
    cmd.extend(
        [
            "--script",
            "res://tests/test_navigation_ai_godot.gd",
            "--",
            "--stress-cycles",
            str(stress_cycles),
        ]
    )
    if rendering_method:
        cmd.extend(["--expect-renderer", rendering_method])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0, f"Godot test failed:\n{combined}"
    assert "SCRIPT ERROR" not in combined, f"GDScript error:\n{combined}"
    assert "ObjectDB instances leaked" not in combined, f"Leak:\n{combined}"

    markers = [
        ln
        for ln in proc.stdout.splitlines()
        if ln.startswith("NAV_AI_GODOT_TEST_JSON:")
    ]
    assert len(markers) == 1, f"Missing JSON summary:\n{combined}"
    payload = json.loads(markers[0].split("NAV_AI_GODOT_TEST_JSON:", 1)[1])
    assert payload["ok"] is True, f"Godot failures: {payload['failures']}"
    assert payload["stress_cycles"] == stress_cycles
    if rendering_method:
        assert payload["rendering_method"] == rendering_method


def test_real_godot_a_through_e_benchmark_smoke_and_cli_script(
    tmp_path: Path, repo_root: Path
) -> None:
    bins = _find_godot_binaries()
    if not bins:
        pytest.skip("No Godot 4 binary installed on this runner.")

    suite = run_godot_navigation_benchmark_suite(
        repo_root=repo_root,
        godot_binary=bins[0],
        agent_counts=[25, 100],
        modes=["A", "B", "C", "D", "E"],
        warmup_frames=4,
        measured_frames=12,
        seed=42,
    )
    assert suite["execution_source"] == "godot_engine"
    assert len(suite["runs"]) == 10
    for r in suite["runs"]:
        assert r["ok"] is True
        # Gameplay correctness: agents MUST actually move in every mode!
        assert r["correctness"]["total_distance_moved_m"] > 0.0

    # Also test tools/run_navigation_ai_benchmark.py CLI entry point
    out_dir = tmp_path / "bench_cli_out"
    proc = subprocess.run(
        [
            sys.executable,
            str(repo_root / "tools" / "run_navigation_ai_benchmark.py"),
            "--godot",
            bins[0],
            "--agents",
            "25",
            "--modes",
            "A,D,E",
            "--warmup-frames",
            "3",
            "--measured-frames",
            "8",
            "--output-dir",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert (out_dir / "navigation_benchmark_raw.json").is_file()
    assert (out_dir / "navigation_benchmark_analysis.json").is_file()
    assert (out_dir / "navigation_benchmark.csv").is_file()
    assert (out_dir / "navigation_benchmark.html").is_file()
