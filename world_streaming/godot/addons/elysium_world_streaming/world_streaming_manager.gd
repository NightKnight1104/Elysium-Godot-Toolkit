@tool
class_name ElysiumWorldStreamingManager
extends Node3D

signal chunk_activated(chunk_id: String, coords: Vector3i, chunk_node: Node3D)
signal chunk_deactivated(chunk_id: String, coords: Vector3i)
signal chunk_load_failed(chunk_id: String, reason: String)

@export var auto_step_in_process := true
@export var chunk_size := 64.0
@export var use_3d_partitioning := false
@export var active_radius_chunks := 2
@export var unload_margin_chunks := 1
@export var enable_lod := true
@export var enable_multimesh_instancing := true
@export var enable_predictive := true

var grid := ElysiumSpatialGrid.new()
var lifecycle := ElysiumChunkLifecycle.new()
var request_queue := ElysiumResourceRequestQueue.new()
var resource_cache := ElysiumStreamingResourceCache.new()
var budgets := ElysiumStreamingBudgetController.new()
var lod_controller := ElysiumLODController.new()
var multimesh_instancer := ElysiumChunkMultiMeshInstancer.new()
var predictive_streamer := ElysiumPredictiveStreamer.new()
var state_store := ElysiumChunkStateStore.new()
var diagnostics := ElysiumStreamingDiagnostics.new()

var _observers: Array[ElysiumStreamingObserver] = []
var _chunk_root: Node3D
var _procedural_chunk_builder: Callable
var _shared_mesh_library := {}
var _pending_activations: Array[String] = []
var _pending_releases: Array[String] = []
var _active_chunk_count := 0
var _last_frame_tick_usec := 0


func _ready() -> void:
	sync_settings_to_components()
	_ensure_chunk_container()
	_last_frame_tick_usec = Time.get_ticks_usec()
	if Engine.is_editor_hint():
		set_process(false)


func _exit_tree() -> void:
	shutdown_streaming()


func _process(delta: float) -> void:
	if Engine.is_editor_hint() or not auto_step_in_process:
		return
	var now_u := Time.get_ticks_usec()
	if _last_frame_tick_usec > 0:
		diagnostics.record_frame_duration(now_u - _last_frame_tick_usec)
	_last_frame_tick_usec = now_u
	step_streaming(delta, false)


func sync_settings_to_components() -> void:
	grid.configure(
		chunk_size, use_3d_partitioning, grid.has_world_bounds, grid.min_chunk, grid.max_chunk
	)
	predictive_streamer.enabled = enable_predictive


func set_procedural_chunk_builder(builder_fn: Callable, mesh_lib: Dictionary = {}) -> void:
	_procedural_chunk_builder = builder_fn
	_shared_mesh_library = mesh_lib


func register_observer(obs: ElysiumStreamingObserver) -> void:
	if obs != null and not _observers.has(obs):
		_observers.append(obs)


func unregister_observer(obs: ElysiumStreamingObserver) -> void:
	_observers.erase(obs)


func get_registered_observers() -> Array[ElysiumStreamingObserver]:
	return _observers


func apply_config_dict(cfg: Dictionary) -> bool:
	if cfg.has("chunk_size"):
		chunk_size = maxf(float(cfg["chunk_size"]), 1.0)
	if cfg.has("use_3d_partitioning"):
		use_3d_partitioning = bool(cfg["use_3d_partitioning"])
	if cfg.has("active_radius_chunks"):
		active_radius_chunks = clampi(int(cfg["active_radius_chunks"]), 0, 64)
	if cfg.has("unload_margin_chunks"):
		unload_margin_chunks = clampi(int(cfg["unload_margin_chunks"]), 0, 32)
	if cfg.has("max_active_chunks"):
		budgets.max_active_chunks = maxi(int(cfg["max_active_chunks"]), 1)
	if cfg.has("max_activations_per_frame"):
		budgets.max_activations_per_frame = maxi(int(cfg["max_activations_per_frame"]), 1)
	if cfg.has("max_releases_per_frame"):
		budgets.max_releases_per_frame = maxi(int(cfg["max_releases_per_frame"]), 1)
	if cfg.has("max_load_dispatches_per_tick"):
		budgets.max_load_dispatches_per_tick = maxi(int(cfg["max_load_dispatches_per_tick"]), 1)
	if cfg.has("main_thread_budget_usec"):
		budgets.main_thread_budget_usec = maxi(int(cfg["main_thread_budget_usec"]), 50)
	if cfg.has("update_interval_sec"):
		budgets.update_interval_sec = maxf(float(cfg["update_interval_sec"]), 0.0)
	if cfg.has("max_queued_requests"):
		request_queue.max_queued_requests = maxi(int(cfg["max_queued_requests"]), 1)
	if cfg.has("max_concurrent_loads"):
		request_queue.max_concurrent_loads = clampi(int(cfg["max_concurrent_loads"]), 1, 16)
	if cfg.has("max_cached_resources"):
		resource_cache.max_cached_resources = maxi(int(cfg["max_cached_resources"]), 1)
	if cfg.has("unload_grace_msec"):
		resource_cache.unload_grace_msec = maxi(int(cfg["unload_grace_msec"]), 0)
	if cfg.has("max_speculative_chunks"):
		predictive_streamer.max_speculative_chunks = maxi(int(cfg["max_speculative_chunks"]), 0)
	sync_settings_to_components()
	return true


func export_config_dict() -> Dictionary:
	return {
		"schema_version": "1.0.0",
		"chunk_size": chunk_size,
		"use_3d_partitioning": use_3d_partitioning,
		"active_radius_chunks": active_radius_chunks,
		"unload_margin_chunks": unload_margin_chunks,
		"max_active_chunks": budgets.max_active_chunks,
		"max_queued_requests": request_queue.max_queued_requests,
		"max_concurrent_loads": request_queue.max_concurrent_loads,
		"max_cached_resources": resource_cache.max_cached_resources,
		"max_estimated_cache_bytes": resource_cache.max_estimated_cache_bytes,
		"unload_grace_msec": resource_cache.unload_grace_msec,
		"max_activations_per_frame": budgets.max_activations_per_frame,
		"max_releases_per_frame": budgets.max_releases_per_frame,
		"max_load_dispatches_per_tick": budgets.max_load_dispatches_per_tick,
		"main_thread_budget_usec": budgets.main_thread_budget_usec,
		"update_interval_sec": budgets.update_interval_sec,
		"enable_predictive_streaming": enable_predictive,
		"max_speculative_chunks": predictive_streamer.max_speculative_chunks,
		"lookahead_seconds": predictive_streamer.lookahead_seconds,
		"lod_distances": Array(lod_controller.lod_distances),
		"lod_hysteresis": lod_controller.hysteresis_distance,
		"lod_cull_distance": lod_controller.cull_distance,
	}


func step_streaming(delta: float, force_immediate: bool = true) -> void:
	if not budgets.should_step(delta, force_immediate):
		return
	_ensure_chunk_container()
	budgets.begin_tick()

	var obs_snapshots: Array[Dictionary] = []
	var obs_positions: Array[Vector3] = []
	for obs in _observers:
		if is_instance_valid(obs) and obs.enabled:
			var snap := obs.sample_motion(delta)
			obs_snapshots.append(snap)
			obs_positions.append(snap["position"] as Vector3)

	var sel := grid.select_chunks_for_observers(
		obs_positions, active_radius_chunks, unload_margin_chunks
	)
	var required_map: Dictionary = sel["required"]
	var retained_map: Dictionary = sel["retained"]
	var spec_map := predictive_streamer.compute_speculative_chunks(
		grid, obs_snapshots, required_map
	)

	_schedule_unwanted_chunks(retained_map, spec_map)
	_schedule_desired_chunks(required_map, spec_map)
	_process_queue_events()
	_execute_budgeted_releases()
	_execute_budgeted_activations()

	if enable_lod and not obs_positions.is_empty():
		lod_controller.update_all_groups(obs_positions)

	resource_cache.sweep_expired_unreferenced(Time.get_ticks_msec())
	var tick_usec := budgets.end_tick()
	diagnostics.record_tick_duration(tick_usec)


func get_diagnostics_snapshot() -> Dictionary:
	return diagnostics.build_snapshot(
		lifecycle,
		request_queue,
		resource_cache,
		budgets,
		lod_controller,
		multimesh_instancer,
		predictive_streamer
	)


func get_active_chunk_count() -> int:
	return _active_chunk_count


func shutdown_streaming() -> void:
	_pending_activations.clear()
	_pending_releases.clear()
	request_queue.shutdown()

	for cid in lifecycle.get_all_chunk_ids():
		var rec := lifecycle.get_record(cid)
		if rec.is_empty():
			continue
		var inst: Variant = rec.get("instance_node", null)
		if inst is Node3D and is_instance_valid(inst):
			state_store.capture_from_chunk_node(cid, inst as Node)
			var nd := inst as Node3D
			if nd.get_parent() != null:
				nd.get_parent().remove_child(nd)
			nd.free()
		multimesh_instancer.release_chunk_batches(cid)
		lod_controller.unregister_prefix(cid + "::")
		var rpath := str(rec.get("resource_path", ""))
		if not rpath.is_empty():
			resource_cache.release_owner(rpath, cid, Time.get_ticks_msec())
		lifecycle.bump_generation_for_abort(cid)
		rec["instance_node"] = null
		rec["loaded_resource"] = null
		rec["state"] = ElysiumChunkLifecycle.ChunkState.UNLOADED

	multimesh_instancer.clear_all_batches()
	lod_controller.clear_all_groups()
	resource_cache.force_clear_for_shutdown()
	lifecycle.prune_unloaded_records()
	_active_chunk_count = 0


func _ensure_chunk_container() -> void:
	if _chunk_root == null or not is_instance_valid(_chunk_root):
		_chunk_root = Node3D.new()
		_chunk_root.name = "StreamedChunks"
		add_child(_chunk_root)


func _resolve_chunk_resource_path(chunk_id: String) -> String:
	var m_entry := grid.get_manifest_entry(chunk_id)
	if not m_entry.is_empty():
		return str(m_entry.get("resource_path", ""))
	return ""


func _schedule_unwanted_chunks(retained_map: Dictionary, spec_map: Dictionary) -> void:
	for cid in lifecycle.get_all_chunk_ids():
		if retained_map.has(cid) or spec_map.has(cid):
			continue
		var st := lifecycle.get_state(cid)
		if (
			st == ElysiumChunkLifecycle.ChunkState.UNLOADED
			or st == ElysiumChunkLifecycle.ChunkState.RELEASE_PENDING
		):
			continue
		var rec := lifecycle.get_record(cid)
		var rpath := str(rec.get("resource_path", ""))
		lifecycle.bump_generation_for_abort(cid)
		if (
			st == ElysiumChunkLifecycle.ChunkState.QUEUED
			or st == ElysiumChunkLifecycle.ChunkState.LOADING
		):
			if not rpath.is_empty():
				request_queue.cancel_owner(rpath, cid)
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.RELEASE_PENDING)
			_enqueue_release(cid)
		elif st == ElysiumChunkLifecycle.ChunkState.ACTIVE:
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.DEACTIVATION_PENDING)
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.RELEASE_PENDING)
			_enqueue_release(cid)
		elif (
			st
			in [
				ElysiumChunkLifecycle.ChunkState.RESOURCE_READY,
				ElysiumChunkLifecycle.ChunkState.ACTIVATION_PENDING,
			]
		):
			_pending_activations.erase(cid)
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.RELEASE_PENDING)
			_enqueue_release(cid)
		elif st == ElysiumChunkLifecycle.ChunkState.FAILED:
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.UNLOADED)


func _schedule_desired_chunks(required_map: Dictionary, spec_map: Dictionary) -> void:
	var candidates: Array[Dictionary] = []
	for k in required_map.keys():
		var item: Dictionary = required_map[k]
		(
			candidates
			. append(
				{
					"chunk_id": str(item["chunk_id"]),
					"coords": item["coords"],
					"dist_sq": float(item["min_distance_sq"]),
					"speculative": false,
				}
			)
		)
	for sk in spec_map.keys():
		if required_map.has(sk):
			continue
		var sitem: Dictionary = spec_map[sk]
		(
			candidates
			. append(
				{
					"chunk_id": str(sitem["chunk_id"]),
					"coords": sitem["coords"],
					"dist_sq": float(sitem["dist_to_target_sq"]) + 100000.0,
					"speculative": true,
				}
			)
		)

	candidates.sort_custom(
		func(a: Dictionary, b: Dictionary) -> bool: return float(a["dist_sq"]) < float(b["dist_sq"])
	)

	var now_msec := Time.get_ticks_msec()
	var now_usec := Time.get_ticks_usec()
	for cand in candidates:
		var cid := str(cand["chunk_id"])
		var coords: Vector3i = cand["coords"]
		var is_spec := bool(cand["speculative"])
		var prio := 10000.0 / (1.0 + sqrt(maxf(float(cand["dist_sq"]), 0.0)))
		var st := lifecycle.get_state(cid)

		if st == ElysiumChunkLifecycle.ChunkState.RELEASE_PENDING and _pending_releases.has(cid):
			_execute_single_release(cid)
			st = lifecycle.get_state(cid)

		if st == ElysiumChunkLifecycle.ChunkState.QUEUED:
			var existing_rpath := str(lifecycle.get_record(cid).get("resource_path", ""))
			if not existing_rpath.is_empty():
				request_queue.update_owner_priority(existing_rpath, cid, prio)
			continue

		if st != ElysiumChunkLifecycle.ChunkState.UNLOADED:
			if st == ElysiumChunkLifecycle.ChunkState.RESOURCE_READY and not is_spec:
				lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.ACTIVATION_PENDING)
				_enqueue_activation(cid)
			continue

		var rpath := _resolve_chunk_resource_path(cid)
		var gen := lifecycle.begin_new_request(cid, coords, rpath, is_spec, now_usec)
		if gen < 0:
			continue

		# Procedural chunk path (when no external resource_path is needed)
		if rpath.is_empty() and _procedural_chunk_builder.is_valid():
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.RESOURCE_READY, gen)
			if not is_spec:
				lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.ACTIVATION_PENDING, gen)
				_enqueue_activation(cid)
			continue

		if rpath.is_empty():
			lifecycle.mark_failed(cid, gen, "no_resource_or_procedural_builder")
			chunk_load_failed.emit(cid, "no_resource_or_procedural_builder")
			continue

		var cached := resource_cache.try_acquire_existing(rpath, cid, now_msec)
		if cached != null:
			var rec := lifecycle.get_record(cid)
			rec["loaded_resource"] = cached
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.RESOURCE_READY, gen)
			if not is_spec:
				lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.ACTIVATION_PENDING, gen)
				_enqueue_activation(cid)
			continue

		var enq := request_queue.enqueue_request(rpath, cid, prio, gen)
		if bool(enq.get("accepted", false)):
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.QUEUED, gen)
		else:
			lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.UNLOADED, gen)


func _process_queue_events() -> void:
	var events := request_queue.pump(budgets.max_load_dispatches_per_tick)
	var now_msec := Time.get_ticks_msec()
	for ev in events:
		var etype := str(ev["type"])
		var rpath := str(ev["res_path"])
		if etype == "started":
			var s_owners: Dictionary = ev["owners"]
			for owner_k in s_owners.keys():
				var cid := str(owner_k)
				var ogen := int((s_owners[owner_k] as Dictionary)["generation"])
				lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.LOADING, ogen)
		elif etype == "completed":
			diagnostics.record_load_duration(int(ev["duration_usec"]))
			var res_obj: Resource = ev["resource"] as Resource
			var c_owners: Dictionary = ev["owners"]
			for owner_k in c_owners.keys():
				var cid := str(owner_k)
				var ogen := int((c_owners[owner_k] as Dictionary)["generation"])
				if not lifecycle.is_generation_current(cid, ogen):
					lifecycle.record_stale_rejection()
					continue
				var m_entry := grid.get_manifest_entry(cid)
				var est_b := int(m_entry.get("estimated_bytes", 65536))
				resource_cache.store_and_acquire(rpath, res_obj, cid, est_b, now_msec)
				var rec := lifecycle.get_record(cid)
				rec["loaded_resource"] = res_obj
				if lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.RESOURCE_READY, ogen):
					if not bool(rec.get("speculative", false)):
						lifecycle.transition(
							cid, ElysiumChunkLifecycle.ChunkState.ACTIVATION_PENDING, ogen
						)
						_enqueue_activation(cid)
		elif etype == "failed":
			var f_owners: Dictionary = ev["owners"]
			for owner_k in f_owners.keys():
				var cid := str(owner_k)
				var ogen := int((f_owners[owner_k] as Dictionary)["generation"])
				if lifecycle.mark_failed(cid, ogen, "resource_load_failed:" + rpath):
					chunk_load_failed.emit(cid, "resource_load_failed:" + rpath)


func _execute_budgeted_releases() -> void:
	while not _pending_releases.is_empty() and budgets.can_release_another():
		var cid := _pending_releases[0]
		_pending_releases.remove_at(0)
		_execute_single_release(cid)
		budgets.record_release()


func _execute_single_release(cid: String) -> void:
	_pending_releases.erase(cid)
	var rec := lifecycle.get_record(cid)
	if rec.is_empty():
		return
	var t0 := Time.get_ticks_usec()
	var inst: Variant = rec.get("instance_node", null)
	if inst is Node3D and is_instance_valid(inst):
		state_store.capture_from_chunk_node(cid, inst as Node)
		var nd := inst as Node3D
		if nd.get_parent() != null:
			nd.get_parent().remove_child(nd)
		nd.free()
		_active_chunk_count = maxi(_active_chunk_count - 1, 0)
		chunk_deactivated.emit(cid, rec["coords"] as Vector3i)
	multimesh_instancer.release_chunk_batches(cid)
	lod_controller.unregister_prefix(cid + "::")
	var rpath := str(rec.get("resource_path", ""))
	if not rpath.is_empty():
		resource_cache.release_owner(rpath, cid, Time.get_ticks_msec())
	rec["instance_node"] = null
	rec["loaded_resource"] = null
	lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.UNLOADED)
	diagnostics.record_release_duration(Time.get_ticks_usec() - t0)


func _execute_budgeted_activations() -> void:
	while (
		not _pending_activations.is_empty()
		and budgets.can_activate_another()
		and _active_chunk_count < budgets.max_active_chunks
	):
		var cid := _pending_activations[0]
		_pending_activations.remove_at(0)
		if lifecycle.get_state(cid) != ElysiumChunkLifecycle.ChunkState.ACTIVATION_PENDING:
			continue
		var rec := lifecycle.get_record(cid)
		var t0 := Time.get_ticks_usec()
		var chunk_node := _instantiate_chunk_node(cid, rec)
		if chunk_node == null:
			lifecycle.mark_failed(cid, int(rec["generation"]), "instantiation_failed")
			chunk_load_failed.emit(cid, "instantiation_failed")
			continue

		chunk_node.name = cid
		chunk_node.position = grid.chunk_to_world_origin(rec["coords"] as Vector3i)
		_chunk_root.add_child(chunk_node)
		state_store.apply_to_chunk_node(cid, chunk_node)

		var m_entry := grid.get_manifest_entry(cid)
		if enable_multimesh_instancing and m_entry.has("instances"):
			var raw_insts: Array = m_entry["instances"]
			var typed_insts: Array[Dictionary] = []
			for ri in raw_insts:
				if typeof(ri) == TYPE_DICTIONARY:
					typed_insts.append(ri)
			multimesh_instancer.build_chunk_batches(
				cid, chunk_node, typed_insts, _shared_mesh_library
			)

		_register_chunk_lod_children(cid, chunk_node)
		rec["instance_node"] = chunk_node
		rec["active_since_usec"] = Time.get_ticks_usec()
		lifecycle.transition(cid, ElysiumChunkLifecycle.ChunkState.ACTIVE, int(rec["generation"]))
		_active_chunk_count += 1
		budgets.record_activation()
		diagnostics.record_activation_duration(Time.get_ticks_usec() - t0)
		chunk_activated.emit(cid, rec["coords"] as Vector3i, chunk_node)


func _instantiate_chunk_node(cid: String, rec: Dictionary) -> Node3D:
	var res_v: Variant = rec.get("loaded_resource", null)
	if res_v is PackedScene:
		var inst := (res_v as PackedScene).instantiate()
		if inst is Node3D:
			return inst as Node3D
		var wrap := Node3D.new()
		wrap.add_child(inst)
		return wrap
	if res_v is Mesh:
		var mi := MeshInstance3D.new()
		mi.mesh = res_v as Mesh
		return mi
	if _procedural_chunk_builder.is_valid():
		var built: Variant = _procedural_chunk_builder.call(cid, rec["coords"] as Vector3i)
		if built is Node3D:
			return built as Node3D
	return null


func _register_chunk_lod_children(cid: String, chunk_node: Node3D) -> void:
	if not enable_lod or not chunk_node.has_meta("lod_groups"):
		return
	var groups_meta: Variant = chunk_node.get_meta("lod_groups")
	if typeof(groups_meta) != TYPE_ARRAY:
		return
	for g_idx in range((groups_meta as Array).size()):
		var g_info: Dictionary = (groups_meta as Array)[g_idx]
		var lod_nodes: Array[Node3D] = []
		var raw_names: Array = g_info.get("node_paths", [])
		for np in raw_names:
			var found := chunk_node.get_node_or_null(NodePath(str(np)))
			if found is Node3D:
				lod_nodes.append(found as Node3D)
		var imp_node: Node3D = null
		var imp_path := str(g_info.get("impostor_path", ""))
		if not imp_path.is_empty():
			var fn_imp := chunk_node.get_node_or_null(NodePath(imp_path))
			if fn_imp is Node3D:
				imp_node = fn_imp as Node3D
		if not lod_nodes.is_empty():
			var local_pos: Vector3 = g_info.get("local_pos", Vector3.ZERO)
			lod_controller.register_lod_group(
				"%s::grp_%d" % [cid, g_idx],
				chunk_node.position + local_pos,
				lod_nodes,
				imp_node,
				float(g_info.get("world_height", 4.0))
			)


func _enqueue_activation(cid: String) -> void:
	if not _pending_activations.has(cid):
		_pending_activations.append(cid)


func _enqueue_release(cid: String) -> void:
	if not _pending_releases.has(cid):
		_pending_releases.append(cid)
