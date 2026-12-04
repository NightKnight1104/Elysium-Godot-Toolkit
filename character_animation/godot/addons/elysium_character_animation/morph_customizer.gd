@tool
class_name ElysiumMorphCustomizer
extends RefCounted

const PRESET_SCHEMA_VERSION := "1.0.0"

var symmetry_enabled := true
var auto_resolve_exclusivity := true
var max_category_abs_sum := 2.5
var max_total_abs_sum := 6.0
var max_undo_steps := 64

var _meshes: Array[MeshInstance3D] = []
var _morph_defs := {}
var _values := {}
var _symmetric_peers := {}
var _exclusive_groups := {}
var _dependencies := {}
var _undo_stack: Array[Dictionary] = []
var _redo_stack: Array[Dictionary] = []


func bind_meshes(meshes: Array[MeshInstance3D]) -> Dictionary:
	_meshes.clear()
	_morph_defs.clear()
	_values.clear()
	_undo_stack.clear()
	_redo_stack.clear()

	for mi in meshes:
		if mi == null or not is_instance_valid(mi):
			continue
		var arr_mesh := mi.mesh as ArrayMesh
		if arr_mesh == null:
			continue
		_meshes.append(mi)
		var is_norm := arr_mesh.blend_shape_mode == Mesh.BLEND_SHAPE_MODE_NORMALIZED
		var def_min := 0.0 if is_norm else -1.0
		var def_max := 1.0
		for bs_i in range(arr_mesh.get_blend_shape_count()):
			var mname := str(arr_mesh.get_blend_shape_name(bs_i))
			if mname.is_empty():
				continue
			if not _morph_defs.has(mname):
				_morph_defs[mname] = {
					"name": mname,
					"category": _infer_category(mname),
					"blend_mode": "normalized" if is_norm else "relative",
					"min_value": def_min,
					"max_value": def_max,
					"default_value": 0.0,
				}
				_values[mname] = clampf(mi.get_blend_shape_value(bs_i), def_min, def_max)
	return {
		"bound_mesh_count": _meshes.size(),
		"discovered_morph_count": _morph_defs.size(),
		"morph_names": list_morph_names(),
	}


func list_morph_names(category_filter: String = "") -> Array[String]:
	var names: Array[String] = []
	for k in _morph_defs.keys():
		var mname := str(k)
		if category_filter.is_empty() or str(_morph_defs[mname]["category"]) == category_filter:
			names.append(mname)
	names.sort()
	return names


func configure_morph(
	morph_name: String, category: String, min_val: float, max_val: float, default_val: float = 0.0
) -> bool:
	if not _morph_defs.has(morph_name) or min_val > max_val:
		return false
	var d: Dictionary = _morph_defs[morph_name]
	d["category"] = category
	d["min_value"] = min_val
	d["max_value"] = max_val
	d["default_value"] = clampf(default_val, min_val, max_val)
	_values[morph_name] = clampf(float(_values.get(morph_name, default_val)), min_val, max_val)
	_apply_single_to_meshes(morph_name, float(_values[morph_name]))
	return true


func link_symmetric_pair(left_morph: String, right_morph: String) -> bool:
	if left_morph.is_empty() or right_morph.is_empty() or left_morph == right_morph:
		return false
	_symmetric_peers[left_morph] = right_morph
	_symmetric_peers[right_morph] = left_morph
	return true


func add_exclusive_group(group_id: String, morph_names: Array[String]) -> bool:
	if group_id.is_empty() or morph_names.size() < 2:
		return false
	_exclusive_groups[group_id] = morph_names.duplicate()
	return true


func add_dependency_rule(
	dependent_morph: String, required_morph: String, min_required_value: float = 0.1
) -> bool:
	if dependent_morph.is_empty() or required_morph.is_empty():
		return false
	_dependencies[dependent_morph] = {
		"required_morph": required_morph,
		"min_value": min_required_value,
	}
	return true


func get_morph_value(morph_name: String) -> float:
	return float(_values.get(morph_name, 0.0))


func get_all_values() -> Dictionary:
	return _values.duplicate(true)


func set_morph_value(
	morph_name: String,
	raw_value: float,
	record_undo: bool = true,
	allow_asymmetric_override: bool = false
) -> Dictionary:
	if not _morph_defs.has(morph_name):
		return {"ok": false, "error": "missing_morph_target:" + morph_name}
	if is_nan(raw_value) or is_inf(raw_value):
		return {"ok": false, "error": "non_finite_morph_value"}

	if record_undo:
		_push_undo_snapshot()

	var def_d: Dictionary = _morph_defs[morph_name]
	var clamped := clampf(raw_value, float(def_d["min_value"]), float(def_d["max_value"]))
	_values[morph_name] = clamped
	_apply_single_to_meshes(morph_name, clamped)

	if symmetry_enabled and not allow_asymmetric_override and _symmetric_peers.has(morph_name):
		var peer := str(_symmetric_peers[morph_name])
		if _morph_defs.has(peer):
			var peer_def: Dictionary = _morph_defs[peer]
			var p_val := clampf(clamped, float(peer_def["min_value"]), float(peer_def["max_value"]))
			_values[peer] = p_val
			_apply_single_to_meshes(peer, p_val)

	if auto_resolve_exclusivity and absf(clamped) > 0.0001:
		_resolve_exclusive_peers(morph_name)

	return {"ok": true, "applied_value": clamped}


func validate_current_combination() -> Dictionary:
	var diags: Array[Dictionary] = []
	var cat_sums := {}
	var total_abs := 0.0

	for k in _values.keys():
		var mname := str(k)
		var v := absf(float(_values[mname]))
		total_abs += v
		var cat := str((_morph_defs[mname] as Dictionary)["category"])
		cat_sums[cat] = float(cat_sums.get(cat, 0.0)) + v

	for cat_k in cat_sums.keys():
		var csum := float(cat_sums[cat_k])
		if csum > max_category_abs_sum:
			(
				diags
				. append(
					{
						"code": "extreme_category_combination",
						"severity": "WARNING",
						"target": str(cat_k),
						"message":
						(
							"Category '%s' abs morph sum (%.2f) > limit (%.2f)."
							% [str(cat_k), csum, max_category_abs_sum]
						),
					}
				)
			)
	if total_abs > max_total_abs_sum:
		(
			diags
			. append(
				{
					"code": "extreme_total_morph_sum",
					"severity": "WARNING",
					"target": "all_categories",
					"message":
					"Total abs morph sum (%.2f) > limit (%.2f)." % [total_abs, max_total_abs_sum],
				}
			)
		)

	_check_exclusivity_and_dependencies(diags)
	var err_cnt := 0
	for d in diags:
		if str(d["severity"]) == "ERROR":
			err_cnt += 1
	return {
		"valid": err_cnt == 0 and diags.is_empty(),
		"has_errors": err_cnt > 0,
		"warning_count": diags.size() - err_cnt,
		"error_count": err_cnt,
		"category_abs_sums": cat_sums,
		"total_abs_sum": snappedf(total_abs, 0.001),
		"diagnostics": diags,
	}


func export_preset_dict(preset_id: String, display_name: String = "") -> Dictionary:
	var clean_vals := {}
	for mname in list_morph_names():
		clean_vals[mname] = snappedf(float(_values[mname]), 0.0001)
	return {
		"schema_version": PRESET_SCHEMA_VERSION,
		"preset_id": preset_id,
		"name": display_name if not display_name.is_empty() else preset_id,
		"symmetry_enabled": symmetry_enabled,
		"values": clean_vals,
	}


func apply_preset_dict(doc: Dictionary, strict_missing: bool = false) -> Dictionary:
	if str(doc.get("schema_version", "")) != PRESET_SCHEMA_VERSION:
		return {"ok": false, "error": "unsupported_preset_schema"}
	var vals_v: Variant = doc.get("values", null)
	if typeof(vals_v) != TYPE_DICTIONARY:
		return {"ok": false, "error": "missing_values_dict"}

	var vals := vals_v as Dictionary
	var missing: Array[String] = []
	for k in vals.keys():
		if not _morph_defs.has(str(k)):
			missing.append(str(k))
	if strict_missing and not missing.is_empty():
		return {"ok": false, "error": "incompatible_missing_morphs", "missing_morphs": missing}

	_push_undo_snapshot()
	reset_all(false)
	if doc.has("symmetry_enabled"):
		symmetry_enabled = bool(doc["symmetry_enabled"])

	var clamped_morphs: Array[String] = []
	for k in vals.keys():
		var mname := str(k)
		if not _morph_defs.has(mname):
			continue
		var raw_f := float(vals[k])
		var d: Dictionary = _morph_defs[mname]
		if raw_f < float(d["min_value"]) or raw_f > float(d["max_value"]):
			clamped_morphs.append(mname)
		set_morph_value(mname, raw_f, false, true)

	return {
		"ok": true,
		"missing_morphs": missing,
		"clamped_morphs": clamped_morphs,
		"validation": validate_current_combination(),
	}


func randomize_character(seed_val: int, respect_safe_budget: bool = true) -> Dictionary:
	_push_undo_snapshot()
	reset_all(false)
	var rng := RandomNumberGenerator.new()
	rng.seed = maxi(seed_val, 0)
	rng.state = 0

	var visited_peers := {}
	for mname in list_morph_names():
		if visited_peers.has(mname):
			continue
		var d: Dictionary = _morph_defs[mname]
		var lo := float(d["min_value"])
		var hi := float(d["max_value"])
		if respect_safe_budget:
			lo *= 0.45
			hi *= 0.45
		var sample := snappedf(rng.randf_range(lo, hi), 0.001)
		set_morph_value(mname, sample, false, not symmetry_enabled)
		if symmetry_enabled and _symmetric_peers.has(mname):
			visited_peers[str(_symmetric_peers[mname])] = true

	# Satisfy any dependency rules deterministically
	for dep_k in _dependencies.keys():
		var dep_m := str(dep_k)
		if absf(get_morph_value(dep_m)) > 0.01:
			var rule: Dictionary = _dependencies[dep_m]
			var req_m := str(rule["required_morph"])
			var min_v := float(rule["min_value"])
			if _morph_defs.has(req_m) and get_morph_value(req_m) < min_v:
				set_morph_value(req_m, min_v, false, true)

	return export_preset_dict("seed_%d" % seed_val)


func reset_all(record_undo: bool = true) -> void:
	if record_undo:
		_push_undo_snapshot()
	for mname in _morph_defs.keys():
		var def_v := float((_morph_defs[mname] as Dictionary)["default_value"])
		_values[mname] = def_v
		_apply_single_to_meshes(str(mname), def_v)


func undo() -> bool:
	if _undo_stack.is_empty():
		return false
	_redo_stack.append(_values.duplicate(true))
	var snap: Dictionary = _undo_stack.pop_back()
	_restore_raw_snapshot(snap)
	return true


func redo() -> bool:
	if _redo_stack.is_empty():
		return false
	_undo_stack.append(_values.duplicate(true))
	var snap: Dictionary = _redo_stack.pop_back()
	_restore_raw_snapshot(snap)
	return true


static func _infer_category(morph_name: String) -> String:
	var low := morph_name.to_lower()
	for kw in ["jaw", "brow", "cheek", "nose", "lip", "eye", "ear", "face", "visor"]:
		if low.contains(kw):
			return "face"
	return "body"


func _push_undo_snapshot() -> void:
	if _undo_stack.size() >= max_undo_steps:
		_undo_stack.pop_front()
	_undo_stack.append(_values.duplicate(true))
	_redo_stack.clear()


func _restore_raw_snapshot(snap: Dictionary) -> void:
	for k in snap.keys():
		var mname := str(k)
		if _morph_defs.has(mname):
			var v := float(snap[k])
			_values[mname] = v
			_apply_single_to_meshes(mname, v)


func _resolve_exclusive_peers(active_morph: String) -> void:
	for grp_id in _exclusive_groups.keys():
		var members: Array = _exclusive_groups[grp_id]
		if members.has(active_morph):
			for other in members:
				var om := str(other)
				if om != active_morph and _morph_defs.has(om):
					_values[om] = 0.0
					_apply_single_to_meshes(om, 0.0)


func _check_exclusivity_and_dependencies(diags: Array[Dictionary]) -> void:
	for grp_id in _exclusive_groups.keys():
		var active: Array[String] = []
		for m in _exclusive_groups[grp_id]:
			if absf(get_morph_value(str(m))) > 0.001:
				active.append(str(m))
		if active.size() > 1:
			(
				diags
				. append(
					{
						"code": "mutually_exclusive_morphs_active",
						"severity": "ERROR",
						"target": str(grp_id),
						"message":
						"Mutually exclusive morphs active simultaneously: %s" % str(active),
					}
				)
			)
	for dep_k in _dependencies.keys():
		var dep_m := str(dep_k)
		if absf(get_morph_value(dep_m)) > 0.001:
			var rule: Dictionary = _dependencies[dep_m]
			var req_m := str(rule["required_morph"])
			var req_min := float(rule["min_value"])
			if get_morph_value(req_m) < req_min:
				(
					diags
					. append(
						{
							"code": "unmet_morph_dependency",
							"severity": "ERROR",
							"target": dep_m,
							"message":
							(
								"Morph '%s' requires '%s' >= %.2f (got %.2f)."
								% [dep_m, req_m, req_min, get_morph_value(req_m)]
							),
						}
					)
				)


func _apply_single_to_meshes(morph_name: String, weight: float) -> void:
	for mi in _meshes:
		if mi == null or not is_instance_valid(mi):
			continue
		var bs_idx := mi.find_blend_shape_by_name(morph_name)
		if bs_idx != -1:
			mi.set_blend_shape_value(bs_idx, weight)
