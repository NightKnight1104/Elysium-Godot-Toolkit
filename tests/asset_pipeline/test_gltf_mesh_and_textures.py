"""3D GLB/glTF geometry, skinning, morph-target, Draco honesty, and texture/VRAM tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from asset_pipeline.python.audit_engine import AuditConfig, run_project_audit
from asset_pipeline.python.gltf_inspector import inspect_gltf_or_glb
from asset_pipeline.python.safety import (
    AssetLimitError,
    AssetPipelineError,
    AuditLimits,
)
from asset_pipeline.python.scanner import ScanOptions
from asset_pipeline.python.synthetic_fixtures import (
    build_box_glb,
    build_morph_target_glb,
    build_skinned_animated_glb,
    pack_glb,
)
from asset_pipeline.python.texture_and_import import (
    inspect_texture_or_svg,
    parse_godot_import_file,
)


def test_exact_box_skinned_and_morph_target_glb_inspection(tmp_path: Path) -> None:
    box_p = tmp_path / "box.glb"
    box_p.write_bytes(build_box_glb((2.0, 4.0, 1.0)))
    rep = inspect_gltf_or_glb(box_p, scan_root=tmp_path)

    assert rep["measurement_precision"] == "exact"
    assert rep["vertex_count"] == 24
    assert rep["triangle_count"] == 12
    assert rep["surface_or_primitive_count"] == 1
    assert rep["active_material_slots"] == 1
    assert rep["has_normals"] is True
    assert rep["has_tangents"] is True
    assert rep["uv_channels"] == [0]
    assert rep["degenerate_triangles"] == 0
    assert rep["bounding_box"]["dimensions"] == [2.0, 4.0, 1.0]
    assert rep["bounding_box"]["elongation_ratio"] == 4.0

    rig_p = tmp_path / "rig.glb"
    rig_p.write_bytes(build_skinned_animated_glb())
    rig_rep = inspect_gltf_or_glb(rig_p, scan_root=tmp_path)
    assert rig_rep["has_skinning"] is True
    assert rig_rep["total_bone_count"] == 2
    assert rig_rep["animation_count"] == 1
    assert rig_rep["triangle_count"] == 2

    morph_p = tmp_path / "morph.glb"
    morph_p.write_bytes(build_morph_target_glb())
    morph_rep = inspect_gltf_or_glb(morph_p, scan_root=tmp_path)
    assert morph_rep["morph_target_count"] == 2
    assert morph_rep["morph_target_attributes"] == ["POSITION"]
    assert morph_rep["triangle_count"] == 1


def test_strip_fan_unindexed_degenerate_oob_nan_and_draco_unavailable(
    tmp_path: Path,
) -> None:
    # 1. Unindexed TRIANGLE_STRIP (4 verts -> 2 tris) + TRIANGLE_FAN (5 verts -> 3 tris)
    strip_pos = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], dtype="<f4")
    fan_pos = np.array(
        [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [-1, 0.5, 0]], dtype="<f4"
    )
    b0 = strip_pos.tobytes()
    b1 = fan_pos.tobytes()
    blob = b0 + b1
    gltf_modes: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0}, "mode": 5},
                    {"attributes": {"POSITION": 1}, "mode": 6},
                ]
            }
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5126, "count": 5, "type": "VEC3"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(b0)},
            {"buffer": 0, "byteOffset": len(b0), "byteLength": len(b1)},
        ],
        "buffers": [{"byteLength": len(blob)}],
    }
    modes_p = tmp_path / "modes.glb"
    modes_p.write_bytes(pack_glb(gltf_modes, blob))
    modes_rep = inspect_gltf_or_glb(modes_p, scan_root=tmp_path)
    assert modes_rep["measurement_precision"] == "exact"
    assert modes_rep["vertex_count"] == 9
    assert modes_rep["triangle_count"] == 5

    # 2. Degenerate collinear triangle + invalid material index + OOB index + NaN vertex
    bad_pos = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0], [float("nan"), 0.0, 0.0]],
        dtype="<f4",
    )
    oob_idx = np.array([0, 1, 99], dtype="<u2")
    deg_idx = np.array([0, 1, 2], dtype="<u2")
    raw_bad = (
        bad_pos.tobytes()
        + oob_idx.tobytes()
        + b"\x00\x00"
        + deg_idx.tobytes()
        + b"\x00\x00"
    )
    gltf_bad: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "materials": [],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0}, "indices": 1, "material": 5},
                    {"attributes": {"POSITION": 2}, "indices": 3},
                ]
            }
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
            {"bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 48},
            {"buffer": 0, "byteOffset": 48, "byteLength": 6},
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 56, "byteLength": 6},
        ],
        "buffers": [{"byteLength": len(raw_bad)}],
    }
    bad_p = tmp_path / "bad_geom.glb"
    bad_p.write_bytes(pack_glb(gltf_bad, raw_bad))
    bad_rep = inspect_gltf_or_glb(bad_p, scan_root=tmp_path)
    codes = {f["code"] for f in bad_rep["findings"]}
    assert "missing_material_reference" in codes
    assert "non_finite_geometry_values" in codes
    assert "out_of_bounds_mesh_indices" in codes
    assert "degenerate_triangles_detected" in codes

    # 3. Compressed Draco primitive MUST report measurement_precision="unavailable" (never fake 0!)
    draco_gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["KHR_draco_mesh_compression"],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0},
                        "extensions": {
                            "KHR_draco_mesh_compression": {
                                "bufferView": 0,
                                "attributes": {"POSITION": 0},
                            }
                        },
                    }
                ]
            }
        ],
    }
    draco_p = tmp_path / "draco.glb"
    draco_p.write_bytes(pack_glb(draco_gltf, b"DRAC"))
    draco_rep = inspect_gltf_or_glb(draco_p, scan_root=tmp_path)
    assert draco_rep["measurement_precision"] == "unavailable"
    assert draco_rep["triangle_count"] is None
    assert draco_rep["vertex_count"] is None
    assert any(
        "KHR_draco_mesh_compression" in r for r in draco_rep["unavailable_reasons"]
    )

    # 4. Truncated/corrupt GLB raises AssetPipelineError
    corrupt_p = tmp_path / "corrupt.glb"
    corrupt_p.write_bytes(b"glTF\x02\x00\x00\x00\xff\x00\x00\x00")
    with pytest.raises(AssetPipelineError):
        inspect_gltf_or_glb(corrupt_p, scan_root=tmp_path)


def test_texture_vram_import_checks_and_cross_format_pixel_duplicates(
    tmp_path: Path,
) -> None:
    proj = tmp_path / "tex_proj"
    proj.mkdir()

    arr = np.zeros((512, 512, 4), dtype=np.uint8)
    arr[:, :, 0] = 120
    arr[:, :, 1] = 128
    arr[:, :, 2] = 255
    arr[:, :, 3] = 255

    nrm_png = proj / "wall_normal.png"
    dup_webp = proj / "wall_albedo_lossless.webp"
    Image.fromarray(arr, mode="RGBA").save(nrm_png, format="PNG")
    Image.fromarray(arr, mode="RGBA").save(dup_webp, format="WEBP", lossless=True)

    imp_p = proj / "wall_normal.png.import"
    imp_p.write_text(
        '[remap]\nimporter="texture"\ntype="CompressedTexture2D"\nuid="uid://wallnrm1"\n'
        '[deps]\nsource_file="res://wall_normal.png"\ndest_files=[]\n'
        "[params]\ncompress/mode=3\ncompress/normal_map=2\nmipmaps/generate=false\n",
        encoding="utf-8",
    )
    imp_meta = parse_godot_import_file(imp_p)
    tex_rep = inspect_texture_or_svg(
        nrm_png,
        import_meta=imp_meta,
        compute_fingerprint=True,
        max_recommended_dimension=256,
    )

    mem = tex_rep["memory"]
    assert mem["disk_bytes"] == nrm_png.stat().st_size
    assert mem["decoded_ram_bytes"] == 512 * 512 * 4
    assert mem["measured_hardware_vram_bytes"] is None
    assert mem["estimated_gpu_vram"]["is_estimate"] is True
    assert mem["estimated_gpu_vram"]["selected_format"] == "UNCOMPRESSED"

    f_codes = {f["code"] for f in tex_rep["findings"]}
    assert "oversized_texture_resolution" in f_codes
    assert "mipmaps_disabled_on_large_texture" in f_codes
    assert "uncompressed_vram_import_mode" in f_codes
    assert "normal_map_import_disabled" in f_codes

    # Dimension ceiling check
    with pytest.raises(AssetLimitError):
        inspect_texture_or_svg(nrm_png, limits=AuditLimits(max_image_dimension=256))

    # Cross-format decoded pixel duplicate detection (.png vs lossless .webp)
    audit = run_project_audit(
        proj,
        AuditConfig(scan_options=ScanOptions(compute_pixel_fingerprints=True)),
    )
    assert audit["summary"]["decoded_pixel_duplicate_groups"] == 1
    assert any(
        f["code"] == "duplicate_decoded_texture_pixels" for f in audit["findings"]
    )
