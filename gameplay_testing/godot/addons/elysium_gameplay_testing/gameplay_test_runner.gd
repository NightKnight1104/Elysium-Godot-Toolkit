@tool
class_name ElysiumGameplayTestRunner
extends RefCounted

const STATUS_PASS := "PASS"
const STATUS_FAIL := "FAIL"
const STATUS_ERROR := "ERROR"
const STATUS_TIMEOUT := "TIMEOUT"
const STATUS_SKIP := "SKIP"
const STATUS_XFAIL := "XFAIL"
const STATUS_XPASS := "XPASS"

var setup_callback: Callable = Callable()
var teardown_callback: Callable = Callable()
var step_executor: Callable = Callable()
var on_failure_recorder: Callable = Callable()
var max_retries := 0

var _abort_requested := false


func request_abort() -> void:
	_abort_requested = true


func reset_abort() -> void:
	_abort_requested = false


func run_suite(
	registry: ElysiumScenarioAndContext, tag_filter: String = "", id_filter: String = ""
) -> Dictionary:
	var suite_t0 := Time.get_ticks_usec()
	var scenarios := registry.select_scenarios(tag_filter, id_filter)
	var results: Array[Dictionary] = []

	for doc in scenarios:
		if _abort_requested:
			(
				results
				. append(
					{
						"scenario_id": str(doc["scenario_id"]),
						"name": str(doc.get("name", doc["scenario_id"])),
						"status": STATUS_ERROR,
						"duration_ms": 0.0,
						"failed_step_id": "runner_aborted",
						"message": "Suite execution aborted before scenario started.",
						"attempt_history": [STATUS_ERROR],
						"initial_failure": "runner_aborted",
					}
				)
			)
			continue
		results.append(run_scenario_with_retries(doc))

	return summarize_suite_results(
		results, float(Time.get_ticks_usec() - suite_t0) / 1000.0, _abort_requested
	)


func run_scenario_with_retries(scenario_doc: Dictionary) -> Dictionary:
	var skip_reason := str(scenario_doc.get("skip_reason", "")).strip_edges()
	if not skip_reason.is_empty():
		return {
			"scenario_id": str(scenario_doc["scenario_id"]),
			"name": str(scenario_doc.get("name", scenario_doc["scenario_id"])),
			"status": STATUS_SKIP,
			"skip_reason": skip_reason,
			"duration_ms": 0.0,
			"failed_step_id": "",
			"message": "Skipped: " + skip_reason,
			"attempt_history": [STATUS_SKIP],
			"initial_failure": "",
		}

	var attempts_allowed := maxi(max_retries, 0) + 1
	var attempt_statuses: Array[String] = []
	var initial_failure_msg := ""
	var final_rec := {}

	for attempt_idx in range(attempts_allowed):
		final_rec = _execute_single_attempt(scenario_doc, attempt_idx + 1)
		var st := str(final_rec["status"])
		attempt_statuses.append(st)
		if st not in [STATUS_PASS, STATUS_XFAIL] and initial_failure_msg.is_empty():
			initial_failure_msg = str(final_rec["message"])
		if st in [STATUS_PASS, STATUS_XFAIL, STATUS_XPASS] or _abort_requested:
			break

	final_rec["attempt_history"] = attempt_statuses
	final_rec["attempt_count"] = attempt_statuses.size()
	final_rec["initial_failure"] = initial_failure_msg
	final_rec["flaky_candidate"] = (
		attempt_statuses.size() > 1
		and not initial_failure_msg.is_empty()
		and str(final_rec["status"]) == STATUS_PASS
	)
	return final_rec


static func summarize_suite_results(
	results: Array[Dictionary], duration_ms: float, aborted: bool = false
) -> Dictionary:
	var counts := {
		STATUS_PASS: 0,
		STATUS_FAIL: 0,
		STATUS_ERROR: 0,
		STATUS_TIMEOUT: 0,
		STATUS_SKIP: 0,
		STATUS_XFAIL: 0,
		STATUS_XPASS: 0,
	}
	for r in results:
		var st := str(r.get("status", STATUS_ERROR))
		counts[st] = int(counts.get(st, 0)) + 1

	var non_skipped := results.size() - int(counts[STATUS_SKIP])
	var bad_count := (
		int(counts[STATUS_FAIL])
		+ int(counts[STATUS_ERROR])
		+ int(counts[STATUS_TIMEOUT])
		+ int(counts[STATUS_XPASS])
	)
	# Never report overall green if aborted, 0 executed (all skipped/empty), or any bad outcome!
	var suite_passed := (not aborted) and (non_skipped > 0) and (bad_count == 0)
	var exit_code := 0 if suite_passed else (2 if aborted or int(counts[STATUS_ERROR]) > 0 else 1)

	return {
		"suite_passed": suite_passed,
		"aborted": aborted,
		"complete": not aborted,
		"exit_code": exit_code,
		"total_scenarios": results.size(),
		"executed_non_skipped": non_skipped,
		"counts": counts,
		"duration_ms": snappedf(duration_ms, 0.01),
		"godot_version": Engine.get_version_info().get("string", "unknown"),
		"os_name": OS.get_name(),
		"rendering_method": RenderingServer.get_current_rendering_method(),
		"results": results,
	}


func _execute_single_attempt(scenario_doc: Dictionary, attempt_num: int) -> Dictionary:
	var sid := str(scenario_doc["scenario_id"])
	var ctx := ElysiumScenarioAndContext.GameplayTestContext.new()
	ctx.scenario_id = sid
	ctx.seed_value = int(scenario_doc.get("seed", 42))
	var timeout_usec := int(float(scenario_doc.get("timeout_sec", 15.0)) * 1_000_000.0)
	var expected_fail := bool(scenario_doc.get("expected_failure", false))
	var t0_usec := Time.get_ticks_usec()

	if setup_callback.is_valid():
		var setup_ok: Variant = setup_callback.call(ctx, scenario_doc)
		if typeof(setup_ok) == TYPE_BOOL and not bool(setup_ok):
			_run_teardown_safe(ctx, scenario_doc)
			return _finalize_outcome(
				scenario_doc, STATUS_ERROR, "setup", "Setup callback returned false.", t0_usec, ctx
			)

	var step_outcomes := {}
	var raw_status := STATUS_PASS
	var failed_step := ""
	var fail_msg := ""

	for step_v in scenario_doc.get("steps", []):
		var step: Dictionary = step_v
		var step_id := str(step["step_id"])
		if _abort_requested:
			raw_status = STATUS_ERROR
			failed_step = step_id
			fail_msg = "Aborted during step '%s'." % step_id
			break
		if (Time.get_ticks_usec() - t0_usec) > timeout_usec:
			raw_status = STATUS_TIMEOUT
			failed_step = step_id
			fail_msg = (
				"Scenario timed out (> %.2fs) before step '%s'."
				% [float(timeout_usec) / 1_000_000.0, step_id]
			)
			break
		if (
			step.has("depends_on")
			and str(step_outcomes.get(str(step["depends_on"]), "")) != STATUS_PASS
		):
			raw_status = STATUS_FAIL
			failed_step = step_id
			fail_msg = "Prerequisite step '%s' did not pass." % str(step["depends_on"])
			break

		var step_res := _dispatch_step(ctx, step)
		var st_code := str(step_res.get("status", STATUS_ERROR))
		step_outcomes[step_id] = st_code
		if st_code != STATUS_PASS:
			raw_status = st_code
			failed_step = step_id
			fail_msg = str(step_res.get("message", "Step '%s' failed." % step_id))
			break

	var final_status := _apply_xfail_semantics(raw_status, expected_fail)
	if final_status == STATUS_XPASS:
		fail_msg = "Scenario marked expected_failure=true unexpectedly PASSED (XPASS)."

	if final_status in [STATUS_FAIL, STATUS_ERROR, STATUS_TIMEOUT, STATUS_XPASS]:
		if on_failure_recorder.is_valid():
			on_failure_recorder.call(
				ctx, scenario_doc, failed_step, final_status, fail_msg, attempt_num
			)

	_run_teardown_safe(ctx, scenario_doc)
	return _finalize_outcome(scenario_doc, final_status, failed_step, fail_msg, t0_usec, ctx)


func _dispatch_step(
	ctx: ElysiumScenarioAndContext.GameplayTestContext, step: Dictionary
) -> Dictionary:
	var stype := str(step["type"])
	var step_id := str(step["step_id"])
	var params: Dictionary = step.get("params", {})

	if stype == "assert_state":
		var op := str(params.get("op", "equals"))
		var res := ctx.assertions.evaluate_declarative_op(
			op, ctx.get_current_state(), params, step_id
		)
		return {
			"status": STATUS_PASS if bool(res["passed"]) else STATUS_FAIL,
			"message": str(res["message"]),
		}
	if step_executor.is_valid():
		var out_v: Variant = step_executor.call(ctx, step)
		if typeof(out_v) == TYPE_DICTIONARY:
			return out_v as Dictionary
	return {
		"status": STATUS_ERROR,
		"message": "No step_executor handled step type '%s' at '%s'." % [stype, step_id],
	}


static func _apply_xfail_semantics(raw_status: String, expected_fail: bool) -> String:
	if not expected_fail:
		return raw_status
	if raw_status == STATUS_PASS:
		return STATUS_XPASS
	if raw_status == STATUS_FAIL:
		return STATUS_XFAIL
	return raw_status


func _run_teardown_safe(
	ctx: ElysiumScenarioAndContext.GameplayTestContext, scenario_doc: Dictionary
) -> void:
	if teardown_callback.is_valid():
		teardown_callback.call(ctx, scenario_doc)


func _finalize_outcome(
	doc: Dictionary,
	status: String,
	failed_step: String,
	msg: String,
	t0_usec: int,
	ctx: ElysiumScenarioAndContext.GameplayTestContext
) -> Dictionary:
	return {
		"scenario_id": str(doc["scenario_id"]),
		"name": str(doc.get("name", doc["scenario_id"])),
		"tags": doc.get("tags", []),
		"seed": ctx.seed_value,
		"status": status,
		"duration_ms": snappedf(float(Time.get_ticks_usec() - t0_usec) / 1000.0, 0.01),
		"failed_step_id": failed_step,
		"message": msg if not msg.is_empty() else "OK",
		"assertion_count": ctx.assertions.get_results().size(),
	}
