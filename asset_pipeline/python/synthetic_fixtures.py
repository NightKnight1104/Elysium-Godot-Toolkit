"""Deterministic synthetic GLB, texture, SVG, Godot resource, and provenance fixture builders.

Generates 100% original, compact, license-clean synthetic assets for demo projects, CI workflows,
unit tests, negative/corrupt security tests, and bounded scalability benchmarks.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from asset_pipeline.python.safety import (
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
)

GLB_MAGIC = 0x46546C67
GLB_JSON_CHUNK = 0x4E4F534A
GLB_BIN_CHUNK = 0x004E4942


def pack_glb(gltf_json: dict[str, Any], bin_payload: bytes) -> bytes:
    """Pack a glTF 2.0 JSON dict and binary buffer into a spec-compliant 4-byte-aligned `.glb`."""
    json_raw = json.dumps(gltf_json, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    json_pad = (4 - (len(json_raw) % 4)) % 4
    json_bytes = json_raw + (b" " * json_pad)

    bin_pad = (4 - (len(bin_payload) % 4)) % 4
    bin_bytes = bin_payload + (b"\x00" * bin_pad)

    total_len = (
        12 + 8 + len(json_bytes) + (8 + len(bin_bytes) if len(bin_bytes) > 0 else 0)
    )
    header = struct.pack("<III", GLB_MAGIC, 2, total_len)
    chunks = [struct.pack("<II", len(json_bytes), GLB_JSON_CHUNK), json_bytes]
    if len(bin_bytes) > 0:
        chunks.append(struct.pack("<II", len(bin_bytes), GLB_BIN_CHUNK))
        chunks.append(bin_bytes)
    return header + b"".join(chunks)


def build_box_glb(
    extents: tuple[float, float, float] = (1.0, 1.0, 1.0),
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
    material_count: int = 1,
) -> bytes:
    """Build a valid indexed 24-vertex, 12-triangle box GLB with POSITION, NORMAL, TANGENT, UV0."""
    hx, hy, hz = extents[0] * 0.5, extents[1] * 0.5, extents[2] * 0.5
    ox, oy, oz = offset

    # 6 faces x 4 vertices = 24 vertices, 6 x 2 = 12 non-degenerate triangles
    faces = [
        # +Z
        (
            [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)],
            (0.0, 0.0, 1.0),
            (1.0, 0.0, 0.0, 1.0),
        ),
        # -Z
        (
            [(hx, -hy, -hz), (-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz)],
            (0.0, 0.0, -1.0),
            (-1.0, 0.0, 0.0, 1.0),
        ),
        # +X
        (
            [(hx, -hy, hz), (hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz)],
            (1.0, 0.0, 0.0),
            (0.0, 0.0, -1.0, 1.0),
        ),
        # -X
        (
            [(-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz)],
            (-1.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 1.0),
        ),
        # +Y
        (
            [(-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz), (-hx, hy, -hz)],
            (0.0, 1.0, 0.0),
            (1.0, 0.0, 0.0, 1.0),
        ),
        # -Y
        (
            [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)],
            (0.0, -1.0, 0.0),
            (1.0, 0.0, 0.0, 1.0),
        ),
    ]

    positions: list[tuple[float, float, float]] = []
    normals: list[tuple[float, float, float]] = []
    tangents: list[tuple[float, float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    indices: list[int] = []

    for f_idx, (quad, nrm, tan) in enumerate(faces):
        base_v = f_idx * 4
        for vx, vy, vz in quad:
            positions.append((vx + ox, vy + oy, vz + oz))
            normals.append(nrm)
            tangents.append(tan)
        uvs.extend([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        indices.extend([base_v, base_v + 1, base_v + 2, base_v, base_v + 2, base_v + 3])

    pos_np = np.array(positions, dtype="<f4")
    nrm_np = np.array(normals, dtype="<f4")
    tan_np = np.array(tangents, dtype="<f4")
    uv_np = np.array(uvs, dtype="<f4")
    idx_np = np.array(indices, dtype="<u2")

    parts = [
        pos_np.tobytes(),
        nrm_np.tobytes(),
        tan_np.tobytes(),
        uv_np.tobytes(),
        idx_np.tobytes(),
    ]
    views: list[dict[str, Any]] = []
    cur_off = 0
    for b in parts:
        views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(b)})
        pad = (4 - (len(b) % 4)) % 4
        cur_off += len(b) + pad
    bin_blob = b"".join(b + (b"\x00" * ((4 - (len(b) % 4)) % 4)) for b in parts)

    mats = [
        {"name": f"Mat_{i}", "pbrMetallicRoughness": {"metallicFactor": 0.1}}
        for i in range(max(material_count, 1))
    ]
    gltf: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "ElysiumSyntheticFixtures"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "BoxMeshNode", "mesh": 0}],
        "materials": mats,
        "meshes": [
            {
                "name": "BoxMesh",
                "primitives": [
                    {
                        "attributes": {
                            "POSITION": 0,
                            "NORMAL": 1,
                            "TANGENT": 2,
                            "TEXCOORD_0": 3,
                        },
                        "indices": 4,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 24,
                "type": "VEC3",
                "min": [float(v) for v in np.min(pos_np, axis=0)],
                "max": [float(v) for v in np.max(pos_np, axis=0)],
            },
            {"bufferView": 1, "componentType": 5126, "count": 24, "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": 24, "type": "VEC4"},
            {"bufferView": 3, "componentType": 5126, "count": 24, "type": "VEC2"},
            {"bufferView": 4, "componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": len(bin_blob)}],
    }
    return pack_glb(gltf, bin_blob)


def build_uv_sphere_glb(
    rings: int = 16, segments: int = 24, radius: float = 0.5
) -> bytes:
    """Build a parametric UV sphere GLB with configurable triangle density (`2 * rings * segments` - poles)."""
    positions: list[tuple[float, float, float]] = []
    normals: list[tuple[float, float, float]] = []
    indices: list[int] = []

    for r in range(rings + 1):
        phi = math.pi * r / float(rings)
        y = math.cos(phi) * radius
        sin_p = math.sin(phi)
        for s in range(segments + 1):
            theta = 2.0 * math.pi * s / float(segments)
            x = sin_p * math.cos(theta) * radius
            z = sin_p * math.sin(theta) * radius
            positions.append((x, y, z))
            inv_l = 1.0 / max(radius, 1e-6)
            normals.append((x * inv_l, y * inv_l, z * inv_l))

    stride = segments + 1
    for r in range(rings):
        for s in range(segments):
            i0 = r * stride + s
            i1 = i0 + 1
            i2 = (r + 1) * stride + s
            i3 = i2 + 1
            if r != 0:
                indices.extend([i0, i2, i1])
            if r != rings - 1:
                indices.extend([i1, i2, i3])

    pos_np = np.array(positions, dtype="<f4")
    nrm_np = np.array(normals, dtype="<f4")
    idx_np = np.array(indices, dtype="<u4")

    parts = [pos_np.tobytes(), nrm_np.tobytes(), idx_np.tobytes()]
    views: list[dict[str, Any]] = []
    off = 0
    for b in parts:
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)})
        off += len(b) + ((4 - (len(b) % 4)) % 4)
    blob = b"".join(b + (b"\x00" * ((4 - (len(b) % 4)) % 4)) for b in parts)

    gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "SphereNode", "mesh": 0}],
        "materials": [{"name": "SphereMat"}],
        "meshes": [
            {
                "name": "SphereMesh",
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1},
                        "indices": 2,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": int(pos_np.shape[0]),
                "type": "VEC3",
                "min": [float(v) for v in np.min(pos_np, axis=0)],
                "max": [float(v) for v in np.max(pos_np, axis=0)],
            },
            {
                "bufferView": 1,
                "componentType": 5126,
                "count": int(nrm_np.shape[0]),
                "type": "VEC3",
            },
            {
                "bufferView": 2,
                "componentType": 5125,
                "count": int(idx_np.shape[0]),
                "type": "SCALAR",
            },
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    return pack_glb(gltf, blob)


def build_skinned_animated_glb() -> bytes:
    """Build a valid 2-bone skinned quad GLB with `skins`, `JOINTS_0`, `WEIGHTS_0`, and `animations`."""
    pos_np = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 2.0, 0.0], [0.0, 2.0, 0.0]],
        dtype="<f4",
    )
    nrm_np = np.array([[0.0, 0.0, 1.0]] * 4, dtype="<f4")
    jnt_np = np.array(
        [[0, 0, 0, 0], [0, 0, 0, 0], [0, 1, 0, 0], [0, 1, 0, 0]], dtype="<u1"
    )
    wgt_np = np.array(
        [
            [1.0, 0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0, 0.0],
            [0.5, 0.5, 0.0, 0.0],
            [0.5, 0.5, 0.0, 0.0],
        ],
        dtype="<f4",
    )
    idx_np = np.array([0, 1, 2, 0, 2, 3], dtype="<u2")
    ibm_np = np.stack([np.eye(4, dtype="<f4"), np.eye(4, dtype="<f4")], axis=0)
    anim_t = np.array([0.0, 0.5], dtype="<f4")
    anim_r = np.array(
        [[0.0, 0.0, 0.0, 1.0], [0.0, 0.0, 0.3826834, 0.9238795]], dtype="<f4"
    )

    parts = [
        pos_np.tobytes(),
        nrm_np.tobytes(),
        jnt_np.tobytes(),
        wgt_np.tobytes(),
        idx_np.tobytes(),
        ibm_np.tobytes(),
        anim_t.tobytes(),
        anim_r.tobytes(),
    ]
    views: list[dict[str, Any]] = []
    off = 0
    for b in parts:
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)})
        off += len(b) + ((4 - (len(b) % 4)) % 4)
    blob = b"".join(b + (b"\x00" * ((4 - (len(b) % 4)) % 4)) for b in parts)

    gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [
            {"name": "SkinnedMesh", "mesh": 0, "skin": 0},
            {"name": "RootBone", "children": [2]},
            {"name": "TipBone", "translation": [0.0, 1.0, 0.0]},
        ],
        "skins": [{"name": "ArmRig", "inverseBindMatrices": 5, "joints": [1, 2]}],
        "materials": [{"name": "RigMat"}],
        "meshes": [
            {
                "name": "ArmMesh",
                "primitives": [
                    {
                        "attributes": {
                            "POSITION": 0,
                            "NORMAL": 1,
                            "JOINTS_0": 2,
                            "WEIGHTS_0": 3,
                        },
                        "indices": 4,
                        "material": 0,
                    }
                ],
            }
        ],
        "animations": [
            {
                "name": "BendClip",
                "samplers": [{"input": 6, "interpolation": "LINEAR", "output": 7}],
                "channels": [{"sampler": 0, "target": {"node": 2, "path": "rotation"}}],
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 2.0, 0.0],
            },
            {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 2, "componentType": 5121, "count": 4, "type": "VEC4"},
            {"bufferView": 3, "componentType": 5126, "count": 4, "type": "VEC4"},
            {"bufferView": 4, "componentType": 5123, "count": 6, "type": "SCALAR"},
            {"bufferView": 5, "componentType": 5126, "count": 2, "type": "MAT4"},
            {
                "bufferView": 6,
                "componentType": 5126,
                "count": 2,
                "type": "SCALAR",
                "min": [0.0],
                "max": [0.5],
            },
            {"bufferView": 7, "componentType": 5126, "count": 2, "type": "VEC4"},
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    return pack_glb(gltf, blob)


def build_morph_target_glb() -> bytes:
    """Build a valid mesh GLB containing 2 morph targets (blend shapes)."""
    pos_np = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.5, 1.0, 0.0]], dtype="<f4")
    nrm_np = np.array([[0.0, 0.0, 1.0]] * 3, dtype="<f4")
    mt0_np = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.25, 0.0]], dtype="<f4")
    mt1_np = np.array([[-0.1, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.0, 0.2]], dtype="<f4")

    parts = [pos_np.tobytes(), nrm_np.tobytes(), mt0_np.tobytes(), mt1_np.tobytes()]
    views = []
    off = 0
    for b in parts:
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)})
        off += len(b) + ((4 - (len(b) % 4)) % 4)
    blob = b"".join(b + (b"\x00" * ((4 - (len(b) % 4)) % 4)) for b in parts)

    gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "VisorNode", "mesh": 0}],
        "materials": [{"name": "VisorMat"}],
        "meshes": [
            {
                "name": "VisorMorphMesh",
                "weights": [0.0, 0.0],
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1},
                        "targets": [{"POSITION": 2}, {"POSITION": 3}],
                        "material": 0,
                    }
                ],
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 1.0, 0.0],
            },
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
            {
                "bufferView": 2,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [0.0, 0.25, 0.0],
            },
            {
                "bufferView": 3,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [-0.1, 0.0, 0.0],
                "max": [0.1, 0.0, 0.2],
            },
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    return pack_glb(gltf, blob)


def _save_checker_image(
    path: Path,
    width: int,
    height: int,
    fmt: str,
    color_a: tuple[int, ...],
    color_b: tuple[int, ...],
) -> None:
    arr = np.zeros((height, width, len(color_a)), dtype=np.uint8)
    y_idx, x_idx = np.indices((height, width))
    mask = ((x_idx // 8) + (y_idx // 8)) % 2 == 0
    arr[mask] = color_a
    arr[~mask] = color_b
    mode = "RGBA" if len(color_a) == 4 else "RGB"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, mode=mode).save(path, format=fmt)


def populate_godot_demo_project(godot_project_root: Path) -> None:
    """Populate `asset_pipeline/godot/demo_assets/` and `provenance_db.json` deterministically."""
    demo = godot_project_root / "demo_assets"
    (demo / "models" / "lod").mkdir(parents=True, exist_ok=True)
    (demo / "textures").mkdir(parents=True, exist_ok=True)
    (demo / "ui").mkdir(parents=True, exist_ok=True)
    (demo / "materials").mkdir(parents=True, exist_ok=True)
    (demo / "scenes").mkdir(parents=True, exist_ok=True)
    quarantine = demo / "quarantined_invalid"
    quarantine.mkdir(parents=True, exist_ok=True)

    # 1. 3D Models: valid box, over-budget sphere (>5,000 tris for low_spec), 3-level LOD, rigged, morph
    atomic_write_bytes(
        demo / "models" / "crate_prop_valid.glb", build_box_glb((1.0, 1.0, 1.0))
    )
    atomic_write_bytes(
        demo / "models" / "statue_highpoly_overbudget.glb",
        build_uv_sphere_glb(rings=52, segments=56, radius=0.8),  # 5,712 triangles
    )
    atomic_write_bytes(
        demo / "models" / "lod" / "pillar_lod0.glb",
        build_uv_sphere_glb(rings=8, segments=12, radius=0.5),  # 168 tris
    )
    atomic_write_bytes(
        demo / "models" / "lod" / "pillar_lod1.glb",
        build_uv_sphere_glb(rings=6, segments=8, radius=0.5),  # 80 tris
    )
    atomic_write_bytes(
        demo / "models" / "lod" / "pillar_lod2.glb",
        build_box_glb((1.0, 1.0, 1.0)),  # 12 tris
    )
    atomic_write_bytes(
        demo / "models" / "rigged_arm_2bone.glb", build_skinned_animated_glb()
    )
    atomic_write_bytes(
        demo / "models" / "visor_morphtarget.glb", build_morph_target_glb()
    )

    # 2. Textures & `.import` sidecars (exact duplicate + normal map warning + NPOT WebP)
    albedo_p = demo / "textures" / "crate_albedo.png"
    _save_checker_image(
        albedo_p, 64, 64, "PNG", (180, 130, 80, 255), (120, 85, 50, 255)
    )
    atomic_write_bytes(
        demo / "textures" / "crate_albedo_copy.png", albedo_p.read_bytes()
    )

    normal_p = demo / "textures" / "crate_normal.png"
    _save_checker_image(normal_p, 64, 64, "PNG", (128, 128, 255), (124, 132, 255))
    atomic_write_text(
        demo / "textures" / "crate_normal.png.import",
        '[remap]\n\nimporter="texture"\ntype="CompressedTexture2D"\nuid="uid://cratenrm0001"\n'
        'path="res://.godot/imported/crate_normal.png-demo.ctex"\n\n'
        '[deps]\n\nsource_file="res://demo_assets/textures/crate_normal.png"\n'
        'dest_files=["res://.godot/imported/crate_normal.png-demo.ctex"]\n\n'
        "[params]\n\ncompress/mode=2\ncompress/normal_map=2\nmipmaps/generate=true\n",
    )

    _save_checker_image(
        demo / "textures" / "ui_banner_npot.webp",
        100,
        60,
        "WEBP",
        (40, 90, 160, 255),
        (25, 55, 110, 255),
    )

    # 3. Clean SVG vector icon
    atomic_write_text(
        demo / "ui" / "badge_icon.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">\n'
        '  <circle cx="32" cy="32" r="28" fill="#38bdf8" stroke="#0f172a" stroke-width="4"/>\n'
        "</svg>\n",
    )

    # 4. Godot `.tres` material & `.tscn` scene
    atomic_write_text(
        demo / "materials" / "crate_mat.tres",
        '[gd_resource type="StandardMaterial3D" format=3 uid="uid://cratemat0001"]\n\n'
        '[ext_resource type="Texture2D" path="res://demo_assets/textures/crate_albedo.png" id="1_tex"]\n\n'
        '[resource]\nalbedo_texture = ExtResource("1_tex")\nroughness = 0.75\n',
    )
    atomic_write_text(
        demo / "scenes" / "showcase_valid.tscn",
        '[gd_scene format=3 uid="uid://demoscene001"]\n\n'
        '[ext_resource type="Material" uid="uid://cratemat0001" path="res://demo_assets/materials/crate_mat.tres" id="1_mat"]\n'
        '[ext_resource type="PackedScene" path="res://demo_assets/models/crate_prop_valid.glb" id="2_glb"]\n\n'
        '[sub_resource type="BoxMesh" id="BoxMesh_1"]\nsize = Vector3(1, 1, 1)\n\n'
        '[node name="ShowcaseRoot" type="Node3D"]\n\n'
        '[node name="PreviewBox" type="MeshInstance3D" parent="."]\n'
        'mesh = SubResource("BoxMesh_1")\n'
        'surface_material_override/0 = ExtResource("1_mat")\n\n'
        '[node name="ImportedCrate" parent="." instance=ExtResource("2_glb")]\n',
    )

    # 5. Quarantined negative fixtures (isolated from Godot Editor import via `.gdignore`)
    atomic_write_text(quarantine / ".gdignore", "")
    atomic_write_bytes(
        quarantine / "corrupt_truncated.glb", b"glTF\x02\x00\x00\x00\xff\x00"
    )
    atomic_write_bytes(
        quarantine / "corrupt_image.png", b"\x89PNG\r\n\x1a\nBROKEN_CHUNK"
    )
    atomic_write_text(
        quarantine / "bad_sidecar.png.import", "[params]\ncompress/mode=99\n"
    )
    atomic_write_text(
        quarantine / "broken_missing_dep.tscn",
        "[gd_scene format=3]\n\n"
        '[ext_resource type="Texture2D" path="res://demo_assets/textures/DOES_NOT_EXIST.png" id="1_m"]\n'
        '[ext_resource type="Texture2D" path="res://demo_assets/Textures/Crate_Albedo.png" id="2_c"]\n\n'
        '[node name="Broken" type="Node3D"]\n',
    )
    atomic_write_bytes(
        quarantine / "bad_lod_lod0.glb", build_box_glb((1.0, 1.0, 1.0))
    )  # 12 tris
    atomic_write_bytes(
        quarantine / "bad_lod_lod1.glb",
        build_uv_sphere_glb(rings=6, segments=8, radius=0.5),
    )  # 80 tris (> lod0!)

    # 6. Provenance DB covering all non-quarantined trackable demo assets cleanly
    tracked_files = sorted(
        p
        for p in demo.rglob("*")
        if p.is_file()
        and "quarantined_invalid" not in p.parts
        and p.suffix.lower() not in (".import", ".gdignore")
    )
    prov_entries: list[dict[str, Any]] = []
    for fp in tracked_files:
        rel_p = fp.relative_to(godot_project_root).as_posix()
        sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        prov_entries.append(
            {
                "asset_name": fp.stem.replace("_", " ").title(),
                "relative_path": rel_p,
                "source_url": "https://github.com/NightKnight1104/Elysium-Godot-Toolkit",
                "author": "Elysium Godot Toolkit Contributors",
                "source_version": "0.1.0",
                "license_id": "CC0-1.0",
                "attribution_requirements": "CC0-1.0 synthetic test fixture; no attribution required.",
                "acquired_date": "2026-11-30",
                "original_sha256": sha,
                "current_sha256": sha,
                "modification_history": [
                    "Deterministically generated by synthetic_fixtures.py"
                ],
                "verification_status": "self_authored",
                "redistribution_confirmed": True,
                "notes": "Original synthetic public-domain fixture.",
            }
        )
    atomic_write_json(
        godot_project_root / "provenance_db.json",
        {"schema_version": "1.0.0", "assets": prov_entries},
    )
