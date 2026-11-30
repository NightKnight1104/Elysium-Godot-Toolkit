"""Negative regression tests for the independent review corrections of PR #7.

Each test pins one reproduced finding so that it cannot silently return.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from visual_regression.python.cli import EXIT_ERROR
from visual_regression.python.cli import main as cli_main
from visual_regression.python.metrics import (
    ComparisonConfig,
    ComparisonThresholds,
    ImageComparisonError,
    RectRegion,
    RegionTolerance,
    strict_json_loads,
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


if __name__ == "__main__":
    unittest.main()
