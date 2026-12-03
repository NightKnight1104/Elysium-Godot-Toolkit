"""Untrusted-input safety, resource limits, symlink/traversal guards, and atomic I/O."""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CSV_DANGEROUS_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r", "\n")
_SVG_DIM_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(px|pt|pc|mm|cm|in|%)?\s*$", re.IGNORECASE
)


class AssetPipelineError(Exception):
    """Base error for technical, security, schema, or resource-limit failures (exit code 2)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AssetSecurityError(AssetPipelineError):
    """Raised when path traversal, symlinks, XXE/DTD entities, or unsafe writes are detected."""


class AssetLimitError(AssetPipelineError):
    """Raised when configured file-size, recursion, element-count, or RAM limits are exceeded."""


@dataclass(frozen=True)
class AuditLimits:
    """Explicit safety ceilings protecting against malformed or oversized untrusted inputs."""

    max_file_bytes: int = 268_435_456  # 256 MiB
    max_recursion_depth: int = 24
    max_scanned_files: int = 50_000
    max_image_dimension: int = 16_384
    max_image_pixels: int = 67_108_864  # 8192 x 8192
    max_working_memory_bytes: int = 536_870_912  # 512 MiB
    max_gltf_json_bytes: int = 33_554_432  # 32 MiB
    max_gltf_buffer_bytes: int = 268_435_456  # 256 MiB
    max_gltf_elements: int = 10_000_000  # Max vertices/indices inspected per primitive
    max_svg_bytes: int = 4_194_304  # 4 MiB
    max_svg_elements: int = 25_000

    def validate(self) -> None:
        require_int(self.max_file_bytes, "max_file_bytes", 1024, 4_294_967_296)
        require_int(self.max_recursion_depth, "max_recursion_depth", 1, 256)
        require_int(self.max_scanned_files, "max_scanned_files", 1, 1_000_000)
        require_int(self.max_image_dimension, "max_image_dimension", 16, 65_536)
        require_int(self.max_image_pixels, "max_image_pixels", 256, 536_870_912)
        require_int(
            self.max_working_memory_bytes,
            "max_working_memory_bytes",
            65_536,
            8_589_934_592,
        )
        require_int(self.max_gltf_json_bytes, "max_gltf_json_bytes", 1024, 268_435_456)
        require_int(
            self.max_gltf_buffer_bytes, "max_gltf_buffer_bytes", 1024, 2_147_483_648
        )
        require_int(self.max_gltf_elements, "max_gltf_elements", 64, 100_000_000)
        require_int(self.max_svg_bytes, "max_svg_bytes", 512, 67_108_864)
        require_int(self.max_svg_elements, "max_svg_elements", 16, 1_000_000)

    def to_dict(self) -> dict[str, int]:
        return {
            "max_file_bytes": self.max_file_bytes,
            "max_recursion_depth": self.max_recursion_depth,
            "max_scanned_files": self.max_scanned_files,
            "max_image_dimension": self.max_image_dimension,
            "max_image_pixels": self.max_image_pixels,
            "max_working_memory_bytes": self.max_working_memory_bytes,
            "max_gltf_json_bytes": self.max_gltf_json_bytes,
            "max_gltf_buffer_bytes": self.max_gltf_buffer_bytes,
            "max_gltf_elements": self.max_gltf_elements,
            "max_svg_bytes": self.max_svg_bytes,
            "max_svg_elements": self.max_svg_elements,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuditLimits:
        defaults = cls()
        inst = cls(
            max_file_bytes=require_int(
                data.get("max_file_bytes", defaults.max_file_bytes),
                "max_file_bytes",
                1024,
            ),
            max_recursion_depth=require_int(
                data.get("max_recursion_depth", defaults.max_recursion_depth),
                "max_recursion_depth",
                1,
            ),
            max_scanned_files=require_int(
                data.get("max_scanned_files", defaults.max_scanned_files),
                "max_scanned_files",
                1,
            ),
            max_image_dimension=require_int(
                data.get("max_image_dimension", defaults.max_image_dimension),
                "max_image_dimension",
                16,
            ),
            max_image_pixels=require_int(
                data.get("max_image_pixels", defaults.max_image_pixels),
                "max_image_pixels",
                256,
            ),
            max_working_memory_bytes=require_int(
                data.get("max_working_memory_bytes", defaults.max_working_memory_bytes),
                "max_working_memory_bytes",
                65536,
            ),
            max_gltf_json_bytes=require_int(
                data.get("max_gltf_json_bytes", defaults.max_gltf_json_bytes),
                "max_gltf_json_bytes",
                1024,
            ),
            max_gltf_buffer_bytes=require_int(
                data.get("max_gltf_buffer_bytes", defaults.max_gltf_buffer_bytes),
                "max_gltf_buffer_bytes",
                1024,
            ),
            max_gltf_elements=require_int(
                data.get("max_gltf_elements", defaults.max_gltf_elements),
                "max_gltf_elements",
                64,
            ),
            max_svg_bytes=require_int(
                data.get("max_svg_bytes", defaults.max_svg_bytes),
                "max_svg_bytes",
                512,
            ),
            max_svg_elements=require_int(
                data.get("max_svg_elements", defaults.max_svg_elements),
                "max_svg_elements",
                16,
            ),
        )
        inst.validate()
        return inst


def require_int(
    value: Any,
    name: str,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    """Validate an integer while rejecting Python `bool`, floats, `NaN`, and strings."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssetPipelineError(
            "invalid_integer",
            f"Parameter '{name}' must be an integer, got {type(value).__name__}.",
        )
    if min_val is not None and value < min_val:
        raise AssetPipelineError(
            "out_of_range", f"Parameter '{name}' ({value}) must be >= {min_val}."
        )
    if max_val is not None and value > max_val:
        raise AssetPipelineError(
            "out_of_range", f"Parameter '{name}' ({value}) must be <= {max_val}."
        )
    return value


def require_finite_float(
    value: Any,
    name: str,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    """Validate a finite numeric value (`int` or `float`, rejecting `bool`, `NaN`, `Inf`)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AssetPipelineError(
            "invalid_number",
            f"Parameter '{name}' must be a finite number, got {type(value).__name__}.",
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise AssetPipelineError(
            "non_finite_number", f"Parameter '{name}' must be finite."
        )
    if min_val is not None and fval < min_val:
        raise AssetPipelineError(
            "out_of_range", f"Parameter '{name}' ({fval}) must be >= {min_val}."
        )
    if max_val is not None and fval > max_val:
        raise AssetPipelineError(
            "out_of_range", f"Parameter '{name}' ({fval}) must be <= {max_val}."
        )
    return fval


def reject_symlinks_in_chain(target: Path, stop_at: Path | None = None) -> None:
    """Reject symlinks on `target` and every parent up to `stop_at`."""
    if "\x00" in str(target):
        raise AssetSecurityError("null_byte_path", "Null byte prohibited in path.")
    stop_res = stop_at.resolve() if (stop_at is not None and stop_at.exists()) else None
    cur = target
    seen: set[str] = set()
    while True:
        key = str(cur)
        if key in seen:
            break
        seen.add(key)
        if cur.is_symlink():
            raise AssetSecurityError(
                "symlink_prohibited", f"Symbolic link prohibited: '{cur.name}'."
            )
        if stop_res is not None and cur.exists() and cur.resolve() == stop_res:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def resolve_contained_path(
    root_dir: Path,
    relative_subpath: str | Path,
    must_exist: bool = True,
) -> Path:
    """Resolve `relative_subpath` strictly inside `root_dir`, blocking `..` and symlinks."""
    raw = str(relative_subpath)
    if "\x00" in raw:
        raise AssetSecurityError("null_byte_path", "Null byte prohibited in path.")
    reject_symlinks_in_chain(root_dir)
    root_resolved = root_dir.resolve()

    rel_p = Path(raw)
    if rel_p.is_absolute():
        raise AssetSecurityError(
            "absolute_path_prohibited",
            f"Absolute reference '{rel_p.name}' prohibited inside project root.",
        )
    candidate = root_dir / rel_p
    reject_symlinks_in_chain(candidate, stop_at=root_dir)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise AssetSecurityError(
            "path_traversal_detected",
            f"Reference '{raw}' escapes authorized scan root '{root_dir.name}'.",
        )
    if must_exist and not resolved.exists():
        raise AssetPipelineError(
            "missing_file", f"Referenced file not found: '{rel_p.as_posix()}'."
        )
    return resolved


def to_portable_relpath(target: Path, root_dir: Path) -> str:
    """Convert `target` into a portable POSIX path relative to `root_dir` without host leaks."""
    try:
        return target.resolve().relative_to(root_dir.resolve()).as_posix()
    except ValueError:
        return target.name


def prepare_safe_output_dir(
    output_dir: Path,
    scan_roots: list[Path] | tuple[Path, ...] = (),
    overwrite: bool = False,
) -> Path:
    """Ensure output directory has no symlinks, never mutates scan roots, and guards overwrites."""
    reject_symlinks_in_chain(output_dir)
    out_res = output_dir.resolve()

    for sroot in scan_roots:
        s_res = sroot.resolve()
        if (
            out_res == s_res
            or out_res.is_relative_to(s_res)
            or s_res.is_relative_to(out_res)
        ):
            raise AssetSecurityError(
                "overlapping_scan_and_output",
                f"Output directory '{output_dir.name}' must not overlap scan root '{sroot.name}'.",
            )

    if out_res.exists():
        if not out_res.is_dir():
            raise AssetPipelineError(
                "invalid_output_dir",
                f"Output path is not a directory: '{output_dir.name}'.",
            )
        if any(out_res.iterdir()) and not overwrite:
            raise AssetSecurityError(
                "overwrite_prohibited",
                f"Output directory '{output_dir.name}' is non-empty; pass --overwrite-output.",
            )
    out_res.mkdir(parents=True, exist_ok=True)
    return out_res


def prepare_safe_output_file(
    output_file: Path,
    scan_roots: list[Path] | tuple[Path, ...] = (),
    overwrite: bool = False,
) -> Path:
    """Validate a single output file path against symlinks, scan roots, and overwrite rules."""
    reject_symlinks_in_chain(output_file.parent)
    if output_file.is_symlink():
        raise AssetSecurityError(
            "symlink_prohibited", f"Output file is a symlink: '{output_file.name}'."
        )
    out_res = output_file.resolve()
    for sroot in scan_roots:
        s_res = sroot.resolve()
        if out_res == s_res or out_res.is_relative_to(s_res):
            raise AssetSecurityError(
                "overlapping_scan_and_output",
                f"Refusing to write output file '{output_file.name}' inside scanned directory.",
            )
    if out_res.exists() and not overwrite:
        raise AssetSecurityError(
            "overwrite_prohibited",
            f"Output file '{output_file.name}' already exists; pass --overwrite-output.",
        )
    out_res.parent.mkdir(parents=True, exist_ok=True)
    return out_res


def compute_sha256(path: Path, max_bytes: int | None = None) -> str:
    reject_symlinks_in_chain(path)
    if max_bytes is not None and path.stat().st_size > max_bytes:
        raise AssetLimitError(
            "file_size_exceeded",
            f"File '{path.name}' ({path.stat().st_size} B) exceeds limit ({max_bytes} B).",
        )
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            h.update(chunk)
    return h.hexdigest()


def sanitize_csv_cell(value: Any) -> str:
    """Prevent spreadsheet formula injection (`=`, `+`, `-`, `@`, `\\t`, `\\r`, `\\n`)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise AssetPipelineError(
                "non_finite_number", "Non-finite float prohibited in CSV."
            )
        return str(value)
    text = str(value)
    if text and text[0] in CSV_DANGEROUS_PREFIXES:
        return "'" + text
    return text


def escape_html(value: Any) -> str:
    return html.escape(str(value), quote=True)


def dumps_strict_json(payload: Any) -> str:
    """Serialize `payload` to deterministic RFC 8259 JSON (`allow_nan=False`)."""
    try:
        return json.dumps(payload, indent=2, allow_nan=False, sort_keys=False) + "\n"
    except ValueError as exc:
        raise AssetPipelineError(
            "non_finite_json", f"JSON serialization rejected NaN/Infinity: {exc}"
        ) from exc


def atomic_write_bytes(target: Path, data: bytes) -> None:
    reject_symlinks_in_chain(target.parent)
    if target.is_symlink():
        raise AssetSecurityError(
            "symlink_prohibited", f"Target '{target.name}' is a symlink."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.tmp.", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(target: Path, text: str) -> None:
    atomic_write_bytes(target, text.encode("utf-8"))


def atomic_write_json(target: Path, payload: Any) -> None:
    atomic_write_text(target, dumps_strict_json(payload))


def parse_safe_svg_metadata(path: Path, limits: AuditLimits) -> dict[str, Any]:
    """Safely extract SVG dimensions/viewBox while blocking DTD/ENTITY expansion attacks."""
    reject_symlinks_in_chain(path)
    size = path.stat().st_size
    if size <= 0:
        raise AssetPipelineError("corrupted_svg", f"SVG file is empty: '{path.name}'.")
    if size > limits.max_svg_bytes:
        raise AssetLimitError(
            "svg_size_exceeded",
            f"SVG '{path.name}' ({size} B) exceeds max_svg_bytes ({limits.max_svg_bytes} B).",
        )
    raw_text = path.read_text(encoding="utf-8", errors="strict")
    # Scan the whole (size-capped) document: a long comment or processing instruction
    # before the prolog must not push a DOCTYPE/ENTITY declaration past the check.
    upper_text = raw_text.upper()
    if "<!DOCTYPE" in upper_text or "<!ENTITY" in upper_text:
        raise AssetSecurityError(
            "svg_dtd_entity_prohibited",
            f"SVG '{path.name}' contains prohibited DOCTYPE/ENTITY declarations.",
        )

    try:
        elem_count = 0
        root_elem: ET.Element | None = None
        for event, elem in ET.iterparse(path, events=("start",)):
            if event == "start":
                elem_count += 1
                if elem_count > limits.max_svg_elements:
                    raise AssetLimitError(
                        "svg_elements_exceeded",
                        f"SVG '{path.name}' exceeds max_svg_elements ({limits.max_svg_elements}).",
                    )
                if root_elem is None:
                    root_elem = elem
    except (ET.ParseError, UnicodeDecodeError) as exc:
        raise AssetPipelineError(
            "corrupted_svg", f"Malformed SVG XML in '{path.name}': {exc}"
        ) from exc

    if root_elem is None or not root_elem.tag.lower().endswith("svg"):
        raise AssetPipelineError(
            "corrupted_svg", f"Root element in '{path.name}' is not <svg>."
        )

    width_px = _parse_svg_length(root_elem.attrib.get("width"))
    height_px = _parse_svg_length(root_elem.attrib.get("height"))
    view_box_raw = root_elem.attrib.get("viewBox", "").strip()
    vb_dims: tuple[float, float] | None = None
    if view_box_raw:
        parts = [p for p in re.split(r"[\s,]+", view_box_raw) if p]
        if len(parts) == 4:
            try:
                vw = float(parts[2])
                vh = float(parts[3])
                if math.isfinite(vw) and math.isfinite(vh) and vw > 0 and vh > 0:
                    vb_dims = (vw, vh)
            except ValueError:
                vb_dims = None

    eff_w = width_px if width_px is not None else (vb_dims[0] if vb_dims else None)
    eff_h = height_px if height_px is not None else (vb_dims[1] if vb_dims else None)
    has_script = "<script" in raw_text.lower()
    return {
        "width": round(eff_w, 3) if eff_w is not None else None,
        "height": round(eff_h, 3) if eff_h is not None else None,
        "view_box": view_box_raw or None,
        "element_count": elem_count,
        "contains_embedded_script": has_script,
    }


def _parse_svg_length(raw: str | None) -> float | None:
    if not raw:
        return None
    m = _SVG_DIM_RE.match(raw)
    if not m:
        return None
    unit = (m.group(2) or "px").lower()
    if unit == "%":
        return None
    val = float(m.group(1))
    if not math.isfinite(val) or val <= 0:
        return None
    scale = {
        "px": 1.0,
        "pt": 96.0 / 72.0,
        "pc": 16.0,
        "in": 96.0,
        "cm": 96.0 / 2.54,
        "mm": 96.0 / 25.4,
    }
    return val * scale.get(unit, 1.0)
