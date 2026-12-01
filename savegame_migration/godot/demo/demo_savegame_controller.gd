class_name ElysiumDemoSavegameController
extends Node

var manager: ElysiumSavegameManager = null
var migrator := ElysiumSaveMigrator.new()
var validators := {}


func _ready() -> void:
	ensure_initialized()


func ensure_initialized() -> void:
	if manager != null:
		return
	manager = ElysiumSavegameManager.new()
	manager.name = "SavegameManager"
	add_child(manager)
	setup_reference_schemas_and_migrations()


func setup_reference_schemas_and_migrations() -> void:
	var v1 := ElysiumSaveSchemaValidator.new()
	v1.schema_version = 1
	v1.root_spec = {
		"fields":
		{
			"player_name": {"type": "string", "required": true},
			"level": {"type": "int", "required": true, "min": 1, "max": 999},
			"gold": {"type": "int", "required": true, "min": 0},
			"pos_x": {"type": "float", "required": true},
			"pos_y": {"type": "float", "required": true},
			"pos_z": {"type": "float", "required": true},
			"equipped_weapon_id": {"type": "string", "required": true},
		}
	}

	var v2 := ElysiumSaveSchemaValidator.new()
	v2.schema_version = 2
	v2.root_spec = {
		"fields":
		{
			"player_name": {"type": "string", "required": true},
			"level": {"type": "int", "required": true, "min": 1, "max": 999},
			"xp_total": {"type": "int", "required": true, "min": 0},
			"gold": {"type": "int", "required": true, "min": 0},
			"world_position": {"type": "Vector3", "required": true},
			"inventory": {"type": "array", "required": true},
		}
	}

	var v3 := ElysiumSaveSchemaValidator.new()
	v3.schema_version = 3
	v3.register_resource("item_iron_shortsword", "res://items/iron_shortsword.tres", "weapon")
	v3.register_resource("item_healing_tonic", "res://items/healing_tonic.tres", "consumable")
	v3.register_alias("wpn_rusty_sword", "item_iron_shortsword")
	v3.register_removed_policy(
		"potion_obsolete_alpha", "replace_with_placeholder", "item_healing_tonic"
	)
	v3.root_spec = {
		"fields":
		{
			"character": {"type": "object", "required": true},
			"inventory": {"type": "object", "required": true},
			"world_state": {"type": "object", "required": true},
		}
	}

	validators = {1: v1, 2: v2, 3: v3}
	for ver_k in validators.keys():
		manager.register_schema_validator(int(ver_k), validators[ver_k])

	migrator.register_step(1, 2, "mig_1_to_2_inventory_vec3", _mig_v1_to_v2, false)
	migrator.register_step(2, 3, "mig_2_to_3_modular_identities", _mig_v2_to_v3, false)
	migrator.register_step(3, 2, "downgrade_3_to_2_explicit", _downgrade_v3_to_v2, true)


func run_synthetic_workflow(temp_dir_global: String) -> Dictionary:
	ensure_initialized()
	manager.configure(temp_dir_global)
	var sample_v1_path := ProjectSettings.globalize_path(
		"res://demo/sample_saves/v1_legacy_flat.esav.json"
	)
	var parsed_v1 := manager.storage.serializer.parse_strict_json(
		FileAccess.get_file_as_string(sample_v1_path)
	)
	var mig_out := migrator.migrate_container(
		parsed_v1["value"] as Dictionary, 3, validators, false
	)
	if not bool(mig_out["ok"]):
		return mig_out

	var migrated_doc: Dictionary = mig_out["container"]
	var dec := manager.storage.serializer.decode_domain_value(migrated_doc["payload"])
	var save_res := manager.save_manual(
		"hero_profile", "slot_01", dec["value"] as Dictionary, 3, "Migrated Campaign"
	)
	return {
		"ok": bool(save_res["ok"]),
		"steps_applied": mig_out["steps_applied"],
		"saved_generation": save_res.get("transaction_generation", 0),
	}


func _mig_v1_to_v2(p: Dictionary) -> Dictionary:
	var out := {}
	var known := [
		"player_name",
		"level",
		"gold",
		"pos_x",
		"pos_y",
		"pos_z",
		"equipped_weapon_id",
	]
	for k in p.keys():
		if not known.has(str(k)):
			out[k] = p[k]
	var lvl := int(p["level"])
	out["player_name"] = str(p["player_name"])
	out["level"] = lvl
	out["xp_total"] = (lvl - 1) * 1000
	out["gold"] = int(p["gold"])
	out["world_position"] = Vector3(float(p["pos_x"]), float(p["pos_y"]), float(p["pos_z"]))
	out["inventory"] = [
		{
			"object_id": "inv_primary_001",
			"resource_id": str(p["equipped_weapon_id"]),
			"quantity": 1,
		}
	]
	return out


func _mig_v2_to_v3(p: Dictionary) -> Dictionary:
	var v3_val: ElysiumSaveSchemaValidator = validators[3]
	var known := [
		"player_name",
		"level",
		"xp_total",
		"gold",
		"world_position",
		"inventory",
	]
	var out := {}
	for k in p.keys():
		if not known.has(str(k)):
			out[k] = p[k]
	var items: Array = []
	for entry_v in p.get("inventory", []):
		var entry: Dictionary = entry_v
		var res_info := v3_val.resolve_resource_id(str(entry["resource_id"]))
		var new_rid := str(res_info.get("resolved_id", ""))
		if new_rid.is_empty():
			new_rid = str(entry["resource_id"])
		(
			items
			. append(
				{
					"object_id": str(entry["object_id"]),
					"resource_id": new_rid,
					"quantity": int(entry["quantity"]),
				}
			)
		)
	var lvl := int(p["level"])
	var max_hp := 100 + (lvl - 1) * 10
	out["character"] = {
		"player_name": p["player_name"],
		"level": lvl,
		"xp_total": p["xp_total"],
		"hp": max_hp,
		"max_hp": max_hp,
	}
	out["inventory"] = {"gold": p["gold"], "items": items}
	out["world_state"] = {"world_position": p["world_position"], "chunk_states": {}}
	return out


func _downgrade_v3_to_v2(p: Dictionary) -> Dictionary:
	var char_b: Dictionary = p["character"]
	var inv_b: Dictionary = p["inventory"]
	var ws_b: Dictionary = p["world_state"]
	return {
		"player_name": char_b["player_name"],
		"level": char_b["level"],
		"xp_total": char_b["xp_total"],
		"gold": inv_b["gold"],
		"world_position": ws_b["world_position"],
		"inventory": (inv_b["items"] as Array).duplicate(true),
	}
