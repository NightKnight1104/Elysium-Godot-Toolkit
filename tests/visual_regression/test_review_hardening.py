"""Negative regression tests for the independent review corrections of PR #7.

Each test pins one reproduced finding so that it cannot silently return.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np
from PIL import Image

from visual_regression.python.baseline import (
    BaselineError,
    load_baseline_metadata,
    verify_environment_compatibility,
)
from visual_regression.python.cli import EXIT_ERROR, EXIT_OK
from visual_regression.python.cli import main as cli_main
from visual_regression.python.metrics import (
    ComparisonConfig,
    ComparisonThresholds,
    ImageComparisonError,
    RectRegion,
    RegionTolerance,
    compare_image_arrays,
    compare_image_files,
    estimate_comparison_peak_bytes,
    strict_json_loads,
)
from visual_regression.python.runner import (
    CaptureExecutionError,
    validate_capture_manifest,
)


class StrictThresholdParsingTests(unittest.TestCase):
    """Thresholds must be typed, finite, range-checked and parsed from strict JSON."""

    def test_non_finite_json_constants_are_rejected(self) -> None:
        for raw in ('{"max_mae": Infinity}', '{"max_mae": NaN}', '{"x": -Infinity}'):
            with self.assertRaises(ValueError, msg=raw):
                strict_json_loads(raw)

    def test_infinite_or_nan_thresholds_are_rejected(self) -> None:
        for key in ("max_mae", "max_rmse", "min_psnr_db", "min_ssim"):
            for bad in (float("inf"), float("nan"), float("-inf")):
                with self.assertRaises(ImageComparisonError, msg=f"{key}={bad}"):
                    ComparisonThresholds(**{key: bad}).validate()  # type: ignore[arg-type]
        with self.assertRaises(ImageComparisonError):
            ComparisonThresholds(max_changed_pixel_ratio=float("nan")).validate()

    def test_type_coercion_is_rejected(self) -> None:
        bad_payloads: list[dict[str, object]] = [
            {"pixel_tolerance": True},
            {"pixel_tolerance": 2.5},
            {"pixel_tolerance": "3"},
            {"require_exact_match": "false"},
            {"max_mae": "0.5"},
            {"max_changed_pixel_ratio": False},
            {"min_ssim": [0.9]},
        ]
        for payload in bad_payloads:
            with self.assertRaises(ImageComparisonError, msg=repr(payload)):
                ComparisonThresholds.from_dict(payload)
        with self.assertRaises(ImageComparisonError):
            ComparisonThresholds.from_dict([1, 2])  # type: ignore[arg-type]

    def test_integral_json_floats_are_accepted_as_integers(self) -> None:
        # Godot's JSON writer emits integral numbers as floats (e.g. 3.0).
        th = ComparisonThresholds.from_dict({"pixel_tolerance": 3.0})
        self.assertEqual(th.pixel_tolerance, 3)
        self.assertIsInstance(th.pixel_tolerance, int)

    def test_out_of_range_thresholds_are_rejected_on_parse(self) -> None:
        for payload in (
            {"pixel_tolerance": 256},
            {"max_changed_pixel_ratio": 1.5},
            {"max_mae": -1.0},
            {"min_ssim": 1.5},
        ):
            with self.assertRaises(ImageComparisonError, msg=repr(payload)):
                ComparisonThresholds.from_dict(payload)

    def test_region_tolerance_rejects_non_finite_values(self) -> None:
        region = RectRegion(x=0, y=0, width=4, height=4, name="r")
        for kwargs in (
            {"max_mae": float("nan")},
            {"max_rmse": float("inf")},
            {"max_changed_pixel_ratio": float("nan")},
        ):
            with self.assertRaises(ImageComparisonError, msg=repr(kwargs)):
                RegionTolerance(region=region, **kwargs).validate(16, 16)  # type: ignore[arg-type]
        with self.assertRaises(ImageComparisonError):
            RegionTolerance.from_dict(
                {"x": 0, "y": 0, "width": 4, "height": 4, "pixel_tolerance": True}
            )
        with self.assertRaises(ImageComparisonError):
            RectRegion.from_dict({"x": "0", "y": 0, "width": 4, "height": 4})

    def test_min_active_pixel_ratio_and_flags_are_validated(self) -> None:
        for bad in (0.0, -0.1, 1.5, True, "0.5"):
            with self.assertRaises(ImageComparisonError, msg=repr(bad)):
                ComparisonConfig.from_dict({"min_active_pixel_ratio": bad})
        for key in ("compute_ssim", "force_rgba"):
            with self.assertRaises(ImageComparisonError):
                ComparisonConfig.from_dict({key: "false"})
        with self.assertRaises(ImageComparisonError):
            ComparisonConfig.from_dict({"exclude_rois": {"x": 0}})

    def test_valid_example_rules_still_parse(self) -> None:
        example = (
            Path(__file__).resolve().parents[2]
            / "visual_regression"
            / "examples"
            / "comparison_rules_example.json"
        )
        cfg = ComparisonConfig.from_dict(
            strict_json_loads(example.read_text(encoding="utf-8")),
            base_dir=example.parent,
        )
        self.assertEqual(cfg.thresholds.pixel_tolerance, 3)
        self.assertEqual(len(cfg.region_tolerances), 1)

    def test_cli_rejects_non_finite_threshold_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for flag in ("--max-mae", "--min-ssim", "--max-changed-ratio"):
                with self.assertRaises(SystemExit) as ctx:
                    cli_main(
                        [
                            "compare",
                            "--reference",
                            str(Path(tmp) / "a.png"),
                            "--candidate",
                            str(Path(tmp) / "b.png"),
                            "--output",
                            str(Path(tmp) / "out"),
                            flag,
                            "nan",
                        ]
                    )
                self.assertEqual(ctx.exception.code, EXIT_ERROR)

    def test_rules_file_with_infinity_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules = root / "rules.json"
            rules.write_text('{"thresholds": {"max_mae": Infinity}}', encoding="utf-8")
            rc = cli_main(
                [
                    "compare",
                    "--reference",
                    str(root / "a.png"),
                    "--candidate",
                    str(root / "b.png"),
                    "--rules-json",
                    str(rules),
                    "--output",
                    str(root / "out"),
                ]
            )
            self.assertEqual(rc, EXIT_ERROR)


class MaskPathContainmentTests(unittest.TestCase):
    """A rules file must not be able to point the mask loader outside its directory."""

    def test_absolute_and_traversal_mask_paths_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules_dir = Path(tmp) / "rules"
            rules_dir.mkdir()
            for raw in ("/etc/hostname", "../outside.png", "sub/../../x.png", "", 5):
                with self.assertRaises(ImageComparisonError, msg=repr(raw)):
                    ComparisonConfig.from_dict({"mask_path": raw}, base_dir=rules_dir)

    def test_symlink_escaping_rules_dir_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules_dir = root / "rules"
            rules_dir.mkdir()
            (root / "secret.png").write_bytes(b"x")
            (rules_dir / "mask.png").symlink_to(root / "secret.png")
            with self.assertRaises(ImageComparisonError):
                ComparisonConfig.from_dict(
                    {"mask_path": "mask.png"}, base_dir=rules_dir
                )

    def test_contained_relative_mask_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules_dir = Path(tmp)
            (rules_dir / "masks").mkdir()
            cfg = ComparisonConfig.from_dict(
                {"mask_path": "masks/m.png"}, base_dir=rules_dir
            )
            self.assertEqual(cfg.mask_path, (rules_dir / "masks" / "m.png").resolve())

    def test_mask_path_without_base_dir_is_rejected(self) -> None:
        with self.assertRaises(ImageComparisonError):
            ComparisonConfig.from_dict({"mask_path": "m.png"})


class SsimMaskConsistencyTests(unittest.TestCase):
    """Excluded pixels must not influence SSIM through the 11x11 window footprint."""

    def test_changes_only_in_excluded_region_keep_ssim_at_one(self) -> None:
        rng = np.random.default_rng(1)
        ref = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
        cand = ref.copy()
        cand[:, 32:] = 255 - cand[:, 32:]
        cfg = ComparisonConfig(
            thresholds=ComparisonThresholds(min_ssim=0.99),
            exclude_rois=(RectRegion(x=32, y=0, width=32, height=64, name="right"),),
        )
        metrics, *_ = compare_image_arrays(ref, cand, cfg)
        self.assertEqual(metrics.mae, 0.0)
        self.assertIsNotNone(metrics.ssim)
        assert metrics.ssim is not None
        self.assertAlmostEqual(metrics.ssim, 1.0, places=9)
        self.assertTrue(metrics.passed, metrics.failure_reasons)

    def test_changes_in_active_region_still_lower_ssim(self) -> None:
        rng = np.random.default_rng(2)
        ref = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
        cand = ref.copy()
        cand[:, :32] = 255 - cand[:, :32]
        cfg = ComparisonConfig(
            thresholds=ComparisonThresholds(min_ssim=0.99, max_changed_pixel_ratio=1.0),
            exclude_rois=(RectRegion(x=32, y=0, width=32, height=64, name="right"),),
        )
        metrics, *_ = compare_image_arrays(ref, cand, cfg)
        assert metrics.ssim is not None
        self.assertLess(metrics.ssim, 0.5)
        self.assertFalse(metrics.passed)

    def test_no_fully_active_window_fails_requested_min_ssim(self) -> None:
        ref = np.full((32, 32, 3), 100, dtype=np.uint8)
        cand = ref.copy()
        # Checkerboard exclusion: plenty of active pixels, but no clean 11x11 window.
        rois = tuple(
            RectRegion(x=x, y=0, width=1, height=32, name=f"c{x}")
            for x in range(0, 32, 8)
        )
        cfg = ComparisonConfig(
            thresholds=ComparisonThresholds(min_ssim=0.9), exclude_rois=rois
        )
        metrics, *_ = compare_image_arrays(ref, cand, cfg)
        self.assertIsNone(metrics.ssim)
        self.assertEqual(metrics.ssim_reason, "no_fully_active_11x11_window")
        self.assertFalse(metrics.passed)


class MemoryBudgetTests(unittest.TestCase):
    """Oversized comparisons are rejected before the large float64 allocations."""

    def test_budget_rejects_before_decoding_large_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = Image.new("RGB", (2048, 2048), (10, 20, 30))
            img.save(root / "a.png")
            img.save(root / "b.png")
            cfg = ComparisonConfig(max_comparison_bytes=64 * 1024**2)
            with (
                mock.patch(
                    "visual_regression.python.metrics.load_image_array"
                ) as loader,
                self.assertRaises(ImageComparisonError) as ctx,
            ):
                compare_image_files(root / "a.png", root / "b.png", cfg)
            self.assertEqual(ctx.exception.code, "memory_budget_exceeded")
            loader.assert_not_called()

    def test_budget_applies_to_array_api_and_ssim_toggle(self) -> None:
        arr = np.zeros((512, 512, 3), dtype=np.uint8)
        est_ssim = estimate_comparison_peak_bytes(512, 512, 3, True)
        est_plain = estimate_comparison_peak_bytes(512, 512, 3, False)
        self.assertGreater(est_ssim, est_plain)
        tight = ComparisonConfig(max_comparison_bytes=est_plain + 1)
        with self.assertRaises(ImageComparisonError):
            compare_image_arrays(arr, arr, tight)
        metrics, *_ = compare_image_arrays(
            arr,
            arr,
            ComparisonConfig(max_comparison_bytes=est_plain + 1, compute_ssim=False),
        )
        self.assertTrue(metrics.passed)

    def test_default_budget_covers_largest_capture_viewport(self) -> None:
        # vr_capture_rig.gd clamps viewports to 4096x4096; RGBA + SSIM must still fit.
        self.assertLessEqual(
            estimate_comparison_peak_bytes(4096, 4096, 4, True),
            ComparisonConfig().max_comparison_bytes,
        )

    def test_budget_value_is_validated(self) -> None:
        for bad in (0, -1, 1.5, True, "1"):
            with self.assertRaises(ImageComparisonError, msg=repr(bad)):
                ComparisonConfig.from_dict({"max_comparison_bytes": bad})


def _complete_capture_meta(renderer: str = "gl_compatibility") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "shot_a",
        "baseline_id": "shot_a",
        "scene_path": "res://scenes/material_lighting_showcase.tscn",
        "camera_name": "overview",
        "camera_config": {"projection": "perspective", "fov": 50.0},
        "resolution": {"width": 24, "height": 16},
        "graphics_profile": "medium",
        "graphics_profile_settings": {"profile": "medium", "msaa_3d": 1},
        "seed": 1337,
        "warmup_frames": 8,
        "capture_frame": 0,
        "variant": "baseline",
        "environment": {
            "engine_version": "4.7.2-stable (official)",
            "engine_build_hash": "ed1daf0bf",
            "os_name": "Linux",
            "rendering_method": renderer,
            "rendering_driver": "opengl3"
            if renderer == "gl_compatibility"
            else "vulkan",
            "video_adapter_name": "llvmpipe",
            "is_headless_or_dummy": False,
            "is_software_renderer": True,
        },
    }


def _write_capture(root: Path, meta: dict[str, Any], name: str = "cap") -> Path:
    cap = root / name
    cap.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (24, 16), (40, 80, 120)).save(cap / "shot_a.png")
    (cap / "shot_a.capture.json").write_text(json.dumps(meta), encoding="utf-8")
    (cap / "capture_summary.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "environment": meta.get("environment", {}),
                "shots": [
                    {
                        "id": "shot_a",
                        "baseline_id": "shot_a",
                        "image_file": "shot_a.png",
                        "meta_file": "shot_a.capture.json",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return cap


class FailClosedMetadataTests(unittest.TestCase):
    """Baseline creation and comparison must fail closed on incomplete provenance."""

    def test_baseline_create_rejects_incomplete_or_dummy_environment(self) -> None:
        mutations: list[tuple[str, Any]] = [
            ("environment", None),
            ("environment.rendering_method", None),
            ("environment.rendering_driver", "unknown"),
            ("environment.is_software_renderer", "false"),
            ("environment.is_headless_or_dummy", True),
            ("environment.rendering_driver", "opengl3:forward_plus"),
            ("seed", "1337"),
            ("capture_frame", None),
            ("camera_config", {}),
            ("graphics_profile", ""),
            ("resolution", {"width": 99, "height": 16}),
        ]
        for path, value in mutations:
            with self.subTest(field=path), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                meta = _complete_capture_meta()
                target: dict[str, Any] = meta
                parts = path.split(".")
                for part in parts[:-1]:
                    target = target[part]
                if value is None:
                    target.pop(parts[-1])
                elif path == "environment.rendering_driver" and ":" in str(value):
                    target["rendering_driver"] = "opengl3"
                    target["rendering_method"] = "forward_plus"
                else:
                    target[parts[-1]] = value
                cap = _write_capture(root, meta)
                rc = cli_main(
                    [
                        "baseline-create",
                        "--baseline-dir",
                        str(root / "base"),
                        "--capture-dir",
                        str(cap),
                    ]
                )
                self.assertEqual(rc, EXIT_ERROR)
                self.assertFalse(any((root / "base").glob("*")))

    def test_metadata_bool_strings_are_not_coerced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _write_capture(root, _complete_capture_meta())
            base = root / "base"
            self.assertEqual(
                cli_main(
                    [
                        "baseline-create",
                        "--baseline-dir",
                        str(base),
                        "--capture-dir",
                        str(cap),
                    ]
                ),
                EXIT_OK,
            )
            meta_path = base / "shot_a.meta.json"
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            raw["is_software_renderer"] = "false"
            meta_path.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(BaselineError) as ctx:
                load_baseline_metadata(base, "shot_a")
            self.assertEqual(ctx.exception.category, "corrupted_baseline")

    def test_candidate_metadata_missing_or_mismatching_fields_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _write_capture(root, _complete_capture_meta())
            base = root / "base"
            cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base),
                    "--capture-dir",
                    str(cap),
                ]
            )
            _, meta = load_baseline_metadata(base, "shot_a")
            self.assertEqual(
                verify_environment_compatibility(meta, _complete_capture_meta()), []
            )
            self.assertTrue(verify_environment_compatibility(meta, {}))
            for key, value in (
                ("seed", 7),
                ("capture_frame", 30),
                ("warmup_frames", 1),
                ("scene_path", "res://other.tscn"),
                ("camera_config", {"projection": "perspective", "fov": 20.0}),
                ("graphics_profile_settings", {"profile": "medium", "msaa_3d": 2}),
            ):
                cand = _complete_capture_meta()
                cand[key] = value
                with self.subTest(changed=key):
                    reasons = verify_environment_compatibility(meta, cand)
                    self.assertTrue(any(key in r for r in reasons), reasons)
                cand = _complete_capture_meta()
                cand.pop(key)
                with self.subTest(missing=key):
                    self.assertTrue(verify_environment_compatibility(meta, cand))
            cand = _complete_capture_meta()
            cand["environment"].pop("is_software_renderer")
            self.assertTrue(verify_environment_compatibility(meta, cand))
            cand = _complete_capture_meta()
            cand["variant"] = "shader_regression"
            self.assertEqual(verify_environment_compatibility(meta, cand), [])

    def test_compare_against_baseline_requires_candidate_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _write_capture(root, _complete_capture_meta())
            base = root / "base"
            cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base),
                    "--capture-dir",
                    str(cap),
                ]
            )
            common = [
                "compare",
                "--baseline-dir",
                str(base),
                "--baseline-id",
                "shot_a",
                "--candidate",
                str(cap / "shot_a.png"),
            ]
            rc = cli_main([*common, "--output", str(root / "r1")])
            self.assertEqual(rc, EXIT_ERROR)
            report = json.loads(
                (root / "r1" / "report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["entries"][0]["status"], "incompatible_environment")
            rc = cli_main(
                [
                    *common,
                    "--candidate-meta",
                    str(cap / "shot_a.capture.json"),
                    "--output",
                    str(root / "r2"),
                ]
            )
            self.assertEqual(rc, EXIT_OK)


def _baseline_from(root: Path) -> tuple[Path, Path]:
    cap = _write_capture(root, _complete_capture_meta())
    base = root / "base"
    rc = cli_main(
        ["baseline-create", "--baseline-dir", str(base), "--capture-dir", str(cap)]
    )
    assert rc == EXIT_OK
    return cap, base


def _rewrite_summary(cap: Path, shots: list[dict[str, Any]]) -> None:
    (cap / "capture_summary.json").write_text(
        json.dumps({"schema_version": 1, "shots": shots}), encoding="utf-8"
    )


class PathContainmentAndIntegrityTests(unittest.TestCase):
    """Summary paths, duplicate ids and baseline files must not escape or collide."""

    def test_suite_rejects_paths_outside_capture_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap, base = _baseline_from(root)
            outside = root / "outside.png"
            Image.new("RGB", (24, 16), (40, 80, 120)).save(outside)
            (cap / "link.png").symlink_to(outside)
            for index, image_file in enumerate(
                ("../outside.png", str(outside), "link.png", "sub/../shot_a.png", "")
            ):
                with self.subTest(image_file=image_file):
                    _rewrite_summary(
                        cap,
                        [
                            {
                                "id": "shot_a",
                                "image_file": image_file,
                                "meta_file": "shot_a.capture.json",
                            }
                        ],
                    )
                    out = root / f"rep{index}"
                    rc = cli_main(
                        [
                            "suite",
                            "--baseline-dir",
                            str(base),
                            "--capture-dir",
                            str(cap),
                            "--output",
                            str(out),
                        ]
                    )
                    self.assertEqual(rc, EXIT_ERROR)
                    report = json.loads(
                        (out / "report.json").read_text(encoding="utf-8")
                    )
                    self.assertEqual(report["entries"][0]["status"], "execution_error")

    def test_suite_rejects_duplicate_shot_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap, base = _baseline_from(root)
            shot = {
                "id": "shot_a",
                "image_file": "shot_a.png",
                "meta_file": "shot_a.capture.json",
            }
            _rewrite_summary(cap, [shot, dict(shot)])
            rc = cli_main(
                [
                    "suite",
                    "--baseline-dir",
                    str(base),
                    "--capture-dir",
                    str(cap),
                    "--output",
                    str(root / "rep"),
                ]
            )
            self.assertEqual(rc, EXIT_ERROR)

    def test_baseline_create_duplicates_write_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _write_capture(root, _complete_capture_meta())
            shot = {
                "id": "shot_a",
                "image_file": "shot_a.png",
                "meta_file": "shot_a.capture.json",
            }
            _rewrite_summary(cap, [shot, dict(shot)])
            base = root / "base"
            rc = cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base),
                    "--capture-dir",
                    str(cap),
                ]
            )
            self.assertEqual(rc, EXIT_ERROR)
            self.assertFalse(base.exists() and any(base.iterdir()))

    def test_baseline_create_rejects_summary_path_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _write_capture(root, _complete_capture_meta())
            Image.new("RGB", (24, 16)).save(root / "outside.png")
            _rewrite_summary(
                cap,
                [
                    {
                        "id": "shot_a",
                        "image_file": "../outside.png",
                        "meta_file": "shot_a.capture.json",
                    }
                ],
            )
            rc = cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(root / "base"),
                    "--capture-dir",
                    str(cap),
                ]
            )
            self.assertEqual(rc, EXIT_ERROR)

    def test_symlinked_baseline_targets_are_never_written_or_trusted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _write_capture(root, _complete_capture_meta())
            base = root / "base"
            base.mkdir()
            victim = root / "victim.png"
            victim.write_bytes(b"keep")
            (base / "shot_a.png").symlink_to(victim)
            rc = cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base),
                    "--capture-dir",
                    str(cap),
                    "--update-existing",
                ]
            )
            self.assertEqual(rc, EXIT_ERROR)
            self.assertEqual(victim.read_bytes(), b"keep")
            with self.assertRaises(BaselineError):
                load_baseline_metadata(base, "shot_a")

    def test_metadata_declaring_another_id_is_corrupted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, base = _baseline_from(root)
            meta_path = base / "shot_a.meta.json"
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            raw["baseline_id"] = "other"
            meta_path.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(BaselineError):
                load_baseline_metadata(base, "shot_a")

    def test_baseline_files_are_written_without_temp_leftovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, base = _baseline_from(Path(tmp))
            self.assertEqual(
                sorted(p.name for p in base.iterdir()),
                ["shot_a.meta.json", "shot_a.png"],
            )

    def test_require_all_baselines_flags_uncaptured_baselines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap, base = _baseline_from(root)
            other_cap = root / "other"
            other_cap.mkdir()
            meta = _complete_capture_meta()
            meta["id"] = meta["baseline_id"] = "shot_b"
            Image.new("RGB", (24, 16), (40, 80, 120)).save(other_cap / "shot_b.png")
            (other_cap / "shot_b.capture.json").write_text(
                json.dumps(meta), encoding="utf-8"
            )
            _rewrite_summary(
                other_cap,
                [
                    {
                        "id": "shot_b",
                        "image_file": "shot_b.png",
                        "meta_file": "shot_b.capture.json",
                    }
                ],
            )
            self.assertEqual(
                cli_main(
                    [
                        "baseline-create",
                        "--baseline-dir",
                        str(base),
                        "--capture-dir",
                        str(other_cap),
                    ]
                ),
                EXIT_OK,
            )
            common = ["suite", "--baseline-dir", str(base), "--capture-dir", str(cap)]
            self.assertEqual(cli_main([*common, "--output", str(root / "r1")]), EXIT_OK)
            report = json.loads(
                (root / "r1" / "report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["metadata"]["baselines_not_captured"], ["shot_b"])
            rc = cli_main(
                [*common, "--require-all-baselines", "--output", str(root / "r2")]
            )
            self.assertEqual(rc, EXIT_ERROR)


class CaptureManifestValidationTests(unittest.TestCase):
    """Manifest problems the GDScript rig would hide are rejected before Godot runs."""

    @staticmethod
    def _shot(**overrides: Any) -> dict[str, Any]:
        shot: dict[str, Any] = {
            "id": "s1",
            "scene_path": "res://scenes/material_lighting_showcase.tscn",
            "graphics_profile": "medium",
        }
        shot.update(overrides)
        return shot

    def test_valid_manifests_pass(self) -> None:
        example = (
            Path(__file__).resolve().parents[2]
            / "visual_regression"
            / "examples"
            / "capture_suite_default.json"
        )
        ids = validate_capture_manifest(json.loads(example.read_text(encoding="utf-8")))
        self.assertGreaterEqual(len(ids), 2)
        self.assertEqual(
            validate_capture_manifest({"shots": [self._shot(seed=1337.0)]}), ["s1"]
        )

    def test_invalid_manifests_are_rejected(self) -> None:
        bad_manifests: list[Any] = [
            {},
            {"shots": []},
            {"shots": ["x"]},
            {"shots": [self._shot(), self._shot()]},
            {"shots": [self._shot(), self._shot(id="s2", baseline_id="s1")]},
            {"shots": [self._shot(id="../escape")]},
            {"shots": [self._shot(id="a/b")]},
            {"shots": [self._shot(graphics_profile="ultra")]},
            {"shots": [self._shot(width=8)]},
            {"shots": [self._shot(height=10000)]},
            {"shots": [self._shot(seed="1337")]},
            {"shots": [self._shot(capture_frame=True)]},
            {"shots": [self._shot(warmup_frames=0)]},
            {"shots": [self._shot(scene_path="/etc/passwd")]},
        ]
        for manifest in bad_manifests:
            with (
                self.subTest(manifest=manifest),
                self.assertRaises(CaptureExecutionError),
            ):
                validate_capture_manifest(manifest)


if __name__ == "__main__":
    unittest.main()
