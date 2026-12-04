@tool
class_name ElysiumFailureAndRegression
extends RefCounted

const REPRO_BUNDLE_SCHEMA := "1.0.0"
const SENSITIVE_KEY_SUBSTRINGS := [
	"token",
	"secret",
	"password",
	"passwd",
	"apikey",
	"api_key",
	"auth",
	"credential",
]


class FailureReproductionRecorder:
	extends RefCounted
	var isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator = null
	var max_bundles := 25
	var max_bundle_bytes := 2 * 1024 * 1024
	var capture_screenshots := false
	var _recorded_paths: Array[String] = []

	func _init(p_isolator: ElysiumProfileAndSaveTesting.TestProfileIsolator = null) -> void:
		isolator = p_isolator

	func get_recorded_bundle_paths() -> Array[String]:
		return _recorded_paths.duplicate()

	func record_failure_bundle(
		ctx: ElysiumScenarioAndContext.GameplayTestContext,
		scenario_doc: Dictionary,
		failed_step_id: String,
		status: String,
		message: String,
		attempt_number: int = 1,
		viewport_for_capture: Viewport = null
	) -> Dictionary:
		if isolator == null or not isolator.is_owned_and_ready():
			return {"ok": false, "error": "isolated_profile_required"}
		if _recorded_paths.size() >= max_bundles:
			return {"ok": false, "error": "max_repro_bundles_reached"}

		var bundles_dir := isolator.root_dir.path_join("repro_bundles")
		if ElysiumProfileAndSaveTesting.is_path_symlink(bundles_dir):
			return {"ok": false, "error": "symlink_prohibited"}
		if not DirAccess.dir_exists_absolute(bundles_dir):
			DirAccess.make_dir_recursive_absolute(bundles_dir)

		var safe_sid := _sanitize_filename(str(scenario_doc.get("scenario_id", "unknown")))
		var base_name := "%s_attempt%d" % [safe_sid, maxi(attempt_number, 1)]
		var screenshot_rel := ""
		if (
			capture_screenshots
			and viewport_for_capture != null
			and DisplayServer.get_name() != "headless"
		):
			screenshot_rel = _try_save_viewport_png(bundles_dir, base_name, viewport_for_capture)

		var bundle := _build_sanitized_bundle(
			ctx, scenario_doc, failed_step_id, status, message, attempt_number, screenshot_rel
		)
		var serialized := JSON.stringify(bundle, "  ", true)
		if serialized.to_utf8_buffer().size() > max_bundle_bytes:
			bundle["state_snapshot"] = {"truncated": true}
			bundle["input_trace"] = []
			bundle["event_trace"] = []
			serialized = JSON.stringify(bundle, "  ", true)

		var out_path := bundles_dir.path_join(base_name + ".repro.json")
		var wf := FileAccess.open(out_path, FileAccess.WRITE)
		if wf == null:
			return {"ok": false, "error": "bundle_write_failed"}
		wf.store_string(serialized)
		wf.close()
		_recorded_paths.append(out_path)
		return {"ok": true, "bundle_path": out_path, "screenshot_relpath": screenshot_rel}

	static func load_repro_bundle(global_bundle_path: String) -> Dictionary:
		if (
			not FileAccess.file_exists(global_bundle_path)
			or ElysiumProfileAndSaveTesting.is_path_symlink(global_bundle_path)
		):
			return {"ok": false, "error": "bundle_not_found_or_symlink"}
		var raw := FileAccess.get_file_as_string(global_bundle_path)
		if raw.to_utf8_buffer().size() > 4 * 1024 * 1024:
			return {"ok": false, "error": "bundle_oversized"}
		var j := JSON.new()
		if j.parse(raw) != OK or typeof(j.data) != TYPE_DICTIONARY:
			return {"ok": false, "error": "corrupted_repro_bundle"}
		var doc := j.data as Dictionary
		if str(doc.get("schema_version", "")) != REPRO_BUNDLE_SCHEMA:
			return {"ok": false, "error": "unsupported_repro_schema"}
		return {"ok": true, "bundle": doc}

	static func sanitize_variant(val: Variant, home_prefix: String = "") -> Variant:
		if typeof(val) == TYPE_DICTIONARY:
			var out := {}
			var d := val as Dictionary
			for k in d.keys():
				var ks := str(k)
				if _is_sensitive_key(ks):
					out[ks] = "<REDACTED>"
				else:
					out[ks] = sanitize_variant(d[k], home_prefix)
			return out
		if typeof(val) == TYPE_ARRAY:
			var arr := []
			for item in val as Array:
				arr.append(sanitize_variant(item, home_prefix))
			return arr
		if typeof(val) == TYPE_STRING:
			var s := val as String
			if not home_prefix.is_empty() and s.contains(home_prefix):
				s = s.replace(home_prefix, "<USER_HOME>")
			return s
		return val

	static func _is_sensitive_key(key_name: String) -> bool:
		var lower := key_name.to_lower()
		for pat in SENSITIVE_KEY_SUBSTRINGS:
			if lower.contains(pat):
				return true
		return false

	static func _sanitize_filename(raw: String) -> String:
		var clean := ""
		for i in range(mini(raw.length(), 48)):
			var ch := raw.substr(i, 1)
			if (
				(ch >= "a" and ch <= "z")
				or (ch >= "A" and ch <= "Z")
				or (ch >= "0" and ch <= "9")
				or ch in ["_", "-"]
			):
				clean += ch
			else:
				clean += "_"
		return clean if not clean.is_empty() else "scenario"

	func _build_sanitized_bundle(
		ctx: ElysiumScenarioAndContext.GameplayTestContext,
		scenario_doc: Dictionary,
		failed_step_id: String,
		status: String,
		message: String,
		attempt_number: int,
		screenshot_rel: String
	) -> Dictionary:
		var home_dir := OS.get_environment("HOME")
		var in_tail := ctx.input_trace.slice(maxi(ctx.input_trace.size() - 128, 0))
		var ev_tail := ctx.event_trace.slice(maxi(ctx.event_trace.size() - 128, 0))
		var log_tail := ctx.engine_logs.slice(maxi(ctx.engine_logs.size() - 64, 0))
		return {
			"schema_version": REPRO_BUNDLE_SCHEMA,
			"scenario_id": str(scenario_doc.get("scenario_id", ctx.scenario_id)),
			"failed_step_id": failed_step_id,
			"status": status,
			"message": sanitize_variant(message, home_dir),
			"attempt_number": attempt_number,
			"seed": ctx.seed_value,
			"engine_info":
			{
				"godot_version": str(Engine.get_version_info().get("string", "unknown")),
				"os_name": OS.get_name(),
				"display_driver": DisplayServer.get_name(),
				"rendering_method": RenderingServer.get_current_rendering_method(),
			},
			"scenario_snapshot": sanitize_variant(scenario_doc, home_dir),
			"state_snapshot": sanitize_variant(ctx.get_current_state(), home_dir),
			"input_trace": sanitize_variant(in_tail, home_dir),
			"event_trace": sanitize_variant(ev_tail, home_dir),
			"engine_logs": sanitize_variant(log_tail, home_dir),
			"screenshot_relpath": screenshot_rel,
		}

	func _try_save_viewport_png(bundles_dir: String, base_name: String, vp: Viewport) -> String:
		if not is_instance_valid(vp) or vp.get_texture() == null:
			return ""
		var img := vp.get_texture().get_image()
		if img == null or img.is_empty():
			return ""
		var rel := base_name + ".png"
		var err := img.save_png(bundles_dir.path_join(rel))
		return rel if err == OK else ""


class RegressionTestRegistry:
	extends RefCounted
	var _entries := {}

	func register_regression(
		bug_id: String,
		scenario_id: String,
		component: String,
		priority: String = "P1",
		title: String = "",
		mutator_id: String = ""
	) -> bool:
		if bug_id.is_empty() or scenario_id.is_empty():
			return false
		_entries[bug_id] = {
			"bug_id": bug_id,
			"scenario_id": scenario_id,
			"component": component,
			"priority": priority,
			"title": title if not title.is_empty() else bug_id,
			"mutator_id": mutator_id,
		}
		return true

	func list_regressions(
		component_filter: String = "", priority_filter: String = ""
	) -> Array[Dictionary]:
		var ids: Array[String] = []
		for k in _entries.keys():
			ids.append(str(k))
		ids.sort()
		var out: Array[Dictionary] = []
		for bid in ids:
			var rec: Dictionary = _entries[bid]
			if not component_filter.is_empty() and str(rec["component"]) != component_filter:
				continue
			if not priority_filter.is_empty() and str(rec["priority"]) != priority_filter:
				continue
			out.append(rec.duplicate(true))
		return out

	func compare_buggy_vs_fixed(
		buggy_suite_summary: Dictionary, fixed_suite_summary: Dictionary
	) -> Dictionary:
		var buggy_by_sid := _index_results_by_scenario(buggy_suite_summary)
		var fixed_by_sid := _index_results_by_scenario(fixed_suite_summary)
		var verified: Array[Dictionary] = []
		var all_verified := true

		for rec in list_regressions():
			var sid := str(rec["scenario_id"])
			var b_st := str((buggy_by_sid.get(sid, {}) as Dictionary).get("status", "MISSING"))
			var f_st := str((fixed_by_sid.get(sid, {}) as Dictionary).get("status", "MISSING"))
			var caught_bug := b_st in ["FAIL", "ERROR", "TIMEOUT"]
			var clean_when_fixed := f_st == "PASS"
			var ok := caught_bug and clean_when_fixed
			if not ok:
				all_verified = false
			(
				verified
				. append(
					{
						"bug_id": rec["bug_id"],
						"scenario_id": sid,
						"buggy_status": b_st,
						"fixed_status": f_st,
						"verified": ok,
					}
				)
			)
		return {
			"all_regressions_verified": all_verified and not verified.is_empty(),
			"total_registered": verified.size(),
			"entries": verified,
		}

	static func _index_results_by_scenario(suite_summary: Dictionary) -> Dictionary:
		var out := {}
		for r_v in suite_summary.get("results", []):
			if typeof(r_v) == TYPE_DICTIONARY:
				var r := r_v as Dictionary
				out[str(r.get("scenario_id", ""))] = r
		return out
