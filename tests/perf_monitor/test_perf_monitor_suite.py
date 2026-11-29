"""Unit and multi-version Godot integration tests for Elysium Performance Monitor."""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.run_perf_monitor_tests import (
    bounded_int,
    parse_demo_log,
    parse_test_log,
)
from tools.run_perf_monitor_tests import (
    main as run_perf_suite_main,
)

try:
    import numpy as np
    from PIL import Image

    HAS_IMAGING = True
except ImportError:  # pragma: no cover
    HAS_IMAGING = False


def _linear_percentile(values: list[float], p: float) -> float:
    """Reference R-7 linear interpolation percentile implementation."""
    ordered = sorted(values)
    n = len(ordered)
    rank = (p / 100.0) * (n - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    frac = rank - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


class RunnerLogAnalysisTests(unittest.TestCase):
    """Pure-Python unit tests for log and artifact classification."""

    def test_parse_test_log_success(self) -> None:
        log = "Running Elysium Performance Monitor tests\nTEST_SUMMARY passed=64 failed=0\n"
        res = parse_test_log(log, 0, False)
        self.assertEqual(res["status"], "passed")
        self.assertEqual(res["passed_assertions"], 64)
        self.assertEqual(res["failed_assertions"], 0)
        self.assertFalse(res["leak_warning"])
        self.assertFalse(res["engine_errors"])

    def test_parse_test_log_rejects_failed_assertions(self) -> None:
        log = "TEST_SUMMARY passed=63 failed=1\n"
        self.assertEqual(parse_test_log(log, 0, False)["status"], "failed")

    def test_parse_test_log_rejects_leak_warnings(self) -> None:
        for warning in (
            "WARNING: ObjectDB instances leaked at exit\n",
            "WARNING: 2 ObjectDB instances were leaked at exit (run with --verbose).\n",
        ):
            with self.subTest(warning=warning):
                log = "TEST_SUMMARY passed=64 failed=0\n" + warning
                res = parse_test_log(log, 0, False)
                self.assertTrue(res["leak_warning"])
                self.assertEqual(res["status"], "failed")

    def test_parse_test_log_rejects_script_errors_and_timeouts(self) -> None:
        log = "SCRIPT ERROR: bad call\nTEST_SUMMARY passed=64 failed=0\n"
        self.assertEqual(parse_test_log(log, 0, False)["status"], "failed")
        self.assertEqual(
            parse_test_log("TEST_SUMMARY passed=64 failed=0\n", 0, True)["status"],
            "failed",
        )

    def test_parse_demo_log_validates_exports_and_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            json_path = base / "snap.json"
            csv_path = base / "snap.csv"
            png_path = base / "snap.png"

            json_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "cpu_frame_metrics": {
                            "has_samples": True,
                            "average_frame_time_ms": 16.67,
                        },
                    }
                ),
                encoding="utf-8",
            )
            csv_path.write_text(
                "average_frame_time_ms,gpu_frame_time_ms\n16.666667,\n",
                encoding="utf-8",
            )
            png_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 200)

            demo_log = "DEMO_OK frames=15 samples=15 backend=gl_compatibility/X11 sw=true\n"
            res = parse_demo_log(demo_log, 0, json_path, csv_path, png_path, False)
            self.assertEqual(res["status"], "passed")
            self.assertTrue(res["software_renderer"])

            bad_png = base / "bad.png"
            bad_png.write_bytes(b"NOT_A_PNG" * 30)
            self.assertEqual(
                parse_demo_log(demo_log, 0, json_path, csv_path, bad_png, False)["status"],
                "failed",
            )

    def test_bounded_int_validation(self) -> None:
        parser = bounded_int(3, 10)
        self.assertEqual(parser("3"), 3)
        self.assertEqual(parser("10"), 10)
        with self.assertRaises(argparse.ArgumentTypeError):
            parser("2")
        with self.assertRaises(argparse.ArgumentTypeError):
            parser("11")


@unittest.skipUnless(
    shutil.which("godot-4.6.3") and shutil.which("godot-4.7.2"),
    "Official godot-4.6.3 and godot-4.7.2 binaries required for live engine integration tests",
)
class GodotMultiVersionIntegrationTests(unittest.TestCase):
    """End-to-end integration tests across Godot 4.6.3-stable and 4.7.2-stable."""

    def test_headless_and_xvfb_across_463_and_472(self) -> None:
        use_xvfb = shutil.which("xvfb-run") is not None
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "perf-results"
            argv = [
                "--godot",
                "godot-4.6.3",
                "--godot",
                "godot-4.7.2",
                "--frames",
                "15",
                "--output",
                str(out_dir),
            ]
            if use_xvfb:
                argv.append("--xvfb")

            exit_code = run_perf_suite_main(argv)
            self.assertEqual(exit_code, 0, "Multi-version perf_monitor runner returned non-zero")

            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(summary["engines"]), 2)

            for engine in summary["engines"]:
                label = engine["label"]
                self.assertEqual(engine["import"]["exit_code"], 0, f"{label} import failed")
                self.assertFalse(engine["import"]["engine_errors"], f"{label} import had errors")
                for run in engine["runs"]:
                    self.assertEqual(run["status"], "passed", f"{label} {run['mode']} failed")
                    self.assertFalse(run["leak_warning"], f"{label} {run['mode']} leaked ObjectDB")

                engine_dir = out_dir / label
                self._verify_snapshot_math(engine_dir / "headless-demo.json")
                self._verify_csv_honesty(engine_dir / "headless-demo.csv", expect_headless=True)

                if use_xvfb:
                    for renderer in ("gl_compatibility", "forward_plus"):
                        xvfb_json = engine_dir / f"xvfb-{renderer}-demo.json"
                        xvfb_csv = engine_dir / f"xvfb-{renderer}-demo.csv"
                        xvfb_png = engine_dir / f"xvfb-{renderer}-demo.png"
                        self._verify_snapshot_math(xvfb_json, expect_software=True)
                        self._verify_csv_honesty(xvfb_csv, expect_headless=False)
                        if HAS_IMAGING:
                            self._verify_rendered_screenshot(xvfb_png, label, renderer)

    def _verify_snapshot_math(self, json_path: Path, expect_software: bool = False) -> None:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        samples: list[float] = data["window_samples_ms"]
        self.assertGreaterEqual(len(samples), 10)
        cpu = data["cpu_frame_metrics"]

        expected_mean = sum(samples) / len(samples)
        self.assertAlmostEqual(cpu["average_frame_time_ms"], expected_mean, places=5)
        self.assertAlmostEqual(cpu["min_frame_time_ms"], min(samples), places=5)
        self.assertAlmostEqual(cpu["max_frame_time_ms"], max(samples), places=5)
        self.assertAlmostEqual(cpu["current_frame_time_ms"], samples[-1], places=5)
        self.assertAlmostEqual(
            cpu["p50_frame_time_ms"], _linear_percentile(samples, 50.0), places=5
        )
        self.assertAlmostEqual(
            cpu["p95_frame_time_ms"], _linear_percentile(samples, 95.0), places=5
        )
        self.assertAlmostEqual(
            cpu["p99_frame_time_ms"], _linear_percentile(samples, 99.0), places=5
        )
        if HAS_IMAGING:
            arr = np.asarray(samples, dtype=np.float64)
            self.assertAlmostEqual(
                cpu["p95_frame_time_ms"], float(np.percentile(arr, 95.0)), places=5
            )
            self.assertAlmostEqual(
                cpu["p99_frame_time_ms"], float(np.percentile(arr, 99.0)), places=5
            )

        # Hardware GPU timing must never be fabricated in headless or software rendering
        self.assertFalse(data["gpu_metrics"]["available"])
        self.assertIsNone(data["gpu_metrics"]["gpu_frame_time_ms"])
        if expect_software:
            self.assertTrue(data["environment"]["is_software_renderer"])
            self.assertEqual(data["gpu_metrics"]["reason"], "software_rasterizer_not_hardware_gpu")

    def _verify_csv_honesty(self, csv_path: Path, expect_headless: bool) -> None:
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["gpu_available"], "false")
        self.assertEqual(row["gpu_frame_time_ms"], "")
        if expect_headless:
            self.assertEqual(row["rendering_available"], "false")
            self.assertEqual(row["render_draw_calls_in_frame"], "")
        else:
            self.assertEqual(row["rendering_available"], "true")
            self.assertNotEqual(row["render_draw_calls_in_frame"], "")

    def _verify_rendered_screenshot(self, png_path: Path, engine_label: str, renderer: str) -> None:
        with Image.open(png_path) as img:
            rgb = img.convert("RGB")
            arr = np.asarray(rgb, dtype=np.uint8)
        self.assertEqual(arr.ndim, 3, f"{engine_label} {renderer}: expected RGB array")
        self.assertGreaterEqual(arr.shape[0], 200)
        self.assertGreaterEqual(arr.shape[1], 300)
        # Verify non-uniform image: animated colored bars + dark background + HUD text
        channel_std = float(arr.std())
        self.assertGreater(
            channel_std,
            10.0,
            f"{engine_label} {renderer}: screenshot appears blank (std={channel_std:.3f})",
        )

    def test_relative_output_path_resolves_cleanly(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            prev_cwd = Path.cwd()
            try:
                os.chdir(tmp)
                rel_out = Path("evidence/perf-rel-check")
                rc = run_perf_suite_main(
                    ["--godot", "godot-4.6.3", "--frames", "5", "--output", str(rel_out)]
                )
                self.assertEqual(rc, 0)
                self.assertTrue((rel_out / "summary.json").is_file())
                self.assertTrue((rel_out / "godot-4.6.3" / "headless-demo.json").is_file())
            finally:
                os.chdir(prev_cwd)


if __name__ == "__main__":
    unittest.main()
