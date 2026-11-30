"""Objective mathematical image comparison, ROI/PNG masking, and regional tolerances.

Color space & representation:
- Images are evaluated in 8-bit nonlinear display-referred sRGB (`C = 3`) or straight
  unpremultiplied sRGBA (`C = 4`) with channel domain `[0, 255]` (`L = 255.0`).
- If either image carries an alpha channel (or `force_rgba=True`), both images are
  evaluated in 4-channel `RGBA` without premultiplication so alpha regressions are
  measured directly alongside RGB channels.
- Images are never silently resized, cropped, or color-stretched.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, UnidentifiedImageError

DATA_RANGE: float = 255.0
MAX_IMAGE_PIXELS: int = 64_000_000  # ~64 MP upper safety bound (~256 MB RGBA)
# Default peak-memory budget for one comparison (decoded arrays, diffs, float64 SSIM
# planes). Comparisons whose estimate exceeds it are rejected *before* allocation.
DEFAULT_MAX_COMPARISON_BYTES: int = 4 * 1024**3
SSIM_WINDOW_SIZE: int = 11
SSIM_SIGMA: float = 1.5
SSIM_C1: float = (0.01 * DATA_RANGE) ** 2  # 6.5025
SSIM_C2: float = (0.03 * DATA_RANGE) ** 2  # 58.5225


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant '{token}' is not permitted.")


def strict_json_loads(text: str) -> Any:
    """Parse RFC 8259 JSON, rejecting the non-standard NaN/Infinity/-Infinity tokens."""
    return json.loads(text, parse_constant=_reject_json_constant)


def _cfg_error(name: str, expected: str, value: Any) -> ImageComparisonError:
    return ImageComparisonError(
        "invalid_threshold",
        f"'{name}' must be {expected}, got {type(value).__name__} {value!r}.",
    )


def as_json_int(value: Any) -> int | None:
    """Return the integer a JSON number denotes, or None.

    JSON has no int/float distinction and Godot's JSON writer emits integral numbers
    such as `3.0`; those are accepted. Bools, strings and fractional values are not.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def strict_int(value: Any, name: str) -> int:
    """Return `value` as int if it is an integral JSON number (bools are rejected)."""
    out = as_json_int(value)
    if out is None:
        raise _cfg_error(name, "an integer", value)
    return out


def strict_float(value: Any, name: str) -> float:
    """Return `value` as float if it is a finite int/float (bools and strings are rejected)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _cfg_error(name, "a finite number", value)
    out = float(value)
    if not math.isfinite(out):
        raise _cfg_error(name, "a finite number", value)
    return out


def strict_optional_float(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    return None if value is None else strict_float(value, key)


def strict_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise _cfg_error(name, "a JSON boolean", value)
    return value


def _require_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _cfg_error(name, "a JSON object", value)
    return value


def _require_list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise _cfg_error(name, "a JSON array", value)
    return value


def _is_finite_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


class ImageComparisonError(Exception):
    """Raised when comparison inputs, dimensions, or masks are technically invalid."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RectRegion:
    """Axis-aligned pixel rectangle `[x, x + width) x [y, y + height)`."""

    x: int
    y: int
    width: int
    height: int
    name: str = "roi"

    def validate_within(self, image_width: int, image_height: int) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ImageComparisonError(
                "invalid_region_dimensions",
                f"Region '{self.name}' must have positive width and height, "
                f"got {self.width}x{self.height}.",
            )
        if (
            self.x < 0
            or self.y < 0
            or self.x + self.width > image_width
            or self.y + self.height > image_height
        ):
            raise ImageComparisonError(
                "region_out_of_bounds",
                f"Region '{self.name}' ({self.x},{self.y},{self.width}x{self.height}) "
                f"exceeds image bounds {image_width}x{image_height}.",
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RectRegion:
        data = _require_dict(data, "region")
        name = data.get("name", "roi")
        if not isinstance(name, str):
            raise _cfg_error("region.name", "a string", name)
        for key in ("x", "y", "width", "height"):
            if key not in data:
                raise ImageComparisonError(
                    "invalid_threshold", f"Region '{name}' is missing '{key}'."
                )
        return cls(
            name=name,
            x=strict_int(data["x"], f"{name}.x"),
            y=strict_int(data["y"], f"{name}.y"),
            width=strict_int(data["width"], f"{name}.width"),
            height=strict_int(data["height"], f"{name}.height"),
        )


@dataclass(frozen=True)
class RegionTolerance:
    """Regional pixel tolerance override and optional regional pass/fail thresholds."""

    region: RectRegion
    pixel_tolerance: int = 0
    max_changed_pixel_ratio: float | None = None
    max_mae: float | None = None
    max_rmse: float | None = None

    def validate(self, image_width: int, image_height: int) -> None:
        self.region.validate_within(image_width, image_height)
        if isinstance(self.pixel_tolerance, bool) or not isinstance(
            self.pixel_tolerance, int
        ):
            raise ImageComparisonError(
                "invalid_tolerance",
                f"Region '{self.region.name}' pixel_tolerance must be an integer.",
            )
        for field_name, val in (
            ("max_changed_pixel_ratio", self.max_changed_pixel_ratio),
            ("max_mae", self.max_mae),
            ("max_rmse", self.max_rmse),
        ):
            if val is not None and not _is_finite_number(val):
                raise ImageComparisonError(
                    "invalid_tolerance",
                    f"Region '{self.region.name}' {field_name} must be a finite number.",
                )
        if not 0 <= self.pixel_tolerance <= 255:
            raise ImageComparisonError(
                "invalid_tolerance",
                f"Region '{self.region.name}' pixel_tolerance must be in 0..255.",
            )
        if self.max_changed_pixel_ratio is not None and not (
            0.0 <= self.max_changed_pixel_ratio <= 1.0
        ):
            raise ImageComparisonError(
                "invalid_tolerance",
                f"Region '{self.region.name}' max_changed_pixel_ratio must be in 0.0..1.0.",
            )
        if self.max_mae is not None and self.max_mae < 0.0:
            raise ImageComparisonError(
                "invalid_tolerance",
                f"Region '{self.region.name}' max_mae must be non-negative.",
            )
        if self.max_rmse is not None and self.max_rmse < 0.0:
            raise ImageComparisonError(
                "invalid_tolerance",
                f"Region '{self.region.name}' max_rmse must be non-negative.",
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.region.to_dict(),
            "pixel_tolerance": self.pixel_tolerance,
            "max_changed_pixel_ratio": self.max_changed_pixel_ratio,
            "max_mae": self.max_mae,
            "max_rmse": self.max_rmse,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RegionTolerance:
        region = RectRegion.from_dict(data)
        return cls(
            region=region,
            pixel_tolerance=strict_int(
                data.get("pixel_tolerance", 0), f"{region.name}.pixel_tolerance"
            ),
            max_changed_pixel_ratio=strict_optional_float(
                data, "max_changed_pixel_ratio"
            ),
            max_mae=strict_optional_float(data, "max_mae"),
            max_rmse=strict_optional_float(data, "max_rmse"),
        )


@dataclass(frozen=True)
class ComparisonThresholds:
    """Global acceptance criteria for an image comparison."""

    require_exact_match: bool = False
    pixel_tolerance: int = 0
    max_changed_pixel_ratio: float = 0.0
    max_mae: float | None = None
    max_rmse: float | None = None
    min_psnr_db: float | None = None
    min_ssim: float | None = None

    def validate(self) -> None:
        if not isinstance(self.require_exact_match, bool):
            raise ImageComparisonError(
                "invalid_threshold", "require_exact_match must be a boolean."
            )
        if isinstance(self.pixel_tolerance, bool) or not isinstance(
            self.pixel_tolerance, int
        ):
            raise ImageComparisonError(
                "invalid_threshold", "pixel_tolerance must be an integer."
            )
        for field_name, val in (
            ("max_changed_pixel_ratio", self.max_changed_pixel_ratio),
            ("max_mae", self.max_mae),
            ("max_rmse", self.max_rmse),
            ("min_psnr_db", self.min_psnr_db),
            ("min_ssim", self.min_ssim),
        ):
            if val is not None and not _is_finite_number(val):
                raise ImageComparisonError(
                    "invalid_threshold",
                    f"{field_name} must be a finite number, got {val!r}.",
                )
        if not 0 <= self.pixel_tolerance <= 255:
            raise ImageComparisonError(
                "invalid_threshold",
                f"pixel_tolerance must be in 0..255, got {self.pixel_tolerance}.",
            )
        if not 0.0 <= self.max_changed_pixel_ratio <= 1.0:
            raise ImageComparisonError(
                "invalid_threshold",
                f"max_changed_pixel_ratio must be in 0.0..1.0, got {self.max_changed_pixel_ratio}.",
            )
        for field_name, val in (
            ("max_mae", self.max_mae),
            ("max_rmse", self.max_rmse),
            ("min_psnr_db", self.min_psnr_db),
        ):
            if val is not None and (math.isnan(val) or val < 0.0):
                raise ImageComparisonError(
                    "invalid_threshold", f"{field_name} must be finite and >= 0.0."
                )
        if self.min_ssim is not None and (
            math.isnan(self.min_ssim) or not -1.0 <= self.min_ssim <= 1.0
        ):
            raise ImageComparisonError(
                "invalid_threshold", "min_ssim must lie within [-1.0, 1.0]."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "require_exact_match": self.require_exact_match,
            "pixel_tolerance": self.pixel_tolerance,
            "max_changed_pixel_ratio": self.max_changed_pixel_ratio,
            "max_mae": self.max_mae,
            "max_rmse": self.max_rmse,
            "min_psnr_db": self.min_psnr_db,
            "min_ssim": self.min_ssim,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ComparisonThresholds:
        """Parse typed thresholds; bools/strings/NaN/Infinity are rejected, never coerced."""
        data = _require_dict(data, "thresholds")
        out = cls(
            require_exact_match=strict_bool(
                data.get("require_exact_match", False), "require_exact_match"
            ),
            pixel_tolerance=strict_int(
                data.get("pixel_tolerance", 0), "pixel_tolerance"
            ),
            max_changed_pixel_ratio=strict_float(
                data.get("max_changed_pixel_ratio", 0.0), "max_changed_pixel_ratio"
            ),
            max_mae=strict_optional_float(data, "max_mae"),
            max_rmse=strict_optional_float(data, "max_rmse"),
            min_psnr_db=strict_optional_float(data, "min_psnr_db"),
            min_ssim=strict_optional_float(data, "min_ssim"),
        )
        out.validate()
        return out


@dataclass(frozen=True)
class ComparisonConfig:
    """Complete configuration for masked/ROI objective image evaluation."""

    thresholds: ComparisonThresholds = field(default_factory=ComparisonThresholds)
    include_rois: tuple[RectRegion, ...] = ()
    exclude_rois: tuple[RectRegion, ...] = ()
    region_tolerances: tuple[RegionTolerance, ...] = ()
    mask_path: Path | None = None
    compute_ssim: bool = True
    force_rgba: bool = False
    min_active_pixel_ratio: float = 1e-6
    max_comparison_bytes: int = DEFAULT_MAX_COMPARISON_BYTES

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], base_dir: Path | None = None
    ) -> ComparisonConfig:
        data = _require_dict(data, "comparison rules")
        thresholds = ComparisonThresholds.from_dict(data.get("thresholds", data))
        include_rois = tuple(
            RectRegion.from_dict(r)
            for r in _require_list(data.get("include_rois", []), "include_rois")
        )
        exclude_rois = tuple(
            RectRegion.from_dict(r)
            for r in _require_list(data.get("exclude_rois", []), "exclude_rois")
        )
        region_tols = tuple(
            RegionTolerance.from_dict(r)
            for r in _require_list(
                data.get("region_tolerances", []), "region_tolerances"
            )
        )
        raw_mask = data.get("mask_path")
        mask_path: Path | None = None
        if raw_mask is not None:
            mask_path = resolve_contained_mask_path(raw_mask, base_dir)
        min_ratio = strict_float(
            data.get("min_active_pixel_ratio", 1e-6), "min_active_pixel_ratio"
        )
        if not 0.0 < min_ratio <= 1.0:
            raise ImageComparisonError(
                "invalid_threshold",
                f"min_active_pixel_ratio must lie in (0.0, 1.0], got {min_ratio}.",
            )
        budget = strict_int(
            data.get("max_comparison_bytes", DEFAULT_MAX_COMPARISON_BYTES),
            "max_comparison_bytes",
        )
        if budget <= 0:
            raise ImageComparisonError(
                "invalid_threshold", "max_comparison_bytes must be a positive integer."
            )
        return cls(
            thresholds=thresholds,
            include_rois=include_rois,
            exclude_rois=exclude_rois,
            region_tolerances=region_tols,
            mask_path=mask_path,
            compute_ssim=strict_bool(data.get("compute_ssim", True), "compute_ssim"),
            force_rgba=strict_bool(data.get("force_rgba", False), "force_rgba"),
            min_active_pixel_ratio=min_ratio,
            max_comparison_bytes=budget,
        )


def resolve_contained_mask_path(raw_mask: Any, base_dir: Path | None) -> Path:
    """Resolve a rules-file `mask_path` that must stay inside the rules directory.

    Absolute paths, `..` traversal, and symlinks resolving outside `base_dir` are rejected,
    so a shared rules file can never read arbitrary files on the evaluating machine.
    """
    if not isinstance(raw_mask, str) or not raw_mask.strip():
        raise ImageComparisonError(
            "invalid_mask_path", "mask_path must be a non-empty relative string."
        )
    if base_dir is None:
        raise ImageComparisonError(
            "invalid_mask_path",
            "mask_path in comparison rules requires a rules directory to resolve against.",
        )
    candidate = Path(raw_mask)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ImageComparisonError(
            "invalid_mask_path",
            f"mask_path '{raw_mask}' must be relative to the rules file without '..'.",
        )
    root = base_dir.resolve()
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root):
        raise ImageComparisonError(
            "invalid_mask_path",
            f"mask_path '{raw_mask}' resolves outside the rules directory.",
        )
    return resolved


@dataclass(frozen=True)
class ComparisonMetrics:
    """Structured objective comparison result and computed spatial maps."""

    width: int
    height: int
    channels: int
    color_space: str
    has_alpha: bool
    total_pixels: int
    active_pixels: int
    excluded_pixels: int
    active_pixel_ratio: float
    exact_match: bool
    max_channel_diff: int
    changed_pixels: int
    changed_pixel_ratio: float
    mae: float
    mae_normalized: float
    rgb_mae: float
    alpha_mae: float | None
    rmse: float
    rmse_normalized: float
    psnr_db: float | None
    psnr_is_infinite: bool
    ssim: float | None
    ssim_reason: str
    peak_x: int
    peak_y: int
    passed: bool
    failure_reasons: tuple[str, ...]
    region_results: tuple[dict[str, Any], ...]
    mask_summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimensions": {
                "width": self.width,
                "height": self.height,
                "channels": self.channels,
            },
            "color_space": self.color_space,
            "has_alpha": self.has_alpha,
            "coverage": {
                "total_pixels": self.total_pixels,
                "active_pixels": self.active_pixels,
                "excluded_pixels": self.excluded_pixels,
                "active_pixel_ratio": round(self.active_pixel_ratio, 8),
            },
            "exact_match": self.exact_match,
            "max_channel_diff": self.max_channel_diff,
            "changed_pixels": self.changed_pixels,
            "changed_pixel_ratio": round(self.changed_pixel_ratio, 8),
            "mae": round(self.mae, 6),
            "mae_normalized": round(self.mae_normalized, 8),
            "rgb_mae": round(self.rgb_mae, 6),
            "alpha_mae": round(self.alpha_mae, 6)
            if self.alpha_mae is not None
            else None,
            "rmse": round(self.rmse, 6),
            "rmse_normalized": round(self.rmse_normalized, 8),
            "psnr_db": round(self.psnr_db, 4) if self.psnr_db is not None else None,
            "psnr_is_infinite": self.psnr_is_infinite,
            "ssim": round(self.ssim, 6) if self.ssim is not None else None,
            "ssim_reason": self.ssim_reason,
            "peak_difference_pixel": {
                "x": self.peak_x,
                "y": self.peak_y,
                "max_channel_diff": self.max_channel_diff,
            },
            "passed": self.passed,
            "failure_reasons": list(self.failure_reasons),
            "region_results": list(self.region_results),
            "mask_summary": self.mask_summary,
        }


def estimate_comparison_peak_bytes(
    width: int, height: int, channels: int, compute_ssim: bool
) -> int:
    """Conservative estimate of the peak working set of one comparison in bytes.

    Per pixel and channel: two decoded uint8 inputs plus harmonized copies (4 B), int16
    casts and absolute diff (6 B), uint8 diff (1 B), float64 active diffs and squares
    (16 B). Per pixel: masks and tolerance map (~6 B). SSIM processes one channel at a
    time but keeps about twelve float64 planes alive (~96 B per pixel).
    """
    pixels = max(0, width) * max(0, height)
    per_pixel = channels * 27 + 6 + (96 if compute_ssim else 0)
    return pixels * per_pixel


def enforce_comparison_budget(
    width: int, height: int, channels: int, config: ComparisonConfig
) -> None:
    estimate = estimate_comparison_peak_bytes(
        width, height, channels, config.compute_ssim
    )
    if estimate > config.max_comparison_bytes:
        raise ImageComparisonError(
            "memory_budget_exceeded",
            f"Comparing {width}x{height}x{channels} needs about {estimate / 2**20:.0f} MiB, "
            f"above the budget of {config.max_comparison_bytes / 2**20:.0f} MiB. "
            "Raise max_comparison_bytes explicitly or disable SSIM for this comparison.",
        )


def probe_image_header(path: Path) -> tuple[int, int, int]:
    """Return `(width, height, channels)` from the image header without decoding pixels."""
    if not path.exists():
        raise ImageComparisonError(
            "missing_file", f"Image file does not exist: {path.name}"
        )
    if not path.is_file():
        raise ImageComparisonError(
            "invalid_file", f"Path is not a regular file: {path.name}"
        )
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(path) as img:
            width, height = img.size
            channels = 4 if _image_has_transparency(img) else 3
    except Image.DecompressionBombError as exc:
        raise ImageComparisonError("excessive_dimensions", str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise ImageComparisonError(
            "corrupted_image", f"Failed to decode image '{path.name}': {exc}"
        ) from exc
    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        raise ImageComparisonError(
            "excessive_dimensions",
            f"Image dimensions {width}x{height} exceed safety limit ({MAX_IMAGE_PIXELS} px).",
        )
    return width, height, channels


def _image_has_transparency(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (
        "transparency" in img.info
    )


def load_image_array(path: Path) -> tuple[NDArray[np.uint8], bool]:
    """Load an image safely into an 8-bit uint8 RGB or RGBA array without resizing."""
    if not path.exists():
        raise ImageComparisonError(
            "missing_file", f"Image file does not exist: {path.name}"
        )
    if not path.is_file():
        raise ImageComparisonError(
            "invalid_file", f"Path is not a regular file: {path.name}"
        )

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(path) as img:
            width, height = img.size
            # Check the header size *before* decoding pixel data.
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise ImageComparisonError(
                    "excessive_dimensions",
                    f"Image dimensions {width}x{height} exceed safety limit ({MAX_IMAGE_PIXELS} px).",
                )
            img.load()
            has_alpha = _image_has_transparency(img)
            target_mode = "RGBA" if has_alpha else "RGB"
            converted = img.convert(target_mode)
            arr = np.asarray(converted, dtype=np.uint8).copy()
            return arr, has_alpha
    except Image.DecompressionBombError as exc:
        raise ImageComparisonError("excessive_dimensions", str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise ImageComparisonError(
            "corrupted_image", f"Failed to decode image '{path.name}': {exc}"
        ) from exc


def _load_binary_mask(
    mask_path: Path, expected_w: int, expected_h: int
) -> tuple[NDArray[np.bool_], str]:
    """Load a PNG mask where bright opaque pixels (>127) are active and dark/transparent excluded."""
    if not mask_path.is_file():
        raise ImageComparisonError(
            "missing_mask", f"Mask file does not exist: {mask_path.name}"
        )
    raw_bytes = mask_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(mask_path) as m_img:
            m_img.load()
            mw, mh = m_img.size
            if (mw, mh) != (expected_w, expected_h):
                raise ImageComparisonError(
                    "mask_dimension_mismatch",
                    f"Mask dimensions {mw}x{mh} do not match image dimensions "
                    f"{expected_w}x{expected_h}.",
                )
            rgba = np.asarray(m_img.convert("RGBA"), dtype=np.uint8)
            lum = (
                0.299 * rgba[:, :, 0].astype(np.float32)
                + 0.587 * rgba[:, :, 1].astype(np.float32)
                + 0.114 * rgba[:, :, 2].astype(np.float32)
            )
            active = (lum > 127.0) & (rgba[:, :, 3] > 127)
            return active, digest
    except ImageComparisonError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageComparisonError(
            "corrupted_mask", f"Failed to decode mask '{mask_path.name}': {exc}"
        ) from exc


def _gaussian_1d_kernel(
    size: int = SSIM_WINDOW_SIZE, sigma: float = SSIM_SIGMA
) -> NDArray[np.float64]:
    coords = np.arange(size, dtype=np.float64) - (size - 1) / 2.0
    weights = np.exp(-(coords * coords) / (2.0 * sigma * sigma))
    weights /= np.sum(weights)
    return weights


_SSIM_KERNEL_1D: NDArray[np.float64] = _gaussian_1d_kernel()


def _separable_valid_convolve2d(
    plane: NDArray[np.float64], kernel: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Exact valid-region 2D convolution using two O(K * H * W) 1D passes."""
    k = int(kernel.shape[0])
    # Horizontal valid pass via sliding_window_view (zero copy view, dot product over window)
    horiz_windows = np.lib.stride_tricks.sliding_window_view(
        plane, window_shape=k, axis=1
    )
    horiz = np.tensordot(horiz_windows, kernel, axes=([-1], [0]))
    vert_windows = np.lib.stride_tricks.sliding_window_view(
        horiz, window_shape=k, axis=0
    )
    return np.tensordot(vert_windows, kernel, axes=([-1], [0]))


def _fully_active_window_mask(
    active_mask: NDArray[np.bool_], window: int
) -> NDArray[np.bool_]:
    """Valid-region map: True where the `window x window` block is entirely active."""
    height, width = active_mask.shape
    integral = np.zeros((height + 1, width + 1), dtype=np.int64)
    integral[1:, 1:] = np.cumsum(
        np.cumsum(active_mask.astype(np.int64), axis=0), axis=1
    )
    sums = (
        integral[window:, window:]
        - integral[:-window, window:]
        - integral[window:, :-window]
        + integral[:-window, :-window]
    )
    result: NDArray[np.bool_] = sums == window * window
    return result


def compute_ssim_masked(
    ref_arr: NDArray[np.uint8],
    cand_arr: NDArray[np.uint8],
    active_mask: NDArray[np.bool_],
) -> tuple[float | None, str]:
    """Compute Wang et al. (2004) 11x11 Gaussian SSIM averaged over channels and active windows."""
    height, width, channels = ref_arr.shape
    if height < SSIM_WINDOW_SIZE or width < SSIM_WINDOW_SIZE:
        return None, "image_smaller_than_11x11_window"

    # A window contributes only if all of its 11x11 pixels are active. Averaging the map
    # over active *centres* (previous behaviour) let excluded pixels inside the window
    # leak into the score, so masked-out changes could fail or mask a comparison.
    center_mask = _fully_active_window_mask(active_mask, SSIM_WINDOW_SIZE)
    if not np.any(center_mask):
        return None, "no_fully_active_11x11_window"

    channel_scores: list[float] = []
    for ch in range(channels):
        x = ref_arr[:, :, ch].astype(np.float64)
        y = cand_arr[:, :, ch].astype(np.float64)

        mu_x = _separable_valid_convolve2d(x, _SSIM_KERNEL_1D)
        mu_y = _separable_valid_convolve2d(y, _SSIM_KERNEL_1D)

        mu_x_sq = mu_x * mu_x
        mu_y_sq = mu_y * mu_y
        mu_xy = mu_x * mu_y

        sigma_x_sq = np.maximum(
            0.0, _separable_valid_convolve2d(x * x, _SSIM_KERNEL_1D) - mu_x_sq
        )
        sigma_y_sq = np.maximum(
            0.0, _separable_valid_convolve2d(y * y, _SSIM_KERNEL_1D) - mu_y_sq
        )
        sigma_xy = _separable_valid_convolve2d(x * y, _SSIM_KERNEL_1D) - mu_xy

        num = (2.0 * mu_xy + SSIM_C1) * (2.0 * sigma_xy + SSIM_C2)
        den = (mu_x_sq + mu_y_sq + SSIM_C1) * (sigma_x_sq + sigma_y_sq + SSIM_C2)
        ssim_map = num / den
        channel_scores.append(float(np.mean(ssim_map[center_mask])))

    mean_ssim = float(np.mean(channel_scores))
    # Guard tiny floating-point rounding overshoot (e.g., 1.0000000000000002)
    mean_ssim = max(-1.0, min(1.0, mean_ssim))
    return mean_ssim, "ok"


def build_masks_and_tolerances(
    width: int,
    height: int,
    config: ComparisonConfig,
) -> tuple[NDArray[np.bool_], NDArray[np.int16], dict[str, Any]]:
    """Construct active pixel mask and per-pixel channel tolerance map, validating bounds."""
    config.thresholds.validate()
    if config.include_rois:
        active_mask = np.zeros((height, width), dtype=np.bool_)
        for roi in config.include_rois:
            roi.validate_within(width, height)
            active_mask[roi.y : roi.y + roi.height, roi.x : roi.x + roi.width] = True
    else:
        active_mask = np.ones((height, width), dtype=np.bool_)

    for ex in config.exclude_rois:
        ex.validate_within(width, height)
        active_mask[ex.y : ex.y + ex.height, ex.x : ex.x + ex.width] = False

    mask_sha256: str | None = None
    if config.mask_path is not None:
        png_mask, mask_sha256 = _load_binary_mask(config.mask_path, width, height)
        active_mask &= png_mask

    tol_map = np.full(
        (height, width), config.thresholds.pixel_tolerance, dtype=np.int16
    )
    for rt in config.region_tolerances:
        rt.validate(width, height)
        r = rt.region
        tol_map[r.y : r.y + r.height, r.x : r.x + r.width] = rt.pixel_tolerance

    total_px = width * height
    active_px = int(np.count_nonzero(active_mask))
    active_ratio = active_px / float(total_px) if total_px > 0 else 0.0
    if active_px == 0 or active_ratio < config.min_active_pixel_ratio:
        raise ImageComparisonError(
            "empty_active_mask_region",
            f"Masking/ROI configuration excluded {total_px - active_px}/{total_px} pixels "
            f"(active ratio {active_ratio:.6f} < {config.min_active_pixel_ratio:.6f}). "
            "Fully masked images are never classified as passed.",
        )

    summary = {
        "include_rois": [r.to_dict() for r in config.include_rois],
        "exclude_rois": [r.to_dict() for r in config.exclude_rois],
        "region_tolerances": [rt.to_dict() for rt in config.region_tolerances],
        "png_mask_applied": config.mask_path is not None,
        "png_mask_sha256": mask_sha256,
    }
    return active_mask, tol_map, summary


def _harmonize_channels(
    ref_arr: NDArray[np.uint8],
    cand_arr: NDArray[np.uint8],
    has_alpha: bool,
    force_rgba: bool,
) -> tuple[NDArray[np.uint8], NDArray[np.uint8], bool]:
    use_rgba = (
        has_alpha or force_rgba or ref_arr.shape[2] == 4 or cand_arr.shape[2] == 4
    )
    if not use_rgba:
        return ref_arr[:, :, :3], cand_arr[:, :, :3], False

    def _to_rgba(arr: NDArray[np.uint8]) -> NDArray[np.uint8]:
        if arr.shape[2] == 4:
            return arr
        alpha = np.full((arr.shape[0], arr.shape[1], 1), 255, dtype=np.uint8)
        return np.concatenate((arr[:, :, :3], alpha), axis=2)

    return _to_rgba(ref_arr), _to_rgba(cand_arr), True


def compare_image_arrays(
    ref_arr: NDArray[np.uint8],
    cand_arr: NDArray[np.uint8],
    config: ComparisonConfig | None = None,
    has_alpha: bool = False,
) -> tuple[ComparisonMetrics, NDArray[np.uint8], NDArray[np.bool_], NDArray[np.bool_]]:
    """Compare two decoded uint8 arrays and return `(metrics, abs_diff_arr, active_mask, changed_mask)`."""
    cfg = config or ComparisonConfig()
    if ref_arr.ndim != 3 or cand_arr.ndim != 3:
        raise ImageComparisonError(
            "invalid_array", "Expected 3D HxWxC uint8 image arrays."
        )

    h_ref, w_ref, _ = ref_arr.shape
    h_cand, w_cand, _ = cand_arr.shape
    if (w_ref, h_ref) != (w_cand, h_cand):
        raise ImageComparisonError(
            "dimension_mismatch",
            f"Reference resolution {w_ref}x{h_ref} does not match candidate resolution "
            f"{w_cand}x{h_cand}. Automatic scaling is prohibited.",
        )

    ref_eval, cand_eval, eval_alpha = _harmonize_channels(
        ref_arr, cand_arr, has_alpha, cfg.force_rgba
    )
    height, width, channels = ref_eval.shape
    enforce_comparison_budget(width, height, channels, cfg)
    active_mask, tol_map, mask_summary = build_masks_and_tolerances(width, height, cfg)

    abs_diff_i16 = np.abs(ref_eval.astype(np.int16) - cand_eval.astype(np.int16))
    abs_diff_u8 = abs_diff_i16.astype(np.uint8)
    max_ch_diff = np.max(abs_diff_i16, axis=2)

    masked_max_ch = np.where(active_mask, max_ch_diff, -1)
    flat_peak_idx = int(np.argmax(masked_max_ch))
    peak_y, peak_x = divmod(flat_peak_idx, width)
    max_diff_val = max(0, int(masked_max_ch[peak_y, peak_x]))
    exact_match = max_diff_val == 0

    changed_mask = active_mask & (max_ch_diff > tol_map)
    active_px = int(np.count_nonzero(active_mask))
    total_px = width * height
    changed_px = int(np.count_nonzero(changed_mask))
    changed_ratio = changed_px / float(active_px)

    active_diffs = abs_diff_i16[active_mask].astype(np.float64)  # shape (active_px, C)
    mae = float(np.mean(active_diffs))
    rgb_mae = float(np.mean(active_diffs[:, :3]))
    alpha_mae = float(np.mean(active_diffs[:, 3])) if eval_alpha else None
    mse = float(np.mean(active_diffs * active_diffs))
    rmse = math.sqrt(mse)

    if mse == 0.0:
        psnr_db: float | None = None
        psnr_inf = True
    else:
        psnr_db = 10.0 * math.log10((DATA_RANGE * DATA_RANGE) / mse)
        psnr_inf = False

    if cfg.compute_ssim:
        ssim_val, ssim_reason = compute_ssim_masked(ref_eval, cand_eval, active_mask)
    else:
        ssim_val, ssim_reason = None, "ssim_disabled"

    # Evaluate regional tolerances & per-region stats
    region_results: list[dict[str, Any]] = []
    failures: list[str] = []
    for rt in cfg.region_tolerances:
        r = rt.region
        sub_active = active_mask[r.y : r.y + r.height, r.x : r.x + r.width]
        sub_eval_px = int(np.count_nonzero(sub_active))
        if sub_eval_px == 0:
            region_results.append(
                {
                    "name": r.name,
                    "evaluated_pixels": 0,
                    "changed_pixels": 0,
                    "changed_pixel_ratio": 0.0,
                    "mae": 0.0,
                    "rmse": 0.0,
                    "passed": False,
                    "reason": "region_completely_excluded_by_mask",
                }
            )
            failures.append(f"Region '{r.name}' has 0 active pixels after masking.")
            continue

        sub_changed = changed_mask[r.y : r.y + r.height, r.x : r.x + r.width]
        sub_changed_px = int(np.count_nonzero(sub_changed))
        sub_ratio = sub_changed_px / float(sub_eval_px)
        sub_diffs = abs_diff_i16[r.y : r.y + r.height, r.x : r.x + r.width][
            sub_active
        ].astype(np.float64)
        sub_mae = float(np.mean(sub_diffs))
        sub_rmse = math.sqrt(float(np.mean(sub_diffs * sub_diffs)))

        reg_failures: list[str] = []
        if (
            rt.max_changed_pixel_ratio is not None
            and sub_ratio > rt.max_changed_pixel_ratio
        ):
            reg_failures.append(
                f"region '{r.name}' changed_pixel_ratio {sub_ratio:.6f} > "
                f"{rt.max_changed_pixel_ratio:.6f}"
            )
        if rt.max_mae is not None and sub_mae > rt.max_mae:
            reg_failures.append(
                f"region '{r.name}' mae {sub_mae:.4f} > {rt.max_mae:.4f}"
            )
        if rt.max_rmse is not None and sub_rmse > rt.max_rmse:
            reg_failures.append(
                f"region '{r.name}' rmse {sub_rmse:.4f} > {rt.max_rmse:.4f}"
            )

        failures.extend(reg_failures)
        region_results.append(
            {
                "name": r.name,
                "bounds": r.to_dict(),
                "pixel_tolerance": rt.pixel_tolerance,
                "evaluated_pixels": sub_eval_px,
                "changed_pixels": sub_changed_px,
                "changed_pixel_ratio": round(sub_ratio, 8),
                "mae": round(sub_mae, 6),
                "rmse": round(sub_rmse, 6),
                "passed": len(reg_failures) == 0,
                "failure_reasons": reg_failures,
            }
        )

    th = cfg.thresholds
    if th.require_exact_match and not exact_match:
        failures.append(f"exact_match required, but max_channel_diff = {max_diff_val}")
    if changed_ratio > th.max_changed_pixel_ratio:
        failures.append(
            f"changed_pixel_ratio {changed_ratio:.6f} exceeds max {th.max_changed_pixel_ratio:.6f}"
        )
    if th.max_mae is not None and mae > th.max_mae:
        failures.append(f"mae {mae:.4f} exceeds max {th.max_mae:.4f}")
    if th.max_rmse is not None and rmse > th.max_rmse:
        failures.append(f"rmse {rmse:.4f} exceeds max {th.max_rmse:.4f}")
    if th.min_psnr_db is not None and not psnr_inf:
        assert psnr_db is not None
        if psnr_db < th.min_psnr_db:
            failures.append(
                f"psnr_db {psnr_db:.2f} dB below min {th.min_psnr_db:.2f} dB"
            )
    if th.min_ssim is not None:
        if ssim_val is None:
            failures.append(
                f"min_ssim {th.min_ssim:.4f} requested, but SSIM unavailable ({ssim_reason})"
            )
        elif ssim_val < th.min_ssim:
            failures.append(f"ssim {ssim_val:.6f} below min {th.min_ssim:.6f}")

    metrics = ComparisonMetrics(
        width=width,
        height=height,
        channels=channels,
        color_space="sRGBA_uint8" if eval_alpha else "sRGB_uint8",
        has_alpha=eval_alpha,
        total_pixels=total_px,
        active_pixels=active_px,
        excluded_pixels=total_px - active_px,
        active_pixel_ratio=active_px / float(total_px),
        exact_match=exact_match,
        max_channel_diff=max_diff_val,
        changed_pixels=changed_px,
        changed_pixel_ratio=changed_ratio,
        mae=mae,
        mae_normalized=mae / DATA_RANGE,
        rgb_mae=rgb_mae,
        alpha_mae=alpha_mae,
        rmse=rmse,
        rmse_normalized=rmse / DATA_RANGE,
        psnr_db=psnr_db,
        psnr_is_infinite=psnr_inf,
        ssim=ssim_val,
        ssim_reason=ssim_reason,
        peak_x=peak_x,
        peak_y=peak_y,
        passed=len(failures) == 0,
        failure_reasons=tuple(failures),
        region_results=tuple(region_results),
        mask_summary=mask_summary,
    )
    return metrics, abs_diff_u8, active_mask, changed_mask


def compare_image_files(
    reference_path: Path,
    candidate_path: Path,
    config: ComparisonConfig | None = None,
) -> tuple[
    ComparisonMetrics,
    NDArray[np.uint8],
    NDArray[np.uint8],
    NDArray[np.uint8],
    NDArray[np.bool_],
    NDArray[np.bool_],
]:
    """Load and compare two image files, returning metrics and arrays for visualization."""
    cfg = config or ComparisonConfig()
    ref_w, ref_h, ref_c = probe_image_header(reference_path)
    cand_w, cand_h, cand_c = probe_image_header(candidate_path)
    if (ref_w, ref_h) != (cand_w, cand_h):
        raise ImageComparisonError(
            "dimension_mismatch",
            f"Reference resolution {ref_w}x{ref_h} does not match candidate resolution "
            f"{cand_w}x{cand_h}. Automatic scaling is prohibited.",
        )
    channels = 4 if cfg.force_rgba else max(ref_c, cand_c)
    enforce_comparison_budget(ref_w, ref_h, channels, cfg)
    ref_arr, ref_alpha = load_image_array(reference_path)
    cand_arr, cand_alpha = load_image_array(candidate_path)
    has_alpha = ref_alpha or cand_alpha
    metrics, abs_diff_u8, active_mask, changed_mask = compare_image_arrays(
        ref_arr, cand_arr, config=config, has_alpha=has_alpha
    )
    ref_eval, cand_eval, _ = _harmonize_channels(
        ref_arr, cand_arr, has_alpha, bool(config and config.force_rgba)
    )
    return metrics, ref_eval, cand_eval, abs_diff_u8, active_mask, changed_mask
