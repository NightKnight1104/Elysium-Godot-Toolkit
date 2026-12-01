@tool
class_name ElysiumSaveSchemaValidator
extends RefCounted

var schema_version := 1
var root_spec := {}
var preserve_unknown_fields := true

var _active_resources := {}
var _aliases := {}
var _removed_policies := {}


func register_resource(res_id: String, target: String, category: String = "generic") -> bool:
	if res_id.is_empty() or _active_resources.has(res_id):
		return false
	_active_resources[res_id] = {"target": target, "category": category}
	return true


func register_alias(legacy_id: String, target_id: String) -> bool:
	if legacy_id.is_empty() or target_id.is_empty() or legacy_id == target_id:
		return false
	var cur := target_id
	var hops := 0
	while _aliases.has(cur):
		if cur == legacy_id or hops > 32:
			return false
		cur = str(_aliases[cur])
		hops += 1
	_aliases[legacy_id] = target_id
	return true


func register_removed_policy(
	removed_id: String, strategy: String, placeholder_id: String = ""
) -> bool:
	if removed_id.is_empty():
		return false
	if strategy not in ["replace_with_placeholder", "drop_entry", "preserve_inert"]:
		return false
	if strategy == "replace_with_placeholder" and placeholder_id.is_empty():
		return false
	_removed_policies[removed_id] = {
		"strategy": strategy,
		"placeholder_id": placeholder_id,
	}
	return true


func resolve_resource_id(raw_id: String) -> Dictionary:
	var cur := raw_id
	var hops := 0
	while _aliases.has(cur) and hops < 32:
		cur = str(_aliases[cur])
		hops += 1
	if _active_resources.has(cur):
		return {
			"status": "aliased" if hops > 0 else "active",
			"resolved_id": cur,
			"target": str((_active_resources[cur] as Dictionary)["target"]),
		}
	if _removed_policies.has(cur):
		var pol: Dictionary = _removed_policies[cur]
		return {
			"status": "removed_handled",
			"strategy": str(pol["strategy"]),
			"resolved_id": str(pol["placeholder_id"]),
		}
	return {"status": "unresolved", "resolved_id": ""}


func validate_payload(payload: Dictionary, apply_defaults: bool = false) -> Dictionary:
	var working := payload.duplicate(true)
	var findings: Array[Dictionary] = []
	var seen_obj_ids := {}
	_validate_obj(working, root_spec, "$", apply_defaults, findings, seen_obj_ids)
	var err_cnt := 0
	for f in findings:
		if str(f["severity"]) == "error":
			err_cnt += 1
	return {
		"valid": err_cnt == 0,
		"payload": working,
		"findings": findings,
	}


func _validate_obj(
	obj: Dictionary,
	spec: Dictionary,
	path: String,
	apply_defaults: bool,
	findings: Array[Dictionary],
	seen_obj_ids: Dictionary
) -> void:
	var fields: Dictionary = spec.get("fields", {})
	for fname_v in fields.keys():
		var fname := str(fname_v)
		var fspec: Dictionary = fields[fname]
		var fpath := path + "." + fname
		if not obj.has(fname):
			if apply_defaults and fspec.has("default"):
				obj[fname] = fspec["default"]
			elif bool(fspec.get("required", false)):
				findings.append(
					_finding("error", fpath, "missing_required_field", "Missing " + fname)
				)
			continue
		_validate_field_val(obj[fname], fspec, fpath, apply_defaults, findings, seen_obj_ids)

	for uk_v in obj.keys():
		var uk := str(uk_v)
		if uk != "$type" and not fields.has(uk):
			if preserve_unknown_fields:
				findings.append(
					_finding("info", path + "." + uk, "unknown_field_preserved", "Preserved " + uk)
				)
			else:
				findings.append(
					_finding("error", path + "." + uk, "unknown_field_rejected", "Rejected " + uk)
				)


func _validate_field_val(
	val: Variant,
	fspec: Dictionary,
	fpath: String,
	apply_defaults: bool,
	findings: Array[Dictionary],
	seen_obj_ids: Dictionary
) -> void:
	if val == null:
		if not bool(fspec.get("nullable", false)):
			findings.append(
				_finding("error", fpath, "null_not_allowed", "Null prohibited at " + fpath)
			)
		return
	var exp := str(fspec.get("type", "any"))
	if not _type_ok(val, exp):
		findings.append(_finding("error", fpath, "invalid_type", "Expected " + exp))
		return
	if fspec.has("enum") and not (fspec["enum"] as Array).has(val):
		findings.append(_finding("error", fpath, "invalid_enum_value", "Invalid enum value"))
	if exp in ["int", "float"]:
		var num := (
			float((val as Dictionary)["value"]) if typeof(val) == TYPE_DICTIONARY else float(val)
		)
		if fspec.has("min") and num < float(fspec["min"]):
			findings.append(_finding("error", fpath, "value_below_minimum", "Below min"))
		if fspec.has("max") and num > float(fspec["max"]):
			findings.append(_finding("error", fpath, "value_above_maximum", "Above max"))
	if exp == "string" and bool(fspec.get("is_object_id", false)):
		var oid := str(val)
		if seen_obj_ids.has(oid):
			findings.append(
				_finding("error", fpath, "duplicate_object_identity", "Duplicate ID " + oid)
			)
		seen_obj_ids[oid] = true
	if exp == "array" and typeof(val) == TYPE_ARRAY:
		var arr: Array = val
		if fspec.has("max_items") and arr.size() > int(fspec["max_items"]):
			findings.append(_finding("error", fpath, "array_too_long", "Array exceeds max_items"))
		if fspec.has("items") and typeof(fspec["items"]) == TYPE_DICTIONARY:
			for i in range(arr.size()):
				_validate_field_val(
					arr[i],
					fspec["items"],
					"%s[%d]" % [fpath, i],
					apply_defaults,
					findings,
					seen_obj_ids
				)
	if exp == "object" and typeof(val) == TYPE_DICTIONARY:
		_validate_obj(val as Dictionary, fspec, fpath, apply_defaults, findings, seen_obj_ids)


func _type_ok(val: Variant, exp: String) -> bool:
	if exp == "any":
		return true
	var t := typeof(val)
	var ok := false
	if exp == "bool":
		ok = (t == TYPE_BOOL)
	elif exp == "int":
		ok = (
			t == TYPE_INT
			or (t == TYPE_DICTIONARY and str((val as Dictionary).get("$type", "")) == "int64")
		)
	elif exp == "float":
		ok = (t == TYPE_FLOAT or t == TYPE_INT)
	elif exp == "string":
		ok = (t == TYPE_STRING)
	elif exp == "array":
		ok = (t == TYPE_ARRAY)
	elif exp == "object":
		ok = (t == TYPE_DICTIONARY and not (val as Dictionary).has("$type"))
	else:
		ok = (t == TYPE_DICTIONARY and str((val as Dictionary).get("$type", "")) == exp)
	return ok


func _finding(sev: String, path: String, code: String, msg: String) -> Dictionary:
	return {"severity": sev, "path": path, "code": code, "message": msg}
