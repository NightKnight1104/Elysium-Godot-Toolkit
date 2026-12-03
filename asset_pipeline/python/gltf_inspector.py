"""Structural and binary GLB / glTF 2.0 geometry, skinning, morph-target, and animation inspector."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from asset_pipeline.python.safety import (
    AssetLimitError,
    AssetPipelineError,
    AssetSecurityError,
    AuditLimits,
    reject_symlinks_in_chain,
    resolve_contained_path,
    to_portable_relpath,
)

GLB_MAGIC: int = 0x46546C67  # b"glTF"
GLB_JSON_CHUNK: int = 0x4E4F534A  # b"JSON"
GLB_BIN_CHUNK: int = 0x004E4942  # b"BIN\x00"

COMPONENT_DTYPE: dict[int, tuple[str, int]] = {
    5120: ("<i1", 1),  # BYTE
    5121: ("<u1", 1),  # UNSIGNED_BYTE
    5122: ("<i2", 2),  # SHORT
    5123: ("<u2", 2),  # UNSIGNED_SHORT
    5125: ("<u4", 4),  # UNSIGNED_INT
    5126: ("<f4", 4),  # FLOAT
}

TYPE_COMPONENTS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}

COMPRESSED_MESH_EXTENSIONS: frozenset[str] = frozenset(
    {"KHR_draco_mesh_compression", "EXT_meshopt_compression"}
)


def _parse_glb_container(
    path: Path, limits: AuditLimits
) -> tuple[dict[str, Any], bytes | None]:
    raw_size = path.stat().st_size
    if raw_size < 20:
        raise AssetPipelineError(
            "corrupted_glb", f"GLB '{path.name}' is truncated (< 20 bytes)."
        )
    if raw_size > limits.max_file_bytes:
        raise AssetLimitError(
            "file_size_exceeded", f"GLB '{path.name}' exceeds max_file_bytes."
        )

    data = path.read_bytes()
    magic, version, declared_len = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        raise AssetPipelineError(
            "corrupted_glb", f"Invalid GLB magic header in '{path.name}'."
        )
    if version != 2:
        raise AssetPipelineError(
            "unsupported_glb_version",
            f"Unsupported GLB version {version} in '{path.name}'.",
        )
    if declared_len != len(data):
        raise AssetPipelineError(
            "corrupted_glb",
            f"GLB header byte length ({declared_len}) does not match file size ({len(data)}).",
        )

    offset = 12
    json_obj: dict[str, Any] | None = None
    bin_chunk: bytes | None = None
    chunk_index = 0

    while offset < len(data):
        if offset + 8 > len(data):
            raise AssetPipelineError(
                "corrupted_glb", f"Truncated chunk header in '{path.name}'."
            )
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if offset + chunk_len > len(data):
            raise AssetPipelineError(
                "corrupted_glb",
                f"Chunk {chunk_index} length ({chunk_len}) exceeds GLB bounds in '{path.name}'.",
            )
        chunk_bytes = data[offset : offset + chunk_len]
        offset += chunk_len

        if chunk_type == GLB_JSON_CHUNK:
            if chunk_index != 0 or json_obj is not None:
                raise AssetPipelineError(
                    "corrupted_glb",
                    f"Invalid or duplicate JSON chunk in '{path.name}'.",
                )
            if chunk_len > limits.max_gltf_json_bytes:
                raise AssetLimitError(
                    "gltf_json_exceeded",
                    f"GLB JSON chunk exceeds {limits.max_gltf_json_bytes} B.",
                )
            try:
                parsed = json.loads(chunk_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise AssetPipelineError(
                    "corrupted_glb", f"Malformed GLB JSON chunk in '{path.name}': {exc}"
                ) from exc
            if not isinstance(parsed, dict):
                raise AssetPipelineError(
                    "corrupted_glb", "GLB JSON root must be an object."
                )
            json_obj = parsed
        elif chunk_type == GLB_BIN_CHUNK:
            if bin_chunk is not None:
                raise AssetPipelineError(
                    "corrupted_glb", f"Duplicate BIN chunk in '{path.name}'."
                )
            if chunk_len > limits.max_gltf_buffer_bytes:
                raise AssetLimitError(
                    "gltf_buffer_exceeded",
                    f"GLB BIN chunk exceeds {limits.max_gltf_buffer_bytes} B.",
                )
            bin_chunk = chunk_bytes
        chunk_index += 1

    if json_obj is None:
        raise AssetPipelineError(
            "corrupted_glb", f"Missing JSON chunk in '{path.name}'."
        )
    return json_obj, bin_chunk


def _load_gltf_buffers(
    gltf: dict[str, Any],
    glb_bin: bytes | None,
    asset_dir: Path,
    scan_root: Path,
    limits: AuditLimits,
    external_refs: list[str],
    findings: list[dict[str, Any]],
) -> list[bytes | None]:
    buffers_spec = gltf.get("buffers", [])
    if not isinstance(buffers_spec, list):
        raise AssetPipelineError("corrupted_gltf", "'buffers' field must be an array.")

    loaded: list[bytes | None] = []
    total_buf_bytes = 0
    for idx, buf_entry in enumerate(buffers_spec):
        if not isinstance(buf_entry, dict):
            raise AssetPipelineError(
                "corrupted_gltf", f"Buffer {idx} entry is not an object."
            )
        declared_byte_len = int(buf_entry.get("byteLength", -1))
        if declared_byte_len < 0 or declared_byte_len > limits.max_gltf_buffer_bytes:
            raise AssetPipelineError(
                "invalid_gltf_buffer_length",
                f"Buffer {idx} has invalid/excessive byteLength ({declared_byte_len}).",
            )
        uri = buf_entry.get("uri")
        if uri is None:
            if idx == 0 and glb_bin is not None:
                if len(glb_bin) < declared_byte_len:
                    raise AssetPipelineError(
                        "corrupted_glb",
                        f"BIN chunk ({len(glb_bin)} B) smaller than buffer 0 byteLength ({declared_byte_len} B).",
                    )
                loaded.append(glb_bin[:declared_byte_len])
                total_buf_bytes += declared_byte_len
            else:
                loaded.append(None)
                findings.append(
                    {
                        "severity": "error",
                        "code": "missing_gltf_buffer",
                        "message": f"Buffer {idx} has no URI and no embedded GLB BIN chunk.",
                    }
                )
        elif isinstance(uri, str) and uri.startswith("data:"):
            comma = uri.find(",")
            if comma < 0:
                raise AssetPipelineError(
                    "corrupted_gltf", f"Malformed data URI in buffer {idx}."
                )
            raw_b64 = uri[comma + 1 :]
            if len(raw_b64) > limits.max_gltf_buffer_bytes * 2:
                raise AssetLimitError(
                    "gltf_buffer_exceeded", f"Data URI in buffer {idx} too large."
                )
            decoded = base64.b64decode(raw_b64, validate=False)
            if len(decoded) < declared_byte_len:
                raise AssetPipelineError(
                    "corrupted_gltf",
                    f"Decoded data URI ({len(decoded)} B) < declared byteLength ({declared_byte_len} B).",
                )
            loaded.append(decoded[:declared_byte_len])
            total_buf_bytes += declared_byte_len
        elif isinstance(uri, str):
            if "://" in uri:
                findings.append(
                    {
                        "severity": "error",
                        "code": "external_uri_prohibited",
                        "message": f"External network/scheme URI prohibited in buffer {idx}: '{uri}'.",
                    }
                )
                loaded.append(None)
                continue
            try:
                try:
                    rel_from_asset = (
                        (asset_dir / uri).resolve().relative_to(scan_root.resolve())
                    )
                except ValueError as exc:
                    raise AssetSecurityError(
                        "path_traversal_detected",
                        f"Buffer {idx} URI escapes the authorized scan root.",
                    ) from exc
                buf_path = resolve_contained_path(
                    scan_root, rel_from_asset, must_exist=True
                )
                external_refs.append(to_portable_relpath(buf_path, scan_root))
                if buf_path.stat().st_size < declared_byte_len:
                    findings.append(
                        {
                            "severity": "error",
                            "code": "truncated_gltf_buffer",
                            "message": f"External buffer '{uri}' is smaller than declared byteLength.",
                        }
                    )
                    loaded.append(None)
                    continue
                buf_bytes = buf_path.read_bytes()[:declared_byte_len]
                loaded.append(buf_bytes)
                total_buf_bytes += declared_byte_len
            except AssetSecurityError as exc:
                findings.append(
                    {"severity": "error", "code": exc.code, "message": exc.message}
                )
                loaded.append(None)
            except AssetPipelineError as exc:
                findings.append(
                    {
                        "severity": "error",
                        "code": "missing_external_buffer",
                        "message": exc.message,
                    }
                )
                loaded.append(None)
        else:
            loaded.append(None)

        if total_buf_bytes > limits.max_working_memory_bytes:
            raise AssetLimitError(
                "memory_budget_exceeded",
                f"Cumulative glTF buffer size ({total_buf_bytes} B) exceeds working memory budget.",
            )
    return loaded


def _decode_accessor(
    gltf: dict[str, Any],
    buffers: list[bytes | None],
    accessor_idx: int,
    limits: AuditLimits,
) -> NDArray[Any] | None:
    accessors = gltf.get("accessors", [])
    views = gltf.get("bufferViews", [])
    if not (0 <= accessor_idx < len(accessors)):
        raise AssetPipelineError(
            "invalid_accessor_index", f"Accessor index {accessor_idx} out of range."
        )
    acc = accessors[accessor_idx]
    if not isinstance(acc, dict):
        raise AssetPipelineError(
            "corrupted_gltf", f"Accessor {accessor_idx} is not an object."
        )

    comp_type = int(acc.get("componentType", 0))
    acc_type = str(acc.get("type", ""))
    count = int(acc.get("count", -1))
    if comp_type not in COMPONENT_DTYPE or acc_type not in TYPE_COMPONENTS or count < 0:
        raise AssetPipelineError(
            "invalid_accessor_format",
            f"Invalid format/count on accessor {accessor_idx}.",
        )
    if count > limits.max_gltf_elements:
        raise AssetLimitError(
            "gltf_elements_exceeded",
            f"Accessor {accessor_idx} count ({count}) exceeds max_gltf_elements ({limits.max_gltf_elements}).",
        )
    if count == 0:
        num_c = TYPE_COMPONENTS[acc_type]
        dt_str, _ = COMPONENT_DTYPE[comp_type]
        return np.empty((0, num_c), dtype=np.dtype(dt_str))

    dt_str, comp_bytes = COMPONENT_DTYPE[comp_type]
    num_comps = TYPE_COMPONENTS[acc_type]
    elem_bytes = comp_bytes * num_comps

    if "bufferView" not in acc:
        # glTF spec: accessor without bufferView initializes to zeros (unless sparse)
        return np.zeros((count, num_comps), dtype=np.dtype(dt_str))

    view_idx = int(acc["bufferView"])
    if not (0 <= view_idx < len(views)):
        raise AssetPipelineError(
            "invalid_buffer_view",
            f"Accessor {accessor_idx} references invalid bufferView {view_idx}.",
        )
    view = views[view_idx]
    buf_idx = int(view.get("buffer", -1))
    if not (0 <= buf_idx < len(buffers)):
        raise AssetPipelineError(
            "invalid_buffer_index", f"bufferView {view_idx} invalid buffer {buf_idx}."
        )
    raw_buf = buffers[buf_idx]
    if raw_buf is None:
        return None

    view_offset = int(view.get("byteOffset", 0))
    view_len = int(view.get("byteLength", -1))
    if view_offset < 0 or view_len < 0 or view_offset + view_len > len(raw_buf):
        raise AssetPipelineError(
            "buffer_view_out_of_bounds",
            f"bufferView {view_idx} [{view_offset}..{view_offset + view_len}] exceeds buffer {buf_idx} ({len(raw_buf)} B).",
        )

    acc_offset = int(acc.get("byteOffset", 0))
    stride = int(view.get("byteStride", elem_bytes))
    if stride < elem_bytes or acc_offset < 0:
        raise AssetPipelineError(
            "invalid_buffer_stride",
            f"Invalid byteStride ({stride}) or byteOffset ({acc_offset}) on accessor {accessor_idx}.",
        )
    required_span = acc_offset + (count - 1) * stride + elem_bytes
    if required_span > view_len:
        raise AssetPipelineError(
            "accessor_out_of_bounds",
            f"Accessor {accessor_idx} span ({required_span} B) exceeds bufferView {view_idx} ({view_len} B).",
        )

    view_slice = memoryview(raw_buf)[
        view_offset + acc_offset : view_offset + required_span
    ]
    arr: NDArray[Any] = np.ndarray(
        shape=(count, num_comps),
        dtype=np.dtype(dt_str),
        buffer=view_slice,
        strides=(stride, comp_bytes),
    ).copy()
    return arr


def _expand_triangles(
    indices_1d: NDArray[np.int64], mode: int
) -> NDArray[np.int64] | None:
    n = int(indices_1d.shape[0])
    if mode == 4:  # TRIANGLES
        usable = (n // 3) * 3
        if usable == 0:
            return np.empty((0, 3), dtype=np.int64)
        return indices_1d[:usable].reshape((-1, 3))
    if mode == 5:  # TRIANGLE_STRIP
        if n < 3:
            return np.empty((0, 3), dtype=np.int64)
        tris = np.empty((n - 2, 3), dtype=np.int64)
        for i in range(n - 2):
            if i % 2 == 0:
                tris[i] = (indices_1d[i], indices_1d[i + 1], indices_1d[i + 2])
            else:
                tris[i] = (indices_1d[i + 1], indices_1d[i], indices_1d[i + 2])
        return tris
    if mode == 6:  # TRIANGLE_FAN
        if n < 3:
            return np.empty((0, 3), dtype=np.int64)
        tris = np.empty((n - 2, 3), dtype=np.int64)
        tris[:, 0] = indices_1d[0]
        tris[:, 1] = indices_1d[1 : n - 1]
        tris[:, 2] = indices_1d[2:n]
        return tris
    return None


_MALFORMED_STRUCTURE_ERRORS: tuple[type[Exception], ...] = (
    ValueError,
    TypeError,
    OverflowError,
    AttributeError,
    KeyError,
    IndexError,
    RecursionError,
    struct.error,
)


def inspect_gltf_or_glb(
    path: Path,
    scan_root: Path,
    limits: AuditLimits | None = None,
) -> dict[str, Any]:
    """Inspect a `.glb` or `.gltf` asset safely, distinguishing exact vs unavailable metrics.

    Untrusted files can carry wrongly typed fields (strings or non-finite numbers where
    integers are expected, scalars where objects are expected). Such structural errors are
    reported as a per-file `corrupted_gltf` error instead of aborting the whole audit. The
    message deliberately omits the raw exception text so no host paths leak into reports.
    """
    try:
        return _inspect_gltf_or_glb_impl(path, scan_root, limits)
    except AssetPipelineError:
        raise
    except _MALFORMED_STRUCTURE_ERRORS as exc:
        raise AssetPipelineError(
            "corrupted_gltf",
            f"Structurally invalid glTF data in '{path.name}' ({type(exc).__name__}).",
        ) from exc


def _inspect_gltf_or_glb_impl(
    path: Path,
    scan_root: Path,
    limits: AuditLimits | None = None,
) -> dict[str, Any]:
    active_limits = limits or AuditLimits()
    active_limits.validate()
    reject_symlinks_in_chain(path)

    findings: list[dict[str, Any]] = []
    external_refs: list[str] = []

    ext = path.suffix.lower()
    if ext == ".glb":
        gltf, glb_bin = _parse_glb_container(path, active_limits)
    else:
        size = path.stat().st_size
        if size <= 0:
            raise AssetPipelineError(
                "corrupted_gltf", f"glTF file '{path.name}' is empty."
            )
        if size > active_limits.max_gltf_json_bytes:
            raise AssetLimitError(
                "gltf_json_exceeded", f"glTF '{path.name}' exceeds max_gltf_json_bytes."
            )
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AssetPipelineError(
                "corrupted_gltf", f"Malformed JSON in '{path.name}': {exc}"
            ) from exc
        if not isinstance(parsed, dict):
            raise AssetPipelineError(
                "corrupted_gltf", f"Root of '{path.name}' must be an object."
            )
        gltf = parsed
        glb_bin = None

    asset_block = gltf.get("asset", {})
    version_str = (
        str(asset_block.get("version", "")) if isinstance(asset_block, dict) else ""
    )
    if not version_str.startswith("2."):
        raise AssetPipelineError(
            "unsupported_gltf_version",
            f"Unsupported glTF asset.version '{version_str}' in '{path.name}'.",
        )

    # Record external image URIs for dependency analysis
    for img_idx, img_spec in enumerate(
        gltf.get("images", []) if isinstance(gltf.get("images"), list) else []
    ):
        if isinstance(img_spec, dict) and isinstance(img_spec.get("uri"), str):
            u = img_spec["uri"]
            if not u.startswith("data:"):
                if "://" in u:
                    findings.append(
                        {
                            "severity": "error",
                            "code": "external_uri_prohibited",
                            "message": f"Image {img_idx} uses prohibited external URI '{u}'.",
                        }
                    )
                else:
                    try:
                        rel_u = (
                            (path.parent / u).resolve().relative_to(scan_root.resolve())
                        )
                        resolved_u = resolve_contained_path(
                            scan_root, rel_u, must_exist=False
                        )
                        external_refs.append(to_portable_relpath(resolved_u, scan_root))
                        if not resolved_u.is_file():
                            findings.append(
                                {
                                    "severity": "error",
                                    "code": "missing_gltf_texture",
                                    "message": f"Image {img_idx} references missing texture '{u}'.",
                                }
                            )
                    except AssetSecurityError as exc:
                        findings.append(
                            {
                                "severity": "error",
                                "code": exc.code,
                                "message": exc.message,
                            }
                        )

    buffers = _load_gltf_buffers(
        gltf, glb_bin, path.parent, scan_root, active_limits, external_refs, findings
    )
    materials_list = (
        gltf.get("materials", []) if isinstance(gltf.get("materials"), list) else []
    )
    meshes_list = gltf.get("meshes", []) if isinstance(gltf.get("meshes"), list) else []
    skins_list = gltf.get("skins", []) if isinstance(gltf.get("skins"), list) else []
    anims_list = (
        gltf.get("animations", []) if isinstance(gltf.get("animations"), list) else []
    )

    total_vertices = 0
    total_triangles = 0
    total_primitives = 0
    geometry_exact = True
    unavailable_reasons: list[str] = []

    has_normals = False
    has_tangents = False
    uv_channels_seen: set[int] = set()
    material_slots_used: set[int] = set()
    unassigned_material_primitives = 0
    invalid_material_refs = 0
    degenerate_triangles = 0
    invalid_index_count = 0
    non_finite_values = 0
    morph_target_count = 0
    morph_target_attributes: set[str] = set()

    global_min = np.array([np.inf, np.inf, np.inf], dtype=np.float64)
    global_max = np.array([-np.inf, -np.inf, -np.inf], dtype=np.float64)
    has_valid_bounds = False

    for m_idx, mesh in enumerate(meshes_list):
        if not isinstance(mesh, dict):
            continue
        prims = mesh.get("primitives", [])
        if not isinstance(prims, list):
            continue
        for p_idx, prim in enumerate(prims):
            if not isinstance(prim, dict):
                continue
            total_primitives += 1
            mode = int(prim.get("mode", 4))
            prim_exts = prim.get("extensions", {})
            comp_exts = (
                sorted(set(prim_exts.keys()) & COMPRESSED_MESH_EXTENSIONS)
                if isinstance(prim_exts, dict)
                else []
            )

            # Material slot validation
            if "material" not in prim or prim["material"] is None:
                unassigned_material_primitives += 1
            else:
                mat_idx = int(prim["material"])
                if 0 <= mat_idx < len(materials_list):
                    material_slots_used.add(mat_idx)
                else:
                    invalid_material_refs += 1
                    findings.append(
                        {
                            "severity": "error",
                            "code": "missing_material_reference",
                            "message": (
                                f"Mesh {m_idx} primitive {p_idx} references missing material index "
                                f"{mat_idx} (materials count={len(materials_list)})."
                            ),
                        }
                    )

            attrs = prim.get("attributes", {})
            if not isinstance(attrs, dict):
                continue
            if "NORMAL" in attrs:
                has_normals = True
            if "TANGENT" in attrs:
                has_tangents = True
            for attr_key in attrs:
                if attr_key.startswith("TEXCOORD_"):
                    try:
                        uv_channels_seen.add(int(attr_key.split("_", 1)[1]))
                    except ValueError:
                        pass

            # Morph targets inspection
            targets = prim.get("targets", [])
            if isinstance(targets, list) and targets:
                morph_target_count += len(targets)
                for tgt in targets:
                    if isinstance(tgt, dict):
                        morph_target_attributes.update(str(k) for k in tgt)

            if comp_exts:
                geometry_exact = False
                reason = f"compressed_extension_not_decoded:{','.join(comp_exts)}"
                if reason not in unavailable_reasons:
                    unavailable_reasons.append(reason)
                continue

            if "POSITION" not in attrs:
                geometry_exact = False
                unavailable_reasons.append("missing_position_attribute")
                continue

            pos_arr = _decode_accessor(
                gltf, buffers, int(attrs["POSITION"]), active_limits
            )
            if pos_arr is None:
                geometry_exact = False
                unavailable_reasons.append("unreadable_position_buffer")
                continue

            pos_f64 = pos_arr.astype(np.float64)
            v_count = int(pos_f64.shape[0])
            total_vertices += v_count

            finite_mask = np.isfinite(pos_f64)
            bad_vals = int(pos_f64.size - np.count_nonzero(finite_mask))
            if bad_vals > 0:
                non_finite_values += bad_vals
                findings.append(
                    {
                        "severity": "error",
                        "code": "non_finite_geometry_values",
                        "message": f"Mesh {m_idx} primitive {p_idx} has {bad_vals} NaN/Inf coordinate(s).",
                    }
                )
            finite_rows = pos_f64[np.all(finite_mask, axis=1)]
            if finite_rows.shape[0] > 0:
                global_min = np.minimum(global_min, np.min(finite_rows, axis=0))
                global_max = np.maximum(global_max, np.max(finite_rows, axis=0))
                has_valid_bounds = True

            # Also check NORMAL / TANGENT finiteness if present
            for check_attr in ("NORMAL", "TANGENT"):
                if check_attr in attrs:
                    attr_arr = _decode_accessor(
                        gltf, buffers, int(attrs[check_attr]), active_limits
                    )
                    if attr_arr is not None and not np.all(np.isfinite(attr_arr)):
                        non_finite_values += int(
                            attr_arr.size - np.count_nonzero(np.isfinite(attr_arr))
                        )
                        findings.append(
                            {
                                "severity": "error",
                                "code": "non_finite_geometry_values",
                                "message": f"Mesh {m_idx} primitive {p_idx} has NaN/Inf in {check_attr}.",
                            }
                        )

            if mode not in (4, 5, 6):
                geometry_exact = False
                unavailable_reasons.append(f"non_triangle_primitive_mode:{mode}")
                continue

            if "indices" in prim and prim["indices"] is not None:
                idx_arr = _decode_accessor(
                    gltf, buffers, int(prim["indices"]), active_limits
                )
                if idx_arr is None:
                    geometry_exact = False
                    unavailable_reasons.append("unreadable_index_buffer")
                    continue
                idx_1d = idx_arr.reshape(-1).astype(np.int64)
                oob = int(np.count_nonzero((idx_1d < 0) | (idx_1d >= v_count)))
                if oob > 0:
                    invalid_index_count += oob
                    findings.append(
                        {
                            "severity": "error",
                            "code": "out_of_bounds_mesh_indices",
                            "message": (
                                f"Mesh {m_idx} primitive {p_idx} has {oob} index value(s) >= "
                                f"vertex_count ({v_count})."
                            ),
                        }
                    )
                    continue
            else:
                idx_1d = np.arange(v_count, dtype=np.int64)

            tris = _expand_triangles(idx_1d, mode)
            if tris is not None:
                total_triangles += int(tris.shape[0])
                if tris.shape[0] > 0 and bad_vals == 0:
                    topo_deg = (
                        (tris[:, 0] == tris[:, 1])
                        | (tris[:, 1] == tris[:, 2])
                        | (tris[:, 0] == tris[:, 2])
                    )
                    p0 = pos_f64[tris[:, 0]]
                    p1 = pos_f64[tris[:, 1]]
                    p2 = pos_f64[tris[:, 2]]
                    cross = np.cross(p1 - p0, p2 - p0)
                    area2_sq = np.sum(cross * cross, axis=1)
                    geom_deg = area2_sq <= 1e-20
                    deg_count = int(np.count_nonzero(topo_deg | geom_deg))
                    if deg_count > 0:
                        degenerate_triangles += deg_count

    if degenerate_triangles > 0:
        findings.append(
            {
                "severity": "warning",
                "code": "degenerate_triangles_detected",
                "message": f"Detected {degenerate_triangles} zero-area/degenerate triangle(s).",
            }
        )
    if unassigned_material_primitives > 0:
        findings.append(
            {
                "severity": "info",
                "code": "unassigned_material_slot",
                "message": f"{unassigned_material_primitives} primitive(s) have no assigned material.",
            }
        )
    if total_primitives > 0 and not has_normals:
        findings.append(
            {
                "severity": "warning",
                "code": "missing_vertex_normals",
                "message": "Mesh primitives do not provide explicit NORMAL attributes.",
            }
        )

    # Skinning & bone counts
    total_bones = 0
    skin_summaries: list[dict[str, Any]] = []
    for s_idx, skin in enumerate(skins_list):
        if isinstance(skin, dict):
            joints = skin.get("joints", [])
            b_cnt = len(joints) if isinstance(joints, list) else 0
            total_bones += b_cnt
            skin_summaries.append(
                {"skin_index": s_idx, "name": skin.get("name"), "bone_count": b_cnt}
            )

    # Animations metadata
    anim_summaries: list[dict[str, Any]] = []
    for a_idx, anim in enumerate(anims_list):
        if isinstance(anim, dict):
            channels = anim.get("channels", [])
            samplers = anim.get("samplers", [])
            anim_summaries.append(
                {
                    "animation_index": a_idx,
                    "name": anim.get("name") or f"anim_{a_idx}",
                    "channel_count": len(channels) if isinstance(channels, list) else 0,
                    "sampler_count": len(samplers) if isinstance(samplers, list) else 0,
                }
            )

    bounds_dict: dict[str, Any] | None = None
    if has_valid_bounds:
        dims = np.maximum(0.0, global_max - global_min)
        max_dim = float(np.max(dims))
        min_nonzero = float(np.min(dims[dims > 1e-9])) if np.any(dims > 1e-9) else 0.0
        bounds_dict = {
            "aabb_min": [round(float(v), 6) for v in global_min],
            "aabb_max": [round(float(v), 6) for v in global_max],
            "dimensions": [round(float(v), 6) for v in dims],
            "max_extent": round(max_dim, 6),
            "elongation_ratio": (
                round(max_dim / min_nonzero, 4) if min_nonzero > 0.0 else None
            ),
        }

    precision = "exact" if geometry_exact else "unavailable"
    return {
        "format": ext.lstrip("."),
        "gltf_version": version_str,
        "measurement_precision": precision,
        "unavailable_reasons": unavailable_reasons,
        "mesh_count": len(meshes_list),
        "surface_or_primitive_count": total_primitives,
        "vertex_count": total_vertices if geometry_exact else None,
        "triangle_count": total_triangles if geometry_exact else None,
        "material_count": len(materials_list),
        "active_material_slots": len(material_slots_used),
        "unassigned_material_primitives": unassigned_material_primitives,
        "invalid_material_references": invalid_material_refs,
        "has_normals": has_normals,
        "has_tangents": has_tangents,
        "uv_channel_count": len(uv_channels_seen),
        "uv_channels": sorted(uv_channels_seen),
        "has_skinning": len(skin_summaries) > 0,
        "skin_count": len(skin_summaries),
        "total_bone_count": total_bones,
        "skins": skin_summaries,
        "morph_target_count": morph_target_count,
        "morph_target_attributes": sorted(morph_target_attributes),
        "animation_count": len(anim_summaries),
        "animations": anim_summaries,
        "degenerate_triangles": degenerate_triangles,
        "invalid_indices": invalid_index_count,
        "non_finite_values": non_finite_values,
        "bounding_box": bounds_dict,
        "external_references": sorted(set(external_refs)),
        "findings": findings,
    }
