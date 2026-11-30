@tool
class_name ElysiumStreamingObserver
extends Node3D

signal teleported(from_pos: Vector3, to_pos: Vector3)
signal rapid_direction_reversed(new_direction: Vector3)

@export var observer_id := "primary_observer"
@export var enabled := true
@export var priority_weight := 1.0
@export var teleport_distance_threshold := 120.0
@export var smoothing_factor := 0.35

var _initialized := false
var _last_pos := Vector3.ZERO
var _velocity := Vector3.ZERO
var _forward_dir := Vector3.FORWARD
var _teleported_last_step := false
var _reversed_last_step := false


func _ready() -> void:
	reset_tracking(global_position)


func reset_tracking(initial_pos: Vector3) -> void:
	_last_pos = initial_pos
	_velocity = Vector3.ZERO
	_forward_dir = -global_transform.basis.z.normalized()
	if _forward_dir.length_squared() < 0.001:
		_forward_dir = Vector3.FORWARD
	_teleported_last_step = false
	_reversed_last_step = false
	_initialized = true


func sample_motion(delta: float) -> Dictionary:
	var cur_pos := global_position
	return sample_external_position(cur_pos, delta)


func sample_external_position(cur_pos: Vector3, delta: float) -> Dictionary:
	if not _initialized:
		reset_tracking(cur_pos)
		return get_snapshot_at(cur_pos)

	_teleported_last_step = false
	_reversed_last_step = false
	var disp := cur_pos - _last_pos
	var dist := disp.length()

	if dist >= maxf(teleport_distance_threshold, 1.0):
		var old_p := _last_pos
		_last_pos = cur_pos
		_velocity = Vector3.ZERO
		_teleported_last_step = true
		teleported.emit(old_p, cur_pos)
		return get_snapshot_at(cur_pos)

	if delta > 0.00001:
		var inst_vel := disp / delta
		var alpha := clampf(smoothing_factor, 0.05, 1.0)
		var prev_speed := _velocity.length()
		var prev_dir := _velocity / prev_speed if prev_speed > 0.5 else _forward_dir
		_velocity = _velocity.lerp(inst_vel, alpha)
		var cur_speed := _velocity.length()
		if cur_speed > 0.5:
			var next_dir := _velocity / cur_speed
			if prev_speed > 1.0 and prev_dir.dot(next_dir) < -0.35:
				_reversed_last_step = true
				rapid_direction_reversed.emit(next_dir)
			_forward_dir = next_dir

	_last_pos = cur_pos
	return get_snapshot_at(cur_pos)


func notify_explicit_teleport(target_pos: Vector3) -> void:
	var prev := _last_pos
	global_position = target_pos
	_last_pos = target_pos
	_velocity = Vector3.ZERO
	_teleported_last_step = true
	_reversed_last_step = false
	_initialized = true
	teleported.emit(prev, target_pos)


func get_snapshot_at(pos: Vector3) -> Dictionary:
	return {
		"observer_id": observer_id,
		"enabled": enabled,
		"position": pos,
		"velocity": _velocity,
		"speed": _velocity.length(),
		"direction": _forward_dir,
		"priority_weight": maxf(priority_weight, 0.01),
		"teleported": _teleported_last_step,
		"direction_reversed": _reversed_last_step,
	}
