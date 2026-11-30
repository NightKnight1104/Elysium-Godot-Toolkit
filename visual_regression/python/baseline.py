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
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from visual_regression.python.metrics import ComparisonThresholds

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
        res = data.get("resolution")
        if not isinstance(res, dict) or "width" not in res or "height" not in res:
            raise BaselineError(
                "corrupted_baseline", "Invalid baseline resolution field."
            )
        sha = str(data["image_sha256"])
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise BaselineError(
                "corrupted_baseline", "Invalid SHA-256 hex digest in metadata."
            )

        return cls(
            baseline_id=sanitize_baseline_id(str(data["baseline_id"])),
            scene_path=str(data["scene_path"]),
            camera_name=str(data["camera_name"]),
            camera_config=(
                dict(data["camera_config"])
                if isinstance(data["camera_config"], dict)
                else {}
            ),
            width=int(res["width"]),
            height=int(res["height"]),
            graphics_profile=str(data["graphics_profile"]),
            seed=int(data["seed"]),
            warmup_frames=int(data.get("warmup_frames", 0)),
            capture_frame=int(data.get("capture_frame", 0)),
            engine_version=str(data["engine_version"]),
            engine_build_hash=str(data["engine_build_hash"]),
            rendering_method=str(data["rendering_method"]),
            rendering_driver=str(data["rendering_driver"]),
            os_name=str(data["os_name"]),
            gpu_or_adapter_name=str(data["gpu_or_adapter_name"]),
            is_software_renderer=bool(data["is_software_renderer"]),
            project_commit_sha=str(data["project_commit_sha"]),
            image_sha256=sha,
            thresholds=ComparisonThresholds.from_dict(
                data["thresholds"] if isinstance(data["thresholds"], dict) else {}
            ),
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
        if not image_path.is_file():
            raise BaselineError(
                "missing_capture", f"Capture image not found: {image_path.name}"
            )
        with Image.open(image_path) as img:
            width, height = img.size
        digest = compute_file_sha256(image_path)
        env = capture_meta.get("environment", {})
        return cls(
            baseline_id=safe_id,
            scene_path=str(capture_meta.get("scene_path", "")),
            camera_name=str(capture_meta.get("camera_name", "default")),
            camera_config=dict(capture_meta.get("camera_config", {})),
            width=width,
            height=height,
            graphics_profile=str(capture_meta.get("graphics_profile", "medium")),
            seed=int(capture_meta.get("seed", 0)),
            warmup_frames=int(capture_meta.get("warmup_frames", 0)),
            capture_frame=int(capture_meta.get("capture_frame", 0)),
            engine_version=str(env.get("engine_version", "unknown")),
            engine_build_hash=str(env.get("engine_build_hash", "unknown")),
            rendering_method=str(env.get("rendering_method", "unknown")),
            rendering_driver=str(env.get("rendering_driver", "unknown")),
            os_name=str(env.get("os_name", "unknown")),
            gpu_or_adapter_name=str(env.get("video_adapter_name", "unknown")),
            is_software_renderer=bool(env.get("is_software_renderer", False)),
            project_commit_sha=project_commit_sha,
            image_sha256=digest,
            thresholds=thresholds or ComparisonThresholds(),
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
    if source_image.resolve() != png_path.resolve():
        shutil.copyfile(source_image, png_path)
    meta_path.write_text(json.dumps(meta.to_dict(), indent=2) + "\n", encoding="utf-8")
    return meta


def load_baseline_metadata(
    baseline_dir: Path, baseline_id: str
) -> tuple[Path, BaselineMetadata]:
    """Load and cryptographically verify a baseline PNG and its `.meta.json`."""
    png_path, meta_path = baseline_paths(baseline_dir, baseline_id)
    if not png_path.is_file() or not meta_path.is_file():
        raise BaselineError(
            "missing_baseline",
            f"Baseline '{baseline_id}' is missing PNG or metadata in '{baseline_dir.name}'.",
        )

    try:
        raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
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
    """Return incompatibility reasons if candidate capture metadata mismatches the baseline."""
    reasons: list[str] = []
    env = candidate_capture_meta.get("environment", {})

    cand_method = str(env.get("rendering_method", ""))
    if cand_method and cand_method != baseline.rendering_method:
        reasons.append(
            f"rendering_method mismatch: baseline='{baseline.rendering_method}' vs "
            f"candidate='{cand_method}'"
        )

    cand_driver = str(env.get("rendering_driver", ""))
    if cand_driver and cand_driver != baseline.rendering_driver:
        reasons.append(
            f"rendering_driver mismatch: baseline='{baseline.rendering_driver}' vs "
            f"candidate='{cand_driver}'"
        )

    cand_profile = str(candidate_capture_meta.get("graphics_profile", ""))
    if cand_profile and cand_profile != baseline.graphics_profile:
        reasons.append(
            f"graphics_profile mismatch: baseline='{baseline.graphics_profile}' vs "
            f"candidate='{cand_profile}'"
        )

    cand_cam = str(candidate_capture_meta.get("camera_name", ""))
    if cand_cam and cand_cam != baseline.camera_name:
        reasons.append(
            f"camera_name mismatch: baseline='{baseline.camera_name}' vs candidate='{cand_cam}'"
        )

    if require_same_adapter_class and "is_software_renderer" in env:
        cand_sw = bool(env["is_software_renderer"])
        if cand_sw != baseline.is_software_renderer:
            reasons.append(
                f"software_renderer mismatch: baseline={baseline.is_software_renderer} vs "
                f"candidate={cand_sw}"
            )

    if require_same_engine_version:
        cand_ver = str(env.get("engine_version", ""))
        if cand_ver and cand_ver != baseline.engine_version:
            reasons.append(
                f"engine_version mismatch: baseline='{baseline.engine_version}' vs "
                f"candidate='{cand_ver}'"
            )

    return reasons
