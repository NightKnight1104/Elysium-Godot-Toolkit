@tool
extends EditorPlugin

const PanelScript := preload("res://addons/elysium_savegame/savegame_editor_panel.gd")

var _panel: Control = null


func _enter_tree() -> void:
	_panel = PanelScript.new()
	_panel.name = "SavegameAnalyzer"
	add_control_to_bottom_panel(_panel, "Savegame Analyzer")


func _exit_tree() -> void:
	if _panel != null:
		remove_control_from_bottom_panel(_panel)
		_panel.queue_free()
		_panel = null
