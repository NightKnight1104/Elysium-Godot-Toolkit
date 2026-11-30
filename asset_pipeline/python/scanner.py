"""Deterministic recursive asset inventory scanner with incremental cache invalidation."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from asset_pipeline import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from asset_pipeline.python.safety import (
    AssetLimitError,
    AssetPipelineError,
    AssetSecurityError,
    AuditLimits,
    atomic_write_json,
    compute_sha256,
    reject_symlinks_in_chain,
)

CATEGORY_BY_EXTENSION: dict[str, str] = {
    ".glb": "model_3d",
    ".gltf": "model_3d",
    ".bin": "gltf_buffer",
    ".png": "texture",
    ".jpg": "texture",
    ".jpeg": "texture",
    ".webp": "texture",
    ".svg": "vector_svg",
    ".tscn": "godot_scene",
    ".scn": "godot_scene_binary",
    ".tres": "godot_resource_text",
    ".res": "godot_resource_binary",
    ".mesh": "godot_resource_binary",
    ".material": "godot_resource_binary",
    ".anim": "godot_resource_binary",
    ".import": "godot_import",
}

IGNORED_METADATA_FILENAMES: frozenset[str] = frozenset(
    {
        "project.godot",
        ".gdignore",
        ".gitignore",
        "provenance_db.json",
        "audit_budgets.json",
        "audit_budgets.toml",
    }
)

DEFAULT_EXCLUDE_GLOBS: tuple[str, ...] = (
    ".godot/**",
    ".git/**",
    "__pycache__/**",
    ".pytest_cache/**",
    "**/.DS_Store",
    "**/*.tmp.*",
    "*.gd",
    "**/*.gd",
    "*.uid",
    "**/*.uid",
    "*.cfg",
    "**/*.cfg",
    "*.md",
    "**/*.md",
    "*.py",
    "**/*.py",
)


@dataclass(frozen=True)
class ScanOptions:
    """Filtering and caching options for `scan_asset_directory`."""

    include_globs: tuple[str, ...] = ()
    exclude_globs: tuple[str, ...] = DEFAULT_EXCLUDE_GLOBS
    respect_gdignore: bool = True
    include_quarantined: bool = False
    compute_pixel_fingerprints: bool = False
    limits: AuditLimits = field(default_factory=AuditLimits)

    def config_digest(self) -> str:
        payload = json.dumps(
            {
                "toolkit_version": TOOLKIT_VERSION,
                "schema_version": REPORT_SCHEMA_VERSION,
                "include_globs": list(self.include_globs),
                "exclude_globs": list(self.exclude_globs),
                "respect_gdignore": self.respect_gdignore,
                "include_quarantined": self.include_quarantined,
                "compute_pixel_fingerprints": self.compute_pixel_fingerprints,
                "limits": self.limits.to_dict(),
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class InventoryEntry:
    """Deterministic inventory record for a single scanned file."""

    relative_path: str
    extension: str
    category: str
    supported: bool
    size_bytes: int
    mtime_ns: int
    sha256: str | None
    read_error: str | None = None
    from_cache: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "extension": self.extension,
            "category": self.category,
            "supported": self.supported,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "read_error": self.read_error,
            "from_cache": self.from_cache,
        }


@dataclass(frozen=True)
class ScanInventoryResult:
    """Deterministic asset inventory, duplicate groups, and excluded path summary."""

    entries: tuple[InventoryEntry, ...]
    excluded_paths: tuple[str, ...]
    duplicate_groups: tuple[dict[str, Any], ...]
    cache_hits: int
    cache_misses: int

    def to_dict(self) -> dict[str, Any]:
        cat_counts: dict[str, int] = {}
        total_bytes = 0
        unsupported_count = 0
        for e in self.entries:
            cat_counts[e.category] = cat_counts.get(e.category, 0) + 1
            total_bytes += e.size_bytes
            if not e.supported:
                unsupported_count += 1
        return {
            "total_files": len(self.entries),
            "total_disk_bytes": total_bytes,
            "unsupported_files": unsupported_count,
            "category_counts": dict(sorted(cat_counts.items())),
            "duplicate_groups": list(self.duplicate_groups),
            "excluded_count": len(self.excluded_paths),
            "excluded_paths": list(self.excluded_paths),
            "cache_stats": {"hits": self.cache_hits, "misses": self.cache_misses},
            "entries": [e.to_dict() for e in self.entries],
        }


def _matches_any_glob(rel_posix: str, patterns: tuple[str, ...]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatchcase(rel_posix, pat) or fnmatch.fnmatchcase(
            Path(rel_posix).name, pat
        ):
            return True
    return False


def _load_incremental_cache(
    cache_path: Path | None, expected_digest: str
) -> dict[str, dict[str, Any]]:
    if cache_path is None or not cache_path.is_file():
        return {}
    if cache_path.is_symlink():
        raise AssetSecurityError(
            "symlink_prohibited", f"Cache file is a symlink: {cache_path.name}"
        )
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict) or raw.get("config_digest") != expected_digest:
        return {}
    files = raw.get("files")
    return dict(files) if isinstance(files, dict) else {}


def _save_incremental_cache(
    cache_path: Path, config_digest: str, entries: list[InventoryEntry]
) -> None:
    files_map: dict[str, Any] = {}
    for e in entries:
        if e.read_error is None and e.sha256 is not None:
            files_map[e.relative_path] = {
                "size_bytes": e.size_bytes,
                "mtime_ns": e.mtime_ns,
                "extension": e.extension,
                "category": e.category,
                "supported": e.supported,
                "sha256": e.sha256,
            }
    atomic_write_json(
        cache_path,
        {
            "schema_version": REPORT_SCHEMA_VERSION,
            "toolkit_version": TOOLKIT_VERSION,
            "config_digest": config_digest,
            "files": files_map,
        },
    )


def scan_asset_directory(
    root_dir: Path,
    options: ScanOptions | None = None,
    cache_path: Path | None = None,
) -> ScanInventoryResult:
    """Recursively scan `root_dir` deterministically, enforcing symlink & recursion bounds."""
    opts = options or ScanOptions()
    opts.limits.validate()
    reject_symlinks_in_chain(root_dir)
    if not root_dir.is_dir():
        raise AssetPipelineError(
            "missing_directory", f"Scan root is not a directory: '{root_dir.name}'."
        )

    root_res = root_dir.resolve()
    cfg_digest = opts.config_digest()
    prev_cache = _load_incremental_cache(cache_path, cfg_digest)

    discovered_files: list[tuple[str, Path]] = []
    excluded_paths: list[str] = []

    def _walk(cur_dir: Path, depth: int) -> None:
        if depth > opts.limits.max_recursion_depth:
            raise AssetLimitError(
                "recursion_depth_exceeded",
                f"Directory nesting depth ({depth}) exceeds max_recursion_depth "
                f"({opts.limits.max_recursion_depth}).",
            )
        try:
            children = sorted(os.scandir(cur_dir), key=lambda d: d.name)
        except OSError as exc:
            raise AssetPipelineError(
                "directory_unreadable", f"Cannot list directory '{cur_dir.name}': {exc}"
            ) from exc

        # Check `.gdignore` unless scanning quarantined fixtures explicitly
        if (
            depth > 0
            and opts.respect_gdignore
            and not opts.include_quarantined
            and any(ch.name == ".gdignore" for ch in children)
        ):
            rel_dir = Path(cur_dir).resolve().relative_to(root_res).as_posix()
            excluded_paths.append(rel_dir + "/**")
            return

        for entry in children:
            p = Path(entry.path)
            if entry.is_symlink():
                raise AssetSecurityError(
                    "symlink_prohibited",
                    f"Symbolic link detected during scan: '{entry.name}'.",
                )
            rel_posix = p.resolve().relative_to(root_res).as_posix()
            if entry.is_dir(follow_symlinks=False):
                if _matches_any_glob(
                    rel_posix + "/", opts.exclude_globs
                ) or _matches_any_glob(rel_posix, opts.exclude_globs):
                    excluded_paths.append(rel_posix + "/**")
                    continue
                if not opts.include_quarantined and entry.name == "quarantined_invalid":
                    excluded_paths.append(rel_posix + "/**")
                    continue
                _walk(p, depth + 1)
            elif entry.is_file(follow_symlinks=False):
                if entry.name in IGNORED_METADATA_FILENAMES:
                    continue
                if _matches_any_glob(rel_posix, opts.exclude_globs):
                    excluded_paths.append(rel_posix)
                    continue
                if opts.include_globs and not _matches_any_glob(
                    rel_posix, opts.include_globs
                ):
                    excluded_paths.append(rel_posix)
                    continue
                discovered_files.append((rel_posix, p))
                if len(discovered_files) > opts.limits.max_scanned_files:
                    raise AssetLimitError(
                        "max_scanned_files_exceeded",
                        f"Asset count exceeds max_scanned_files ({opts.limits.max_scanned_files}).",
                    )

    _walk(root_res, 0)
    discovered_files.sort(key=lambda pair: pair[0])

    entries: list[InventoryEntry] = []
    cache_hits = 0
    cache_misses = 0

    for rel_posix, fpath in discovered_files:
        ext = fpath.suffix.lower()
        cat = CATEGORY_BY_EXTENSION.get(ext, "unsupported")
        supported = cat != "unsupported"
        try:
            st = fpath.stat()
            size_b = st.st_size
            mtime_ns = st.st_mtime_ns
        except OSError as exc:
            entries.append(
                InventoryEntry(
                    relative_path=rel_posix,
                    extension=ext,
                    category=cat,
                    supported=supported,
                    size_bytes=0,
                    mtime_ns=0,
                    sha256=None,
                    read_error=str(exc),
                )
            )
            continue

        cached = prev_cache.get(rel_posix)
        if (
            isinstance(cached, dict)
            and cached.get("size_bytes") == size_b
            and cached.get("mtime_ns") == mtime_ns
            and isinstance(cached.get("sha256"), str)
        ):
            cache_hits += 1
            entries.append(
                InventoryEntry(
                    relative_path=rel_posix,
                    extension=ext,
                    category=cat,
                    supported=supported,
                    size_bytes=size_b,
                    mtime_ns=mtime_ns,
                    sha256=str(cached["sha256"]),
                    read_error=None,
                    from_cache=True,
                )
            )
            continue

        cache_misses += 1
        try:
            digest = compute_sha256(fpath, max_bytes=opts.limits.max_file_bytes)
            entries.append(
                InventoryEntry(
                    relative_path=rel_posix,
                    extension=ext,
                    category=cat,
                    supported=supported,
                    size_bytes=size_b,
                    mtime_ns=mtime_ns,
                    sha256=digest,
                    read_error=None,
                    from_cache=False,
                )
            )
        except AssetLimitError:
            raise
        except (OSError, AssetPipelineError) as exc:
            entries.append(
                InventoryEntry(
                    relative_path=rel_posix,
                    extension=ext,
                    category=cat,
                    supported=supported,
                    size_bytes=size_b,
                    mtime_ns=mtime_ns,
                    sha256=None,
                    read_error=str(exc),
                )
            )

    if cache_path is not None:
        _save_incremental_cache(cache_path, cfg_digest, entries)

    # Identify exact byte-identical duplicate groups (excluding 0-byte files)
    by_sha: dict[str, list[InventoryEntry]] = {}
    for e in entries:
        if e.sha256 is not None and e.size_bytes > 0:
            by_sha.setdefault(e.sha256, []).append(e)

    dup_groups: list[dict[str, Any]] = []
    for sha, group in sorted(by_sha.items(), key=lambda kv: kv[1][0].relative_path):
        if len(group) > 1:
            paths = sorted(item.relative_path for item in group)
            wasted = group[0].size_bytes * (len(group) - 1)
            dup_groups.append(
                {
                    "sha256": sha,
                    "size_bytes_each": group[0].size_bytes,
                    "reclaimable_disk_bytes": wasted,
                    "files": paths,
                }
            )

    return ScanInventoryResult(
        entries=tuple(entries),
        excluded_paths=tuple(sorted(set(excluded_paths))),
        duplicate_groups=tuple(dup_groups),
        cache_hits=cache_hits,
        cache_misses=cache_misses,
    )
