@tool
class_name ElysiumSaveSerializer
extends RefCounted

const CONTAINER_FORMAT_VERSION := "1.0.0"
const INTEGRITY_ALGORITHM := "sha256-canonical-v1"
const JS_SAFE_INT_MAX := 9007199254740991

const COVERED_HEADER_FIELDS := [
	"container_kind",
	"created_at_utc",
	"custom_metadata",
	"display_name",
	"format_version",
	"game_version",
	"modified_at_utc",
	"module_digests",
	"module_versions",
	"payload",
	"preview_image_relpath",
	"profile_id",
	"schema_version",
	"slot_id",
	"slot_kind",
	"transaction_generation",
]

const ALLOWED_TYPE_TAGS := {
	"int64": true,
	"Vector2": true,
	"Vector3": true,
	"Quaternion": true,
	"Color": true,
	"Transform2D": true,
	"Transform3D": true,
}

var max_file_bytes := 33554432
var max_recursion_depth := 32
var max_array_length := 50000
var max_dict_keys := 10000


func encode_domain_value(val: Variant, depth: int = 0) -> Dictionary:
	if depth > max_recursion_depth:
		return {"ok": false, "error": "recursion_depth_exceeded"}
	var t := typeof(val)
	var result := {"ok": false, "error": "unsupported_godot_object_type"}
	if t == TYPE_NIL or t == TYPE_BOOL or t == TYPE_STRING:
		result = {"ok": true, "value": val}
	elif t == TYPE_INT:
		var iv := int(val)
		var encoded_i: Variant = (
			{"$type": "int64", "value": str(iv)}
			if (iv < -JS_SAFE_INT_MAX or iv > JS_SAFE_INT_MAX)
			else iv
		)
		result = {"ok": true, "value": encoded_i}
	elif t == TYPE_FLOAT:
		var fv := float(val)
		if is_nan(fv) or is_inf(fv):
			result = {"ok": false, "error": "non_finite_number"}
		else:
			result = {"ok": true, "value": 0.0 if fv == 0.0 else fv}
	elif (
		t
		in [
			TYPE_VECTOR2,
			TYPE_VECTOR3,
			TYPE_QUATERNION,
			TYPE_COLOR,
			TYPE_TRANSFORM2D,
			TYPE_TRANSFORM3D,
		]
	):
		result = _encode_godot_struct(val, t)
	elif t == TYPE_ARRAY:
		result = _encode_array(val as Array, depth)
	elif t == TYPE_DICTIONARY:
		result = _encode_dictionary(val as Dictionary, depth)
	return result


func decode_domain_value(raw: Variant, depth: int = 0) -> Dictionary:
	if depth > max_recursion_depth:
		return {"ok": false, "error": "recursion_depth_exceeded"}
	var t := typeof(raw)
	var result := {"ok": false, "error": "invalid_json_value"}
	if t == TYPE_NIL or t == TYPE_BOOL or t == TYPE_INT or t == TYPE_STRING:
		result = {"ok": true, "value": raw}
	elif t == TYPE_FLOAT:
		var fv := float(raw)
		result = (
			{"ok": false, "error": "non_finite_number"}
			if (is_nan(fv) or is_inf(fv))
			else {"ok": true, "value": fv}
		)
	elif t == TYPE_ARRAY:
		result = _decode_array(raw as Array, depth)
	elif t == TYPE_DICTIONARY:
		var d: Dictionary = raw
		if d.size() > max_dict_keys:
			result = {"ok": false, "error": "dict_keys_exceeded"}
		elif d.has("$type"):
			result = _decode_tagged_struct(d)
		else:
			result = _decode_plain_dict(d, depth)
	return result


func compute_container_sha256(container: Dictionary) -> String:
	var subset := {}
	for fname_v in COVERED_HEADER_FIELDS:
		var fname := str(fname_v)
		if not container.has(fname):
			return ""
		subset[fname] = container[fname]
	var canon := canonical_json_string(subset)
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(canon.to_utf8_buffer())
	return ctx.finish().hex_encode().to_lower()


func verify_container_integrity(container: Dictionary) -> Dictionary:
	var fmt_ver := str(container.get("format_version", ""))
	if not fmt_ver.begins_with("1."):
		return {"valid": false, "error": "incompatible_format_version"}
	var integ_v: Variant = container.get("integrity", null)
	if typeof(integ_v) != TYPE_DICTIONARY:
		return {"valid": false, "error": "missing_integrity_block"}
	var integ: Dictionary = integ_v
	if str(integ.get("algorithm", "")) != INTEGRITY_ALGORITHM:
		return {"valid": false, "error": "unsupported_integrity_algorithm"}
	var declared := str(integ.get("sha256", "")).to_lower()
	var computed := compute_container_sha256(container)
	if declared.length() != 64 or computed != declared:
		return {"valid": false, "error": "integrity_checksum_mismatch", "computed": computed}
	return {"valid": true, "sha256": computed}


func canonical_json_string(val: Variant) -> String:
	var t := typeof(val)
	var out := "null"
	if t == TYPE_BOOL:
		out = "true" if bool(val) else "false"
	elif t == TYPE_INT:
		out = str(int(val))
	elif t == TYPE_FLOAT:
		out = format_canonical_float(float(val))
	elif t == TYPE_STRING:
		out = JSON.stringify(str(val))
	elif t == TYPE_ARRAY:
		var arr: Array = val
		var parts := PackedStringArray()
		for item in arr:
			parts.append(canonical_json_string(item))
		out = "[" + ",".join(parts) + "]"
	elif t == TYPE_DICTIONARY:
		var d: Dictionary = val
		var keys: Array[String] = []
		for k in d.keys():
			keys.append(str(k))
		keys.sort()
		var kv_parts := PackedStringArray()
		for ks in keys:
			kv_parts.append(JSON.stringify(ks) + ":" + canonical_json_string(d[ks]))
		out = "{" + ",".join(kv_parts) + "}"
	return out


func serialize_pretty_json(doc: Dictionary) -> String:
	return _pretty_emit(doc, 0) + "\n"


func parse_strict_json(text: String) -> Dictionary:
	if text.is_empty():
		return {"ok": false, "error": "empty_file"}
	if text.to_utf8_buffer().size() > max_file_bytes:
		return {"ok": false, "error": "file_size_exceeded"}
	var parser := StrictJsonReader.new(text, max_recursion_depth, max_array_length, max_dict_keys)
	return parser.parse_root_object()


static func format_canonical_float(val: float) -> String:
	if val == 0.0:
		return "0.000000000000e+00"
	var sign_p := "-" if val < 0.0 else ""
	var av: float = -val if val < 0.0 else val
	var exp_i := int(floor(log(av) / log(10.0)))
	var scaled := av / pow(10.0, float(exp_i))
	if scaled >= 10.0:
		scaled /= 10.0
		exp_i += 1
	elif scaled < 1.0:
		scaled *= 10.0
		exp_i -= 1
	var mant := "%.12f" % scaled
	if mant.begins_with("10."):
		mant = "%.12f" % 1.0
		exp_i += 1
	var esign := "-" if exp_i < 0 else "+"
	return "%s%se%s%02d" % [sign_p, mant, esign, absi(exp_i)]


func _encode_array(arr: Array, depth: int) -> Dictionary:
	if arr.size() > max_array_length:
		return {"ok": false, "error": "array_length_exceeded"}
	var out_arr := []
	for item in arr:
		var sub := encode_domain_value(item, depth + 1)
		if not bool(sub["ok"]):
			return sub
		out_arr.append(sub["value"])
	return {"ok": true, "value": out_arr}


func _encode_dictionary(d: Dictionary, depth: int) -> Dictionary:
	if d.size() > max_dict_keys:
		return {"ok": false, "error": "dict_keys_exceeded"}
	if d.has("$type") and not ALLOWED_TYPE_TAGS.has(str(d["$type"])):
		return {"ok": false, "error": "unsupported_serialized_type"}
	var out_d := {}
	for k in d.keys():
		if typeof(k) != TYPE_STRING:
			return {"ok": false, "error": "invalid_dict_key"}
		var sub_d := encode_domain_value(d[k], depth + 1)
		if not bool(sub_d["ok"]):
			return sub_d
		out_d[str(k)] = sub_d["value"]
	return {"ok": true, "value": out_d}


func _decode_array(arr: Array, depth: int) -> Dictionary:
	if arr.size() > max_array_length:
		return {"ok": false, "error": "array_length_exceeded"}
	var out_arr := []
	for item in arr:
		var sub := decode_domain_value(item, depth + 1)
		if not bool(sub["ok"]):
			return sub
		out_arr.append(sub["value"])
	return {"ok": true, "value": out_arr}


func _decode_plain_dict(d: Dictionary, depth: int) -> Dictionary:
	var out_d := {}
	for k in d.keys():
		var sub_d := decode_domain_value(d[k], depth + 1)
		if not bool(sub_d["ok"]):
			return sub_d
		out_d[str(k)] = sub_d["value"]
	return {"ok": true, "value": out_d}


func _pretty_emit(val: Variant, indent: int) -> String:
	var t := typeof(val)
	var out := "null"
	if t == TYPE_BOOL:
		out = "true" if bool(val) else "false"
	elif t == TYPE_INT:
		out = str(int(val))
	elif t == TYPE_FLOAT:
		var fv := 0.0 if float(val) == 0.0 else float(val)
		var s := JSON.stringify(fv)
		if not s.contains(".") and not s.contains("e") and not s.contains("E"):
			s += ".0"
		out = s
	elif t == TYPE_STRING:
		out = JSON.stringify(str(val))
	elif t == TYPE_ARRAY or t == TYPE_DICTIONARY:
		out = _pretty_emit_collection(val, t, indent)
	return out


func _pretty_emit_collection(val: Variant, t: int, indent: int) -> String:
	var pad := "  ".repeat(indent)
	var cpad := "  ".repeat(indent + 1)
	if t == TYPE_ARRAY:
		var arr: Array = val
		if arr.is_empty():
			return "[]"
		var items := PackedStringArray()
		for item in arr:
			items.append(cpad + _pretty_emit(item, indent + 1))
		return "[\n" + ",\n".join(items) + "\n" + pad + "]"
	var d: Dictionary = val
	if d.is_empty():
		return "{}"
	var rows := PackedStringArray()
	for k in d.keys():
		rows.append(cpad + JSON.stringify(str(k)) + ": " + _pretty_emit(d[k], indent + 1))
	return "{\n" + ",\n".join(rows) + "\n" + pad + "}"


func _encode_godot_struct(val: Variant, t: int) -> Dictionary:
	var ok := true
	var payload := {}
	if t == TYPE_VECTOR2:
		var v2: Vector2 = val
		ok = v2.is_finite()
		payload = {"$type": "Vector2", "x": v2.x, "y": v2.y}
	elif t == TYPE_VECTOR3:
		var v3: Vector3 = val
		ok = v3.is_finite()
		payload = {"$type": "Vector3", "x": v3.x, "y": v3.y, "z": v3.z}
	elif t == TYPE_QUATERNION:
		var q: Quaternion = val
		ok = q.is_finite()
		payload = {"$type": "Quaternion", "x": q.x, "y": q.y, "z": q.z, "w": q.w}
	elif t == TYPE_COLOR:
		var c: Color = val
		ok = not (is_nan(c.r) or is_nan(c.g) or is_nan(c.b) or is_nan(c.a))
		payload = {"$type": "Color", "r": c.r, "g": c.g, "b": c.b, "a": c.a}
	elif t == TYPE_TRANSFORM2D:
		var x2: Transform2D = val
		ok = x2.is_finite()
		payload = {
			"$type": "Transform2D",
			"x": [x2.x.x, x2.x.y],
			"y": [x2.y.x, x2.y.y],
			"origin": [x2.origin.x, x2.origin.y],
		}
	else:
		var x3: Transform3D = val
		ok = x3.is_finite()
		payload = {
			"$type": "Transform3D",
			"basis":
			[
				[x3.basis.x.x, x3.basis.x.y, x3.basis.x.z],
				[x3.basis.y.x, x3.basis.y.y, x3.basis.y.z],
				[x3.basis.z.x, x3.basis.z.y, x3.basis.z.z],
			],
			"origin": [x3.origin.x, x3.origin.y, x3.origin.z],
		}
	if not ok:
		return {"ok": false, "error": "non_finite_number"}
	return {"ok": true, "value": payload}


func _decode_tagged_struct(d: Dictionary) -> Dictionary:
	var tag := str(d.get("$type", ""))
	if not ALLOWED_TYPE_TAGS.has(tag):
		return {"ok": false, "error": "unsupported_serialized_type"}
	if tag == "int64":
		var vs := str(d.get("value", ""))
		return (
			{"ok": true, "value": vs.to_int()}
			if vs.is_valid_int()
			else {"ok": false, "error": "corrupted_int64"}
		)
	var decoded: Variant = null
	if tag == "Vector2":
		decoded = Vector2(float(d["x"]), float(d["y"]))
	elif tag == "Vector3":
		decoded = Vector3(float(d["x"]), float(d["y"]), float(d["z"]))
	elif tag == "Quaternion":
		decoded = Quaternion(float(d["x"]), float(d["y"]), float(d["z"]), float(d["w"]))
	elif tag == "Color":
		decoded = Color(float(d["r"]), float(d["g"]), float(d["b"]), float(d.get("a", 1.0)))
	elif tag == "Transform2D":
		var tx: Array = d["x"]
		var ty: Array = d["y"]
		var to2: Array = d["origin"]
		decoded = Transform2D(
			Vector2(float(tx[0]), float(tx[1])),
			Vector2(float(ty[0]), float(ty[1])),
			Vector2(float(to2[0]), float(to2[1]))
		)
	else:
		var tb: Array = d["basis"]
		var r0: Array = tb[0]
		var r1: Array = tb[1]
		var r2: Array = tb[2]
		var to3: Array = d["origin"]
		var b := Basis(
			Vector3(float(r0[0]), float(r0[1]), float(r0[2])),
			Vector3(float(r1[0]), float(r1[1]), float(r1[2])),
			Vector3(float(r2[0]), float(r2[1]), float(r2[2]))
		)
		decoded = Transform3D(b, Vector3(float(to3[0]), float(to3[1]), float(to3[2])))
	return {"ok": true, "value": decoded}


class StrictJsonReader:
	extends RefCounted
	var _src: String
	var _len: int
	var _pos := 0
	var _max_depth: int
	var _max_arr: int
	var _max_keys: int
	var _err := ""

	func _init(src: String, max_d: int, max_a: int, max_k: int) -> void:
		_src = src
		_len = src.length()
		_max_depth = max_d
		_max_arr = max_a
		_max_keys = max_k

	func parse_root_object() -> Dictionary:
		_skip_ws()
		var val: Variant = _parse_value(0)
		if not _err.is_empty():
			return {"ok": false, "error": _err}
		_skip_ws()
		if _pos != _len:
			return {"ok": false, "error": "corrupted_json"}
		if typeof(val) != TYPE_DICTIONARY:
			return {"ok": false, "error": "invalid_container_root"}
		return {"ok": true, "value": val}

	func _skip_ws() -> void:
		while _pos < _len and _src.unicode_at(_pos) in [32, 9, 10, 13]:
			_pos += 1

	func _parse_value(depth: int) -> Variant:
		if depth > _max_depth:
			_err = "recursion_depth_exceeded"
			return null
		_skip_ws()
		if _pos >= _len:
			_err = "corrupted_json"
			return null
		var c := _src.unicode_at(_pos)
		var out: Variant = null
		if c == 123:
			out = _parse_object(depth)
		elif c == 91:
			out = _parse_array(depth)
		elif c == 34:
			out = _parse_string()
		elif c in [116, 102, 110]:
			out = _parse_literal()
		else:
			out = _parse_number()
		return out

	func _parse_object(depth: int) -> Variant:
		_pos += 1
		_skip_ws()
		var obj := {}
		if _pos < _len and _src.unicode_at(_pos) == 125:
			_pos += 1
			return obj
		var done := false
		while _pos < _len and not done:
			_skip_ws()
			if _pos >= _len or _src.unicode_at(_pos) != 34:
				_err = "corrupted_json"
				break
			var ks := str(_parse_string())
			if not _err.is_empty():
				break
			if obj.has(ks) or obj.size() >= _max_keys:
				_err = "duplicate_json_key" if obj.has(ks) else "dict_keys_exceeded"
				break
			_skip_ws()
			if _pos >= _len or _src.unicode_at(_pos) != 58:
				_err = "corrupted_json"
				break
			_pos += 1
			obj[ks] = _parse_value(depth + 1)
			if not _err.is_empty():
				break
			_skip_ws()
			var sep := _src.unicode_at(_pos) if _pos < _len else -1
			if sep == 125:
				_pos += 1
				done = true
			elif sep == 44:
				_pos += 1
			else:
				_err = "corrupted_json"
				break
		if not done and _err.is_empty():
			_err = "corrupted_json"
		return obj if _err.is_empty() else null

	func _parse_array(depth: int) -> Variant:
		_pos += 1
		_skip_ws()
		var arr := []
		if _pos < _len and _src.unicode_at(_pos) == 93:
			_pos += 1
			return arr
		var done := false
		while _pos < _len and not done:
			if arr.size() >= _max_arr:
				_err = "array_length_exceeded"
				break
			arr.append(_parse_value(depth + 1))
			if not _err.is_empty():
				break
			_skip_ws()
			var sep := _src.unicode_at(_pos) if _pos < _len else -1
			if sep == 93:
				_pos += 1
				done = true
			elif sep == 44:
				_pos += 1
			else:
				_err = "corrupted_json"
				break
		if not done and _err.is_empty():
			_err = "corrupted_json"
		return arr if _err.is_empty() else null

	func _parse_string() -> Variant:
		var start := _pos
		_pos += 1
		while _pos < _len:
			var c := _src.unicode_at(_pos)
			if c < 32:
				_err = "corrupted_json"
				return null
			if c == 92:
				_pos += 2
				continue
			if c == 34:
				_pos += 1
				var j := JSON.new()
				if j.parse("[" + _src.substr(start, _pos - start) + "]") != OK:
					_err = "corrupted_json"
					return null
				return (j.data as Array)[0]
			_pos += 1
		_err = "corrupted_json"
		return null

	func _parse_literal() -> Variant:
		var res: Variant = null
		if _src.substr(_pos, 4) == "true":
			_pos += 4
			res = true
		elif _src.substr(_pos, 5) == "false":
			_pos += 5
			res = false
		elif _src.substr(_pos, 4) == "null":
			_pos += 4
			res = null
		else:
			_err = "corrupted_json"
		return res

	func _parse_number() -> Variant:
		var start := _pos
		var is_flt := false
		if _pos < _len and _src.unicode_at(_pos) == 45:
			_pos += 1
		while _pos < _len:
			var c := _src.unicode_at(_pos)
			if c >= 48 and c <= 57:
				_pos += 1
			elif c in [46, 101, 69, 43, 45]:
				is_flt = is_flt or (c in [46, 101, 69])
				_pos += 1
			else:
				break
		var tok := _src.substr(start, _pos - start)
		var out: Variant = null
		if tok.is_empty() or tok == "-":
			_err = "corrupted_json"
		elif not is_flt and tok.is_valid_int():
			out = tok.to_int()
		elif tok.is_valid_float():
			var fv := tok.to_float()
			if is_nan(fv) or is_inf(fv):
				_err = "non_finite_number"
			else:
				out = fv
		else:
			_err = "corrupted_json"
		return out
