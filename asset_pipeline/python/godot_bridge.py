"""Safe isolated headless Godot 4 native resource inspector bridge (non-instantiating).

Copies scanned resources into a temporary scratch workspace before invoking Godot in `--headless`
mode so the user's repository is NEVER mutated by `.godot/` import caches, and inspects
`PackedScene` via `SceneState` (never `.instantiate()`).

Loading a resource is not inert: Godot compiles built-in (embedded) scripts on load and runs
their static initializers, and a project's `project.godot` can declare autoloads and editor
plugins. The scratch workspace therefore (1) never reuses the scanned `project.godot`, (2) only
receives files of known asset categories, and (3) excludes every native resource that embeds a
script or cannot be screened for one (compressed binary resources). Excluded resources are
reported in `skipped` with a reason instead of being loaded.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from asset_pipeline.python.safety import AssetPipelineError, reject_symlinks_in_chain
from asset_pipeline.python.scanner import ScanInventoryResult

NATIVE_INSPECTABLE_CATEGORIES: frozenset[str] = frozenset(
    {
        "godot_scene",
        "godot_scene_binary",
        "godot_resource_text",
        "godot_resource_binary",
    }
)

# Asset categories that may be copied into the scratch project. Anything else (scripts,
# GDExtension manifests, native libraries, unknown files) is never handed to Godot.
SCRATCH_COPYABLE_CATEGORIES: frozenset[str] = NATIVE_INSPECTABLE_CATEGORIES | frozenset(
    {"model_3d", "gltf_buffer", "texture", "vector_svg", "godot_import"}
)

# Markers of executable content inside text (`.tscn`/`.tres`) or uncompressed binary
# (`RSRC`) resources: built-in script resources and their source property.
_EMBEDDED_SCRIPT_RE: re.Pattern[bytes] = re.compile(
    rb"GDScript|CSharpScript|GDExtension|script/source"
)
_BINARY_RESOURCE_COMPRESSED_MAGIC: bytes = b"RSCC"

_SCRATCH_PROJECT_GODOT: str = (
    'config_version=5\n\n[application]\nconfig/name="AuditScratch"\n'
)


def screen_native_resource(path: Path) -> str | None:
    """Return a skip reason if loading `path` in Godot could execute embedded code."""
    data = path.read_bytes()
    if data[:4] == _BINARY_RESOURCE_COMPRESSED_MAGIC:
        return "compressed_binary_resource_not_screenable"
    if _EMBEDDED_SCRIPT_RE.search(data):
        return "embedded_script_not_loaded"
    return None


_HEADLESS_INSPECTOR_GDSCRIPT: str = """extends SceneTree

func _init() -> void:
\tvar args := OS.get_cmdline_user_args()
\tif args.size() < 2:
\t\tprinterr("Expected <manifest_json> <output_json>")
\t\tquit(2)
\t\treturn
\tvar manifest_path := args[0]
\tvar out_path := args[1]
\tvar mf := FileAccess.open(manifest_path, FileAccess.READ)
\tif mf == null:
\t\tprinterr("Cannot open manifest")
\t\tquit(2)
\t\treturn
\tvar parsed: Variant = JSON.parse_string(mf.get_as_text())
\tmf.close()
\tif typeof(parsed) != TYPE_DICTIONARY:
\t\tprinterr("Invalid manifest JSON")
\t\tquit(2)
\t\treturn
\tvar paths: Array = parsed.get("paths", [])
\tvar results := {}
\tfor item in paths:
\t\tvar rel := str(item)
\t\tvar res_uri := "res://" + rel
\t\tresults[rel] = _inspect_resource(res_uri)
\tvar out_payload := {
\t\t"godot_version": Engine.get_version_info().get("string", "unknown"),
\t\t"resources": results,
\t}
\tvar of := FileAccess.open(out_path, FileAccess.WRITE)
\tif of == null:
\t\tprinterr("Cannot open output JSON")
\t\tquit(2)
\t\treturn
\tof.store_string(JSON.stringify(out_payload, "  "))
\tof.close()
\tquit(0)


func _inspect_resource(res_uri: String) -> Dictionary:
\tvar deps_packed := ResourceLoader.get_dependencies(res_uri)
\tvar deps: Array[String] = []
\tfor d in deps_packed:
\t\tvar parts := d.split("::")
\t\tfor p in parts:
\t\t\tif p.begins_with("res://") or p.begins_with("uid://"):
\t\t\t\tdeps.append(p)
\tif not ResourceLoader.exists(res_uri):
\t\treturn {"loaded": false, "error": "resource_not_found", "dependencies": deps}
\tvar res := ResourceLoader.load(res_uri, "", ResourceLoader.CACHE_MODE_IGNORE)
\tif res == null:
\t\treturn {"loaded": false, "error": "load_failed", "dependencies": deps}
\tvar info := {
\t\t"loaded": true,
\t\t"godot_class": res.get_class(),
\t\t"dependencies": deps,
\t}
\tif res is Mesh:
\t\tinfo["mesh_metrics"] = _extract_mesh_metrics(res as Mesh)
\telif res is PackedScene:
\t\tinfo["scene_metrics"] = _extract_scene_state_metrics((res as PackedScene).get_state())
\treturn info


func _extract_mesh_metrics(mesh: Mesh) -> Dictionary:
\tvar surf_count := mesh.get_surface_count()
\tvar verts := 0
\tvar tris := 0
\tvar has_nrm := false
\tvar has_tan := false
\tvar uv_ch := 0
\tvar mat_slots := 0
\tfor s in range(surf_count):
\t\tif mesh.surface_get_material(s) != null:
\t\t\tmat_slots += 1
\t\tvar arr := mesh.surface_get_arrays(s)
\t\tif arr.size() > Mesh.ARRAY_VERTEX and arr[Mesh.ARRAY_VERTEX] is PackedVector3Array:
\t\t\tvar va: PackedVector3Array = arr[Mesh.ARRAY_VERTEX]
\t\t\tverts += va.size()
\t\t\tif arr.size() > Mesh.ARRAY_INDEX and arr[Mesh.ARRAY_INDEX] is PackedInt32Array and (arr[Mesh.ARRAY_INDEX] as PackedInt32Array).size() > 0:
\t\t\t\ttris += int((arr[Mesh.ARRAY_INDEX] as PackedInt32Array).size() / 3)
\t\t\telse:
\t\t\t\ttris += int(va.size() / 3)
\t\tif arr.size() > Mesh.ARRAY_NORMAL and arr[Mesh.ARRAY_NORMAL] != null:
\t\t\thas_nrm = true
\t\tif arr.size() > Mesh.ARRAY_TANGENT and arr[Mesh.ARRAY_TANGENT] != null:
\t\t\thas_tan = true
\t\tif arr.size() > Mesh.ARRAY_TEX_UV and arr[Mesh.ARRAY_TEX_UV] != null:
\t\t\tuv_ch = max(uv_ch, 1)
\t\tif arr.size() > Mesh.ARRAY_TEX_UV2 and arr[Mesh.ARRAY_TEX_UV2] != null:
\t\t\tuv_ch = max(uv_ch, 2)
\tvar aabb := mesh.get_aabb()
\tvar blend_cnt := 0
\tif mesh is ArrayMesh:
\t\tblend_cnt = (mesh as ArrayMesh).get_blend_shape_count()
\treturn {
\t\t"measurement_precision": "exact",
\t\t"mesh_count": 1,
\t\t"surface_or_primitive_count": surf_count,
\t\t"vertex_count": verts,
\t\t"triangle_count": tris,
\t\t"material_count": surf_count,
\t\t"active_material_slots": mat_slots,
\t\t"has_normals": has_nrm,
\t\t"has_tangents": has_tan,
\t\t"uv_channel_count": uv_ch,
\t\t"morph_target_count": blend_cnt,
\t\t"bounding_box": {
\t\t\t"aabb_min": [aabb.position.x, aabb.position.y, aabb.position.z],
\t\t\t"aabb_max": [aabb.end.x, aabb.end.y, aabb.end.z],
\t\t\t"dimensions": [aabb.size.x, aabb.size.y, aabb.size.z],
\t\t\t"max_extent": max(aabb.size.x, max(aabb.size.y, aabb.size.z)),
\t\t},
\t}


func _extract_scene_state_metrics(state: SceneState) -> Dictionary:
\tif state == null:
\t\treturn {"node_count": 0}
\tvar node_cnt := state.get_node_count()
\tvar mesh_inst_cnt := 0
\tvar skel_cnt := 0
\tvar anim_cnt := 0
\tvar total_verts := 0
\tvar total_tris := 0
\tvar total_surfs := 0
\tfor idx in range(node_cnt):
\t\tvar ntype := state.get_node_type(idx)
\t\tif ntype == "MeshInstance3D":
\t\t\tmesh_inst_cnt += 1
\t\telif ntype == "Skeleton3D":
\t\t\tskel_cnt += 1
\t\telif ntype == "AnimationPlayer":
\t\t\tanim_cnt += 1
\t\tfor p_idx in range(state.get_node_property_count(idx)):
\t\t\tif state.get_node_property_name(idx, p_idx) == "mesh":
\t\t\t\tvar mval: Variant = state.get_node_property_value(idx, p_idx)
\t\t\t\tif mval is Mesh:
\t\t\t\t\tvar mm := _extract_mesh_metrics(mval as Mesh)
\t\t\t\t\ttotal_verts += int(mm.get("vertex_count", 0))
\t\t\t\t\ttotal_tris += int(mm.get("triangle_count", 0))
\t\t\t\t\ttotal_surfs += int(mm.get("surface_or_primitive_count", 0))
\treturn {
\t\t"inspected_via": "SceneState_non_instantiating",
\t\t"node_count": node_cnt,
\t\t"mesh_instance_count": mesh_inst_cnt,
\t\t"skeleton_count": skel_cnt,
\t\t"animation_player_count": anim_cnt,
\t\t"embedded_vertex_count": total_verts,
\t\t"embedded_triangle_count": total_tris,
\t\t"embedded_surface_count": total_surfs,
\t}
"""


def resolve_godot_binary(godot_bin: str | Path | None) -> Path | None:
    """Resolve an explicit or environment-configured Godot 4 binary."""
    candidate = (
        str(godot_bin) if godot_bin is not None else os.environ.get("GODOT_BIN", "")
    )
    if not candidate:
        return None
    p = Path(candidate)
    if p.is_file() and os.access(p, os.X_OK):
        return p.resolve()
    found = shutil.which(candidate)
    return Path(found).resolve() if found else None


def inspect_native_godot_resources(
    scan_root: Path,
    inventory: ScanInventoryResult,
    godot_bin: str | Path | None = None,
    require_godot: bool = False,
    timeout_sec: int = 90,
) -> dict[str, Any]:
    """Run isolated headless Godot inspection on native `.tscn`/`.scn`/`.tres`/`.res` resources."""
    resolved_bin = resolve_godot_binary(godot_bin)
    native_candidates = [
        e.relative_path
        for e in inventory.entries
        if e.category in NATIVE_INSPECTABLE_CATEGORIES and e.read_error is None
    ]

    if resolved_bin is None:
        if require_godot:
            raise AssetPipelineError(
                "godot_required_but_missing",
                "--require-godot was specified, but no executable Godot binary was found.",
            )
        return {
            "available": False,
            "measurement_precision": "unavailable",
            "reason": "godot_binary_not_configured",
            "godot_version": None,
            "inspected_count": 0,
            "resources": {},
            "skipped": {},
        }

    reject_symlinks_in_chain(scan_root)

    skipped: dict[str, str] = {}
    target_paths: list[str] = []
    for rel in native_candidates:
        reason = screen_native_resource(scan_root / rel)
        if reason is None:
            target_paths.append(rel)
        else:
            skipped[rel] = reason

    if not target_paths:
        return {
            "available": True,
            "measurement_precision": "exact",
            "reason": None,
            "godot_version": resolved_bin.name,
            "inspected_count": 0,
            "resources": {},
            "skipped": skipped,
        }

    with tempfile.TemporaryDirectory(prefix="elysium_asset_godot_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        proj_copy = tmp_root / "project"
        proj_copy.mkdir(parents=True, exist_ok=True)

        # Never reuse the scanned `project.godot`: its autoloads and editor plugins would run.
        (proj_copy / "project.godot").write_text(
            _SCRATCH_PROJECT_GODOT, encoding="utf-8"
        )

        for entry in inventory.entries:
            if entry.read_error is not None:
                continue
            if entry.category not in SCRATCH_COPYABLE_CATEGORIES:
                continue
            if entry.relative_path in skipped:
                continue
            src_f = scan_root / entry.relative_path
            dst_f = proj_copy / entry.relative_path
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)

        script_path = tmp_root / "_elysium_headless_bridge.gd"
        manifest_path = tmp_root / "manifest.json"
        out_path = tmp_root / "output.json"
        home_dir = tmp_root / "isolated_home"
        home_dir.mkdir(parents=True, exist_ok=True)

        script_path.write_text(_HEADLESS_INSPECTOR_GDSCRIPT, encoding="utf-8")
        manifest_path.write_text(json.dumps({"paths": target_paths}), encoding="utf-8")

        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["XDG_DATA_HOME"] = str(home_dir / ".local" / "share")
        env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
        env["XDG_CACHE_HOME"] = str(home_dir / ".cache")

        # Import pass first so textures/GLBs referenced by `.tres`/`.tscn` resolve cleanly
        subprocess.run(
            [str(resolved_bin), "--headless", "--path", str(proj_copy), "--import"],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )

        proc = subprocess.run(
            [
                str(resolved_bin),
                "--headless",
                "--path",
                str(proj_copy),
                "--script",
                str(script_path),
                "--",
                str(manifest_path),
                str(out_path),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0 or not out_path.is_file():
            if require_godot:
                raise AssetPipelineError(
                    "godot_inspection_failed",
                    f"Headless Godot inspection failed (rc={proc.returncode}): {proc.stderr[-400:]}",
                )
            return {
                "available": False,
                "measurement_precision": "unavailable",
                "reason": f"godot_headless_failed_rc_{proc.returncode}",
                "godot_version": None,
                "inspected_count": 0,
                "resources": {},
                "skipped": skipped,
            }

        payload = json.loads(out_path.read_text(encoding="utf-8"))
        res_map = payload.get("resources", {})
        return {
            "available": True,
            "measurement_precision": "exact",
            "reason": None,
            "godot_version": payload.get("godot_version"),
            "inspected_count": len(res_map),
            "resources": res_map,
            "skipped": skipped,
        }
