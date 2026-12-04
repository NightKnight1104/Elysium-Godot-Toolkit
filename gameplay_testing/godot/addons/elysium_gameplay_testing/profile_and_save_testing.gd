@tool
class_name ElysiumProfileAndSaveTesting
extends RefCounted

const SENTINEL_FILENAME := ".elysium_test_profile_owner.json"
const SENTINEL_OWNER := "elysium_gameplay_testing"
const CURRENT_SAVE_SCHEMA := "2.0"


static func is_path_symlink(global_path: String) -> bool:
	var clean := global_path.strip_edges().replace("\\", "/")
	while clean.ends_with("/") and clean.length() > 1:
		clean = clean.substr(0, clean.length() - 1)
	var parent_dir := clean.get_base_dir()
	var leaf := clean.get_file()
	if parent_dir.is_empty() or leaf.is_empty():
		return false
	var pda := DirAccess.open(parent_dir)
	return pda != null and pda.is_link(leaf)


class TestProfileIsolator:
	extends RefCounted
	var root_dir := ""
	var _verified_owned := false

	func initialize_isolated_profile(
		global_dir_path: String, profile_label: String = "default"
	) -> Dictionary:
		_verified_owned = false
		var norm := global_dir_path.strip_edges().replace("\\", "/")
		var sentinel_path := norm.path_join(SENTINEL_FILENAME)
		var prep_err := _prepare_profile_root_error(norm, sentinel_path)
		if not prep_err.is_empty():
			return {"ok": false, "error": prep_err}

		if not FileAccess.file_exists(sentinel_path):
			var wf := FileAccess.open(sentinel_path, FileAccess.WRITE)
			if wf == null:
				return {"ok": false, "error": "sentinel_write_failed"}
			var sentinel_doc := {
				"owner": SENTINEL_OWNER,
				"schema_version": "1.0.0",
				"profile_label": profile_label,
				"pid": OS.get_process_id(),
			}
			wf.store_string(JSON.stringify(sentinel_doc, "  "))
			wf.close()

		root_dir = norm
		_verified_owned = true
		return {"ok": true, "root_dir": root_dir, "sentinel": sentinel_path}

	func is_owned_and_ready() -> bool:
		if not _verified_owned or root_dir.is_empty():
			return false
		return _validate_sentinel_file(root_dir.path_join(SENTINEL_FILENAME))

	func resolve_profile_slot_path(
		profile_id: String, slot_id: String, extension: String = ".sav.json"
	) -> Dictionary:
		if not is_owned_and_ready():
			return {"ok": false, "error": "unowned_profile_write_refused"}
		if not _is_safe_token(profile_id) or not _is_safe_token(slot_id):
			return {"ok": false, "error": "unsafe_profile_or_slot_id"}
		var prof_dir := root_dir.path_join("profiles").path_join(profile_id)
		if ElysiumProfileAndSaveTesting.is_path_symlink(prof_dir):
			return {"ok": false, "error": "symlink_prohibited"}
		if not DirAccess.dir_exists_absolute(prof_dir):
			var err := DirAccess.make_dir_recursive_absolute(prof_dir)
			if err != OK:
				return {"ok": false, "error": "profile_mkdir_failed"}
		var target := prof_dir.path_join("slot_" + slot_id + extension)
		if FileAccess.file_exists(target) and ElysiumProfileAndSaveTesting.is_path_symlink(target):
			return {"ok": false, "error": "symlink_file_prohibited"}
		return {"ok": true, "path": target, "profile_dir": prof_dir}

	func cleanup_isolated_profile() -> Dictionary:
		if not is_owned_and_ready():
			return {"ok": false, "error": "unowned_profile_cleanup_refused"}
		var removed := _remove_owned_tree_recursive(root_dir)
		_verified_owned = false
		return {"ok": true, "removed_entries": removed}

	static func _validate_sentinel_file(sentinel_path: String) -> bool:
		if (
			ElysiumProfileAndSaveTesting.is_path_symlink(sentinel_path)
			or not FileAccess.file_exists(sentinel_path)
		):
			return false
		var raw := FileAccess.get_file_as_string(sentinel_path)
		var j := JSON.new()
		if j.parse(raw) != OK or typeof(j.data) != TYPE_DICTIONARY:
			return false
		return str((j.data as Dictionary).get("owner", "")) == SENTINEL_OWNER

	static func _is_directory_completely_empty(dir_path: String) -> bool:
		var da := DirAccess.open(dir_path)
		if da == null:
			return false
		da.include_hidden = true
		da.list_dir_begin()
		var entry := da.get_next()
		while not entry.is_empty():
			if entry != "." and entry != "..":
				da.list_dir_end()
				return false
			entry = da.get_next()
		da.list_dir_end()
		return true

	static func _is_safe_token(tok: String) -> bool:
		if tok.is_empty() or tok.length() > 64:
			return false
		if tok.contains("/") or tok.contains("\\") or tok.contains(".."):
			return false
		var upper := tok.split(".")[0].to_upper()
		if upper in ["CON", "PRN", "AUX", "NUL"]:
			return false
		for idx in range(1, 10):
			if upper == "COM%d" % idx or upper == "LPT%d" % idx:
				return false
		return true

	func _prepare_profile_root_error(norm: String, sentinel_path: String) -> String:
		if norm.is_empty() or norm.contains(".."):
			return "unsafe_profile_root_path"
		if ElysiumProfileAndSaveTesting.is_path_symlink(norm):
			return "symlink_profile_root_prohibited"
		if DirAccess.dir_exists_absolute(norm):
			if FileAccess.file_exists(sentinel_path):
				return "" if _validate_sentinel_file(sentinel_path) else "invalid_profile_sentinel"
			if not _is_directory_completely_empty(norm):
				return "unowned_non_empty_directory_refused"
			return ""
		var mk_err := DirAccess.make_dir_recursive_absolute(norm)
		return "" if mk_err == OK else "mkdir_failed:" + str(mk_err)

	func _remove_owned_tree_recursive(dir_path: String) -> int:
		if ElysiumProfileAndSaveTesting.is_path_symlink(dir_path):
			return 0
		var da := DirAccess.open(dir_path)
		if da == null:
			return 0
		var count := 0
		da.include_hidden = true
		da.list_dir_begin()
		var item := da.get_next()
		while not item.is_empty():
			if item not in [".", ".."]:
				var full := dir_path.path_join(item)
				if da.current_is_dir() and not da.is_link(item):
					count += _remove_owned_tree_recursive(full)
				else:
					DirAccess.remove_absolute(full)
					count += 1
			item = da.get_next()
		da.list_dir_end()
		DirAccess.remove_absolute(dir_path)
		return count + 1


class SavegameTestAdapter:
	extends RefCounted
	var isolator: TestProfileIsolator = null
	var external_save_driver: Variant = null

	func _init(p_isolator: TestProfileIsolator) -> void:
		isolator = p_isolator

	func save_state(profile_id: String, slot_id: String, state_dict: Dictionary) -> Dictionary:
		if isolator == null or not isolator.is_owned_and_ready():
			return {"ok": false, "error": "isolated_profile_required"}
		var primary_res := isolator.resolve_profile_slot_path(profile_id, slot_id, ".sav.json")
		if not bool(primary_res["ok"]):
			return primary_res
		var bak_res := isolator.resolve_profile_slot_path(profile_id, slot_id, ".sav.bak.json")
		var save_path := str(primary_res["path"])
		var bak_path := str(bak_res["path"])

		if FileAccess.file_exists(save_path):
			var prev_bytes := FileAccess.get_file_as_bytes(save_path)
			var bf := FileAccess.open(bak_path, FileAccess.WRITE)
			if bf != null:
				bf.store_buffer(prev_bytes)
				bf.close()

		var norm_state := JSON.parse_string(JSON.stringify(state_dict, "", true)) as Dictionary
		var canonical_payload := JSON.stringify(norm_state, "", true)
		var digest := _sha256_hex(canonical_payload)
		var envelope := {
			"schema_version": CURRENT_SAVE_SCHEMA,
			"profile_id": profile_id,
			"slot_id": slot_id,
			"saved_by_pid": OS.get_process_id(),
			"payload_sha256": digest,
			"state": norm_state,
		}
		var wf := FileAccess.open(save_path, FileAccess.WRITE)
		if wf == null:
			return {"ok": false, "error": "save_write_failed"}
		wf.store_string(JSON.stringify(envelope, "  ", true))
		wf.close()
		return {
			"ok": true,
			"path": save_path,
			"backup_path": bak_path,
			"payload_sha256": digest,
			"saved_by_pid": OS.get_process_id(),
		}

	func load_state(
		profile_id: String, slot_id: String, allow_backup_fallback: bool = false
	) -> Dictionary:
		if isolator == null or not isolator.is_owned_and_ready():
			return {"ok": false, "error": "isolated_profile_required"}
		var primary_res := isolator.resolve_profile_slot_path(profile_id, slot_id, ".sav.json")
		if not bool(primary_res["ok"]):
			return primary_res
		var primary_load := _read_and_verify_envelope(str(primary_res["path"]), profile_id)
		if bool(primary_load["ok"]):
			return primary_load
		if allow_backup_fallback:
			var bak_res := isolator.resolve_profile_slot_path(profile_id, slot_id, ".sav.bak.json")
			if bool(bak_res["ok"]) and FileAccess.file_exists(str(bak_res["path"])):
				var bak_load := _read_and_verify_envelope(str(bak_res["path"]), profile_id)
				if bool(bak_load["ok"]):
					bak_load["restored_from_backup"] = true
					return bak_load
		return primary_load

	static func compare_persisted_states(
		before_state: Dictionary, after_state: Dictionary, pos_tolerance: float = 0.05
	) -> Dictionary:
		var diffs: Array[String] = []
		var check_keys := [
			"zone_id",
			"inventory",
			"equipped_weapon",
			"storage_chest",
			"quests",
			"persistent_world_ids",
			"attributes",
		]
		for k in check_keys:
			if not ElysiumStateAssertionEngine.variants_equal(
				before_state.get(k), after_state.get(k)
			):
				diffs.append(
					(
						"Mismatch on '%s': before=%s vs after=%s"
						% [k, str(before_state.get(k)), str(after_state.get(k))]
					)
				)
		if before_state.has("player_pos") and after_state.has("player_pos"):
			var pa: Array = before_state["player_pos"]
			var pb: Array = after_state["player_pos"]
			if pa.size() == 3 and pb.size() == 3:
				var va := Vector3(float(pa[0]), float(pa[1]), float(pa[2]))
				var vb := Vector3(float(pb[0]), float(pb[1]), float(pb[2]))
				if va.distance_to(vb) > pos_tolerance:
					diffs.append("Position drift %.4f > %.4f" % [va.distance_to(vb), pos_tolerance])
		return {
			"passed": diffs.is_empty(),
			"differences": diffs,
		}

	static func _sha256_hex(text: String) -> String:
		var hc := HashingContext.new()
		hc.start(HashingContext.HASH_SHA256)
		hc.update(text.to_utf8_buffer())
		return hc.finish().hex_encode()

	func _read_and_verify_envelope(file_path: String, expected_profile_id: String) -> Dictionary:
		if not FileAccess.file_exists(file_path):
			return {"ok": false, "error": "save_not_found"}
		var raw := FileAccess.get_file_as_string(file_path)
		var j := JSON.new()
		if (
			raw.to_utf8_buffer().size() > 4194304
			or j.parse(raw) != OK
			or typeof(j.data) != TYPE_DICTIONARY
		):
			var code := (
				"save_oversized" if raw.to_utf8_buffer().size() > 4194304 else "corrupted_save_json"
			)
			return {"ok": false, "error": code}
		var env := j.data as Dictionary
		var schema := str(env.get("schema_version", ""))
		if schema == "1.0":
			return _migrate_legacy_v1_envelope(env, expected_profile_id)
		var v_err := _verify_v2_envelope_error(env, schema, expected_profile_id)
		if not v_err.is_empty():
			return {"ok": false, "error": v_err}
		var st := env["state"] as Dictionary
		return {
			"ok": true,
			"schema_version": schema,
			"migrated_from": "",
			"saved_by_pid": int(env.get("saved_by_pid", 0)),
			"loaded_by_pid": OS.get_process_id(),
			"restored_from_backup": false,
			"state": st.duplicate(true),
		}

	func _verify_v2_envelope_error(
		env: Dictionary, schema: String, expected_profile_id: String
	) -> String:
		if schema != CURRENT_SAVE_SCHEMA:
			return "unsupported_save_schema:" + schema
		if str(env.get("profile_id", "")) != expected_profile_id:
			return "profile_id_mismatch"
		var st_v: Variant = env.get("state", null)
		if typeof(st_v) != TYPE_DICTIONARY:
			return "missing_state_dict"
		var actual_sha := _sha256_hex(JSON.stringify(st_v as Dictionary, "", true))
		if actual_sha != str(env.get("payload_sha256", "")):
			return "corrupted_save_checksum_mismatch"
		return ""

	func _migrate_legacy_v1_envelope(env: Dictionary, expected_profile_id: String) -> Dictionary:
		if str(env.get("profile_id", expected_profile_id)) != expected_profile_id:
			return {"ok": false, "error": "profile_id_mismatch"}
		var legacy: Dictionary = env.get("legacy_state", {})
		var items_csv := str(legacy.get("items_csv", ""))
		var inv: Array[String] = []
		if not items_csv.is_empty():
			for part in items_csv.split(","):
				var trimmed := part.strip_edges()
				if not trimmed.is_empty():
					inv.append(trimmed)
		var migrated_state := {
			"zone_id": str(legacy.get("zone", "zone_a")),
			"player_pos": legacy.get("pos", [0.0, 0.0, 0.0]),
			"attributes":
			{
				"hp": float(legacy.get("hp", 100.0)),
				"max_hp": 100.0,
				"gold": int(legacy.get("gold", 0)),
			},
			"inventory": inv,
			"equipped_weapon": str(legacy.get("weapon", "")),
			"storage_chest": [],
			"quests": {},
			"persistent_world_ids": [],
		}
		return {
			"ok": true,
			"schema_version": CURRENT_SAVE_SCHEMA,
			"migrated_from": "1.0",
			"saved_by_pid": int(env.get("saved_by_pid", 0)),
			"loaded_by_pid": OS.get_process_id(),
			"restored_from_backup": false,
			"state": migrated_state,
		}
