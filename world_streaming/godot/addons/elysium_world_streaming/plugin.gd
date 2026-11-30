@tool
extends EditorPlugin

var _panel: ElysiumWorldStreamingPanel
var _gizmo_plugin: ElysiumWorldStreamingGizmoPlugin


func _enter_tree() -> void:
	_gizmo_plugin = ElysiumWorldStreamingGizmoPlugin.new()
	add_node_3d_gizmo_plugin(_gizmo_plugin)

	_panel = ElysiumWorldStreamingPanel.new()
	_panel.bind_undo_redo(get_undo_redo())
	add_control_to_bottom_panel(_panel, "World Streaming")

	var sel := EditorInterface.get_selection()
	if sel != null:
		sel.selection_changed.connect(_on_selection_changed)


func _exit_tree() -> void:
	if _gizmo_plugin != null:
		remove_node_3d_gizmo_plugin(_gizmo_plugin)
		_gizmo_plugin = null
	if _panel != null:
		remove_control_from_bottom_panel(_panel)
		_panel.queue_free()
		_panel = null


func _on_selection_changed() -> void:
	if _panel == null:
		return
	var sel := EditorInterface.get_selection()
	if sel == null:
		return
	var nodes := sel.get_selected_nodes()
	for n in nodes:
		if n is ElysiumWorldStreamingManager:
			_panel.set_target_manager(n as ElysiumWorldStreamingManager)
			return
