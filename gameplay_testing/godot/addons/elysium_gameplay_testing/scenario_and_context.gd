@tool
class_name ElysiumScenarioAndContext
extends RefCounted

const ALLOWED_STEP_TYPES := [
	"load_scene",
	"wait_ready",
	"spawn_entity",
	"move_actor",
	"simulate_input",
	"execute_action",
	"assert_state",
	"expect_event",
	"save_game",
	"load_game",
	"compare_state",
	"switch_scene",
	"capture_screenshot",
	"capture_diagnostics",
]

const FORBIDDEN_PARAM_KEYS := [
	"script",
	"gdscript",
	"eval",
	"expression",
	"method_name",
	"call_method",
	"autoload",
	"shell",
]


class GameplayTestContext:
	extends RefCounted
	var scenario_id := ""
	var seed_value := 42
	var variables := {}
	var saved_snapshots := {}
	var input_trace: Array[Dictionary] = []
	var event_trace: Array[Dictionary] = []
	var engine_logs: Array[String] = []
	var active_scene: Node = null
	var state_provider: Callable = Callable()
	var assertions := ElysiumStateAssertionEngine.new()

	func get_current_state() -> Dictionary:
		if state_provider.is_valid():
			var out: Variant = state_provider.call()
			if typeof(out) == TYPE_DICTIONARY:
				return out as Dictionary
		return variables.duplicate(true)

	func record_event(event_name: String, payload: Dictionary = {}) -> void:
		if event_trace.size() >= 1024:
			event_trace.pop_front()
		(
			event_trace
			. append(
				{
					"timestamp_usec": Time.get_ticks_usec(),
					"event_name": event_name,
					"payload": payload.duplicate(true),
				}
			)
		)


class ScenarioBuilder:
	extends RefCounted
	var _doc := {
		"scenario_id": "",
		"schema_version": "1.0.0",
		"name": "",
		"tags": [],
		"seed": 42,
		"timeout_sec": 15.0,
		"expected_failure": false,
		"skip_reason": "",
		"requires_process_restart": false,
		"steps": [],
	}

	func _init(scenario_id: String, display_name: String = "") -> void:
		_doc["scenario_id"] = scenario_id
		_doc["name"] = display_name if not display_name.is_empty() else scenario_id

	func with_tags(tags: Array[String]) -> ScenarioBuilder:
		_doc["tags"] = tags.duplicate()
		return self

	func with_seed(seed_val: int) -> ScenarioBuilder:
		_doc["seed"] = maxi(seed_val, 0)
		return self

	func with_timeout(timeout_sec: float) -> ScenarioBuilder:
		_doc["timeout_sec"] = maxf(timeout_sec, 0.1)
		return self

	func expect_failure(flag: bool = true) -> ScenarioBuilder:
		_doc["expected_failure"] = flag
		return self

	func skip_with_reason(reason: String) -> ScenarioBuilder:
		_doc["skip_reason"] = reason
		return self

	func add_step(
		step_id: String, step_type: String, params: Dictionary = {}, depends_on: String = ""
	) -> ScenarioBuilder:
		var entry := {
			"step_id": step_id,
			"type": step_type,
			"params": params.duplicate(true),
		}
		if not depends_on.is_empty():
			entry["depends_on"] = depends_on
		(_doc["steps"] as Array).append(entry)
		return self

	func include_subflow(prefix: String, sub_steps: Array[Dictionary]) -> ScenarioBuilder:
		for st in sub_steps:
			var sid := prefix + "_" + str(st.get("step_id", "sub"))
			add_step(sid, str(st.get("type", "")), st.get("params", {}) as Dictionary)
		return self

	func build() -> Dictionary:
		return _doc.duplicate(true)


var _scenarios := {}
var _allowed_actions := {}


func allow_action_id(action_id: String) -> void:
	if not action_id.is_empty():
		_allowed_actions[action_id] = true


func register_scenario(
	scenario_doc: Dictionary, enforce_action_allowlist: bool = false
) -> Dictionary:
	var val := validate_scenario(scenario_doc, enforce_action_allowlist)
	if not bool(val["ok"]):
		return val
	var sid := str(scenario_doc["scenario_id"])
	_scenarios[sid] = scenario_doc.duplicate(true)
	return {"ok": true, "scenario_id": sid}


func load_scenario_json_file(
	global_json_path: String, enforce_action_allowlist: bool = true
) -> Dictionary:
	if not FileAccess.file_exists(global_json_path):
		return {"ok": false, "error": "file_not_found"}
	var raw := FileAccess.get_file_as_string(global_json_path)
	if raw.to_utf8_buffer().size() > 4194304:
		return {"ok": false, "error": "json_size_exceeded"}
	var j := JSON.new()
	if j.parse(raw) != OK or typeof(j.data) != TYPE_DICTIONARY:
		return {"ok": false, "error": "corrupted_json"}
	return register_scenario(j.data as Dictionary, enforce_action_allowlist)


func validate_scenario(doc: Dictionary, enforce_action_allowlist: bool = false) -> Dictionary:
	var sid := str(doc.get("scenario_id", ""))
	if sid.is_empty() or sid.contains("..") or sid.contains("/"):
		return {"ok": false, "error": "invalid_scenario_id"}
	var steps_v: Variant = doc.get("steps", null)
	if typeof(steps_v) != TYPE_ARRAY or (steps_v as Array).is_empty():
		return {"ok": false, "error": "missing_steps"}

	var seen := {}
	for item_v in steps_v as Array:
		if typeof(item_v) != TYPE_DICTIONARY:
			return {"ok": false, "error": "invalid_step"}
		var st: Dictionary = item_v
		var check := _validate_single_step(st, seen, enforce_action_allowlist)
		if not bool(check["ok"]):
			return check
		seen[str(st["step_id"])] = true
	return {"ok": true}


func get_scenario(scenario_id: String) -> Dictionary:
	if not _scenarios.has(scenario_id):
		return {}
	return (_scenarios[scenario_id] as Dictionary).duplicate(true)


func select_scenarios(tag_filter: String = "", id_substring: String = "") -> Array[Dictionary]:
	var ids: Array[String] = []
	for k in _scenarios.keys():
		ids.append(str(k))
	ids.sort()
	var out: Array[Dictionary] = []
	for sid in ids:
		var doc: Dictionary = _scenarios[sid]
		if not id_substring.is_empty() and not sid.contains(id_substring):
			continue
		if not tag_filter.is_empty() and not (doc.get("tags", []) as Array).has(tag_filter):
			continue
		out.append(doc.duplicate(true))
	return out


func clear() -> void:
	_scenarios.clear()


func _validate_single_step(
	st: Dictionary, seen_ids: Dictionary, enforce_allowlist: bool
) -> Dictionary:
	var step_id := str(st.get("step_id", ""))
	var stype := str(st.get("type", ""))
	var err := ""
	if step_id.is_empty() or seen_ids.has(step_id):
		err = "invalid_or_duplicate_step_id"
	elif not ALLOWED_STEP_TYPES.has(stype):
		err = "prohibited_step_type:" + stype
	elif st.has("depends_on") and not seen_ids.has(str(st["depends_on"])):
		err = "invalid_step_dependency:" + step_id
	else:
		err = _validate_step_params(stype, st.get("params", {}) as Dictionary, enforce_allowlist)

	if not err.is_empty():
		return {"ok": false, "error": err}
	return {"ok": true}


func _validate_step_params(stype: String, params: Dictionary, enforce_allowlist: bool) -> String:
	for fk in FORBIDDEN_PARAM_KEYS:
		if params.has(fk):
			return "arbitrary_execution_key_prohibited:" + fk
	if stype in ["load_scene", "switch_scene"]:
		var sp := str(params.get("scene_path", ""))
		if not sp.begins_with("res://") or not sp.ends_with(".tscn") or sp.contains(".."):
			return "unsafe_scene_path:" + sp
	if stype == "execute_action" and enforce_allowlist:
		var act := str(params.get("action_id", ""))
		if not _allowed_actions.has(act):
			return "unregistered_gameplay_action:" + act
	return ""
