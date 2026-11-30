"""Input validation, path/symlink containment, memory budgeting, and atomic I/O helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, UnidentifiedImageError

SUPPORTED_IMAGE_FORMATS: frozenset[str] = frozenset(
    {"PNG", "JPEG", "WEBP", "TGA", "BMP", "TIFF"}
)
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".tga", ".bmp", ".tif", ".tiff"}
)


class PbrToolkitError(Exception):
    """Base error for technical, security, or resource-limit failures (exit code 2)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PbrSecurityError(PbrToolkitError):
    """Raised when path traversal, symlinks, or unsafe overwrite conditions are detected."""


class PbrValidationError(PbrToolkitError):
    """Raised when numeric parameters, image headers, or memory limits are violated."""


@dataclass(frozen=True)
class MemoryBudget:
    """Upper bounds enforced prior to allocating decoded image arrays."""

    max_dimension: int = 8192
    max_pixels_per_image: int = 16_777_216  # 4096 x 4096 default ceiling
    max_file_bytes: int = 134_217_728  # 128 MiB compressed file size cap
    max_working_set_bytes: int = 536_870_912  # 512 MiB cumulative active decode cap
    chunk_rows: int = 512

    def validate(self) -> None:
        require_int(self.max_dimension, "max_dimension", min_val=16, max_val=16384)
        require_int(
            self.max_pixels_per_image,
            "max_pixels_per_image",
            min_val=256,
            max_val=268_435_456,
        )
        require_int(
            self.max_file_bytes, "max_file_bytes", min_val=1024, max_val=2_147_483_648
        )
        require_int(
            self.max_working_set_bytes,
            "max_working_set_bytes",
            min_val=65536,
            max_val=4_294_967_296,
        )
        require_int(self.chunk_rows, "chunk_rows", min_val=16, max_val=4096)


@dataclass(frozen=True)
class ImageHeaderInfo:
    """Validated image header metadata obtained without full pixel buffer allocation."""

    width: int
    height: int
    format_name: str
    mode: str
    channels: int
    has_alpha: bool
    file_bytes: int
    estimated_rgba_bytes: int


def require_int(
    value: Any,
    name: str,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    """Validate a strict integer (rejecting `bool`, `float`, `NaN`, strings)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise PbrValidationError(
            "invalid_integer",
            f"Parameter '{name}' must be an integer, got {type(value).__name__}.",
        )
    if min_val is not None and value < min_val:
        raise PbrValidationError(
            "out_of_range", f"Parameter '{name}' ({value}) must be >= {min_val}."
        )
    if max_val is not None and value > max_val:
        raise PbrValidationError(
            "out_of_range", f"Parameter '{name}' ({value}) must be <= {max_val}."
        )
    return value


def require_finite_float(
    value: Any,
    name: str,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    """Validate a finite numeric `int` or `float` (rejecting `bool`, `NaN`, `Inf`)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PbrValidationError(
            "invalid_number",
            f"Parameter '{name}' must be a finite number, got {type(value).__name__}.",
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise PbrValidationError(
            "non_finite_number", f"Parameter '{name}' must be finite (got {value})."
        )
    if min_val is not None and fval < min_val:
        raise PbrValidationError(
            "out_of_range", f"Parameter '{name}' ({fval}) must be >= {min_val}."
        )
    if max_val is not None and fval > max_val:
        raise PbrValidationError(
            "out_of_range", f"Parameter '{name}' ({fval}) must be <= {max_val}."
        )
    return fval


def sanitize_identifier(raw: str, label: str = "identifier") -> str:
    """Allow only safe ASCII `[A-Za-z0-9_.-]` identifiers without path separators or `..`."""
    if not isinstance(raw, str):
        raise PbrValidationError("invalid_identifier", f"{label} must be a string.")
    cleaned = raw.strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
    ):
        raise PbrSecurityError(
            "unsafe_identifier",
            f"Unsafe {label} '{raw}': path separators and '..' are prohibited.",
        )
    for ch in cleaned:
        if not (ch.isalnum() or ch in ("_", "-", ".")):
            raise PbrSecurityError(
                "unsafe_identifier", f"Invalid character '{ch}' in {label} '{raw}'."
            )
    return cleaned


def reject_symlinks_in_chain(target: Path, stop_at: Path | None = None) -> None:
    """Reject symlinks at `target` or any ancestor up to `stop_at` (inclusive)."""
    raw_str = str(target)
    if "\x00" in raw_str:
        raise PbrSecurityError("null_byte_path", "Null byte prohibited in file path.")

    stop_resolved = (
        stop_at.resolve() if stop_at is not None and stop_at.exists() else None
    )
    cur = target
    visited: set[str] = set()
    while True:
        key = str(cur)
        if key in visited:
            break
        visited.add(key)
        if cur.is_symlink():
            raise PbrSecurityError(
                "symlink_prohibited",
                f"Symlink detected and rejected for security: '{cur.name}'.",
            )
        if (
            stop_resolved is not None
            and cur.exists()
            and cur.resolve() == stop_resolved
        ):
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def resolve_contained_path(
    base_dir: Path,
    relative_subpath: str | Path,
    must_exist: bool = True,
) -> Path:
    """Resolve `relative_subpath` strictly inside `base_dir`, rejecting traversal and symlinks."""
    if "\x00" in str(relative_subpath):
        raise PbrSecurityError("null_byte_path", "Null byte prohibited in path.")
    reject_symlinks_in_chain(base_dir)
    base_resolved = base_dir.resolve()

    rel_p = Path(relative_subpath)
    if rel_p.is_absolute():
        raise PbrSecurityError(
            "absolute_path_prohibited",
            f"Expected relative path inside '{base_dir.name}', got absolute path '{rel_p.name}'.",
        )
    candidate = base_dir / rel_p
    reject_symlinks_in_chain(candidate, stop_at=base_dir)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base_resolved):
        raise PbrSecurityError(
            "path_traversal_detected",
            f"Path '{relative_subpath}' escapes base directory '{base_dir.name}'.",
        )
    if must_exist and not resolved.is_file():
        raise PbrValidationError(
            "missing_file", f"Required file does not exist: '{rel_p.as_posix()}'."
        )
    return resolved


def prepare_safe_output_dir(
    output_dir: Path,
    source_dirs: list[Path] | tuple[Path, ...] = (),
    overwrite: bool = False,
) -> Path:
    """Ensure `output_dir` has no symlinks, never overlaps `source_dirs`, and protects existing files."""
    reject_symlinks_in_chain(output_dir)
    out_resolved = output_dir.resolve()

    for src in source_dirs:
        src_resolved = src.resolve()
        if (
            out_resolved == src_resolved
            or out_resolved.is_relative_to(src_resolved)
            or src_resolved.is_relative_to(out_resolved)
        ):
            raise PbrSecurityError(
                "overlapping_source_and_output",
                f"Output directory '{output_dir.name}' must be strictly separate from "
                f"source directory '{src.name}' to prevent source mutation.",
            )

    if out_resolved.exists():
        if not out_resolved.is_dir():
            raise PbrValidationError(
                "invalid_output_dir",
                f"Output path exists and is not a directory: '{output_dir.name}'.",
            )
        if any(out_resolved.iterdir()) and not overwrite:
            raise PbrSecurityError(
                "overwrite_prohibited",
                f"Output directory '{output_dir.name}' is non-empty. "
                "Specify a fresh directory or pass --overwrite-output.",
            )
    out_resolved.mkdir(parents=True, exist_ok=True)
    return out_resolved


def compute_sha256(path: Path) -> str:
    reject_symlinks_in_chain(path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_image_header(
    path: Path, budget: MemoryBudget | None = None
) -> ImageHeaderInfo:
    """Validate file size, image header, format, and dimensions BEFORE pixel decoding."""
    active_budget = budget or MemoryBudget()
    active_budget.validate()
    reject_symlinks_in_chain(path)

    if not path.exists():
        raise PbrValidationError(
            "missing_file", f"Texture file not found: '{path.name}'."
        )
    if not path.is_file():
        raise PbrValidationError(
            "invalid_file", f"Path is not a regular file: '{path.name}'."
        )

    file_bytes = path.stat().st_size
    if file_bytes <= 0:
        raise PbrValidationError(
            "corrupted_image", f"Image file is empty (0 bytes): '{path.name}'."
        )
    if file_bytes > active_budget.max_file_bytes:
        raise PbrValidationError(
            "file_size_exceeds_budget",
            f"File '{path.name}' ({file_bytes} B) exceeds max_file_bytes "
            f"({active_budget.max_file_bytes} B).",
        )

    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = active_budget.max_pixels_per_image
    try:
        with Image.open(path) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            mode = img.mode
            has_alpha = mode in ("RGBA", "LA", "PA", "RGBa", "La") or (
                "transparency" in img.info
            )
            channels = len(img.getbands())
    except Image.DecompressionBombError as exc:
        raise PbrValidationError(
            "image_exceeds_pixel_budget",
            f"Image '{path.name}' exceeds max_pixels_per_image "
            f"({active_budget.max_pixels_per_image}): {exc}",
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise PbrValidationError(
            "corrupted_image", f"Cannot read image header for '{path.name}': {exc}"
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = old_max

    if fmt not in SUPPORTED_IMAGE_FORMATS:
        raise PbrValidationError(
            "unsupported_format",
            f"Unsupported image format '{fmt or 'unknown'}' for '{path.name}'.",
        )
    if width <= 0 or height <= 0:
        raise PbrValidationError(
            "invalid_dimensions",
            f"Invalid dimensions {width}x{height} in '{path.name}'.",
        )
    if width > active_budget.max_dimension or height > active_budget.max_dimension:
        raise PbrValidationError(
            "dimension_exceeds_budget",
            f"Image '{path.name}' ({width}x{height}) exceeds max_dimension "
            f"{active_budget.max_dimension}px.",
        )
    if width * height > active_budget.max_pixels_per_image:
        raise PbrValidationError(
            "image_exceeds_pixel_budget",
            f"Image '{path.name}' ({width * height} px) exceeds max_pixels_per_image "
            f"({active_budget.max_pixels_per_image} px).",
        )

    est_rgba = width * height * 4
    if est_rgba > active_budget.max_working_set_bytes:
        raise PbrValidationError(
            "memory_budget_exceeded",
            f"Decoding '{path.name}' requires ~{est_rgba} B, exceeding working-set budget "
            f"{active_budget.max_working_set_bytes} B.",
        )

    return ImageHeaderInfo(
        width=width,
        height=height,
        format_name=fmt,
        mode=mode,
        channels=channels,
        has_alpha=has_alpha,
        file_bytes=file_bytes,
        estimated_rgba_bytes=est_rgba,
    )


def load_image_uint8(
    path: Path,
    target_mode: str | None = None,
    budget: MemoryBudget | None = None,
) -> tuple[NDArray[np.uint8], ImageHeaderInfo]:
    """Safely decode an image after header/budget validation into a compact `uint8` array."""
    header = inspect_image_header(path, budget=budget)
    active_budget = budget or MemoryBudget()
    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = active_budget.max_pixels_per_image
    try:
        with Image.open(path) as img:
            img.load()
            desired = target_mode or ("RGBA" if header.has_alpha else "RGB")
            converted = img.convert(desired)
            arr = np.asarray(converted, dtype=np.uint8).copy()
            return arr, header
    except (
        Image.DecompressionBombError,
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
    ) as exc:
        raise PbrValidationError(
            "corrupted_image", f"Failed to decode pixel data for '{path.name}': {exc}"
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = old_max


def atomic_write_bytes(target: Path, payload: bytes) -> None:
    """Write `payload` to a staging file in `target.parent` and atomically `os.replace`."""
    reject_symlinks_in_chain(target.parent)
    if target.is_symlink():
        raise PbrSecurityError(
            "symlink_prohibited", f"Refusing to overwrite symlink '{target.name}'."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.tmp.", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(target: Path, text: str) -> None:
    atomic_write_bytes(target, text.encode("utf-8"))


def dumps_strict_json(payload: Any) -> str:
    """Serialize `payload` to RFC 8259 JSON, rejecting `NaN` and `Infinity` strictly."""
    try:
        return json.dumps(payload, indent=2, allow_nan=False) + "\n"
    except ValueError as exc:
        raise PbrValidationError(
            "non_finite_json",
            f"JSON serialization rejected non-finite value (NaN/Infinity prohibited): {exc}",
        ) from exc


def atomic_write_json(target: Path, payload: Any) -> None:
    atomic_write_text(target, dumps_strict_json(payload))


def atomic_save_png(target: Path, array_u8: NDArray[np.uint8]) -> None:
    """Save an `L`, `RGB`, or `RGBA` `uint8` array atomically as a lossless PNG."""
    reject_symlinks_in_chain(target.parent)
    if target.is_symlink():
        raise PbrSecurityError(
            "symlink_prohibited", f"Refusing to overwrite symlink '{target.name}'."
        )
    if array_u8.ndim == 2:
        mode = "L"
    elif array_u8.ndim == 3 and array_u8.shape[2] == 3:
        mode = "RGB"
    elif array_u8.ndim == 3 and array_u8.shape[2] == 4:
        mode = "RGBA"
    else:
        raise PbrValidationError(
            "invalid_array_shape", f"Unsupported PNG array shape: {array_u8.shape}."
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.tmp.", dir=str(target.parent)
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        Image.fromarray(array_u8, mode=mode).save(tmp_path, format="PNG")
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def sanitize_display_path(
    target: Path | str | None, relative_root: Path | None = None
) -> str:
    """Normalize paths for reports so local host directories (`/home/...`, `/tmp/...`) never leak."""
    if target is None:
        return ""
    p = Path(target)
    if relative_root is not None:
        try:
            return p.resolve().relative_to(relative_root.resolve()).as_posix()
        except ValueError:
            pass
    return p.name
