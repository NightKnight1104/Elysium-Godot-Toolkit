@tool
class_name ElysiumStateAssertionEngine
extends RefCounted

var _results: Array[Dictionary] = []


func clear_results() -> void:
	_results.clear()


func get_results() -> Array[Dictionary]:
	return _results.duplicate(true)


func get_failures() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for r in _results:
		if not bool(r["passed"]):
			out.append(r)
	return out


static func variants_equal(a: Variant, b: Variant) -> bool:
	var ta := typeof(a)
	var tb := typeof(b)
	if ta == TYPE_NIL or tb == TYPE_NIL:
		return ta == tb
	if ta in [TYPE_INT, TYPE_FLOAT] and tb in [TYPE_INT, TYPE_FLOAT]:
		return is_equal_approx(float(a), float(b))
	if ta == TYPE_ARRAY and tb == TYPE_ARRAY:
		return _arrays_equal(a as Array, b as Array)
	if ta == TYPE_DICTIONARY and tb == TYPE_DICTIONARY:
		return _dicts_equal(a as Dictionary, b as Dictionary)
	if ta != tb:
		return false
	return bool(a == b)


func assert_equals(
	actual: Variant, expected: Variant, step_id: String, description: String = ""
) -> Dictionary:
	var ok: bool = variants_equal(actual, expected)
	return _record(ok, "equals", expected, actual, step_id, description)


func assert_not_equals(
	actual: Variant, forbidden: Variant, step_id: String, description: String = ""
) -> Dictionary:
	var ok: bool = not variants_equal(actual, forbidden)
	return _record(ok, "not_equals", "!= " + str(forbidden), actual, step_id, description)


func assert_approx(
	actual: float, expected: float, tolerance: float, step_id: String, description: String = ""
) -> Dictionary:
	var ok := (
		not is_nan(actual)
		and not is_nan(expected)
		and absf(actual - expected) <= maxf(tolerance, 0.0)
	)
	return _record(
		ok, "approx", "%.4f +/- %.4f" % [expected, tolerance], actual, step_id, description
	)


func assert_in_range(
	actual: float, min_val: float, max_val: float, step_id: String, description: String = ""
) -> Dictionary:
	var ok := not is_nan(actual) and actual >= min_val and actual <= max_val
	return _record(
		ok, "in_range", "[%s, %s]" % [str(min_val), str(max_val)], actual, step_id, description
	)


func assert_not_null(actual: Variant, step_id: String, description: String = "") -> Dictionary:
	return _record(actual != null, "not_null", "non-null", actual, step_id, description)


func assert_node_alive(
	node_or_obj: Variant, step_id: String, description: String = ""
) -> Dictionary:
	var alive := node_or_obj != null and is_instance_valid(node_or_obj)
	return _record(
		alive,
		"node_alive",
		"valid live Object/Node",
		"valid" if alive else "null_or_freed",
		step_id,
		description
	)


func assert_state_transition(
	prev_state: String,
	next_state: String,
	allowed_transitions: Dictionary,
	step_id: String,
	description: String = ""
) -> Dictionary:
	var allowed: Array = allowed_transitions.get(prev_state, [])
	var ok := allowed.has(next_state)
	return _record(
		ok,
		"state_transition",
		"%s -> one of %s" % [prev_state, str(allowed)],
		"%s -> %s" % [prev_state, next_state],
		step_id,
		description
	)


func assert_collection_contains(
	collection: Variant, item: Variant, step_id: String, description: String = ""
) -> Dictionary:
	var ok := false
	if typeof(collection) == TYPE_ARRAY:
		ok = (collection as Array).has(item)
	elif typeof(collection) == TYPE_DICTIONARY:
		ok = (collection as Dictionary).has(item)
	return _record(ok, "contains", "contains " + str(item), collection, step_id, description)


func assert_disjoint_sets(
	items_a: Array, items_b: Array, step_id: String, description: String = ""
) -> Dictionary:
	var overlap := []
	for elem in items_a:
		if items_b.has(elem) and not overlap.has(elem):
			overlap.append(elem)
	return _record(
		overlap.is_empty(),
		"disjoint_sets",
		"zero overlapping items (no inventory/storage duplication)",
		overlap,
		step_id,
		description
	)


func assert_distance_3d_lte(
	pos_a: Vector3, pos_b: Vector3, max_distance: float, step_id: String, description: String = ""
) -> Dictionary:
	var d := pos_a.distance_to(pos_b) if (pos_a.is_finite() and pos_b.is_finite()) else INF
	return _record(
		d <= max_distance,
		"distance_3d_lte",
		"<= %.3f" % max_distance,
		snappedf(d, 0.001),
		step_id,
		description
	)


func assert_distance_2d_lte(
	pos_a: Vector2, pos_b: Vector2, max_distance: float, step_id: String, description: String = ""
) -> Dictionary:
	var d := pos_a.distance_to(pos_b) if (pos_a.is_finite() and pos_b.is_finite()) else INF
	return _record(
		d <= max_distance,
		"distance_2d_lte",
		"<= %.3f" % max_distance,
		snappedf(d, 0.001),
		step_id,
		description
	)


func assert_vital_bounds(
	hp: float,
	max_hp: float,
	stamina: float,
	max_stamina: float,
	step_id: String,
	description: String = ""
) -> Dictionary:
	var ok := (
		hp >= 0.0 and hp <= max_hp and stamina >= 0.0 and stamina <= max_stamina and max_hp > 0.0
	)
	var actual_s := "hp=%.1f/%.1f, stamina=%.1f/%.1f" % [hp, max_hp, stamina, max_stamina]
	return _record(
		ok,
		"vital_bounds",
		"0 <= hp <= max_hp and 0 <= stamina <= max_stamina",
		actual_s,
		step_id,
		description
	)


func assert_single_reward_grant(
	grant_counts_by_reward_id: Dictionary,
	reward_id: String,
	step_id: String,
	description: String = ""
) -> Dictionary:
	var cnt := int(grant_counts_by_reward_id.get(reward_id, 0))
	return _record(
		cnt == 1,
		"single_reward_grant",
		1,
		cnt,
		step_id,
		description if not description.is_empty() else "Reward '%s' must grant once" % reward_id
	)


func assert_freed_npc_no_pending_tasks(
	npc_ref: Variant, pending_tasks_by_npc: Dictionary, npc_id: String, step_id: String
) -> Dictionary:
	var is_gone := npc_ref == null or not is_instance_valid(npc_ref)
	var pending_cnt := int(pending_tasks_by_npc.get(npc_id, 0))
	var ok := (not is_gone) or (pending_cnt == 0)
	return _record(
		ok,
		"freed_npc_no_pending_tasks",
		"0 pending tasks when freed",
		pending_cnt,
		step_id,
		"Freed NPC '%s' must not retain pending tasks" % npc_id
	)


func assert_custom(predicate: Callable, step_id: String, description: String = "") -> Dictionary:
	if not predicate.is_valid():
		return _record(false, "custom", true, "invalid_callable", step_id, description)
	var verdict := bool(predicate.call())
	return _record(verdict, "custom", true, verdict, step_id, description)


func evaluate_declarative_op(
	op: String, state_snapshot: Dictionary, params: Dictionary, step_id: String
) -> Dictionary:
	var key := str(params.get("key", ""))
	var actual: Variant = _lookup_dotted(state_snapshot, key)
	var desc := str(params.get("description", "Assert %s (%s)" % [key, op]))
	var res := {}
	if op == "equals":
		res = assert_equals(actual, params.get("expected"), step_id, desc)
	elif op == "not_equals":
		res = assert_not_equals(actual, params.get("expected"), step_id, desc)
	elif op == "approx":
		res = assert_approx(
			float(actual),
			float(params.get("expected", 0.0)),
			float(params.get("tolerance", 0.01)),
			step_id,
			desc
		)
	elif op == "in_range":
		res = assert_in_range(
			float(actual),
			float(params.get("min", 0.0)),
			float(params.get("max", 1.0)),
			step_id,
			desc
		)
	elif op == "not_null":
		res = assert_not_null(actual, step_id, desc)
	elif op == "is_null":
		res = _record(actual == null, "is_null", null, actual, step_id, desc)
	elif op == "contains":
		res = assert_collection_contains(actual, params.get("item"), step_id, desc)
	elif op == "not_contains":
		var has_it := (
			(actual as Array).has(params.get("item"))
			if typeof(actual) == TYPE_ARRAY
			else (
				(actual as Dictionary).has(params.get("item"))
				if typeof(actual) == TYPE_DICTIONARY
				else false
			)
		)
		res = _record(
			not has_it, "not_contains", "lacks " + str(params.get("item")), actual, step_id, desc
		)
	elif op == "distance_lte":
		res = _eval_declarative_distance(state_snapshot, actual, params, step_id, desc)
	elif op == "disjoint_sets":
		var other_k := str(params.get("other_key", ""))
		var arr_a: Array = actual if typeof(actual) == TYPE_ARRAY else []
		var other_v: Variant = _lookup_dotted(state_snapshot, other_k)
		var arr_b: Array = other_v if typeof(other_v) == TYPE_ARRAY else []
		res = assert_disjoint_sets(arr_a, arr_b, step_id, desc)
	elif op == "invariant_non_negative":
		res = assert_in_range(float(actual), 0.0, 1e12, step_id, desc)
	elif op == "invariant_lte_key":
		var max_k := str(params.get("max_key", ""))
		var max_v := float(_lookup_dotted(state_snapshot, max_k))
		res = assert_in_range(float(actual), -1e12, max_v, step_id, desc)
	else:
		res = _record(false, op, "supported_op", op, step_id, "Unsupported op: " + op)
	return res


func _eval_declarative_distance(
	state_snapshot: Dictionary, actual: Variant, params: Dictionary, step_id: String, desc: String
) -> Dictionary:
	var target_v: Variant = _lookup_dotted(state_snapshot, str(params.get("target_key", "")))
	var max_d := float(params.get("max_distance", 1.0))
	if typeof(actual) == TYPE_VECTOR3 and typeof(target_v) == TYPE_VECTOR3:
		return assert_distance_3d_lte(actual as Vector3, target_v as Vector3, max_d, step_id, desc)
	if typeof(actual) == TYPE_VECTOR2 and typeof(target_v) == TYPE_VECTOR2:
		return assert_distance_2d_lte(actual as Vector2, target_v as Vector2, max_d, step_id, desc)
	if typeof(actual) == TYPE_ARRAY and typeof(target_v) == TYPE_ARRAY:
		var a := actual as Array
		var b := target_v as Array
		if a.size() == 3 and b.size() == 3:
			return assert_distance_3d_lte(
				Vector3(float(a[0]), float(a[1]), float(a[2])),
				Vector3(float(b[0]), float(b[1]), float(b[2])),
				max_d,
				step_id,
				desc
			)
	return _record(false, "distance_lte", "<= %.3f" % max_d, actual, step_id, desc)


static func _lookup_dotted(root_dict: Dictionary, dotted_key: String) -> Variant:
	if dotted_key.is_empty():
		return null
	var parts := dotted_key.split(".")
	var cur: Variant = root_dict
	for p in parts:
		if typeof(cur) != TYPE_DICTIONARY or not (cur as Dictionary).has(p):
			return null
		cur = (cur as Dictionary)[p]
	return cur


static func _arrays_equal(a: Array, b: Array) -> bool:
	if a.size() != b.size():
		return false
	for i in range(a.size()):
		if not variants_equal(a[i], b[i]):
			return false
	return true


static func _dicts_equal(a: Dictionary, b: Dictionary) -> bool:
	if a.size() != b.size():
		return false
	for k in a.keys():
		if not b.has(k) or not variants_equal(a[k], b[k]):
			return false
	return true


func _record(
	passed: bool,
	kind: String,
	expected: Variant,
	actual: Variant,
	step_id: String,
	description: String
) -> Dictionary:
	var msg := (
		description
		if not description.is_empty()
		else "Assertion '%s' at step '%s'" % [kind, step_id]
	)
	if not passed:
		msg += " [FAILED: expected=%s, actual=%s]" % [str(expected), str(actual)]
	var entry := {
		"passed": passed,
		"assertion_kind": kind,
		"step_id": step_id,
		"expected": expected,
		"actual": actual,
		"message": msg,
	}
	_results.append(entry)
	return entry
