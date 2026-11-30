"""Live Godot 4.6.3 & 4.7.2 (gl_compatibility + forward_plus) visual regression integration tests.

Covers:
1. Separation of pure headless logic tests (`headless_logic`) from real viewport rendering
   (`rendered_viewport` under Xvfb + Mesa llvmpipe/Lavapipe).
2. Full 2x2 engine x renderer matrix (`godot-4.6.3` & `godot-4.7.2` x `gl_compatibility` &
   `forward_plus`), with >= 2 independent OS processes per configuration proving bit-exact
   / threshold-clean repeatability across multi-scene, multi-camera (perspective, closeup,
   orthographic, and RGBA transparent) captures.
3. Controlled visual perturbations:
   - Identical baseline scene -> accepted (`exit_code == 0`, `exact_match == True`).
   - Minor tolerable fill-light shift (`minor_subthreshold`) -> non-zero diff (`exact_match == False`),
     rejected under `--require-exact` (`exit_code == 1`), accepted under documented tolerance
     profile (`exit_code == 0`).
   - Clear regressions (`shader_regression`, `lighting_regression`, `transparency_regression`) ->
     reliably detected (`exit_code == 1`) with diff heatmaps and 4x hotspot zooms generated.
   - Cross-renderer comparison (`forward_plus` candidate vs `gl_compatibility` baseline) ->
     blocked as `incompatible_environment` (`exit_code == 2`).
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from visual_regression.python.cli import (
    EXIT_ERROR,
    EXIT_OK,
    EXIT_REGRESSION,
)
from visual_regression.python.cli import (
    main as cli_main,
)
from visual_regression.python.runner import run_godot_capture, run_godot_vr_tests


def _compact_suite_manifest(variant: str = "baseline") -> dict[str, Any]:
    """Multi-scene, multi-camera suite manifest sized for fast deterministic CI execution."""
    common_th = {
        "pixel_tolerance": 3,
        "max_changed_pixel_ratio": 0.01,
        "max_mae": 0.8,
        "max_rmse": 2.5,
        "min_psnr_db": 40.0,
        "min_ssim": 0.994,
    }
    return {
        "schema_version": 1,
        "shots": [
            {
                "id": "showcase_overview",
                "baseline_id": "showcase_overview",
                "scene_path": "res://scenes/material_lighting_showcase.tscn",
                "camera_name": "overview",
                "width": 320,
                "height": 180,
                "graphics_profile": "medium",
                "seed": 1337,
                "warmup_frames": 5,
                "capture_frame": 0,
                "variant": variant,
                "thresholds": common_th,
            },
            {
                "id": "showcase_ortho",
                "baseline_id": "showcase_ortho",
                "scene_path": "res://scenes/material_lighting_showcase.tscn",
                "camera_name": "ortho_top",
                "width": 320,
                "height": 180,
                "graphics_profile": "low",
                "seed": 1337,
                "warmup_frames": 5,
                "capture_frame": 0,
                "variant": variant,
                "thresholds": common_th,
            },
            {
                "id": "lab_layered_alpha",
                "baseline_id": "lab_layered_alpha",
                "scene_path": "res://scenes/shader_transparency_lab.tscn",
                "camera_name": "layered_alpha",
                "width": 320,
                "height": 180,
                "graphics_profile": "medium",
                "seed": 2026,
                "warmup_frames": 5,
                "capture_frame": 0,
                "variant": variant,
                "transparent_bg": True,
                "thresholds": common_th,
            },
        ],
    }


@unittest.skipUnless(
    shutil.which("godot-4.6.3")
    and shutil.which("godot-4.7.2")
    and shutil.which("xvfb-run"),
    "Requires godot-4.6.3, godot-4.7.2, and xvfb-run for live visual rendering matrix",
)
class GodotVisualRegressionIntegrationTests(unittest.TestCase):
    """End-to-end visual regression tests across Godot 4.6.3 and 4.7.2 (Compatibility & Forward+)."""

    def test_headless_logic_vs_rendered_viewport_gdscript_suites(self) -> None:
        for engine in ("godot-4.6.3", "godot-4.7.2"):
            hl = run_godot_vr_tests(
                engine, mode="headless_logic", renderer="dummy", use_xvfb=False
            )
            self.assertEqual(
                hl["status"], "passed", f"{engine} headless_logic failed: {hl}"
            )
            self.assertEqual(hl["execution_kind"], "headless_logic")

            for renderer in ("gl_compatibility", "forward_plus"):
                rv = run_godot_vr_tests(
                    engine, mode="rendered_viewport", renderer=renderer, use_xvfb=True
                )
                self.assertEqual(
                    rv["status"],
                    "passed",
                    f"{engine} {renderer} rendered_viewport failed: {rv}",
                )
                self.assertEqual(rv["execution_kind"], "rendered_viewport")

    def test_dual_process_repeatability_across_2x2_engine_renderer_matrix(self) -> None:
        manifest = _compact_suite_manifest("baseline")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for engine in ("godot-4.6.3", "godot-4.7.2"):
                for renderer in ("gl_compatibility", "forward_plus"):
                    tag = f"{engine}_{renderer}"
                    with self.subTest(config=tag):
                        cap_proc_1 = root / f"{tag}_proc1"
                        cap_proc_2 = root / f"{tag}_proc2"
                        base_dir = root / f"{tag}_baselines"
                        rep_dir = root / f"{tag}_repeat_report"

                        # Independent Godot OS process #1
                        sum1 = run_godot_capture(
                            godot_bin=engine,
                            capture_manifest=manifest,
                            output_dir=cap_proc_1,
                            renderer=renderer,
                            use_xvfb=True,
                        )
                        self.assertEqual(
                            sum1["environment"]["rendering_method"], renderer
                        )
                        self.assertFalse(sum1["environment"]["is_headless_or_dummy"])

                        # Verify non-uniform rendered content on every shot (not blank framebuffer)
                        for shot in sum1["shots"]:
                            with Image.open(cap_proc_1 / shot["image_file"]) as img:
                                arr = np.asarray(img)
                            self.assertGreater(
                                float(arr.std()),
                                12.0,
                                f"{tag} {shot['id']} appears blank",
                            )

                        self.assertEqual(
                            cli_main(
                                [
                                    "baseline-create",
                                    "--baseline-dir",
                                    str(base_dir),
                                    "--capture-dir",
                                    str(cap_proc_1),
                                    "--commit-sha",
                                    "87a9c2e29c9fa30372de15a4d5f4532e4a15bf68",
                                ]
                            ),
                            EXIT_OK,
                        )

                        # Independent Godot OS process #2
                        run_godot_capture(
                            godot_bin=engine,
                            capture_manifest=manifest,
                            output_dir=cap_proc_2,
                            renderer=renderer,
                            use_xvfb=True,
                        )

                        rc = cli_main(
                            [
                                "suite",
                                "--baseline-dir",
                                str(base_dir),
                                "--capture-dir",
                                str(cap_proc_2),
                                "--require-exact",
                                "--output",
                                str(rep_dir),
                            ]
                        )
                        self.assertEqual(rc, EXIT_OK, f"Repeatability failed on {tag}")
                        rep = json.loads(
                            (rep_dir / "report.json").read_text(encoding="utf-8")
                        )
                        for entry in rep["entries"]:
                            self.assertTrue(entry["metrics"]["exact_match"])
                            self.assertEqual(entry["metrics"]["mae"], 0.0)

    def test_controlled_visual_perturbations_and_cross_renderer_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = "godot-4.7.2"
            base_cap = root / "base_gl"
            base_dir = root / "baselines_gl"

            run_godot_capture(
                godot_bin=engine,
                capture_manifest=_compact_suite_manifest("baseline"),
                output_dir=base_cap,
                renderer="gl_compatibility",
                use_xvfb=True,
            )
            self.assertEqual(
                cli_main(
                    [
                        "baseline-create",
                        "--baseline-dir",
                        str(base_dir),
                        "--capture-dir",
                        str(base_cap),
                    ]
                ),
                EXIT_OK,
            )

            # 1. Minor subthreshold perturbation: exact match fails (1), tolerance profile passes (0)
            minor_cap = root / "minor_gl"
            run_godot_capture(
                godot_bin=engine,
                capture_manifest={
                    "schema_version": 1,
                    "shots": [
                        _compact_suite_manifest("minor_subthreshold")["shots"][0]
                    ],
                },
                output_dir=minor_cap,
                renderer="gl_compatibility",
                use_xvfb=True,
            )
            rc_strict = cli_main(
                [
                    "suite",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(minor_cap),
                    "--require-exact",
                    "--output",
                    str(root / "rep_minor_strict"),
                ]
            )
            self.assertEqual(rc_strict, EXIT_REGRESSION)

            rc_tolerant = cli_main(
                [
                    "suite",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(minor_cap),
                    "--pixel-tolerance",
                    "8",
                    "--max-changed-ratio",
                    "0.05",
                    "--max-mae",
                    "2.5",
                    "--min-ssim",
                    "0.995",
                    "--output",
                    str(root / "rep_minor_tolerant"),
                ]
            )
            self.assertEqual(rc_tolerant, EXIT_OK)

            # 2. Clear regressions: shader, lighting, and transparency all caught with exit code 1
            for reg_variant in (
                "shader_regression",
                "lighting_regression",
                "transparency_regression",
            ):
                with self.subTest(regression_variant=reg_variant):
                    reg_cap = root / f"cap_{reg_variant}"
                    reg_rep = root / f"rep_{reg_variant}"
                    run_godot_capture(
                        godot_bin=engine,
                        capture_manifest={
                            "schema_version": 1,
                            "shots": [_compact_suite_manifest(reg_variant)["shots"][0]],
                        },
                        output_dir=reg_cap,
                        renderer="gl_compatibility",
                        use_xvfb=True,
                    )
                    rc_reg = cli_main(
                        [
                            "suite",
                            "--baseline-dir",
                            str(base_dir),
                            "--capture-dir",
                            str(reg_cap),
                            "--output",
                            str(reg_rep),
                        ]
                    )
                    self.assertEqual(rc_reg, EXIT_REGRESSION)
                    self.assertTrue((reg_rep / "report.html").is_file())
                    self.assertTrue(
                        (
                            reg_rep / "diffs" / "showcase_overview" / "heatmap.png"
                        ).is_file()
                    )
                    self.assertTrue(
                        (
                            reg_rep / "diffs" / "showcase_overview" / "hotspot_zoom.png"
                        ).is_file()
                    )

            # 3. Cross-renderer protection: forward_plus capture vs gl_compatibility baseline -> exit 2
            fp_cap = root / "cap_forward_plus"
            run_godot_capture(
                godot_bin=engine,
                capture_manifest={
                    "schema_version": 1,
                    "shots": [_compact_suite_manifest("baseline")["shots"][0]],
                },
                output_dir=fp_cap,
                renderer="forward_plus",
                use_xvfb=True,
            )
            rc_cross = cli_main(
                [
                    "suite",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(fp_cap),
                    "--output",
                    str(root / "rep_cross_renderer"),
                ]
            )
            self.assertEqual(rc_cross, EXIT_ERROR)
            cross_rep = json.loads(
                (root / "rep_cross_renderer" / "report.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(cross_rep["summary_counts"]["incompatible_environment"], 1)


if __name__ == "__main__":
    unittest.main()
