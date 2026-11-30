@tool
class_name ElysiumAssetAuditCore
extends RefCounted

const SCHEMA_VERSION := "1.0.0"
const TOOLKIT_VERSION := "0.1.0"

const CATEGORY_MAP := {
	"glb": "model_3d",
	"gltf": "model_3d",
	"png": "texture",
	"jpg": "texture",
	"jpeg": "texture",
	"webp": "texture",
	"svg": "vector_svg",
	"tscn": "godot_scene",
	"scn": "godot_scene_binary",
	"tres": "godot_resource_text",
	"res": "godot_resource_binary",
	"mesh": "godot_resource_binary",
	"material": "godot_resource_binary",
	"import": "godot_import",
}

const PROFILES := {
	"low_spec":
	{
		"max_triangles": 5000,
		"max_texture_dim": 1024,
		"max_est_vram_bytes": 4194304,
	},
	"balanced":
	{
		"max_triangles": 25000,
		"max_texture_dim": 2048,
		"max_est_vram_bytes": 16777216,
	},
	"high_detail":
	{
		"max_triangles": 100000,
		"max_texture_dim": 4096,
		"max_est_vram_bytes": 67108864,
	},
}

var _scan_root := "res://"
var _profile := "balanced"
var _pending_files: Array[String] = []
var _cursor := 0
var _running := false
var _cancelled := false
var _assets: Array[Dictionary] = []
var _findings: Array[Dictionary] = []
var _sha_groups := {}
var _prov_by_path := {}
var _report := {}


func begin_scan(scan_root_res: String = "res://", profile_name: String = "balanced") -> void:
	_scan_root = scan_root_res if scan_root_res.ends_with("/") else scan_root_res + "/"
	_profile = profile_name if PROFILES.has(profile_name) else "balanced"
	_pending_files.clear()
	_assets.clear()
	_findings.clear()
	_sha_groups.clear()
	_prov_by_path.clear()
	_report.clear()
	_cursor = 0
	_cancelled = false
	_running = true
	_load_provenance_db()
	_collect_files(_scan_root, 0)
	_pending_files.sort()


func step_scan(batch_size: int = 8) -> bool:
	if not _running or _cancelled:
		_running = false
		return false
	var limit := mini(_cursor + maxi(batch_size, 1), _pending_files.size())
	while _cursor < limit:
		_inspect_single_file(_pending_files[_cursor])
		_cursor += 1
	if _cursor >= _pending_files.size():
		_finalize_report()
		_running = false
		return false
	return true


func run_full_scan_sync(
	scan_root_res: String = "res://", profile_name: String = "balanced"
) -> Dictionary:
	begin_scan(scan_root_res, profile_name)
	while step_scan(32):
		pass
	return _report


func cancel_scan() -> void:
	_cancelled = true
	_running = false


func is_running() -> bool:
	return _running


func was_cancelled() -> bool:
	return _cancelled


func get_progress_ratio() -> float:
	if _pending_files.is_empty():
		return 1.0 if not _running else 0.0
	return clampf(float(_cursor) / float(_pending_files.size()), 0.0, 1.0)


func get_report() -> Dictionary:
	return _report


func export_reports(output_dir_global: String) -> Dictionary:
	DirAccess.make_dir_recursive_absolute(output_dir_global)
	var json_path := output_dir_global.path_join("audit_report.json")
	var csv_path := output_dir_global.path_join("findings.csv")
	var html_path := output_dir_global.path_join("report.html")

	var jf := FileAccess.open(json_path, FileAccess.WRITE)
	if jf != null:
		jf.store_string(JSON.stringify(_report, "  ") + "\n")
		jf.close()
	var cf := FileAccess.open(csv_path, FileAccess.WRITE)
	if cf != null:
		cf.store_string(_render_findings_csv())
		cf.close()
	var hf := FileAccess.open(html_path, FileAccess.WRITE)
	if hf != null:
		hf.store_string(_render_html())
		hf.close()
	return {"json": json_path, "csv": csv_path, "html": html_path}


func _collect_files(dir_res: String, depth: int) -> void:
	if depth > 24:
		return
	var da := DirAccess.open(dir_res)
	if da == null:
		return
	if depth > 0 and FileAccess.file_exists(dir_res.path_join(".gdignore")):
		return
	var subdirs := da.get_directories()
	subdirs.sort()
	for dname in subdirs:
		if dname.begins_with(".") or dname == "addons" or dname == "tests":
			continue
		if dname == "quarantined_invalid":
			continue
		_collect_files(dir_res.path_join(dname), depth + 1)
	var files := da.get_files()
	files.sort()
	for fname in files:
		if fname in ["project.godot", ".gdignore", "provenance_db.json"]:
			continue
		var ext := fname.get_extension().to_lower()
		if ext in ["gd", "uid", "cfg", "md", "py"]:
			continue
		_pending_files.append(dir_res.path_join(fname))


func _load_provenance_db() -> void:
	var db_uri := "res://provenance_db.json"
	if not FileAccess.file_exists(db_uri):
		return
	var f := FileAccess.open(db_uri, FileAccess.READ)
	if f == null:
		return
	var parsed: Variant = JSON.parse_string(f.get_as_text())
	f.close()
	if typeof(parsed) == TYPE_DICTIONARY and parsed.has("assets"):
		var arr: Array = parsed["assets"]
		for item in arr:
			if typeof(item) == TYPE_DICTIONARY and item.has("relative_path"):
				_prov_by_path[str(item["relative_path"])] = item


func _inspect_single_file(res_uri: String) -> void:
	var rel := res_uri.trim_prefix("res://")
	var ext := res_uri.get_extension().to_lower()
	var cat: String = CATEGORY_MAP.get(ext, "unsupported")
	var size_b := 0
	var f := FileAccess.open(res_uri, FileAccess.READ)
	if f != null:
		size_b = int(f.get_length())
		f.close()
	var sha := FileAccess.get_sha256(res_uri)
	if not sha.is_empty() and size_b > 0:
		if not _sha_groups.has(sha):
			_sha_groups[sha] = []
		(_sha_groups[sha] as Array).append(rel)

	var asset_findings: Array[Dictionary] = []
	var geom := {}
	var tex := {}
	var deps: Array[String] = []

	if cat == "unsupported":
		asset_findings.append(
			_make_finding(
				"warning",
				"inventory",
				"unsupported_asset_format",
				rel,
				"Unsupported extension: " + ext
			)
		)
	elif cat == "texture":
		tex = _inspect_texture(res_uri, rel, asset_findings)
	elif cat == "vector_svg":
		tex = _inspect_svg(res_uri, rel, size_b, asset_findings)
	elif (
		cat
		in [
			"model_3d",
			"godot_scene",
			"godot_scene_binary",
			"godot_resource_text",
			"godot_resource_binary"
		]
	):
		geom = _inspect_godot_or_model(res_uri, rel, cat, deps, asset_findings)

	_check_provenance_for_asset(rel, cat, sha, asset_findings)
	for af in asset_findings:
		_findings.append(af)

	(
		_assets
		. append(
			{
				"relative_path": rel,
				"res_uri": res_uri,
				"category": cat,
				"extension": "." + ext,
				"size_bytes": size_b,
				"sha256": sha,
				"geometry": geom,
				"texture": tex,
				"dependencies": deps,
				"provenance": _prov_by_path.get(rel, {}),
				"findings": asset_findings,
			}
		)
	)


func _inspect_texture(res_uri: String, rel: String, findings_out: Array[Dictionary]) -> Dictionary:
	var global_p := ProjectSettings.globalize_path(res_uri)
	var img := Image.load_from_file(global_p)
	if img == null or img.is_empty():
		findings_out.append(
			_make_finding(
				"error", "texture", "corrupted_texture", rel, "Failed to decode texture image."
			)
		)
		return {}
	var w := img.get_width()
	var h := img.get_height()
	var pot := (w > 0 and (w & (w - 1)) == 0) and (h > 0 and (h & (h - 1)) == 0)
	if not pot:
		findings_out.append(
			_make_finding(
				"info",
				"texture",
				"non_power_of_two_texture",
				rel,
				"Non-POT dimensions: %dx%d" % [w, h]
			)
		)
	var lim_cfg: Dictionary = PROFILES[_profile]
	var max_dim := int(lim_cfg["max_texture_dim"])
	if maxi(w, h) > max_dim:
		findings_out.append(
			_make_finding(
				"warning",
				"budget",
				"budget_texture_dimension_exceeded",
				rel,
				"Exceeds max_texture_dim (%d)" % max_dim
			)
		)
	var blocks_x := int(ceili(float(w) / 4.0))
	var blocks_y := int(ceili(float(h) / 4.0))
	var est_vram := int(round(float(blocks_x * blocks_y * 16) * 1.3333))
	if est_vram > int(lim_cfg["max_est_vram_bytes"]):
		findings_out.append(
			_make_finding(
				"warning",
				"budget",
				"budget_asset_vram_exceeded",
				rel,
				"Estimated VRAM exceeds budget."
			)
		)
	_check_import_sidecar(res_uri + ".import", rel, maxi(w, h), findings_out)
	return {
		"width": w,
		"height": h,
		"is_power_of_two": pot,
		"decoded_ram_bytes": img.get_data_size(),
		"estimated_gpu_vram_bytes": est_vram,
		"estimated_gpu_vram_is_estimate": true,
	}


func _check_import_sidecar(
	imp_uri: String, rel: String, max_wh: int, findings_out: Array[Dictionary]
) -> void:
	if not FileAccess.file_exists(imp_uri):
		return
	var cf := ConfigFile.new()
	if cf.load(imp_uri) != OK:
		findings_out.append(
			_make_finding(
				"error", "dependencies", "corrupted_import_file", rel, "Malformed .import file."
			)
		)
		return
	var mips := bool(cf.get_value("params", "mipmaps/generate", true))
	if not mips and max_wh >= 256:
		findings_out.append(
			_make_finding(
				"warning",
				"texture",
				"mipmaps_disabled_on_large_texture",
				rel,
				"Mipmaps disabled on >=256px texture."
			)
		)
	var norm_mode := int(cf.get_value("params", "compress/normal_map", 0))
	if rel.to_lower().contains("normal") and norm_mode == 2:
		findings_out.append(
			_make_finding(
				"warning",
				"texture",
				"normal_map_import_disabled",
				rel,
				"Normal map compression disabled in .import."
			)
		)


func _inspect_svg(
	res_uri: String, rel: String, size_b: int, findings_out: Array[Dictionary]
) -> Dictionary:
	var f := FileAccess.open(res_uri, FileAccess.READ)
	var txt := f.get_as_text() if f != null else ""
	if f != null:
		f.close()
	var up := txt.substr(0, 4096).to_upper()
	if up.contains("<!DOCTYPE") or up.contains("<!ENTITY"):
		findings_out.append(
			_make_finding(
				"error",
				"security",
				"svg_dtd_entity_prohibited",
				rel,
				"Prohibited DOCTYPE/ENTITY in SVG."
			)
		)
	if txt.to_lower().contains("<script"):
		findings_out.append(
			_make_finding(
				"error",
				"security",
				"svg_embedded_script_prohibited",
				rel,
				"Embedded <script> in SVG."
			)
		)
	return {"format": "SVG", "disk_bytes": size_b, "estimated_gpu_vram_bytes": 0}


func _inspect_godot_or_model(
	res_uri: String,
	rel: String,
	cat: String,
	deps_out: Array[String],
	findings_out: Array[Dictionary]
) -> Dictionary:
	var raw_deps := ResourceLoader.get_dependencies(res_uri)
	for entry in raw_deps:
		for tok in entry.split("::"):
			if tok.begins_with("res://"):
				deps_out.append(tok)
				if not ResourceLoader.exists(tok) and not FileAccess.file_exists(tok):
					findings_out.append(
						_make_finding(
							"error",
							"dependencies",
							"missing_external_dependency",
							rel,
							"Missing dependency: " + tok
						)
					)
	if not ResourceLoader.exists(res_uri):
		return {"measurement_precision": "unavailable"}
	var res := ResourceLoader.load(res_uri, "", ResourceLoader.CACHE_MODE_IGNORE)
	if res == null:
		findings_out.append(
			_make_finding(
				"error",
				"geometry",
				"resource_load_failed",
				rel,
				"ResourceLoader failed to load " + cat
			)
		)
		return {"measurement_precision": "unavailable"}

	var tris := 0
	var verts := 0
	var surfs := 0
	var skel_cnt := 0
	if res is Mesh:
		var mm := _measure_mesh(res as Mesh)
		tris = int(mm["triangles"])
		verts = int(mm["vertices"])
		surfs = int(mm["surfaces"])
	elif res is PackedScene:
		var st := (res as PackedScene).get_state()
		for n_idx in range(st.get_node_count()):
			if st.get_node_type(n_idx) == "Skeleton3D":
				skel_cnt += 1
			for p_idx in range(st.get_node_property_count(n_idx)):
				if st.get_node_property_name(n_idx, p_idx) == "mesh":
					var mval: Variant = st.get_node_property_value(n_idx, p_idx)
					if mval is Mesh:
						var sm := _measure_mesh(mval as Mesh)
						tris += int(sm["triangles"])
						verts += int(sm["vertices"])
						surfs += int(sm["surfaces"])
	var max_tris := int((PROFILES[_profile] as Dictionary)["max_triangles"])
	if tris > max_tris:
		findings_out.append(
			_make_finding(
				"warning",
				"budget",
				"budget_triangles_exceeded",
				rel,
				"Triangles (%d) exceed budget (%d)." % [tris, max_tris]
			)
		)
	return {
		"measurement_precision": "exact",
		"vertex_count": verts,
		"triangle_count": tris,
		"surface_count": surfs,
		"skeleton_count": skel_cnt,
	}


func _measure_mesh(mesh: Mesh) -> Dictionary:
	var verts := 0
	var tris := 0
	var sc := mesh.get_surface_count()
	for s in range(sc):
		var arr := mesh.surface_get_arrays(s)
		if arr.size() > Mesh.ARRAY_VERTEX and arr[Mesh.ARRAY_VERTEX] is PackedVector3Array:
			var va: PackedVector3Array = arr[Mesh.ARRAY_VERTEX]
			verts += va.size()
			if (
				arr.size() > Mesh.ARRAY_INDEX
				and arr[Mesh.ARRAY_INDEX] is PackedInt32Array
				and (arr[Mesh.ARRAY_INDEX] as PackedInt32Array).size() > 0
			):
				tris += int((arr[Mesh.ARRAY_INDEX] as PackedInt32Array).size() / 3)
			else:
				tris += int(va.size() / 3)
	return {"vertices": verts, "triangles": tris, "surfaces": sc}


func _check_provenance_for_asset(
	rel: String, cat: String, sha: String, findings_out: Array[Dictionary]
) -> void:
	if cat in ["godot_import", "unsupported"] or _prov_by_path.is_empty():
		return
	if not _prov_by_path.has(rel):
		findings_out.append(
			_make_finding(
				"warning",
				"provenance",
				"missing_provenance_record",
				rel,
				"No provenance DB entry for asset."
			)
		)
		return
	var rec: Dictionary = _prov_by_path[rel]
	var lic := str(rec.get("license_id", "")).strip_edges()
	if lic.is_empty():
		findings_out.append(
			_make_finding(
				"error", "provenance", "missing_license_id", rel, "Missing SPDX license_id."
			)
		)
	var cur_sha := str(rec.get("current_sha256", "")).to_lower()
	if not cur_sha.is_empty() and not sha.is_empty() and cur_sha != sha.to_lower():
		findings_out.append(
			_make_finding(
				"error",
				"provenance",
				"provenance_checksum_mismatch",
				rel,
				"Disk SHA-256 differs from provenance DB."
			)
		)


func _finalize_report() -> void:
	for sha_key in _sha_groups.keys():
		var group: Array = _sha_groups[sha_key]
		if group.size() > 1:
			_findings.append(
				_make_finding(
					"warning",
					"inventory",
					"duplicate_asset_checksum",
					str(group[0]),
					"Duplicate SHA-256 across %d files." % group.size()
				)
			)

	var err_c := 0
	var warn_c := 0
	var info_c := 0
	var disk_b := 0
	var est_vram := 0
	var total_tris := 0
	for f in _findings:
		var sev := str(f["severity"])
		if sev == "error":
			err_c += 1
		elif sev == "warning":
			warn_c += 1
		else:
			info_c += 1
	for a in _assets:
		disk_b += int(a["size_bytes"])
		var tx: Dictionary = a["texture"]
		est_vram += int(tx.get("estimated_gpu_vram_bytes", 0))
		var gm: Dictionary = a["geometry"]
		total_tris += int(gm.get("triangle_count", 0))

	_report = {
		"schema_version": SCHEMA_VERSION,
		"toolkit_version": TOOLKIT_VERSION,
		"budget_profile": _profile,
		"summary":
		{
			"passed": err_c == 0,
			"total_files": _assets.size(),
			"error_count": err_c,
			"warning_count": warn_c,
			"info_count": info_c,
			"total_disk_bytes": disk_b,
			"total_estimated_gpu_vram_bytes": est_vram,
			"measured_hardware_vram_bytes": null,
			"total_triangles_exact": total_tris,
		},
		"assets": _assets,
		"findings": _findings,
	}


func _make_finding(sev: String, cat: String, code: String, path: String, msg: String) -> Dictionary:
	return {
		"severity": sev,
		"category": cat,
		"code": code,
		"asset_path": path,
		"message": msg,
	}


func _sanitize_csv(val: String) -> String:
	var s := val.replace('"', '""')
	if not s.is_empty() and s[0] in ["=", "+", "-", "@", "\t", "\r", "\n"]:
		s = "'" + s
	return '"' + s + '"'


func _render_findings_csv() -> String:
	var lines := PackedStringArray(["severity,category,code,asset_path,message"])
	for f in _findings:
		var row := PackedStringArray(
			[
				_sanitize_csv(str(f["severity"])),
				_sanitize_csv(str(f["category"])),
				_sanitize_csv(str(f["code"])),
				_sanitize_csv(str(f["asset_path"])),
				_sanitize_csv(str(f["message"])),
			]
		)
		lines.append(",".join(row))
	return "\n".join(lines) + "\n"


func _render_html() -> String:
	var sum_d: Dictionary = _report.get("summary", {})
	var rows := PackedStringArray()
	for f in _findings:
		(
			rows
			. append(
				(
					"<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
					% [
						str(f["severity"]).xml_escape(true),
						str(f["code"]).xml_escape(true),
						str(f["asset_path"]).xml_escape(true),
						str(f["message"]).xml_escape(true),
					]
				)
			)
		)
	return (
		"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Asset Audit</title></head><body>"
		+ "<h1>Godot Asset Audit Report</h1>"
		+ (
			"<p>Files: %d | Errors: %d | Warnings: %d</p>"
			% [
				int(sum_d.get("total_files", 0)),
				int(sum_d.get("error_count", 0)),
				int(sum_d.get("warning_count", 0)),
			]
		)
		+ "<table border='1'><tr><th>Severity</th><th>Code</th><th>Asset</th><th>Message</th></tr>"
		+ "\n".join(rows)
		+ "</table></body></html>\n"
	)
