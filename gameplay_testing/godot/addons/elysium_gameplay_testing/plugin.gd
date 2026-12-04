@tool
extends EditorPlugin

const PanelScript := preload("res://addons/elysium_gameplay_testing/gameplay_test_editor_panel.gd")

var _dock_panel: Control = null


func _enter_tree() -> void:
	# SECURITY INVARIANT: Never auto-run any gameplay scenario on project or plugin load!
	_dock_panel = PanelScript.new()
	if _dock_panel.has_method("set_undo_redo"):
		_dock_panel.call("set_undo_redo", get_undo_redo())
	add_control_to_bottom_panel(_dock_panel, "Gameplay Testing")


func _exit_tree() -> void:
	if _dock_panel != null:
		remove_control_from_bottom_panel(_dock_panel)
		_dock_panel.queue_free()
		_dock_panel = null
