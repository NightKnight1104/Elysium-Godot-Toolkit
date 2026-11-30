"""Unit tests for PBR filename discovery, ambiguity detection, security guards, and provenance."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from pbr_materials.python.cli import (
    EXIT_OK,
    EXIT_TECHNICAL_ERROR,
    EXIT_VALIDATION_FAILED,
)
from pbr_materials.python.cli import (
    main as pbr_cli_main,
)
from pbr_materials.python.conventions import (
    PbrMapSlot,
    classify_texture_filename,
    discover_textures_in_directory,
)
from pbr_materials.python.io_safety import (
    MemoryBudget,
    PbrSecurityError,
    PbrValidationError,
    compute_sha256,
    dumps_strict_json,
    inspect_image_header,
    prepare_safe_output_dir,
    require_finite_float,
    require_int,
    resolve_contained_path,
)
from pbr_materials.python.runner import run_godot_material_build


def _save_solid_png(
    path: Path, color: tuple[int, ...], size: tuple[int, int] = (32, 32)
) -> None:
    mode = "L" if len(color) == 1 else ("RGBA" if len(color) == 4 else "RGB")
    arr = np.full(
        (size[1], size[0]) if mode == "L" else (size[1], size[0], len(color)),
        color[0] if mode == "L" else color,
        dtype=np.uint8,
    )
    Image.fromarray(arr, mode=mode).save(path, format="PNG")


class DiscoveryAndSafetyTests(unittest.TestCase):
    """Verify texture naming conventions, fail-closed ambiguities, security, and budgets."""

    def test_filename_suffix_conventions(self) -> None:
        cases = [
            ("brick_wall_albedo.png", PbrMapSlot.ALBEDO, None),
            ("brick_wall_basecolor_2k.png", PbrMapSlot.ALBEDO, None),
            ("brick_wall_diff.jpg", PbrMapSlot.ALBEDO, None),
            ("metal_plate_nor_gl_1k.png", PbrMapSlot.NORMAL, "opengl"),
            ("metal_plate_nor_dx.png", PbrMapSlot.NORMAL, "directx"),
            ("metal_plate_normal.png", PbrMapSlot.NORMAL, "unknown"),
            ("metal_plate_rough.png", PbrMapSlot.ROUGHNESS, None),
            ("metal_plate_gloss.png", PbrMapSlot.GLOSSINESS, None),
            ("metal_plate_metal.png", PbrMapSlot.METALLIC, None),
            ("metal_plate_ao.png", PbrMapSlot.AO, None),
            ("metal_plate_disp.png", PbrMapSlot.HEIGHT, None),
            ("metal_plate_emission.png", PbrMapSlot.EMISSION, None),
            ("metal_plate_opacity.png", PbrMapSlot.OPACITY, None),
            ("metal_plate_orm.png", PbrMapSlot.ORM, None),
            ("metal_plate_arm.png", PbrMapSlot.ARM, None),
            ("metal_plate_rma.png", PbrMapSlot.RMA, None),
        ]
        for fname, expected_slot, expected_norm in cases:
            slot, norm_conv, _, _ = classify_texture_filename(fname)
            self.assertEqual(slot, expected_slot, fname)
            self.assertEqual(norm_conv, expected_norm, fname)

    def test_ambiguous_filenames_reported_fail_closed_and_resolvable_manually(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tex_dir = Path(tmp) / "rock"
            tex_dir.mkdir()
            _save_solid_png(tex_dir / "rock_albedo.png", (120, 110, 100))
            _save_solid_png(tex_dir / "rock_nor_gl.png", (128, 128, 255))
            _save_solid_png(tex_dir / "rock_nor_dx.png", (128, 128, 255))

            disc = discover_textures_in_directory(tex_dir)
            self.assertTrue(disc.has_ambiguities)
            self.assertIn(PbrMapSlot.NORMAL, disc.ambiguous)
            self.assertNotIn(PbrMapSlot.NORMAL, disc.assigned)

            # CLI analyze must fail validation (exit 1) when ambiguous
            rc_amb = pbr_cli_main(["analyze", "--input-dir", str(tex_dir)])
            self.assertEqual(rc_amb, EXIT_VALIDATION_FAILED)

            # Explicit --map override resolves ambiguity cleanly (exit 0)
            rc_resolved = pbr_cli_main(
                [
                    "analyze",
                    "--input-dir",
                    str(tex_dir),
                    "--map",
                    "normal=rock_nor_gl.png",
                ]
            )
            self.assertEqual(rc_resolved, EXIT_OK)

    def test_numeric_finiteness_bool_rejection_and_strict_json(self) -> None:
        with self.assertRaises(PbrValidationError):
            require_int(True, "width")
        with self.assertRaises(PbrValidationError):
            require_finite_float(False, "roughness")
        with self.assertRaises(PbrValidationError):
            require_finite_float(math.nan, "roughness")
        with self.assertRaises(PbrValidationError):
            require_finite_float(math.inf, "roughness")
        with self.assertRaises(PbrValidationError):
            dumps_strict_json({"bad": float("nan")})
        with self.assertRaises(PbrValidationError):
            dumps_strict_json({"bad": float("inf")})

    def test_path_traversal_symlink_and_overwrite_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            _save_solid_png(src / "mat_albedo.png", (150, 150, 150))
            outside = root / "outside_secret.png"
            _save_solid_png(outside, (200, 10, 10))

            # Path traversal rejected
            with self.assertRaises(PbrSecurityError):
                resolve_contained_path(src, "../outside_secret.png")
            with self.assertRaises(PbrSecurityError):
                resolve_contained_path(src, str(outside))

            # Symlink inside texture directory rejected
            sym_file = src / "mat_rough.png"
            os.symlink(outside, sym_file)
            with self.assertRaises(PbrSecurityError):
                resolve_contained_path(src, "mat_rough.png")
            sym_file.unlink()

            # Overlapping source and output directories rejected
            with self.assertRaises(PbrSecurityError):
                prepare_safe_output_dir(src, source_dirs=[src], overwrite=True)
            with self.assertRaises(PbrSecurityError):
                prepare_safe_output_dir(
                    src / "sub_out", source_dirs=[src], overwrite=True
                )

            # Non-empty output directory without overwrite rejected
            out_dir = root / "out"
            out_dir.mkdir()
            (out_dir / "existing.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(PbrSecurityError):
                prepare_safe_output_dir(out_dir, source_dirs=[src], overwrite=False)

    def test_memory_budget_and_corrupted_file_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_p = root / "tex_albedo.png"
            _save_solid_png(img_p, (100, 120, 140), size=(64, 64))

            # Pixel budget smaller than 64x64=4096 rejects BEFORE full decode
            tiny_budget = MemoryBudget(max_pixels_per_image=1024)
            with self.assertRaises(PbrValidationError) as b_ctx:
                inspect_image_header(img_p, budget=tiny_budget)
            self.assertEqual(b_ctx.exception.code, "image_exceeds_pixel_budget")

            corrupt_p = root / "corrupt_albedo.png"
            corrupt_p.write_bytes(b"NOT_AN_IMAGE_HEADER_XYZ")
            with self.assertRaises(PbrValidationError) as c_ctx:
                inspect_image_header(corrupt_p)
            self.assertEqual(c_ctx.exception.code, "corrupted_image")

    def test_missing_license_flagged_and_provenance_checksums_deterministic(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            _save_solid_png(src / "tile_albedo.png", (180, 160, 140))
            _save_solid_png(src / "tile_rough.png", (120,))
            manifest = src / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "material_name": "stone_tile",
                        "textures": {
                            "albedo": "tile_albedo.png",
                            "roughness": "tile_rough.png",
                        },
                        "provenance": {
                            "asset_name": "Stone Tile <script>alert(1)</script>"
                        },
                    }
                ),
                encoding="utf-8",
            )

            # Missing license fails when --require-license is set (exit 1)
            self.assertEqual(
                pbr_cli_main(
                    [
                        "validate-manifest",
                        "--manifest",
                        str(manifest),
                        "--require-license",
                    ]
                ),
                EXIT_VALIDATION_FAILED,
            )

            # Prepare succeeds into disjoint output directory and flags missing_or_unknown license
            out1 = root / "prep1"
            out2 = root / "prep2"
            self.assertEqual(
                pbr_cli_main(
                    ["prepare", "--manifest", str(manifest), "--output", str(out1)]
                ),
                EXIT_OK,
            )
            self.assertEqual(
                pbr_cli_main(
                    ["prepare", "--manifest", str(manifest), "--output", str(out2)]
                ),
                EXIT_OK,
            )

            prov1 = json.loads((out1 / "provenance.json").read_text(encoding="utf-8"))
            prov2 = json.loads((out2 / "provenance.json").read_text(encoding="utf-8"))
            self.assertEqual(prov1["license_status"], "missing_or_unknown")
            self.assertTrue(len(prov1["provenance_warnings"]) >= 1)
            # Generated PNG SHA-256 digests are 100% deterministic across runs
            self.assertEqual(prov1["generated_files"], prov2["generated_files"])
            self.assertEqual(
                compute_sha256(out1 / "textures" / "stone_tile_orm.png"),
                prov1["generated_files"][1]["sha256"],
            )

            # HTML report escapes XSS and strips host temp paths
            html_txt = (out1 / "pbr_report.html").read_text(encoding="utf-8")
            json_txt = (out1 / "pbr_report.json").read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", html_txt)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_txt)
            self.assertNotIn(str(root), html_txt)
            self.assertNotIn(str(root), json_txt)

            # Bad CLI option returns technical error exit code 2
            try:
                bad_rc = pbr_cli_main(["--nonexistent-flag"])
            except SystemExit as exc:
                bad_rc = int(exc.code) if exc.code is not None else 2
            self.assertEqual(bad_rc, EXIT_TECHNICAL_ERROR)

    def test_res_prefix_is_validated_before_it_reaches_the_tres(self) -> None:
        # The prefix is substituted verbatim into ext_resource paths of the .tres.
        for bad in ('res://a" id="9"]', "res://a/../b", "user://x", "res://a b"):
            with self.subTest(prefix=bad), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(PbrValidationError) as ctx:
                    run_godot_material_build(
                        sys.executable,
                        Path(tmp),
                        {"material_name": "m"},
                        Path(tmp) / "out",
                        res_prefix_override=bad,
                    )
                self.assertEqual(ctx.exception.code, "invalid_res_prefix")


if __name__ == "__main__":
    unittest.main()
