@tool
class_name ElysiumUIStressAndPerf
extends RefCounted

const TIER_STATIC_CONTROL := "static_control_properties"
const TIER_VIEWPORT_INPUT := "processed_viewport_input"
const TIER_RENDERED_PIXELS := "rendered_viewport_pixels"


class UITestHelper:
	extends RefCounted
	var external_visual_comparator: Variant = null

	func inspect_control_state(ctrl: Control) -> Dictionary:
		if ctrl == null or not is_instance_valid(ctrl):
			return {
				"ok": false,
				"verification_tier": TIER_STATIC_CONTROL,
				"error": "null_or_freed_control",
			}
		var out := {
			"ok": true,
			"verification_tier": TIER_STATIC_CONTROL,
			"name": str(ctrl.name),
			"visible_in_tree": ctrl.is_visible_in_tree(),
			"has_focus": ctrl.has_focus(),
			"focus_mode": int(ctrl.focus_mode),
			"rect_size": [ctrl.size.x, ctrl.size.y],
		}
		if ctrl is BaseButton:
			var btn := ctrl as BaseButton
			out["disabled"] = btn.disabled
			out["button_pressed"] = btn.button_pressed
		if ctrl is Label:
			out["text"] = (ctrl as Label).text
		elif ctrl is Button:
			out["text"] = (ctrl as Button).text
		elif ctrl is LineEdit:
			out["text"] = (ctrl as LineEdit).text
		return out

	func click_control_via_viewport(vp: Viewport, ctrl: Control) -> Dictionary:
		if vp == null or not is_instance_valid(vp) or ctrl == null or not is_instance_valid(ctrl):
			return {
				"ok": false,
				"verification_tier": TIER_VIEWPORT_INPUT,
				"error": "invalid_viewport_or_control",
			}
		if not ctrl.is_visible_in_tree():
			return {
				"ok": false,
				"verification_tier": TIER_VIEWPORT_INPUT,
				"error": "control_not_visible",
			}
		var center := ctrl.get_global_rect().get_center()
		var down := InputEventMouseButton.new()
		down.button_index = MOUSE_BUTTON_LEFT
		down.position = center
		down.global_position = center
		down.pressed = true
		vp.push_input(down, true)

		var up := InputEventMouseButton.new()
		up.button_index = MOUSE_BUTTON_LEFT
		up.position = center
		up.global_position = center
		up.pressed = false
		vp.push_input(up, true)
		return {
			"ok": true,
			"verification_tier": TIER_VIEWPORT_INPUT,
			"clicked_at": [center.x, center.y],
		}

	func capture_rendered_viewport_stats(vp: Viewport) -> Dictionary:
		var display_drv := DisplayServer.get_name()
		var render_method := RenderingServer.get_current_rendering_method()
		if display_drv == "headless" or render_method == "dummy":
			return {
				"ok": false,
				"verification_tier": TIER_RENDERED_PIXELS,
				"error": "headless_or_dummy_renderer_has_no_real_pixels",
				"display_driver": display_drv,
				"rendering_method": render_method,
			}
		if vp == null or not is_instance_valid(vp) or vp.get_texture() == null:
			return {
				"ok": false,
				"verification_tier": TIER_RENDERED_PIXELS,
				"error": "viewport_texture_unavailable",
			}
		RenderingServer.force_draw(false)
		var img := vp.get_texture().get_image()
		if img == null or img.is_empty():
			return {
				"ok": false,
				"verification_tier": TIER_RENDERED_PIXELS,
				"error": "empty_viewport_image",
			}
		var w := img.get_width()
		var h := img.get_height()
		var c0 := img.get_pixel(0, 0)
		var c_mid := img.get_pixel(w / 2, h / 2)
		return {
			"ok": true,
			"verification_tier": TIER_RENDERED_PIXELS,
			"width": w,
			"height": h,
			"corner_rgba": [c0.r, c0.g, c0.b, c0.a],
			"center_rgba": [c_mid.r, c_mid.g, c_mid.b, c_mid.a],
		}


class StressTestRunner:
	extends RefCounted
	var lifecycle := ElysiumSceneAndDeterminism.SceneLifecycleController.new()

	func run_stress_loop(
		stress_id: String,
		iterations: int,
		host_parent: Node,
		iteration_fn: Callable,
		signal_binder: ElysiumEventAssertionEngine = null
	) -> Dictionary:
		var count := maxi(iterations, 1)
		if not iteration_fn.is_valid():
			return {"passed": false, "stress_id": stress_id, "error": "invalid_iteration_callable"}

		var baseline := lifecycle.capture_baseline(host_parent, signal_binder)
		var iter_usec: Array[float] = []
		var failed_iter := -1
		var fail_reason := ""
		var total_t0 := Time.get_ticks_usec()

		for idx in range(count):
			var t0 := Time.get_ticks_usec()
			var ok_v: Variant = iteration_fn.call(idx)
			iter_usec.append(float(Time.get_ticks_usec() - t0))
			if typeof(ok_v) == TYPE_BOOL and not bool(ok_v):
				failed_iter = idx
				fail_reason = "Iteration %d returned false." % idx
				break
			if typeof(ok_v) == TYPE_DICTIONARY and not bool((ok_v as Dictionary).get("ok", true)):
				failed_iter = idx
				fail_reason = str((ok_v as Dictionary).get("error", "iteration_failed"))
				break

		var total_ms := float(Time.get_ticks_usec() - total_t0) / 1000.0
		var leaks := lifecycle.detect_leaks(baseline, host_parent, signal_binder)
		var stats := PerformanceAssertions.compute_percentile_stats(iter_usec, 0)
		var passed := (failed_iter == -1) and bool(leaks["clean"])

		return {
			"passed": passed,
			"stress_id": stress_id,
			"requested_iterations": count,
			"completed_iterations": iter_usec.size(),
			"failed_iteration": failed_iter,
			"failure_reason": fail_reason,
			"total_duration_ms": snappedf(total_ms, 0.01),
			"median_iter_usec": stats["median"],
			"p95_iter_usec": stats["p95"],
			"p99_iter_usec": stats["p99"],
			"max_iter_usec": stats["max"],
			"leaks": leaks,
		}


class PerformanceAssertions:
	extends RefCounted
	var warmup_samples := 5
	var external_perf_monitor: Variant = null
	var _frame_samples_ms: Array[float] = []
	var _step_durations_ms := {}

	func reset() -> void:
		_frame_samples_ms.clear()
		_step_durations_ms.clear()

	func record_frame_cpu_ms(frame_ms: float) -> void:
		if not is_nan(frame_ms) and not is_inf(frame_ms) and frame_ms >= 0.0:
			_frame_samples_ms.append(frame_ms)

	func record_step_duration_ms(step_id: String, duration_ms: float) -> void:
		_step_durations_ms[step_id] = maxf(duration_ms, 0.0)

	func summarize_frame_timings() -> Dictionary:
		var stats := compute_percentile_stats(_frame_samples_ms, warmup_samples)
		stats["measurement_source"] = "monotonic_cpu_ticks_usec"
		stats["gpu_measured"] = false
		return stats

	func assert_frame_p95_budget_ms(budget_ms: float, step_id: String = "perf_p95") -> Dictionary:
		var stats := summarize_frame_timings()
		var measured_cnt := int(stats["measured_count"])
		if measured_cnt <= 0:
			return {
				"passed": false,
				"step_id": step_id,
				"message": "No post-warmup frame samples collected.",
				"stats": stats,
			}
		var p95 := float(stats["p95"])
		var ok := p95 <= budget_ms
		return {
			"passed": ok,
			"step_id": step_id,
			"budget_ms": budget_ms,
			"actual_p95_ms": p95,
			"message": "Frame CPU P95 %.3f ms <= %.3f ms" % [p95, budget_ms],
			"stats": stats,
		}

	func assert_step_budget_ms(step_id: String, budget_ms: float) -> Dictionary:
		if not _step_durations_ms.has(step_id):
			return {
				"passed": false,
				"step_id": step_id,
				"message": "Step '%s' has no recorded duration." % step_id,
			}
		var actual := float(_step_durations_ms[step_id])
		return {
			"passed": actual <= budget_ms,
			"step_id": step_id,
			"budget_ms": budget_ms,
			"actual_ms": snappedf(actual, 0.001),
			"measurement_source": "monotonic_cpu_ticks_usec",
			"message": "Step '%s' took %.3f ms (budget %.3f ms)" % [step_id, actual, budget_ms],
		}

	static func compute_percentile_stats(
		raw_samples: Array[float], discard_warmup: int = 0
	) -> Dictionary:
		var start_idx := mini(maxi(discard_warmup, 0), raw_samples.size())
		var usable := raw_samples.slice(start_idx)
		if usable.is_empty():
			return {
				"total_collected": raw_samples.size(),
				"warmup_discarded": start_idx,
				"measured_count": 0,
				"min": 0.0,
				"median": 0.0,
				"p95": 0.0,
				"p99": 0.0,
				"max": 0.0,
				"mean": 0.0,
			}
		usable.sort()
		var n := usable.size()
		var sum_v := 0.0
		for v in usable:
			sum_v += v
		return {
			"total_collected": raw_samples.size(),
			"warmup_discarded": start_idx,
			"measured_count": n,
			"min": snappedf(usable[0], 0.001),
			"median": snappedf(_pick_percentile(usable, 0.50), 0.001),
			"p95": snappedf(_pick_percentile(usable, 0.95), 0.001),
			"p99": snappedf(_pick_percentile(usable, 0.99), 0.001),
			"max": snappedf(usable[n - 1], 0.001),
			"mean": snappedf(sum_v / float(n), 0.001),
		}

	static func _pick_percentile(sorted_vals: Array[float], q: float) -> float:
		var n := sorted_vals.size()
		if n == 0:
			return 0.0
		var idx := clampi(int(ceil(q * float(n))) - 1, 0, n - 1)
		return sorted_vals[idx]
