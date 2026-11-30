"""Live Godot 4.6.3 & 4.7.2 (Compatibility & Forward+) `.tres` and rendered preview tests."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from pbr_materials.examples.generate_synthetic_examples import generate_examples
from pbr_materials.python.cli import EXIT_OK
from pbr_materials.python.cli import main as pbr_cli_main
from pbr_materials.python.runner import run_godot_pbr_tests


@unittest.skipUnless(
    shutil.which("godot-4.6.3")
    and shutil.which("godot-4.7.2")
    and shutil.which("xvfb-run"),
    "Requires godot-4.6.3, godot-4.7.2, and xvfb-run for 2x2 rendering integration tests",
)
class GodotPbrIntegrationTests(unittest.TestCase):
    """End-to-end verification across Godot 4.6.3 and 4.7.2 (headless_logic vs Xvfb rendered)."""

    def test_headless_logic_and_2x2_rendered_material_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steel_dir, glass_dir = generate_examples(root / "examples", size=128)

            # 1. Headless GDScript logic tests (no rendering backend) on both engines
            for engine in ("godot-4.6.3", "godot-4.7.2"):
                hl = run_godot_pbr_tests(
                    engine, mode="headless_logic", renderer="dummy", use_xvfb=False
                )
                self.assertEqual(
                    hl["status"], "passed", f"{engine} headless_logic failed: {hl}"
                )
                self.assertEqual(hl["execution_kind"], "headless_logic")

            # 2. Full 2x2 rendered pipeline: {godot-4.6.3, godot-4.7.2} x {gl_compatibility, forward_plus}
            configs = [
                (
                    "godot-4.6.3",
                    "gl_compatibility",
                    steel_dir / "manifest.json",
                    "brushed_steel",
                ),
                (
                    "godot-4.6.3",
                    "forward_plus",
                    glass_dir / "manifest.json",
                    "etched_copper_glass",
                ),
                (
                    "godot-4.7.2",
                    "gl_compatibility",
                    glass_dir / "manifest.json",
                    "etched_copper_glass",
                ),
                (
                    "godot-4.7.2",
                    "forward_plus",
                    steel_dir / "manifest.json",
                    "brushed_steel",
                ),
            ]
            for engine, renderer, manifest_path, mat_name in configs:
                tag = f"{engine}_{renderer}"
                with self.subTest(config=tag):
                    out_dir = root / f"out_{tag}"
                    rc = pbr_cli_main(
                        [
                            "prepare",
                            "--manifest",
                            str(manifest_path),
                            "--godot",
                            engine,
                            "--godot-res-prefix",
                            f"res://materials/{mat_name}",
                            "--render-preview",
                            "--renderer",
                            renderer,
                            "--xvfb",
                            "--output",
                            str(out_dir),
                        ]
                    )
                    self.assertEqual(
                        rc, EXIT_OK, f"CLI prepare+render failed for {tag}"
                    )

                    rep = json.loads(
                        (out_dir / "pbr_report.json").read_text(encoding="utf-8")
                    )
                    gb = rep["godot_build"]
                    self.assertEqual(gb["execution_kind"], "rendered_preview")
                    self.assertTrue(gb["tres_reload_verified"])
                    self.assertEqual(gb["environment"]["rendering_method"], renderer)
                    self.assertFalse(gb["environment"]["is_headless_or_dummy"])

                    tres_text = (out_dir / f"{mat_name}.tres").read_text(
                        encoding="utf-8"
                    )
                    self.assertIn(f"res://materials/{mat_name}/textures/", tres_text)

                    # Verify rendered preview PNGs are non-blank RGB images
                    self.assertEqual(len(gb["previews"]), 2)
                    for prev in gb["previews"]:
                        with Image.open(out_dir / prev["file"]) as img:
                            arr = np.asarray(img)
                        self.assertEqual(arr.shape, (270, 480, 3))
                        self.assertGreater(float(arr.std()), 10.0)


if __name__ == "__main__":
    unittest.main()
