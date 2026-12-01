@tool
class_name ElysiumSaveMigrator
extends RefCounted

var serializer := ElysiumSaveSerializer.new()

var _steps := {}
var _adj_forward := {}
var _adj_downgrade := {}


func register_step(
	source_version: int,
	target_version: int,
	step_id: String,
	transform: Callable,
	is_downgrade: bool = false
) -> Dictionary:
	var err := ""
	if step_id.is_empty() or source_version < 1 or target_version < 1:
		err = "invalid_step_parameters"
	elif source_version == target_version:
		err = "self_migration_prohibited"
	elif not is_downgrade and target_version < source_version:
		err = "implicit_downgrade_prohibited"
	elif is_downgrade and target_version > source_version:
		err = "invalid_downgrade_direction"
	elif _steps.has(_edge_key(source_version, target_version)):
		err = "ambiguous_migration_path"
	elif not is_downgrade and _can_reach(target_version, source_version, true):
		err = "migration_cycle_detected"

	if not err.is_empty():
		return {"ok": false, "error": err}

	_steps[_edge_key(source_version, target_version)] = {
		"source_version": source_version,
		"target_version": target_version,
		"step_id": step_id,
		"transform": transform,
		"is_downgrade": is_downgrade,
	}
	var adj: Dictionary = _adj_downgrade if is_downgrade else _adj_forward
	if not adj.has(source_version):
		adj[source_version] = []
	(adj[source_version] as Array).append(target_version)
	return {"ok": true}


func resolve_path(
	source_version: int, target_version: int, allow_downgrade: bool = false
) -> Dictionary:
	if source_version == target_version:
		return {"ok": true, "steps": []}
	if source_version > target_version and not allow_downgrade:
		return {"ok": false, "error": "unsupported_newer_save_version"}

	var adj: Dictionary = _adj_forward if target_version > source_version else _adj_downgrade
	var dist := {source_version: 0}
	var ways := {source_version: 1}
	var parent := {}
	var queue: Array[int] = [source_version]

	while not queue.is_empty():
		var cur: int = queue.pop_front()
		var d_cur := int(dist[cur])
		var neighbors: Array = (adj.get(cur, []) as Array).duplicate()
		neighbors.sort()
		for nxt_v in neighbors:
			var nxt := int(nxt_v)
			if not dist.has(nxt):
				dist[nxt] = d_cur + 1
				ways[nxt] = int(ways[cur])
				parent[nxt] = cur
				queue.append(nxt)
			elif int(dist[nxt]) == d_cur + 1:
				ways[nxt] = int(ways[nxt]) + int(ways[cur])

	var res := {"ok": false, "error": "missing_migration_path"}
	if dist.has(target_version):
		if int(ways[target_version]) > 1:
			res = {"ok": false, "error": "ambiguous_migration_path"}
		else:
			var vers: Array[int] = [target_version]
			while vers[vers.size() - 1] != source_version:
				vers.append(int(parent[vers[vers.size() - 1]]))
			vers.reverse()
			var chain: Array[Dictionary] = []
			for i in range(vers.size() - 1):
				chain.append(_steps[_edge_key(vers[i], vers[i + 1])] as Dictionary)
			res = {"ok": true, "steps": chain}
	return res


func migrate_container(
	container: Dictionary,
	target_version: int,
	validators: Dictionary = {},
	allow_downgrade: bool = false
) -> Dictionary:
	var t0 := Time.get_ticks_usec()
	var ver_check := serializer.verify_container_integrity(container)
	if not bool(ver_check["valid"]):
		return {"ok": false, "error": str(ver_check["error"])}

	var src_ver := int(container.get("schema_version", 1))
	if validators.has(src_ver):
		var sv: ElysiumSaveSchemaValidator = validators[src_ver]
		var sv_out := sv.validate_payload(container["payload"] as Dictionary)
		if not bool(sv_out["valid"]):
			return {
				"ok": false,
				"error": "source_save_invalid_before_migration",
				"findings": sv_out["findings"],
			}

	var plan := resolve_path(src_ver, target_version, allow_downgrade)
	if not bool(plan["ok"]):
		return plan

	var dec := serializer.decode_domain_value(container["payload"])
	if not bool(dec["ok"]):
		return {"ok": false, "error": str(dec["error"])}

	var working_domain: Dictionary = (dec["value"] as Dictionary).duplicate(true)
	var step_ids: Array[String] = []
	var hop_err := _run_hops(plan["steps"] as Array, working_domain, validators, step_ids)
	if not bool(hop_err["ok"]):
		return hop_err

	var out_doc := container.duplicate(true)
	out_doc["schema_version"] = target_version
	out_doc["transaction_generation"] = int(container.get("transaction_generation", 0)) + 1
	out_doc["modified_at_utc"] = Time.get_datetime_string_from_system(true, false) + "Z"
	out_doc["payload"] = hop_err["encoded_payload"]
	var new_sha := serializer.compute_container_sha256(out_doc)
	(out_doc["integrity"] as Dictionary)["sha256"] = new_sha

	return {
		"ok": true,
		"container": out_doc,
		"source_version": src_ver,
		"target_version": target_version,
		"steps_applied": step_ids,
		"duration_usec": Time.get_ticks_usec() - t0,
	}


func migrate_slot_in_storage(
	storage: ElysiumTransactionalStorage,
	profile_id: String,
	slot_id: String,
	target_version: int,
	validators: Dictionary = {},
	dry_run: bool = false,
	allow_downgrade: bool = false
) -> Dictionary:
	var loaded := storage.load_slot(profile_id, slot_id, false)
	if not bool(loaded["ok"]):
		return loaded
	var orig_doc: Dictionary = loaded["container"]
	var mig := migrate_container(orig_doc, target_version, validators, allow_downgrade)
	if not bool(mig["ok"]) or dry_run:
		mig["dry_run"] = dry_run
		return mig

	var migrated_doc: Dictionary = mig["container"]
	var dec_payload := serializer.decode_domain_value(migrated_doc["payload"])
	var save_res := (
		storage
		. save_slot(
			{
				"profile_id": profile_id,
				"slot_id": slot_id,
				"slot_kind": str(orig_doc.get("slot_kind", "manual")),
				"display_name": str(orig_doc.get("display_name", slot_id)),
				"schema_version": target_version,
				"game_version": str(orig_doc.get("game_version", "0.1.0")),
				"module_versions": orig_doc.get("module_versions", {}),
				"payload": dec_payload["value"],
			}
		)
	)
	if not bool(save_res["ok"]):
		return save_res
	mig["dry_run"] = false
	mig["transaction_generation"] = save_res["transaction_generation"]
	return mig


func compare_containers(baseline: Dictionary, candidate: Dictionary) -> Dictionary:
	var added: Array[String] = []
	var removed: Array[String] = []
	var modified: Array[Dictionary] = []
	var type_changes: Array[Dictionary] = []

	_diff_values(
		baseline.get("payload", {}),
		candidate.get("payload", {}),
		"$.payload",
		added,
		removed,
		modified,
		type_changes
	)
	return {
		"identical_effective_state":
		added.is_empty() and removed.is_empty() and modified.is_empty() and type_changes.is_empty(),
		"schema_version_before": int(baseline.get("schema_version", 1)),
		"schema_version_after": int(candidate.get("schema_version", 1)),
		"added_fields": added,
		"removed_fields": removed,
		"modified_fields": modified,
		"type_changes": type_changes,
		"potential_unintended_data_loss": not removed.is_empty(),
	}


func _run_hops(
	steps: Array, initial_domain: Dictionary, validators: Dictionary, step_ids: Array[String]
) -> Dictionary:
	var cur_domain := initial_domain.duplicate(true)
	var cur_encoded: Variant = serializer.encode_domain_value(cur_domain)["value"]
	for step_v in steps:
		var step: Dictionary = step_v
		var fn: Callable = step["transform"]
		var transformed: Variant = fn.call(cur_domain.duplicate(true))
		if typeof(transformed) != TYPE_DICTIONARY:
			return {"ok": false, "error": "invalid_intermediate_migration_state"}
		cur_domain = transformed as Dictionary
		var enc := serializer.encode_domain_value(cur_domain)
		if not bool(enc["ok"]):
			return {"ok": false, "error": str(enc["error"])}
		cur_encoded = enc["value"]
		var tgt_v := int(step["target_version"])
		if validators.has(tgt_v):
			var v: ElysiumSaveSchemaValidator = validators[tgt_v]
			var v_res := v.validate_payload(cur_encoded as Dictionary)
			if not bool(v_res["valid"]):
				return {
					"ok": false,
					"error": "invalid_intermediate_migration_state",
					"findings": v_res["findings"],
				}
		step_ids.append(str(step["step_id"]))
	return {"ok": true, "encoded_payload": cur_encoded}


func _diff_values(
	a: Variant,
	b: Variant,
	path: String,
	added: Array[String],
	removed: Array[String],
	modified: Array[Dictionary],
	type_changes: Array[Dictionary]
) -> void:
	var ta := _logical_type(a)
	var tb := _logical_type(b)
	if ta != tb:
		type_changes.append({"path": path, "before_type": ta, "after_type": tb})
		return
	if ta == "object":
		var da: Dictionary = a
		var db: Dictionary = b
		var all_keys := {}
		for k in da.keys():
			all_keys[str(k)] = true
		for k in db.keys():
			all_keys[str(k)] = true
		var sorted_keys := all_keys.keys()
		sorted_keys.sort()
		for k_v in sorted_keys:
			var k := str(k_v)
			var sub := path + "." + k
			if not da.has(k):
				added.append(sub)
			elif not db.has(k):
				removed.append(sub)
			else:
				_diff_values(da[k], db[k], sub, added, removed, modified, type_changes)
	elif serializer.canonical_json_string(a) != serializer.canonical_json_string(b):
		modified.append({"path": path, "before": a, "after": b})


func _logical_type(v: Variant) -> String:
	var t := typeof(v)
	var res := str(t)
	if t == TYPE_DICTIONARY:
		var d: Dictionary = v
		res = str(d["$type"]) if d.has("$type") else "object"
	elif t == TYPE_ARRAY:
		res = "array"
	elif t == TYPE_INT:
		res = "int"
	elif t == TYPE_FLOAT:
		res = "float"
	elif t == TYPE_STRING:
		res = "string"
	elif t == TYPE_BOOL:
		res = "bool"
	return res


func _can_reach(start_v: int, goal_v: int, forward: bool) -> bool:
	var adj: Dictionary = _adj_forward if forward else _adj_downgrade
	var seen := {start_v: true}
	var stack: Array[int] = [start_v]
	while not stack.is_empty():
		var cur: int = stack.pop_back()
		if cur == goal_v:
			return true
		for nxt_v in adj.get(cur, []):
			var nxt := int(nxt_v)
			if not seen.has(nxt):
				seen[nxt] = true
				stack.append(nxt)
	return false


func _edge_key(src: int, tgt: int) -> String:
	return "%d->%d" % [src, tgt]
