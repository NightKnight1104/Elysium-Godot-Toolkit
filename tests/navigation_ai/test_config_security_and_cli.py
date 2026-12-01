"""Security, resource limits, untrusted JSON/config validation, and CLI tests."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import pytest

from navigation_ai.python import cli
from navigation_ai.python.safety_and_config import (
    NavigationLimitError,
    NavigationResourceLimits,
    NavigationSecurityError,
    NavigationToolkitError,
    parse_untrusted_json_bytes,
    resolve_contained_path,
    validate_navigation_toolkit_config,
    validate_safe_identifier,
    validate_vec3_coords,
)


def test_valid_config_normalization_and_unknown_key_warning() -> None:
    res = validate_navigation_toolkit_config(
        {
            "world_id": "overworld_01",
            "max_agents": 1000,
            "scheduler": {"max_queue_size": 2048, "max_requests_per_frame": 24},
            "ai_lod": {
                "lod0_max_dist": 18.0,
                "lod1_max_dist": 42.0,
                "lod2_max_dist": 95.0,
            },
            "unexpected_custom_flag": True,
        }
    )
    assert res["valid"] is True
    assert res["normalized_config"]["max_agents"] == 1000
    assert any(f["code"] == "unknown_config_key" for f in res["findings"])


@pytest.mark.parametrize("bad_num", [math.nan, math.inf, -math.inf])
def test_nan_and_infinity_rejected_in_coords_and_config(bad_num: float) -> None:
    with pytest.raises(NavigationToolkitError) as exc_info:
        validate_vec3_coords([1.0, bad_num, 2.0], "spawn_pos")
    assert exc_info.value.code == "non_finite_number"

    with pytest.raises(NavigationToolkitError):
        parse_untrusted_json_bytes(b'{"a": NaN}', max_bytes=1024)


def test_extreme_bounds_and_unbounded_queues_rejected() -> None:
    limits = NavigationResourceLimits(
        max_agents=500, max_queue_size=1000, max_config_bytes=1024
    )
    with pytest.raises(NavigationLimitError):
        validate_navigation_toolkit_config({"max_agents": 999_999}, limits)
    with pytest.raises(NavigationLimitError):
        validate_navigation_toolkit_config(
            {"scheduler": {"max_queue_size": 999_999}}, limits
        )
    with pytest.raises(NavigationLimitError):
        validate_vec3_coords([1e9, 0.0, 0.0], "pos")
    with pytest.raises(NavigationLimitError):
        parse_untrusted_json_bytes(b'{"pad": "' + b"x" * 1200 + b'"}', max_bytes=1024)

    deep: Any = {"x": 1}
    for _ in range(10):
        deep = {"n": deep}
    with pytest.raises(NavigationLimitError):
        parse_untrusted_json_bytes(
            json.dumps(deep).encode("utf-8"), max_bytes=4096, max_depth=5
        )


def test_duplicate_json_keys_and_invalid_utf8_rejected() -> None:
    with pytest.raises(NavigationToolkitError) as dup_exc:
        parse_untrusted_json_bytes(
            b'{"max_agents": 10, "max_agents": 5000}', max_bytes=1024
        )
    assert dup_exc.value.code == "duplicate_json_key"

    with pytest.raises(NavigationToolkitError) as utf_exc:
        parse_untrusted_json_bytes(b"\xff\xfe\x00bad", max_bytes=1024)
    assert utf_exc.value.code == "invalid_utf8"


@pytest.mark.parametrize(
    "bad_id",
    [
        "CON",
        "con.json",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "LPT9",
        "../escape",
        "..\\escape",
        "/etc/passwd",
        "trailing_dot.",
        "trailing_space ",
        "null\x00id",
    ],
)
def test_windows_reserved_and_unsafe_identifiers_blocked(bad_id: str) -> None:
    with pytest.raises(NavigationSecurityError):
        validate_safe_identifier(bad_id, "world_id")


def test_path_traversal_and_symlink_escape_blocked(tmp_path: Path) -> None:
    base = tmp_path / "workspace"
    base.mkdir()
    with pytest.raises(NavigationSecurityError):
        resolve_contained_path(base, "../outside.json")

    outside = tmp_path / "outside_dir"
    outside.mkdir()
    sym = base / "linked_out"
    try:
        os.symlink(outside, sym, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation requires elevated privileges on this OS.")

    with pytest.raises(NavigationSecurityError) as sym_exc:
        resolve_contained_path(base, "linked_out/report.json")
    assert sym_exc.value.code == "symlink_prohibited"


def test_cli_validate_analyze_compare_report_and_injection_escaping(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_file = tmp_path / "nav_config.json"
    cfg_file.write_text(
        json.dumps({"world_id": "arena_01", "max_agents": 250}), encoding="utf-8"
    )
    assert cli.main(["navigation", "validate-config", "--config", str(cfg_file)]) == 0
    capsys.readouterr()

    # Baseline vs Candidate benchmark data (including malicious mode string for CSV/HTML escaping!)
    malicious_mode = '=CMD|"/C calc"!A0 <script>alert(1)</script>'
    base_suite = {
        "execution_source": "godot_engine",
        "runs": [
            {
                "mode": malicious_mode,
                "agent_count": 100,
                "execution_source": "godot_engine",
                "godot_version": "4.6.3-stable",
                "metrics": {
                    "frame_time_usec": {
                        "mean": 900.0,
                        "median": 850.0,
                        "p95": 1200.0,
                        "p99": 1400.0,
                    },
                    "pathfinding_cpu_usec": {"mean": 300.0},
                    "ai_simulation_cpu_usec": {"mean": 250.0},
                },
                "correctness": {
                    "goals_reached_in_window": 18,
                    "total_distance_moved_m": 420.0,
                    "unwanted_stuck_agents": 0,
                },
            }
        ],
    }
    base_file = tmp_path / "base.json"
    base_file.write_text(json.dumps(base_suite), encoding="utf-8")

    # 1. analyze pass (exit 0) vs strict threshold fail (exit 1)
    assert (
        cli.main(["analyze", "--input", str(base_file), "--max-frame-p95-usec", "2000"])
        == 0
    )
    assert (
        cli.main(["analyze", "--input", str(base_file), "--max-frame-p95-usec", "500"])
        == 1
    )
    capsys.readouterr()

    # 2. compare catches "false speedup" where candidate stopped moving agents!
    broken_cand = json.loads(json.dumps(base_suite))
    broken_cand["runs"][0]["metrics"]["frame_time_usec"]["p95"] = 200.0
    broken_cand["runs"][0]["correctness"]["total_distance_moved_m"] = 5.0
    cand_file = tmp_path / "cand_broken.json"
    cand_file.write_text(json.dumps(broken_cand), encoding="utf-8")

    assert (
        cli.main(
            ["compare", "--baseline", str(base_file), "--candidate", str(base_file)]
        )
        == 0
    )
    assert (
        cli.main(
            ["compare", "--baseline", str(base_file), "--candidate", str(cand_file)]
        )
        == 1
    )
    capsys.readouterr()

    # 3. report exports JSON, formula-escaped CSV, and XSS-escaped HTML
    rep_dir = tmp_path / "reports"
    assert (
        cli.main(["report", "--input", str(base_file), "--output-dir", str(rep_dir)])
        == 0
    )
    csv_txt = (rep_dir / "navigation_report.csv").read_text(encoding="utf-8")
    html_txt = (rep_dir / "navigation_report.html").read_text(encoding="utf-8")
    assert "'=CMD" in csv_txt
    assert "<script>" not in html_txt
    assert "&lt;script&gt;" in html_txt

    # 4. Missing file -> exit 2
    assert cli.main(["analyze", "--input", str(tmp_path / "missing.json")]) == 2
