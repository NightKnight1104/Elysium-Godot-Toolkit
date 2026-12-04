@tool
class_name ElysiumSceneAndDeterminism
extends RefCounted


class DeterministicExecutionController:
	extends RefCounted
	var master_seed := 42
	var fixed_delta_sec := 1.0 / 60.0
	var tick_index := 0
	var _rng := RandomNumberGenerator.new()
	var _barriers := {}

	func apply_seed(seed_val: int) -> void:
		master_seed = maxi(seed_val, 0)
		tick_index = 0
		_rng.seed = master_seed
		_rng.state = 0

	func next_float() -> float:
		return _rng.randf()

	func next_int_range(lo: int, hi: int) -> int:
		return _rng.randi_range(lo, hi)

	func derive_stream_rng(stream_tag: String) -> RandomNumberGenerator:
		var sub := RandomNumberGenerator.new()
		sub.seed = int((master_seed * 2654435761 + stream_tag.hash()) & 0x7FFFFFFF)
		return sub

	func step_tick() -> int:
		tick_index += 1
		return tick_index

	func mark_barrier(barrier_name: String) -> void:
		_barriers[barrier_name] = tick_index

	func has_reached_barrier(barrier_name: String) -> bool:
		return _barriers.has(barrier_name)

	func reset_barriers() -> void:
		_barriers.clear()


class SceneLifecycleController:
	extends RefCounted
	var active_test_scene: Node = null
	var active_scene_path := ""

	func capture_baseline(
		host_parent: Node, signal_binder: ElysiumEventAssertionEngine = null
	) -> Dictionary:
		var child_cnt := (
			host_parent.get_child_count()
			if (host_parent != null and is_instance_valid(host_parent))
			else 0
		)
		var sig_cnt := (
			signal_binder.get_active_signal_binding_count() if signal_binder != null else 0
		)
		return {
			"host_child_count": child_cnt,
			"orphan_node_count": int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)),
			"object_node_count": int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT)),
			"video_mem_used": int(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED)),
			"active_signal_bindings": sig_cnt,
		}

	func load_scene_into(host_parent: Node, scene_path: String) -> Dictionary:
		if host_parent == null or not is_instance_valid(host_parent):
			return {"ok": false, "error": "invalid_host_parent"}
		if (
			not scene_path.begins_with("res://")
			or not scene_path.ends_with(".tscn")
			or scene_path.contains("..")
		):
			return {"ok": false, "error": "unsafe_scene_path:" + scene_path}
		if not ResourceLoader.exists(scene_path):
			return {"ok": false, "error": "scene_not_found:" + scene_path}

		teardown_active_scene()
		var packed := load(scene_path) as PackedScene
		if packed == null:
			return {"ok": false, "error": "failed_to_load_packed_scene:" + scene_path}
		var inst := packed.instantiate()
		host_parent.add_child(inst)
		active_test_scene = inst
		active_scene_path = scene_path
		return {
			"ok": true,
			"scene_path": scene_path,
			"is_node_ready": inst.is_node_ready(),
			"node_name": str(inst.name),
		}

	func switch_scene_in(host_parent: Node, next_scene_path: String) -> Dictionary:
		return load_scene_into(host_parent, next_scene_path)

	func teardown_active_scene() -> void:
		if active_test_scene != null and is_instance_valid(active_test_scene):
			var p := active_test_scene.get_parent()
			if p != null:
				p.remove_child(active_test_scene)
			active_test_scene.free()
		active_test_scene = null
		active_scene_path = ""

	func detect_leaks(
		baseline: Dictionary, host_parent: Node, signal_binder: ElysiumEventAssertionEngine = null
	) -> Dictionary:
		var now_children := (
			host_parent.get_child_count()
			if (host_parent != null and is_instance_valid(host_parent))
			else 0
		)
		var now_orphans := int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
		var now_nodes := int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT))
		var now_sigs := (
			signal_binder.get_active_signal_binding_count() if signal_binder != null else 0
		)

		var leaked_children := maxi(now_children - int(baseline.get("host_child_count", 0)), 0)
		var leaked_orphans := maxi(now_orphans - int(baseline.get("orphan_node_count", 0)), 0)
		var leaked_signals := maxi(now_sigs - int(baseline.get("active_signal_bindings", 0)), 0)
		var has_leaks := (leaked_children > 0) or (leaked_orphans > 0) or (leaked_signals > 0)

		return {
			"clean": not has_leaks,
			"leaked_host_children": leaked_children,
			"leaked_orphan_nodes": leaked_orphans,
			"leaked_signal_bindings": leaked_signals,
			"delta_node_count": now_nodes - int(baseline.get("object_node_count", 0)),
		}
