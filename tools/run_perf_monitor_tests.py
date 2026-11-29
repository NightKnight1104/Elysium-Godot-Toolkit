#!/usr/bin/env python3
"""Run Elysium Performance Monitor GDScript tests and demo verification across Godot builds."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PERF_PROJECT_DIR = ROOT / "perf_monitor"

LEAK_WARNING_RE = re.compile(
    r"^WARNING:[ \t]+(?:\d+[ \t]+)?ObjectDB instances?[ \t]+(?:(?:was|were)[ \t]+)?leaked at exit\b",
    re.MULTILINE,
)
ENGINE_ERROR_RE = re.compile(r"^\s*(?:SCRIPT ERROR|ERROR):", re.MULTILINE)
TEST_SUMMARY_RE = re.compile(r"^TEST_SUMMARY passed=(\d+) failed=(\d+)\s*$", re.MULTILINE)
DEMO_SUMMARY_RE = re.compile(
    r"^DEMO_OK frames=(\d+) samples=(\d+) backend=([^\s]+) sw=(true|false)\s*$",
    re.MULTILINE,
)


def parse_test_log(log: str, exit_code: int | None, timed_out: bool = False) -> dict[str, Any]:
    """Classify a test_perf_monitor.gd execution log."""
    matches = TEST_SUMMARY_RE.findall(log)
    passed: int | None = None
    failed: int | None = None
    if len(matches) == 1:
        passed = int(matches[0][0])
        failed = int(matches[0][1])
    leak_warning = bool(LEAK_WARNING_RE.search(log))
    engine_errors = bool(ENGINE_ERROR_RE.search(log))
    ok = (
        not timed_out
        and exit_code == 0
        and not engine_errors
        and not leak_warning
        and passed is not None
        and passed > 0
        and failed == 0
    )
    return {
        "passed_assertions": passed,
        "failed_assertions": failed,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "leak_warning": leak_warning,
        "engine_errors": engine_errors,
        "status": "passed" if ok else "failed",
    }


def parse_demo_log(
    log: str,
    exit_code: int | None,
    json_path: Path,
    csv_path: Path,
    screenshot_path: Path | None = None,
    timed_out: bool = False,
) -> dict[str, Any]:
    """Classify a perf_monitor_demo.tscn execution log and exported artifacts."""
    matches = DEMO_SUMMARY_RE.findall(log)
    frames: int | None = None
    samples: int | None = None
    backend: str | None = None
    software_renderer: bool | None = None
    if len(matches) == 1:
        frames = int(matches[0][0])
        samples = int(matches[0][1])
        backend = matches[0][2]
        software_renderer = matches[0][3] == "true"

    leak_warning = bool(LEAK_WARNING_RE.search(log))
    engine_errors = bool(ENGINE_ERROR_RE.search(log))
    exports_valid = _validate_exported_files(json_path, csv_path, screenshot_path)
    ok = (
        not timed_out
        and exit_code == 0
        and not engine_errors
        and not leak_warning
        and frames is not None
        and samples is not None
        and samples > 0
        and exports_valid
    )
    return {
        "frames": frames,
        "samples": samples,
        "backend": backend,
        "software_renderer": software_renderer,
        "exports_valid": exports_valid,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "leak_warning": leak_warning,
        "engine_errors": engine_errors,
        "status": "passed" if ok else "failed",
    }


def _validate_exported_files(json_path: Path, csv_path: Path, screenshot_path: Path | None) -> bool:
    if not json_path.is_file() or not csv_path.is_file():
        return False
    try:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        return False
    cpu = payload.get("cpu_frame_metrics", {})
    if not isinstance(cpu, dict) or not cpu.get("has_samples"):
        return False

    try:
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except OSError:
        return False
    if len(rows) != 1 or not rows[0].get("average_frame_time_ms"):
        return False

    if screenshot_path is not None:
        if not screenshot_path.is_file() or screenshot_path.stat().st_size < 128:
            return False
        header = screenshot_path.read_bytes()[:8]
        if header != b"\x89PNG\r\n\x1a\n":
            return False
    return True


def run_isolated(
    command: list[str], profile_dir: Path, timeout_sec: int
) -> tuple[str, int | None, bool, float]:
    """Run a command with isolated XDG directories and capture combined output."""
    env = os.environ.copy()
    for var_name, subdir in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        target = profile_dir / subdir
        target.mkdir(parents=True, exist_ok=True)
        env[var_name] = str(target)

    start = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout_sec,
            check=False,
        )
        return (
            proc.stdout.decode("utf-8", "replace"),
            proc.returncode,
            False,
            time.monotonic() - start,
        )
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or b""
        return raw.decode("utf-8", "replace"), None, True, time.monotonic() - start
    except OSError as exc:
        msg = f"ERROR: Could not start command: {exc.strerror or type(exc).__name__}\n"
        return msg, None, False, time.monotonic() - start


def bounded_int(minimum: int, maximum: int):
    def _parse(raw: str) -> int:
        val = int(raw)
        if not minimum <= val <= maximum:
            raise argparse.ArgumentTypeError(f"expected integer in {minimum}..{maximum}")
        return val

    return _parse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--godot",
        action="append",
        dest="godot_bins",
        help="Godot executable name or path (may be passed multiple times)",
    )
    parser.add_argument(
        "--xvfb",
        action="store_true",
        help="Also run Xvfb software-rendered checks (gl_compatibility and forward_plus)",
    )
    parser.add_argument("--frames", type=bounded_int(3, 600), default=15)
    parser.add_argument("--timeout", type=bounded_int(5, 1800), default=120)
    parser.add_argument("--output", type=Path, required=True, help="Fresh directory for logs")
    args = parser.parse_args(argv)

    requested_bins: list[str] = args.godot_bins or ["godot-4.6.3", "godot-4.7.2"]
    resolved_bins: list[tuple[str, str]] = []
    for candidate in requested_bins:
        found = shutil.which(candidate)
        if not found:
            parser.error(f"Godot executable not found: {candidate}")
        resolved_bins.append((Path(candidate).name, found))

    if args.xvfb and not shutil.which("xvfb-run"):
        parser.error("--xvfb requested, but xvfb-run was not found on PATH")

    output_dir = args.output.resolve()
    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error("output directory already exists; specify a fresh directory")

    summary: dict[str, Any] = {
        "schema_version": 1,
        "frames": args.frames,
        "xvfb_enabled": bool(args.xvfb),
        "note": (
            "Xvfb uses software rasterization (llvmpipe/Lavapipe) for functional rendering "
            "and overlay verification; it is not hardware GPU performance evidence."
        ),
        "engines": [],
    }
    overall_ok = True

    with tempfile.TemporaryDirectory(prefix="elysium-perf-monitor-") as tmp:
        work_root = Path(tmp)
        for label, godot_bin in resolved_bins:
            safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", label)
            engine_out = output_dir / safe_label
            engine_out.mkdir(parents=True, exist_ok=True)

            proj_copy = work_root / safe_label / "perf_monitor"
            shutil.copytree(PERF_PROJECT_DIR, proj_copy, ignore=shutil.ignore_patterns(".godot"))

            import_log, import_code, import_to, import_sec = run_isolated(
                [
                    godot_bin,
                    "--headless",
                    "--path",
                    str(proj_copy),
                    "--editor",
                    "--import",
                ],
                work_root / safe_label / "profile-import",
                args.timeout,
            )
            (engine_out / "import.log").write_text(import_log, encoding="utf-8")
            import_errors = bool(ENGINE_ERROR_RE.search(import_log))
            engine_entry: dict[str, Any] = {
                "label": label,
                "executable": godot_bin,
                "import": {
                    "exit_code": import_code,
                    "timed_out": import_to,
                    "engine_errors": import_errors,
                    "seconds": round(import_sec, 3),
                },
                "runs": [],
            }

            if import_code != 0 or import_to or import_errors:
                overall_ok = False
                summary["engines"].append(engine_entry)
                continue

            # 1. Headless unit + SceneTree integration suite
            hl_log, hl_code, hl_to, hl_sec = run_isolated(
                [
                    godot_bin,
                    "--headless",
                    "--verbose",
                    "--path",
                    str(proj_copy),
                    "--fixed-fps",
                    "60",
                    "--script",
                    "res://tests/test_perf_monitor.gd",
                ],
                work_root / safe_label / "profile-headless-tests",
                args.timeout,
            )
            (engine_out / "headless-tests.log").write_text(hl_log, encoding="utf-8")
            hl_res = parse_test_log(hl_log, hl_code, hl_to)
            hl_res.update(mode="headless_tests", seconds=round(hl_sec, 3))
            engine_entry["runs"].append(hl_res)
            if hl_res["status"] != "passed":
                overall_ok = False

            # 2. Headless demo run with JSON + CSV export
            hl_json = engine_out / "headless-demo.json"
            hl_csv = engine_out / "headless-demo.csv"
            demo_log, demo_code, demo_to, demo_sec = run_isolated(
                [
                    godot_bin,
                    "--headless",
                    "--verbose",
                    "--path",
                    str(proj_copy),
                    "--fixed-fps",
                    "60",
                    "res://demo/perf_monitor_demo.tscn",
                    "--",
                    f"--auto-quit-frames={args.frames}",
                    f"--export-json={hl_json}",
                    f"--export-csv={hl_csv}",
                ],
                work_root / safe_label / "profile-headless-demo",
                args.timeout,
            )
            (engine_out / "headless-demo.log").write_text(demo_log, encoding="utf-8")
            demo_res = parse_demo_log(demo_log, demo_code, hl_json, hl_csv, None, demo_to)
            demo_res.update(mode="headless_demo", seconds=round(demo_sec, 3))
            engine_entry["runs"].append(demo_res)
            if demo_res["status"] != "passed":
                overall_ok = False

            # 3. Optional Xvfb software-rendered passes (gl_compatibility + forward_plus)
            if args.xvfb:
                for renderer in ("gl_compatibility", "forward_plus"):
                    xvfb_test_log, xt_code, xt_to, xt_sec = run_isolated(
                        [
                            "xvfb-run",
                            "-a",
                            godot_bin,
                            "--rendering-method",
                            renderer,
                            "--audio-driver",
                            "Dummy",
                            "--path",
                            str(proj_copy),
                            "--fixed-fps",
                            "60",
                            "--script",
                            "res://tests/test_perf_monitor.gd",
                        ],
                        work_root / safe_label / f"profile-xvfb-{renderer}-tests",
                        args.timeout,
                    )
                    (engine_out / f"xvfb-{renderer}-tests.log").write_text(
                        xvfb_test_log, encoding="utf-8"
                    )
                    xt_res = parse_test_log(xvfb_test_log, xt_code, xt_to)
                    xt_res.update(mode=f"xvfb_{renderer}_tests", seconds=round(xt_sec, 3))
                    engine_entry["runs"].append(xt_res)
                    if xt_res["status"] != "passed":
                        overall_ok = False

                    xvfb_json = engine_out / f"xvfb-{renderer}-demo.json"
                    xvfb_csv = engine_out / f"xvfb-{renderer}-demo.csv"
                    xvfb_png = engine_out / f"xvfb-{renderer}-demo.png"
                    xd_log, xd_code, xd_to, xd_sec = run_isolated(
                        [
                            "xvfb-run",
                            "-a",
                            godot_bin,
                            "--rendering-method",
                            renderer,
                            "--audio-driver",
                            "Dummy",
                            "--path",
                            str(proj_copy),
                            "--fixed-fps",
                            "60",
                            "res://demo/perf_monitor_demo.tscn",
                            "--",
                            f"--auto-quit-frames={args.frames}",
                            "--enable-gpu-timing",
                            f"--export-json={xvfb_json}",
                            f"--export-csv={xvfb_csv}",
                            f"--screenshot={xvfb_png}",
                        ],
                        work_root / safe_label / f"profile-xvfb-{renderer}-demo",
                        args.timeout,
                    )
                    (engine_out / f"xvfb-{renderer}-demo.log").write_text(xd_log, encoding="utf-8")
                    xd_res = parse_demo_log(xd_log, xd_code, xvfb_json, xvfb_csv, xvfb_png, xd_to)
                    xd_res.update(mode=f"xvfb_{renderer}_demo", seconds=round(xd_sec, 3))
                    engine_entry["runs"].append(xd_res)
                    if xd_res["status"] != "passed":
                        overall_ok = False

            for run_info in engine_entry["runs"]:
                print(
                    f"{label} [{run_info['mode']}]: {run_info['status']} ({run_info['seconds']}s)"
                )
            summary["engines"].append(engine_entry)

    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
