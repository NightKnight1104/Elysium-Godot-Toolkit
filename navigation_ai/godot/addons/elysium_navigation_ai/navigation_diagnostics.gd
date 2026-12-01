@tool
class_name ElysiumNavigationDiagnostics
extends RefCounted

const CODE_UNREACHABLE_TARGET := "unreachable_target"
const CODE_NAVIGATION_NOT_READY := "navigation_not_ready"
const CODE_INVALID_AGENT_OR_RID := "invalid_agent_or_rid"
const CODE_CANCELLED_OR_STALE := "cancelled_or_stale_request"
const CODE_BUDGET_OVERRUN := "soft_budget_overrun"
const CODE_QUEUE_OVERFLOW := "queue_capacity_exceeded"
const CODE_AGENT_STUCK := "agent_stuck_detected"
const CODE_RECOVERY_ACTION := "agent_recovery_action"
const CODE_RECOVERY_EXHAUSTED := "agent_recovery_exhausted"
const CODE_TECHNICAL_ERROR := "technical_error"

var max_events := 256
var max_samples := 2048

var _events: Array[Dictionary] = []
var _dropped_events := 0
var _frame_time_usec: Array[float] = []
var _path_cpu_usec: Array[float] = []
var _ai_sim_cpu_usec: Array[float] = []
var _request_wait_usec: Array[float] = []
var _spatial_query_usec: Array[float] = []

var _counters := {
	"path_requests_submitted": 0,
	"path_requests_completed": 0,
	"path_requests_cancelled": 0,
	"path_results_stale_discarded": 0,
	"path_requests_failed_unready": 0,
	"path_requests_failed_unreachable": 0,
	"path_requests_failed_invalid": 0,
	"soft_budget_overruns": 0,
	"cache_hits": 0,
	"cache_misses": 0,
	"stuck_detections": 0,
	"recovery_attempts": 0,
	"recovery_exhausted": 0,
}


func record_event(
	severity: String, code: String, message: String, agent_id: String = "", map_id: String = ""
) -> void:
	var entry := {
		"timestamp_usec": Time.get_ticks_usec(),
		"severity": severity,
		"code": code,
		"agent_id": agent_id,
		"map_id": map_id,
		"message": message,
	}
	if _events.size() >= maxi(max_events, 16):
		_events.pop_front()
		_dropped_events += 1
	_events.append(entry)


func increment_counter(counter_name: String, delta: int = 1) -> void:
	_counters[counter_name] = int(_counters.get(counter_name, 0)) + delta


func get_counter(counter_name: String) -> int:
	return int(_counters.get(counter_name, 0))


func record_frame_step_metrics(
	frame_total_usec: float, path_cpu_usec: float, ai_cpu_usec: float
) -> void:
	_push_sample(_frame_time_usec, frame_total_usec)
	_push_sample(_path_cpu_usec, path_cpu_usec)
	_push_sample(_ai_sim_cpu_usec, ai_cpu_usec)


func record_request_wait_usec(wait_usec: float) -> void:
	_push_sample(_request_wait_usec, wait_usec)


func record_spatial_query_usec(query_usec: float) -> void:
	_push_sample(_spatial_query_usec, query_usec)


func build_metrics_report(extra_state: Dictionary = {}) -> Dictionary:
	var total_cache := int(_counters["cache_hits"]) + int(_counters["cache_misses"])
	var hit_rate := float(_counters["cache_hits"]) / float(total_cache) if total_cache > 0 else 0.0
	return {
		"schema_version": "1.0.0",
		"measurement_disclaimer":
		(
			"Measured CPU/wall-clock microseconds only via Time.get_ticks_usec(). "
			+ "GPU times, VRAM, and hardware FPS are NOT measured or claimed."
		),
		"percentile_method": "linear_interpolation_sorted_inclusive",
		"counters": _counters.duplicate(true),
		"dropped_diagnostic_events": _dropped_events,
		"cache_hit_ratio": snappedf(hit_rate, 0.0001),
		"frame_time_usec": compute_distribution(_frame_time_usec),
		"pathfinding_cpu_usec": compute_distribution(_path_cpu_usec),
		"ai_simulation_cpu_usec": compute_distribution(_ai_sim_cpu_usec),
		"request_wait_usec": compute_distribution(_request_wait_usec),
		"spatial_query_usec": compute_distribution(_spatial_query_usec),
		"live_state": extra_state.duplicate(true),
	}


func get_recent_events() -> Array[Dictionary]:
	return _events.duplicate(true)


func get_test_event_trace() -> Array[Dictionary]:
	return _events.duplicate(true)


func to_performance_monitor_payload(
	active_agents: int, pending_requests: int, estimated_cache_bytes: int
) -> Dictionary:
	var p_dist := compute_distribution(_path_cpu_usec)
	var a_dist := compute_distribution(_ai_sim_cpu_usec)
	return {
		"nav_active_agents": active_agents,
		"nav_pending_requests": pending_requests,
		"nav_path_cpu_mean_ms": float(p_dist["mean"]) / 1000.0,
		"nav_path_cpu_p95_ms": float(p_dist["p95"]) / 1000.0,
		"nav_ai_sim_cpu_mean_ms": float(a_dist["mean"]) / 1000.0,
		"nav_soft_budget_overruns": int(_counters["soft_budget_overruns"]),
		"nav_estimated_cache_bytes": estimated_cache_bytes,
		"gpu_time_ms": null,
	}


static func compute_distribution(samples: Array[float]) -> Dictionary:
	if samples.is_empty():
		return {
			"count": 0,
			"mean": 0.0,
			"median": 0.0,
			"p95": 0.0,
			"p99": 0.0,
			"max": 0.0,
		}
	var sorted := samples.duplicate()
	sorted.sort()
	var sum_v := 0.0
	for v in sorted:
		sum_v += v
	var n := sorted.size()
	return {
		"count": n,
		"mean": snappedf(sum_v / float(n), 0.01),
		"median": _percentile_sorted(sorted, 50.0),
		"p95": _percentile_sorted(sorted, 95.0),
		"p99": _percentile_sorted(sorted, 99.0),
		"max": snappedf(sorted[n - 1], 0.01),
	}


func reset() -> void:
	_events.clear()
	_dropped_events = 0
	_frame_time_usec.clear()
	_path_cpu_usec.clear()
	_ai_sim_cpu_usec.clear()
	_request_wait_usec.clear()
	_spatial_query_usec.clear()
	for k in _counters.keys():
		_counters[k] = 0


static func _percentile_sorted(sorted_vals: Array[float], pct: float) -> float:
	var n := sorted_vals.size()
	if n == 0:
		return 0.0
	var pos := (clampf(pct, 0.0, 100.0) / 100.0) * float(n - 1)
	var lo := int(floor(pos))
	var hi := int(ceil(pos))
	if lo == hi:
		return snappedf(sorted_vals[lo], 0.01)
	var frac := pos - float(lo)
	return snappedf(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 0.01)


func _push_sample(buf: Array[float], val: float) -> void:
	if is_nan(val) or is_inf(val) or val < 0.0:
		return
	if buf.size() >= maxi(max_samples, 32):
		buf.pop_front()
	buf.append(val)
