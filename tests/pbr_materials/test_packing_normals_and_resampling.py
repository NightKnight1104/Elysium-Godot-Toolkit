"""Analytical unit tests for ORM channel packing, normal maps, color-space resampling, and VRAM."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from pbr_materials.python.conventions import PbrMapSlot
from pbr_materials.python.io_safety import PbrValidationError
from pbr_materials.python.processor import (
    convert_normal_map_handedness,
    convert_packed_preset,
    extract_channel_from_image,
    invert_glossiness_to_roughness,
    pack_channels_to_image,
    prepare_material_set,
    renormalize_normal_map,
    resample_pbr_map,
)
from pbr_materials.python.vram_estimator import estimate_texture_memory


class PackingNormalsAndResamplingTests(unittest.TestCase):
    """Verify exact ORM packing, roundtrips, normal vector math, sRGB resampling, and VRAM."""

    def test_orm_channel_order_defaults_and_roundtrip(self) -> None:
        ao = np.full((16, 16), 210, dtype=np.uint8)
        rough = np.full((16, 16), 95, dtype=np.uint8)
        metal = np.full((16, 16), 245, dtype=np.uint8)

        orm, _ = pack_channels_to_image(
            ao=ao, roughness=rough, metallic=metal, preset="orm"
        )
        # Godot ORM convention: R=AO, G=Roughness, B=Metallic
        self.assertTrue(np.all(orm[:, :, 0] == 210))
        self.assertTrue(np.all(orm[:, :, 1] == 95))
        self.assertTrue(np.all(orm[:, :, 2] == 245))

        # Roundtrip extraction by both channel letter and semantic role
        self.assertTrue(np.array_equal(extract_channel_from_image(orm, "r"), ao))
        self.assertTrue(
            np.array_equal(extract_channel_from_image(orm, "ao", preset="orm"), ao)
        )
        self.assertTrue(
            np.array_equal(
                extract_channel_from_image(orm, "roughness", preset="orm"), rough
            )
        )
        self.assertTrue(
            np.array_equal(
                extract_channel_from_image(orm, "metallic", preset="orm"), metal
            )
        )

        # Omitted optional AO & Metallic fill documented defaults (AO=255, Metallic=0)
        partial_orm, notes = pack_channels_to_image(roughness=rough, preset="orm")
        self.assertTrue(np.all(partial_orm[:, :, 0] == 255))
        self.assertTrue(np.all(partial_orm[:, :, 1] == 95))
        self.assertTrue(np.all(partial_orm[:, :, 2] == 0))
        self.assertTrue(any("ao" in n for n in notes))

        # RMA -> ORM preset permutation
        rma, _ = pack_channels_to_image(
            ao=ao, roughness=rough, metallic=metal, preset="rma"
        )
        self.assertTrue(np.all(rma[:, :, 0] == 95))
        self.assertTrue(np.all(rma[:, :, 1] == 245))
        self.assertTrue(np.all(rma[:, :, 2] == 210))
        converted_orm, _ = convert_packed_preset(rma, "rma", "orm")
        self.assertTrue(np.array_equal(converted_orm, orm))

    def test_glossiness_inversion(self) -> None:
        gloss = np.array([[0, 55], [200, 255]], dtype=np.uint8)
        rough = invert_glossiness_to_roughness(gloss)
        expected = np.array([[255, 200], [55, 0]], dtype=np.uint8)
        self.assertTrue(np.array_equal(rough, expected))

    def test_normal_map_handedness_conversion_and_renormalization(self) -> None:
        # Unknown convention MUST be rejected fail-closed
        sample = np.full((8, 8, 3), (140, 60, 220), dtype=np.uint8)
        with self.assertRaises(PbrValidationError) as ctx:
            convert_normal_map_handedness(sample, source_convention="unknown")
        self.assertEqual(ctx.exception.code, "unknown_normal_convention")

        # DirectX -> OpenGL flips green (255 - 60 = 195) while preserving R and B
        gl_norm, _ = convert_normal_map_handedness(
            sample,
            source_convention="directx",
            target_convention="opengl",
            renormalize=False,
        )
        self.assertTrue(np.all(gl_norm[:, :, 0] == 140))
        self.assertTrue(np.all(gl_norm[:, :, 1] == 195))
        self.assertTrue(np.all(gl_norm[:, :, 2] == 220))

        # Renormalize short/unnormalized vectors & degenerate (128,128,128) zero vector
        unnorm = np.full((8, 8, 3), (180, 180, 180), dtype=np.uint8)
        unnorm[0, 0] = (128, 128, 128)  # near-zero vector -> ~1/sqrt(3) or fallback
        renorm = renormalize_normal_map(unnorm)
        vecs = renorm.astype(np.float32) * (2.0 / 255.0) - 1.0
        lengths = np.sqrt(np.sum(vecs * vecs, axis=2))
        self.assertTrue(np.all(np.abs(lengths - 1.0) < 0.02))

    def test_color_space_dependent_resampling_srgb_vs_linear_vs_normal(self) -> None:
        # Build 32x32 1px checkerboard alternating 0 and 255 -> downsample 2x to 16x16
        yy, xx = np.indices((32, 32))
        checker_u8 = np.where(((xx + yy) % 2) == 0, 255, 0).astype(np.uint8)
        rgb_checker = np.stack([checker_u8, checker_u8, checker_u8], axis=2)

        # 1. sRGB Albedo: linear mean of 0.0 and 1.0 is 0.5 -> sRGB ~188 (NOT 128!)
        alb_down, _ = resample_pbr_map(
            rgb_checker, PbrMapSlot.ALBEDO, target_max_dim=16
        )
        self.assertEqual(alb_down.shape, (16, 16, 3))
        self.assertTrue(np.all((alb_down >= 187) & (alb_down <= 189)))

        # 2. Linear Roughness: linear mean of 0 and 255 is ~128!
        rough_down, _ = resample_pbr_map(
            checker_u8, PbrMapSlot.ROUGHNESS, target_max_dim=16
        )
        self.assertEqual(rough_down.shape, (16, 16))
        self.assertTrue(np.all((rough_down >= 127) & (rough_down <= 128)))

        # 3. Tangent Normal Map: alternating (+0.6, 0, +0.8) and (-0.6, 0, +0.8)
        # Naive averaging gives (0, 0, +0.8) -> B=230 (unnormalized!).
        # Proper vector renormalization restores unit vector (0, 0, +1.0) -> (128, 128, 255)!
        pos_x = (round((0.6 * 0.5 + 0.5) * 255), 128, round((0.8 * 0.5 + 0.5) * 255))
        neg_x = (round((-0.6 * 0.5 + 0.5) * 255), 128, round((0.8 * 0.5 + 0.5) * 255))
        norm_checker = np.where(
            (((xx + yy) % 2) == 0)[:, :, None],
            np.array([[pos_x]], dtype=np.uint8),
            np.array([[neg_x]], dtype=np.uint8),
        )
        norm_down, _ = resample_pbr_map(
            norm_checker, PbrMapSlot.NORMAL, target_max_dim=16
        )
        self.assertTrue(np.all(norm_down[:, :, 2] >= 254))
        self.assertTrue(
            np.all((norm_down[:, :, 0] >= 127) & (norm_down[:, :, 0] <= 128))
        )

        # 4. Upscaling rejected unless allow_upscale=True
        with self.assertRaises(PbrValidationError) as up_ctx:
            resample_pbr_map(
                rgb_checker, PbrMapSlot.ALBEDO, target_max_dim=64, allow_upscale=False
            )
        self.assertEqual(up_ctx.exception.code, "upscale_prohibited")
        alb_up, _ = resample_pbr_map(
            rgb_checker, PbrMapSlot.ALBEDO, target_max_dim=64, allow_upscale=True
        )
        self.assertEqual(alb_up.shape, (64, 64, 3))

    def test_vram_and_mipmap_estimates_marked_explicitly(self) -> None:
        est = estimate_texture_memory(
            width=512,
            height=512,
            channels=4,
            slot=PbrMapSlot.ALBEDO,
            has_alpha=True,
            include_mipmaps=True,
            file_bytes=98_304,
        )
        self.assertTrue(est["is_estimate"])
        self.assertEqual(est["uncompressed_base_bytes"], 512 * 512 * 4)
        self.assertGreater(est["mipmap_overhead_bytes"], 340_000)
        # 512x512 BC7 base is (128*128)*16 = 262,144 B (1/4 of RGBA8)
        self.assertLess(
            est["estimated_desktop_vram_bytes"], est["uncompressed_with_mipmaps_bytes"]
        )

    def test_orm_bakes_scalar_metallic_roughness_when_maps_are_missing(self) -> None:
        # ORMMaterial3D ignores scalar metallic/roughness, so they must land in the texture.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            Image.fromarray(np.full((8, 8), 180, dtype=np.uint8)).save(src / "m_ao.png")
            Image.fromarray(np.full((8, 8), 40, dtype=np.uint8)).save(
                src / "m_rough.png"
            )

            baked = prepare_material_set(
                "m",
                {PbrMapSlot.AO: src / "m_ao.png"},
                root / "baked",
                scalar_parameters={"metallic": 1.0, "roughness": 0.2},
            )
            orm = np.asarray(Image.open(root / "baked" / baked["textures"]["orm"]))
            self.assertEqual(baked["material_type"], "ORMMaterial3D")
            self.assertEqual(orm[0, 0].tolist(), [180, 51, 255])

            mapped = prepare_material_set(
                "m",
                {
                    PbrMapSlot.AO: src / "m_ao.png",
                    PbrMapSlot.ROUGHNESS: src / "m_rough.png",
                },
                root / "mapped",
                scalar_parameters={"roughness": 0.9},
            )
            orm = np.asarray(Image.open(root / "mapped" / mapped["textures"]["orm"]))
            self.assertEqual(orm[0, 0].tolist(), [180, 40, 0])
            self.assertTrue(
                any(
                    "'roughness'=0.9 not applied" in t
                    for t in mapped["transformations"]
                )
            )


if __name__ == "__main__":
    unittest.main()
