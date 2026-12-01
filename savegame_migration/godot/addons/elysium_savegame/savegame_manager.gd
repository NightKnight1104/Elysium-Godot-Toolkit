@tool
class_name ElysiumSavegameManager
extends Node

var storage := ElysiumTransactionalStorage.new()
var autosave := ElysiumAutosaveScheduler.new()
var diagnostics := ElysiumSavegameDiagnostics.new()
var schema_validators_by_version := {}


func configure(global_save_root: String) -> bool:
	return storage.configure_root(global_save_root)


func register_schema_validator(version: int, validator: ElysiumSaveSchemaValidator) -> void:
	schema_validators_by_version[version] = validator


func save_manual(
	profile_id: String,
	slot_id: String,
	payload: Dictionary,
	schema_version: int = 1,
	display_name: String = ""
) -> Dictionary:
	if schema_validators_by_version.has(schema_version):
		var v: ElysiumSaveSchemaValidator = schema_validators_by_version[schema_version]
		var check := v.validate_payload(payload)
		if not bool(check["valid"]):
			diagnostics.record_error()
			return {"ok": false, "error": "pre_save_schema_invalid", "findings": check["findings"]}
	var res := (
		storage
		. save_slot(
			{
				"profile_id": profile_id,
				"slot_id": slot_id,
				"slot_kind": "manual",
				"payload": payload,
				"schema_version": schema_version,
				"display_name": display_name,
			}
		)
	)
	if bool(res.get("ok", false)):
		diagnostics.record_save_metrics(
			int(res.get("cpu_serialize_usec", 0)), int(res.get("io_write_usec", 0))
		)
	else:
		diagnostics.record_error()
	return res


func save_quick(profile_id: String, payload: Dictionary, schema_version: int = 1) -> Dictionary:
	var res := (
		storage
		. save_slot(
			{
				"profile_id": profile_id,
				"slot_id": "quicksave",
				"slot_kind": "quicksave",
				"payload": payload,
				"schema_version": schema_version,
				"display_name": "Quicksave",
			}
		)
	)
	if bool(res.get("ok", false)):
		diagnostics.record_save_metrics(
			int(res.get("cpu_serialize_usec", 0)), int(res.get("io_write_usec", 0))
		)
	else:
		diagnostics.record_error()
	return res


func load_validated(profile_id: String, slot_id: String) -> Dictionary:
	var res := storage.load_slot(profile_id, slot_id, true)
	if not bool(res.get("ok", false)):
		diagnostics.record_error()
		return res
	diagnostics.record_load_metrics(
		int(res.get("cpu_deserialize_usec", 0)), int(res.get("io_read_usec", 0))
	)
	var doc: Dictionary = res["container"]
	var ver := int(doc.get("schema_version", 1))
	if schema_validators_by_version.has(ver):
		var validator: ElysiumSaveSchemaValidator = schema_validators_by_version[ver]
		var raw_res := storage.load_slot(profile_id, slot_id, false)
		var v_out := validator.validate_payload((raw_res["container"] as Dictionary)["payload"])
		if not bool(v_out["valid"]):
			diagnostics.record_error()
			return {"ok": false, "error": "schema_validation_failed", "findings": v_out["findings"]}
	return res


func recover_from_backup(
	profile_id: String, slot_id: String, allow_newer_overwrite: bool = false
) -> Dictionary:
	var res := storage.recover_slot(profile_id, slot_id, allow_newer_overwrite)
	if bool(res.get("ok", false)):
		diagnostics.record_recovery()
	else:
		diagnostics.record_error()
	return res


func step_autosaves(delta: float, state_provider: Callable = Callable()) -> int:
	return autosave.step(delta, storage, state_provider)


func _exit_tree() -> void:
	autosave.flush_and_shutdown(storage)
