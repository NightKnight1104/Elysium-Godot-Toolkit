@tool
class_name ElysiumStreamingBudgetController
extends RefCounted

## Controls per-tick streaming work on the main thread.
##
## Note: `main_thread_budget_usec` is checked between atomic operations (chunk instantiation,
## deactivation, release). An individual large `PackedScene.instantiate()` or `add_child()` call
## cannot be preempted mid-call by GDScript; if an atomic operation crosses the target budget,
## `budget_overruns` is incremented and remaining deferred work yields to the next tick.

var max_active_chunks := 64
var max_activations_per_frame := 2
var max_releases_per_frame := 4
var max_load_dispatches_per_tick := 4
var main_thread_budget_usec := 2000
var update_interval_sec := 0.05

var _accum_sec := 0.0
var _tick_start_usec := 0
var _activations_this_tick := 0
var _releases_this_tick := 0
var _budget_overruns := 0
var _last_tick_duration_usec := 0


func should_step(delta: float, force_immediate: bool = false) -> bool:
	if force_immediate or update_interval_sec <= 0.0:
		_accum_sec = 0.0
		return true
	_accum_sec += maxf(delta, 0.0)
	if _accum_sec >= update_interval_sec:
		_accum_sec = fmod(_accum_sec, maxf(update_interval_sec, 0.0001))
		return true
	return false


func begin_tick() -> void:
	_tick_start_usec = Time.get_ticks_usec()
	_activations_this_tick = 0
	_releases_this_tick = 0


func can_activate_another() -> bool:
	if _activations_this_tick >= maxi(max_activations_per_frame, 1):
		return false
	if _activations_this_tick > 0 and get_elapsed_tick_usec() >= main_thread_budget_usec:
		return false
	return true


func record_activation() -> void:
	_activations_this_tick += 1


func can_release_another() -> bool:
	if _releases_this_tick >= maxi(max_releases_per_frame, 1):
		return false
	if _releases_this_tick > 0 and get_elapsed_tick_usec() >= main_thread_budget_usec:
		return false
	return true


func record_release() -> void:
	_releases_this_tick += 1


func end_tick() -> int:
	_last_tick_duration_usec = Time.get_ticks_usec() - _tick_start_usec
	if _last_tick_duration_usec > main_thread_budget_usec:
		_budget_overruns += 1
	return _last_tick_duration_usec


func get_elapsed_tick_usec() -> int:
	return Time.get_ticks_usec() - _tick_start_usec


func get_stats() -> Dictionary:
	return {
		"max_active_chunks": max_active_chunks,
		"max_activations_per_frame": max_activations_per_frame,
		"max_releases_per_frame": max_releases_per_frame,
		"max_load_dispatches_per_tick": max_load_dispatches_per_tick,
		"main_thread_budget_usec": main_thread_budget_usec,
		"update_interval_sec": update_interval_sec,
		"last_tick_duration_usec": _last_tick_duration_usec,
		"budget_overruns": _budget_overruns,
	}
