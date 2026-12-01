@tool
class_name ElysiumNavigationEditorPanel
extends VBoxContainer

var undo_redo: Object = null
var live_coordinator: ElysiumNavigationCoordinator = null

var config_state := {
	"lod0_max_dist": 20.0,
	"lod1_max_dist": 45.0,
	"lod2_max_dist": 90.0,
	"max_requests_per_frame": 16,
	"soft_cpu_budget_usec": 1500,
}

var _mode_label: Label = null
var _summary_box: RichTextLabel = null
var _agents_list: ItemList = null


func _ready() -> void:
	_build_ui()
	refresh_view()


func attach_live_coordinator(coord: ElysiumNavigationCoordinator) -> void:
	live_coordinator = coord
	refresh_view()


func detach_live_coordinator() -> void:
	live_coordinator = null
	refresh_view()


func is_live_runtime_connected() -> bool:
	return live_coordinator != null


func apply_config_parameter(param_key: String, new_value: Variant) -> bool:
	if not config_state.has(param_key):
		return false
	var old_value: Variant = config_state[param_key]
	if old_value == new_value:
		return true

	# Support EditorUndoRedoManager (or compatible undo/redo duck-typed object) when available!
	if undo_redo != null and undo_redo.has_method("create_action"):
		undo_redo.call("create_action", "Set Navigation AI " + param_key)
		undo_redo.call("add_do_method", self, "_set_config_raw", param_key, new_value)
		undo_redo.call("add_undo_method", self, "_set_config_raw", param_key, old_value)
		undo_redo.call("commit_action")
	else:
		_set_config_raw(param_key, new_value)
	return true


func build_panel_snapshot() -> Dictionary:
	if live_coordinator == null:
		return {
			"data_source": "static_editor_configuration",
			"live_connected": false,
			"disclaimer":
			(
				"Showing static editor configuration only; attach a running "
				+ "ElysiumNavigationCoordinator for live runtime telemetry."
			),
			"config": config_state.duplicate(true),
		}
	var snap := live_coordinator.build_full_diagnostics_snapshot()
	snap["data_source"] = "live_runtime_coordinator"
	snap["live_connected"] = true
	snap["config"] = config_state.duplicate(true)
	return snap


func export_report_to_user_dir(user_path: String, fmt: String = "json") -> bool:
	if not user_path.begins_with("user://"):
		return false
	var snap := build_panel_snapshot()
	var global_p := ProjectSettings.globalize_path(user_path)
	DirAccess.make_dir_recursive_absolute(global_p.get_base_dir())

	var text := ""
	if fmt == "json":
		text = JSON.stringify(snap, "  ") + "\n"
	elif fmt == "csv":
		var live_d: Dictionary = snap.get("live_state", {})
		var ag_d: Dictionary = live_d.get("agents", {})
		text = (
			"data_source,live_connected,registered_agents,pending_path_requests\n"
			+ (
				"%s,%s,%d,%d\n"
				% [
					str(snap.get("data_source", "static")),
					str(snap.get("live_connected", false)),
					int(ag_d.get("registered_agents", 0)),
					int(live_d.get("pending_path_requests", 0)),
				]
			)
		)
	elif fmt == "html":
		text = (
			'<!DOCTYPE html><html><head><meta charset="utf-8">'
			+ "<title>Navigation &amp; AI Report</title></head><body>"
			+ (
				"<h1>Navigation &amp; AI Inspector</h1><p>Source: %s</p></body></html>\n"
				% [_html_safe(str(snap.get("data_source", "")))]
			)
		)
	else:
		return false

	var f := FileAccess.open(global_p, FileAccess.WRITE)
	if f == null:
		return false
	f.store_string(text)
	f.flush()
	f.close()
	return true


func refresh_view() -> void:
	_build_ui()
	if _mode_label == null or _summary_box == null or _agents_list == null:
		return
	if live_coordinator == null:
		_mode_label.text = "MODE: STATIC EDITOR CONFIGURATION (No live game attached)"
		_summary_box.text = (
			"Budgets: %d req/frame, %d usec soft CPU | AI-LOD: %.0f / %.0f / %.0fm"
			% [
				int(config_state["max_requests_per_frame"]),
				int(config_state["soft_cpu_budget_usec"]),
				float(config_state["lod0_max_dist"]),
				float(config_state["lod1_max_dist"]),
				float(config_state["lod2_max_dist"]),
			]
		)
		_agents_list.clear()
		_agents_list.add_item(
			"[Static mode] Profiles: standard_humanoid, heavy_construct, fast_scout"
		)
		return

	_mode_label.text = "MODE: LIVE RUNTIME COORDINATOR SNAPSHOT"
	var snap := live_coordinator.build_full_diagnostics_snapshot()
	var live_s: Dictionary = snap["live_state"]
	var world_s: Dictionary = live_s["world"]
	var ag_s: Dictionary = live_s["agents"]
	var stuck_arr: Array = live_s["stuck_agents"]
	_summary_box.text = (
		"Maps: %d | Regions: %d | Agents: %d/%d | Pending Paths: %d | Stuck: %d"
		% [
			int(world_s["map_count"]),
			int(world_s["region_count"]),
			int(ag_s["active_agents"]),
			int(ag_s["registered_agents"]),
			int(live_s["pending_path_requests"]),
			stuck_arr.size(),
		]
	)
	_agents_list.clear()
	for stuck_id in stuck_arr:
		_agents_list.add_item("[STUCK] " + str(stuck_id))


func _set_config_raw(param_key: String, val: Variant) -> void:
	config_state[param_key] = val
	if live_coordinator != null:
		if param_key == "lod0_max_dist":
			live_coordinator.lod_controller.lod0_max_dist = float(val)
		elif param_key == "lod1_max_dist":
			live_coordinator.lod_controller.lod1_max_dist = float(val)
		elif param_key == "lod2_max_dist":
			live_coordinator.lod_controller.lod2_max_dist = float(val)
		elif param_key == "max_requests_per_frame":
			live_coordinator.path_scheduler.max_requests_per_frame = int(val)
		elif param_key == "soft_cpu_budget_usec":
			live_coordinator.path_scheduler.soft_cpu_budget_usec = int(val)
	refresh_view()


func _build_ui() -> void:
	if _mode_label != null:
		return
	_mode_label = Label.new()
	_mode_label.text = "MODE: STATIC EDITOR CONFIGURATION (No live game attached)"
	add_child(_mode_label)

	_summary_box = RichTextLabel.new()
	_summary_box.fit_content = true
	_summary_box.custom_minimum_size = Vector2(0, 48)
	add_child(_summary_box)

	_agents_list = ItemList.new()
	_agents_list.custom_minimum_size = Vector2(0, 110)
	_agents_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_child(_agents_list)


static func _html_safe(s: String) -> String:
	return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
