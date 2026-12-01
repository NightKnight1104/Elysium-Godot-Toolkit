@tool
class_name ElysiumNavDebugMarker3D
extends Node3D

@export var agent_id := "npc_preview_01"
@export_range(0.1, 10.0, 0.05) var agent_radius := 0.5:
	set(v):
		agent_radius = maxf(v, 0.1)
		update_gizmos()
@export_range(0.5, 100.0, 0.5) var perception_radius := 12.0:
	set(v):
		perception_radius = maxf(v, 0.5)
		update_gizmos()
@export_range(1.0, 200.0, 1.0) var lod0_distance := 20.0:
	set(v):
		lod0_distance = maxf(v, 1.0)
		update_gizmos()
@export_range(2.0, 300.0, 1.0) var lod1_distance := 45.0:
	set(v):
		lod1_distance = maxf(v, 2.0)
		update_gizmos()
@export var preview_path_local := PackedVector3Array():
	set(v):
		preview_path_local = v
		update_gizmos()
@export var is_stuck_highlighted := false:
	set(v):
		is_stuck_highlighted = v
		update_gizmos()
