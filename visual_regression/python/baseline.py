"""Auditable baseline image and metadata management.

Guarantees:
- Every baseline image `<baseline_id>.png` has a paired `<baseline_id>.meta.json`
  containing engine version/build, renderer, driver, OS, GPU/software-renderer flag,
  resolution, camera configuration, graphics profile, commit SHA, RNG seed, SHA-256
  image digest, and comparison thresholds.
- Baselines are NEVER created or overwritten automatically during `compare` or `suite`.
  Overwriting an existing baseline requires explicit `allow_update=True`.
- Clearly separates `missing_baseline`, `corrupted_baseline`, and
  `incompatible_environment` from actual visual regressions.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from visual_regression.python.metrics import (
    ComparisonThresholds,
    ImageComparisonError,
    as_json_int,
    strict_json_loads,
)
from visual_regression.python.runner import validate_renderer_environment

BASELINE_SCHEMA_VERSION: int = 1
REQUIRED_META_KEYS: tuple[str, ...] = (
    "schema_version",
    "baseline_id",
    "scene_path",
    "camera_name",
    "camera_config",
    "resolution",
    "graphics_profile",
    "seed",
    "warmup_frames",
    "capture_frame",
    "engine_version",
    "engine_build_hash",
    "rendering_method",
    "rendering_driver",
    "os_name",
    "gpu_or_adapter_name",
    "is_software_renderer",
    "project_commit_sha",
    "image_sha256",
    "thresholds",
)


class BaselineError(Exception):
    """Structured error distinguishing missing, corrupted, and incompatible baselines."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


def _meta_str(data: dict[str, Any], key: str, category: str, label: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or value.strip() == "unknown":
        raise BaselineError(
            category, f"{label} field '{key}' must be a non-empty, known string."
        )
    return value


def _meta_int(
    data: dict[str, Any], key: str, category: str, label: str, minimum: int = 0
) -> int:
    value = as_json_int(data.get(key))
    if value is None or value < minimum:
        raise BaselineError(
            category, f"{label} field '{key}' must be an integer >= {minimum}."
        )
    return value


def _meta_bool(data: dict[str, Any], key: str, category: str, label: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise BaselineError(category, f"{label} field '{key}' must be a JSON boolean.")
    return value


def _meta_dict(
    data: dict[str, Any], key: str, category: str, label: str
) -> dict[str, Any]:
    value = data.get(key)
    if not isinstance(value, dict) or not value:
        raise BaselineError(
            category, f"{label} field '{key}' must be a non-empty JSON object."
        )
    return dict(value)


def _values_match(a: Any, b: Any) -> bool:
    """Deep equality for capture configuration; floats compare within 1e-4."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=0.0, abs_tol=1e-4)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_values_match(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(
            _values_match(x, y) for x, y in zip(a, b, strict=True)
        )
    return bool(a == b)


def _validate_capture_environment(env: Any, category: str) -> dict[str, Any]:
    """Fail closed unless the capture environment is complete and a real renderer."""
    if not isinstance(env, dict):
        raise BaselineError(category, "Capture metadata has no 'environment' object.")
    for key in (
        "engine_version",
        "engine_build_hash",
        "rendering_method",
        "rendering_driver",
        "os_name",
        "video_adapter_name",
    ):
        _meta_str(env, key, category, "Capture environment")
    _meta_bool(env, "is_software_renderer", category, "Capture environment")
    if _meta_bool(env, "is_headless_or_dummy", category, "Capture environment"):
        raise BaselineError(
            category, "Capture environment is headless/dummy; not a rendered image."
        )
    renderer_errors = validate_renderer_environment(env, str(env["rendering_method"]))
    if renderer_errors:
        raise BaselineError(category, "; ".join(renderer_errors))
    return env


def compute_file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def sanitize_baseline_id(raw_id: str) -> str:
    """Validate and normalize a safe filename stem for baseline entries."""
    cleaned = raw_id.strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise BaselineError(
            "invalid_baseline_id",
            f"Invalid baseline_id '{raw_id}': path separators and '..' are prohibited.",
        )
    for ch in cleaned:
        if not (ch.isalnum() or ch in ("_", "-", ".")):
            raise BaselineError(
                "invalid_baseline_id",
                f"Invalid character '{ch}' in baseline_id '{raw_id}'.",
            )
    return cleaned


@dataclass(frozen=True)
class BaselineMetadata:
    """Complete provenance and threshold record for a reference screenshot."""

    baseline_id: str
    scene_path: str
    camera_name: str
    camera_config: dict[str, Any]
    width: int
    height: int
    graphics_profile: str
    seed: int
    warmup_frames: int
    capture_frame: int
    engine_version: str
    engine_build_hash: str
    rendering_method: str
    rendering_driver: str
    os_name: str
    gpu_or_adapter_name: str
    is_software_renderer: bool
    project_commit_sha: str
    image_sha256: str
    thresholds: ComparisonThresholds
    graphics_profile_settings: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": BASELINE_SCHEMA_VERSION,
            "baseline_id": self.baseline_id,
            "scene_path": self.scene_path,
            "camera_name": self.camera_name,
            "camera_config": self.camera_config,
            "resolution": {"width": self.width, "height": self.height},
            "graphics_profile": self.graphics_profile,
            "seed": self.seed,
            "warmup_frames": self.warmup_frames,
            "capture_frame": self.capture_frame,
            "engine_version": self.engine_version,
            "engine_build_hash": self.engine_build_hash,
            "rendering_method": self.rendering_method,
            "rendering_driver": self.rendering_driver,
            "os_name": self.os_name,
            "gpu_or_adapter_name": self.gpu_or_adapter_name,
            "is_software_renderer": self.is_software_renderer,
            "project_commit_sha": self.project_commit_sha,
            "image_sha256": self.image_sha256,
            "thresholds": self.thresholds.to_dict(),
            "graphics_profile_settings": self.graphics_profile_settings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BaselineMetadata:
        missing = [k for k in REQUIRED_META_KEYS if k not in data]
        if missing:
            raise BaselineError(
                "corrupted_baseline",
                f"Baseline metadata missing required fields: {', '.join(missing)}",
            )
        if data.get("schema_version") != BASELINE_SCHEMA_VERSION:
            raise BaselineError(
                "corrupted_baseline",
                f"Unsupported baseline schema_version: {data.get('schema_version')}",
            )
        cat = "corrupted_baseline"
        label = "Baseline metadata"
        res = data.get("resolution")
        if not isinstance(res, dict):
            raise BaselineError(cat, "Invalid baseline resolution field.")
        width = _meta_int(res, "width", cat, label, minimum=1)
        height = _meta_int(res, "height", cat, label, minimum=1)
        sha = data["image_sha256"]
        if (
            not isinstance(sha, str)
            or len(sha) != 64
            or any(c not in "0123456789abcdef" for c in sha)
        ):
            raise BaselineError(cat, "Invalid SHA-256 hex digest in metadata.")
        raw_id = data["baseline_id"]
        if not isinstance(raw_id, str):
            raise BaselineError(cat, "baseline_id must be a string.")
        raw_th = data["thresholds"]
        if not isinstance(raw_th, dict):
            raise BaselineError(cat, "thresholds must be a JSON object.")
        try:
            thresholds = ComparisonThresholds.from_dict(raw_th)
        except ImageComparisonError as exc:
            raise BaselineError(cat, f"Invalid baseline thresholds: {exc}") from exc
        settings = data.get("graphics_profile_settings")
        if settings is not None and not isinstance(settings, dict):
            raise BaselineError(cat, "graphics_profile_settings must be an object.")
        commit = data["project_commit_sha"]
        if not isinstance(commit, str) or not commit:
            raise BaselineError(cat, "project_commit_sha must be a non-empty string.")

        return cls(
            baseline_id=sanitize_baseline_id(raw_id),
            scene_path=_meta_str(data, "scene_path", cat, label),
            camera_name=_meta_str(data, "camera_name", cat, label),
            camera_config=_meta_dict(data, "camera_config", cat, label),
            width=width,
            height=height,
            graphics_profile=_meta_str(data, "graphics_profile", cat, label),
            seed=_meta_int(data, "seed", cat, label, minimum=-(2**63)),
            warmup_frames=_meta_int(data, "warmup_frames", cat, label),
            capture_frame=_meta_int(data, "capture_frame", cat, label),
            engine_version=_meta_str(data, "engine_version", cat, label),
            engine_build_hash=_meta_str(data, "engine_build_hash", cat, label),
            rendering_method=_meta_str(data, "rendering_method", cat, label),
            rendering_driver=_meta_str(data, "rendering_driver", cat, label),
            os_name=_meta_str(data, "os_name", cat, label),
            gpu_or_adapter_name=_meta_str(data, "gpu_or_adapter_name", cat, label),
            is_software_renderer=_meta_bool(data, "is_software_renderer", cat, label),
            project_commit_sha=commit,
            image_sha256=sha,
            thresholds=thresholds,
            graphics_profile_settings=dict(settings) if settings is not None else None,
        )

    @classmethod
    def from_capture_metadata(
        cls,
        baseline_id: str,
        capture_meta: dict[str, Any],
        image_path: Path,
        project_commit_sha: str = "unknown",
        thresholds: ComparisonThresholds | None = None,
    ) -> BaselineMetadata:
        safe_id = sanitize_baseline_id(baseline_id)
        cat = "incomplete_capture_metadata"
        label = "Capture metadata"
        if not image_path.is_file() or image_path.is_symlink():
            raise BaselineError(
                "missing_capture",
                f"Capture image not found or not a regular file: {image_path.name}",
            )
        env = _validate_capture_environment(capture_meta.get("environment"), cat)
        settings = capture_meta.get("graphics_profile_settings")
        if settings is not None and not isinstance(settings, dict):
            raise BaselineError(cat, "graphics_profile_settings must be an object.")
        with Image.open(image_path) as img:
            width, height = img.size
        res = capture_meta.get("resolution")
        if isinstance(res, dict) and (res.get("width"), res.get("height")) != (
            width,
            height,
        ):
            raise BaselineError(
                cat,
                f"Capture metadata resolution {res.get('width')}x{res.get('height')} "
                f"disagrees with image {width}x{height}.",
            )
        digest = compute_file_sha256(image_path)
        return cls(
            baseline_id=safe_id,
            scene_path=_meta_str(capture_meta, "scene_path", cat, label),
            camera_name=_meta_str(capture_meta, "camera_name", cat, label),
            camera_config=_meta_dict(capture_meta, "camera_config", cat, label),
            width=width,
            height=height,
            graphics_profile=_meta_str(capture_meta, "graphics_profile", cat, label),
            seed=_meta_int(capture_meta, "seed", cat, label, minimum=-(2**63)),
            warmup_frames=_meta_int(capture_meta, "warmup_frames", cat, label),
            capture_frame=_meta_int(capture_meta, "capture_frame", cat, label),
            engine_version=str(env["engine_version"]),
            engine_build_hash=str(env["engine_build_hash"]),
            rendering_method=str(env["rendering_method"]),
            rendering_driver=str(env["rendering_driver"]),
            os_name=str(env["os_name"]),
            gpu_or_adapter_name=str(env["video_adapter_name"]),
            is_software_renderer=bool(env["is_software_renderer"]),
            project_commit_sha=project_commit_sha,
            image_sha256=digest,
            thresholds=thresholds or ComparisonThresholds(),
            graphics_profile_settings=dict(settings) if settings is not None else None,
        )


def baseline_paths(baseline_dir: Path, baseline_id: str) -> tuple[Path, Path]:
    safe_id = sanitize_baseline_id(baseline_id)
    return baseline_dir / f"{safe_id}.png", baseline_dir / f"{safe_id}.meta.json"


def create_or_update_baseline(
    baseline_dir: Path,
    baseline_id: str,
    source_image: Path,
    capture_meta: dict[str, Any],
    project_commit_sha: str = "unknown",
    thresholds: ComparisonThresholds | None = None,
    allow_update: bool = False,
) -> BaselineMetadata:
    """Explicitly register or update a baseline image and its `.meta.json` manifest."""
    png_path, meta_path = baseline_paths(baseline_dir, baseline_id)
    for target in (png_path, meta_path):
        if target.is_symlink():
            raise BaselineError(
                "unsafe_path",
                f"Baseline target '{target.name}' is a symlink; refusing to write through it.",
            )
    if (png_path.exists() or meta_path.exists()) and not allow_update:
        raise BaselineError(
            "overwrite_prohibited",
            f"Baseline '{baseline_id}' already exists in '{baseline_dir.name}'. "
            "Pass explicit update confirmation (--update-existing) to replace it.",
        )

    baseline_dir.mkdir(parents=True, exist_ok=True)
    meta = BaselineMetadata.from_capture_metadata(
        baseline_id=baseline_id,
        capture_meta=capture_meta,
        image_path=source_image,
        project_commit_sha=project_commit_sha,
        thresholds=thresholds,
    )
    meta_bytes = (json.dumps(meta.to_dict(), indent=2) + "\n").encode("utf-8")
    if source_image.resolve() != png_path.resolve():
        _atomic_write_bytes(png_path, source_image.read_bytes())
    _atomic_write_bytes(meta_path, meta_bytes)
    return meta


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    """Write via a temp file in the same directory and os.replace (no partial files).

    os.replace swaps the directory entry, so an existing symlink at `target` is replaced
    rather than followed.
    """
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def load_baseline_metadata(
    baseline_dir: Path, baseline_id: str
) -> tuple[Path, BaselineMetadata]:
    """Load and cryptographically verify a baseline PNG and its `.meta.json`."""
    png_path, meta_path = baseline_paths(baseline_dir, baseline_id)
    if png_path.is_symlink() or meta_path.is_symlink():
        raise BaselineError(
            "corrupted_baseline",
            f"Baseline '{baseline_id}' PNG or metadata is a symlink; baselines must be "
            "regular files inside the baseline directory.",
        )
    if not png_path.is_file() or not meta_path.is_file():
        raise BaselineError(
            "missing_baseline",
            f"Baseline '{baseline_id}' is missing PNG or metadata in '{baseline_dir.name}'.",
        )

    try:
        raw_meta = strict_json_loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise BaselineError(
            "corrupted_baseline",
            f"Failed to parse metadata for baseline '{baseline_id}': {exc}",
        ) from exc

    if not isinstance(raw_meta, dict):
        raise BaselineError(
            "corrupted_baseline",
            f"Baseline '{baseline_id}' metadata is not a JSON object.",
        )

    meta = BaselineMetadata.from_dict(raw_meta)
    if meta.baseline_id != sanitize_baseline_id(baseline_id):
        raise BaselineError(
            "corrupted_baseline",
            f"Metadata file for '{baseline_id}' declares baseline_id '{meta.baseline_id}'.",
        )
    actual_sha = compute_file_sha256(png_path)
    if actual_sha != meta.image_sha256:
        raise BaselineError(
            "corrupted_baseline",
            f"SHA-256 mismatch for baseline '{baseline_id}': expected {meta.image_sha256}, "
            f"found {actual_sha}.",
        )

    try:
        with Image.open(png_path) as img:
            img.load()
            w, h = img.size
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BaselineError(
            "corrupted_baseline", f"Baseline PNG '{png_path.name}' is unreadable: {exc}"
        ) from exc

    if (w, h) != (meta.width, meta.height):
        raise BaselineError(
            "corrupted_baseline",
            f"Baseline '{baseline_id}' PNG dimensions {w}x{h} disagree with metadata "
            f"{meta.width}x{meta.height}.",
        )
    return png_path, meta


def validate_baseline_entry(baseline_dir: Path, baseline_id: str) -> dict[str, Any]:
    """Validate integrity of a single baseline entry and return a status dictionary."""
    try:
        _, meta = load_baseline_metadata(baseline_dir, baseline_id)
        return {
            "baseline_id": baseline_id,
            "status": "valid",
            "rendering_method": meta.rendering_method,
            "engine_version": meta.engine_version,
            "resolution": {"width": meta.width, "height": meta.height},
            "image_sha256": meta.image_sha256,
        }
    except BaselineError as exc:
        return {
            "baseline_id": baseline_id,
            "status": exc.category,
            "error": exc.message,
        }


def verify_environment_compatibility(
    baseline: BaselineMetadata,
    candidate_capture_meta: dict[str, Any],
    require_same_engine_version: bool = False,
    require_same_adapter_class: bool = True,
) -> list[str]:
    """Return incompatibility reasons; missing or malformed candidate fields fail closed.

    Compared: renderer method/driver, software-renderer class, headless/dummy state,
    scene, camera name and configuration, graphics profile and applied settings, RNG
    seed, warmup and capture frame. The visual `variant` is intentionally not compared.
    """
    reasons: list[str] = []
    env = candidate_capture_meta.get("environment")
    if not isinstance(env, dict):
        return ["candidate metadata has no 'environment' object"]

    def check(label: str, cand: Any, base: Any, present: bool) -> None:
        if not present:
            reasons.append(f"candidate metadata is missing '{label}'")
        elif not _values_match(cand, base):
            reasons.append(f"{label} mismatch: baseline={base!r} vs candidate={cand!r}")

    if env.get("is_headless_or_dummy") is not False:
        reasons.append(
            "candidate environment is headless/dummy or does not report "
            "'is_headless_or_dummy': false"
        )
    check(
        "rendering_method",
        env.get("rendering_method"),
        baseline.rendering_method,
        "rendering_method" in env,
    )
    check(
        "rendering_driver",
        env.get("rendering_driver"),
        baseline.rendering_driver,
        "rendering_driver" in env,
    )
    if require_same_adapter_class:
        sw = env.get("is_software_renderer")
        check(
            "is_software_renderer",
            sw,
            baseline.is_software_renderer,
            isinstance(sw, bool),
        )
    for key, base_value in (
        ("scene_path", baseline.scene_path),
        ("camera_name", baseline.camera_name),
        ("camera_config", baseline.camera_config),
        ("graphics_profile", baseline.graphics_profile),
        ("seed", baseline.seed),
        ("warmup_frames", baseline.warmup_frames),
        ("capture_frame", baseline.capture_frame),
    ):
        check(
            key,
            candidate_capture_meta.get(key),
            base_value,
            key in candidate_capture_meta,
        )
    if baseline.graphics_profile_settings is not None:
        check(
            "graphics_profile_settings",
            candidate_capture_meta.get("graphics_profile_settings"),
            baseline.graphics_profile_settings,
            "graphics_profile_settings" in candidate_capture_meta,
        )
    if require_same_engine_version:
        check(
            "engine_version",
            env.get("engine_version"),
            baseline.engine_version,
            "engine_version" in env,
        )
    return reasons
