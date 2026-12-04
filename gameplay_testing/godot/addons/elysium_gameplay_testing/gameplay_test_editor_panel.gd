@tool
class_name ElysiumGameplayTestEditorPanel
extends VBoxContainer

var auto_executed_on_open := false

var _undo_redo: Object = null
var _registry := ElysiumScenarioAndContext.new()
var _filter_edit: LineEdit = null
var _scenario_list: ItemList = null
var _details_label: RichTextLabel = null
var _mode_badge: Label = null


func _ready() -> void:
	name = "GameplayTestingDock"
	custom_minimum_size = Vector2(520.0, 240.0)
	_build_ui()


func set_undo_redo(undo_redo_mgr: Object) -> void:
	_undo_redo = undo_redo_mgr


func get_registry() -> ElysiumScenarioAndContext:
	return _registry


func load_scenarios_from_dir_static(global_dir_path: String) -> int:
	# Static JSON parsing ONLY: never instantiates scenes or executes external scripts.
	if (
		ElysiumProfileAndSaveTesting.is_path_symlink(global_dir_path)
		or not DirAccess.dir_exists_absolute(global_dir_path)
	):
		return 0
	var da := DirAccess.open(global_dir_path)
	if da == null:
		return 0
	var loaded := 0
	da.list_dir_begin()
	var fname := da.get_next()
	while not fname.is_empty():
		if not da.current_is_dir() and fname.ends_with(".json"):
			var full := global_dir_path.path_join(fname)
			var res := _registry.load_scenario_json_file(full, false)
			if bool(res.get("ok", false)):
				loaded += 1
		fname = da.get_next()
	da.list_dir_end()
	refresh_scenario_list()
	return loaded


func refresh_scenario_list() -> void:
	if _scenario_list == null:
		return
	_scenario_list.clear()
	var query := _filter_edit.text.strip_edges() if _filter_edit != null else ""
	var items := _registry.select_scenarios("", query)
	for doc in items:
		var sid := str(doc["scenario_id"])
		var step_cnt := (doc.get("steps", []) as Array).size()
		var idx := _scenario_list.add_item("%s (%d steps)" % [sid, step_cnt])
		_scenario_list.set_item_metadata(idx, sid)


func apply_skip_reason_with_undo(scenario_id: String, new_skip_reason: String) -> bool:
	var doc := _registry.get_scenario(scenario_id)
	if doc.is_empty():
		return false
	var old_reason := str(doc.get("skip_reason", ""))
	if _undo_redo != null and _undo_redo.has_method("create_action"):
		_undo_redo.call("create_action", "Update Scenario Skip Reason")
		_undo_redo.call(
			"add_do_method", self, "_set_scenario_skip_internal", scenario_id, new_skip_reason
		)
		_undo_redo.call(
			"add_undo_method", self, "_set_scenario_skip_internal", scenario_id, old_reason
		)
		_undo_redo.call("commit_action")
		return true
	_set_scenario_skip_internal(scenario_id, new_skip_reason)
	return true


func inspect_repro_bundle(global_bundle_path: String) -> Dictionary:
	var loaded := ElysiumFailureAndRegression.FailureReproductionRecorder.load_repro_bundle(
		global_bundle_path
	)
	if bool(loaded.get("ok", false)) and _details_label != null:
		var b: Dictionary = loaded["bundle"]
		_details_label.text = (
			"[b]Repro Bundle:[/b] %s\nStatus: %s | Failed Step: %s | Seed: %s\nMessage: %s"
			% [
				str(b.get("scenario_id", "")),
				str(b.get("status", "")),
				str(b.get("failed_step_id", "")),
				str(b.get("seed", "")),
				str(b.get("message", "")),
			]
		)
	return loaded


func _set_scenario_skip_internal(scenario_id: String, reason: String) -> void:
	var doc := _registry.get_scenario(scenario_id)
	if doc.is_empty():
		return
	doc["skip_reason"] = reason
	_registry.register_scenario(doc, false)
	refresh_scenario_list()


func _build_ui() -> void:
	var header := HBoxContainer.new()
	var title := Label.new()
	title.text = "Elysium Gameplay Testing"
	header.add_child(title)

	_mode_badge = Label.new()
	_mode_badge.text = " [Static Inspector Safe | E2E Runs Use Isolated Subprocess] "
	header.add_child(_mode_badge)

	_filter_edit = LineEdit.new()
	_filter_edit.placeholder_text = "Filter scenario ID..."
	_filter_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_filter_edit.text_changed.connect(func(_t: String) -> void: refresh_scenario_list())
	header.add_child(_filter_edit)
	add_child(header)

	var split := HSplitContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL

	_scenario_list = ItemList.new()
	_scenario_list.custom_minimum_size = Vector2(220.0, 140.0)
	_scenario_list.item_selected.connect(_on_scenario_selected)
	split.add_child(_scenario_list)

	_details_label = RichTextLabel.new()
	_details_label.bbcode_enabled = true
	_details_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_details_label.text = (
		"No scenarios auto-executed. Load JSON scenarios statically or run E2E suites via "
		+ "`gameplay-test run --allow-project-execution`."
	)
	split.add_child(_details_label)
	add_child(split)


func _on_scenario_selected(idx: int) -> void:
	if _scenario_list == null or _details_label == null:
		return
	var sid := str(_scenario_list.get_item_metadata(idx))
	var doc := _registry.get_scenario(sid)
	if doc.is_empty():
		return
	_details_label.text = (
		"[b]%s[/b] (%s)\nTags: %s | Seed: %s | Timeout: %ss | Restart Required: %s\nSteps: %d"
		% [
			str(doc.get("name", sid)),
			sid,
			str(doc.get("tags", [])),
			str(doc.get("seed", 42)),
			str(doc.get("timeout_sec", 15.0)),
			str(doc.get("requires_process_restart", false)),
			(doc.get("steps", []) as Array).size(),
		]
	)
