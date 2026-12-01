"""Security guards, resource limits, strict JSON/config validation, and safe report escaping."""

from __future__ import annotations

import datetime
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_UTC = getattr(datetime, "UTC", datetime.timezone.utc)  # noqa: UP017

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_CSV_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_MAX_COORD_ABS: float = 1_000_000.0


class NavigationToolkitError(Exception):
    """Base error with machine-readable `code` for Navigation & AI Toolkit operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class NavigationSecurityError(NavigationToolkitError):
    """Raised on path traversal, symlink breakout, reserved names, or untrusted input hazards."""


class NavigationLimitError(NavigationToolkitError):
    """Raised when external configuration or benchmark data exceeds configured resource bounds."""


@dataclass(frozen=True)
class NavigationResourceLimits:
    """Configurable resource bounds protecting CLI, config parsers, and report generators."""

    max_config_bytes: int = 4 * 1024 * 1024  # 4 MiB
    max_report_bytes: int = 32 * 1024 * 1024  # 32 MiB
    max_json_depth: int = 24
    max_agents: int = 20_000
    max_queue_size: int = 50_000
    max_cache_entries: int = 100_000
    max_cache_bytes: int = 64 * 1024 * 1024  # 64 MiB
    max_coordinate_abs: float = _MAX_COORD_ABS

    def validate(self) -> None:
        require_int_range(
            self.max_config_bytes, "max_config_bytes", 512, 64 * 1024 * 1024
        )
        require_int_range(
            self.max_report_bytes, "max_report_bytes", 1024, 256 * 1024 * 1024
        )
        require_int_range(self.max_json_depth, "max_json_depth", 4, 128)
        require_int_range(self.max_agents, "max_agents", 1, 250_000)
        require_int_range(self.max_queue_size, "max_queue_size", 1, 500_000)
        require_int_range(self.max_cache_entries, "max_cache_entries", 0, 1_000_000)
        require_int_range(
            self.max_cache_bytes, "max_cache_bytes", 0, 1024 * 1024 * 1024
        )
        require_finite_float(self.max_coordinate_abs, "max_coordinate_abs", 1.0, 1e9)


def utc_iso_now() -> str:
    """Return deterministic UTC ISO-8601 timestamp (honoring `SOURCE_DATE_EPOCH` if set)."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch is not None:
        try:
            dt = datetime.datetime.fromtimestamp(int(epoch), tz=_UTC)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OSError):
            pass
    return datetime.datetime.now(tz=_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def require_int_range(val: Any, field: str, min_val: int, max_val: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise NavigationToolkitError(
            "invalid_integer",
            f"Field '{field}' must be an integer, got {type(val).__name__}.",
        )
    if val < min_val or val > max_val:
        raise NavigationLimitError(
            "integer_out_of_bounds",
            f"Field '{field}' ({val}) outside allowed range [{min_val}, {max_val}].",
        )
    return val


def require_finite_float(
    val: Any,
    field: str,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise NavigationToolkitError(
            "invalid_number",
            f"Field '{field}' must be numeric, got {type(val).__name__}.",
        )
    fval = float(val)
    if not math.isfinite(fval):
        raise NavigationToolkitError(
            "non_finite_number",
            f"Field '{field}' must be finite (NaN/Infinity prohibited).",
        )
    if min_val is not None and fval < min_val:
        raise NavigationLimitError(
            "float_below_minimum",
            f"Field '{field}' ({fval}) must be >= {min_val}.",
        )
    if max_val is not None and fval > max_val:
        raise NavigationLimitError(
            "float_above_maximum",
            f"Field '{field}' ({fval}) must be <= {max_val}.",
        )
    return fval


def validate_vec3_coords(
    coords: Any, field: str, max_abs: float = _MAX_COORD_ABS
) -> tuple[float, float, float]:
    if not isinstance(coords, (list, tuple)) or len(coords) != 3:
        raise NavigationToolkitError(
            "invalid_coordinates",
            f"Field '{field}' must be a 3-element [x, y, z] sequence.",
        )
    return (
        require_finite_float(coords[0], f"{field}[0]", -max_abs, max_abs),
        require_finite_float(coords[1], f"{field}[1]", -max_abs, max_abs),
        require_finite_float(coords[2], f"{field}[2]", -max_abs, max_abs),
    )


def validate_safe_identifier(raw: Any, field: str = "identifier") -> str:
    if not isinstance(raw, str) or not raw:
        raise NavigationSecurityError(
            "invalid_identifier", f"'{field}' must be a non-empty string."
        )
    if "\x00" in raw or "/" in raw or "\\" in raw or ".." in raw:
        raise NavigationSecurityError(
            "unsafe_identifier_path",
            f"'{field}' contains path separator, traversal, or NUL byte.",
        )
    stem = raw.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise NavigationSecurityError(
            "windows_reserved_name",
            f"'{field}' uses Windows reserved device name '{raw}'.",
        )
    if not _SAFE_ID_RE.match(raw) or raw.endswith((".", " ")):
        raise NavigationSecurityError(
            "invalid_identifier_format",
            f"'{field}' ('{raw}') violates safe identifier pattern.",
        )
    return raw


def reject_symlinks_in_path(path: Path) -> None:
    """Reject symlinks on target path and all existing ancestor directories."""
    cur = path
    checked: list[Path] = []
    while True:
        checked.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for candidate in reversed(checked):
        if candidate.is_symlink():
            raise NavigationSecurityError(
                "symlink_prohibited",
                f"Symbolic link is prohibited in path: '{candidate.name}'.",
            )


def resolve_contained_path(base_dir: Path, rel_path: str) -> Path:
    """Resolve `rel_path` strictly inside `base_dir`, blocking traversal and symlinks."""
    if not rel_path or "\x00" in rel_path:
        raise NavigationSecurityError("invalid_path", "Empty or NUL-containing path.")
    p_obj = Path(rel_path)
    if p_obj.is_absolute() or (len(rel_path) >= 2 and rel_path[1] == ":"):
        raise NavigationSecurityError(
            "absolute_path_prohibited", "Absolute paths are prohibited."
        )
    reject_symlinks_in_path(base_dir)
    resolved_base = base_dir.resolve()
    candidate = base_dir / p_obj
    for part in p_obj.parts:
        if part in ("", ".", ".."):
            raise NavigationSecurityError(
                "path_traversal_prohibited",
                f"Path traversal segment '{part}' is prohibited.",
            )
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES or part.endswith((".", " ")):
            raise NavigationSecurityError(
                "unsafe_filename_component",
                f"Unsafe cross-platform filename component '{part}'.",
            )
    reject_symlinks_in_path(candidate)
    resolved_target = candidate.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise NavigationSecurityError(
            "path_escape_prohibited", "Resolved path escapes base directory."
        )
    return resolved_target


def parse_untrusted_json_bytes(
    raw: bytes,
    *,
    max_bytes: int,
    max_depth: int = 24,
) -> dict[str, Any]:
    """Parse untrusted JSON bytes with size cap, duplicate-key rejection, NaN/Inf ban, and depth check."""
    if not raw:
        raise NavigationToolkitError("empty_json", "JSON input is empty.")
    if len(raw) > max_bytes:
        raise NavigationLimitError(
            "json_size_exceeded",
            f"JSON input ({len(raw)} bytes) exceeds limit ({max_bytes} bytes).",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NavigationToolkitError(
            "invalid_utf8", "Input is not valid UTF-8."
        ) from exc

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise NavigationToolkitError(
                    "duplicate_json_key", f"Duplicate JSON key '{k}'."
                )
            out[k] = v
        return out

    def _bad_const(tok: str) -> Any:
        raise NavigationToolkitError(
            "non_finite_number", f"Prohibited JSON constant '{tok}'."
        )

    try:
        parsed = json.loads(text, object_pairs_hook=_no_dups, parse_constant=_bad_const)
    except NavigationToolkitError:
        raise
    except json.JSONDecodeError as exc:
        raise NavigationToolkitError(
            "corrupted_json", f"Invalid JSON syntax at line {exc.lineno}: {exc.msg}"
        ) from exc

    if not isinstance(parsed, dict):
        raise NavigationToolkitError(
            "invalid_json_root", "Root JSON value must be an object."
        )
    _check_depth(parsed, 0, max_depth)
    return parsed


def _check_depth(node: Any, depth: int, max_depth: int) -> None:
    if depth > max_depth:
        raise NavigationLimitError(
            "json_depth_exceeded",
            f"JSON nesting depth exceeds maximum ({max_depth}).",
        )
    if isinstance(node, dict):
        for v in node.values():
            _check_depth(v, depth + 1, max_depth)
    elif isinstance(node, list):
        for item in node:
            _check_depth(item, depth + 1, max_depth)


def validate_navigation_toolkit_config(
    cfg: dict[str, Any],
    limits: NavigationResourceLimits | None = None,
) -> dict[str, Any]:
    """Validate an external Navigation & AI Toolkit configuration dictionary without code execution."""
    lim = limits or NavigationResourceLimits()
    lim.validate()
    findings: list[dict[str, str]] = []

    allowed_top = {
        "config_version",
        "world_id",
        "max_agents",
        "scheduler",
        "path_cache",
        "ai_lod",
        "spatial_index",
        "stuck_recovery",
    }
    for k in cfg:
        if k not in allowed_top:
            findings.append(
                {
                    "severity": "warning",
                    "field": k,
                    "code": "unknown_config_key",
                    "message": f"Unrecognized top-level key '{k}' ignored.",
                }
            )

    world_id = validate_safe_identifier(
        cfg.get("world_id", "default_world"), "world_id"
    )
    max_agents = require_int_range(
        cfg.get("max_agents", 500), "max_agents", 1, lim.max_agents
    )

    sched = cfg.get("scheduler", {})
    if not isinstance(sched, dict):
        raise NavigationToolkitError(
            "invalid_section", "'scheduler' must be an object."
        )
    max_q = require_int_range(
        sched.get("max_queue_size", 1024),
        "scheduler.max_queue_size",
        1,
        lim.max_queue_size,
    )
    req_per_frame = require_int_range(
        sched.get("max_requests_per_frame", 16),
        "scheduler.max_requests_per_frame",
        1,
        5000,
    )
    soft_budget_usec = require_int_range(
        sched.get("soft_cpu_budget_usec", 1500),
        "scheduler.soft_cpu_budget_usec",
        50,
        100_000,
    )
    timeout_sec = require_finite_float(
        sched.get("request_timeout_sec", 3.0),
        "scheduler.request_timeout_sec",
        0.05,
        120.0,
    )

    cache = cfg.get("path_cache", {})
    if not isinstance(cache, dict):
        raise NavigationToolkitError(
            "invalid_section", "'path_cache' must be an object."
        )
    cache_enabled = bool(cache.get("enabled", True))
    cache_entries = require_int_range(
        cache.get("max_entries", 512),
        "path_cache.max_entries",
        0,
        lim.max_cache_entries,
    )
    cache_bytes = require_int_range(
        cache.get("max_estimated_bytes", 4 * 1024 * 1024),
        "path_cache.max_estimated_bytes",
        0,
        lim.max_cache_bytes,
    )
    cache_ttl = require_finite_float(
        cache.get("ttl_sec", 5.0), "path_cache.ttl_sec", 0.05, 3600.0
    )

    lod = cfg.get("ai_lod", {})
    if not isinstance(lod, dict):
        raise NavigationToolkitError("invalid_section", "'ai_lod' must be an object.")
    d0 = require_finite_float(
        lod.get("lod0_max_dist", 20.0), "ai_lod.lod0_max_dist", 1.0, 1e5
    )
    d1 = require_finite_float(
        lod.get("lod1_max_dist", 45.0), "ai_lod.lod1_max_dist", d0, 1e5
    )
    d2 = require_finite_float(
        lod.get("lod2_max_dist", 90.0), "ai_lod.lod2_max_dist", d1, 1e5
    )
    hyst = require_finite_float(
        lod.get("hysteresis_margin", 3.0), "ai_lod.hysteresis_margin", 0.0, d0
    )
    dwell = require_finite_float(
        lod.get("min_dwell_sec", 0.5), "ai_lod.min_dwell_sec", 0.0, 60.0
    )

    sp = cfg.get("spatial_index", {})
    if not isinstance(sp, dict):
        raise NavigationToolkitError(
            "invalid_section", "'spatial_index' must be an object."
        )
    cell_size = require_finite_float(
        sp.get("cell_size", 8.0), "spatial_index.cell_size", 0.25, 10_000.0
    )
    xz_only = bool(sp.get("xz_only", False))

    rec = cfg.get("stuck_recovery", {})
    if not isinstance(rec, dict):
        raise NavigationToolkitError(
            "invalid_section", "'stuck_recovery' must be an object."
        )
    max_attempts = require_int_range(
        rec.get("max_recovery_attempts", 4),
        "stuck_recovery.max_recovery_attempts",
        1,
        32,
    )
    allow_teleport = bool(rec.get("allow_opt_in_teleport", False))
    if allow_teleport:
        findings.append(
            {
                "severity": "info",
                "field": "stuck_recovery.allow_opt_in_teleport",
                "code": "opt_in_teleport_enabled",
                "message": "Explicit opt-in navmesh-validated teleport fallback is enabled.",
            }
        )

    normalized = {
        "config_version": str(cfg.get("config_version", "1.0.0")),
        "world_id": world_id,
        "max_agents": max_agents,
        "scheduler": {
            "max_queue_size": max_q,
            "max_requests_per_frame": req_per_frame,
            "soft_cpu_budget_usec": soft_budget_usec,
            "request_timeout_sec": timeout_sec,
        },
        "path_cache": {
            "enabled": cache_enabled,
            "max_entries": cache_entries,
            "max_estimated_bytes": cache_bytes,
            "ttl_sec": cache_ttl,
        },
        "ai_lod": {
            "lod0_max_dist": d0,
            "lod1_max_dist": d1,
            "lod2_max_dist": d2,
            "hysteresis_margin": hyst,
            "min_dwell_sec": dwell,
        },
        "spatial_index": {
            "cell_size": cell_size,
            "xz_only": xz_only,
        },
        "stuck_recovery": {
            "max_recovery_attempts": max_attempts,
            "allow_opt_in_teleport": allow_teleport,
        },
    }
    return {"valid": True, "normalized_config": normalized, "findings": findings}


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, tab, CR)."""
    if value is None:
        return ""
    s = str(value)
    stripped = s.lstrip(" ")
    if stripped and stripped[0] in _CSV_DANGEROUS_PREFIXES:
        return "'" + s
    return s


def escape_html(value: Any) -> str:
    """Escape untrusted strings before embedding in HTML reports."""
    if value is None:
        return ""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )
