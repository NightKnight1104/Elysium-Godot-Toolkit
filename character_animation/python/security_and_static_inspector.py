"""Pure-Python static character/skeleton/animation inspector & untrusted-input security guards.

CRITICAL SECURITY INVARIANT:
Static operations (`inspect_project_statically`, `validate_project_statically`, `parse_safe_json_bytes`,
`parse_safe_xml_bytes`) NEVER launch a Godot binary and NEVER evaluate untrusted GDScript,
`project.godot` Autoloads, `@tool` EditorPlugins, or `static func _static_init()` blocks.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from character_animation import REPORT_SCHEMA_VERSION, TOOLKIT_NAME, TOOLKIT_VERSION

_UTC = getattr(datetime, "UTC", datetime.timezone.utc)  # noqa: UP017

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}$")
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
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

CORE_HUMANOID_BONES: tuple[str, ...] = (
    "Hips",
    "Spine",
    "Chest",
    "Neck",
    "Head",
    "LeftUpperArm",
    "LeftLowerArm",
    "LeftHand",
    "RightUpperArm",
    "RightLowerArm",
    "RightHand",
    "LeftUpperLeg",
    "LeftLowerLeg",
    "LeftFoot",
    "RightUpperLeg",
    "RightLowerLeg",
    "RightFoot",
)

VALIDATION_PROFILES: dict[str, dict[str, Any]] = {
    "strict": {
        "max_bones": 128,
        "max_tracks_per_clip": 96,
        "max_keyframes_per_clip": 4000,
        "require_humanoid_core": True,
        "fail_on_warnings": True,
    },
    "standard": {
        "max_bones": 256,
        "max_tracks_per_clip": 160,
        "max_keyframes_per_clip": 10000,
        "require_humanoid_core": False,
        "fail_on_warnings": False,
    },
    "mobile_budget": {
        "max_bones": 64,
        "max_tracks_per_clip": 64,
        "max_keyframes_per_clip": 2000,
        "require_humanoid_core": False,
        "fail_on_warnings": False,
    },
}

_TSCN_NODE_RE = re.compile(r"^\[node\s+([^\]]+)\]\s*$")
_TSCN_SUBRES_RE = re.compile(r"^\[sub_resource\s+([^\]]+)\]\s*$")
_ATTR_PAIR_RE = re.compile(r'([A-Za-z0-9_/]+)\s*=\s*("[^"]*"|\S+)')
_BONE_NAME_PROP_RE = re.compile(r'^bones/(\d+)/name\s*=\s*"([^"]*)"')
_BONE_PARENT_PROP_RE = re.compile(r"^bones/(\d+)/parent\s*=\s*(-?\d+)")
_BONE_SCALE_PROP_RE = re.compile(
    r"^bones/(\d+)/scale\s*=\s*Vector3\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)"
)
_ANIM_LEN_RE = re.compile(r"^length\s*=\s*([0-9eE.+-]+)")
_ANIM_LOOP_RE = re.compile(r"^loop_mode\s*=\s*(\d+)")
_TRACK_PATH_RE = re.compile(r'^tracks/(\d+)/path\s*=\s*NodePath\("([^"]*)"\)')
_BLENDSHAPE_KEY_RE = re.compile(r"^blend_shapes/([A-Za-z0-9_.-]+)\s*=\s*([0-9eE.+-]+)")


class CharacterToolkitError(Exception):
    """Structured error carrying a machine-readable `code`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class CharacterSecurityError(CharacterToolkitError):
    """Raised on unauthorized Godot execution, traversal, symlinks, XXE, or reserved names."""


class CharacterLimitError(CharacterToolkitError):
    """Raised when untrusted input exceeds configured byte, depth, or file count bounds."""


@dataclass(frozen=True)
class CharacterToolkitLimits:
    max_file_bytes: int = 8 * 1024 * 1024  # 8 MiB
    max_xml_bytes: int = 8 * 1024 * 1024
    max_json_depth: int = 28
    max_files_scanned: int = 2_000
    max_process_timeout_sec: float = 120.0

    def validate(self) -> None:
        require_int_bounds(
            self.max_file_bytes, "max_file_bytes", 1024, 64 * 1024 * 1024
        )
        require_int_bounds(self.max_xml_bytes, "max_xml_bytes", 1024, 64 * 1024 * 1024)
        require_int_bounds(self.max_json_depth, "max_json_depth", 4, 128)
        require_int_bounds(self.max_files_scanned, "max_files_scanned", 1, 50_000)
        require_finite_float(
            self.max_process_timeout_sec, "max_process_timeout_sec", 0.5, 3600.0
        )


def utc_iso_now() -> str:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch is not None:
        try:
            dt = datetime.datetime.fromtimestamp(int(epoch), tz=_UTC)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OSError):
            pass
    return datetime.datetime.now(tz=_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def require_int_bounds(val: Any, field: str, lo: int, hi: int) -> int:
    if isinstance(val, float) and math.isfinite(val) and val.is_integer():
        val = int(val)
    if isinstance(val, bool) or not isinstance(val, int):
        raise CharacterToolkitError(
            "invalid_integer",
            f"'{field}' must be an integer, got {type(val).__name__}.",
        )
    if val < lo or val > hi:
        raise CharacterLimitError(
            "integer_out_of_bounds", f"'{field}' ({val}) outside [{lo}, {hi}]."
        )
    return val


def require_finite_float(
    val: Any, field: str, lo: float | None = None, hi: float | None = None
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise CharacterToolkitError(
            "invalid_number", f"'{field}' must be numeric, got {type(val).__name__}."
        )
    f = float(val)
    if not math.isfinite(f):
        raise CharacterToolkitError(
            "non_finite_number", f"'{field}' must be finite (NaN/Infinity prohibited)."
        )
    if lo is not None and f < lo:
        raise CharacterLimitError("number_below_min", f"'{field}' ({f}) < {lo}.")
    if hi is not None and f > hi:
        raise CharacterLimitError("number_above_max", f"'{field}' ({f}) > {hi}.")
    return f


def validate_safe_token(raw: Any, field: str = "token") -> str:
    if not isinstance(raw, str) or not raw:
        raise CharacterSecurityError(
            "invalid_token", f"'{field}' must be a non-empty string."
        )
    if "\x00" in raw or "\\" in raw or ".." in raw or raw.startswith("/"):
        raise CharacterSecurityError(
            "unsafe_token",
            f"'{field}' contains traversal, NUL, or absolute path syntax.",
        )
    for seg in raw.split("/"):
        if not seg:
            continue
        stem = seg.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES or seg.endswith((".", " ")):
            raise CharacterSecurityError(
                "windows_reserved_name",
                f"'{field}' uses unsafe or Windows reserved name '{seg}'.",
            )
    if not _SAFE_ID_RE.match(raw):
        raise CharacterSecurityError(
            "invalid_token_format", f"'{field}' ('{raw}') violates identifier syntax."
        )
    return raw


def reject_symlinks_within_root(root_dir: Path, target_path: Path) -> None:
    """Reject symlinks on `root_dir` and any path segment inside `root_dir`.

    Tolerates OS-managed symlinks above `root_dir` (such as `/var -> /private/var`).
    """
    if root_dir.is_symlink():
        raise CharacterSecurityError(
            "symlink_prohibited",
            f"Workspace root '{root_dir.name}' must not be a symlink.",
        )
    resolved_root = root_dir.resolve()
    try:
        rel_parts = target_path.relative_to(root_dir).parts
    except ValueError:
        try:
            rel_parts = target_path.relative_to(resolved_root).parts
            root_dir = resolved_root
        except ValueError as exc:
            raise CharacterSecurityError(
                "path_escape_prohibited", "Target path escapes workspace root."
            ) from exc

    cur = root_dir
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink():
            raise CharacterSecurityError(
                "symlink_prohibited",
                f"Symbolic link '{part}' is prohibited inside scanned workspace.",
            )


def resolve_contained_path(root_dir: Path, rel_path: str) -> Path:
    if not rel_path or "\x00" in rel_path:
        raise CharacterSecurityError(
            "invalid_path", "Empty or NUL-containing relative path."
        )
    p_obj = Path(rel_path)
    if p_obj.is_absolute() or (len(rel_path) >= 2 and rel_path[1] == ":"):
        raise CharacterSecurityError(
            "absolute_path_prohibited", "Absolute paths prohibited."
        )
    for part in p_obj.parts:
        if part in ("", ".", ".."):
            raise CharacterSecurityError(
                "path_traversal_prohibited", f"Traversal component '{part}' prohibited."
            )
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES or part.endswith((".", " ")):
            raise CharacterSecurityError(
                "windows_reserved_name", f"Reserved or unsafe path segment '{part}'."
            )
    candidate = root_dir / p_obj
    reject_symlinks_within_root(root_dir, candidate)
    if not candidate.resolve().is_relative_to(root_dir.resolve()):
        raise CharacterSecurityError(
            "path_escape_prohibited", "Path escapes root directory."
        )
    return candidate.resolve()


def parse_safe_json_bytes(
    raw: bytes, *, max_bytes: int, max_depth: int = 28
) -> dict[str, Any]:
    if not raw:
        raise CharacterToolkitError("empty_json", "JSON input is empty.")
    if len(raw) > max_bytes:
        raise CharacterLimitError(
            "json_size_exceeded",
            f"JSON size ({len(raw)} B) exceeds limit ({max_bytes} B).",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CharacterToolkitError("invalid_utf8", "Invalid UTF-8 in JSON.") from exc

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise CharacterToolkitError(
                    "duplicate_json_key", f"Duplicate JSON key '{k}'."
                )
            out[k] = v
        return out

    def _no_nan(tok: str) -> Any:
        raise CharacterToolkitError(
            "non_finite_number", f"Non-finite JSON constant '{tok}' prohibited."
        )

    try:
        doc = json.loads(text, object_pairs_hook=_no_dups, parse_constant=_no_nan)
    except CharacterToolkitError:
        raise
    except json.JSONDecodeError as exc:
        raise CharacterToolkitError(
            "corrupted_json", f"Malformed JSON at line {exc.lineno}: {exc.msg}"
        ) from exc

    if not isinstance(doc, dict):
        raise CharacterToolkitError("invalid_json_root", "JSON root must be an object.")
    _check_json_depth(doc, 0, max_depth)
    return doc


def _check_json_depth(node: Any, depth: int, max_depth: int) -> None:
    if depth > max_depth:
        raise CharacterLimitError(
            "json_depth_exceeded", f"JSON depth exceeds max_depth ({max_depth})."
        )
    if isinstance(node, float) and not math.isfinite(node):
        raise CharacterToolkitError("non_finite_number", "Non-finite float prohibited.")
    if isinstance(node, dict):
        for v in node.values():
            _check_json_depth(v, depth + 1, max_depth)
    elif isinstance(node, list):
        for item in node:
            _check_json_depth(item, depth + 1, max_depth)


def parse_safe_xml_bytes(raw: bytes, *, max_bytes: int) -> ET.Element:
    """Parse XML after scanning the ENTIRE UTF-8 document for `<!DOCTYPE` / `<!ENTITY`."""
    if not raw:
        raise CharacterToolkitError("empty_xml", "XML payload is empty.")
    if len(raw) > max_bytes:
        raise CharacterLimitError(
            "xml_size_exceeded",
            f"XML size ({len(raw)} B) exceeds limit ({max_bytes} B).",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CharacterToolkitError("invalid_utf8", "Invalid UTF-8 in XML.") from exc
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise CharacterSecurityError(
            "xml_dtd_or_xxe_prohibited",
            "XML DOCTYPE and ENTITY declarations are strictly prohibited.",
        )
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise CharacterToolkitError(
            "corrupted_xml", f"Invalid XML syntax: {exc}"
        ) from exc


def sanitize_csv_cell(value: Any) -> str:
    if value is None:
        return ""
    s = str(value)
    stripped = s.lstrip(" ")
    if stripped and stripped[0] in _CSV_FORMULA_PREFIXES:
        return "'" + s
    return s


def escape_html(value: Any) -> str:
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


def inspect_project_statically(
    target_path: Path,
    *,
    limits: CharacterToolkitLimits | None = None,
) -> dict[str, Any]:
    """Statically inspect `.tscn`, `.tres`, and `.gltf` character/animation files without Godot."""
    lim = limits or CharacterToolkitLimits()
    lim.validate()
    if target_path.is_symlink():
        raise CharacterSecurityError(
            "symlink_prohibited", "Inspected target path must not be a symbolic link."
        )
    if not target_path.exists():
        raise CharacterToolkitError(
            "missing_path", f"Path '{target_path}' does not exist."
        )

    root_dir = target_path if target_path.is_dir() else target_path.parent
    files: list[Path] = []
    if target_path.is_file():
        files = [target_path]
    else:
        for p in sorted(target_path.rglob("*")):
            if p.name.startswith(".godot"):
                continue
            if ".godot" in p.parts:
                continue
            reject_symlinks_within_root(root_dir, p)
            if p.is_file() and p.suffix.lower() in (".tscn", ".tres", ".gltf"):
                files.append(p)
                if len(files) > lim.max_files_scanned:
                    raise CharacterLimitError(
                        "max_files_exceeded",
                        f"Exceeded max_files_scanned ({lim.max_files_scanned}).",
                    )

    skeletons: list[dict[str, Any]] = []
    animations: list[dict[str, Any]] = []
    anim_trees: list[dict[str, Any]] = []
    blend_shape_meshes: list[dict[str, Any]] = []
    parse_diagnostics: list[dict[str, Any]] = []

    for fp in files:
        rel = fp.relative_to(root_dir).as_posix() if target_path.is_dir() else fp.name
        raw = fp.read_bytes()
        if len(raw) > lim.max_file_bytes:
            parse_diagnostics.append(
                {
                    "code": "file_size_exceeded",
                    "severity": "ERROR",
                    "source_file": rel,
                    "message": f"File size ({len(raw)} B) exceeds {lim.max_file_bytes} B.",
                    "recommendation": "Split oversized embedded resources or raise max_file_bytes.",
                }
            )
            continue
        suffix = fp.suffix.lower()
        if suffix in (".tscn", ".tres"):
            _inspect_godot_text_resource(
                raw,
                rel,
                skeletons,
                animations,
                anim_trees,
                blend_shape_meshes,
                parse_diagnostics,
            )
        elif suffix == ".gltf":
            _inspect_gltf_json_statically(
                raw,
                rel,
                lim,
                skeletons,
                animations,
                blend_shape_meshes,
                parse_diagnostics,
            )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit": TOOLKIT_NAME,
        "toolkit_version": TOOLKIT_VERSION,
        "generated_utc": utc_iso_now(),
        "execution_mode": "static_pure_python",
        "scanned_file_count": len(files),
        "skeletons": skeletons,
        "animations": animations,
        "animation_trees": anim_trees,
        "blend_shape_meshes": blend_shape_meshes,
        "parse_diagnostics": parse_diagnostics,
    }


def validate_project_statically(
    target_path: Path,
    *,
    profile_name: str = "standard",
    limits: CharacterToolkitLimits | None = None,
) -> dict[str, Any]:
    """Run static skeleton, animation, and AnimationTree validation rules without Godot."""
    if profile_name not in VALIDATION_PROFILES:
        raise CharacterToolkitError(
            "unknown_validation_profile",
            f"Unknown validation profile '{profile_name}'. Expected one of {sorted(VALIDATION_PROFILES)}.",
        )
    prof = VALIDATION_PROFILES[profile_name]
    inspected = inspect_project_statically(target_path, limits=limits)
    diagnostics: list[dict[str, Any]] = list(inspected["parse_diagnostics"])

    for skel in inspected["skeletons"]:
        _validate_static_skeleton(skel, prof, diagnostics)
    for anim in inspected["animations"]:
        _validate_static_animation(anim, prof, diagnostics)
    for atree in inspected["animation_trees"]:
        _validate_static_anim_tree(atree, diagnostics)

    err_cnt = sum(1 for d in diagnostics if d["severity"] == "ERROR")
    warn_cnt = sum(1 for d in diagnostics if d["severity"] == "WARNING")
    passed = err_cnt == 0 and (not prof["fail_on_warnings"] or warn_cnt == 0)

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit": TOOLKIT_NAME,
        "toolkit_version": TOOLKIT_VERSION,
        "generated_utc": utc_iso_now(),
        "execution_mode": "static_pure_python",
        "validation_profile": profile_name,
        "passed": passed,
        "error_count": err_cnt,
        "warning_count": warn_cnt,
        "summary": {
            "scanned_files": inspected["scanned_file_count"],
            "skeleton_count": len(inspected["skeletons"]),
            "animation_count": len(inspected["animations"]),
            "animation_tree_count": len(inspected["animation_trees"]),
            "blend_shape_mesh_count": len(inspected["blend_shape_meshes"]),
        },
        "diagnostics": diagnostics,
        "inspection": inspected,
    }


def _inspect_godot_text_resource(
    raw: bytes,
    rel: str,
    skeletons: list[dict[str, Any]],
    animations: list[dict[str, Any]],
    anim_trees: list[dict[str, Any]],
    blend_meshes: list[dict[str, Any]],
    diags: list[dict[str, Any]],
) -> None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        diags.append(
            {
                "code": "invalid_utf8",
                "severity": "ERROR",
                "source_file": rel,
                "message": "Text resource contains invalid UTF-8 bytes.",
                "recommendation": "Re-save the .tscn/.tres file as valid UTF-8.",
            }
        )
        return

    lines = text.splitlines()
    if not lines or not (
        lines[0].startswith("[gd_scene") or lines[0].startswith("[gd_resource")
    ):
        diags.append(
            {
                "code": "malformed_godot_resource_header",
                "severity": "ERROR",
                "source_file": rel,
                "message": "Missing [gd_scene] or [gd_resource] header.",
                "recommendation": "Verify file is a valid Godot 4 text scene or resource.",
            }
        )
        return

    cur_kind = ""
    cur_header: dict[str, str] = {}
    cur_lines: list[str] = []

    def _flush_section() -> None:
        if not cur_kind:
            return
        if cur_kind == "node":
            ntype = cur_header.get("type", "").strip('"')
            nname = cur_header.get("name", "unnamed").strip('"')
            if ntype == "Skeleton3D":
                skeletons.append(_extract_tscn_skeleton(rel, nname, cur_lines))
            elif ntype == "AnimationTree":
                anim_trees.append(_extract_tscn_anim_tree(rel, nname, cur_lines))
            elif ntype == "MeshInstance3D":
                bm = _extract_tscn_blendshapes(rel, nname, cur_lines)
                if bm["blend_shape_names"]:
                    blend_meshes.append(bm)
        elif cur_kind == "sub_resource":
            stype = cur_header.get("type", "").strip('"')
            sid = cur_header.get("id", "sub").strip('"')
            if stype == "Animation":
                animations.append(_extract_tscn_animation(rel, sid, cur_lines))

    for ln in lines[1:]:
        m_node = _TSCN_NODE_RE.match(ln)
        m_sub = _TSCN_SUBRES_RE.match(ln)
        if m_node:
            _flush_section()
            cur_kind = "node"
            cur_header = dict(_ATTR_PAIR_RE.findall(m_node.group(1)))
            cur_lines = []
        elif m_sub:
            _flush_section()
            cur_kind = "sub_resource"
            cur_header = dict(_ATTR_PAIR_RE.findall(m_sub.group(1)))
            cur_lines = []
        elif ln.startswith("["):
            _flush_section()
            cur_kind = ""
            cur_header = {}
            cur_lines = []
        elif cur_kind:
            cur_lines.append(ln)
    _flush_section()


def _extract_tscn_skeleton(
    rel: str, node_name: str, body_lines: list[str]
) -> dict[str, Any]:
    names_by_idx: dict[int, str] = {}
    parents_by_idx: dict[int, int] = {}
    scales_by_idx: dict[int, list[float]] = {}
    for ln in body_lines:
        s = ln.strip()
        m_n = _BONE_NAME_PROP_RE.match(s)
        if m_n:
            names_by_idx[int(m_n.group(1))] = m_n.group(2)
            continue
        m_p = _BONE_PARENT_PROP_RE.match(s)
        if m_p:
            parents_by_idx[int(m_p.group(1))] = int(m_p.group(2))
            continue
        m_sc = _BONE_SCALE_PROP_RE.match(s)
        if m_sc:
            try:
                scales_by_idx[int(m_sc.group(1))] = [
                    float(m_sc.group(2)),
                    float(m_sc.group(3)),
                    float(m_sc.group(4)),
                ]
            except ValueError:
                scales_by_idx[int(m_sc.group(1))] = [float("nan"), 1.0, 1.0]

    all_indices = sorted(set(names_by_idx) | set(parents_by_idx) | set(scales_by_idx))
    bones: list[dict[str, Any]] = []
    for idx in all_indices:
        bones.append(
            {
                "index": idx,
                "name": names_by_idx.get(idx, ""),
                "parent": parents_by_idx.get(idx, -1),
                "scale": scales_by_idx.get(idx, [1.0, 1.0, 1.0]),
            }
        )
    return {
        "source_file": rel,
        "skeleton_name": node_name,
        "bone_count": len(bones),
        "bones": bones,
    }


def _extract_tscn_animation(
    rel: str, sub_id: str, body_lines: list[str]
) -> dict[str, Any]:
    length = 1.0
    loop_mode = 0
    track_paths: list[str] = []
    for ln in body_lines:
        s = ln.strip()
        m_l = _ANIM_LEN_RE.match(s)
        if m_l:
            try:
                length = float(m_l.group(1))
            except ValueError:
                length = -1.0
            continue
        m_lp = _ANIM_LOOP_RE.match(s)
        if m_lp:
            loop_mode = int(m_lp.group(1))
            continue
        m_tp = _TRACK_PATH_RE.match(s)
        if m_tp:
            track_paths.append(m_tp.group(2))
    return {
        "source_file": rel,
        "animation_id": sub_id,
        "length_sec": length,
        "loop_mode": loop_mode,
        "track_count": len(track_paths),
        "track_paths": track_paths,
    }


def _extract_tscn_anim_tree(
    rel: str, node_name: str, body_lines: list[str]
) -> dict[str, Any]:
    has_tree_root = False
    anim_player_path = ""
    root_motion_track = ""
    for ln in body_lines:
        s = ln.strip()
        if s.startswith("tree_root =") and "null" not in s:
            has_tree_root = True
        elif s.startswith("anim_player ="):
            m = re.search(r'NodePath\("([^"]*)"\)', s)
            if m:
                anim_player_path = m.group(1)
        elif s.startswith("root_motion_track ="):
            m = re.search(r'NodePath\("([^"]*)"\)', s)
            if m:
                root_motion_track = m.group(1)
    return {
        "source_file": rel,
        "node_name": node_name,
        "has_tree_root": has_tree_root,
        "anim_player_path": anim_player_path,
        "root_motion_track": root_motion_track,
    }


def _extract_tscn_blendshapes(
    rel: str, node_name: str, body_lines: list[str]
) -> dict[str, Any]:
    bs_names: list[str] = []
    for ln in body_lines:
        m = _BLENDSHAPE_KEY_RE.match(ln.strip())
        if m:
            bs_names.append(m.group(1))
    return {
        "source_file": rel,
        "mesh_node": node_name,
        "blend_shape_names": sorted(set(bs_names)),
    }


def _inspect_gltf_json_statically(
    raw: bytes,
    rel: str,
    limits: CharacterToolkitLimits,
    skeletons: list[dict[str, Any]],
    animations: list[dict[str, Any]],
    blend_meshes: list[dict[str, Any]],
    diags: list[dict[str, Any]],
) -> None:
    try:
        doc = parse_safe_json_bytes(
            raw, max_bytes=limits.max_file_bytes, max_depth=limits.max_json_depth
        )
    except CharacterToolkitError as exc:
        diags.append(
            {
                "code": exc.code,
                "severity": "ERROR",
                "source_file": rel,
                "message": exc.message,
                "recommendation": "Fix malformed glTF JSON structure or numeric values.",
            }
        )
        return

    # Check buffers for traversal URIs (lesson from PR #18)
    buffers = doc.get("buffers", [])
    if isinstance(buffers, list):
        for b_idx, buf in enumerate(buffers):
            if isinstance(buf, dict) and "uri" in buf:
                uri = str(buf["uri"])
                if not uri.startswith("data:") and (".." in uri or uri.startswith("/")):
                    diags.append(
                        {
                            "code": "unsafe_gltf_buffer_uri",
                            "severity": "ERROR",
                            "source_file": rel,
                            "message": f"Buffer[{b_idx}] uses unsafe path URI '{uri}'.",
                            "recommendation": "Keep glTF external buffer URIs strictly relative inside asset directory.",
                        }
                    )

    nodes = doc.get("nodes", [])
    skins = doc.get("skins", [])
    if isinstance(nodes, list) and isinstance(skins, list):
        for s_idx, sk in enumerate(skins):
            if not isinstance(sk, dict):
                continue
            joints = sk.get("joints", [])
            if not isinstance(joints, list):
                continue
            joint_set = {
                j for j in joints if isinstance(j, int) and 0 <= j < len(nodes)
            }
            parent_of_node: dict[int, int] = {}
            for n_i, nd in enumerate(nodes):
                if isinstance(nd, dict) and isinstance(nd.get("children"), list):
                    for ch in nd["children"]:
                        if isinstance(ch, int):
                            parent_of_node[ch] = n_i
            joint_to_local = {
                j_node: loc_i
                for loc_i, j_node in enumerate(joints)
                if isinstance(j_node, int)
            }
            bones: list[dict[str, Any]] = []
            for loc_i, j_node in enumerate(joints):
                if not isinstance(j_node, int) or j_node < 0 or j_node >= len(nodes):
                    bones.append(
                        {
                            "index": loc_i,
                            "name": "",
                            "parent": -1,
                            "scale": [1.0, 1.0, 1.0],
                        }
                    )
                    continue
                nd_obj = nodes[j_node] if isinstance(nodes[j_node], dict) else {}
                p_node = parent_of_node.get(j_node, -1)
                p_loc = joint_to_local.get(p_node, -1) if p_node in joint_set else -1
                sc = nd_obj.get("scale", [1.0, 1.0, 1.0])
                sc_list = (
                    [float(sc[0]), float(sc[1]), float(sc[2])]
                    if isinstance(sc, list) and len(sc) == 3
                    else [1.0, 1.0, 1.0]
                )
                bones.append(
                    {
                        "index": loc_i,
                        "name": str(nd_obj.get("name", f"joint_{loc_i}")),
                        "parent": p_loc,
                        "scale": sc_list,
                    }
                )
            skeletons.append(
                {
                    "source_file": rel,
                    "skeleton_name": str(sk.get("name", f"gltf_skin_{s_idx}")),
                    "bone_count": len(bones),
                    "bones": bones,
                }
            )

    anims_raw = doc.get("animations", [])
    if isinstance(anims_raw, list):
        for a_idx, an in enumerate(anims_raw):
            if isinstance(an, dict):
                chans = an.get("channels", [])
                animations.append(
                    {
                        "source_file": rel,
                        "animation_id": str(an.get("name", f"gltf_anim_{a_idx}")),
                        "length_sec": 1.0,
                        "loop_mode": 0,
                        "track_count": len(chans) if isinstance(chans, list) else 0,
                        "track_paths": [],
                    }
                )

    meshes_raw = doc.get("meshes", [])
    if isinstance(meshes_raw, list):
        for m_idx, m_obj in enumerate(meshes_raw):
            if not isinstance(m_obj, dict):
                diags.append(
                    {
                        "code": "invalid_gltf_mesh_entry",
                        "severity": "ERROR",
                        "source_file": rel,
                        "message": f"glTF meshes[{m_idx}] is not an object.",
                        "recommendation": "Ensure every entry in glTF 'meshes' is a valid JSON object.",
                    }
                )
                continue
            extras = m_obj.get("extras", {})
            target_names = (
                extras.get("targetNames", []) if isinstance(extras, dict) else []
            )
            if isinstance(target_names, list) and target_names:
                blend_meshes.append(
                    {
                        "source_file": rel,
                        "mesh_node": str(m_obj.get("name", f"mesh_{m_idx}")),
                        "blend_shape_names": [str(t) for t in target_names],
                    }
                )


def _validate_static_skeleton(
    skel: dict[str, Any], prof: dict[str, Any], diags: list[dict[str, Any]]
) -> None:
    src = str(skel["source_file"])
    sname = str(skel["skeleton_name"])
    bones: list[dict[str, Any]] = skel["bones"]
    bcount = len(bones)

    if bcount == 0:
        diags.append(
            {
                "code": "empty_skeleton",
                "severity": "ERROR",
                "source_file": src,
                "target": sname,
                "message": f"Skeleton '{sname}' defines 0 bones.",
                "recommendation": "Populate Skeleton3D bones or remove unused Skeleton3D node.",
            }
        )
        return

    if bcount > int(prof["max_bones"]):
        diags.append(
            {
                "code": "bone_budget_exceeded",
                "severity": "WARNING",
                "source_file": src,
                "target": sname,
                "message": f"Skeleton '{sname}' has {bcount} bones (> budget {prof['max_bones']}).",
                "recommendation": "Merge leaf/twist helper bones or use a higher validation profile.",
            }
        )

    seen_names: set[str] = set()
    for b in bones:
        idx = int(b["index"])
        bname = str(b["name"]).strip()
        parent = int(b["parent"])
        sc = b["scale"]
        if not bname:
            diags.append(
                {
                    "code": "empty_bone_name",
                    "severity": "ERROR",
                    "source_file": src,
                    "target": f"{sname}[{idx}]",
                    "message": f"Bone #{idx} in '{sname}' has an empty name.",
                    "recommendation": "Assign unique non-empty names to all bones.",
                }
            )
        elif bname in seen_names:
            diags.append(
                {
                    "code": "duplicate_bone_name",
                    "severity": "ERROR",
                    "source_file": src,
                    "target": f"{sname}:{bname}",
                    "message": f"Duplicate bone name '{bname}' in '{sname}'.",
                    "recommendation": "Rename duplicated bones so animation track subnames resolve unambiguously.",
                }
            )
        else:
            seen_names.add(bname)

        if parent == idx or parent < -1 or parent >= bcount:
            diags.append(
                {
                    "code": "invalid_bone_parent",
                    "severity": "ERROR",
                    "source_file": src,
                    "target": f"{sname}:{bname or idx}",
                    "message": f"Bone '{bname or idx}' has invalid parent index {parent} (bone_count={bcount}).",
                    "recommendation": "Ensure parent index is -1 (root) or a valid bone index != self.",
                }
            )
        if any((not math.isfinite(v) or abs(v) < 1e-4) for v in sc):
            diags.append(
                {
                    "code": "degenerate_bone_rest_scale",
                    "severity": "ERROR",
                    "source_file": src,
                    "target": f"{sname}:{bname or idx}",
                    "message": f"Bone '{bname or idx}' has zero or non-finite rest scale {sc}.",
                    "recommendation": "Apply scale (1, 1, 1) to armature bones before exporting.",
                }
            )

    if prof.get("require_humanoid_core", False):
        missing = [hb for hb in CORE_HUMANOID_BONES if hb not in seen_names]
        if missing:
            diags.append(
                {
                    "code": "missing_humanoid_bones",
                    "severity": "ERROR",
                    "source_file": src,
                    "target": sname,
                    "message": f"Skeleton '{sname}' is missing {len(missing)} humanoid bone(s): {missing[:6]}.",
                    "recommendation": "Map bones via SkeletonProfileHumanoid or RetargetingAssistant.",
                }
            )


def _validate_static_animation(
    anim: dict[str, Any], prof: dict[str, Any], diags: list[dict[str, Any]]
) -> None:
    src = str(anim["source_file"])
    aid = str(anim["animation_id"])
    length = float(anim["length_sec"])
    tcount = int(anim["track_count"])

    if length <= 0.0:
        diags.append(
            {
                "code": "invalid_animation_length",
                "severity": "ERROR",
                "source_file": src,
                "target": aid,
                "message": f"Animation '{aid}' has non-positive length ({length}s).",
                "recommendation": "Set animation length > 0.0 seconds.",
            }
        )
    if tcount == 0:
        diags.append(
            {
                "code": "empty_animation_clip",
                "severity": "WARNING",
                "source_file": src,
                "target": aid,
                "message": f"Animation '{aid}' has 0 tracks (unused/redundant resource).",
                "recommendation": "Remove empty animation clips or add target tracks.",
            }
        )
    elif tcount > int(prof["max_tracks_per_clip"]):
        diags.append(
            {
                "code": "animation_track_budget_exceeded",
                "severity": "WARNING",
                "source_file": src,
                "target": aid,
                "message": f"Animation '{aid}' has {tcount} tracks (> budget {prof['max_tracks_per_clip']}).",
                "recommendation": "Strip constant helper tracks or use animation compression.",
            }
        )
    for tp in anim.get("track_paths", []):
        if not tp or tp.endswith(":"):
            diags.append(
                {
                    "code": "invalid_animation_track_path",
                    "severity": "ERROR",
                    "source_file": src,
                    "target": f"{aid}:{tp}",
                    "message": f"Animation '{aid}' contains malformed track target path '{tp}'.",
                    "recommendation": "Specify a valid NodePath or 'Skeleton3D:BoneName' track path.",
                }
            )


def _validate_static_anim_tree(
    atree: dict[str, Any], diags: list[dict[str, Any]]
) -> None:
    src = str(atree["source_file"])
    nname = str(atree["node_name"])
    if not bool(atree["has_tree_root"]):
        diags.append(
            {
                "code": "anim_tree_missing_root",
                "severity": "ERROR",
                "source_file": src,
                "target": nname,
                "message": f"AnimationTree '{nname}' has no tree_root assigned.",
                "recommendation": "Assign an AnimationNodeStateMachine or AnimationNodeBlendTree.",
            }
        )
    if not str(atree["anim_player_path"]):
        diags.append(
            {
                "code": "anim_tree_missing_player",
                "severity": "ERROR",
                "source_file": src,
                "target": nname,
                "message": f"AnimationTree '{nname}' has an empty anim_player NodePath.",
                "recommendation": "Bind anim_player to a valid AnimationPlayer in the scene.",
            }
        )
