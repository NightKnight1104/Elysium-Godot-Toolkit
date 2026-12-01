@tool
class_name ElysiumSavegameEditorPanel
extends VBoxContainer

const MAX_PREVIEW_DEPTH := 8
const MAX_PREVIEW_NODES := 150

var storage := ElysiumTransactionalStorage.new()
var serializer := ElysiumSaveSerializer.new()
var migrator := ElysiumSaveMigrator.new()
var schema_validators := {}

var _root_input: LineEdit = null
var _summary_label: RichTextLabel = null
var _payload_tree: Tree = null
var _findings_list: ItemList = null
var _last_inspection := {}
var _rendered_nodes := 0


func _ready() -> void:
	_build_ui()


func configure_save_root(global_dir: String) -> bool:
	var ok := storage.configure_root(global_dir)
	if _root_input != null:
		_root_input.text = global_dir
	return ok


func get_profiles_and_slots_overview() -> Dictionary:
	var profiles := storage.list_profiles()
	var slots_by_profile := {}
	for p in profiles:
		var pid := str(p.get("profile_id", ""))
		slots_by_profile[pid] = storage.list_slots(pid)
	return {
		"read_only_mode": true,
		"profile_count": profiles.size(),
		"profiles": profiles,
		"slots_by_profile": slots_by_profile,
	}


func inspect_save_file(global_file_path: String) -> Dictionary:
	if not FileAccess.file_exists(global_file_path):
		return {"ok": false, "error": "file_not_found", "read_only": true}
	var raw := FileAccess.get_file_as_string(global_file_path)
	var parsed := serializer.parse_strict_json(raw)
	if not bool(parsed["ok"]):
		var bad := {
			"ok": false,
			"read_only": true,
			"file_path": global_file_path,
			"integrity_valid": false,
			"error": str(parsed["error"]),
		}
		_last_inspection = bad
		_refresh_ui_from_inspection(bad, {})
		return bad

	var doc: Dictionary = parsed["value"]
	var ver_res := serializer.verify_container_integrity(doc)
	var s_ver := int(doc.get("schema_version", 1))
	var findings: Array = []
	var schema_ok := true
	if schema_validators.has(s_ver) and doc.has("payload"):
		var v: ElysiumSaveSchemaValidator = schema_validators[s_ver]
		var v_out := v.validate_payload(doc["payload"] as Dictionary)
		schema_ok = bool(v_out["valid"])
		findings = v_out["findings"]

	var pid := str(doc.get("profile_id", ""))
	var sid := str(doc.get("slot_id", ""))
	var backups: Array[Dictionary] = []
	if not storage.save_root_global.is_empty() and not pid.is_empty() and not sid.is_empty():
		backups = storage.list_backups(pid, sid)

	var info := {
		"ok": bool(ver_res["valid"]) and schema_ok,
		"read_only": true,
		"file_path": global_file_path,
		"format_version": str(doc.get("format_version", "")),
		"schema_version": s_ver,
		"profile_id": pid,
		"slot_id": sid,
		"display_name": str(doc.get("display_name", "")),
		"transaction_generation": int(doc.get("transaction_generation", 0)),
		"integrity_valid": bool(ver_res["valid"]),
		"integrity_error": str(ver_res.get("error", "")),
		"schema_valid": schema_ok,
		"findings": findings,
		"backups": backups,
	}
	_last_inspection = info
	_refresh_ui_from_inspection(info, doc.get("payload", {}) as Dictionary)
	return info


func run_dry_migration_preview(global_file_path: String, target_version: int) -> Dictionary:
	if not FileAccess.file_exists(global_file_path):
		return {"ok": false, "error": "file_not_found", "dry_run": true}
	var parsed := serializer.parse_strict_json(FileAccess.get_file_as_string(global_file_path))
	if not bool(parsed["ok"]):
		return {"ok": false, "error": str(parsed["error"]), "dry_run": true}
	var doc: Dictionary = parsed["value"]
	var mig := migrator.migrate_container(doc, target_version, schema_validators, false)
	mig["dry_run"] = true
	if bool(mig["ok"]):
		mig["diff"] = migrator.compare_containers(doc, mig["container"] as Dictionary)
	return mig


func compare_two_files(path_a: String, path_b: String) -> Dictionary:
	var pa := serializer.parse_strict_json(FileAccess.get_file_as_string(path_a))
	var pb := serializer.parse_strict_json(FileAccess.get_file_as_string(path_b))
	if not bool(pa["ok"]) or not bool(pb["ok"]):
		return {"ok": false, "error": "parse_failed"}
	var diff := migrator.compare_containers(pa["value"] as Dictionary, pb["value"] as Dictionary)
	diff["ok"] = true
	return diff


func export_inspection_report(target_user_path: String, fmt: String = "json") -> bool:
	if not target_user_path.begins_with("user://") or _last_inspection.is_empty():
		return false
	var global_out := ProjectSettings.globalize_path(target_user_path)
	DirAccess.make_dir_recursive_absolute(global_out.get_base_dir())
	var body := ""
	if fmt == "json":
		body = JSON.stringify(_last_inspection, "  ") + "\n"
	elif fmt == "csv":
		body = (
			"profile_id,slot_id,schema_version,integrity_valid,schema_valid\n"
			+ (
				"%s,%s,%d,%s,%s\n"
				% [
					_csv_safe(str(_last_inspection.get("profile_id", ""))),
					_csv_safe(str(_last_inspection.get("slot_id", ""))),
					int(_last_inspection.get("schema_version", 0)),
					str(_last_inspection.get("integrity_valid", false)),
					str(_last_inspection.get("schema_valid", false)),
				]
			)
		)
	elif fmt == "html":
		body = (
			'<!DOCTYPE html><html><head><meta charset="utf-8">'
			+ "<title>Savegame Inspection</title></head><body><h1>Savegame Inspection</h1>"
			+ (
				"<p>Slot: %s / Schema v%d / Integrity: %s</p></body></html>\n"
				% [
					_html_safe(str(_last_inspection.get("slot_id", ""))),
					int(_last_inspection.get("schema_version", 0)),
					str(_last_inspection.get("integrity_valid", false)),
				]
			)
		)
	else:
		return false

	var f := FileAccess.open(global_out, FileAccess.WRITE)
	if f == null:
		return false
	f.store_string(body)
	f.flush()
	f.close()
	return true


func get_rendered_tree_node_count() -> int:
	return _rendered_nodes


func _build_ui() -> void:
	if _root_input != null:
		return
	var header := HBoxContainer.new()
	var title := Label.new()
	title.text = "Elysium Savegame Analyzer (Read-Only Default)"
	header.add_child(title)
	_root_input = LineEdit.new()
	_root_input.placeholder_text = "Save root directory..."
	_root_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_root_input.editable = false
	header.add_child(_root_input)
	add_child(header)

	_summary_label = RichTextLabel.new()
	_summary_label.custom_minimum_size = Vector2(0, 56)
	_summary_label.fit_content = true
	_summary_label.text = "Select a savegame to inspect metadata, SHA-256, schema, and backups."
	add_child(_summary_label)

	var split := HSplitContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_payload_tree = Tree.new()
	_payload_tree.columns = 2
	_payload_tree.set_column_title(0, "Field")
	_payload_tree.set_column_title(1, "Value (Bounded Preview)")
	_payload_tree.column_titles_visible = true
	_payload_tree.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_payload_tree.custom_minimum_size = Vector2(240, 140)
	split.add_child(_payload_tree)

	_findings_list = ItemList.new()
	_findings_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_findings_list.custom_minimum_size = Vector2(220, 140)
	split.add_child(_findings_list)
	add_child(split)


func _refresh_ui_from_inspection(info: Dictionary, payload: Dictionary) -> void:
	if _summary_label == null or _payload_tree == null or _findings_list == null:
		return
	_summary_label.text = (
		"Profile: %s | Slot: %s | Schema v%s | Integrity: %s | Backups: %d"
		% [
			str(info.get("profile_id", "-")),
			str(info.get("slot_id", "-")),
			str(info.get("schema_version", "-")),
			"VALID" if bool(info.get("integrity_valid", false)) else "CORRUPTED",
			(info.get("backups", []) as Array).size(),
		]
	)
	_payload_tree.clear()
	_rendered_nodes = 0
	var root_item := _payload_tree.create_item()
	root_item.set_text(0, "payload")
	root_item.set_text(1, "{...}")
	_populate_tree_bounded(root_item, payload, 1)

	_findings_list.clear()
	for f_v in info.get("findings", []):
		var f: Dictionary = f_v
		(
			_findings_list
			. add_item(
				(
					"[%s] %s: %s"
					% [
						str(f.get("severity", "info")).to_upper(),
						str(f.get("path", "$")),
						str(f.get("message", "")),
					]
				)
			)
		)


func _populate_tree_bounded(parent: TreeItem, node_val: Variant, depth: int) -> void:
	if _rendered_nodes >= MAX_PREVIEW_NODES or depth > MAX_PREVIEW_DEPTH:
		var trunc := _payload_tree.create_item(parent)
		trunc.set_text(0, "...")
		trunc.set_text(1, "[preview truncated safely]")
		return
	if typeof(node_val) == TYPE_DICTIONARY:
		var d: Dictionary = node_val
		var keys := d.keys()
		keys.sort()
		for k_v in keys:
			if _rendered_nodes >= MAX_PREVIEW_NODES:
				break
			var k := str(k_v)
			var child := _payload_tree.create_item(parent)
			_rendered_nodes += 1
			child.set_text(0, k)
			var v: Variant = d[k]
			if typeof(v) in [TYPE_DICTIONARY, TYPE_ARRAY]:
				child.set_text(1, "{...}" if typeof(v) == TYPE_DICTIONARY else "[...]")
				_populate_tree_bounded(child, v, depth + 1)
			else:
				child.set_text(1, str(v).substr(0, 120))
	elif typeof(node_val) == TYPE_ARRAY:
		var arr: Array = node_val
		for i in range(arr.size()):
			if _rendered_nodes >= MAX_PREVIEW_NODES:
				break
			var child := _payload_tree.create_item(parent)
			_rendered_nodes += 1
			child.set_text(0, "[%d]" % i)
			var v: Variant = arr[i]
			if typeof(v) in [TYPE_DICTIONARY, TYPE_ARRAY]:
				child.set_text(1, "{...}" if typeof(v) == TYPE_DICTIONARY else "[...]")
				_populate_tree_bounded(child, v, depth + 1)
			else:
				child.set_text(1, str(v).substr(0, 120))


static func _csv_safe(raw: String) -> String:
	var stripped := raw.strip_edges(true, false)
	if not stripped.is_empty() and stripped[0] in ["=", "+", "-", "@"]:
		return "'" + raw
	return raw


static func _html_safe(raw: String) -> String:
	return raw.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace(
		'"', "&quot;"
	)
