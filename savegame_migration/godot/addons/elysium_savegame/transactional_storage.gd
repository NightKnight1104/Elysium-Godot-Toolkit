@tool
class_name ElysiumTransactionalStorage
extends RefCounted

const WINDOWS_RESERVED := [
	"CON",
	"PRN",
	"AUX",
	"NUL",
	"COM1",
	"COM2",
	"COM3",
	"COM4",
	"COM5",
	"COM6",
	"COM7",
	"COM8",
	"COM9",
	"LPT1",
	"LPT2",
	"LPT3",
	"LPT4",
	"LPT5",
	"LPT6",
	"LPT7",
	"LPT8",
	"LPT9",
]

var save_root_global := ""
var max_backups_per_slot := 5
var backup_on_overwrite := true
var serializer := ElysiumSaveSerializer.new()

var _active_slot_locks := {}
var _nonce_seq := 0


func configure_root(global_dir: String) -> bool:
	if global_dir.is_empty():
		return false
	save_root_global = global_dir
	DirAccess.make_dir_recursive_absolute(save_root_global.path_join("profiles"))
	return true


static func is_valid_id(raw_id: String) -> bool:
	if raw_id.is_empty() or raw_id.length() > 64:
		return false
	if WINDOWS_RESERVED.has(raw_id.to_upper()):
		return false
	var ok := true
	for i in range(raw_id.length()):
		var c := raw_id.unicode_at(i)
		var is_alnum := (c >= 48 and c <= 57) or (c >= 65 and c <= 90) or (c >= 97 and c <= 122)
		var is_sep := (c == 45 or c == 95) and i > 0
		if not (is_alnum or is_sep):
			ok = false
			break
	return ok


func create_profile(profile_id: String, display_name: String = "") -> bool:
	if not is_valid_id(profile_id) or save_root_global.is_empty():
		return false
	var pdir := _profile_dir(profile_id)
	for sub in ["slots", "backups", "quarantine", "archive"]:
		DirAccess.make_dir_recursive_absolute(pdir.path_join(sub))
	var meta_p := pdir.path_join("profile_meta.json")
	var now_s := Time.get_datetime_string_from_system(true, false) + "Z"
	var meta := {
		"profile_id": profile_id,
		"display_name": display_name if not display_name.is_empty() else profile_id,
		"created_at_utc": now_s,
		"modified_at_utc": now_s,
		"metadata": {},
	}
	return _atomic_write_text(meta_p, serializer.serialize_pretty_json(meta))


func list_profiles() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	var base := save_root_global.path_join("profiles")
	var da := DirAccess.open(base)
	if da == null:
		return out
	var dirs := da.get_directories()
	dirs.sort()
	for dname in dirs:
		var mp := base.path_join(dname).path_join("profile_meta.json")
		if FileAccess.file_exists(mp):
			var parsed := serializer.parse_strict_json(FileAccess.get_file_as_string(mp))
			if bool(parsed["ok"]):
				out.append(parsed["value"] as Dictionary)
		else:
			out.append({"profile_id": dname, "display_name": dname})
	return out


func save_slot(params: Dictionary) -> Dictionary:
	var profile_id := str(params.get("profile_id", "default"))
	var slot_id := str(params.get("slot_id", ""))
	if not is_valid_id(profile_id) or not is_valid_id(slot_id):
		return {"ok": false, "error": "invalid_identifier"}
	var lock_key := profile_id + "::" + slot_id
	if _active_slot_locks.has(lock_key):
		return {"ok": false, "error": "concurrent_save_in_progress"}

	_active_slot_locks[lock_key] = true
	var res := _execute_transactional_save(profile_id, slot_id, params)
	_active_slot_locks.erase(lock_key)
	return res


func load_slot(profile_id: String, slot_id: String, decode_types: bool = true) -> Dictionary:
	if not is_valid_id(profile_id) or not is_valid_id(slot_id):
		return {"ok": false, "error": "invalid_identifier"}
	var sp := slot_path(profile_id, slot_id)
	if not FileAccess.file_exists(sp):
		return {"ok": false, "error": "slot_not_found"}

	var t_io0 := Time.get_ticks_usec()
	var raw_txt := FileAccess.get_file_as_string(sp)
	var io_read_usec := Time.get_ticks_usec() - t_io0

	var t_cpu0 := Time.get_ticks_usec()
	var parsed := serializer.parse_strict_json(raw_txt)
	if not bool(parsed["ok"]):
		return {"ok": false, "error": str(parsed["error"])}
	var container: Dictionary = parsed["value"]
	var ver := serializer.verify_container_integrity(container)
	if not bool(ver["valid"]):
		return {"ok": false, "error": str(ver["error"])}

	var out_doc := container.duplicate(true)
	if decode_types:
		var dec := serializer.decode_domain_value(out_doc["payload"])
		if not bool(dec["ok"]):
			return {"ok": false, "error": str(dec["error"])}
		out_doc["payload"] = dec["value"]
	var cpu_deser_usec := Time.get_ticks_usec() - t_cpu0
	return {
		"ok": true,
		"container": out_doc,
		"io_read_usec": io_read_usec,
		"cpu_deserialize_usec": cpu_deser_usec,
		"file_bytes": raw_txt.to_utf8_buffer().size(),
	}


func list_slots(profile_id: String) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	if not is_valid_id(profile_id):
		return out
	var sdir := _profile_dir(profile_id).path_join("slots")
	var da := DirAccess.open(sdir)
	if da == null:
		return out
	var files := da.get_files()
	files.sort()
	for fname in files:
		if not fname.ends_with(".esav.json") or fname.contains(".mod."):
			continue
		var fp := sdir.path_join(fname)
		var parsed := serializer.parse_strict_json(FileAccess.get_file_as_string(fp))
		if bool(parsed["ok"]):
			var doc: Dictionary = parsed["value"]
			var ver := serializer.verify_container_integrity(doc)
			(
				out
				. append(
					{
						"slot_id": str(doc.get("slot_id", fname.get_basename())),
						"display_name": str(doc.get("display_name", "")),
						"slot_kind": str(doc.get("slot_kind", "manual")),
						"schema_version": int(doc.get("schema_version", 1)),
						"transaction_generation": int(doc.get("transaction_generation", 0)),
						"modified_at_utc": str(doc.get("modified_at_utc", "")),
						"corrupted": not bool(ver["valid"]),
					}
				)
			)
		else:
			(
				out
				. append(
					{
						"slot_id": fname.split(".")[0],
						"display_name": fname.split(".")[0],
						"corrupted": true,
					}
				)
			)
	return out


func list_backups(profile_id: String, slot_id: String) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	var bdir := _backup_dir(profile_id, slot_id)
	var da := DirAccess.open(bdir)
	if da == null:
		return out
	var files := da.get_files()
	files.sort()
	files.reverse()
	for fname in files:
		if not fname.ends_with(".esav.json"):
			continue
		var bp := bdir.path_join(fname)
		var parsed := serializer.parse_strict_json(FileAccess.get_file_as_string(bp))
		var is_val := false
		var gen := -1
		if bool(parsed["ok"]):
			var doc: Dictionary = parsed["value"]
			is_val = bool(serializer.verify_container_integrity(doc)["valid"])
			gen = int(doc.get("transaction_generation", 0))
		out.append({"backup_file": fname, "valid": is_val, "transaction_generation": gen})
	return out


func recover_slot(
	profile_id: String, slot_id: String, allow_overwrite_newer_valid: bool = false
) -> Dictionary:
	var backups := list_backups(profile_id, slot_id)
	var chosen := {}
	for b in backups:
		if bool(b["valid"]):
			chosen = b
			break
	if chosen.is_empty():
		return {"ok": false, "error": "no_valid_backup_available"}

	var bpath := _backup_dir(profile_id, slot_id).path_join(str(chosen["backup_file"]))
	var bak_txt := FileAccess.get_file_as_string(bpath)
	var bak_gen := int(chosen["transaction_generation"])
	var sp := slot_path(profile_id, slot_id)

	if FileAccess.file_exists(sp):
		var cur_res := load_slot(profile_id, slot_id, false)
		if bool(cur_res["ok"]):
			var live_gen := int((cur_res["container"] as Dictionary)["transaction_generation"])
			if live_gen > bak_gen and not allow_overwrite_newer_valid:
				return {"ok": false, "error": "newer_valid_save_protected"}
		else:
			_quarantine_file(profile_id, slot_id, sp)

	if not _atomic_write_text(sp, bak_txt):
		return {"ok": false, "error": "recovery_write_failed"}
	return {
		"ok": true,
		"restored_backup": str(chosen["backup_file"]),
		"restored_generation": bak_gen,
	}


func delete_slot(profile_id: String, slot_id: String, confirm_delete: bool = false) -> bool:
	if not confirm_delete:
		return false
	var sp := slot_path(profile_id, slot_id)
	if not FileAccess.file_exists(sp):
		return false
	return DirAccess.remove_absolute(sp) == OK


func cleanup_interrupted_transactions(profile_id: String) -> int:
	if not is_valid_id(profile_id):
		return 0
	var sdir := _profile_dir(profile_id).path_join("slots")
	var da := DirAccess.open(sdir)
	if da == null:
		return 0
	var removed := 0
	for fname in da.get_files():
		if fname.contains(".tmp."):
			DirAccess.remove_absolute(sdir.path_join(fname))
			removed += 1
	return removed


func slot_path(profile_id: String, slot_id: String) -> String:
	return _profile_dir(profile_id).path_join("slots").path_join(slot_id + ".esav.json")


func _execute_transactional_save(
	profile_id: String, slot_id: String, params: Dictionary
) -> Dictionary:
	var t_cpu0 := Time.get_ticks_usec()
	create_profile(profile_id)
	var sp := slot_path(profile_id, slot_id)
	var prev_gen := 0
	var created_s := Time.get_datetime_string_from_system(true, false) + "Z"
	var now_s := created_s

	if FileAccess.file_exists(sp):
		var prev_res := load_slot(profile_id, slot_id, false)
		if bool(prev_res["ok"]):
			var pdoc: Dictionary = prev_res["container"]
			prev_gen = int(pdoc.get("transaction_generation", 0))
			created_s = str(pdoc.get("created_at_utc", created_s))
			if backup_on_overwrite and max_backups_per_slot > 0:
				_write_backup_copy(profile_id, slot_id, prev_gen, FileAccess.get_file_as_string(sp))
		else:
			_quarantine_file(profile_id, slot_id, sp)

	var enc := serializer.encode_domain_value(params.get("payload", {}))
	if not bool(enc["ok"]):
		return {"ok": false, "error": str(enc["error"])}
	var enc_meta := serializer.encode_domain_value(params.get("custom_metadata", {}))
	if not bool(enc_meta["ok"]):
		return {"ok": false, "error": str(enc_meta["error"])}

	var next_gen := prev_gen + 1
	var disp := str(params.get("display_name", slot_id))
	var doc := {
		"format_version": ElysiumSaveSerializer.CONTAINER_FORMAT_VERSION,
		"container_kind": "monolithic",
		"schema_version": maxi(int(params.get("schema_version", 1)), 1),
		"game_version": str(params.get("game_version", "0.1.0")),
		"profile_id": profile_id,
		"slot_id": slot_id,
		"slot_kind": str(params.get("slot_kind", "manual")),
		"display_name": disp if not disp.is_empty() else slot_id,
		"created_at_utc": created_s,
		"modified_at_utc": now_s,
		"transaction_generation": next_gen,
		"module_versions": params.get("module_versions", {}),
		"custom_metadata": enc_meta["value"],
		"preview_image_relpath": null,
		"module_digests": {},
		"payload": enc["value"],
	}
	var sha := serializer.compute_container_sha256(doc)
	doc["integrity"] = {
		"algorithm": ElysiumSaveSerializer.INTEGRITY_ALGORITHM,
		"covered_fields": ElysiumSaveSerializer.COVERED_HEADER_FIELDS,
		"sha256": sha,
		"anti_tamper_disclaimer": "Detects accidental corruption only; NOT anti-cheat.",
	}
	var json_txt := serializer.serialize_pretty_json(doc)
	var cpu_ser_usec := Time.get_ticks_usec() - t_cpu0

	var t_io0 := Time.get_ticks_usec()
	if not _atomic_write_and_verify(sp, json_txt):
		return {"ok": false, "error": "transactional_write_failed"}
	var io_write_usec := Time.get_ticks_usec() - t_io0

	return {
		"ok": true,
		"slot_id": slot_id,
		"transaction_generation": next_gen,
		"sha256": sha,
		"size_bytes": json_txt.to_utf8_buffer().size(),
		"cpu_serialize_usec": cpu_ser_usec,
		"io_write_usec": io_write_usec,
	}


func _atomic_write_and_verify(target_path: String, text: String) -> bool:
	_nonce_seq += 1
	var tmp_p := "%s.tmp.%d_%d" % [target_path, Time.get_ticks_usec(), _nonce_seq]
	var f := FileAccess.open(tmp_p, FileAccess.WRITE)
	if f == null:
		return false
	f.store_string(text)
	f.flush()
	f.close()

	var check := serializer.parse_strict_json(FileAccess.get_file_as_string(tmp_p))
	if (
		not bool(check["ok"])
		or not bool(serializer.verify_container_integrity(check["value"] as Dictionary)["valid"])
	):
		DirAccess.remove_absolute(tmp_p)
		return false

	if DirAccess.rename_absolute(tmp_p, target_path) != OK:
		DirAccess.remove_absolute(tmp_p)
		return false
	return true


func _atomic_write_text(target_path: String, text: String) -> bool:
	_nonce_seq += 1
	var tmp_p := "%s.tmp.%d_%d" % [target_path, Time.get_ticks_usec(), _nonce_seq]
	var f := FileAccess.open(tmp_p, FileAccess.WRITE)
	if f == null:
		return false
	f.store_string(text)
	f.flush()
	f.close()
	if DirAccess.rename_absolute(tmp_p, target_path) != OK:
		DirAccess.remove_absolute(tmp_p)
		return false
	return true


func _write_backup_copy(profile_id: String, slot_id: String, gen: int, raw_txt: String) -> void:
	var bdir := _backup_dir(profile_id, slot_id)
	DirAccess.make_dir_recursive_absolute(bdir)
	_nonce_seq += 1
	var bname := (
		"bak_g%06d_pre_overwrite_%d_%d.esav.json" % [gen, Time.get_ticks_usec(), _nonce_seq]
	)
	_atomic_write_text(bdir.path_join(bname), raw_txt)
	var da := DirAccess.open(bdir)
	if da == null:
		return
	var files := da.get_files()
	files.sort()
	while files.size() > max_backups_per_slot:
		DirAccess.remove_absolute(bdir.path_join(files[0]))
		files.remove_at(0)


func _quarantine_file(profile_id: String, slot_id: String, src_path: String) -> void:
	var qdir := _profile_dir(profile_id).path_join("quarantine")
	DirAccess.make_dir_recursive_absolute(qdir)
	var qpath := qdir.path_join("corrupted_%s_%d.esav.json" % [slot_id, Time.get_ticks_usec()])
	DirAccess.copy_absolute(src_path, qpath)


func _profile_dir(profile_id: String) -> String:
	return save_root_global.path_join("profiles").path_join(profile_id)


func _backup_dir(profile_id: String, slot_id: String) -> String:
	return _profile_dir(profile_id).path_join("backups").path_join(slot_id)
