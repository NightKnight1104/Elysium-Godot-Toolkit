"""Deterministic mathematical, masking, alpha-channel, and diff-artifact unit tests."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from visual_regression.python.diff_visuals import generate_diff_artifacts
from visual_regression.python.metrics import (
    SSIM_C1,
    ComparisonConfig,
    ComparisonThresholds,
    ImageComparisonError,
    RectRegion,
    RegionTolerance,
    compare_image_arrays,
    compare_image_files,
)


class MetricsAndMasksTests(unittest.TestCase):
    """Verify exact metric formulas, edge cases, RGBA handling, ROIs, and PNG masks."""

    def test_identical_images_exact_zero_error(self) -> None:
        rng = np.random.default_rng(42)
        img = rng.integers(0, 256, size=(48, 64, 3), dtype=np.uint8)
        metrics, diff, active, changed = compare_image_arrays(img, img.copy())
        self.assertTrue(metrics.exact_match)
        self.assertEqual(metrics.max_channel_diff, 0)
        self.assertEqual(metrics.changed_pixels, 0)
        self.assertEqual(metrics.changed_pixel_ratio, 0.0)
        self.assertEqual(metrics.mae, 0.0)
        self.assertEqual(metrics.rmse, 0.0)
        self.assertIsNone(metrics.psnr_db)
        self.assertTrue(metrics.psnr_is_infinite)
        self.assertIsNotNone(metrics.ssim)
        assert metrics.ssim is not None
        self.assertAlmostEqual(metrics.ssim, 1.0, places=7)
        self.assertTrue(metrics.passed)
        self.assertEqual(int(diff.max()), 0)
        self.assertTrue(bool(np.all(active)))
        self.assertFalse(bool(np.any(changed)))

    def test_single_changed_pixel_analytical_reference_values(self) -> None:
        ref = np.full((32, 32, 3), 100, dtype=np.uint8)
        cand = ref.copy()
        cand[12, 19, 0] = 130  # delta = +30 on R channel at (x=19, y=12)

        total_samples = 32 * 32 * 3
        expected_mae = 30.0 / total_samples
        expected_mse = 900.0 / total_samples
        expected_rmse = math.sqrt(expected_mse)
        expected_psnr = 10.0 * math.log10((255.0 * 255.0) / expected_mse)

        metrics, _, _, _ = compare_image_arrays(ref, cand)
        self.assertFalse(metrics.exact_match)
        self.assertEqual(metrics.max_channel_diff, 30)
        self.assertEqual(metrics.changed_pixels, 1)
        self.assertAlmostEqual(metrics.changed_pixel_ratio, 1.0 / 1024.0, places=8)
        self.assertAlmostEqual(metrics.mae, expected_mae, places=7)
        self.assertAlmostEqual(metrics.rmse, expected_rmse, places=7)
        assert metrics.psnr_db is not None
        self.assertAlmostEqual(metrics.psnr_db, expected_psnr, places=5)
        self.assertEqual((metrics.peak_x, metrics.peak_y), (19, 12))
        self.assertFalse(metrics.passed)  # default max_changed_pixel_ratio == 0.0

    def test_completely_different_images_closed_form_bounds(self) -> None:
        black = np.zeros((32, 32, 3), dtype=np.uint8)
        white = np.full((32, 32, 3), 255, dtype=np.uint8)
        metrics, _, _, _ = compare_image_arrays(black, white)

        self.assertEqual(metrics.max_channel_diff, 255)
        self.assertEqual(metrics.changed_pixel_ratio, 1.0)
        self.assertAlmostEqual(metrics.mae, 255.0, places=6)
        self.assertAlmostEqual(metrics.mae_normalized, 1.0, places=6)
        self.assertAlmostEqual(metrics.rmse, 255.0, places=6)
        self.assertAlmostEqual(metrics.rmse_normalized, 1.0, places=6)
        assert metrics.psnr_db is not None
        self.assertAlmostEqual(metrics.psnr_db, 0.0, places=6)
        # Closed-form Wang et al. (2004) SSIM for constant 0 vs constant 255: C1 / (255^2 + C1)
        expected_ssim = SSIM_C1 / (255.0 * 255.0 + SSIM_C1)
        assert metrics.ssim is not None
        self.assertAlmostEqual(metrics.ssim, expected_ssim, places=7)

    def test_tolerance_boundaries_and_thresholds(self) -> None:
        ref = np.full((24, 24, 3), 80, dtype=np.uint8)
        cand = ref.copy()
        cand[:6, :6, :] = 85  # delta == 5 on 36 pixels

        pass_cfg = ComparisonConfig(
            thresholds=ComparisonThresholds(
                pixel_tolerance=5, max_changed_pixel_ratio=0.0
            )
        )
        m_pass, _, _, _ = compare_image_arrays(ref, cand, config=pass_cfg)
        self.assertTrue(m_pass.passed)
        self.assertEqual(m_pass.changed_pixels, 0)

        fail_exact_cfg = ComparisonConfig(
            thresholds=ComparisonThresholds(
                require_exact_match=True, pixel_tolerance=5, max_changed_pixel_ratio=1.0
            )
        )
        m_exact, _, _, _ = compare_image_arrays(ref, cand, config=fail_exact_cfg)
        self.assertFalse(m_exact.passed)

        fail_tol_cfg = ComparisonConfig(
            thresholds=ComparisonThresholds(
                pixel_tolerance=4, max_changed_pixel_ratio=0.05
            )
        )
        m_tol, _, _, _ = compare_image_arrays(ref, cand, config=fail_tol_cfg)
        self.assertEqual(m_tol.changed_pixels, 36)
        self.assertFalse(m_tol.passed)  # 36 / 576 = 0.0625 > 0.05

    def test_dimension_mismatch_never_scales_silently(self) -> None:
        a = np.zeros((32, 32, 3), dtype=np.uint8)
        b = np.zeros((32, 30, 3), dtype=np.uint8)
        with self.assertRaises(ImageComparisonError) as ctx:
            compare_image_arrays(a, b)
        self.assertEqual(ctx.exception.code, "dimension_mismatch")

    def test_alpha_channel_differences_detected_without_premultiplication_loss(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ref_rgba = np.full((24, 24, 4), (40, 120, 200, 255), dtype=np.uint8)
            cand_rgba = ref_rgba.copy()
            cand_rgba[:, :, 3] = 127  # RGB identical, alpha halved!

            ref_p = base / "ref.png"
            cand_p = base / "cand.png"
            Image.fromarray(ref_rgba, mode="RGBA").save(ref_p)
            Image.fromarray(cand_rgba, mode="RGBA").save(cand_p)

            metrics, _, _, _, _, _ = compare_image_files(ref_p, cand_p)
            self.assertTrue(metrics.has_alpha)
            self.assertEqual(metrics.channels, 4)
            self.assertEqual(metrics.color_space, "sRGBA_uint8")
            self.assertEqual(metrics.rgb_mae, 0.0)
            assert metrics.alpha_mae is not None
            self.assertAlmostEqual(metrics.alpha_mae, 128.0, places=5)
            self.assertFalse(metrics.exact_match)
            self.assertFalse(metrics.passed)

    def test_missing_and_corrupted_files_raise_typed_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            valid_p = base / "valid.png"
            Image.fromarray(np.zeros((16, 16, 3), dtype=np.uint8)).save(valid_p)

            with self.assertRaises(ImageComparisonError) as m_ctx:
                compare_image_files(base / "does_not_exist.png", valid_p)
            self.assertEqual(m_ctx.exception.code, "missing_file")

            corrupt_p = base / "corrupt.png"
            corrupt_p.write_bytes(b"NOT_A_VALID_PNG_STREAM_12345")
            with self.assertRaises(ImageComparisonError) as c_ctx:
                compare_image_files(valid_p, corrupt_p)
            self.assertEqual(c_ctx.exception.code, "corrupted_image")

    def test_rois_png_masks_regional_tolerances_and_full_mask_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ref = np.full((32, 32, 3), 50, dtype=np.uint8)
            cand = ref.copy()
            # Put a large change in top-left (0..8, 0..8) which we will exclude
            cand[0:8, 0:8, :] = 250
            # Put a small +3 delta in region (16..28, 16..28) which gets regional tolerance 4
            cand[16:28, 16:28, :] = 53

            cfg = ComparisonConfig(
                thresholds=ComparisonThresholds(
                    pixel_tolerance=1, max_changed_pixel_ratio=0.0
                ),
                exclude_rois=(
                    RectRegion(x=0, y=0, width=8, height=8, name="clock_overlay"),
                ),
                region_tolerances=(
                    RegionTolerance(
                        region=RectRegion(
                            x=16, y=16, width=12, height=12, name="shimmer_zone"
                        ),
                        pixel_tolerance=4,
                        max_changed_pixel_ratio=0.0,
                    ),
                ),
            )
            metrics, _, _, _ = compare_image_arrays(ref, cand, config=cfg)
            self.assertTrue(metrics.passed)
            self.assertEqual(metrics.excluded_pixels, 64)
            self.assertEqual(metrics.active_pixels, 1024 - 64)
            self.assertEqual(len(metrics.region_results), 1)
            self.assertTrue(metrics.region_results[0]["passed"])

            # PNG mask excluding everything MUST fail with empty_active_mask_region!
            all_black_mask = base / "empty_mask.png"
            Image.fromarray(np.zeros((32, 32), dtype=np.uint8), mode="L").save(
                all_black_mask
            )
            with self.assertRaises(ImageComparisonError) as mask_ctx:
                compare_image_arrays(
                    ref, cand, config=ComparisonConfig(mask_path=all_black_mask)
                )
            self.assertEqual(mask_ctx.exception.code, "empty_active_mask_region")

            # Mismatched PNG mask dimensions MUST fail!
            wrong_size_mask = base / "wrong_mask.png"
            Image.fromarray(np.full((16, 16), 255, dtype=np.uint8), mode="L").save(
                wrong_size_mask
            )
            with self.assertRaises(ImageComparisonError) as dim_ctx:
                compare_image_arrays(
                    ref, cand, config=ComparisonConfig(mask_path=wrong_size_mask)
                )
            self.assertEqual(dim_ctx.exception.code, "mask_dimension_mismatch")

    def test_small_image_ssim_reports_unavailable_honestly(self) -> None:
        tiny = np.zeros((8, 8, 3), dtype=np.uint8)
        metrics, _, _, _ = compare_image_arrays(tiny, tiny.copy())
        self.assertIsNone(metrics.ssim)
        self.assertEqual(metrics.ssim_reason, "image_smaller_than_11x11_window")

    def test_diff_visual_artifacts_preserve_unnormalized_scale_and_zoom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "diffs"
            ref = np.full((40, 50, 3), 20, dtype=np.uint8)
            cand = ref.copy()
            cand[20, 25] = (120, 20, 20)  # exact +100 delta on R channel

            metrics, diff_u8, active, changed = compare_image_arrays(ref, cand)
            paths = generate_diff_artifacts(
                out, ref, cand, diff_u8, active, changed, metrics.peak_x, metrics.peak_y
            )
            self.assertTrue(paths.reference_png.is_file())
            self.assertTrue(paths.candidate_png.is_file())
            self.assertTrue(paths.pixel_diff_png.is_file())
            self.assertTrue(paths.heatmap_png.is_file())
            self.assertTrue(paths.highlight_overlay_png.is_file())
            self.assertTrue(paths.side_by_side_png.is_file())
            assert paths.hotspot_zoom_png is not None
            self.assertTrue(paths.hotspot_zoom_png.is_file())

            # Verify pixel_diff.png is unnormalized: peak pixel R is 100 (NOT stretched to 255!)
            with Image.open(paths.pixel_diff_png) as p_img:
                p_arr = np.asarray(p_img)
            self.assertEqual(tuple(int(v) for v in p_arr[20, 25]), (100, 0, 0))
            self.assertEqual(tuple(int(v) for v in p_arr[0, 0]), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
