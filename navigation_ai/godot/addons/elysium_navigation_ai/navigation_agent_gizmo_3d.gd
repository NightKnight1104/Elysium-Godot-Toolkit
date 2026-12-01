@tool
class_name ElysiumNavigationAgentGizmoPlugin
extends EditorNode3DGizmoPlugin

const CIRCLE_SEGMENTS := 24


func _init() -> void:
	create_material("agent_radius_mat", Color(0.2, 0.85, 0.45, 0.9))
	create_material("perception_mat", Color(0.25, 0.65, 1.0, 0.7))
	create_material("lod_ring_mat", Color(0.95, 0.75, 0.2, 0.55))
	create_material("path_or_stuck_mat", Color(1.0, 0.3, 0.25, 0.95))


func _get_gizmo_name() -> String:
	return "ElysiumNavDebugMarker3D"


func _has_gizmo(for_node_3d: Node3D) -> bool:
	return for_node_3d is ElysiumNavDebugMarker3D


func _redraw(gizmo: EditorNode3DGizmo) -> void:
	gizmo.clear()
	var marker := gizmo.get_node_3d() as ElysiumNavDebugMarker3D
	if marker == null:
		return

	var agent_mat := (
		get_material("path_or_stuck_mat", gizmo)
		if marker.is_stuck_highlighted
		else get_material("agent_radius_mat", gizmo)
	)
	gizmo.add_lines(_build_circle_lines(marker.agent_radius, 0.05), agent_mat)
	gizmo.add_lines(
		_build_circle_lines(marker.perception_radius, 0.05), get_material("perception_mat", gizmo)
	)
	gizmo.add_lines(
		_build_circle_lines(marker.lod0_distance, 0.0), get_material("lod_ring_mat", gizmo)
	)
	gizmo.add_lines(
		_build_circle_lines(marker.lod1_distance, 0.0), get_material("lod_ring_mat", gizmo)
	)

	if marker.preview_path_local.size() >= 2:
		var path_lines := PackedVector3Array()
		for i in range(marker.preview_path_local.size() - 1):
			path_lines.append(marker.preview_path_local[i])
			path_lines.append(marker.preview_path_local[i + 1])
		gizmo.add_lines(path_lines, get_material("path_or_stuck_mat", gizmo))


static func _build_circle_lines(radius: float, y_offset: float) -> PackedVector3Array:
	var pts := PackedVector3Array()
	var r := maxf(radius, 0.05)
	for i in range(CIRCLE_SEGMENTS):
		var a0 := (TAU * float(i)) / float(CIRCLE_SEGMENTS)
		var a1 := (TAU * float(i + 1)) / float(CIRCLE_SEGMENTS)
		pts.append(Vector3(cos(a0) * r, y_offset, sin(a0) * r))
		pts.append(Vector3(cos(a1) * r, y_offset, sin(a1) * r))
	return pts
