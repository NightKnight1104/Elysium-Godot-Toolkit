@tool
extends EditorPlugin

const DockScript := preload("res://addons/elysium_character_animation/character_animation_dock.gd")

var _dock: Control = null


func _enter_tree() -> void:
	# Non-destructive startup invariant: never mutate scenes or execute project scripts on load.
	_dock = DockScript.new()
	if _dock.has_method("set_undo_redo"):
		_dock.call("set_undo_redo", get_undo_redo())
	add_control_to_bottom_panel(_dock, "Character & Animation")


func _exit_tree() -> void:
	if _dock != null:
		remove_control_from_bottom_panel(_dock)
		_dock.queue_free()
		_dock = null
