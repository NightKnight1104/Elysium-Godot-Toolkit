"""Command-line interface for the Navigation & AI Performance Toolkit (`navigation <subcommand>`).

Documented exit codes:
- `0`: Command succeeded and all validation / threshold / regression checks passed.
- `1`: Performance threshold breach, benchmark regression, or gameplay correctness drop.
- `2`: Invalid CLI arguments, security/path/symlink violation, limit error, or missing Godot binary.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from navigation_ai.python.godot_benchmark_driver import (
    run_godot_navigation_benchmark_suite,
)
from navigation_ai.python.metrics_and_reports import (
    analyze_diagnostic_or_benchmark_payload,
    compare_benchmark_runs,
    render_runs_csv,
    render_standalone_html_report,
)
from navigation_ai.python.safety_and_config import (
    NavigationLimitError,
    NavigationResourceLimits,
    NavigationSecurityError,
    NavigationToolkitError,
    parse_untrusted_json_bytes,
    reject_symlinks_in_path,
    validate_navigation_toolkit_config,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _read_json_file(path: Path, max_bytes: int) -> dict[str, Any]:
    reject_symlinks_in_path(path)
    if not path.is_file():
        raise NavigationToolkitError(
            "missing_file", f"Input file not found: '{path.name}'."
        )
    return parse_untrusted_json_bytes(path.read_bytes(), max_bytes=max_bytes)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="navigation",
        description="Elysium Godot 4 Navigation & AI Performance Toolkit CLI",
    )
    sub = p.add_subparsers(dest="command", required=True)

    # 1. benchmark
    p_bm = sub.add_parser(
        "benchmark",
        help="Execute controlled A-E benchmarks inside an actual Godot 4 engine process.",
    )
    p_bm.add_argument(
        "--godot", type=str, default=None, help="Godot 4 binary name or path."
    )
    p_bm.add_argument(
        "--agents",
        type=str,
        default="25,100,250,500,1000",
        help="Comma-separated agent counts.",
    )
    p_bm.add_argument(
        "--modes",
        type=str,
        default="A,B,C,D,E",
        help="Comma-separated benchmark configurations (A..E).",
    )
    p_bm.add_argument("--warmup-frames", type=int, default=6)
    p_bm.add_argument("--measured-frames", type=int, default=20)
    p_bm.add_argument("--seed", type=int, default=42)
    p_bm.add_argument("--output-dir", type=Path, required=True)

    # 2. validate-config
    p_vc = sub.add_parser(
        "validate-config",
        help="Validate an external Navigation & AI configuration JSON file.",
    )
    p_vc.add_argument("--config", type=Path, required=True)
    p_vc.add_argument("--fail-on-warnings", action="store_true")

    # 3. analyze
    p_an = sub.add_parser(
        "analyze",
        help="Analyze a benchmark or diagnostic JSON file with optional thresholds.",
    )
    p_an.add_argument("--input", type=Path, required=True)
    p_an.add_argument("--max-frame-p95-usec", type=float, default=None)
    p_an.add_argument("--max-unwanted-stuck", type=int, default=None)
    p_an.add_argument("--format", choices=("json", "csv"), default="json")

    # 4. compare
    p_cmp = sub.add_parser(
        "compare",
        help="Compare baseline vs candidate benchmark runs for CPU & gameplay correctness.",
    )
    p_cmp.add_argument("--baseline", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--max-p95-regression-pct", type=float, default=25.0)
    p_cmp.add_argument("--min-distance-retention", type=float, default=0.70)
    p_cmp.add_argument("--output-json", type=Path, default=None)

    # 5. report
    p_rep = sub.add_parser(
        "report",
        help="Export JSON, CSV, and standalone CSP-hardened HTML reports from benchmark/diagnostic data.",
    )
    p_rep.add_argument("--input", type=Path, required=True)
    p_rep.add_argument("--output-dir", type=Path, required=True)
    p_rep.add_argument("--formats", type=str, default="json,csv,html")

    return p


def main(argv: Sequence[str] | None = None) -> int:
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    if raw_args and raw_args[0] == "navigation":
        raw_args = raw_args[1:]

    parser = build_parser()
    try:
        args = parser.parse_args(raw_args)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    limits = NavigationResourceLimits()
    try:
        cmd = str(args.command)
        if cmd == "validate-config":
            raw_cfg = _read_json_file(args.config, limits.max_config_bytes)
            res = validate_navigation_toolkit_config(raw_cfg, limits)
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            if args.fail_on_warnings and res["findings"]:
                return 1
            return 0

        if cmd == "benchmark":
            reject_symlinks_in_path(args.output_dir)
            args.output_dir.mkdir(parents=True, exist_ok=True)
            agent_list = [
                int(tok.strip()) for tok in str(args.agents).split(",") if tok.strip()
            ]
            mode_list = [
                tok.strip().upper() for tok in str(args.modes).split(",") if tok.strip()
            ]
            suite = run_godot_navigation_benchmark_suite(
                repo_root=_REPO_ROOT,
                godot_binary=args.godot,
                agent_counts=agent_list,
                modes=mode_list,
                warmup_frames=args.warmup_frames,
                measured_frames=args.measured_frames,
                seed=args.seed,
            )
            analysis = analyze_diagnostic_or_benchmark_payload(suite)
            (args.output_dir / "navigation_benchmark_raw.json").write_text(
                json.dumps(suite, indent=2) + "\n", encoding="utf-8"
            )
            (args.output_dir / "navigation_benchmark_analysis.json").write_text(
                json.dumps(analysis, indent=2) + "\n", encoding="utf-8"
            )
            (args.output_dir / "navigation_benchmark.csv").write_text(
                render_runs_csv(analysis), encoding="utf-8"
            )
            (args.output_dir / "navigation_benchmark.html").write_text(
                render_standalone_html_report(analysis), encoding="utf-8"
            )
            sys.stdout.write(
                json.dumps(
                    {
                        "godot_binary": suite["godot_binary"],
                        "run_count": len(suite["runs"]),
                        "output_dir": args.output_dir.name,
                    },
                    indent=2,
                )
                + "\n"
            )
            return 0

        if cmd == "analyze":
            doc = _read_json_file(args.input, limits.max_report_bytes)
            analysis = analyze_diagnostic_or_benchmark_payload(
                doc,
                max_frame_p95_usec=args.max_frame_p95_usec,
                max_unwanted_stuck=args.max_unwanted_stuck,
            )
            if args.format == "csv":
                sys.stdout.write(render_runs_csv(analysis))
            else:
                sys.stdout.write(json.dumps(analysis, indent=2) + "\n")
            return 0 if analysis["passed"] else 1

        if cmd == "compare":
            b_doc = _read_json_file(args.baseline, limits.max_report_bytes)
            c_doc = _read_json_file(args.candidate, limits.max_report_bytes)
            cmp_res = compare_benchmark_runs(
                b_doc,
                c_doc,
                max_p95_regression_pct=args.max_p95_regression_pct,
                min_distance_retention_ratio=args.min_distance_retention,
            )
            if args.output_json is not None:
                reject_symlinks_in_path(args.output_json.parent)
                args.output_json.parent.mkdir(parents=True, exist_ok=True)
                args.output_json.write_text(
                    json.dumps(cmp_res, indent=2) + "\n", encoding="utf-8"
                )
            else:
                sys.stdout.write(json.dumps(cmp_res, indent=2) + "\n")
            return 0 if cmp_res["passed"] else 1

        if cmd == "report":
            doc = _read_json_file(args.input, limits.max_report_bytes)
            reject_symlinks_in_path(args.output_dir)
            args.output_dir.mkdir(parents=True, exist_ok=True)
            analysis = analyze_diagnostic_or_benchmark_payload(doc)
            fmts = {
                t.strip().lower() for t in str(args.formats).split(",") if t.strip()
            }
            if "json" in fmts:
                (args.output_dir / "navigation_report.json").write_text(
                    json.dumps(analysis, indent=2) + "\n", encoding="utf-8"
                )
            if "csv" in fmts:
                (args.output_dir / "navigation_report.csv").write_text(
                    render_runs_csv(analysis), encoding="utf-8"
                )
            if "html" in fmts:
                (args.output_dir / "navigation_report.html").write_text(
                    render_standalone_html_report(analysis), encoding="utf-8"
                )
            sys.stdout.write(
                json.dumps({"written_formats": sorted(fmts)}, indent=2) + "\n"
            )
            return 0

        return 2
    except ValueError as exc:
        sys.stderr.write(f"[navigation][invalid_argument] {exc}\n")
        return 2
    except (NavigationSecurityError, NavigationLimitError) as exc:
        sys.stderr.write(f"[navigation][security_or_limit:{exc.code}] {exc.message}\n")
        return 2
    except NavigationToolkitError as exc:
        sys.stderr.write(f"[navigation][error:{exc.code}] {exc.message}\n")
        return 2
