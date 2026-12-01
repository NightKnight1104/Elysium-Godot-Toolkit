"""Multi-engine Godot 4.6.3 & 4.7.2 integration tests (headless + Xvfb renderers) & benchmarks."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from savegame_migration.python.benchmark_runner import run_synthetic_benchmarks
from savegame_migration.python.format_codec import (
    INT64_MAX,
    INT64_MIN,
    ColorVal,
    QuatVal,
    Transform2DVal,
    Transform3DVal,
    Vec2Val,
    Vec3Val,
    build_savegame_container,
    decode_domain_value,
    parse_strict_json_bytes,
    serialize_pretty_json,
    verify_container_integrity,
)


def _find_godot_binaries() -> list[str]:
    bins: list[str] = []
    for candidate in ("godot-4.6.3", "godot-4.7.2"):
        resolved = shutil.which(candidate)
        if resolved:
            bins.append(resolved)
    return bins


def _build_python_cross_lang_save(dest: Path) -> dict[str, Any]:
    doc = build_savegame_container(
        profile_id="py_prof",
        slot_id="py_slot",
        schema_version=3,
        transaction_generation=1,
        payload={
            "int_max64": INT64_MAX,
            "int_min64": INT64_MIN,
            "float_val": 3.1415926535,
            "vec2": Vec2Val(-16.5, 42.25),
            "vec3": Vec3Val(1.25, -2.5, 3.75),
            "quat": QuatVal(0.0, 0.0, 0.0, 1.0),
            "color": ColorVal(0.1, 0.2, 0.3, 1.0),
            "xform2d": Transform2DVal((1.0, 0.0), (0.0, 1.0), (5.0, 6.0)),
            "xform3d": Transform3DVal(
                ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
                (7.0, 8.0, 9.0),
            ),
        },
    )
    dest.write_text(serialize_pretty_json(doc), encoding="utf-8")
    return doc


@pytest.mark.parametrize("godot_bin", _find_godot_binaries())
@pytest.mark.parametrize(
    ("mode", "rendering_method"),
    [
        ("headless", ""),
        ("xvfb_compat", "gl_compatibility"),
        ("xvfb_forward_plus", "forward_plus"),
    ],
)
def test_godot_463_and_472_cross_language_and_renderers(
    tmp_path: Path,
    repo_root: Path,
    godot_bin: str,
    mode: str,
    rendering_method: str,
) -> None:
    if mode.startswith("xvfb") and shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run not installed on this runner.")

    project_dir = repo_root / "savegame_migration" / "godot"
    if not (project_dir / ".godot" / "global_script_class_cache.cfg").is_file():
        subprocess.run(
            [godot_bin, "--headless", "--import", "--path", str(project_dir)],
            capture_output=True,
            timeout=60,
            check=False,
        )
    py_save = tmp_path / "from_python.esav.json"
    gd_out = tmp_path / "from_godot.esav.json"
    work_dir = tmp_path / "gd_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    _build_python_cross_lang_save(py_save)

    cmd: list[str] = []
    if mode == "headless":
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
            "res://tests/test_savegame_godot.gd",
            "--",
            "--work-dir",
            str(work_dir),
            "--py-save",
            str(py_save),
            "--gd-out",
            str(gd_out),
        ]
    )
    if rendering_method:
        cmd.extend(["--expect-renderer", rendering_method])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0, f"Godot failed:\n{combined}"
    assert "SCRIPT ERROR" not in combined, f"GDScript error:\n{combined}"
    assert "ObjectDB instances leaked" not in combined, f"Leak:\n{combined}"

    marker_lines = [
        ln
        for ln in proc.stdout.splitlines()
        if ln.startswith("SAVEGAME_GODOT_TEST_JSON:")
    ]
    assert len(marker_lines) == 1, f"Missing JSON summary in:\n{combined}"
    report = json.loads(marker_lines[0].split("SAVEGAME_GODOT_TEST_JSON:", 1)[1])
    assert report["ok"] is True, f"Godot failures: {report['failures']}"
    if rendering_method:
        assert report["rendering_method"] == rendering_method

    # Verify Godot->Python SHA-256 & 64-bit integer / Vector2 round-trip!
    gd_doc = parse_strict_json_bytes(gd_out.read_bytes())
    verify_container_integrity(gd_doc)
    decoded_gd = decode_domain_value(gd_doc["payload"])
    assert decoded_gd["godot_roundtrip_ok"] is True
    assert decoded_gd["int_max64"] == INT64_MAX
    assert decoded_gd["int_min64"] == INT64_MIN
    assert decoded_gd["vec2"] == Vec2Val(64.0, -32.5)


def test_savegame_benchmarks_and_cli_entry_script(
    tmp_path: Path, repo_root: Path
) -> None:
    summary = run_synthetic_benchmarks(iterations=3)
    assert len(summary["tiers"]) == 3

    bench_cli_dir = tmp_path / "bench_cli"
    proc = subprocess.run(
        [
            sys.executable,
            str(repo_root / "tools" / "run_savegame_benchmark.py"),
            "--output-dir",
            str(bench_cli_dir),
            "--iterations",
            "3",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert (bench_cli_dir / "savegame_benchmark.json").is_file()
    assert (bench_cli_dir / "savegame_benchmark.csv").is_file()
