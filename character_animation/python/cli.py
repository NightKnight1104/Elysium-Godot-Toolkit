"""Standalone CLI (`char-anim`) for the Godot 4 Character & Animation Toolkit.

Subcommands:
- `inspect`         : Pure-Python static `.tscn`/`.tres`/`.gltf` inspection (or `--live-godot`).
- `validate`        : Pure-Python static validation (`strict`/`standard`/`mobile_budget` or `--live-godot`).
- `compare`         : Pure-Python comparison of baseline vs candidate reports.
- `report`          : Pure-Python conversion of JSON reports into JUnit XML, CSV & CSP HTML.
- `preset-validate` : Pure-Python static validation of BlendShape morph presets & catalogs.
- `benchmark`       : Authorized Godot scaling benchmark (`--allow-project-execution` required).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from character_animation import TOOLKIT_VERSION
from character_animation.python.preset_validator import validate_preset_file_statically
from character_animation.python.process_runner import GodotCharacterRunner
from character_animation.python.report_and_compare import (
    compare_reports,
    load_junit_xml_safely,
    write_all_requested_formats,
)
from character_animation.python.security_and_static_inspector import (
    CharacterSecurityError,
    CharacterToolkitError,
    CharacterToolkitLimits,
    inspect_project_statically,
    parse_safe_json_bytes,
    validate_project_statically,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="char-anim",
        description="Elysium Standalone Godot 4 Character & Animation CLI.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {TOOLKIT_VERSION}"
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # 1. inspect
    p_ins = sub.add_parser(
        "inspect", help="Inspect character skeletons, animations & BlendShapes."
    )
    p_ins.add_argument("--path", type=Path, required=True)
    p_ins.add_argument("--live-godot", action="store_true")
    _add_godot_exec_args(p_ins)
    p_ins.add_argument("--json-out", type=Path, default=None)

    # 2. validate
    p_val = sub.add_parser(
        "validate", help="Validate skeletons, skins, tracks & AnimationTrees."
    )
    p_val.add_argument("--path", type=Path, required=True)
    p_val.add_argument("--profile", default="standard")
    p_val.add_argument("--live-godot", action="store_true")
    _add_godot_exec_args(p_val)
    _add_report_args(p_val)

    # 3. compare
    p_cmp = sub.add_parser(
        "compare", help="Compare baseline vs candidate validation JSON reports."
    )
    p_cmp.add_argument("--baseline", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--json-out", type=Path, default=None)

    # 4. report
    p_rpt = sub.add_parser(
        "report", help="Export JSON, JUnit XML, CSV, and/or HTML reports."
    )
    p_rpt.add_argument("--input-json", type=Path, required=True)
    p_rpt.add_argument("--verify-junit", type=Path, default=None)
    _add_report_args(p_rpt)

    # 5. preset-validate
    p_pre = sub.add_parser(
        "preset-validate", help="Statically validate a morph customization preset."
    )
    p_pre.add_argument("--preset", type=Path, required=True)
    p_pre.add_argument("--catalog", type=Path, default=None)
    p_pre.add_argument("--json-out", type=Path, default=None)

    # 6. benchmark
    p_bmk = sub.add_parser(
        "benchmark", help="Run multi-character animation/morph scaling benchmarks."
    )
    p_bmk.add_argument("--project-dir", type=Path, required=True)
    p_bmk.add_argument("--counts", default="1,8,32,64")
    p_bmk.add_argument("--frames", type=int, default=30)
    _add_godot_exec_args(p_bmk)
    p_bmk.add_argument("--json-out", type=Path, default=None)

    return parser


def _add_godot_exec_args(sub_p: argparse.ArgumentParser) -> None:
    sub_p.add_argument(
        "--allow-project-execution",
        action="store_true",
        help="Explicitly authorize launching Godot on the target project.",
    )
    sub_p.add_argument("--godot-bin", default="godot")
    sub_p.add_argument("--harness-script", default="res://demo/demo_cli_harness.gd")
    sub_p.add_argument("--windowed", action="store_true")
    sub_p.add_argument("--rendering-method", default="")
    sub_p.add_argument("--strict-renderer-check", action="store_true")
    sub_p.add_argument("--timeout", type=float, default=60.0)


def _add_report_args(sub_p: argparse.ArgumentParser) -> None:
    sub_p.add_argument("--json-out", type=Path, default=None)
    sub_p.add_argument("--junit-out", type=Path, default=None)
    sub_p.add_argument("--csv-out", type=Path, default=None)
    sub_p.add_argument("--html-out", type=Path, default=None)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    limits = CharacterToolkitLimits()
    try:
        cmd = str(args.subcommand)
        if cmd == "inspect":
            return _cmd_inspect(args, limits)
        if cmd == "validate":
            return _cmd_validate(args, limits)
        if cmd == "compare":
            return _cmd_compare(args, limits)
        if cmd == "report":
            return _cmd_report(args, limits)
        if cmd == "preset-validate":
            return _cmd_preset_validate(args, limits)
        if cmd == "benchmark":
            return _cmd_benchmark(args, limits)
        return 2
    except CharacterSecurityError as exc:
        _write_err(exc.code, exc.message)
        return 2
    except CharacterToolkitError as exc:
        _write_err(exc.code, exc.message)
        return 2


def _cmd_inspect(args: argparse.Namespace, limits: CharacterToolkitLimits) -> int:
    if not args.live_godot:
        doc = inspect_project_statically(args.path, limits=limits)
        _emit_json(doc, args.json_out)
        return 0
    runner = GodotCharacterRunner(limits)
    res = runner.run_harness(
        allow_project_execution=bool(args.allow_project_execution),
        godot_bin=args.godot_bin,
        project_dir=args.path,
        script_res_path=args.harness_script,
        headless=not bool(args.windowed),
        rendering_method=args.rendering_method,
        strict_renderer_check=bool(args.strict_renderer_check),
        user_args=["--mode=inspect"],
        timeout_sec=args.timeout,
    )
    if res.parsed_json is None:
        _write_err(res.error_code or "runner_failed", res.error_message)
        return res.exit_code
    _emit_json(res.parsed_json, args.json_out)
    return res.exit_code


def _cmd_validate(args: argparse.Namespace, limits: CharacterToolkitLimits) -> int:
    if not args.live_godot:
        doc = validate_project_statically(
            args.path, profile_name=args.profile, limits=limits
        )
        norm = write_all_requested_formats(
            doc,
            json_out=args.json_out,
            junit_out=args.junit_out,
            csv_out=args.csv_out,
            html_out=args.html_out,
        )
        sys.stdout.write(json.dumps(norm, indent=2) + "\n")
        return 0 if bool(norm["passed"]) else 1

    runner = GodotCharacterRunner(limits)
    res = runner.run_harness(
        allow_project_execution=bool(args.allow_project_execution),
        godot_bin=args.godot_bin,
        project_dir=args.path,
        script_res_path=args.harness_script,
        headless=not bool(args.windowed),
        rendering_method=args.rendering_method,
        strict_renderer_check=bool(args.strict_renderer_check),
        user_args=["--mode=validate", f"--profile={args.profile}"],
        timeout_sec=args.timeout,
    )
    if res.parsed_json is None:
        _write_err(res.error_code or "runner_failed", res.error_message)
        return res.exit_code
    norm = write_all_requested_formats(
        res.parsed_json,
        json_out=args.json_out,
        junit_out=args.junit_out,
        csv_out=args.csv_out,
        html_out=args.html_out,
    )
    sys.stdout.write(json.dumps(norm, indent=2) + "\n")
    return res.exit_code if res.exit_code != 0 else (0 if bool(norm["passed"]) else 1)


def _cmd_compare(args: argparse.Namespace, limits: CharacterToolkitLimits) -> int:
    b_doc = parse_safe_json_bytes(
        args.baseline.read_bytes(), max_bytes=limits.max_file_bytes
    )
    c_doc = parse_safe_json_bytes(
        args.candidate.read_bytes(), max_bytes=limits.max_file_bytes
    )
    cmp_doc = compare_reports(b_doc, c_doc)
    _emit_json(cmp_doc, args.json_out)
    return 1 if bool(cmp_doc["has_regressions"]) else 0


def _cmd_report(args: argparse.Namespace, limits: CharacterToolkitLimits) -> int:
    if args.input_json.is_symlink():
        raise CharacterSecurityError(
            "symlink_prohibited", "Input JSON must not be a symlink."
        )
    doc = parse_safe_json_bytes(
        args.input_json.read_bytes(), max_bytes=limits.max_file_bytes
    )
    norm = write_all_requested_formats(
        doc,
        json_out=args.json_out,
        junit_out=args.junit_out,
        csv_out=args.csv_out,
        html_out=args.html_out,
    )
    if args.verify_junit is not None:
        load_junit_xml_safely(args.verify_junit, limits=limits)
    return 0 if bool(norm["passed"]) else 1


def _cmd_preset_validate(
    args: argparse.Namespace, limits: CharacterToolkitLimits
) -> int:
    res = validate_preset_file_statically(
        args.preset, catalog_path=args.catalog, limits=limits
    )
    _emit_json(res, args.json_out)
    return 0 if bool(res["valid"]) else 1


def _cmd_benchmark(args: argparse.Namespace, limits: CharacterToolkitLimits) -> int:
    runner = GodotCharacterRunner(limits)
    res = runner.run_harness(
        allow_project_execution=bool(args.allow_project_execution),
        godot_bin=args.godot_bin,
        project_dir=args.project_dir,
        script_res_path=args.harness_script,
        headless=not bool(args.windowed),
        rendering_method=args.rendering_method,
        strict_renderer_check=bool(args.strict_renderer_check),
        user_args=[
            "--mode=benchmark",
            f"--counts={args.counts}",
            f"--frames={args.frames}",
        ],
        timeout_sec=args.timeout,
    )
    if res.parsed_json is None:
        _write_err(res.error_code or "benchmark_failed", res.error_message)
        return res.exit_code
    _emit_json(res.parsed_json, args.json_out)
    return res.exit_code


def _emit_json(doc: dict[str, object], out_path: Path | None) -> None:
    text = json.dumps(doc, indent=2) + "\n"
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def _write_err(code: str, message: str) -> None:
    sys.stderr.write(
        json.dumps({"ok": False, "error_code": code, "message": message}) + "\n"
    )
