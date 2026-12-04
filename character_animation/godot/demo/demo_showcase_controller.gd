extends Node3D

var customizer := ElysiumMorphCustomizer.new()
var locomotion := ElysiumCharacterRuntime.LocomotionStateMachine.new()
var layer_blender := ElysiumCharacterRuntime.AnimationLayerBlender.new()
var lod_budgeter := ElysiumCharacterRuntime.AnimationLODBudgeter.new()

var _hero_bundle := {}
var _status_label: Label = null


func _ready() -> void:
	_hero_bundle = ElysiumProceduralCharacterFactory.build_valid_humanoid_character("ShowcaseHero")
	add_child(_hero_bundle["root"] as Node3D)
	var meshes: Array[MeshInstance3D] = [_hero_bundle["mesh_instance"] as MeshInstance3D]
	customizer.bind_meshes(meshes)
	customizer.link_symmetric_pair("cheek_puff_l", "cheek_puff_r")
	customizer.randomize_character(101, true)
	_status_label = get_node_or_null("HUD/DiagnosticLabel") as Label
	_update_hud()


func _process(delta: float) -> void:
	var st := locomotion.step_locomotion(3.2, 0.0, true, false, false, delta)
	layer_blender.set_upper_body_action("upper_wave", 0.6)
	layer_blender.step_weights(delta)
	var lib := _hero_bundle.get("anim_library") as AnimationLibrary
	var skel := _hero_bundle.get("skeleton") as Skeleton3D
	if lib != null and skel != null:
		layer_blender.apply_layered_pose(
			skel, lib.get_animation("run"), 0.2, lib.get_animation("upper_wave"), 0.15
		)
	if _status_label != null:
		_status_label.text = (
			"State: %s | UpperLayer: %.2f" % [str(st["state"]), layer_blender.upper_layer_weight]
		)


func _update_hud() -> void:
	if _status_label != null:
		_status_label.text = (
			"Showcase Hero Ready | Morphs: %d" % customizer.list_morph_names().size()
		)
