"""Unit tests for baseline management, overwrite guards, report safety, and CLI exit codes."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from visual_regression.python.baseline import (
    BaselineError,
    create_or_update_baseline,
    load_baseline_metadata,
    verify_environment_compatibility,
)
from visual_regression.python.cli import (
    EXIT_ERROR,
    EXIT_OK,
    EXIT_REGRESSION,
)
from visual_regression.python.cli import (
    main as cli_main,
)
from visual_regression.python.metrics import ComparisonThresholds


def _make_sample_capture_dir(root: Path, renderer: str = "gl_compatibility") -> Path:
    cap_dir = root / f"cap_{renderer}"
    cap_dir.mkdir(parents=True, exist_ok=True)
    arr = np.full((32, 48, 3), (60, 90, 140), dtype=np.uint8)
    img_path = cap_dir / "shot_alpha.png"
    Image.fromarray(arr, mode="RGB").save(img_path)

    shot_meta = {
        "schema_version": 1,
        "id": "shot_alpha",
        "baseline_id": "shot_alpha",
        "scene_path": "res://scenes/material_lighting_showcase.tscn",
        "camera_name": "overview",
        "camera_config": {"projection": "perspective", "fov": 50.0},
        "resolution": {"width": 48, "height": 32},
        "graphics_profile": "medium",
        "seed": 1337,
        "warmup_frames": 8,
        "capture_frame": 0,
        "environment": {
            "engine_version": "4.6.3-stable (official)",
            "engine_build_hash": "7d41c59c4",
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
    (cap_dir / "shot_alpha.capture.json").write_text(
        json.dumps(shot_meta), encoding="utf-8"
    )
    (cap_dir / "capture_summary.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "environment": shot_meta["environment"],
                "shots": [
                    {
                        "id": "shot_alpha",
                        "baseline_id": "shot_alpha",
                        "image_file": "shot_alpha.png",
                        "meta_file": "shot_alpha.capture.json",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return cap_dir


class BaselineAndReportSafetyTests(unittest.TestCase):
    """Test baseline lifecycle, corruption detection, renderer mismatch, XSS/path safety, and CLI."""

    def test_baseline_metadata_overwrite_protection_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap_dir = _make_sample_capture_dir(root)
            base_dir = root / "baselines"

            # 1. Explicit baseline creation succeeds (exit 0)
            rc = cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(cap_dir),
                    "--commit-sha",
                    "87a9c2e29c9fa30372de15a4d5f4532e4a15bf68",
                ]
            )
            self.assertEqual(rc, EXIT_OK)
            png_p, meta = load_baseline_metadata(base_dir, "shot_alpha")
            self.assertTrue(png_p.is_file())
            self.assertEqual(meta.rendering_method, "gl_compatibility")
            self.assertEqual(
                meta.project_commit_sha, "87a9c2e29c9fa30372de15a4d5f4532e4a15bf68"
            )
            self.assertEqual(len(meta.image_sha256), 64)

            # 2. Accidental overwrite without --update-existing is strictly blocked (exit 2)
            rc_dup = cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(cap_dir),
                ]
            )
            self.assertEqual(rc_dup, EXIT_ERROR)
            with self.assertRaises(BaselineError) as ctx:
                create_or_update_baseline(
                    base_dir,
                    "shot_alpha",
                    cap_dir / "shot_alpha.png",
                    json.loads(
                        (cap_dir / "shot_alpha.capture.json").read_text(
                            encoding="utf-8"
                        )
                    ),
                    allow_update=False,
                )
            self.assertEqual(ctx.exception.category, "overwrite_prohibited")

            # 3. Explicit --update-existing succeeds (exit 0)
            rc_upd = cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(cap_dir),
                    "--update-existing",
                ]
            )
            self.assertEqual(rc_upd, EXIT_OK)
            self.assertEqual(
                cli_main(["baseline-validate", "--baseline-dir", str(base_dir)]),
                EXIT_OK,
            )

            # 4. Tampering with baseline PNG triggers SHA-256 corruption error (exit 2)
            tampered = np.zeros((32, 48, 3), dtype=np.uint8)
            Image.fromarray(tampered, mode="RGB").save(base_dir / "shot_alpha.png")
            self.assertEqual(
                cli_main(["baseline-validate", "--baseline-dir", str(base_dir)]),
                EXIT_ERROR,
            )

    def test_incompatible_renderer_metadata_blocked_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap_gl = _make_sample_capture_dir(root, renderer="gl_compatibility")
            cap_fp = _make_sample_capture_dir(root, renderer="forward_plus")
            base_dir = root / "baselines_gl"
            cli_main(
                [
                    "baseline-create",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(cap_gl),
                ]
            )
            _, base_meta = load_baseline_metadata(base_dir, "shot_alpha")
            fp_meta = json.loads(
                (cap_fp / "shot_alpha.capture.json").read_text(encoding="utf-8")
            )
            reasons = verify_environment_compatibility(base_meta, fp_meta)
            self.assertTrue(any("rendering_method mismatch" in r for r in reasons))

            out_report = root / "suite_mismatch_out"
            rc = cli_main(
                [
                    "suite",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(cap_fp),
                    "--output",
                    str(out_report),
                ]
            )
            self.assertEqual(rc, EXIT_ERROR)
            rep = json.loads((out_report / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep["summary_counts"]["incompatible_environment"], 1)

    def test_cli_exit_codes_and_html_xss_and_path_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref_p = root / "ref.png"
            cand_ok = root / "cand_ok.png"
            cand_reg = root / "cand_reg.png"

            base_arr = np.full((32, 32, 3), 100, dtype=np.uint8)
            reg_arr = np.full((32, 32, 3), 210, dtype=np.uint8)
            Image.fromarray(base_arr).save(ref_p)
            Image.fromarray(base_arr).save(cand_ok)
            Image.fromarray(reg_arr).save(cand_reg)

            # Exit 0 on pass
            out_ok = root / "report_ok"
            self.assertEqual(
                cli_main(
                    [
                        "compare",
                        "--reference",
                        str(ref_p),
                        "--candidate",
                        str(cand_ok),
                        "--output",
                        str(out_ok),
                    ]
                ),
                EXIT_OK,
            )

            # Refuses to overwrite non-empty output directory without --overwrite-output (Exit 2)
            self.assertEqual(
                cli_main(
                    [
                        "compare",
                        "--reference",
                        str(ref_p),
                        "--candidate",
                        str(cand_ok),
                        "--output",
                        str(out_ok),
                    ]
                ),
                EXIT_ERROR,
            )

            # Exit 1 on visual regression (and baseline/reference file remains untouched!)
            ref_bytes_before = ref_p.read_bytes()
            out_reg = root / "report_reg"
            self.assertEqual(
                cli_main(
                    [
                        "compare",
                        "--reference",
                        str(ref_p),
                        "--candidate",
                        str(cand_reg),
                        "--output",
                        str(out_reg),
                    ]
                ),
                EXIT_REGRESSION,
            )
            self.assertEqual(ref_p.read_bytes(), ref_bytes_before)

            # HTML escaping & host path leak check
            cap_dir = _make_sample_capture_dir(root)
            xss_cand_meta = {
                **json.loads(
                    (cap_dir / "shot_alpha.capture.json").read_text(encoding="utf-8")
                ),
                "graphics_profile": "<script>alert('xss')</script>",
            }
            (cap_dir / "shot_alpha.capture.json").write_text(
                json.dumps(xss_cand_meta), encoding="utf-8"
            )
            base_dir = root / "base_xss"
            create_or_update_baseline(
                base_dir,
                "shot_alpha",
                cap_dir / "shot_alpha.png",
                xss_cand_meta,
                thresholds=ComparisonThresholds(),
            )
            out_xss = root / "report_xss"
            rc_xss = cli_main(
                [
                    "suite",
                    "--baseline-dir",
                    str(base_dir),
                    "--capture-dir",
                    str(cap_dir),
                    "--title",
                    "Report <img src=x onerror=alert(1)>",
                    "--output",
                    str(out_xss),
                ]
            )
            self.assertEqual(rc_xss, EXIT_OK)
            html_text = (out_xss / "report.html").read_text(encoding="utf-8")
            json_text = (out_xss / "report.json").read_text(encoding="utf-8")
            self.assertNotIn("<script>alert", html_text)
            self.assertNotIn("<img src=x onerror", html_text)
            self.assertIn(
                "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;", html_text
            )
            self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html_text)
            # Host temp directory path must never appear in report.json or report.html
            self.assertNotIn(str(root), html_text)
            self.assertNotIn(str(root), json_text)

    def test_invalid_cli_arguments_return_exit_code_2(self) -> None:
        for bad_argv in (
            ["--unknown-option"],
            [
                "compare",
                "--candidate",
                "missing.png",
                "--output",
                "out",
                "--include-roi",
                "bad",
            ],
            ["baseline-validate", "--baseline-dir", "/nonexistent_dir_xyz_12345"],
        ):
            with self.subTest(argv=bad_argv):
                try:
                    rc = cli_main(bad_argv)
                except SystemExit as exc:
                    rc = int(exc.code) if exc.code is not None else 2
                self.assertEqual(rc, EXIT_ERROR)


if __name__ == "__main__":
    unittest.main()
