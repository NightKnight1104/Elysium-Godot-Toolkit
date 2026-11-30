@tool
class_name ElysiumAssetAuditPanel
extends VBoxContainer

signal locate_in_filesystem_requested(res_path: String)
signal scan_completed(report: Dictionary)

const SEVERITY_OPTIONS := ["all", "error", "warning", "info"]
const CATEGORY_OPTIONS := [
	"all",
	"model_3d",
	"texture",
	"vector_svg",
	"godot_scene",
	"godot_resource_text",
	"godot_resource_binary",
	"budget",
	"dependencies",
	"provenance",
	"inventory",
]

var _scanner := ElysiumAssetAuditCore.new()
var _scan_root := "res://"

var _scan_btn: Button
var _cancel_btn: Button
var _export_btn: Button
var _profile_opt: OptionButton
var _progress_bar: ProgressBar
var _status_lbl: Label
var _summary_lbl: Label
var _search_edit: LineEdit
var _severity_opt: OptionButton
var _category_opt: OptionButton
var _assets_tree: Tree
var _findings_tree: Tree
var _detail_text: RichTextLabel
var _locate_btn: Button
var _selected_res_uri := ""


func _ready() -> void:
	name = "AssetAuditPanel"
	custom_minimum_size = Vector2(640, 280)
	_build_ui()
	set_process(false)


func _process(_delta: float) -> void:
	if not _scanner.is_running():
		set_process(false)
		return
	var keep_going := _scanner.step_scan(6)
	_progress_bar.value = _scanner.get_progress_ratio() * 100.0
	if not keep_going:
		set_process(false)
		_on_scan_finished()


func start_audit(scan_root_res: String = "res://") -> void:
	_scan_root = scan_root_res
	var prof := _profile_opt.get_item_text(_profile_opt.selected)
	_scanner.begin_scan(_scan_root, prof)
	_scan_btn.disabled = true
	_cancel_btn.disabled = false
	_progress_bar.value = 0.0
	_status_lbl.text = "Scanning..."
	set_process(true)


func run_audit_immediate(scan_root_res: String = "res://") -> Dictionary:
	_scan_root = scan_root_res
	var prof := _profile_opt.get_item_text(_profile_opt.selected)
	var rep := _scanner.run_full_scan_sync(_scan_root, prof)
	_progress_bar.value = 100.0
	_on_scan_finished()
	return rep


func cancel_audit() -> void:
	_scanner.cancel_scan()
	set_process(false)
	_scan_btn.disabled = false
	_cancel_btn.disabled = true
	_status_lbl.text = "Scan cancelled."


func set_search_query(query: String) -> void:
	_search_edit.text = query
	_refresh_trees()


func set_severity_filter(sev: String) -> void:
	var idx := SEVERITY_OPTIONS.find(sev)
	if idx >= 0:
		_severity_opt.select(idx)
		_refresh_trees()


func set_category_filter(cat: String) -> void:
	var idx := CATEGORY_OPTIONS.find(cat)
	if idx >= 0:
		_category_opt.select(idx)
		_refresh_trees()


func get_visible_asset_count() -> int:
	var root := _assets_tree.get_root()
	if root == null:
		return 0
	var cnt := 0
	var child := root.get_first_child()
	while child != null:
		cnt += 1
		child = child.get_next()
	return cnt


func get_visible_finding_count() -> int:
	var root := _findings_tree.get_root()
	if root == null:
		return 0
	var cnt := 0
	var child := root.get_first_child()
	while child != null:
		cnt += 1
		child = child.get_next()
	return cnt


func export_audit_bundle(target_dir_global: String) -> Dictionary:
	var res := _scanner.export_reports(target_dir_global)
	_status_lbl.text = "Exported JSON/CSV/HTML."
	return res


func get_detail_summary_text() -> String:
	return _detail_text.get_parsed_text()


func select_first_visible_asset() -> String:
	var root := _assets_tree.get_root()
	if root == null or root.get_first_child() == null:
		return ""
	var item := root.get_first_child()
	item.select(0)
	_show_asset_details(item.get_metadata(0))
	return _selected_res_uri


func request_locate_selected() -> void:
	if not _selected_res_uri.is_empty():
		locate_in_filesystem_requested.emit(_selected_res_uri)


func _build_ui() -> void:
	var top_bar := HBoxContainer.new()
	_scan_btn = Button.new()
	_scan_btn.text = "Scan Assets"
	_scan_btn.pressed.connect(func() -> void: start_audit(_scan_root))
	top_bar.add_child(_scan_btn)

	_cancel_btn = Button.new()
	_cancel_btn.text = "Cancel"
	_cancel_btn.disabled = true
	_cancel_btn.pressed.connect(cancel_audit)
	top_bar.add_child(_cancel_btn)

	_profile_opt = OptionButton.new()
	for p in ["balanced", "low_spec", "high_detail"]:
		_profile_opt.add_item(p)
	top_bar.add_child(_profile_opt)

	_export_btn = Button.new()
	_export_btn.text = "Export Report (user://)"
	_export_btn.disabled = true
	_export_btn.pressed.connect(
		func() -> void:
			export_audit_bundle(ProjectSettings.globalize_path("user://asset_audit_export"))
	)
	top_bar.add_child(_export_btn)

	_progress_bar = ProgressBar.new()
	_progress_bar.custom_minimum_size = Vector2(140, 22)
	top_bar.add_child(_progress_bar)

	_status_lbl = Label.new()
	_status_lbl.text = "Idle — ready to scan."
	top_bar.add_child(_status_lbl)
	add_child(top_bar)

	var filter_bar := HBoxContainer.new()
	_search_edit = LineEdit.new()
	_search_edit.placeholder_text = "Filter path, code, or message..."
	_search_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_search_edit.text_changed.connect(func(_t: String) -> void: _refresh_trees())
	filter_bar.add_child(_search_edit)

	_severity_opt = OptionButton.new()
	for s in SEVERITY_OPTIONS:
		_severity_opt.add_item(s)
	_severity_opt.item_selected.connect(func(_i: int) -> void: _refresh_trees())
	filter_bar.add_child(_severity_opt)

	_category_opt = OptionButton.new()
	for c in CATEGORY_OPTIONS:
		_category_opt.add_item(c)
	_category_opt.item_selected.connect(func(_i: int) -> void: _refresh_trees())
	filter_bar.add_child(_category_opt)
	add_child(filter_bar)

	_summary_lbl = Label.new()
	_summary_lbl.text = "No audit executed yet."
	add_child(_summary_lbl)

	var split := HSplitContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	var tabs := TabContainer.new()
	tabs.size_flags_horizontal = Control.SIZE_EXPAND_FILL

	_assets_tree = Tree.new()
	_assets_tree.name = "Assets"
	_assets_tree.columns = 4
	_assets_tree.set_column_titles_visible(true)
	_assets_tree.set_column_title(0, "Asset Path")
	_assets_tree.set_column_title(1, "Category")
	_assets_tree.set_column_title(2, "Metrics")
	_assets_tree.set_column_title(3, "Issues")
	_assets_tree.hide_root = true
	_assets_tree.item_selected.connect(_on_asset_selected)
	tabs.add_child(_assets_tree)

	_findings_tree = Tree.new()
	_findings_tree.name = "Findings"
	_findings_tree.columns = 4
	_findings_tree.set_column_titles_visible(true)
	_findings_tree.set_column_title(0, "Severity")
	_findings_tree.set_column_title(1, "Code")
	_findings_tree.set_column_title(2, "Asset")
	_findings_tree.set_column_title(3, "Message")
	_findings_tree.hide_root = true
	_findings_tree.item_selected.connect(_on_finding_selected)
	tabs.add_child(_findings_tree)
	split.add_child(tabs)

	var detail_box := VBoxContainer.new()
	detail_box.custom_minimum_size = Vector2(260, 160)
	_locate_btn = Button.new()
	_locate_btn.text = "Locate in Editor FileSystem"
	_locate_btn.disabled = true
	_locate_btn.pressed.connect(request_locate_selected)
	detail_box.add_child(_locate_btn)

	_detail_text = RichTextLabel.new()
	_detail_text.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_detail_text.text = "Select an asset or finding to inspect details."
	detail_box.add_child(_detail_text)
	split.add_child(detail_box)
	add_child(split)


func _on_scan_finished() -> void:
	_scan_btn.disabled = false
	_cancel_btn.disabled = true
	_export_btn.disabled = false
	var rep := _scanner.get_report()
	var sum_d: Dictionary = rep.get("summary", {})
	_status_lbl.text = "Completed"
	_summary_lbl.text = (
		"Files: %d | Errors: %d | Warnings: %d | Info: %d | Disk: %d B | Est. VRAM: %d B | Tris: %d"
		% [
			int(sum_d.get("total_files", 0)),
			int(sum_d.get("error_count", 0)),
			int(sum_d.get("warning_count", 0)),
			int(sum_d.get("info_count", 0)),
			int(sum_d.get("total_disk_bytes", 0)),
			int(sum_d.get("total_estimated_gpu_vram_bytes", 0)),
			int(sum_d.get("total_triangles_exact", 0)),
		]
	)
	_refresh_trees()
	scan_completed.emit(rep)


func _refresh_trees() -> void:
	var rep := _scanner.get_report()
	var q := _search_edit.text.strip_edges().to_lower()
	var sev_f := str(SEVERITY_OPTIONS[_severity_opt.selected])
	var cat_f := str(CATEGORY_OPTIONS[_category_opt.selected])

	_assets_tree.clear()
	var a_root := _assets_tree.create_item()
	var assets_arr: Array = rep.get("assets", [])
	for item in assets_arr:
		var ad: Dictionary = item
		if not _asset_matches_filter(ad, q, sev_f, cat_f):
			continue
		var ti := _assets_tree.create_item(a_root)
		ti.set_text(0, str(ad["relative_path"]))
		ti.set_text(1, str(ad["category"]))
		ti.set_text(2, _format_asset_metric(ad))
		ti.set_text(3, str((ad["findings"] as Array).size()))
		ti.set_metadata(0, ad)

	_findings_tree.clear()
	var f_root := _findings_tree.create_item()
	var findings_arr: Array = rep.get("findings", [])
	for fitem in findings_arr:
		var fd: Dictionary = fitem
		if not _finding_matches_filter(fd, q, sev_f, cat_f):
			continue
		var fi := _findings_tree.create_item(f_root)
		fi.set_text(0, str(fd["severity"]).to_upper())
		fi.set_text(1, str(fd["code"]))
		fi.set_text(2, str(fd["asset_path"]))
		fi.set_text(3, str(fd["message"]))
		fi.set_metadata(0, fd)


func _asset_matches_filter(ad: Dictionary, q: String, sev_f: String, cat_f: String) -> bool:
	if cat_f != "all" and str(ad["category"]) != cat_f:
		return false
	if not q.is_empty() and not str(ad["relative_path"]).to_lower().contains(q):
		return false
	if sev_f != "all":
		var f_arr: Array = ad["findings"]
		var matched_sev := false
		for f in f_arr:
			if str((f as Dictionary)["severity"]) == sev_f:
				matched_sev = true
		if not matched_sev:
			return false
	return true


func _finding_matches_filter(fd: Dictionary, q: String, sev_f: String, cat_f: String) -> bool:
	if sev_f != "all" and str(fd["severity"]) != sev_f:
		return false
	if cat_f != "all" and str(fd["category"]) != cat_f:
		return false
	if not q.is_empty():
		var hay := (
			(str(fd["asset_path"]) + " " + str(fd["code"]) + " " + str(fd["message"])).to_lower()
		)
		if not hay.contains(q):
			return false
	return true


func _format_asset_metric(ad: Dictionary) -> String:
	var gm: Dictionary = ad.get("geometry", {})
	if gm.has("triangle_count"):
		return "%d tris" % int(gm["triangle_count"])
	var tx: Dictionary = ad.get("texture", {})
	if tx.has("width"):
		return "%dx%d" % [int(tx["width"]), int(tx["height"])]
	return "%d B" % int(ad.get("size_bytes", 0))


func _on_asset_selected() -> void:
	var sel := _assets_tree.get_selected()
	if sel != null:
		_show_asset_details(sel.get_metadata(0))


func _on_finding_selected() -> void:
	var sel := _findings_tree.get_selected()
	if sel == null:
		return
	var fd: Dictionary = sel.get_metadata(0)
	var p := str(fd.get("asset_path", ""))
	_selected_res_uri = "res://" + p if not p.is_empty() else ""
	_locate_btn.disabled = _selected_res_uri.is_empty()
	_detail_text.text = (
		"Finding: [%s] %s\nCategory: %s\nAsset: %s\n\n%s"
		% [
			str(fd["severity"]).to_upper(),
			str(fd["code"]),
			str(fd["category"]),
			p,
			str(fd["message"]),
		]
	)


func _show_asset_details(meta: Variant) -> void:
	if typeof(meta) != TYPE_DICTIONARY:
		return
	var ad: Dictionary = meta
	_selected_res_uri = str(ad.get("res_uri", ""))
	_locate_btn.disabled = _selected_res_uri.is_empty()
	var gm: Dictionary = ad.get("geometry", {})
	var tx: Dictionary = ad.get("texture", {})
	var pv: Dictionary = ad.get("provenance", {})
	var dp: Array = ad.get("dependencies", [])
	var lines := PackedStringArray(
		[
			"Path: " + str(ad["relative_path"]),
			"Category: " + str(ad["category"]),
			"Disk Bytes (exact): " + str(ad["size_bytes"]),
			"SHA-256: " + str(ad["sha256"]).substr(0, 16) + "...",
		]
	)
	if not gm.is_empty():
		(
			lines
			. append(
				(
					"Geometry: tris=%s verts=%s precision=%s"
					% [
						str(gm.get("triangle_count", "n/a")),
						str(gm.get("vertex_count", "n/a")),
						str(gm.get("measurement_precision", "n/a")),
					]
				)
			)
		)
	if not tx.is_empty():
		(
			lines
			. append(
				(
					"Texture: %sx%s | Est. VRAM: %s B (estimate)"
					% [
						str(tx.get("width", "?")),
						str(tx.get("height", "?")),
						str(tx.get("estimated_gpu_vram_bytes", 0)),
					]
				)
			)
		)
	lines.append("Dependencies: " + str(dp.size()))
	lines.append("SPDX License: " + str(pv.get("license_id", "undocumented")))
	_detail_text.text = "\n".join(lines)
