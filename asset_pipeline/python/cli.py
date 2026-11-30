"""Command-line interface for the Godot 4 Asset Pipeline & Validation Toolkit.

Exit codes:
- `0`: Command succeeded and all active validation/regression gates passed.
- `1`: Audit validation errors, budget warnings (with `--fail-on-warnings`), or CI regression thresholds failed.
- `2`: Invalid CLI arguments, security/traversal/symlink violation, resource limit breach, schema mismatch, or missing required Godot binary.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from asset_pipeline.python.audit_engine import AuditConfig, run_project_audit
from asset_pipeline.python.budgets_and_lod import STARTER_PROFILES, BudgetPolicy
from asset_pipeline.python.comparison import (
    RegressionThresholds,
    compare_audit_reports,
    load_audit_report_json,
)
from asset_pipeline.python.provenance_db import (
    load_provenance_database,
    render_attribution_csv,
    render_attribution_markdown,
    validate_provenance,
)
from asset_pipeline.python.reporting import (
    render_comparison_html_report,
    render_inventory_csv,
    write_audit_bundle,
)
from asset_pipeline.python.safety import (
    AssetPipelineError,
    AuditLimits,
    atomic_write_json,
    atomic_write_text,
    dumps_strict_json,
    prepare_safe_output_dir,
    prepare_safe_output_file,
)
from asset_pipeline.python.scanner import (
    DEFAULT_EXCLUDE_GLOBS,
    ScanOptions,
    scan_asset_directory,
)


def _add_common_scan_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--project-root",
        type=Path,
        required=True,
        help="Path to the Godot project or asset directory to inspect (read-only).",
    )
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        help="Glob pattern(s) to include (repeatable).",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Additional glob pattern(s) to exclude (repeatable).",
    )
    parser.add_argument(
        "--include-quarantined",
        action="store_true",
        help="Include `.gdignore` / `quarantined_invalid` directories for intentional negative testing.",
    )
    parser.add_argument(
        "--pixel-fingerprints",
        action="store_true",
        help="Compute bounded RGBA SHA-256 and 64-bit dHash fingerprints for cross-format texture duplicates.",
    )
    parser.add_argument(
        "--cache-file",
        type=Path,
        default=None,
        help="Optional incremental scan cache JSON path (outside --project-root).",
    )
    parser.add_argument(
        "--max-file-bytes",
        type=int,
        default=268_435_456,
        help="Maximum single file size in bytes (default: 256 MiB).",
    )
    parser.add_argument(
        "--overwrite-output",
        action="store_true",
        help="Allow writing into non-empty output directories or overwriting existing report files.",
    )


def _add_common_audit_args(parser: argparse.ArgumentParser) -> None:
    _add_common_scan_args(parser)
    parser.add_argument(
        "--profile",
        choices=sorted(STARTER_PROFILES),
        default="balanced",
        help="Starter customizable budget profile (default: balanced).",
    )
    parser.add_argument(
        "--budget-config",
        type=Path,
        default=None,
        help="Optional JSON or TOML budget override configuration file.",
    )
    parser.add_argument(
        "--provenance-db",
        type=Path,
        default=None,
        help="Optional path to provenance_db.json (auto-detected in project root if present).",
    )
    parser.add_argument(
        "--strict-provenance",
        action="store_true",
        help="Treat undocumented provenance or unconfirmed redistribution as errors.",
    )
    parser.add_argument(
        "--no-pot-hint",
        action="store_true",
        help="Disable informational non-power-of-two texture hints (e.g., for 2D/UI atlases).",
    )
    parser.add_argument(
        "--godot-bin",
        type=str,
        default=None,
        help="Optional Godot 4 executable for native .res/.scn/SceneState/Mesh inspection.",
    )
    parser.add_argument(
        "--require-godot",
        action="store_true",
        help="Fail with exit code 2 if no working Godot 4 executable is available.",
    )
    parser.add_argument(
        "--fail-on-warnings",
        action="store_true",
        help="Return exit code 1 when warning-level findings (including budget breaches) occur.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional directory to write JSON, CSV, and offline HTML reports.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional single JSON report output path.",
    )


def _build_scan_options(args: argparse.Namespace) -> ScanOptions:
    limits = AuditLimits(max_file_bytes=int(args.max_file_bytes))
    limits.validate()
    excludes = tuple(list(DEFAULT_EXCLUDE_GLOBS) + [str(p) for p in args.exclude])
    includes = tuple(str(p) for p in args.include)
    return ScanOptions(
        include_globs=includes,
        exclude_globs=excludes,
        respect_gdignore=not bool(args.include_quarantined),
        include_quarantined=bool(args.include_quarantined),
        compute_pixel_fingerprints=bool(args.pixel_fingerprints),
        limits=limits,
    )


def _build_audit_config(args: argparse.Namespace) -> AuditConfig:
    scan_opts = _build_scan_options(args)
    if args.cache_file is not None:
        prepare_safe_output_file(
            args.cache_file, scan_roots=[args.project_root], overwrite=True
        )
    policy = BudgetPolicy.from_profile_and_config(
        profile_name=str(args.profile),
        config_path=args.budget_config,
    )
    return AuditConfig(
        scan_options=scan_opts,
        budget_policy=policy,
        provenance_db_path=args.provenance_db,
        strict_provenance=bool(args.strict_provenance),
        recommend_power_of_two=not bool(args.no_pot_hint),
        godot_bin=args.godot_bin,
        require_godot=bool(args.require_godot),
        cache_path=args.cache_file,
        fail_on_warnings=bool(args.fail_on_warnings),
    )


def _write_optional_outputs(
    args: argparse.Namespace, report: dict[str, object], scan_roots: list[Path]
) -> None:
    if getattr(args, "output_json", None) is not None:
        safe_jf = prepare_safe_output_file(
            args.output_json,
            scan_roots=scan_roots,
            overwrite=bool(args.overwrite_output),
        )
        atomic_write_json(safe_jf, report)
    if getattr(args, "output_dir", None) is not None:
        safe_dir = prepare_safe_output_dir(
            args.output_dir,
            scan_roots=scan_roots,
            overwrite=bool(args.overwrite_output),
        )
        write_audit_bundle(safe_dir, report)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_asset_pipeline.py",
        description="Elysium Godot Toolkit — Standalone Asset Pipeline & Validation CLI",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # 1. scan
    p_scan = sub.add_parser(
        "scan", help="Fast deterministic inventory & SHA-256 duplicate scan."
    )
    _add_common_scan_args(p_scan)
    p_scan.add_argument(
        "--output-json", type=Path, default=None, help="Optional JSON output file."
    )

    # 2. validate
    p_val = sub.add_parser(
        "validate",
        help="Validate geometry, textures, .import files, LODs, budgets, dependencies, and provenance.",
    )
    _add_common_audit_args(p_val)

    # 3. inventory
    p_inv = sub.add_parser(
        "inventory", help="Export full asset inventory (JSON / CSV)."
    )
    _add_common_audit_args(p_inv)
    p_inv.add_argument(
        "--output-csv", type=Path, default=None, help="Optional CSV inventory file."
    )

    # 4. dependencies
    p_dep = sub.add_parser(
        "dependencies", help="Analyze resource dependency graph, UIDs, and cycles."
    )
    _add_common_audit_args(p_dep)

    # 5. provenance
    p_prov = sub.add_parser(
        "provenance",
        help="Validate SPDX provenance/licenses and export attribution summaries.",
    )
    _add_common_scan_args(p_prov)
    p_prov.add_argument(
        "--provenance-db",
        type=Path,
        default=None,
        help="Path to provenance_db.json (defaults to <project-root>/provenance_db.json).",
    )
    p_prov.add_argument(
        "--strict-provenance",
        action="store_true",
        help="Fail when assets lack provenance records or redistribution confirmation.",
    )
    p_prov.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for attribution exports.",
    )
    p_prov.add_argument(
        "--output-json", type=Path, default=None, help="Optional JSON output file."
    )

    # 6. compare
    p_cmp = sub.add_parser(
        "compare", help="Compare baseline and candidate audit JSON reports."
    )
    p_cmp.add_argument(
        "--baseline", type=Path, required=True, help="Baseline audit_report.json."
    )
    p_cmp.add_argument(
        "--candidate", type=Path, required=True, help="Candidate audit_report.json."
    )
    p_cmp.add_argument(
        "--output-json", type=Path, default=None, help="Optional comparison JSON."
    )
    p_cmp.add_argument(
        "--output-html", type=Path, default=None, help="Optional comparison HTML."
    )
    p_cmp.add_argument("--overwrite-output", action="store_true")
    p_cmp.add_argument(
        "--max-triangle-increase",
        type=int,
        default=None,
        help="Maximum allowed project triangle increase before failing.",
    )
    p_cmp.add_argument(
        "--max-vram-increase-bytes",
        type=int,
        default=None,
        help="Maximum allowed project estimated GPU VRAM increase in bytes.",
    )
    p_cmp.add_argument(
        "--fail-on-undocumented-provenance",
        action="store_true",
        help="Fail when newly added/modified assets lack provenance records.",
    )
    p_cmp.add_argument(
        "--allow-new-budget-breaches",
        action="store_true",
        help="Do not fail solely on newly introduced budget warnings.",
    )

    # 7. report
    p_rep = sub.add_parser(
        "report",
        help="Generate JSON, CSV, and offline HTML reports from a project or audit JSON.",
    )
    p_rep.add_argument(
        "--input-json", type=Path, default=None, help="Existing audit_report.json."
    )
    p_rep.add_argument(
        "--project-root", type=Path, default=None, help="Project directory to audit."
    )
    p_rep.add_argument(
        "--output-dir", type=Path, required=True, help="Target report directory."
    )
    p_rep.add_argument(
        "--formats",
        type=str,
        default="json,csv,html",
        help="Comma-separated formats to emit (json,csv,html).",
    )
    p_rep.add_argument(
        "--profile", choices=sorted(STARTER_PROFILES), default="balanced"
    )
    p_rep.add_argument("--budget-config", type=Path, default=None)
    p_rep.add_argument("--provenance-db", type=Path, default=None)
    p_rep.add_argument("--godot-bin", type=str, default=None)
    p_rep.add_argument("--overwrite-output", action="store_true")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    try:
        cmd = str(args.subcommand)
        if cmd == "scan":
            opts = _build_scan_options(args)
            if args.cache_file is not None:
                prepare_safe_output_file(
                    args.cache_file, scan_roots=[args.project_root], overwrite=True
                )
            inv = scan_asset_directory(
                args.project_root, options=opts, cache_path=args.cache_file
            )
            payload = inv.to_dict()
            if args.output_json is not None:
                jf = prepare_safe_output_file(
                    args.output_json,
                    scan_roots=[args.project_root],
                    overwrite=bool(args.overwrite_output),
                )
                atomic_write_json(jf, payload)
            else:
                sys.stdout.write(dumps_strict_json(payload))
            return 0

        if cmd == "validate":
            cfg = _build_audit_config(args)
            report = run_project_audit(args.project_root, cfg)
            _write_optional_outputs(args, report, [args.project_root])
            s = report["summary"]
            sys.stdout.write(
                f"[asset-pipeline] validate passed={s['passed']} files={s['total_files']} "
                f"errors={s['error_count']} warnings={s['warning_count']} "
                f"info={s['info_count']} duration_ms={s['audit_duration_ms']}\n"
            )
            return 0 if bool(s["passed"]) else 1

        if cmd == "inventory":
            cfg = _build_audit_config(args)
            report = run_project_audit(args.project_root, cfg)
            _write_optional_outputs(args, report, [args.project_root])
            if args.output_csv is not None:
                cf = prepare_safe_output_file(
                    args.output_csv,
                    scan_roots=[args.project_root],
                    overwrite=bool(args.overwrite_output),
                )
                atomic_write_text(cf, render_inventory_csv(report))
            elif args.output_json is None and args.output_dir is None:
                sys.stdout.write(render_inventory_csv(report))
            return 0

        if cmd == "dependencies":
            cfg = _build_audit_config(args)
            report = run_project_audit(args.project_root, cfg)
            _write_optional_outputs(args, report, [args.project_root])
            dep = report["dependencies"]
            if args.output_json is None and args.output_dir is None:
                sys.stdout.write(dumps_strict_json(dep))
            dep_errors = sum(1 for f in dep["findings"] if f.get("severity") == "error")
            return 1 if dep_errors > 0 else 0

        if cmd == "provenance":
            opts = _build_scan_options(args)
            inv = scan_asset_directory(args.project_root, options=opts)
            db_p = args.provenance_db or (args.project_root / "provenance_db.json")
            recs = load_provenance_database(db_p) if db_p.is_file() else None
            if args.provenance_db is not None and recs is None:
                raise AssetPipelineError(
                    "missing_provenance_db",
                    f"Provenance DB not found: '{args.provenance_db.name}'.",
                )
            prov_rep = validate_provenance(
                inv, recs, strict_provenance=bool(args.strict_provenance)
            )
            if args.output_json is not None:
                jf = prepare_safe_output_file(
                    args.output_json,
                    scan_roots=[args.project_root],
                    overwrite=bool(args.overwrite_output),
                )
                atomic_write_json(jf, prov_rep)
            if args.output_dir is not None:
                od = prepare_safe_output_dir(
                    args.output_dir,
                    scan_roots=[args.project_root],
                    overwrite=bool(args.overwrite_output),
                )
                atomic_write_json(od / "provenance_summary.json", prov_rep)
                atomic_write_text(
                    od / "ATTRIBUTION.md", render_attribution_markdown(prov_rep)
                )
                atomic_write_text(
                    od / "attribution.csv", render_attribution_csv(prov_rep)
                )
            if args.output_json is None and args.output_dir is None:
                sys.stdout.write(dumps_strict_json(prov_rep))
            prov_errors = sum(
                1 for f in prov_rep["findings"] if f.get("severity") == "error"
            )
            return 1 if prov_errors > 0 else 0

        if cmd == "compare":
            base_rep = load_audit_report_json(args.baseline)
            cand_rep = load_audit_report_json(args.candidate)
            rules = RegressionThresholds(
                fail_on_new_errors=True,
                fail_on_new_budget_breaches=not bool(args.allow_new_budget_breaches),
                fail_on_new_undocumented_provenance=bool(
                    args.fail_on_undocumented_provenance
                ),
                max_triangle_increase_total=args.max_triangle_increase,
                max_estimated_vram_increase_bytes=args.max_vram_increase_bytes,
            )
            cmp_rep = compare_audit_reports(base_rep, cand_rep, thresholds=rules)
            if args.output_json is not None:
                jf = prepare_safe_output_file(
                    args.output_json, overwrite=bool(args.overwrite_output)
                )
                atomic_write_json(jf, cmp_rep)
            if args.output_html is not None:
                hf = prepare_safe_output_file(
                    args.output_html, overwrite=bool(args.overwrite_output)
                )
                atomic_write_text(hf, render_comparison_html_report(cmp_rep))
            if args.output_json is None and args.output_html is None:
                sys.stdout.write(dumps_strict_json(cmp_rep))
            return 0 if bool(cmp_rep["passed"]) else 1

        if cmd == "report":
            if (args.input_json is None) == (args.project_root is None):
                raise AssetPipelineError(
                    "invalid_report_source",
                    "Specify exactly one of --input-json or --project-root for 'report'.",
                )
            scan_roots = [args.project_root] if args.project_root is not None else []
            safe_out = prepare_safe_output_dir(
                args.output_dir,
                scan_roots=scan_roots,
                overwrite=bool(args.overwrite_output),
            )
            if args.input_json is not None:
                report_obj = load_audit_report_json(args.input_json)
            else:
                pol = BudgetPolicy.from_profile_and_config(
                    args.profile, args.budget_config
                )
                cfg = AuditConfig(
                    budget_policy=pol,
                    provenance_db_path=args.provenance_db,
                    godot_bin=args.godot_bin,
                )
                report_obj = run_project_audit(args.project_root, cfg)

            fmts = tuple(
                tok.strip().lower()
                for tok in str(args.formats).split(",")
                if tok.strip()
            )
            unknown_fmts = set(fmts) - {"json", "csv", "html"}
            if not fmts or unknown_fmts:
                raise AssetPipelineError(
                    "invalid_report_format",
                    f"Unsupported format(s) {sorted(unknown_fmts)}; choose from json,csv,html.",
                )
            written = write_audit_bundle(safe_out, report_obj, formats=fmts)
            sys.stdout.write(dumps_strict_json({"written_files": written}))
            return 0

        return 2
    except AssetPipelineError as exc:
        sys.stderr.write(f"[asset-pipeline][error:{exc.code}] {exc.message}\n")
        return 2
