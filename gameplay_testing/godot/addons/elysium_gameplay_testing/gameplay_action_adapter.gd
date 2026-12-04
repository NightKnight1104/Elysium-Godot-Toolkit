@tool
class_name ElysiumGameplayActionAdapter
extends RefCounted

const SUPPORTED_DOMAINS := [
	"movement",
	"combat",
	"inventory",
	"equipment",
	"storage",
	"collectibles",
	"progression",
	"quests",
	"npcs",
	"companions_mounts",
	"persistence",
	"ui_menus",
	"world_transitions",
]

var _handlers := {}
var _action_log: Array[Dictionary] = []


func register_action(
	action_id: String,
	domain: String,
	handler: Callable,
	scenario_registry: ElysiumScenarioAndContext = null
) -> bool:
	if action_id.is_empty() or not handler.is_valid():
		return false
	if not SUPPORTED_DOMAINS.has(domain):
		return false
	_handlers[action_id] = {
		"action_id": action_id,
		"domain": domain,
		"handler": handler,
	}
	if scenario_registry != null:
		scenario_registry.allow_action_id(action_id)
	return true


func has_action(action_id: String) -> bool:
	return _handlers.has(action_id)


func list_registered_actions() -> Array[String]:
	var ids: Array[String] = []
	for k in _handlers.keys():
		ids.append(str(k))
	ids.sort()
	return ids


func get_action_domain(action_id: String) -> String:
	if not _handlers.has(action_id):
		return ""
	return str((_handlers[action_id] as Dictionary)["domain"])


func execute_action(action_id: String, params: Dictionary = {}, ctx: Variant = null) -> Dictionary:
	if not _handlers.has(action_id):
		return {
			"ok": false,
			"status": "ERROR",
			"delivery_mode": ElysiumInputSimulationController.DELIVERY_ADAPTER_CALL,
			"message": "Unregistered gameplay action '%s'." % action_id,
		}
	var entry: Dictionary = _handlers[action_id]
	var cb: Callable = entry["handler"]
	var res_v: Variant = cb.call(params, ctx)
	var ok := true
	var msg := "Executed action '%s'" % action_id
	var data := {}
	if typeof(res_v) == TYPE_BOOL:
		ok = bool(res_v)
		if not ok:
			msg = "Action '%s' returned false." % action_id
	elif typeof(res_v) == TYPE_DICTIONARY:
		var d := res_v as Dictionary
		ok = bool(d.get("ok", true))
		msg = str(d.get("message", msg))
		data = d.duplicate(true)

	var log_entry := {
		"timestamp_usec": Time.get_ticks_usec(),
		"action_id": action_id,
		"domain": str(entry["domain"]),
		"delivery_mode": ElysiumInputSimulationController.DELIVERY_ADAPTER_CALL,
		"ok": ok,
		"params": params.duplicate(true),
	}
	if _action_log.size() >= 1024:
		_action_log.pop_front()
	_action_log.append(log_entry)
	return {
		"ok": ok,
		"status": "PASS" if ok else "FAIL",
		"domain": str(entry["domain"]),
		"delivery_mode": ElysiumInputSimulationController.DELIVERY_ADAPTER_CALL,
		"message": msg,
		"data": data,
	}


func get_action_log() -> Array[Dictionary]:
	return _action_log.duplicate(true)


func clear_log() -> void:
	_action_log.clear()
