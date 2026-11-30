@tool
class_name ElysiumWorldStreamingPanel
extends VBoxContainer

const LOD_PRESETS := {
	"balanced": [45.0, 95.0, 160.0],
	"low_spec": [25.0, 55.0, 95.0],
	"high_detail": [75.0, 150.0, 260.0],
}

var _target_manager: ElysiumWorldStreamingManager
var _undo_redo: Object

var _status_lbl: Label
var _chunk_size_spin: SpinBox
var _radius_spin: SpinBox
var _margin_spin: SpinBox
var _max_active_spin: SpinBox
var _budget_usec_spin: SpinBox
var _lod_preset_opt: OptionButton
var _apply_btn: Button
var _manifest_edit: LineEdit
var _validate_btn: Button
var _diag_text: RichTextLabel


func _ready() -> void:
	name = "WorldStreamingPanel"
	custom_minimum_size = Vector2(640, 250)
	_build_ui()


func bind_undo_redo(undo_redo_mgr: Object) -> void:
	_undo_redo = undo_redo_mgr


func set_target_manager(mgr: ElysiumWorldStreamingManager) -> void:
	_target_manager = mgr
	if _target_manager == null:
		_status_lbl.text = "Select an ElysiumWorldStreamingManager node to configure."
		_apply_btn.disabled = true
		return
	_chunk_size_spin.value = _target_manager.chunk_size
	_radius_spin.value = _target_manager.active_radius_chunks
	_margin_spin.value = _target_manager.unload_margin_chunks
	_max_active_spin.value = _target_manager.budgets.max_active_chunks
	_budget_usec_spin.value = _target_manager.budgets.main_thread_budget_usec
	_apply_btn.disabled = false
	_status_lbl.text = "Bound to: " + _target_manager.name
	refresh_diagnostics_view()


func apply_ui_changes_to_manager() -> bool:
	if _target_manager == null or not is_instance_valid(_target_manager):
		return false
	var new_cs := float(_chunk_size_spin.value)
	var new_rad := int(_radius_spin.value)
	var new_mar := int(_margin_spin.value)

	if _undo_redo != null and _undo_redo.has_method("create_action"):
		_undo_redo.call("create_action", "Configure World Streaming")
		_undo_redo.call("add_do_property", _target_manager, "chunk_size", new_cs)
		_undo_redo.call(
			"add_undo_property", _target_manager, "chunk_size", _target_manager.chunk_size
		)
		_undo_redo.call("add_do_property", _target_manager, "active_radius_chunks", new_rad)
		_undo_redo.call(
			"add_undo_property",
			_target_manager,
			"active_radius_chunks",
			_target_manager.active_radius_chunks
		)
		_undo_redo.call("add_do_property", _target_manager, "unload_margin_chunks", new_mar)
		_undo_redo.call(
			"add_undo_property",
			_target_manager,
			"unload_margin_chunks",
			_target_manager.unload_margin_chunks
		)
		_undo_redo.call("add_do_method", _target_manager, "sync_settings_to_components")
		_undo_redo.call("add_undo_method", _target_manager, "sync_settings_to_components")
		_undo_redo.call("commit_action")
	else:
		_target_manager.chunk_size = new_cs
		_target_manager.active_radius_chunks = new_rad
		_target_manager.unload_margin_chunks = new_mar
		_target_manager.sync_settings_to_components()

	_target_manager.budgets.max_active_chunks = int(_max_active_spin.value)
	_target_manager.budgets.main_thread_budget_usec = int(_budget_usec_spin.value)

	var preset_name := _lod_preset_opt.get_item_text(_lod_preset_opt.selected)
	if LOD_PRESETS.has(preset_name):
		var bands_raw: Array = LOD_PRESETS[preset_name]
		var pf := PackedFloat32Array()
		for v in bands_raw:
			pf.append(float(v))
		_target_manager.lod_controller.configure_bands(pf, 4.0, pf[pf.size() - 1] * 1.5)

	_target_manager.update_gizmos()
	_status_lbl.text = "Applied settings (Undo/Redo supported)."
	refresh_diagnostics_view()
	return true


func validate_manifest_path(res_uri: String) -> Dictionary:
	if not ElysiumSpatialGrid.is_safe_res_uri(res_uri) or not FileAccess.file_exists(res_uri):
		_status_lbl.text = "Manifest invalid or missing: " + res_uri
		return {"valid": false, "errors": ["Invalid or missing res:// path"]}
	var f := FileAccess.open(res_uri, FileAccess.READ)
	if f == null:
		return {"valid": false, "errors": ["Unreadable manifest file"]}
	var parsed: Variant = JSON.parse_string(f.get_as_text())
	f.close()
	if typeof(parsed) != TYPE_DICTIONARY:
		_status_lbl.text = "Malformed JSON in manifest."
		return {"valid": false, "errors": ["Malformed JSON"]}
	var temp_grid := ElysiumSpatialGrid.new()
	var res := temp_grid.load_manifest_dict(parsed as Dictionary)
	_status_lbl.text = (
		"Manifest valid (%d chunks)." % int(res.get("chunk_count", 0))
		if bool(res["valid"])
		else "Manifest validation failed."
	)
	return res


func export_manager_config(global_file_path: String) -> bool:
	if _target_manager == null:
		return false
	DirAccess.make_dir_recursive_absolute(global_file_path.get_base_dir())
	var f := FileAccess.open(global_file_path, FileAccess.WRITE)
	if f == null:
		return false
	f.store_string(JSON.stringify(_target_manager.export_config_dict(), "  ") + "\n")
	f.close()
	_status_lbl.text = "Exported config JSON."
	return true


func import_manager_config(global_file_path: String) -> bool:
	if _target_manager == null or not FileAccess.file_exists(global_file_path):
		return false
	var f := FileAccess.open(global_file_path, FileAccess.READ)
	if f == null:
		return false
	var parsed: Variant = JSON.parse_string(f.get_as_text())
	f.close()
	if typeof(parsed) != TYPE_DICTIONARY:
		return false
	var ok := _target_manager.apply_config_dict(parsed as Dictionary)
	if ok:
		set_target_manager(_target_manager)
		_status_lbl.text = "Imported config JSON."
	return ok


func refresh_diagnostics_view() -> void:
	if _target_manager == null or not is_instance_valid(_target_manager):
		_diag_text.text = "No active manager selected."
		return
	var snap := _target_manager.get_diagnostics_snapshot()
	var cs: Dictionary = snap.get("chunk_states", {})
	var qs: Dictionary = snap.get("queue", {})
	var ca: Dictionary = snap.get("cache", {})
	var mm: Dictionary = snap.get("multimesh", {})
	var obs_cnt := _target_manager.get_registered_observers().size()
	_diag_text.text = (
		(
			"Observers: %d | Active Chunks: %s | Queued: %s | In-Flight: %s\n"
			% [
				obs_cnt,
				str(cs.get("ACTIVE", 0)),
				str(qs.get("queued_count", 0)),
				str(qs.get("in_flight_count", 0)),
			]
		)
		+ (
			"Cache Entries: %s (Hits: %s / Misses: %s) | MultiMesh Instances: %s"
			% [
				str(ca.get("cached_entry_count", 0)),
				str(ca.get("cache_hits", 0)),
				str(ca.get("cache_misses", 0)),
				str(mm.get("total_batched_instances", 0)),
			]
		)
	)


func get_diagnostics_text() -> String:
	return _diag_text.get_parsed_text()


func _build_ui() -> void:
	_status_lbl = Label.new()
	_status_lbl.text = "Select an ElysiumWorldStreamingManager node to configure."
	add_child(_status_lbl)

	var cfg_row := HBoxContainer.new()
	_chunk_size_spin = _make_spin(1.0, 4096.0, 64.0, "Chunk Size:")
	cfg_row.add_child(_chunk_size_spin.get_parent())
	_radius_spin = _make_spin(0.0, 32.0, 2.0, "Active Radius:")
	cfg_row.add_child(_radius_spin.get_parent())
	_margin_spin = _make_spin(0.0, 16.0, 1.0, "Unload Margin:")
	cfg_row.add_child(_margin_spin.get_parent())
	_max_active_spin = _make_spin(1.0, 4096.0, 64.0, "Max Active:")
	cfg_row.add_child(_max_active_spin.get_parent())
	_budget_usec_spin = _make_spin(100.0, 50000.0, 2000.0, "Budget (us):")
	cfg_row.add_child(_budget_usec_spin.get_parent())

	_lod_preset_opt = OptionButton.new()
	for p in ["balanced", "low_spec", "high_detail"]:
		_lod_preset_opt.add_item(p)
	cfg_row.add_child(_lod_preset_opt)

	_apply_btn = Button.new()
	_apply_btn.text = "Apply Settings"
	_apply_btn.disabled = true
	_apply_btn.pressed.connect(apply_ui_changes_to_manager)
	cfg_row.add_child(_apply_btn)
	add_child(cfg_row)

	var man_row := HBoxContainer.new()
	_manifest_edit = LineEdit.new()
	_manifest_edit.text = "res://demo/world_manifest.json"
	_manifest_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	man_row.add_child(_manifest_edit)
	_validate_btn = Button.new()
	_validate_btn.text = "Validate Manifest"
	_validate_btn.pressed.connect(func() -> void: validate_manifest_path(_manifest_edit.text))
	man_row.add_child(_validate_btn)
	var refresh_btn := Button.new()
	refresh_btn.text = "Refresh Diagnostics"
	refresh_btn.pressed.connect(refresh_diagnostics_view)
	man_row.add_child(refresh_btn)
	add_child(man_row)

	_diag_text = RichTextLabel.new()
	_diag_text.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_diag_text.text = "No diagnostics sampled yet."
	add_child(_diag_text)


func _make_spin(min_v: float, max_v: float, init_v: float, title: String) -> SpinBox:
	var box := HBoxContainer.new()
	var lbl := Label.new()
	lbl.text = title
	box.add_child(lbl)
	var sp := SpinBox.new()
	sp.min_value = min_v
	sp.max_value = max_v
	sp.value = init_v
	box.add_child(sp)
	return sp
