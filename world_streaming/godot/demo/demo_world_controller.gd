extends Node3D

@export_enum("gentle_patrol", "high_speed_sprint", "teleport_jumps", "boundary_oscillation")
var motion_profile := "gentle_patrol"

var streaming_manager: ElysiumWorldStreamingManager
var observer: ElysiumStreamingObserver
var _hud_label: Label
var _elapsed := 0.0
var _next_teleport_sec := 3.0


func _ready() -> void:
	_setup_lighting_and_hud()
	streaming_manager = ElysiumWorldStreamingManager.new()
	streaming_manager.name = "WorldStreamingManager"
	streaming_manager.chunk_size = 64.0
	streaming_manager.active_radius_chunks = 2
	streaming_manager.unload_margin_chunks = 1
	streaming_manager.lod_controller.enable_impostor_band = true
	streaming_manager.lod_controller.impostor_start_distance = 175.0
	var mesh_lib := ElysiumSyntheticWorldFactory.create_shared_mesh_library()
	var manifest := ElysiumSyntheticWorldFactory.build_manifest_for_grid(-6, 6, -6, 6, 64.0, 28)
	streaming_manager.grid.load_manifest_dict(manifest)
	streaming_manager.set_procedural_chunk_builder(
		func(cid: String, coords: Vector3i) -> Node3D:
			return ElysiumSyntheticWorldFactory.build_chunk_node(cid, coords, 64.0, 0),
		mesh_lib
	)
	add_child(streaming_manager)

	observer = ElysiumStreamingObserver.new()
	observer.name = "CameraRigObserver"
	observer.position = Vector3(32.0, 26.0, 32.0)
	add_child(observer)

	var cam := Camera3D.new()
	cam.current = true
	cam.rotation_degrees = Vector3(-28.0, 0.0, 0.0)
	observer.add_child(cam)

	streaming_manager.register_observer(observer)
	streaming_manager.step_streaming(0.016, true)


func _process(delta: float) -> void:
	_elapsed += delta
	_drive_observer_profile(delta)
	_update_hud()


func _drive_observer_profile(_delta: float) -> void:
	if motion_profile == "gentle_patrol":
		observer.position = Vector3(
			cos(_elapsed * 0.35) * 140.0, 26.0, sin(_elapsed * 0.35) * 140.0
		)
	elif motion_profile == "high_speed_sprint":
		observer.position = Vector3(sin(_elapsed * 1.4) * 260.0, 26.0, cos(_elapsed * 0.9) * 260.0)
	elif motion_profile == "teleport_jumps":
		if _elapsed >= _next_teleport_sec:
			_next_teleport_sec = _elapsed + 2.5
			var jump_idx := int(_elapsed) % 4
			var targets := [
				Vector3(-220.0, 26.0, -220.0),
				Vector3(220.0, 26.0, 220.0),
				Vector3(-220.0, 26.0, 220.0),
				Vector3(32.0, 26.0, -220.0),
			]
			observer.notify_explicit_teleport(targets[jump_idx] as Vector3)
	elif motion_profile == "boundary_oscillation":
		# Oscillate tightly across chunk boundary x = 64.0 to demonstrate hysteresis stability
		observer.position = Vector3(64.0 + sin(_elapsed * 5.0) * 6.0, 26.0, 32.0)


func _setup_lighting_and_hud() -> void:
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-48.0, 35.0, 0.0)
	sun.light_energy = 1.15
	add_child(sun)

	var canvas := CanvasLayer.new()
	_hud_label = Label.new()
	_hud_label.position = Vector2(16.0, 16.0)
	canvas.add_child(_hud_label)
	add_child(canvas)


func _update_hud() -> void:
	if _hud_label == null or streaming_manager == null:
		return
	var snap := streaming_manager.get_diagnostics_snapshot()
	var cs: Dictionary = snap["chunk_states"]
	var lod: Dictionary = snap["lod"]
	var mm: Dictionary = snap["multimesh"]
	_hud_label.text = (
		(
			"Profile: %s | Pos: (%.1f, %.1f)\n"
			% [motion_profile, observer.position.x, observer.position.z]
		)
		+ (
			"Active Chunks: %s | LOD0/1/2/Imp: %s/%s/%s/%s | MultiMesh Props: %s"
			% [
				str(cs.get("ACTIVE", 0)),
				str(lod.get("lod0", 0)),
				str(lod.get("lod1", 0)),
				str(lod.get("lod2", 0)),
				str(lod.get("impostor", 0)),
				str(mm.get("total_batched_instances", 0)),
			]
		)
	)
