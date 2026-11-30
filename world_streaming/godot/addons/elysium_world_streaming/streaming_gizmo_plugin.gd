@tool
class_name ElysiumWorldStreamingGizmoPlugin
extends EditorNode3DGizmoPlugin


func _init() -> void:
	create_material("active_bounds", Color(0.22, 0.78, 0.98, 0.9))
	create_material("retained_bounds", Color(0.98, 0.74, 0.22, 0.8))
	create_material("world_limits", Color(0.95, 0.35, 0.35, 0.8))


func _get_gizmo_name() -> String:
	return "ElysiumWorldStreamingGizmo"


func _has_gizmo(for_node_3d: Node3D) -> bool:
	return for_node_3d is ElysiumWorldStreamingManager


func _redraw(gizmo: EditorNode3DGizmo) -> void:
	gizmo.clear()
	var mgr := gizmo.get_node_3d() as ElysiumWorldStreamingManager
	if mgr == null:
		return

	var cs := maxf(mgr.chunk_size, 1.0)
	var act_half := (float(mgr.active_radius_chunks) + 0.5) * cs
	var ret_half := (float(mgr.active_radius_chunks + mgr.unload_margin_chunks) + 0.5) * cs
	var y_h := cs if mgr.use_3d_partitioning else maxf(cs * 0.25, 4.0)

	var act_lines := build_wire_box_lines(
		Vector3.ZERO, Vector3(act_half * 2.0, y_h, act_half * 2.0)
	)
	gizmo.add_lines(act_lines, get_material("active_bounds", gizmo), false)

	var ret_lines := build_wire_box_lines(
		Vector3.ZERO, Vector3(ret_half * 2.0, y_h, ret_half * 2.0)
	)
	gizmo.add_lines(ret_lines, get_material("retained_bounds", gizmo), false)

	if mgr.grid.has_world_bounds:
		var b_min := mgr.grid.min_chunk
		var b_max := mgr.grid.max_chunk
		var span := Vector3(
			float(b_max.x - b_min.x + 1) * cs, y_h, float(b_max.z - b_min.z + 1) * cs
		)
		var center := Vector3(
			(float(b_min.x + b_max.x + 1) * 0.5) * cs,
			0.0,
			(float(b_min.z + b_max.z + 1) * 0.5) * cs
		)
		var world_lines := build_wire_box_lines(center, span)
		gizmo.add_lines(world_lines, get_material("world_limits", gizmo), false)


static func build_wire_box_lines(center: Vector3, extents: Vector3) -> PackedVector3Array:
	var h := extents * 0.5
	var c0 := center + Vector3(-h.x, -h.y, -h.z)
	var c1 := center + Vector3(h.x, -h.y, -h.z)
	var c2 := center + Vector3(h.x, -h.y, h.z)
	var c3 := center + Vector3(-h.x, -h.y, h.z)
	var c4 := center + Vector3(-h.x, h.y, -h.z)
	var c5 := center + Vector3(h.x, h.y, -h.z)
	var c6 := center + Vector3(h.x, h.y, h.z)
	var c7 := center + Vector3(-h.x, h.y, h.z)
	return PackedVector3Array(
		[
			c0,
			c1,
			c1,
			c2,
			c2,
			c3,
			c3,
			c0,
			c4,
			c5,
			c5,
			c6,
			c6,
			c7,
			c7,
			c4,
			c0,
			c4,
			c1,
			c5,
			c2,
			c6,
			c3,
			c7,
		]
	)
