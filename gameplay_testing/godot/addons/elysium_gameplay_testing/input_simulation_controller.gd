@tool
class_name ElysiumInputSimulationController
extends RefCounted

const DELIVERY_GODOT_EVENT := "godot_input_event"
const DELIVERY_DIRECT_ACTION := "direct_input_action"
const DELIVERY_ADAPTER_CALL := "adapter_call"

var target_viewport: Viewport = null

var _held_keys := {}
var _held_mouse_buttons := {}
var _held_actions := {}
var _held_joypad_buttons := {}
var _active_joypad_axes := {}
var _timed_holds: Array[Dictionary] = []
var _trace: Array[Dictionary] = []


func clear_trace() -> void:
	_trace.clear()


func get_trace() -> Array[Dictionary]:
	return _trace.duplicate(true)


func get_held_summary() -> Dictionary:
	return {
		"keys": _held_keys.keys(),
		"mouse_buttons": _held_mouse_buttons.keys(),
		"actions": _held_actions.keys(),
		"joypad_buttons": _held_joypad_buttons.keys(),
		"joypad_axes": _active_joypad_axes.keys(),
		"total_held":
		(
			_held_keys.size()
			+ _held_mouse_buttons.size()
			+ _held_actions.size()
			+ _held_joypad_buttons.size()
			+ _active_joypad_axes.size()
		),
	}


func press_key(keycode: Key, shift: bool = false, ctrl: bool = false) -> void:
	var ev := InputEventKey.new()
	ev.keycode = keycode
	ev.physical_keycode = keycode
	ev.pressed = true
	ev.shift_pressed = shift
	ev.ctrl_pressed = ctrl
	_held_keys[int(keycode)] = {"shift": shift, "ctrl": ctrl}
	_deliver_input_event(ev, "key_press", {"keycode": int(keycode)})


func release_key(keycode: Key) -> void:
	var meta: Dictionary = _held_keys.get(int(keycode), {"shift": false, "ctrl": false})
	_held_keys.erase(int(keycode))
	var ev := InputEventKey.new()
	ev.keycode = keycode
	ev.physical_keycode = keycode
	ev.pressed = false
	ev.shift_pressed = bool(meta.get("shift", false))
	ev.ctrl_pressed = bool(meta.get("ctrl", false))
	_deliver_input_event(ev, "key_release", {"keycode": int(keycode)})


func tap_key(keycode: Key, shift: bool = false, ctrl: bool = false) -> void:
	press_key(keycode, shift, ctrl)
	release_key(keycode)


func press_mouse_button(
	button_index: MouseButton, position: Vector2, double_click: bool = false
) -> void:
	var ev := InputEventMouseButton.new()
	ev.button_index = button_index
	ev.position = position
	ev.global_position = position
	ev.pressed = true
	ev.double_click = double_click
	_held_mouse_buttons[int(button_index)] = position
	_deliver_input_event(
		ev, "mouse_press", {"button": int(button_index), "pos": [position.x, position.y]}
	)


func release_mouse_button(button_index: MouseButton, position: Vector2 = Vector2.ZERO) -> void:
	var last_pos: Vector2 = _held_mouse_buttons.get(int(button_index), position)
	_held_mouse_buttons.erase(int(button_index))
	var ev := InputEventMouseButton.new()
	ev.button_index = button_index
	ev.position = last_pos
	ev.global_position = last_pos
	ev.pressed = false
	_deliver_input_event(
		ev, "mouse_release", {"button": int(button_index), "pos": [last_pos.x, last_pos.y]}
	)


func move_mouse(position: Vector2, relative: Vector2 = Vector2.ZERO) -> void:
	var ev := InputEventMouseMotion.new()
	ev.position = position
	ev.global_position = position
	ev.relative = relative
	_deliver_input_event(
		ev, "mouse_motion", {"pos": [position.x, position.y], "rel": [relative.x, relative.y]}
	)


func trigger_action_event(
	action_name: String, pressed: bool = true, strength: float = 1.0
) -> Dictionary:
	if not InputMap.has_action(action_name):
		InputMap.add_action(action_name)
	var clamped := clampf(strength, 0.0, 1.0)
	var ev := InputEventAction.new()
	ev.action = action_name
	ev.pressed = pressed
	ev.strength = clamped if pressed else 0.0
	if pressed:
		_held_actions[action_name] = DELIVERY_GODOT_EVENT
	else:
		_held_actions.erase(action_name)
	_deliver_input_event(
		ev, "action_event", {"action": action_name, "pressed": pressed, "strength": ev.strength}
	)
	return {"ok": true, "delivery_mode": DELIVERY_GODOT_EVENT}


func trigger_action_direct(
	action_name: String, pressed: bool = true, strength: float = 1.0
) -> Dictionary:
	if not InputMap.has_action(action_name):
		InputMap.add_action(action_name)
	if pressed:
		var clamped := clampf(strength, 0.0, 1.0)
		Input.action_press(action_name, clamped)
		_held_actions[action_name] = DELIVERY_DIRECT_ACTION
		_record_trace(
			DELIVERY_DIRECT_ACTION,
			"direct_action_press",
			{"action": action_name, "strength": clamped}
		)
	else:
		Input.action_release(action_name)
		_held_actions.erase(action_name)
		_record_trace(DELIVERY_DIRECT_ACTION, "direct_action_release", {"action": action_name})
	return {"ok": true, "delivery_mode": DELIVERY_DIRECT_ACTION}


func hold_action_for_duration(
	action_name: String, duration_sec: float, use_event_pipeline: bool = true
) -> void:
	if use_event_pipeline:
		trigger_action_event(action_name, true, 1.0)
	else:
		trigger_action_direct(action_name, true, 1.0)
	(
		_timed_holds
		. append(
			{
				"action": action_name,
				"remaining_sec": maxf(duration_sec, 0.0),
				"use_event_pipeline": use_event_pipeline,
			}
		)
	)


func press_joypad_button(button_index: JoyButton, pressed: bool = true, device: int = 0) -> void:
	var ev := InputEventJoypadButton.new()
	ev.device = device
	ev.button_index = button_index
	ev.pressed = pressed
	var key := "%d:%d" % [device, int(button_index)]
	if pressed:
		_held_joypad_buttons[key] = {"device": device, "button": int(button_index)}
	else:
		_held_joypad_buttons.erase(key)
	_deliver_input_event(
		ev, "joypad_button", {"device": device, "button": int(button_index), "pressed": pressed}
	)


func set_joypad_axis(axis: JoyAxis, axis_value: float, device: int = 0) -> void:
	var clamped := clampf(axis_value, -1.0, 1.0)
	var ev := InputEventJoypadMotion.new()
	ev.device = device
	ev.axis = axis
	ev.axis_value = clamped
	var key := "%d:%d" % [device, int(axis)]
	if absf(clamped) > 0.0001:
		_active_joypad_axes[key] = {"device": device, "axis": int(axis)}
	else:
		_active_joypad_axes.erase(key)
	_deliver_input_event(ev, "joypad_axis", {"device": device, "axis": int(axis), "value": clamped})


func step_timers(delta_sec: float) -> void:
	var keep: Array[Dictionary] = []
	for item in _timed_holds:
		var rem := float(item["remaining_sec"]) - maxf(delta_sec, 0.0)
		if rem <= 0.0:
			var act := str(item["action"])
			if bool(item["use_event_pipeline"]):
				trigger_action_event(act, false, 0.0)
			else:
				trigger_action_direct(act, false, 0.0)
		else:
			var updated := item.duplicate()
			updated["remaining_sec"] = rem
			keep.append(updated)
	_timed_holds = keep


func execute_declarative_input(params: Dictionary) -> Dictionary:
	var kind := str(params.get("input_kind", "action_tap"))
	if kind == "action_tap":
		var act := str(params.get("action", "ui_accept"))
		trigger_action_event(act, true, float(params.get("strength", 1.0)))
		trigger_action_event(act, false, 0.0)
	elif kind == "action_hold":
		hold_action_for_duration(
			str(params.get("action", "ui_accept")),
			float(params.get("duration_sec", 0.1)),
			bool(params.get("use_event_pipeline", true))
		)
	elif kind == "key_tap":
		tap_key(int(params.get("keycode", KEY_SPACE)) as Key)
	elif kind == "mouse_click":
		var pos := Vector2(float(params.get("x", 0.0)), float(params.get("y", 0.0)))
		var btn := int(params.get("button", MOUSE_BUTTON_LEFT)) as MouseButton
		press_mouse_button(btn, pos)
		release_mouse_button(btn, pos)
	elif kind == "joypad_axis":
		set_joypad_axis(
			int(params.get("axis", JOY_AXIS_LEFT_X)) as JoyAxis,
			float(params.get("value", 0.0)),
			int(params.get("device", 0))
		)
	else:
		return {"ok": false, "error": "unsupported_input_kind:" + kind}
	return {"ok": true, "delivery_mode": DELIVERY_GODOT_EVENT}


func release_all_inputs() -> int:
	var released_count := 0
	_timed_holds.clear()

	for kc in _held_keys.keys():
		release_key(int(kc) as Key)
		released_count += 1
	for mb in _held_mouse_buttons.keys():
		release_mouse_button(int(mb) as MouseButton)
		released_count += 1
	for act in _held_actions.keys():
		var mode := str(_held_actions[act])
		if mode == DELIVERY_DIRECT_ACTION:
			trigger_action_direct(str(act), false)
		else:
			trigger_action_event(str(act), false)
		released_count += 1
	for jb_k in _held_joypad_buttons.keys():
		var info: Dictionary = _held_joypad_buttons[jb_k]
		press_joypad_button(int(info["button"]) as JoyButton, false, int(info["device"]))
		released_count += 1
	for ax_k in _active_joypad_axes.keys():
		var ax_info: Dictionary = _active_joypad_axes[ax_k]
		set_joypad_axis(int(ax_info["axis"]) as JoyAxis, 0.0, int(ax_info["device"]))
		released_count += 1

	Input.flush_buffered_events()
	return released_count


func _deliver_input_event(ev: InputEvent, event_kind: String, details: Dictionary) -> void:
	if target_viewport != null and is_instance_valid(target_viewport):
		target_viewport.push_input(ev, true)
	Input.parse_input_event(ev)
	Input.flush_buffered_events()
	_record_trace(DELIVERY_GODOT_EVENT, event_kind, details)


func _record_trace(delivery_mode: String, event_kind: String, details: Dictionary) -> void:
	if _trace.size() >= 1024:
		_trace.pop_front()
	(
		_trace
		. append(
			{
				"timestamp_usec": Time.get_ticks_usec(),
				"delivery_mode": delivery_mode,
				"event_kind": event_kind,
				"details": details.duplicate(true),
			}
		)
	)
