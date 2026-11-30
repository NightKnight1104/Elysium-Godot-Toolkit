"""Automated World Streaming & LOD benchmark CLI logic separating import, warm-up, and measurement."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

from world_streaming.python.benchmark_analysis import (
    render_benchmark_csv,
    render_benchmark_markdown,
    validate_and_enrich_benchmark_report,
)
from world_streaming.python.safety_and_manifest import (
    WorldStreamingError,
    atomic_write_json,
    reject_symlinks_in_chain,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="run_world_streaming_benchmark.py",
        description="Run reproducible synthetic World Streaming & LOD benchmarks in Godot 4.",
    )
    p.add_argument(
        "--godot-bin",
        type=str,
        default="godot-4.6.3",
        help="Godot 4 binary name or path (default: godot-4.6.3).",
    )
    p.add_argument(
        "--mode",
        choices=("headless", "gl_compatibility", "forward_plus"),
        default="headless",
        help="Execution/rendering mode (default: headless).",
    )
    p.add_argument(
        "--warmup-frames", type=int, default=12, help="Warm-up frames per scenario."
    )
    p.add_argument(
        "--measured-frames", type=int, default=48, help="Measured frames per scenario."
    )
    p.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory outside repository scan root to write JSON, CSV, and Markdown reports.",
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    resolved_godot = shutil.which(args.godot_bin) or (
        str(Path(args.godot_bin).resolve()) if Path(args.godot_bin).is_file() else None
    )
    if resolved_godot is None:
        sys.stderr.write(
            f"[world-streaming-bench] Godot binary not found: {args.godot_bin}\n"
        )
        return 2

    if args.mode != "headless" and shutil.which("xvfb-run") is None:
        sys.stderr.write(
            "[world-streaming-bench] xvfb-run required for non-headless mode.\n"
        )
        return 2

    reject_symlinks_in_chain(args.output_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    src_project = _REPO_ROOT / "world_streaming" / "godot"

    with tempfile.TemporaryDirectory(prefix="elysium_ws_bench_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        proj_copy = tmp_root / "project"
        home_dir = tmp_root / "home"
        home_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_project, proj_copy)

        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["XDG_DATA_HOME"] = str(home_dir / ".local" / "share")
        env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
        env["XDG_CACHE_HOME"] = str(home_dir / ".cache")

        t_imp = time.perf_counter()
        imp = subprocess.run(
            [resolved_godot, "--headless", "--path", str(proj_copy), "--import"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        import_ms = round((time.perf_counter() - t_imp) * 1000.0, 2)
        if imp.returncode != 0:
            sys.stderr.write(
                f"[world-streaming-bench] --import failed:\n{imp.stderr}\n"
            )
            return 2

        raw_json_path = tmp_root / "raw_bench.json"
        user_args = [
            "--",
            "--warmup-frames",
            str(args.warmup_frames),
            "--measured-frames",
            str(args.measured_frames),
            "--output-json",
            str(raw_json_path),
        ]

        if args.mode == "headless":
            cmd = [
                resolved_godot,
                "--headless",
                "--path",
                str(proj_copy),
                "--script",
                "res://benchmarks/benchmark_runner.gd",
                *user_args,
            ]
        elif args.mode == "gl_compatibility":
            cmd = [
                "xvfb-run",
                "-a",
                "-s",
                "-screen 0 1280x720x24",
                resolved_godot,
                "--path",
                str(proj_copy),
                "--rendering-method",
                "gl_compatibility",
                "--rendering-driver",
                "opengl3",
                "--script",
                "res://benchmarks/benchmark_runner.gd",
                *user_args,
                "--expect-renderer",
                "gl_compatibility",
            ]
        else:
            cmd = [
                "xvfb-run",
                "-a",
                "-s",
                "-screen 0 1280x720x24",
                resolved_godot,
                "--path",
                str(proj_copy),
                "--rendering-method",
                "forward_plus",
                "--rendering-driver",
                "vulkan",
                "--script",
                "res://benchmarks/benchmark_runner.gd",
                *user_args,
                "--expect-renderer",
                "forward_plus",
            ]

        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.returncode != 0 or not raw_json_path.is_file():
            sys.stderr.write(
                f"[world-streaming-bench] Run failed (rc={proc.returncode}):\n{proc.stderr}\n"
            )
            return 2

        try:
            raw_payload = json.loads(raw_json_path.read_text(encoding="utf-8"))
            raw_payload["import_duration_ms"] = import_ms
            enriched = validate_and_enrich_benchmark_report(raw_payload)
            atomic_write_json(args.output_dir / "benchmark_report.json", enriched)
            (args.output_dir / "benchmark_summary.csv").write_text(
                render_benchmark_csv(enriched), encoding="utf-8"
            )
            (args.output_dir / "BENCHMARK_SUMMARY.md").write_text(
                render_benchmark_markdown(enriched), encoding="utf-8"
            )
        except WorldStreamingError as exc:
            sys.stderr.write(f"[world-streaming-bench][{exc.code}] {exc.message}\n")
            return 2

    sys.stdout.write(
        f"[world-streaming-bench] Completed ({args.godot_bin}, mode={args.mode}, "
        f"import_ms={import_ms}) -> {args.output_dir.name}\n"
    )
    return 0
