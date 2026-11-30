@tool
class_name ElysiumSyntheticWorldFactory
extends RefCounted

## Generates 100% original, deterministic synthetic 3D terrain chunks, 3-band LOD landmarks,
## MultiMesh prop descriptors, and discrete interactive actors for demos, tests, and benchmarks.


static func create_shared_mesh_library() -> Dictionary:
	var pine := CylinderMesh.new()
	pine.top_radius = 0.05
	pine.bottom_radius = 0.9
	pine.height = 4.2
	pine.radial_segments = 8
	pine.rings = 1

	var boulder := BoxMesh.new()
	boulder.size = Vector3(1.4, 0.9, 1.2)

	return {
		"pine_prop": pine,
		"boulder_prop": boulder,
	}


static func build_manifest_for_grid(
	min_cx: int,
	max_cx: int,
	min_cz: int,
	max_cz: int,
	chunk_size: float = 64.0,
	props_per_chunk: int = 24
) -> Dictionary:
	var chunks: Array[Dictionary] = []
	for cz in range(min_cz, max_cz + 1):
		for cx in range(min_cx, max_cx + 1):
			var cid := "chunk_%d_%d" % [cx, cz]
			(
				chunks
				. append(
					{
						"chunk_id": cid,
						"coords": [cx, 0, cz],
						"resource_path": "",
						"estimated_bytes": 49152,
						"instances":
						build_deterministic_prop_descriptors(cx, cz, chunk_size, props_per_chunk),
					}
				)
			)
	return {
		"schema_version": "1.0.0",
		"chunk_size": chunk_size,
		"use_3d_partitioning": false,
		"world_bounds":
		{
			"min_chunk": [min_cx, 0, min_cz],
			"max_chunk": [max_cx, 0, max_cz],
		},
		"chunks": chunks,
	}


static func build_deterministic_prop_descriptors(
	cx: int, cz: int, chunk_size: float, count: int
) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	var seed_base := absi(cx * 73856093 ^ cz * 19349663)
	for i in range(maxi(count, 0)):
		var h := (seed_base + i * 2654435761) % 10000
		var u := float(h % 100) / 100.0
		var v := float((h / 100) % 100) / 100.0
		var px := 4.0 + u * maxf(chunk_size - 8.0, 4.0)
		var pz := 4.0 + v * maxf(chunk_size - 8.0, 4.0)
		var is_interactive := i == 0 and ((cx + cz) % 2 == 0)
		(
			out
			. append(
				{
					"instance_id": "c_%d_%d_p_%d" % [cx, cz, i],
					"mesh_key": "pine_prop" if (i % 2 == 0) else "boulder_prop",
					"position": [px, 2.1 if (i % 2 == 0) else 0.45, pz],
					"scale": 0.85 + float(i % 5) * 0.08,
					"yaw_rad": float(i % 8) * 0.785,
					"interactive": is_interactive,
					"has_collision": is_interactive,
				}
			)
		)
	return out


static func build_chunk_node(
	chunk_id: String, coords: Vector3i, chunk_size: float = 64.0, include_discrete_props: int = 0
) -> Node3D:
	var root := Node3D.new()
	root.name = chunk_id

	# 1. Ground terrain tile colored deterministically by biome coordinates
	var ground := MeshInstance3D.new()
	ground.name = "TerrainTile"
	var gmesh := BoxMesh.new()
	gmesh.size = Vector3(chunk_size * 0.99, 0.6, chunk_size * 0.99)
	var gmat := StandardMaterial3D.new()
	var hue := fposmod(float(coords.x * 3 + coords.z * 5) * 0.09, 1.0)
	gmat.albedo_color = Color.from_hsv(hue, 0.35, 0.55)
	gmat.roughness = 0.85
	gmesh.material = gmat
	ground.mesh = gmesh
	ground.position = Vector3(chunk_size * 0.5, -0.3, chunk_size * 0.5)
	root.add_child(ground)

	# 2. Central 3-level LOD landmark + prepared billboard impostor quad
	var center := Vector3(chunk_size * 0.5, 0.0, chunk_size * 0.5)
	var lod0 := MeshInstance3D.new()
	lod0.name = "Tower_LOD0"
	var m0 := CylinderMesh.new()
	m0.top_radius = 1.6
	m0.bottom_radius = 2.4
	m0.height = 9.0
	m0.radial_segments = 24
	m0.rings = 4
	lod0.mesh = m0
	lod0.position = center + Vector3(0.0, 4.5, 0.0)
	root.add_child(lod0)

	var lod1 := MeshInstance3D.new()
	lod1.name = "Tower_LOD1"
	var m1 := CylinderMesh.new()
	m1.top_radius = 1.6
	m1.bottom_radius = 2.4
	m1.height = 9.0
	m1.radial_segments = 10
	m1.rings = 1
	lod1.mesh = m1
	lod1.position = center + Vector3(0.0, 4.5, 0.0)
	lod1.visible = false
	root.add_child(lod1)

	var lod2 := MeshInstance3D.new()
	lod2.name = "Tower_LOD2"
	var m2 := BoxMesh.new()
	m2.size = Vector3(3.4, 9.0, 3.4)
	lod2.mesh = m2
	lod2.position = center + Vector3(0.0, 4.5, 0.0)
	lod2.visible = false
	root.add_child(lod2)

	var imp := MeshInstance3D.new()
	imp.name = "Tower_Impostor"
	var qm := QuadMesh.new()
	qm.size = Vector2(3.8, 9.0)
	imp.mesh = qm
	imp.position = center + Vector3(0.0, 4.5, 0.0)
	imp.visible = false
	root.add_child(imp)

	# 3. Removable interactive crystal beacon (demonstrates state persistence & MultiMesh exclusion)
	var beacon := MeshInstance3D.new()
	beacon.name = "InteractiveBeacon"
	var bm := BoxMesh.new()
	bm.size = Vector3(1.2, 2.4, 1.2)
	beacon.mesh = bm
	beacon.position = center + Vector3(6.0, 1.2, 6.0)
	root.add_child(beacon)

	# Optional unbatched discrete props (used by `full_static_world` & `streaming_only` comparisons)
	if include_discrete_props > 0:
		var lib := create_shared_mesh_library()
		var descs := build_deterministic_prop_descriptors(
			coords.x, coords.z, chunk_size, include_discrete_props
		)
		for i in range(descs.size()):
			var d: Dictionary = descs[i]
			if bool(d.get("interactive", false)):
				continue
			var pnode := MeshInstance3D.new()
			pnode.name = "DiscreteProp_%d" % i
			pnode.mesh = lib[str(d["mesh_key"])] as Mesh
			var pa: Array = d["position"]
			pnode.position = Vector3(float(pa[0]), float(pa[1]), float(pa[2]))
			root.add_child(pnode)

	(
		root
		. set_meta(
			"lod_groups",
			[
				{
					"node_paths": ["Tower_LOD0", "Tower_LOD1", "Tower_LOD2"],
					"impostor_path": "Tower_Impostor",
					"local_pos": center + Vector3(0.0, 4.5, 0.0),
					"world_height": 9.0,
				}
			]
		)
	)
	return root
