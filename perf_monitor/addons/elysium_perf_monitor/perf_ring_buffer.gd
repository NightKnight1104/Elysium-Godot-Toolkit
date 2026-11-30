class_name ElysiumPerfRingBuffer
extends RefCounted
## Fixed-capacity ring buffer for CPU frame-time samples in milliseconds.
##
## Uses pre-allocated PackedFloat64Array storage so per-frame sample insertion
## runs in O(1) time with zero heap allocations. Sorting and percentile
## computation run only on demand when a snapshot or percentile is queried.

const DEFAULT_CAPACITY: int = 300
const MAX_CAPACITY: int = 360000

var _capacity: int = DEFAULT_CAPACITY
var _samples: PackedFloat64Array = PackedFloat64Array()
var _scratch: PackedFloat64Array = PackedFloat64Array()
var _head: int = 0
var _count: int = 0
var _last_sample_ms: float = NAN


func _init(initial_capacity: int = DEFAULT_CAPACITY) -> void:
	var bounded_cap: int = clampi(initial_capacity, 1, MAX_CAPACITY)
	_capacity = bounded_cap
	_samples.resize(_capacity)
	_samples.fill(0.0)


func get_capacity() -> int:
	return _capacity


func get_count() -> int:
	return _count


func is_empty() -> bool:
	return _count == 0


func is_full() -> bool:
	return _count == _capacity


func clear() -> void:
	_head = 0
	_count = 0
	_last_sample_ms = NAN


func resize_capacity(new_capacity: int) -> bool:
	if new_capacity < 1 or new_capacity > MAX_CAPACITY:
		return false
	if new_capacity == _capacity:
		return true

	var ordered: PackedFloat64Array = get_ordered_samples_ms()
	var keep_count: int = mini(ordered.size(), new_capacity)
	var start_offset: int = ordered.size() - keep_count

	var resized: PackedFloat64Array = PackedFloat64Array()
	resized.resize(new_capacity)
	resized.fill(0.0)
	for i in range(keep_count):
		resized[i] = ordered[start_offset + i]

	_samples = resized
	_capacity = new_capacity
	_count = keep_count
	_head = keep_count % new_capacity
	if _count == 0:
		_last_sample_ms = NAN
	else:
		_last_sample_ms = ordered[ordered.size() - 1]
	if _scratch.size() > _capacity:
		_scratch.resize(_capacity)
	return true


func push_sample_ms(value_ms: float) -> bool:
	if is_nan(value_ms) or is_inf(value_ms) or value_ms < 0.0:
		return false
	_samples[_head] = value_ms
	_head = (_head + 1) % _capacity
	if _count < _capacity:
		_count += 1
	_last_sample_ms = value_ms
	return true


func get_last_sample_ms() -> float:
	return _last_sample_ms


func get_ordered_samples_ms() -> PackedFloat64Array:
	var result: PackedFloat64Array = PackedFloat64Array()
	if _count == 0:
		return result
	result.resize(_count)
	var oldest_idx: int = 0
	if _count == _capacity:
		oldest_idx = _head
	for i in range(_count):
		result[i] = _samples[(oldest_idx + i) % _capacity]
	return result


func count_above_threshold_ms(threshold_ms: float) -> int:
	if _count == 0 or is_nan(threshold_ms) or is_inf(threshold_ms):
		return 0
	var matches: int = 0
	var oldest_idx: int = _head if _count == _capacity else 0
	for i in range(_count):
		if _samples[(oldest_idx + i) % _capacity] > threshold_ms:
			matches += 1
	return matches


func get_percentile_ms(percentile: float) -> Variant:
	if _count == 0 or is_nan(percentile) or is_inf(percentile):
		return null
	if percentile < 0.0 or percentile > 100.0:
		return null
	_prepare_sorted_scratch()
	return compute_percentile_sorted(_scratch, percentile)


## Returns the window summary. When `thresholds_ms` is given, the result also
## holds `window_counts` (samples strictly above each threshold), answered by
## binary search on the already sorted scratch copy instead of extra O(n) passes.
func compute_summary(thresholds_ms: PackedFloat64Array = PackedFloat64Array()) -> Dictionary:
	if _count == 0:
		var zero_counts: Array[int] = []
		zero_counts.resize(thresholds_ms.size())
		zero_counts.fill(0)
		return {
			"window_counts": zero_counts,
			"has_samples": false,
			"sample_count": 0,
			"capacity": _capacity,
			"current_fps": null,
			"average_fps": null,
			"current_frame_time_ms": null,
			"average_frame_time_ms": null,
			"min_frame_time_ms": null,
			"max_frame_time_ms": null,
			"p50_frame_time_ms": null,
			"p95_frame_time_ms": null,
			"p99_frame_time_ms": null,
		}

	var sum_ms: float = _prepare_sorted_scratch()
	var avg_ms: float = sum_ms / float(_count)
	var min_ms: float = _scratch[0]
	var max_ms: float = _scratch[_count - 1]
	var p50_ms: float = compute_percentile_sorted(_scratch, 50.0)
	var p95_ms: float = compute_percentile_sorted(_scratch, 95.0)
	var p99_ms: float = compute_percentile_sorted(_scratch, 99.0)
	var window_counts: Array[int] = []
	for threshold in thresholds_ms:
		if is_nan(threshold) or is_inf(threshold):
			window_counts.append(0)
		else:
			# bsearch(before = false) returns the number of samples <= threshold.
			window_counts.append(_count - _scratch.bsearch(threshold, false))

	var current_fps: Variant = null
	if _last_sample_ms > 0.0:
		current_fps = 1000.0 / _last_sample_ms

	var average_fps: Variant = null
	if avg_ms > 0.0:
		# Harmonic frame rate over the window: sample_count / total_window_seconds.
		average_fps = 1000.0 / avg_ms

	return {
		"window_counts": window_counts,
		"has_samples": true,
		"sample_count": _count,
		"capacity": _capacity,
		"current_fps": current_fps,
		"average_fps": average_fps,
		"current_frame_time_ms": _last_sample_ms,
		"average_frame_time_ms": avg_ms,
		"min_frame_time_ms": min_ms,
		"max_frame_time_ms": max_ms,
		"p50_frame_time_ms": p50_ms,
		"p95_frame_time_ms": p95_ms,
		"p99_frame_time_ms": p99_ms,
	}


static func compute_percentile_sorted(
	sorted_values: PackedFloat64Array, percentile: float
) -> float:
	var n: int = sorted_values.size()
	if n == 0 or is_nan(percentile) or is_inf(percentile):
		return NAN
	if percentile < 0.0 or percentile > 100.0:
		return NAN
	if n == 1:
		return sorted_values[0]
	var rank: float = (percentile / 100.0) * float(n - 1)
	var lo: int = int(floor(rank))
	var hi: int = int(ceil(rank))
	var frac: float = rank - float(lo)
	return sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo])


func _prepare_sorted_scratch() -> float:
	# Native slice copies instead of a per-element GDScript loop; the order of the
	# copy is irrelevant because the scratch buffer is sorted afterwards.
	if _count == _capacity:
		_scratch = _samples.duplicate()
	else:
		_scratch = _samples.slice(0, _count)
	_scratch.sort()
	var sum_ms: float = 0.0
	for val in _scratch:
		sum_ms += val
	return sum_ms
