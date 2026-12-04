@tool
class_name ElysiumDemoZoneController
extends Node3D

@export var zone_id := "zone_a"

var player_actor: Node3D = null
var hud_hp_label: Label = null
var pause_panel: PanelContainer = null
var resume_button: Button = null


func _ready() -> void:
	player_actor = get_node_or_null("PlayerActor") as Node3D
	hud_hp_label = get_node_or_null("HUDLayer/GameHUD/HPBarLabel") as Label
	pause_panel = get_node_or_null("HUDLayer/GameHUD/PauseMenuPanel") as PanelContainer
	resume_button = (get_node_or_null("HUDLayer/GameHUD/PauseMenuPanel/ResumeButton") as Button)
	if resume_button != null and not resume_button.pressed.is_connected(_on_resume_pressed):
		resume_button.pressed.connect(_on_resume_pressed)


func sync_visuals_from_state(state: Dictionary) -> void:
	if player_actor != null and state.has("player_pos"):
		var pos_arr: Array = state["player_pos"]
		if pos_arr.size() == 3:
			player_actor.position = Vector3(float(pos_arr[0]), float(pos_arr[1]), float(pos_arr[2]))
	var attrs: Dictionary = state.get("attributes", {})
	if hud_hp_label != null:
		hud_hp_label.text = (
			"HP: %d/%d | Gold: %d"
			% [
				int(attrs.get("hp", 100)),
				int(attrs.get("max_hp", 100)),
				int(attrs.get("gold", 0)),
			]
		)
	if pause_panel != null:
		pause_panel.visible = bool(state.get("pause_menu_open", false))
	var guard := get_node_or_null("GuardEnemy") as Node3D
	var defeated_ids: Array = state.get("persistent_world_ids", [])
	if guard != null:
		guard.visible = not defeated_ids.has("enemy_guard_01_defeated")


func _on_resume_pressed() -> void:
	if pause_panel != null:
		pause_panel.visible = false
