@tool
extends EditorPlugin

var _panel: ElysiumAssetAuditPanel


func _enter_tree() -> void:
	_panel = ElysiumAssetAuditPanel.new()
	_panel.locate_in_filesystem_requested.connect(_on_locate_in_filesystem)
	add_control_to_bottom_panel(_panel, "Asset Audit")


func _exit_tree() -> void:
	if _panel != null:
		remove_control_from_bottom_panel(_panel)
		_panel.queue_free()
		_panel = null


func _on_locate_in_filesystem(res_path: String) -> void:
	if res_path.is_empty():
		return
	var dock := EditorInterface.get_file_system_dock()
	if dock != null and FileAccess.file_exists(res_path):
		dock.navigate_to_path(res_path)
