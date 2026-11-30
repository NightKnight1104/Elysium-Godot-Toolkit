@tool
class_name ElysiumChunkMultiMeshInstancer
extends RefCounted

## Chunk-scoped MultiMesh batcher for recurring decorative non-interactive world objects.
##
## Interactive or colliding descriptors (`interactive == true` or `has_collision == true`)
## are NEVER converted into visual-only MultiMesh instances; they are returned separately
## in `excluded_interactive` so gameplay actors keep discrete collision/scripts.

var default_visibility_end := 220.0
var default_visibility_margin := 8.0

var _batches_by_chunk := {}
var _total_batched_instances := 0
var _excluded_interactive_count := 0


func build_chunk_batches(
	chunk_id: String, parent_node: Node3D, descriptors: Array[Dictionary], mesh_library: Dictionary
) -> Dictionary:
	release_chunk_batches(chunk_id)
	if parent_node == null or descriptors.is_empty():
		return {"batch_count": 0, "batched_instances": 0, "excluded_interactive": []}

	var grouped := {}
	var excluded_interactive: Array[Dictionary] = []

	for idx in range(descriptors.size()):
		var desc: Dictionary = descriptors[idx]
		if bool(desc.get("interactive", false)) or bool(desc.get("has_collision", false)):
			excluded_interactive.append(desc)
			_excluded_interactive_count += 1
			continue
		var mesh_key := str(desc.get("mesh_key", "default_prop"))
		if not mesh_library.has(mesh_key) or not (mesh_library[mesh_key] is Mesh):
			continue
		if not grouped.has(mesh_key):
			grouped[mesh_key] = []
		(
			(grouped[mesh_key] as Array)
			. append(
				{
					"instance_id": str(desc.get("instance_id", "%s_inst_%d" % [chunk_id, idx])),
					"transform": _extract_transform(desc),
				}
			)
		)

	var created_nodes := []
	var chunk_inst_total := 0
	var sorted_keys := grouped.keys()
	sorted_keys.sort()

	for mkey_v in sorted_keys:
		var mkey := str(mkey_v)
		var items: Array = grouped[mkey]
		if items.is_empty():
			continue
		var mesh_res: Mesh = mesh_library[mkey] as Mesh
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.mesh = mesh_res
		mm.instance_count = items.size()

		var mesh_aabb := mesh_res.get_aabb()
		var combined_aabb := AABB()
		for i in range(items.size()):
			var irec: Dictionary = items[i]
			var xform: Transform3D = irec["transform"]
			mm.set_instance_transform(i, xform)
			var inst_bounds := xform * mesh_aabb
			combined_aabb = inst_bounds if i == 0 else combined_aabb.merge(inst_bounds)

		mm.custom_aabb = combined_aabb
		var mmi := MultiMeshInstance3D.new()
		mmi.name = "MMBatch_%s" % mkey
		mmi.multimesh = mm
		mmi.custom_aabb = combined_aabb
		mmi.visibility_range_end = maxf(default_visibility_end, 0.0)
		mmi.visibility_range_end_margin = maxf(default_visibility_margin, 0.0)
		parent_node.add_child(mmi)
		created_nodes.append(mmi)
		chunk_inst_total += items.size()

	_batches_by_chunk[chunk_id] = {
		"nodes": created_nodes,
		"instance_count": chunk_inst_total,
	}
	_total_batched_instances += chunk_inst_total
	return {
		"batch_count": created_nodes.size(),
		"batched_instances": chunk_inst_total,
		"excluded_interactive": excluded_interactive,
	}


func release_chunk_batches(chunk_id: String) -> int:
	if not _batches_by_chunk.has(chunk_id):
		return 0
	var rec: Dictionary = _batches_by_chunk[chunk_id]
	var cnt := int(rec["instance_count"])
	var nodes: Array = rec["nodes"]
	_batches_by_chunk.erase(chunk_id)
	_total_batched_instances = maxi(_total_batched_instances - cnt, 0)
	for i in range(nodes.size()):
		if is_instance_valid(nodes[i]):
			var nd := nodes[i] as Node3D
			if nd != null:
				if nd.get_parent() != null:
					nd.get_parent().remove_child(nd)
				nd.free()
	return cnt


func clear_all_batches() -> void:
	var keys := _batches_by_chunk.keys()
	for k in keys:
		release_chunk_batches(str(k))


func get_stats() -> Dictionary:
	var batch_cnt := 0
	for k in _batches_by_chunk.keys():
		batch_cnt += ((_batches_by_chunk[k] as Dictionary)["nodes"] as Array).size()
	return {
		"active_chunk_groups": _batches_by_chunk.size(),
		"active_multimesh_nodes": batch_cnt,
		"total_batched_instances": _total_batched_instances,
		"excluded_interactive_descriptors": _excluded_interactive_count,
	}


func _extract_transform(desc: Dictionary) -> Transform3D:
	if desc.has("transform") and desc["transform"] is Transform3D:
		return desc["transform"] as Transform3D
	var pos := Vector3.ZERO
	if desc.has("position"):
		var pv: Variant = desc["position"]
		if pv is Vector3:
			pos = pv
		elif typeof(pv) == TYPE_ARRAY and (pv as Array).size() == 3:
			var pa: Array = pv
			pos = Vector3(float(pa[0]), float(pa[1]), float(pa[2]))
	var scl := float(desc.get("scale", 1.0))
	var yaw := float(desc.get("yaw_rad", 0.0))
	var basis := Basis(Vector3.UP, yaw).scaled(Vector3.ONE * clampf(scl, 0.05, 100.0))
	return Transform3D(basis, pos)
