"""Resource dependency graph, UID/path/case-sensitivity checks, cycle detection, and orphan hints."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from asset_pipeline.python.scanner import ScanInventoryResult

_HEADER_UID_RE = re.compile(r'\[(gd_scene|gd_resource)\b[^\]]*?\buid="([^"]+)"')
_EXT_RES_LINE_RE = re.compile(r"\[ext_resource\b([^\]]*)\]")
_KV_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_INLINE_RES_URI_RE = re.compile(r'"((?:res|uid|user)://[^"\n\r]+)"')
_VALID_UID_RE = re.compile(r"^uid://[0-9a-zA-Z]+$")

# Files that are typically root entry points or sidecar metadata rather than leaf assets:
_NON_ORPHAN_CATEGORIES: frozenset[str] = frozenset(
    {"godot_scene", "godot_scene_binary", "godot_import", "unsupported"}
)


def _normalize_res_uri(
    uri: str,
) -> tuple[str | None, str | None]:
    """Validate a `res://` URI and return `(normalized_rel_posix, error_reason)`."""
    if not uri.startswith("res://"):
        return None, "not_res_scheme"
    sub = uri[len("res://") :]
    if not sub or "\x00" in sub or "\\" in sub:
        return None, "malformed_res_path"
    parts = sub.split("/")
    if any(part in ("..", ".") or part == "" for part in parts):
        return None, "invalid_res_path_segments"
    return "/".join(parts), None


def _extract_tscn_tres_refs(
    path: Path,
) -> tuple[str | None, list[tuple[str, str | None]]]:
    """Return `(declared_uid, [(raw_path_or_uid, optional_uid), ...])` from `.tscn`/`.tres`."""
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    declared_uid: str | None = None
    m_hdr = _HEADER_UID_RE.search(raw_text[:2048])
    if m_hdr:
        declared_uid = m_hdr.group(2)

    refs: list[tuple[str, str | None]] = []
    seen_paths: set[str] = set()
    for m_ext in _EXT_RES_LINE_RE.finditer(raw_text):
        attrs = dict(_KV_ATTR_RE.findall(m_ext.group(1)))
        r_path = attrs.get("path", "")
        r_uid = attrs.get("uid")
        if r_path:
            refs.append((r_path, r_uid))
            seen_paths.add(r_path)
        elif r_uid:
            refs.append((r_uid, r_uid))

    # Also catch inline `load("res://...")` or property `uid://...` strings outside [ext_resource]
    for m_in in _INLINE_RES_URI_RE.finditer(raw_text):
        lit = m_in.group(1)
        if lit not in seen_paths and not lit.startswith("res://.godot/"):
            # Skip the header's own declared UID
            if declared_uid and lit == declared_uid:
                continue
            refs.append((lit, None))
            seen_paths.add(lit)

    return declared_uid, refs


def _find_cycles_deterministic(adj: dict[str, list[str]]) -> list[list[str]]:
    """Find elementary directed cycles deterministically without exponential blow-up."""
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited
    stack: list[str] = []
    stack_pos: dict[str, int] = {}
    cycles_by_canonical: dict[tuple[str, ...], list[str]] = {}

    def _dfs(node: str) -> None:
        color[node] = 1
        stack_pos[node] = len(stack)
        stack.append(node)
        for nbr in adj.get(node, ()):
            st = color.get(nbr, 0)
            if st == 0:
                _dfs(nbr)
            elif st == 1 and nbr in stack_pos:
                idx = stack_pos[nbr]
                ring = stack[idx:]
                # Canonicalize rotation by lexicographically smallest node
                min_i = min(range(len(ring)), key=lambda i: ring[i])
                rotated = ring[min_i:] + ring[:min_i]
                canon = tuple(rotated)
                if canon not in cycles_by_canonical:
                    cycles_by_canonical[canon] = rotated + [rotated[0]]
        stack.pop()
        stack_pos.pop(node, None)
        color[node] = 2

    for start in sorted(adj):
        if color.get(start, 0) == 0:
            _dfs(start)

    return [cycles_by_canonical[k] for k in sorted(cycles_by_canonical)]


def build_dependency_graph(
    scan_root: Path,
    inventory: ScanInventoryResult,
    import_meta_by_import_path: dict[str, dict[str, Any]],
    import_errors_by_path: dict[str, str],
    gltf_external_refs_by_path: dict[str, list[str]],
    native_godot_deps_by_path: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Construct and validate the project-wide resource dependency graph."""
    findings: list[dict[str, Any]] = []
    known_files: set[str] = {e.relative_path for e in inventory.entries}
    lower_to_exact: dict[str, list[str]] = {}
    for rel in sorted(known_files):
        lower_to_exact.setdefault(rel.lower(), []).append(rel)

    # Also build a case-insensitive lookup on disk inside `scan_root` for excluded/unscanned checks
    excluded_exact: set[str] = set()
    excluded_prefixes: list[str] = []
    for ex in inventory.excluded_paths:
        if ex.endswith("/**"):
            excluded_prefixes.append(ex[:-3] + "/")
        else:
            excluded_exact.add(ex)

    def _is_excluded_path(rel_p: str) -> bool:
        if rel_p in excluded_exact:
            return True
        return any(rel_p.startswith(pref) for pref in excluded_prefixes)

    # 1. Collect UID declarations across `.import`, `.tscn`, `.tres`
    uid_declarations: dict[str, list[str]] = {}

    for imp_rel, err_msg in sorted(import_errors_by_path.items()):
        findings.append(
            {
                "severity": "error",
                "code": "corrupted_import_file",
                "asset_path": imp_rel,
                "message": err_msg,
            }
        )

    for imp_rel, meta in sorted(import_meta_by_import_path.items()):
        uid = meta.get("uid")
        src_uri = meta.get("source_file")
        expected_target = imp_rel.removesuffix(".import")
        if isinstance(uid, str) and uid:
            if not _VALID_UID_RE.match(uid):
                findings.append(
                    {
                        "severity": "error",
                        "code": "invalid_resource_uri",
                        "asset_path": imp_rel,
                        "message": f".import declares malformed UID '{uid}'.",
                    }
                )
            else:
                uid_declarations.setdefault(uid, []).append(expected_target)
        if isinstance(src_uri, str) and src_uri:
            norm_src, err = _normalize_res_uri(src_uri)
            if err or norm_src is None:
                findings.append(
                    {
                        "severity": "error",
                        "code": "invalid_resource_uri",
                        "asset_path": imp_rel,
                        "message": f".import has invalid source_file '{src_uri}' ({err}).",
                    }
                )
            elif norm_src not in known_files and not (scan_root / norm_src).is_file():
                findings.append(
                    {
                        "severity": "error",
                        "code": "missing_import_source",
                        "asset_path": imp_rel,
                        "message": f".import points to missing source asset '{src_uri}'.",
                    }
                )

    parsed_text_refs: dict[str, list[tuple[str, str | None]]] = {}
    for entry in inventory.entries:
        if (
            entry.category in ("godot_scene", "godot_resource_text")
            and entry.read_error is None
        ):
            decl_uid, refs = _extract_tscn_tres_refs(scan_root / entry.relative_path)
            parsed_text_refs[entry.relative_path] = refs
            if decl_uid:
                if not _VALID_UID_RE.match(decl_uid):
                    findings.append(
                        {
                            "severity": "error",
                            "code": "invalid_resource_uri",
                            "asset_path": entry.relative_path,
                            "message": f"Resource header declares invalid UID '{decl_uid}'.",
                        }
                    )
                else:
                    uid_declarations.setdefault(decl_uid, []).append(
                        entry.relative_path
                    )

    uid_to_owner: dict[str, str] = {}
    for uid, owners in sorted(uid_declarations.items()):
        unique_owners = sorted(set(owners))
        uid_to_owner[uid] = unique_owners[0]
        if len(unique_owners) > 1:
            findings.append(
                {
                    "severity": "error",
                    "code": "duplicate_resource_uid",
                    "asset_path": unique_owners[0],
                    "message": f"UID '{uid}' is declared by multiple assets: {unique_owners}.",
                }
            )

    # 2. Build directed dependency edges
    edges_set: set[tuple[str, str, str]] = set()  # (source, target, kind)
    referenced_targets: set[str] = set()

    def _register_res_reference(
        src_rel: str, raw_uri: str, opt_uid: str | None, kind: str
    ) -> None:
        if opt_uid and not _VALID_UID_RE.match(opt_uid):
            findings.append(
                {
                    "severity": "error",
                    "code": "invalid_resource_uri",
                    "asset_path": src_rel,
                    "message": f"External resource entry has malformed UID '{opt_uid}'.",
                }
            )

        if raw_uri.startswith("uid://"):
            if not _VALID_UID_RE.match(raw_uri):
                findings.append(
                    {
                        "severity": "error",
                        "code": "invalid_resource_uri",
                        "asset_path": src_rel,
                        "message": f"Invalid uid:// syntax '{raw_uri}'.",
                    }
                )
                return
            resolved_owner = uid_to_owner.get(raw_uri)
            if resolved_owner is None:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "unresolved_uid_reference",
                        "asset_path": src_rel,
                        "message": f"UID reference '{raw_uri}' did not match any scanned resource.",
                    }
                )
            else:
                edges_set.add((src_rel, resolved_owner, kind))
                referenced_targets.add(resolved_owner)
            return

        if raw_uri.startswith("user://"):
            findings.append(
                {
                    "severity": "error",
                    "code": "invalid_resource_uri",
                    "asset_path": src_rel,
                    "message": f"Project resource illegally depends on runtime path '{raw_uri}'.",
                }
            )
            return

        norm_target, err = _normalize_res_uri(raw_uri)
        if err or norm_target is None:
            findings.append(
                {
                    "severity": "error",
                    "code": "invalid_resource_uri",
                    "asset_path": src_rel,
                    "message": f"Invalid resource path '{raw_uri}' ({err}).",
                }
            )
            return

        # Allow references to `.gd` scripts that exist on disk (scripts are excluded from asset scan by default)
        disk_candidate = scan_root / norm_target
        if norm_target in known_files:
            edges_set.add((src_rel, norm_target, kind))
            referenced_targets.add(norm_target)
            return

        # Case-sensitivity check before reporting missing!
        ci_matches = lower_to_exact.get(norm_target.lower(), [])
        if ci_matches:
            findings.append(
                {
                    "severity": "error",
                    "code": "case_sensitivity_path_mismatch",
                    "asset_path": src_rel,
                    "message": (
                        f"Reference 'res://{norm_target}' differs in letter case from disk path "
                        f"'{ci_matches[0]}' (breaks on Linux/exported PCK)."
                    ),
                }
            )
            edges_set.add((src_rel, ci_matches[0], kind))
            referenced_targets.add(ci_matches[0])
            return

        if _is_excluded_path(norm_target):
            # Scripts (`.gd`) are intentionally excluded from art-asset inventory; only warn if non-script!
            if not norm_target.lower().endswith(".gd") or not disk_candidate.is_file():
                if disk_candidate.is_file():
                    findings.append(
                        {
                            "severity": "warning",
                            "code": "reference_to_excluded_asset",
                            "asset_path": src_rel,
                            "message": f"References asset 'res://{norm_target}' in an excluded path.",
                        }
                    )
                else:
                    findings.append(
                        {
                            "severity": "error",
                            "code": "missing_external_dependency",
                            "asset_path": src_rel,
                            "message": f"Missing referenced external resource 'res://{norm_target}'.",
                        }
                    )
            return

        if disk_candidate.is_file():
            edges_set.add((src_rel, norm_target, kind))
            referenced_targets.add(norm_target)
        else:
            findings.append(
                {
                    "severity": "error",
                    "code": "missing_external_dependency",
                    "asset_path": src_rel,
                    "message": f"Missing referenced external resource 'res://{norm_target}'.",
                }
            )

    for src_rel, refs in sorted(parsed_text_refs.items()):
        for raw_u, opt_uid in refs:
            _register_res_reference(src_rel, raw_u, opt_uid, "godot_ext_resource")

    for src_rel, ext_list in sorted(gltf_external_refs_by_path.items()):
        for target_rel in ext_list:
            if target_rel in known_files:
                edges_set.add((src_rel, target_rel, "gltf_uri"))
                referenced_targets.add(target_rel)
            elif _is_excluded_path(target_rel) and (scan_root / target_rel).is_file():
                findings.append(
                    {
                        "severity": "warning",
                        "code": "reference_to_excluded_asset",
                        "asset_path": src_rel,
                        "message": f"glTF references excluded asset '{target_rel}'.",
                    }
                )
            else:
                ci_m = lower_to_exact.get(target_rel.lower(), [])
                if ci_m:
                    findings.append(
                        {
                            "severity": "error",
                            "code": "case_sensitivity_path_mismatch",
                            "asset_path": src_rel,
                            "message": (
                                f"glTF URI '{target_rel}' differs in case from '{ci_m[0]}'."
                            ),
                        }
                    )
                    edges_set.add((src_rel, ci_m[0], "gltf_uri"))
                    referenced_targets.add(ci_m[0])

    if native_godot_deps_by_path:
        for src_rel, dep_uris in sorted(native_godot_deps_by_path.items()):
            for raw_dep in dep_uris:
                _register_res_reference(src_rel, raw_dep, None, "godot_native_loader")

    adj: dict[str, list[str]] = {}
    for s, t, _ in sorted(edges_set):
        if t not in adj.setdefault(s, []):
            adj[s].append(t)

    cycles = _find_cycles_deterministic(adj)
    for cyc in cycles:
        findings.append(
            {
                "severity": "error",
                "code": "circular_resource_dependency",
                "asset_path": cyc[0],
                "message": f"Circular dependency detected: {' -> '.join(cyc)}.",
            }
        )

    # 3. Potentially orphaned / unreferenced leaf assets (explicitly marked uncertain!)
    has_any_scene_or_res = any(
        e.category
        in (
            "godot_scene",
            "godot_scene_binary",
            "godot_resource_text",
            "godot_resource_binary",
        )
        for e in inventory.entries
    )
    potential_orphans: list[dict[str, Any]] = []
    if has_any_scene_or_res:
        for entry in inventory.entries:
            if entry.category in _NON_ORPHAN_CATEGORIES:
                continue
            if entry.relative_path not in referenced_targets:
                rec = {
                    "relative_path": entry.relative_path,
                    "category": entry.category,
                    "size_bytes": entry.size_bytes,
                    "certainty": "potential_orphan_dynamic_load_possible",
                    "note": (
                        "No static reference found in scanned .tscn/.tres/.gltf files. "
                        "Dynamic load(), runtime path construction, or scripts may still load this asset."
                    ),
                }
                potential_orphans.append(rec)
                findings.append(
                    {
                        "severity": "info",
                        "code": "potentially_unreferenced_asset",
                        "asset_path": entry.relative_path,
                        "message": (
                            f"Potentially unreferenced {entry.category} '{entry.relative_path}' "
                            "(uncertain: dynamic load()/scripts/UIDs at runtime are not statically provable)."
                        ),
                    }
                )

    edges_list = [
        {"source": s, "target": t, "kind": k} for s, t, k in sorted(edges_set)
    ]

    return {
        "node_count": len(known_files),
        "edge_count": len(edges_list),
        "registered_uid_count": len(uid_to_owner),
        "cycles": cycles,
        "edges": edges_list,
        "potential_orphans": potential_orphans,
        "orphan_detection_disclaimer": (
            "Orphan candidates are informational only and NEVER treated as confirmed errors, "
            "because Godot projects may load assets dynamically via GDScript load(), DirAccess, "
            "ResourceUID, or data tables."
        ),
        "findings": findings,
    }
