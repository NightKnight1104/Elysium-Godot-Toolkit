@tool
extends EditorPlugin

const PanelScript := preload("res://addons/elysium_navigation_ai/navigation_editor_panel.gd")
const GizmoScript := preload("res://addons/elysium_navigation_ai/navigation_agent_gizmo_3d.gd")

var _panel: Control = null
var _gizmo_plugin: EditorNode3DGizmoPlugin = null


func _enter_tree() -> void:
	_panel = PanelScript.new()
	_panel.name = "NavigationAIInspector"
	_panel.set("undo_redo", get_undo_redo())
	add_control_to_bottom_panel(_panel, "Navigation & AI")

	_gizmo_plugin = GizmoScript.new()
	add_node_3d_gizmo_plugin(_gizmo_plugin)


func _exit_tree() -> void:
	if _gizmo_plugin != null:
		remove_node_3d_gizmo_plugin(_gizmo_plugin)
		_gizmo_plugin = null
	if _panel != null:
		remove_control_from_bottom_panel(_panel)
		_panel.queue_free()
		_panel = null
