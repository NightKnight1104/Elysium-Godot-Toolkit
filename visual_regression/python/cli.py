"""Command-line interface for Elysium Visual Regression Toolkit.

Exit codes:
- `0`: All captures, baseline validations, or visual comparisons passed.
- `1`: One or more visual regressions detected (threshold violation on valid compatible images).
- `2`: Technical, CLI argument, file/mask, baseline integrity, or environment compatibility error.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, NoReturn

from visual_regression.python.baseline import (
    BaselineError,
    create_or_update_baseline,
    load_baseline_metadata,
    sanitize_baseline_id,
    validate_baseline_entry,
    verify_environment_compatibility,
)
from visual_regression.python.diff_visuals import generate_diff_artifacts
from visual_regression.python.metrics import (
    ComparisonConfig,
    ComparisonThresholds,
    ImageComparisonError,
    RectRegion,
    compare_image_files,
    strict_json_loads,
)
from visual_regression.python.report import (
    build_suite_report,
    format_console_summary,
    sanitize_display_path,
    write_reports,
)
from visual_regression.python.runner import (
    DEFAULT_GODOT_PROJECT,
    CaptureExecutionError,
    run_godot_capture,
)

EXIT_OK: int = 0
EXIT_REGRESSION: int = 1
EXIT_ERROR: int = 2


class SafeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser guaranteed to exit with EXIT_ERROR (2) on invalid CLI usage."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"CLI ERROR: {message}\n")
        raise SystemExit(EXIT_ERROR)


def _parse_roi_spec(raw: str) -> RectRegion:
    """Parse `name:x,y,w,h` or `x,y,w,h` into a `RectRegion`."""
    name = "roi"
    coords_part = raw.strip()
    if ":" in coords_part:
        name_part, coords_part = coords_part.split(":", 1)
        name = name_part.strip() or "roi"
    parts = [p.strip() for p in coords_part.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(
            f"Invalid ROI '{raw}'; expected 'x,y,w,h' or 'name:x,y,w,h'."
        )
    try:
        x, y, w, h = (int(v) for v in parts)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"ROI coordinates must be integers: '{raw}'."
        ) from exc
    return RectRegion(x=x, y=y, width=w, height=h, name=name)


def _prepare_output_dir(output_dir: Path, overwrite: bool) -> Path:
    resolved = output_dir.resolve()
    if resolved.exists():
        if not resolved.is_dir():
            raise ImageComparisonError(
                "invalid_output_dir",
                f"Output path exists and is not a directory: {resolved.name}",
            )
        if any(resolved.iterdir()) and not overwrite:
            raise ImageComparisonError(
                "output_dir_not_empty",
                f"Output directory '{resolved.name}' is already non-empty. "
                "Specify a fresh directory or pass --overwrite-output.",
            )
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _load_json_dict(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ImageComparisonError(
            "missing_config", f"{label} file not found: {path.name}"
        )
    try:
        parsed = strict_json_loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ImageComparisonError(
            "invalid_config", f"Invalid {label} JSON: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise ImageComparisonError("invalid_config", f"{label} must be a JSON object.")
    return parsed


def _build_comparison_config_from_args(
    args: argparse.Namespace, fallback_thresholds: ComparisonThresholds | None = None
) -> ComparisonConfig:
    if getattr(args, "rules_json", None) is not None:
        raw_rules = _load_json_dict(args.rules_json, "comparison rules")
        base_cfg = ComparisonConfig.from_dict(
            raw_rules, base_dir=args.rules_json.parent
        )
    else:
        base_cfg = ComparisonConfig(
            thresholds=fallback_thresholds or ComparisonThresholds(),
        )

    th = base_cfg.thresholds
    new_th = ComparisonThresholds(
        require_exact_match=bool(
            getattr(args, "require_exact", False) or th.require_exact_match
        ),
        pixel_tolerance=(
            args.pixel_tolerance
            if getattr(args, "pixel_tolerance", None) is not None
            else th.pixel_tolerance
        ),
        max_changed_pixel_ratio=(
            args.max_changed_ratio
            if getattr(args, "max_changed_ratio", None) is not None
            else th.max_changed_pixel_ratio
        ),
        max_mae=args.max_mae
        if getattr(args, "max_mae", None) is not None
        else th.max_mae,
        max_rmse=args.max_rmse
        if getattr(args, "max_rmse", None) is not None
        else th.max_rmse,
        min_psnr_db=args.min_psnr
        if getattr(args, "min_psnr", None) is not None
        else th.min_psnr_db,
        min_ssim=args.min_ssim
        if getattr(args, "min_ssim", None) is not None
        else th.min_ssim,
    )

    inc_rois = list(base_cfg.include_rois) + list(
        getattr(args, "include_rois", None) or ()
    )
    exc_rois = list(base_cfg.exclude_rois) + list(
        getattr(args, "exclude_rois", None) or ()
    )
    mask_path = getattr(args, "mask", None) or base_cfg.mask_path
    compute_ssim = base_cfg.compute_ssim and not bool(getattr(args, "no_ssim", False))

    return ComparisonConfig(
        thresholds=new_th,
        include_rois=tuple(inc_rois),
        exclude_rois=tuple(exc_rois),
        region_tolerances=base_cfg.region_tolerances,
        mask_path=mask_path,
        compute_ssim=compute_ssim,
        force_rgba=base_cfg.force_rgba or bool(getattr(args, "force_rgba", False)),
        min_active_pixel_ratio=base_cfg.min_active_pixel_ratio,
        max_comparison_bytes=base_cfg.max_comparison_bytes,
    )


def evaluate_single_item(
    entry_id: str,
    reference_png: Path,
    candidate_png: Path,
    config: ComparisonConfig,
    report_root: Path,
    diff_policy: str = "always",
    environment_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare one reference/candidate image pair and optionally write diff artifacts."""
    safe_id = sanitize_baseline_id(entry_id)
    try:
        metrics, ref_arr, cand_arr, abs_diff_u8, active_mask, changed_mask = (
            compare_image_files(reference_png, candidate_png, config=config)
        )
    except ImageComparisonError as exc:
        return {
            "id": safe_id,
            "status": "execution_error",
            "error_code": exc.code,
            "reasons": [exc.message],
            "reference_image": sanitize_display_path(reference_png),
            "candidate_image": sanitize_display_path(candidate_png),
            "environment_summary": environment_summary or {},
            "thresholds": config.thresholds.to_dict(),
            "metrics": None,
            "artifacts": {},
        }

    status = "passed" if metrics.passed else "regression"
    should_write_diffs = diff_policy == "always" or (
        diff_policy == "on-failure" and status != "passed"
    )
    artifacts_dict: dict[str, Any] = {}
    if should_write_diffs:
        diff_dir = report_root / "diffs" / safe_id
        diff_paths = generate_diff_artifacts(
            output_dir=diff_dir,
            ref_arr=ref_arr,
            cand_arr=cand_arr,
            abs_diff_u8=abs_diff_u8,
            active_mask=active_mask,
            changed_mask=changed_mask,
            peak_x=metrics.peak_x,
            peak_y=metrics.peak_y,
            include_hotspot_zoom=True,
        )
        artifacts_dict = diff_paths.to_relative_dict(report_root)

    return {
        "id": safe_id,
        "status": status,
        "reasons": list(metrics.failure_reasons),
        "reference_image": sanitize_display_path(reference_png),
        "candidate_image": sanitize_display_path(candidate_png),
        "environment_summary": environment_summary or {},
        "thresholds": config.thresholds.to_dict(),
        "metrics": metrics.to_dict(),
        "artifacts": artifacts_dict,
    }


def _cmd_capture(args: argparse.Namespace) -> int:
    try:
        out_dir = _prepare_output_dir(args.output, args.overwrite_output)
        if args.manifest is not None:
            manifest = _load_json_dict(args.manifest, "capture manifest")
        else:
            if not args.scene:
                raise ImageComparisonError(
                    "missing_argument",
                    "Specify either --manifest or --scene for capture.",
                )
            shot_id = args.shot_id or f"{Path(args.scene).stem}_{args.camera}"
            manifest = {
                "schema_version": 1,
                "shots": [
                    {
                        "id": sanitize_baseline_id(shot_id),
                        "scene_path": args.scene,
                        "camera_name": args.camera,
                        "width": args.width,
                        "height": args.height,
                        "graphics_profile": args.profile,
                        "seed": args.seed,
                        "warmup_frames": args.warmup_frames,
                        "capture_frame": args.capture_frame,
                        "variant": args.variant,
                    }
                ],
            }

        summary = run_godot_capture(
            godot_bin=args.godot,
            capture_manifest=manifest,
            output_dir=out_dir,
            renderer=args.renderer,
            use_xvfb=args.xvfb,
            godot_project_dir=args.project,
            timeout_sec=args.timeout,
        )
        env = summary.get("environment", {})
        print(
            f"Captured {len(summary.get('shots', []))} shot(s) using "
            f"{env.get('engine_version')} [{env.get('rendering_method')}/{env.get('rendering_driver')}]"
        )
        return EXIT_OK
    except (ImageComparisonError, BaselineError, CaptureExecutionError) as exc:
        sys.stderr.write(f"CAPTURE ERROR: {exc}\n")
        return EXIT_ERROR


def _cmd_compare(args: argparse.Namespace) -> int:
    try:
        out_dir = _prepare_output_dir(args.output, args.overwrite_output)
    except ImageComparisonError as exc:
        sys.stderr.write(f"ERROR: {exc.message}\n")
        return EXIT_ERROR

    env_summary: dict[str, Any] = {}
    fallback_th: ComparisonThresholds | None = None
    ref_png: Path

    if args.baseline_dir is not None:
        if not args.baseline_id:
            sys.stderr.write(
                "ERROR: --baseline-id is required when --baseline-dir is used.\n"
            )
            return EXIT_ERROR
        try:
            ref_png, base_meta = load_baseline_metadata(
                args.baseline_dir, args.baseline_id
            )
            fallback_th = base_meta.thresholds
            env_summary = {
                "engine_version": base_meta.engine_version,
                "rendering_method": base_meta.rendering_method,
                "rendering_driver": base_meta.rendering_driver,
                "graphics_profile": base_meta.graphics_profile,
            }
        except BaselineError as exc:
            entry = {
                "id": args.baseline_id,
                "status": exc.category,
                "reasons": [exc.message],
                "environment_summary": {},
                "metrics": None,
                "artifacts": {},
            }
            report = build_suite_report("Visual Regression Comparison", [entry])
            write_reports(report, out_dir)
            print(format_console_summary(report))
            return int(report["exit_code"])

        if args.candidate_meta is None and not args.allow_environment_mismatch:
            entry = {
                "id": base_meta.baseline_id,
                "status": "incompatible_environment",
                "reasons": [
                    (
                        "--candidate-meta is required to verify renderer, camera, seed "
                        "and graphics profile against the baseline (or pass "
                        "--allow-environment-mismatch explicitly)."
                    )
                ],
                "environment_summary": env_summary,
                "metrics": None,
                "artifacts": {},
            }
            report = build_suite_report("Visual Regression Comparison", [entry])
            write_reports(report, out_dir)
            print(format_console_summary(report))
            return int(report["exit_code"])
        if args.candidate_meta is not None:
            try:
                cand_meta = _load_json_dict(
                    args.candidate_meta, "candidate capture metadata"
                )
            except ImageComparisonError as exc:
                sys.stderr.write(f"ERROR: {exc.message}\n")
                return EXIT_ERROR
            if not args.allow_environment_mismatch:
                incompat = verify_environment_compatibility(
                    base_meta,
                    cand_meta,
                    require_same_engine_version=args.strict_engine_version,
                )
                if incompat:
                    entry = {
                        "id": base_meta.baseline_id,
                        "status": "incompatible_environment",
                        "reasons": incompat,
                        "environment_summary": env_summary,
                        "metrics": None,
                        "artifacts": {},
                    }
                    report = build_suite_report("Visual Regression Comparison", [entry])
                    write_reports(report, out_dir)
                    print(format_console_summary(report))
                    return int(report["exit_code"])
        entry_id = base_meta.baseline_id
    else:
        if args.reference is None:
            sys.stderr.write(
                "ERROR: Specify either --reference or (--baseline-dir and --baseline-id).\n"
            )
            return EXIT_ERROR
        ref_png = args.reference
        entry_id = args.id or args.candidate.stem

    try:
        cfg = _build_comparison_config_from_args(args, fallback_thresholds=fallback_th)
    except ImageComparisonError as exc:
        sys.stderr.write(f"ERROR: {exc.message}\n")
        return EXIT_ERROR

    entry = evaluate_single_item(
        entry_id=entry_id,
        reference_png=ref_png,
        candidate_png=args.candidate,
        config=cfg,
        report_root=out_dir,
        diff_policy=args.diff_mode,
        environment_summary=env_summary,
    )
    report = build_suite_report("Visual Regression Comparison", [entry])
    write_reports(report, out_dir)
    print(format_console_summary(report))
    return int(report["exit_code"])


def _cmd_suite(args: argparse.Namespace) -> int:
    try:
        out_dir = _prepare_output_dir(args.output, args.overwrite_output)
    except ImageComparisonError as exc:
        sys.stderr.write(f"ERROR: {exc.message}\n")
        return EXIT_ERROR

    capture_dir: Path
    if args.capture_dir is not None:
        capture_dir = args.capture_dir.resolve()
    else:
        if not args.godot or not args.manifest:
            sys.stderr.write(
                "ERROR: Specify either --capture-dir or both --godot and --manifest.\n"
            )
            return EXIT_ERROR
        try:
            manifest = _load_json_dict(args.manifest, "capture manifest")
            capture_dir = out_dir / "captured_candidates"
            run_godot_capture(
                godot_bin=args.godot,
                capture_manifest=manifest,
                output_dir=capture_dir,
                renderer=args.renderer,
                use_xvfb=args.xvfb,
                godot_project_dir=args.project,
                timeout_sec=args.timeout,
            )
        except (ImageComparisonError, CaptureExecutionError) as exc:
            sys.stderr.write(f"SUITE CAPTURE ERROR: {exc}\n")
            return EXIT_ERROR

    summary_file = capture_dir / "capture_summary.json"
    if not summary_file.is_file():
        sys.stderr.write(
            f"ERROR: capture_summary.json not found in {capture_dir.name}.\n"
        )
        return EXIT_ERROR

    try:
        cap_summary = _load_json_dict(summary_file, "capture_summary.json")
    except ImageComparisonError as exc:
        sys.stderr.write(f"ERROR: {exc.message}\n")
        return EXIT_ERROR

    shots = cap_summary.get("shots", [])
    if not isinstance(shots, list) or not shots:
        sys.stderr.write("ERROR: capture_summary.json contains no shots.\n")
        return EXIT_ERROR

    entries: list[dict[str, Any]] = []
    for shot in shots:
        shot_id = str(shot.get("baseline_id") or shot.get("id", ""))
        cand_png = capture_dir / str(shot.get("image_file", ""))
        cand_meta_path = capture_dir / str(shot.get("meta_file", ""))

        try:
            safe_id = sanitize_baseline_id(shot_id)
        except BaselineError as exc:
            entries.append(
                {
                    "id": shot_id or "invalid",
                    "status": "execution_error",
                    "reasons": [exc.message],
                    "environment_summary": {},
                    "metrics": None,
                    "artifacts": {},
                }
            )
            continue

        try:
            ref_png, base_meta = load_baseline_metadata(args.baseline_dir, safe_id)
        except BaselineError as exc:
            entries.append(
                {
                    "id": safe_id,
                    "status": exc.category,
                    "reasons": [exc.message],
                    "environment_summary": {},
                    "metrics": None,
                    "artifacts": {},
                }
            )
            continue

        try:
            cand_meta = _load_json_dict(cand_meta_path, "shot metadata")
        except ImageComparisonError as exc:
            entries.append(
                {
                    "id": safe_id,
                    "status": "execution_error",
                    "reasons": [exc.message],
                    "environment_summary": {},
                    "metrics": None,
                    "artifacts": {},
                }
            )
            continue

        cand_env = cand_meta.get("environment", {})
        env_summary = {
            "engine_version": cand_env.get("engine_version", base_meta.engine_version),
            "rendering_method": cand_env.get(
                "rendering_method", base_meta.rendering_method
            ),
            "rendering_driver": cand_env.get(
                "rendering_driver", base_meta.rendering_driver
            ),
            "graphics_profile": cand_meta.get(
                "graphics_profile", base_meta.graphics_profile
            ),
        }

        if not args.allow_environment_mismatch:
            incompat = verify_environment_compatibility(
                base_meta,
                cand_meta,
                require_same_engine_version=args.strict_engine_version,
            )
            if incompat:
                entries.append(
                    {
                        "id": safe_id,
                        "status": "incompatible_environment",
                        "reasons": incompat,
                        "environment_summary": env_summary,
                        "metrics": None,
                        "artifacts": {},
                    }
                )
                continue

        try:
            cfg = _build_comparison_config_from_args(
                args, fallback_thresholds=base_meta.thresholds
            )
        except ImageComparisonError as exc:
            entries.append(
                {
                    "id": safe_id,
                    "status": "execution_error",
                    "reasons": [exc.message],
                    "environment_summary": env_summary,
                    "metrics": None,
                    "artifacts": {},
                }
            )
            continue

        entries.append(
            evaluate_single_item(
                entry_id=safe_id,
                reference_png=ref_png,
                candidate_png=cand_png,
                config=cfg,
                report_root=out_dir,
                diff_policy=args.diff_mode,
                environment_summary=env_summary,
            )
        )

    report = build_suite_report(
        title=args.title,
        entries=entries,
        metadata={
            "baseline_dir": sanitize_display_path(args.baseline_dir),
            "capture_engine": cap_summary.get("environment", {}).get("engine_version"),
            "capture_renderer": cap_summary.get("environment", {}).get(
                "rendering_method"
            ),
        },
    )
    write_reports(report, out_dir)
    print(format_console_summary(report))
    return int(report["exit_code"])


def _cmd_baseline_create(args: argparse.Namespace) -> int:
    try:
        thresholds: ComparisonThresholds | None = None
        if args.thresholds_json is not None:
            raw_th = _load_json_dict(args.thresholds_json, "thresholds JSON")
            thresholds = ComparisonThresholds.from_dict(
                raw_th.get("thresholds", raw_th)
            )
            thresholds.validate()

        summary_file = args.capture_dir / "capture_summary.json"
        cap_summary = _load_json_dict(summary_file, "capture_summary.json")
        shots = cap_summary.get("shots", [])
        if not isinstance(shots, list) or not shots:
            raise ImageComparisonError(
                "empty_capture", "No shots found in capture_summary.json."
            )

        # Pre-check overwrite safety across all shots BEFORE writing any file
        if not args.update_existing:
            for shot in shots:
                bid = sanitize_baseline_id(
                    str(shot.get("baseline_id") or shot.get("id", ""))
                )
                if (args.baseline_dir / f"{bid}.png").exists() or (
                    args.baseline_dir / f"{bid}.meta.json"
                ).exists():
                    raise BaselineError(
                        "overwrite_prohibited",
                        f"Baseline '{bid}' already exists. Pass --update-existing to overwrite.",
                    )

        created_ids: list[str] = []
        for shot in shots:
            bid = sanitize_baseline_id(
                str(shot.get("baseline_id") or shot.get("id", ""))
            )
            img_path = args.capture_dir / str(shot.get("image_file", ""))
            meta_path = args.capture_dir / str(shot.get("meta_file", ""))
            shot_meta = _load_json_dict(meta_path, "shot capture metadata")
            shot_th = thresholds
            if shot_th is None and isinstance(shot.get("thresholds"), dict):
                shot_th = ComparisonThresholds.from_dict(shot["thresholds"])
            create_or_update_baseline(
                baseline_dir=args.baseline_dir,
                baseline_id=bid,
                source_image=img_path,
                capture_meta=shot_meta,
                project_commit_sha=args.commit_sha,
                thresholds=shot_th,
                allow_update=args.update_existing,
            )
            created_ids.append(bid)

        print(
            f"Registered {len(created_ids)} baseline(s) in '{args.baseline_dir.name}': "
            + ", ".join(created_ids)
        )
        return EXIT_OK
    except (ImageComparisonError, BaselineError) as exc:
        sys.stderr.write(f"BASELINE ERROR: {exc}\n")
        return EXIT_ERROR


def _cmd_baseline_validate(args: argparse.Namespace) -> int:
    if not args.baseline_dir.is_dir():
        sys.stderr.write(
            f"BASELINE ERROR: Directory not found: {args.baseline_dir.name}\n"
        )
        return EXIT_ERROR

    meta_files = sorted(args.baseline_dir.glob("*.meta.json"))
    png_files = sorted(args.baseline_dir.glob("*.png"))
    candidate_ids = sorted(
        {f.name[: -len(".meta.json")] for f in meta_files} | {f.stem for f in png_files}
    )
    if not candidate_ids:
        sys.stderr.write(
            f"BASELINE ERROR: No baseline entries found in {args.baseline_dir.name}\n"
        )
        return EXIT_ERROR

    results = [validate_baseline_entry(args.baseline_dir, bid) for bid in candidate_ids]
    invalid = [r for r in results if r["status"] != "valid"]
    payload = {
        "baseline_dir": sanitize_display_path(args.baseline_dir),
        "total": len(results),
        "valid": len(results) - len(invalid),
        "invalid": len(invalid),
        "entries": results,
    }
    if args.json_output is not None:
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )

    print(
        f"Validated {payload['total']} baseline(s): "
        f"{payload['valid']} valid, {payload['invalid']} invalid"
    )
    for item in invalid:
        print(
            f"  [INVALID:{item['status']}] {item['baseline_id']}: {item.get('error')}"
        )
    return EXIT_OK if not invalid else EXIT_ERROR


def _finite_float(raw: str) -> float:
    """argparse type: finite float only (`nan`, `inf`, `-inf` are rejected)."""
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid number: {raw!r}") from exc
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"non-finite number not permitted: {raw!r}")
    return value


def _add_threshold_and_mask_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--rules-json",
        type=Path,
        help="JSON file with thresholds/ROIs/regional tolerances",
    )
    parser.add_argument(
        "--require-exact", action="store_true", help="Require max channel diff == 0"
    )
    parser.add_argument(
        "--pixel-tolerance", type=int, help="Per-pixel channel delta tolerance (0..255)"
    )
    parser.add_argument(
        "--max-changed-ratio",
        type=_finite_float,
        help="Max allowed changed pixel ratio (0..1)",
    )
    parser.add_argument(
        "--max-mae", type=_finite_float, help="Max allowed MAE (0..255)"
    )
    parser.add_argument(
        "--max-rmse", type=_finite_float, help="Max allowed RMSE (0..255)"
    )
    parser.add_argument("--min-psnr", type=_finite_float, help="Min allowed PSNR in dB")
    parser.add_argument(
        "--min-ssim", type=_finite_float, help="Min allowed SSIM (-1..1)"
    )
    parser.add_argument("--no-ssim", action="store_true", help="Skip SSIM calculation")
    parser.add_argument(
        "--force-rgba",
        action="store_true",
        help="Evaluate 4-channel RGBA even for opaque inputs",
    )
    parser.add_argument(
        "--include-roi",
        action="append",
        dest="include_rois",
        type=_parse_roi_spec,
        help="Active rectangular ROI 'x,y,w,h' or 'name:x,y,w,h' (repeatable)",
    )
    parser.add_argument(
        "--exclude-roi",
        action="append",
        dest="exclude_rois",
        type=_parse_roi_spec,
        help="Excluded rectangular region 'x,y,w,h' or 'name:x,y,w,h' (repeatable)",
    )
    parser.add_argument(
        "--mask",
        type=Path,
        help="PNG mask (bright >127 = active, dark/transparent = excluded)",
    )
    parser.add_argument(
        "--diff-mode",
        choices=("always", "on-failure", "never"),
        default="always",
        help="When to write visual diff images (default: always)",
    )


def build_parser() -> SafeArgumentParser:
    parser = SafeArgumentParser(
        prog="visual_regression",
        description="Elysium Godot Toolkit — Visual Regression CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. capture
    p_cap = sub.add_parser("capture", help="Capture deterministic Godot 4 screenshots")
    p_cap.add_argument("--godot", required=True, help="Godot 4 executable name or path")
    p_cap.add_argument(
        "--project", type=Path, default=DEFAULT_GODOT_PROJECT, help="Godot project path"
    )
    p_cap.add_argument(
        "--manifest", type=Path, help="Batch capture suite JSON manifest"
    )
    p_cap.add_argument(
        "--scene", help="Single scene res:// path (when --manifest is omitted)"
    )
    p_cap.add_argument(
        "--camera", default="overview", help="Camera name for single-scene capture"
    )
    p_cap.add_argument("--shot-id", help="Output identifier for single-scene capture")
    p_cap.add_argument("--width", type=int, default=640)
    p_cap.add_argument("--height", type=int, default=360)
    p_cap.add_argument("--profile", choices=("low", "medium", "high"), default="medium")
    p_cap.add_argument("--seed", type=int, default=1337)
    p_cap.add_argument("--warmup-frames", type=int, default=8)
    p_cap.add_argument("--capture-frame", type=int, default=0)
    p_cap.add_argument(
        "--variant", default="baseline", help="Scene perturbation variant"
    )
    p_cap.add_argument(
        "--renderer",
        choices=("gl_compatibility", "forward_plus", "mobile"),
        default="gl_compatibility",
    )
    p_cap.add_argument(
        "--xvfb", action="store_true", help="Run inside isolated xvfb-run display"
    )
    p_cap.add_argument("--timeout", type=int, default=120)
    p_cap.add_argument(
        "--output", type=Path, required=True, help="Output directory for captures"
    )
    p_cap.add_argument("--overwrite-output", action="store_true")

    # 2. compare
    p_cmp = sub.add_parser(
        "compare", help="Compare two images or a candidate against one baseline"
    )
    p_cmp.add_argument("--reference", type=Path, help="Reference PNG path")
    p_cmp.add_argument(
        "--baseline-dir",
        type=Path,
        help="Baseline directory (alternative to --reference)",
    )
    p_cmp.add_argument("--baseline-id", help="Baseline identifier in --baseline-dir")
    p_cmp.add_argument(
        "--candidate", type=Path, required=True, help="Candidate PNG path"
    )
    p_cmp.add_argument(
        "--candidate-meta", type=Path, help="Candidate .capture.json metadata"
    )
    p_cmp.add_argument("--id", help="Comparison identifier in generated report")
    p_cmp.add_argument("--allow-environment-mismatch", action="store_true")
    p_cmp.add_argument("--strict-engine-version", action="store_true")
    _add_threshold_and_mask_args(p_cmp)
    p_cmp.add_argument(
        "--output", type=Path, required=True, help="Report & diff output directory"
    )
    p_cmp.add_argument("--overwrite-output", action="store_true")

    # 3. suite
    p_suite = sub.add_parser(
        "suite", help="Batch-compare captured shots against a baseline directory"
    )
    p_suite.add_argument(
        "--baseline-dir", type=Path, required=True, help="Directory of baselines"
    )
    p_suite.add_argument(
        "--capture-dir", type=Path, help="Existing directory of captured shots"
    )
    p_suite.add_argument(
        "--godot", help="Optional Godot binary to capture before comparing"
    )
    p_suite.add_argument("--project", type=Path, default=DEFAULT_GODOT_PROJECT)
    p_suite.add_argument(
        "--manifest", type=Path, help="Capture suite manifest when --godot is used"
    )
    p_suite.add_argument(
        "--renderer",
        choices=("gl_compatibility", "forward_plus", "mobile"),
        default="gl_compatibility",
    )
    p_suite.add_argument("--xvfb", action="store_true")
    p_suite.add_argument("--timeout", type=int, default=120)
    p_suite.add_argument("--allow-environment-mismatch", action="store_true")
    p_suite.add_argument("--strict-engine-version", action="store_true")
    p_suite.add_argument("--title", default="Elysium Visual Regression Suite Report")
    _add_threshold_and_mask_args(p_suite)
    p_suite.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output directory for JSON/HTML/diffs",
    )
    p_suite.add_argument("--overwrite-output", action="store_true")

    # 4. baseline-create
    p_bcreate = sub.add_parser(
        "baseline-create",
        help="Explicitly create or update baselines from a capture directory",
    )
    p_bcreate.add_argument("--baseline-dir", type=Path, required=True)
    p_bcreate.add_argument("--capture-dir", type=Path, required=True)
    p_bcreate.add_argument("--commit-sha", default="unknown")
    p_bcreate.add_argument(
        "--thresholds-json", type=Path, help="Default thresholds JSON"
    )
    p_bcreate.add_argument(
        "--update-existing",
        action="store_true",
        help="Explicitly authorize overwriting existing baseline entries",
    )

    # 5. baseline-validate
    p_bval = sub.add_parser(
        "baseline-validate",
        help="Validate SHA-256 checksums and metadata of existing baselines",
    )
    p_bval.add_argument("--baseline-dir", type=Path, required=True)
    p_bval.add_argument(
        "--json-output", type=Path, help="Optional validation JSON report path"
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "capture": _cmd_capture,
        "compare": _cmd_compare,
        "suite": _cmd_suite,
        "baseline-create": _cmd_baseline_create,
        "baseline-validate": _cmd_baseline_validate,
    }
    handler = dispatch[args.command]
    return handler(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
