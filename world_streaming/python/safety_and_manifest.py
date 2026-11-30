"""Untrusted manifest & streaming config validation, path/symlink guards, and deterministic math."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from world_streaming import MANIFEST_SCHEMA_VERSION, TOOLKIT_VERSION

MAX_COORD_ABS: int = 1_000_000
MAX_MANIFEST_CHUNKS: int = 100_000
MAX_INSTANCES_PER_CHUNK: int = 50_000
CSV_DANGEROUS_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r", "\n")

_CHUNK_ID_2D_RE = re.compile(r"^chunk_(-?\d+)_(-?\d+)$")
_CHUNK_ID_3D_RE = re.compile(r"^chunk_(-?\d+)_(-?\d+)_(-?\d+)$")


class WorldStreamingError(Exception):
    """Base error for manifest, configuration, security, or benchmark validation failures."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class WorldStreamingSecurityError(WorldStreamingError):
    """Raised on path traversal, symlinks, invalid resource URIs, or unsafe output paths."""


def require_int(
    value: Any,
    name: str,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise WorldStreamingError(
            "invalid_integer",
            f"Field '{name}' must be an integer, got {type(value).__name__}.",
        )
    if min_val is not None and value < min_val:
        raise WorldStreamingError(
            "out_of_range", f"Field '{name}' ({value}) must be >= {min_val}."
        )
    if max_val is not None and value > max_val:
        raise WorldStreamingError(
            "out_of_range", f"Field '{name}' ({value}) must be <= {max_val}."
        )
    return value


def require_finite_float(
    value: Any,
    name: str,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WorldStreamingError(
            "invalid_number",
            f"Field '{name}' must be a finite number, got {type(value).__name__}.",
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise WorldStreamingError(
            "non_finite_number", f"Field '{name}' must be finite."
        )
    if min_val is not None and fval < min_val:
        raise WorldStreamingError(
            "out_of_range", f"Field '{name}' ({fval}) must be >= {min_val}."
        )
    if max_val is not None and fval > max_val:
        raise WorldStreamingError(
            "out_of_range", f"Field '{name}' ({fval}) must be <= {max_val}."
        )
    return fval


def reject_symlinks_in_chain(target: Path, stop_at: Path | None = None) -> None:
    if "\x00" in str(target):
        raise WorldStreamingSecurityError(
            "null_byte_path", "Null byte prohibited in path."
        )
    stop_res = stop_at.resolve() if (stop_at is not None and stop_at.exists()) else None
    cur = target
    seen: set[str] = set()
    while True:
        k = str(cur)
        if k in seen:
            break
        seen.add(k)
        if cur.is_symlink():
            raise WorldStreamingSecurityError(
                "symlink_prohibited", f"Symbolic link prohibited: '{cur.name}'."
            )
        if stop_res is not None and cur.exists() and cur.resolve() == stop_res:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def validate_safe_res_uri(
    uri: str, project_root: Path | None = None, must_exist: bool = False
) -> str:
    """Validate a Godot `res://` resource path against traversal, backslashes, and symlinks."""
    if not isinstance(uri, str) or not uri.startswith("res://"):
        raise WorldStreamingSecurityError(
            "invalid_resource_uri",
            f"Resource URI must start with 'res://', got '{uri}'.",
        )
    if "\x00" in uri or "\\" in uri:
        raise WorldStreamingSecurityError(
            "invalid_resource_uri", f"Prohibited character in resource URI '{uri}'."
        )
    rel = uri[len("res://") :]
    if not rel:
        raise WorldStreamingSecurityError("invalid_resource_uri", "Empty 'res://' URI.")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise WorldStreamingSecurityError(
            "path_traversal_detected",
            f"Path traversal or empty segment prohibited in URI '{uri}'.",
        )
    if project_root is not None:
        reject_symlinks_in_chain(project_root)
        candidate = project_root / Path(rel)
        reject_symlinks_in_chain(candidate, stop_at=project_root)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(project_root.resolve()):
            raise WorldStreamingSecurityError(
                "path_traversal_detected", f"Resource URI '{uri}' escapes project root."
            )
        if must_exist and not resolved.is_file():
            raise WorldStreamingError(
                "missing_chunk_resource",
                f"Referenced chunk resource does not exist: '{uri}'.",
            )
    return uri


def format_chunk_id(cx: int, cy: int, cz: int, use_3d: bool = False) -> str:
    """Format a deterministic chunk identifier matching `ElysiumSpatialGrid` in GDScript."""
    require_int(cx, "cx", -MAX_COORD_ABS, MAX_COORD_ABS)
    require_int(cy, "cy", -MAX_COORD_ABS, MAX_COORD_ABS)
    require_int(cz, "cz", -MAX_COORD_ABS, MAX_COORD_ABS)
    if use_3d:
        return f"chunk_{cx}_{cy}_{cz}"
    return f"chunk_{cx}_{cz}"


def parse_chunk_id(chunk_id: str) -> tuple[int, int, int, bool]:
    """Parse a deterministic chunk ID into `(cx, cy, cz, is_3d)`."""
    m3 = _CHUNK_ID_3D_RE.match(chunk_id)
    if m3:
        cx, cy, cz = int(m3.group(1)), int(m3.group(2)), int(m3.group(3))
        require_int(cx, "cx", -MAX_COORD_ABS, MAX_COORD_ABS)
        require_int(cy, "cy", -MAX_COORD_ABS, MAX_COORD_ABS)
        require_int(cz, "cz", -MAX_COORD_ABS, MAX_COORD_ABS)
        return (cx, cy, cz, True)
    m2 = _CHUNK_ID_2D_RE.match(chunk_id)
    if m2:
        cx, cz = int(m2.group(1)), int(m2.group(2))
        require_int(cx, "cx", -MAX_COORD_ABS, MAX_COORD_ABS)
        require_int(cz, "cz", -MAX_COORD_ABS, MAX_COORD_ABS)
        return (cx, 0, cz, False)
    raise WorldStreamingError("invalid_chunk_id", f"Malformed chunk ID '{chunk_id}'.")


def world_to_chunk_coords(
    wx: float,
    wy: float,
    wz: float,
    chunk_size: float,
    use_3d: bool = False,
) -> tuple[int, int, int]:
    """Convert positive or negative world coordinates to integer chunk grid coordinates."""
    cs = require_finite_float(chunk_size, "chunk_size", 0.1, 1_000_000.0)
    x = require_finite_float(wx, "wx", -1e12, 1e12)
    y = require_finite_float(wy, "wy", -1e12, 1e12)
    z = require_finite_float(wz, "wz", -1e12, 1e12)
    cx = math.floor(x / cs)
    cy = math.floor(y / cs) if use_3d else 0
    cz = math.floor(z / cs)
    require_int(cx, "cx", -MAX_COORD_ABS, MAX_COORD_ABS)
    require_int(cy, "cy", -MAX_COORD_ABS, MAX_COORD_ABS)
    require_int(cz, "cz", -MAX_COORD_ABS, MAX_COORD_ABS)
    return (cx, cy, cz)


@dataclass(frozen=True)
class StreamingConfigSpec:
    """Validated configuration parameters for `ElysiumWorldStreamingManager`."""

    chunk_size: float = 64.0
    use_3d_partitioning: bool = False
    active_radius_chunks: int = 2
    unload_margin_chunks: int = 1
    max_active_chunks: int = 64
    max_queued_requests: int = 128
    max_concurrent_loads: int = 2
    max_cached_resources: int = 64
    max_estimated_cache_bytes: int = 134_217_728  # 128 MiB
    unload_grace_msec: int = 1500
    max_activations_per_frame: int = 2
    max_releases_per_frame: int = 4
    max_load_dispatches_per_tick: int = 4
    main_thread_budget_usec: int = 2000
    update_interval_sec: float = 0.05
    enable_predictive_streaming: bool = True
    max_speculative_chunks: int = 6
    lookahead_seconds: float = 1.25
    lod_distances: tuple[float, ...] = (45.0, 95.0, 160.0)
    lod_hysteresis: float = 4.0
    lod_cull_distance: float = 240.0

    def validate(self) -> None:
        require_finite_float(self.chunk_size, "chunk_size", 1.0, 100_000.0)
        if not isinstance(self.use_3d_partitioning, bool):
            raise WorldStreamingError(
                "invalid_bool", "use_3d_partitioning must be bool."
            )
        require_int(self.active_radius_chunks, "active_radius_chunks", 0, 64)
        require_int(self.unload_margin_chunks, "unload_margin_chunks", 0, 32)
        require_int(self.max_active_chunks, "max_active_chunks", 1, 100_000)
        require_int(self.max_queued_requests, "max_queued_requests", 1, 100_000)
        require_int(self.max_concurrent_loads, "max_concurrent_loads", 1, 16)
        require_int(self.max_cached_resources, "max_cached_resources", 1, 100_000)
        require_int(
            self.max_estimated_cache_bytes,
            "max_estimated_cache_bytes",
            1024,
            17_179_869_184,
        )
        require_int(self.unload_grace_msec, "unload_grace_msec", 0, 600_000)
        require_int(
            self.max_activations_per_frame, "max_activations_per_frame", 1, 1024
        )
        require_int(self.max_releases_per_frame, "max_releases_per_frame", 1, 1024)
        require_int(
            self.max_load_dispatches_per_tick, "max_load_dispatches_per_tick", 1, 1024
        )
        require_int(
            self.main_thread_budget_usec, "main_thread_budget_usec", 50, 1_000_000
        )
        require_finite_float(self.update_interval_sec, "update_interval_sec", 0.0, 10.0)
        if not isinstance(self.enable_predictive_streaming, bool):
            raise WorldStreamingError(
                "invalid_bool", "enable_predictive_streaming must be bool."
            )
        require_int(self.max_speculative_chunks, "max_speculative_chunks", 0, 512)
        require_finite_float(self.lookahead_seconds, "lookahead_seconds", 0.0, 30.0)
        require_finite_float(self.lod_hysteresis, "lod_hysteresis", 0.0, 10_000.0)
        cull = require_finite_float(
            self.lod_cull_distance, "lod_cull_distance", 1.0, 1_000_000.0
        )
        prev = 0.0
        for idx, d in enumerate(self.lod_distances):
            fd = require_finite_float(d, f"lod_distances[{idx}]", 0.1, cull)
            if fd <= prev:
                raise WorldStreamingError(
                    "non_monotonic_lod_distances",
                    "lod_distances must be strictly increasing.",
                )
            prev = fd

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> StreamingConfigSpec:
        defaults = cls()
        known_keys = {
            "chunk_size",
            "use_3d_partitioning",
            "active_radius_chunks",
            "unload_margin_chunks",
            "max_active_chunks",
            "max_queued_requests",
            "max_concurrent_loads",
            "max_cached_resources",
            "max_estimated_cache_bytes",
            "unload_grace_msec",
            "max_activations_per_frame",
            "max_releases_per_frame",
            "max_load_dispatches_per_tick",
            "main_thread_budget_usec",
            "update_interval_sec",
            "enable_predictive_streaming",
            "max_speculative_chunks",
            "lookahead_seconds",
            "lod_distances",
            "lod_hysteresis",
            "lod_cull_distance",
            "schema_version",
            "toolkit_version",
        }
        unknown = set(raw) - known_keys
        if unknown:
            raise WorldStreamingError(
                "unknown_config_field",
                f"Unknown streaming config field(s): {sorted(unknown)}.",
            )
        lod_raw = raw.get("lod_distances", list(defaults.lod_distances))
        if not isinstance(lod_raw, list) or not lod_raw:
            raise WorldStreamingError(
                "invalid_lod_distances", "lod_distances must be a non-empty list."
            )
        inst = cls(
            chunk_size=require_finite_float(
                raw.get("chunk_size", defaults.chunk_size), "chunk_size", 1.0, 100_000.0
            ),
            use_3d_partitioning=raw.get(
                "use_3d_partitioning", defaults.use_3d_partitioning
            ),
            active_radius_chunks=require_int(
                raw.get("active_radius_chunks", defaults.active_radius_chunks),
                "active_radius_chunks",
                0,
                64,
            ),
            unload_margin_chunks=require_int(
                raw.get("unload_margin_chunks", defaults.unload_margin_chunks),
                "unload_margin_chunks",
                0,
                32,
            ),
            max_active_chunks=require_int(
                raw.get("max_active_chunks", defaults.max_active_chunks),
                "max_active_chunks",
                1,
                100_000,
            ),
            max_queued_requests=require_int(
                raw.get("max_queued_requests", defaults.max_queued_requests),
                "max_queued_requests",
                1,
                100_000,
            ),
            max_concurrent_loads=require_int(
                raw.get("max_concurrent_loads", defaults.max_concurrent_loads),
                "max_concurrent_loads",
                1,
                16,
            ),
            max_cached_resources=require_int(
                raw.get("max_cached_resources", defaults.max_cached_resources),
                "max_cached_resources",
                1,
                100_000,
            ),
            max_estimated_cache_bytes=require_int(
                raw.get(
                    "max_estimated_cache_bytes", defaults.max_estimated_cache_bytes
                ),
                "max_estimated_cache_bytes",
                1024,
            ),
            unload_grace_msec=require_int(
                raw.get("unload_grace_msec", defaults.unload_grace_msec),
                "unload_grace_msec",
                0,
                600_000,
            ),
            max_activations_per_frame=require_int(
                raw.get(
                    "max_activations_per_frame", defaults.max_activations_per_frame
                ),
                "max_activations_per_frame",
                1,
                1024,
            ),
            max_releases_per_frame=require_int(
                raw.get("max_releases_per_frame", defaults.max_releases_per_frame),
                "max_releases_per_frame",
                1,
                1024,
            ),
            max_load_dispatches_per_tick=require_int(
                raw.get(
                    "max_load_dispatches_per_tick",
                    defaults.max_load_dispatches_per_tick,
                ),
                "max_load_dispatches_per_tick",
                1,
                1024,
            ),
            main_thread_budget_usec=require_int(
                raw.get("main_thread_budget_usec", defaults.main_thread_budget_usec),
                "main_thread_budget_usec",
                50,
                1_000_000,
            ),
            update_interval_sec=require_finite_float(
                raw.get("update_interval_sec", defaults.update_interval_sec),
                "update_interval_sec",
                0.0,
                10.0,
            ),
            enable_predictive_streaming=raw.get(
                "enable_predictive_streaming", defaults.enable_predictive_streaming
            ),
            max_speculative_chunks=require_int(
                raw.get("max_speculative_chunks", defaults.max_speculative_chunks),
                "max_speculative_chunks",
                0,
                512,
            ),
            lookahead_seconds=require_finite_float(
                raw.get("lookahead_seconds", defaults.lookahead_seconds),
                "lookahead_seconds",
                0.0,
                30.0,
            ),
            lod_distances=tuple(float(x) for x in lod_raw),
            lod_hysteresis=require_finite_float(
                raw.get("lod_hysteresis", defaults.lod_hysteresis),
                "lod_hysteresis",
                0.0,
                10_000.0,
            ),
            lod_cull_distance=require_finite_float(
                raw.get("lod_cull_distance", defaults.lod_cull_distance),
                "lod_cull_distance",
                1.0,
                1_000_000.0,
            ),
        )
        inst.validate()
        return inst

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "toolkit_version": TOOLKIT_VERSION,
            "chunk_size": self.chunk_size,
            "use_3d_partitioning": self.use_3d_partitioning,
            "active_radius_chunks": self.active_radius_chunks,
            "unload_margin_chunks": self.unload_margin_chunks,
            "max_active_chunks": self.max_active_chunks,
            "max_queued_requests": self.max_queued_requests,
            "max_concurrent_loads": self.max_concurrent_loads,
            "max_cached_resources": self.max_cached_resources,
            "max_estimated_cache_bytes": self.max_estimated_cache_bytes,
            "unload_grace_msec": self.unload_grace_msec,
            "max_activations_per_frame": self.max_activations_per_frame,
            "max_releases_per_frame": self.max_releases_per_frame,
            "max_load_dispatches_per_tick": self.max_load_dispatches_per_tick,
            "main_thread_budget_usec": self.main_thread_budget_usec,
            "update_interval_sec": self.update_interval_sec,
            "enable_predictive_streaming": self.enable_predictive_streaming,
            "max_speculative_chunks": self.max_speculative_chunks,
            "lookahead_seconds": self.lookahead_seconds,
            "lod_distances": list(self.lod_distances),
            "lod_hysteresis": self.lod_hysteresis,
            "lod_cull_distance": self.lod_cull_distance,
        }


def validate_chunk_manifest(
    manifest: dict[str, Any],
    project_root: Path | None = None,
    must_exist_resources: bool = False,
) -> dict[str, Any]:
    """Validate an untrusted chunk manifest JSON dictionary with full security & bounds checks."""
    if not isinstance(manifest, dict):
        raise WorldStreamingError(
            "invalid_manifest_root", "Chunk manifest must be a JSON object."
        )

    schema_ver = str(manifest.get("schema_version", ""))
    if schema_ver.split(".", 1)[0] != MANIFEST_SCHEMA_VERSION.split(".", 1)[0]:
        raise WorldStreamingError(
            "incompatible_manifest_schema",
            f"Unsupported manifest schema_version '{schema_ver}'; expected '{MANIFEST_SCHEMA_VERSION}'.",
        )

    chunk_size = require_finite_float(
        manifest.get("chunk_size", 64.0), "chunk_size", 1.0, 100_000.0
    )
    use_3d = manifest.get("use_3d_partitioning", False)
    if not isinstance(use_3d, bool):
        raise WorldStreamingError(
            "invalid_bool", "use_3d_partitioning must be a boolean."
        )

    bounds = manifest.get("world_bounds")
    normalized_bounds: dict[str, list[int]] | None = None
    if bounds is not None:
        if not isinstance(bounds, dict):
            raise WorldStreamingError(
                "invalid_world_bounds", "world_bounds must be an object."
            )
        b_min = bounds.get("min_chunk")
        b_max = bounds.get("max_chunk")
        if (
            not isinstance(b_min, list)
            or not isinstance(b_max, list)
            or len(b_min) != 3
            or len(b_max) != 3
        ):
            raise WorldStreamingError(
                "invalid_world_bounds",
                "min_chunk and max_chunk must be 3-integer arrays.",
            )
        min_c = [
            require_int(b_min[i], f"min_chunk[{i}]", -MAX_COORD_ABS, MAX_COORD_ABS)
            for i in range(3)
        ]
        max_c = [
            require_int(b_max[i], f"max_chunk[{i}]", -MAX_COORD_ABS, MAX_COORD_ABS)
            for i in range(3)
        ]
        if any(min_c[i] > max_c[i] for i in range(3)):
            raise WorldStreamingError(
                "invalid_world_bounds", "min_chunk must be <= max_chunk on every axis."
            )
        normalized_bounds = {"min_chunk": min_c, "max_chunk": max_c}

    chunks_raw = manifest.get("chunks")
    if not isinstance(chunks_raw, list):
        raise WorldStreamingError("invalid_chunks_list", "'chunks' must be an array.")
    if len(chunks_raw) > MAX_MANIFEST_CHUNKS:
        raise WorldStreamingError(
            "manifest_chunks_exceeded",
            f"Manifest chunk count ({len(chunks_raw)}) exceeds limit ({MAX_MANIFEST_CHUNKS}).",
        )

    seen_ids: set[str] = set()
    normalized_chunks: list[dict[str, Any]] = []
    for idx, entry in enumerate(chunks_raw):
        if not isinstance(entry, dict):
            raise WorldStreamingError(
                "invalid_chunk_entry", f"Chunk {idx} must be an object."
            )
        coords = entry.get("coords")
        if not isinstance(coords, list) or len(coords) != 3:
            raise WorldStreamingError(
                "invalid_chunk_coords", f"Chunk {idx} 'coords' must be [x,y,z]."
            )
        cx = require_int(
            coords[0], f"chunks[{idx}].coords[0]", -MAX_COORD_ABS, MAX_COORD_ABS
        )
        cy = require_int(
            coords[1], f"chunks[{idx}].coords[1]", -MAX_COORD_ABS, MAX_COORD_ABS
        )
        cz = require_int(
            coords[2], f"chunks[{idx}].coords[2]", -MAX_COORD_ABS, MAX_COORD_ABS
        )
        if not use_3d and cy != 0:
            raise WorldStreamingError(
                "invalid_2d_chunk_y",
                f"2D XZ manifest chunk {idx} must have coords[1] == 0.",
            )
        if normalized_bounds is not None:
            bmin = normalized_bounds["min_chunk"]
            bmax = normalized_bounds["max_chunk"]
            if not (
                bmin[0] <= cx <= bmax[0]
                and bmin[1] <= cy <= bmax[1]
                and bmin[2] <= cz <= bmax[2]
            ):
                raise WorldStreamingError(
                    "chunk_outside_world_bounds",
                    f"Chunk ({cx},{cy},{cz}) lies outside configured world_bounds.",
                )

        expected_id = format_chunk_id(cx, cy, cz, use_3d=use_3d)
        raw_id = entry.get("chunk_id", expected_id)
        if raw_id != expected_id:
            raise WorldStreamingError(
                "mismatched_chunk_id",
                f"Chunk {idx} ID '{raw_id}' does not match deterministic ID '{expected_id}'.",
            )
        if expected_id in seen_ids:
            raise WorldStreamingError(
                "duplicate_chunk_id", f"Duplicate chunk ID '{expected_id}' in manifest."
            )
        seen_ids.add(expected_id)

        res_path = entry.get("resource_path")
        validated_res: str | None = None
        if res_path is not None and res_path != "":
            validated_res = validate_safe_res_uri(
                str(res_path),
                project_root=project_root,
                must_exist=must_exist_resources,
            )

        est_bytes = require_int(
            entry.get("estimated_bytes", 65_536),
            f"chunks[{idx}].estimated_bytes",
            0,
            2_147_483_647,
        )
        instances = entry.get("instances", [])
        if not isinstance(instances, list) or len(instances) > MAX_INSTANCES_PER_CHUNK:
            raise WorldStreamingError(
                "invalid_chunk_instances",
                f"Invalid or excessive instances in '{expected_id}'.",
            )
        for inst_i, inst_obj in enumerate(instances):
            if not isinstance(inst_obj, dict):
                raise WorldStreamingError(
                    "invalid_instance", f"Instance {inst_i} must be an object."
                )
            pos = inst_obj.get("position", [0.0, 0.0, 0.0])
            if not isinstance(pos, list) or len(pos) != 3:
                raise WorldStreamingError(
                    "invalid_instance_pos", "Instance position must be [x,y,z]."
                )
            for axis_v in pos:
                require_finite_float(axis_v, "instance.position")

        normalized_chunks.append(
            {
                "chunk_id": expected_id,
                "coords": [cx, cy, cz],
                "resource_path": validated_res,
                "estimated_bytes": est_bytes,
                "lod_variants": entry.get("lod_variants", []),
                "instances": instances,
            }
        )

    normalized_chunks.sort(key=lambda c: tuple(c["coords"]))
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "chunk_size": chunk_size,
        "use_3d_partitioning": use_3d,
        "world_bounds": normalized_bounds,
        "chunks": normalized_chunks,
    }


def load_and_validate_manifest_file(
    manifest_path: Path,
    project_root: Path | None = None,
    must_exist_resources: bool = False,
) -> dict[str, Any]:
    reject_symlinks_in_chain(manifest_path)
    if not manifest_path.is_file():
        raise WorldStreamingError(
            "missing_manifest", f"Manifest not found: '{manifest_path.name}'."
        )
    try:
        parsed = json.loads(manifest_path.read_text(encoding="utf-8", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorldStreamingError(
            "corrupted_manifest",
            f"Malformed manifest JSON '{manifest_path.name}': {exc}",
        ) from exc
    return validate_chunk_manifest(
        parsed, project_root=project_root, must_exist_resources=must_exist_resources
    )


def sanitize_csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise WorldStreamingError(
                "non_finite_number", "Non-finite float prohibited in CSV."
            )
        return str(value)
    text = str(value)
    if text and text[0] in CSV_DANGEROUS_PREFIXES:
        return "'" + text
    return text


def atomic_write_json(target: Path, payload: Any) -> None:
    reject_symlinks_in_chain(target.parent)
    if target.is_symlink():
        raise WorldStreamingSecurityError(
            "symlink_prohibited", f"Symlink target '{target.name}'."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, allow_nan=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.tmp.", dir=str(target.parent)
    )
    tmp_p = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_p, target)
    except Exception:
        if tmp_p.exists():
            tmp_p.unlink(missing_ok=True)
        raise
