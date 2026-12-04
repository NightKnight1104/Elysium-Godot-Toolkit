@tool
class_name ElysiumProceduralCharacterFactory
extends RefCounted

const HUMANOID_RIG_SPEC := [
	["Root", -1, Vector3(0.0, 0.0, 0.0)],
	["Hips", 0, Vector3(0.0, 0.95, 0.0)],
	["Spine", 1, Vector3(0.0, 0.18, 0.0)],
	["Chest", 2, Vector3(0.0, 0.22, 0.0)],
	["Neck", 3, Vector3(0.0, 0.20, 0.0)],
	["Head", 4, Vector3(0.0, 0.14, 0.0)],
	["LeftUpperArm", 3, Vector3(-0.22, 0.14, 0.0)],
	["LeftLowerArm", 6, Vector3(-0.26, 0.0, 0.0)],
	["LeftHand", 7, Vector3(-0.22, 0.0, 0.0)],
	["RightUpperArm", 3, Vector3(0.22, 0.14, 0.0)],
	["RightLowerArm", 9, Vector3(0.26, 0.0, 0.0)],
	["RightHand", 10, Vector3(0.22, 0.0, 0.0)],
	["LeftUpperLeg", 1, Vector3(-0.12, -0.05, 0.0)],
	["LeftLowerLeg", 12, Vector3(0.0, -0.44, 0.0)],
	["LeftFoot", 13, Vector3(0.0, -0.42, 0.05)],
	["RightUpperLeg", 1, Vector3(0.12, -0.05, 0.0)],
	["RightLowerLeg", 15, Vector3(0.0, -0.44, 0.0)],
	["RightFoot", 16, Vector3(0.0, -0.42, 0.05)],
]

const BLENDSHAPE_SPECS := [
	["body_bulk", 0, Vector3(0.08, 0.0, 0.06)],
	["shoulder_width", 1, Vector3(0.07, 0.02, 0.0)],
	["torso_taper", 0, Vector3(-0.04, 0.02, -0.03)],
	["jaw_width", 2, Vector3(0.03, -0.01, 0.01)],
	["brow_ridge", 2, Vector3(0.0, 0.02, 0.03)],
	["cheek_puff_l", 2, Vector3(-0.03, 0.0, 0.02)],
	["cheek_puff_r", 2, Vector3(0.03, 0.0, 0.02)],
	["visor_closed", 2, Vector3(0.0, -0.02, 0.04)],
]


static func build_valid_humanoid_character(char_name: String = "HeroCharacter") -> Dictionary:
	var root := Node3D.new()
	root.name = char_name

	var skel := build_humanoid_skeleton("Skeleton3D", 1.0, "")
	root.add_child(skel)

	var mesh_inst := MeshInstance3D.new()
	mesh_inst.name = "BodyMesh"
	mesh_inst.mesh = build_skinned_blendshape_mesh()
	mesh_inst.skin = skel.create_skin_from_rest_transforms()
	mesh_inst.skeleton = NodePath("../Skeleton3D")
	skel.add_child(mesh_inst)
	mesh_inst.skeleton = NodePath("..")

	var anim_player := AnimationPlayer.new()
	anim_player.name = "AnimationPlayer"
	root.add_child(anim_player)
	anim_player.root_node = NodePath("..")

	var lib := build_standard_animation_library("Skeleton3D")
	anim_player.add_animation_library("", lib)

	var anim_tree := _build_valid_animation_tree()
	root.add_child(anim_tree)

	return {
		"root": root,
		"skeleton": skel,
		"mesh_instance": mesh_inst,
		"anim_player": anim_player,
		"anim_library": lib,
		"anim_tree": anim_tree,
	}


static func build_humanoid_skeleton(
	skel_name: String = "Skeleton3D", height_multiplier: float = 1.0, bone_prefix: String = ""
) -> Skeleton3D:
	var skel := Skeleton3D.new()
	skel.name = skel_name
	for i in range(HUMANOID_RIG_SPEC.size()):
		var entry: Array = HUMANOID_RIG_SPEC[i]
		var bname := bone_prefix + str(entry[0])
		skel.add_bone(bname)
		var parent_idx := int(entry[1])
		if parent_idx >= 0:
			skel.set_bone_parent(i, parent_idx)
		var offset := (entry[2] as Vector3) * height_multiplier
		var rest := Transform3D(Basis.IDENTITY, offset)
		skel.set_bone_rest(i, rest)
		skel.set_bone_pose_position(i, offset)
		skel.set_bone_pose_rotation(i, Quaternion.IDENTITY)
		skel.set_bone_pose_scale(i, Vector3.ONE)
	return skel


static func build_skinned_blendshape_mesh() -> ArrayMesh:
	var arr_mesh := ArrayMesh.new()
	arr_mesh.blend_shape_mode = Mesh.BLEND_SHAPE_MODE_NORMALIZED
	for bs_entry in BLENDSHAPE_SPECS:
		arr_mesh.add_blend_shape(str(bs_entry[0]))

	# Build 3 procedural quads/segments (pelvis/torso, shoulders, head) = 12 vertices
	var base_verts := PackedVector3Array(
		[
			Vector3(-0.18, 0.90, 0.08),
			Vector3(0.18, 0.90, 0.08),
			Vector3(0.18, 1.25, 0.08),
			Vector3(-0.18, 1.25, 0.08),
			Vector3(-0.26, 1.25, 0.06),
			Vector3(0.26, 1.25, 0.06),
			Vector3(0.26, 1.48, 0.06),
			Vector3(-0.26, 1.48, 0.06),
			Vector3(-0.11, 1.52, 0.10),
			Vector3(0.11, 1.52, 0.10),
			Vector3(0.11, 1.74, 0.10),
			Vector3(-0.11, 1.74, 0.10),
		]
	)
	var normals := PackedVector3Array()
	var bones := PackedInt32Array()
	var weights := PackedFloat32Array()
	var indices := PackedInt32Array([0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7, 8, 9, 10, 8, 10, 11])

	var seg_bones := [2, 3, 5]  # Spine, Chest, Head
	for v_i in range(base_verts.size()):
		normals.append(Vector3.BACK)
		var primary_b: int = int(seg_bones[v_i / 4])
		bones.append_array([primary_b, 1, 0, 0])
		weights.append_array([0.85, 0.15, 0.0, 0.0])

	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = base_verts
	arrays[Mesh.ARRAY_NORMAL] = normals
	arrays[Mesh.ARRAY_BONES] = bones
	arrays[Mesh.ARRAY_WEIGHTS] = weights
	arrays[Mesh.ARRAY_INDEX] = indices

	var bs_arrays: Array[Array] = []
	for bs_entry in BLENDSHAPE_SPECS:
		var seg_target := int(bs_entry[1])
		var delta := bs_entry[2] as Vector3
		var morphed_verts := PackedVector3Array()
		for v_i in range(base_verts.size()):
			var v := base_verts[v_i]
			if (v_i / 4) == seg_target:
				var sign_x := -1.0 if v.x < 0.0 else 1.0
				v += Vector3(delta.x * sign_x, delta.y, delta.z)
			morphed_verts.append(v)
		var one_bs := []
		one_bs.resize(Mesh.ARRAY_MAX)
		one_bs[Mesh.ARRAY_VERTEX] = morphed_verts
		one_bs[Mesh.ARRAY_NORMAL] = normals
		bs_arrays.append(one_bs)

	arr_mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays, bs_arrays)
	return arr_mesh


static func build_standard_animation_library(skel_rel: String = "Skeleton3D") -> AnimationLibrary:
	var lib := AnimationLibrary.new()
	lib.add_animation("idle", _make_locomotion_clip(skel_rel, 1.2, 0.05, true))
	lib.add_animation("walk", _make_locomotion_clip(skel_rel, 1.0, 0.25, true))
	lib.add_animation("run", _make_locomotion_clip(skel_rel, 0.7, 0.50, true))
	lib.add_animation("sprint", _make_locomotion_clip(skel_rel, 0.55, 0.70, true))
	lib.add_animation("jump_land", _make_locomotion_clip(skel_rel, 0.8, 0.35, false))
	lib.add_animation("upper_wave", _make_upper_wave_clip(skel_rel))
	return lib


static func build_mocap_source_fixture() -> Dictionary:
	var src_root := Node3D.new()
	src_root.name = "MocapSourceRoot"
	var src_skel := Skeleton3D.new()
	src_skel.name = "MocapSkeleton"
	var alias_bones := [
		["mixamorig_Hips", -1, Vector3(0.0, 1.14, 0.0)],
		["mixamorig_Spine", 0, Vector3(0.0, 0.22, 0.0)],
		["mixamorig_Chest", 1, Vector3(0.0, 0.25, 0.0)],
		["mixamorig_Neck", 2, Vector3(0.0, 0.22, 0.0)],
		["mixamorig_Head", 3, Vector3(0.0, 0.16, 0.0)],
		["upperarm_l", 2, Vector3(-0.25, 0.16, 0.0)],
		["lowerarm_l", 5, Vector3(-0.28, 0.0, 0.0)],
		["hand_l", 6, Vector3(-0.24, 0.0, 0.0)],
		["upperarm_r", 2, Vector3(0.25, 0.16, 0.0)],
		["lowerarm_r", 8, Vector3(0.28, 0.0, 0.0)],
		["hand_r", 9, Vector3(0.24, 0.0, 0.0)],
		["thigh_l", 0, Vector3(-0.14, -0.06, 0.0)],
		["calf_l", 11, Vector3(0.0, -0.50, 0.0)],
		["foot_l", 12, Vector3(0.0, -0.48, 0.05)],
		["thigh_r", 0, Vector3(0.14, -0.06, 0.0)],
		["calf_r", 14, Vector3(0.0, -0.50, 0.0)],
		["foot_r", 15, Vector3(0.0, -0.48, 0.05)],
	]
	for i in range(alias_bones.size()):
		var b: Array = alias_bones[i]
		src_skel.add_bone(str(b[0]))
		if int(b[1]) >= 0:
			src_skel.set_bone_parent(i, int(b[1]))
		src_skel.set_bone_rest(i, Transform3D(Basis.IDENTITY, b[2] as Vector3))
	src_root.add_child(src_skel)

	var anim := Animation.new()
	anim.length = 0.8
	anim.loop_mode = Animation.LOOP_LINEAR
	var pt := anim.add_track(Animation.TYPE_POSITION_3D)
	anim.track_set_path(pt, NodePath("MocapSkeleton:mixamorig_Hips"))
	anim.position_track_insert_key(pt, 0.0, Vector3(0.0, 1.14, 0.0))
	anim.position_track_insert_key(pt, 0.4, Vector3(0.0, 1.20, 0.4))
	anim.position_track_insert_key(pt, 0.8, Vector3(0.0, 1.14, 0.8))

	var rt := anim.add_track(Animation.TYPE_ROTATION_3D)
	anim.track_set_path(rt, NodePath("MocapSkeleton:thigh_l"))
	anim.rotation_track_insert_key(rt, 0.0, Quaternion.IDENTITY)
	anim.rotation_track_insert_key(
		rt, 0.4, Quaternion.from_euler(Vector3(0.45, 0.0, 0.0)).normalized()
	)
	anim.rotation_track_insert_key(rt, 0.8, Quaternion.IDENTITY)
	return {"root": src_root, "skeleton": src_skel, "animation": anim}


static func build_deliberately_defective_rig() -> Dictionary:
	var root := Node3D.new()
	root.name = "DefectiveRoot"
	root.scale = Vector3(0.01, 0.01, 0.01)

	var skel := Skeleton3D.new()
	skel.name = "BrokenSkeleton"
	skel.add_bone("Hips")
	skel.add_bone("   ")
	skel.set_bone_rest(0, Transform3D(Basis.from_scale(Vector3(0.0, 1.0, 1.0)), Vector3.ZERO))
	skel.set_bone_rest(1, Transform3D(Basis.from_scale(Vector3(-1.0, 1.0, 1.0)), Vector3.ZERO))
	root.add_child(skel)

	var mi := MeshInstance3D.new()
	mi.name = "CorruptSkinnedMesh"
	var bad_skin := Skin.new()
	bad_skin.add_named_bind("NonExistentGhostBone", Transform3D.IDENTITY)
	mi.skin = bad_skin

	var bad_mesh := ArrayMesh.new()
	var arr := []
	arr.resize(Mesh.ARRAY_MAX)
	arr[Mesh.ARRAY_VERTEX] = PackedVector3Array([Vector3.ZERO, Vector3.RIGHT, Vector3.UP])
	arr[Mesh.ARRAY_BONES] = PackedInt32Array([99, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
	arr[Mesh.ARRAY_WEIGHTS] = PackedFloat32Array(
		[0.2, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
	)
	bad_mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)
	mi.mesh = bad_mesh
	skel.add_child(mi)

	return {"root": root, "skeleton": skel, "mesh": mi}


static func _make_locomotion_clip(
	skel_rel: String, duration: float, swing_rad: float, looped: bool
) -> Animation:
	var anim := Animation.new()
	anim.length = duration
	anim.loop_mode = Animation.LOOP_LINEAR if looped else Animation.LOOP_NONE

	var root_t := anim.add_track(Animation.TYPE_POSITION_3D)
	anim.track_set_path(root_t, NodePath("%s:Root" % skel_rel))
	anim.position_track_insert_key(root_t, 0.0, Vector3.ZERO)
	anim.position_track_insert_key(root_t, duration, Vector3(0.0, 0.0, swing_rad * 2.0))

	for pair in [
		["LeftUpperLeg", 1.0],
		["RightUpperLeg", -1.0],
		["LeftUpperArm", -0.7],
		["RightUpperArm", 0.7]
	]:
		var bname := str((pair as Array)[0])
		var sign_f := float((pair as Array)[1])
		var tr := anim.add_track(Animation.TYPE_ROTATION_3D)
		anim.track_set_path(tr, NodePath("%s:%s" % [skel_rel, bname]))
		var q_mid := Quaternion.from_euler(Vector3(swing_rad * sign_f, 0.0, 0.0)).normalized()
		anim.rotation_track_insert_key(tr, 0.0, Quaternion.IDENTITY)
		anim.rotation_track_insert_key(tr, duration * 0.5, q_mid)
		anim.rotation_track_insert_key(tr, duration, Quaternion.IDENTITY)
	return anim


static func _make_upper_wave_clip(skel_rel: String) -> Animation:
	var anim := Animation.new()
	anim.length = 0.6
	anim.loop_mode = Animation.LOOP_LINEAR
	for bname in ["RightUpperArm", "RightLowerArm"]:
		var tr := anim.add_track(Animation.TYPE_ROTATION_3D)
		anim.track_set_path(tr, NodePath("%s:%s" % [skel_rel, bname]))
		anim.rotation_track_insert_key(
			tr, 0.0, Quaternion.from_euler(Vector3(0.0, 0.0, 0.8)).normalized()
		)
		anim.rotation_track_insert_key(
			tr, 0.3, Quaternion.from_euler(Vector3(0.0, 0.0, 1.2)).normalized()
		)
		anim.rotation_track_insert_key(
			tr, 0.6, Quaternion.from_euler(Vector3(0.0, 0.0, 0.8)).normalized()
		)
	return anim


static func _build_valid_animation_tree() -> AnimationTree:
	var tree := AnimationTree.new()
	tree.name = "AnimationTree"
	tree.active = false
	var sm := AnimationNodeStateMachine.new()
	for st_name in ["idle", "walk", "run", "sprint", "jump_land"]:
		var node_anim := AnimationNodeAnimation.new()
		node_anim.animation = st_name
		sm.add_node(st_name, node_anim)
	tree.tree_root = sm
	tree.anim_player = NodePath("../AnimationPlayer")
	tree.root_motion_track = NodePath("Skeleton3D:Root")
	return tree
