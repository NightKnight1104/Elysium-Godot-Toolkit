"""Command-line interface (`gameplay-test`) for the Automated Gameplay Testing Toolkit.

Subcommands:
- `discover` : Pure-Python static discovery of `*.json` scenarios (NEVER launches Godot).
- `validate` : Pure-Python static schema & security validation (NEVER launches Godot).
- `run`      : Authorized Godot gameplay test execution (`--allow-project-execution` required).
- `replay`   : Inspect or deterministically replay a `.repro.json` failure bundle.
- `compare`  : Pure-Python regression comparison between baseline & candidate JSON reports.
- `stress`   : Authorized 100 / 1,000-cycle stress & leak verification (`--allow-project-execution`).
- `report`   : Pure-Python conversion of suite JSON into JUnit XML, CSV, and CSP HTML.
- `flaky`    : Authorized multi-run / multi-seed flaky detection (`--allow-project-execution`).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from gameplay_testing import TOOLKIT_VERSION
from gameplay_testing.python.flaky_and_regression import (
    FlakyTestDetector,
    RegressionRunComparator,
    load_repro_bundle_statically,
)
from gameplay_testing.python.process_and_isolation import (
    GodotTestProcessManager,
    IsolatedTestProfileDir,
)
from gameplay_testing.python.report_generator import (
    load_junit_xml_safely,
    write_requested_reports,
)
from gameplay_testing.python.security_and_scenarios import (
    GameplaySecurityError,
    GameplayTestingError,
    GameplayTestingLimits,
    discover_scenarios_statically,
    parse_safe_json_bytes,
    validate_scenario_dict,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gameplay-test",
        description="Elysium Standalone Automated Gameplay Testing CLI for Godot 4.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {TOOLKIT_VERSION}"
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # 1. discover (PURE STATIC)
    p_disc = sub.add_parser(
        "discover", help="Statically discover scenarios without running Godot."
    )
    p_disc.add_argument("--scenarios-dir", type=Path, required=True)
    p_disc.add_argument("--tag", default="")
    p_disc.add_argument("--filter", default="")
    p_disc.add_argument("--json-out", type=Path, default=None)

    # 2. validate (PURE STATIC)
    p_val = sub.add_parser(
        "validate", help="Statically validate scenario file or directory."
    )
    p_val.add_argument("--path", type=Path, required=True)
    p_val.add_argument("--allowed-actions-file", type=Path, default=None)
    p_val.add_argument("--json-out", type=Path, default=None)

    # 3. run (REQUIRES --allow-project-execution)
    p_run = sub.add_parser(
        "run", help="Execute gameplay tests in an isolated Godot process."
    )
    _add_execution_common_args(p_run)
    p_run.add_argument("--tag", default="")
    p_run.add_argument("--scenario", default="")
    p_run.add_argument("--mutator", default="")
    p_run.add_argument("--retries", type=int, default=0)
    p_run.add_argument("--seed", type=int, default=0)
    p_run.add_argument("--two-process-persistence", action="store_true")
    _add_report_output_args(p_run)

    # 4. replay
    p_rep = sub.add_parser(
        "replay", help="Inspect or replay a .repro.json failure bundle."
    )
    p_rep.add_argument("--bundle", type=Path, required=True)
    p_rep.add_argument("--inspect-only", action="store_true")
    _add_execution_common_args(p_rep, godot_required=False)
    _add_report_output_args(p_rep)

    # 5. compare (PURE STATIC)
    p_cmp = sub.add_parser(
        "compare", help="Compare baseline vs candidate suite JSON reports."
    )
    p_cmp.add_argument("--baseline", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--json-out", type=Path, default=None)

    # 6. stress (REQUIRES --allow-project-execution)
    p_str = sub.add_parser(
        "stress", help="Run repeated stress transitions & leak detection."
    )
    _add_execution_common_args(p_str)
    p_str.add_argument("--iterations", type=int, default=100)
    p_str.add_argument("--category", default="all")
    p_str.add_argument("--json-out", type=Path, default=None)

    # 7. report (PURE STATIC)
    p_rpt = sub.add_parser(
        "report", help="Render JSON, JUnit XML, CSV, and/or HTML from suite JSON."
    )
    p_rpt.add_argument("--input-json", type=Path, required=True)
    p_rpt.add_argument("--verify-junit", type=Path, default=None)
    _add_report_output_args(p_rpt)

    # 8. flaky (REQUIRES --allow-project-execution)
    p_flk = sub.add_parser(
        "flaky", help="Run multi-seed / repeated executions to detect flakiness."
    )
    _add_execution_common_args(p_flk)
    p_flk.add_argument("--runs", type=int, default=5)
    p_flk.add_argument("--base-seed", type=int, default=42)
    p_flk.add_argument("--fixed-seed", action="store_true")
    p_flk.add_argument("--scenario", default="")
    p_flk.add_argument("--mutator", default="")
    p_flk.add_argument("--json-out", type=Path, default=None)

    return parser


def _add_execution_common_args(
    sub_p: argparse.ArgumentParser, *, godot_required: bool = True
) -> None:
    sub_p.add_argument(
        "--allow-project-execution",
        action="store_true",
        help="Explicitly authorize launching Godot (executes project GDScript, autoloads & plugins).",
    )
    sub_p.add_argument("--godot-bin", default="godot", required=False)
    sub_p.add_argument(
        "--project-dir", type=Path, required=godot_required, default=None
    )
    sub_p.add_argument(
        "--harness-script",
        default="res://demo/demo_e2e_harness.gd",
    )
    sub_p.add_argument("--profile-dir", type=Path, default=None)
    sub_p.add_argument("--windowed", action="store_true")
    sub_p.add_argument("--rendering-method", default="")
    sub_p.add_argument("--strict-renderer-check", action="store_true")
    sub_p.add_argument("--timeout", type=float, default=60.0)


def _add_report_output_args(sub_p: argparse.ArgumentParser) -> None:
    sub_p.add_argument("--json-out", type=Path, default=None)
    sub_p.add_argument("--junit-out", type=Path, default=None)
    sub_p.add_argument("--csv-out", type=Path, default=None)
    sub_p.add_argument("--html-out", type=Path, default=None)


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    limits = GameplayTestingLimits()
    try:
        cmd = str(args.subcommand)
        if cmd == "discover":
            return _cmd_discover(args, limits)
        if cmd == "validate":
            return _cmd_validate(args, limits)
        if cmd == "run":
            return _cmd_run(args, limits)
        if cmd == "replay":
            return _cmd_replay(args, limits)
        if cmd == "compare":
            return _cmd_compare(args, limits)
        if cmd == "stress":
            return _cmd_stress(args, limits)
        if cmd == "report":
            return _cmd_report(args, limits)
        if cmd == "flaky":
            return _cmd_flaky(args, limits)
        return 2
    except GameplaySecurityError as exc:
        _emit_json_error(exc.code, exc.message)
        return 2
    except GameplayTestingError as exc:
        _emit_json_error(exc.code, exc.message)
        return 2


def _cmd_discover(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    scenarios = discover_scenarios_statically(
        args.scenarios_dir,
        tag_filter=args.tag,
        scenario_filter=args.filter,
        limits=limits,
    )
    payload = {
        "ok": True,
        "execution_mode": "static_pure_python",
        "discovered_count": len(scenarios),
        "scenarios": [
            {
                "scenario_id": s["scenario_id"],
                "name": s["name"],
                "tags": s["tags"],
                "step_count": len(s["steps"]),
                "requires_process_restart": s["requires_process_restart"],
                "source_relpath": s.get("source_relpath", ""),
            }
            for s in scenarios
        ],
    }
    text = json.dumps(payload, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


def _cmd_validate(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    allowed_actions: set[str] | None = None
    if args.allowed_actions_file is not None:
        act_doc = parse_safe_json_bytes(
            args.allowed_actions_file.read_bytes(), max_bytes=limits.max_json_bytes
        )
        raw_list = act_doc.get("allowed_actions", [])
        if isinstance(raw_list, list):
            allowed_actions = {str(x) for x in raw_list}

    target: Path = args.path
    if target.is_symlink():
        raise GameplaySecurityError(
            "symlink_prohibited", "Target path must not be a symlink."
        )
    validated_ids: list[str] = []
    if target.is_dir():
        found = discover_scenarios_statically(
            target, allowed_actions=allowed_actions, limits=limits
        )
        validated_ids = [str(s["scenario_id"]) for s in found]
    elif target.is_file():
        doc = parse_safe_json_bytes(
            target.read_bytes(),
            max_bytes=limits.max_json_bytes,
            max_depth=limits.max_json_depth,
        )
        norm = validate_scenario_dict(
            doc, allowed_actions=allowed_actions, limits=limits
        )
        validated_ids = [str(norm["scenario_id"])]
    else:
        raise GameplayTestingError("missing_path", f"Path '{target}' does not exist.")

    payload = {
        "ok": True,
        "execution_mode": "static_pure_python",
        "validated_count": len(validated_ids),
        "scenario_ids": validated_ids,
    }
    text = json.dumps(payload, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


def _cmd_run(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    mgr = GodotTestProcessManager(limits)
    sandbox, temp_ctx = _prepare_sandbox(args.profile_dir)
    try:
        if args.two_process_persistence:
            p1_json = sandbox.root_dir / "reports" / "phase1.json"
            p2_json = sandbox.root_dir / "reports" / "phase2.json"
            base_uargs = _build_harness_user_args(
                profile_root=sandbox.root_dir,
                tag=args.tag,
                scenario=args.scenario,
                mutator=args.mutator,
                retries=args.retries,
                seed=args.seed,
            )
            two_proc = mgr.run_two_process_persistence_test(
                allow_project_execution=bool(args.allow_project_execution),
                godot_bin=args.godot_bin,
                project_dir=args.project_dir,
                script_res_path=args.harness_script,
                profile_sandbox=sandbox,
                phase1_args=[
                    *base_uargs,
                    "--mode=persistence_phase1",
                    f"--json-out={p1_json}",
                ],
                phase2_args=[
                    *base_uargs,
                    "--mode=persistence_phase2",
                    f"--json-out={p2_json}",
                ],
                phase1_json_out=p1_json,
                phase2_json_out=p2_json,
                headless=not bool(args.windowed),
                timeout_sec=args.timeout,
            )
            if args.json_out is not None:
                args.json_out.parent.mkdir(parents=True, exist_ok=True)
                args.json_out.write_text(
                    json.dumps(two_proc, indent=2) + "\n", encoding="utf-8"
                )
            sys.stdout.write(json.dumps(two_proc, indent=2) + "\n")
            return 0 if bool(two_proc["passed"]) else 1

        raw_json_out = sandbox.root_dir / "reports" / "suite_raw.json"
        uargs = _build_harness_user_args(
            profile_root=sandbox.root_dir,
            tag=args.tag,
            scenario=args.scenario,
            mutator=args.mutator,
            retries=args.retries,
            seed=args.seed,
        )
        uargs.extend(["--mode=suite", f"--json-out={raw_json_out}"])

        outcome = mgr.execute_godot_script(
            allow_project_execution=bool(args.allow_project_execution),
            godot_bin=args.godot_bin,
            project_dir=args.project_dir,
            script_res_path=args.harness_script,
            profile_sandbox=sandbox,
            headless=not bool(args.windowed),
            rendering_method=args.rendering_method,
            strict_renderer_check=bool(args.strict_renderer_check),
            user_args=uargs,
            timeout_sec=args.timeout,
            expected_json_out=raw_json_out,
        )
        if outcome.parsed_report is not None:
            norm = write_requested_reports(
                outcome.parsed_report,
                json_out=args.json_out,
                junit_out=args.junit_out,
                csv_out=args.csv_out,
                html_out=args.html_out,
            )
            if outcome.status != "PASS":
                return outcome.exit_code if outcome.exit_code != 0 else 1
            return int(norm["exit_code"])

        _emit_json_error(outcome.error_code or "runner_failed", outcome.error_message)
        return outcome.exit_code if outcome.exit_code != 0 else 2
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


def _cmd_replay(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    bundle = load_repro_bundle_statically(args.bundle, limits=limits)
    if args.inspect_only:
        summary = {
            "ok": True,
            "execution_mode": "static_pure_python",
            "scenario_id": bundle["scenario_id"],
            "failed_step_id": bundle.get("failed_step_id", ""),
            "seed": bundle.get("seed", 42),
            "original_status": bundle.get("status", ""),
            "engine_info": bundle.get("engine_info", {}),
        }
        text = json.dumps(summary, indent=2) + "\n"
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(text, encoding="utf-8")
        sys.stdout.write(text)
        return 0

    if args.project_dir is None:
        raise GameplayTestingError(
            "missing_project_dir", "--project-dir is required for replay."
        )

    args.tag = ""
    args.scenario = str(bundle["scenario_id"])
    args.mutator = ""
    args.retries = 0
    args.seed = int(bundle.get("seed", 42))
    args.two_process_persistence = False
    return _cmd_run(args, limits)


def _cmd_compare(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    base_doc = parse_safe_json_bytes(
        args.baseline.read_bytes(), max_bytes=limits.max_json_bytes
    )
    cand_doc = parse_safe_json_bytes(
        args.candidate.read_bytes(), max_bytes=limits.max_json_bytes
    )
    cmp_doc = RegressionRunComparator.compare_suite_reports(base_doc, cand_doc)
    text = json.dumps(cmp_doc, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 1 if bool(cmp_doc["has_regressions"]) else 0


def _cmd_stress(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    mgr = GodotTestProcessManager(limits)
    sandbox, temp_ctx = _prepare_sandbox(args.profile_dir)
    try:
        stress_json = sandbox.root_dir / "reports" / "stress.json"
        uargs = [
            f"--profile-root={sandbox.root_dir}",
            "--mode=stress",
            f"--iterations={args.iterations}",
            f"--category={args.category}",
            f"--json-out={stress_json}",
        ]
        outcome = mgr.execute_godot_script(
            allow_project_execution=bool(args.allow_project_execution),
            godot_bin=args.godot_bin,
            project_dir=args.project_dir,
            script_res_path=args.harness_script,
            profile_sandbox=sandbox,
            headless=not bool(args.windowed),
            rendering_method=args.rendering_method,
            strict_renderer_check=bool(args.strict_renderer_check),
            user_args=uargs,
            timeout_sec=args.timeout,
            expected_json_out=stress_json,
        )
        if outcome.parsed_report is None:
            _emit_json_error(
                outcome.error_code or "stress_failed", outcome.error_message
            )
            return 2
        text = json.dumps(outcome.parsed_report, indent=2) + "\n"
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(text, encoding="utf-8")
        sys.stdout.write(text)
        return 0 if bool(outcome.parsed_report.get("suite_passed", False)) else 1
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


def _cmd_report(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    if args.input_json.is_symlink():
        raise GameplaySecurityError(
            "symlink_prohibited", "Input JSON must not be a symlink."
        )
    doc = parse_safe_json_bytes(
        args.input_json.read_bytes(),
        max_bytes=limits.max_json_bytes,
        max_depth=limits.max_json_depth,
    )
    norm = write_requested_reports(
        doc,
        json_out=args.json_out,
        junit_out=args.junit_out,
        csv_out=args.csv_out,
        html_out=args.html_out,
    )
    if args.verify_junit is not None:
        load_junit_xml_safely(args.verify_junit, limits=limits)
    return int(norm["exit_code"])


def _cmd_flaky(args: argparse.Namespace, limits: GameplayTestingLimits) -> int:
    mgr = GodotTestProcessManager(limits)
    detector = FlakyTestDetector(limits)
    sandbox, temp_ctx = _prepare_sandbox(args.profile_dir)
    try:

        def _one_run(run_idx: int, seed_val: int) -> dict[str, Any]:
            out_p = sandbox.root_dir / "reports" / f"flaky_run_{run_idx}.json"
            uargs = _build_harness_user_args(
                profile_root=sandbox.root_dir,
                tag="",
                scenario=args.scenario,
                mutator=args.mutator,
                retries=0,
                seed=seed_val,
            )
            uargs.extend(["--mode=suite", f"--json-out={out_p}"])
            res = mgr.execute_godot_script(
                allow_project_execution=bool(args.allow_project_execution),
                godot_bin=args.godot_bin,
                project_dir=args.project_dir,
                script_res_path=args.harness_script,
                profile_sandbox=sandbox,
                headless=not bool(args.windowed),
                rendering_method=args.rendering_method,
                user_args=uargs,
                timeout_sec=args.timeout,
                expected_json_out=out_p,
            )
            if res.parsed_report is not None:
                return res.parsed_report
            return {"suite_passed": False, "aborted": True, "results": []}

        analysis = detector.analyze_repeated_runs(
            run_iteration_fn=_one_run,
            num_runs=args.runs,
            base_seed=args.base_seed,
            vary_seeds=not bool(args.fixed_seed),
        )
        text = json.dumps(analysis, indent=2) + "\n"
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(text, encoding="utf-8")
        sys.stdout.write(text)
        return 0 if bool(analysis["all_stable_and_passing"]) else 1
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


def _prepare_sandbox(
    explicit_profile_dir: Path | None,
) -> tuple[IsolatedTestProfileDir, tempfile.TemporaryDirectory[str] | None]:
    if explicit_profile_dir is not None:
        sb = IsolatedTestProfileDir(explicit_profile_dir, profile_label="cli")
        sb.initialize()
        return sb, None
    tmp = tempfile.TemporaryDirectory(prefix="elysium_gptest_")
    sb = IsolatedTestProfileDir(
        Path(tmp.name) / "isolated_profile", profile_label="ephemeral"
    )
    sb.initialize()
    return sb, tmp


def _build_harness_user_args(
    *,
    profile_root: Path,
    tag: str,
    scenario: str,
    mutator: str,
    retries: int,
    seed: int,
) -> list[str]:
    out = [f"--profile-root={profile_root}"]
    if tag:
        out.append(f"--tag={tag}")
    if scenario:
        out.append(f"--scenario={scenario}")
    if mutator:
        out.append(f"--mutator={mutator}")
    if retries > 0:
        out.append(f"--retries={retries}")
    if seed > 0:
        out.append(f"--seed={seed}")
    return out


def _emit_json_error(code: str, message: str) -> None:
    sys.stderr.write(
        json.dumps({"ok": False, "error_code": code, "message": message}) + "\n"
    )
