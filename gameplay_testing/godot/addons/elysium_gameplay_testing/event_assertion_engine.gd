@tool
class_name ElysiumEventAssertionEngine
extends RefCounted

var current_frame := 0

var _events: Array[Dictionary] = []
var _signal_bindings: Array[Dictionary] = []


func advance_frame_counter(delta_frames: int = 1) -> int:
	current_frame += maxi(delta_frames, 0)
	return current_frame


func clear_events() -> void:
	_events.clear()


func get_events() -> Array[Dictionary]:
	return _events.duplicate(true)


func get_active_signal_binding_count() -> int:
	var cnt := 0
	for b in _signal_bindings:
		var src: Variant = b["source"]
		var sig_name := str(b["signal_name"])
		var cb: Callable = b["callable"]
		if src != null and is_instance_valid(src) and (src as Object).is_connected(sig_name, cb):
			cnt += 1
	return cnt


func record_event(event_name: String, payload: Dictionary = {}) -> void:
	if _events.size() >= 2048:
		_events.pop_front()
	(
		_events
		. append(
			{
				"event_name": event_name,
				"frame": current_frame,
				"timestamp_usec": Time.get_ticks_usec(),
				"payload": payload.duplicate(true),
			}
		)
	)


func watch_signal(
	source: Object, signal_name: String, event_alias: String = "", arg_count: int = 0
) -> bool:
	if source == null or not is_instance_valid(source) or not source.has_signal(signal_name):
		return false
	var alias := event_alias if not event_alias.is_empty() else signal_name
	var cb := _make_signal_listener(alias, arg_count)
	if source.is_connected(signal_name, cb):
		return true
	var err := source.connect(signal_name, cb)
	if err != OK:
		return false
	(
		_signal_bindings
		. append(
			{
				"source": source,
				"signal_name": signal_name,
				"callable": cb,
			}
		)
	)
	return true


func disconnect_all() -> int:
	var disconnected := 0
	for b in _signal_bindings:
		var src: Variant = b["source"]
		var sig_name := str(b["signal_name"])
		var cb: Callable = b["callable"]
		if src != null and is_instance_valid(src):
			var obj := src as Object
			if obj.is_connected(sig_name, cb):
				obj.disconnect(sig_name, cb)
				disconnected += 1
	_signal_bindings.clear()
	return disconnected


func poll_until(
	condition: Callable,
	step_frame_fn: Callable,
	max_frames: int,
	step_id: String,
	description: String = ""
) -> Dictionary:
	if not condition.is_valid():
		return _verdict(false, "poll_until", step_id, "Invalid condition Callable.")
	var limit := maxi(max_frames, 1)
	for i in range(limit + 1):
		if bool(condition.call()):
			return _verdict(
				true,
				"poll_until",
				step_id,
				description if not description.is_empty() else "Condition met at +%d frames" % i
			)
		if i < limit and step_frame_fn.is_valid():
			step_frame_fn.call()
			advance_frame_counter(1)
	return _verdict(
		false,
		"poll_until",
		step_id,
		"Condition timed out after %d frames (%s)" % [limit, description]
	)


func assert_event_within_frames(
	event_name: String, min_frame: int, max_frame: int, step_id: String
) -> Dictionary:
	for ev in _events:
		if str(ev["event_name"]) == event_name:
			var f := int(ev["frame"])
			if f >= min_frame and f <= max_frame:
				return _verdict(
					true,
					"event_within_frames",
					step_id,
					"Event '%s' observed at frame %d" % [event_name, f]
				)
	return _verdict(
		false,
		"event_within_frames",
		step_id,
		"Event '%s' not observed within frames [%d, %d]" % [event_name, min_frame, max_frame]
	)


func assert_event_absent(event_name: String, step_id: String) -> Dictionary:
	var cnt := count_event(event_name)
	return _verdict(
		cnt == 0,
		"event_absent",
		step_id,
		"Expected 0 occurrences of '%s', got %d" % [event_name, cnt]
	)


func assert_event_exactly_once(event_name: String, step_id: String) -> Dictionary:
	var cnt := count_event(event_name)
	return _verdict(
		cnt == 1,
		"event_exactly_once",
		step_id,
		"Expected 1 occurrence of '%s', got %d" % [event_name, cnt]
	)


func assert_events_in_order(ordered_names: Array[String], step_id: String) -> Dictionary:
	var cursor := 0
	for ev in _events:
		if cursor >= ordered_names.size():
			break
		if str(ev["event_name"]) == ordered_names[cursor]:
			cursor += 1
	var ok := cursor == ordered_names.size()
	return _verdict(
		ok,
		"events_in_order",
		step_id,
		"Matched %d/%d ordered events (%s)" % [cursor, ordered_names.size(), str(ordered_names)]
	)


func assert_stable_for_frames(
	predicate: Callable, step_frame_fn: Callable, frame_count: int, step_id: String
) -> Dictionary:
	if not predicate.is_valid():
		return _verdict(false, "stable_for_frames", step_id, "Invalid stability predicate.")
	var count := maxi(frame_count, 1)
	for f_idx in range(count):
		if not bool(predicate.call()):
			return _verdict(
				false,
				"stable_for_frames",
				step_id,
				"Predicate became unstable at frame +%d/%d" % [f_idx, count]
			)
		if step_frame_fn.is_valid():
			step_frame_fn.call()
			advance_frame_counter(1)
	return _verdict(
		true, "stable_for_frames", step_id, "State remained stable across %d frames" % count
	)


func count_event(event_name: String) -> int:
	var cnt := 0
	for ev in _events:
		if str(ev["event_name"]) == event_name:
			cnt += 1
	return cnt


func evaluate_declarative_event_expectation(params: Dictionary, step_id: String) -> Dictionary:
	var mode := str(params.get("mode", "present"))
	var ev_name := str(params.get("event_name", ""))
	if mode == "absent":
		return assert_event_absent(ev_name, step_id)
	if mode == "exactly_once":
		return assert_event_exactly_once(ev_name, step_id)
	if mode == "in_order":
		var names_raw: Array = params.get("ordered_events", [])
		var typed_names: Array[String] = []
		for n in names_raw:
			typed_names.append(str(n))
		return assert_events_in_order(typed_names, step_id)
	var min_f := int(params.get("min_frame", 0))
	var max_f := int(params.get("max_frame", 1_000_000))
	return assert_event_within_frames(ev_name, min_f, max_f, step_id)


func _make_signal_listener(alias: String, arg_count: int) -> Callable:
	var base := func() -> void: record_event(alias, {"signal": alias})
	if arg_count > 0:
		return base.unbind(arg_count)
	return base


static func _verdict(passed: bool, kind: String, step_id: String, msg: String) -> Dictionary:
	return {
		"passed": passed,
		"kind": kind,
		"step_id": step_id,
		"message": msg,
	}
