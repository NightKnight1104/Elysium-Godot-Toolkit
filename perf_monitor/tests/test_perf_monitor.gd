extends SceneTree
## Deterministic GDScript unit and integration test suite for
## Elysium Performance Monitor.

const RingBufferScript = preload("res://addons/elysium_perf_monitor/perf_ring_buffer.gd")
const MonitorScript = preload("res://addons/elysium_perf_monitor/perf_monitor.gd")
const ExporterScript = preload("res://addons/elysium_perf_monitor/perf_exporter.gd")
const OverlayScript = preload("res://addons/elysium_perf_monitor/perf_overlay.gd")

const EPSILON: float = 1e-4

var _passed: int = 0
var _failed: int = 0


func _initialize() -> void:
	_run_all.call_deferred()


func _run_all() -> void:
	print(
		"Running Elysium Performance Monitor tests on ", Engine.get_version_info().get("string", "")
	)
	_test_empty_window()
	_test_known_statistics_and_percentiles()
	_test_percentile_edge_cases()
	_test_ring_buffer_wraparound_and_resize()
	_test_slow_frame_thresholds()
	_test_error_handling_and_invalid_inputs()
	_test_csv_and_json_export()
	await _test_scene_tree_lifecycle_and_overlay()

	print("TEST_SUMMARY passed=%d failed=%d" % [_passed, _failed])
	quit(0 if _failed == 0 else 1)


func _check(condition: bool, label: String) -> void:
	if condition:
		_passed += 1
	else:
		_failed += 1
		push_error("ASSERTION FAILED: " + label)


func _check_near(actual: Variant, expected: float, label: String, tol: float = EPSILON) -> void:
	if actual == null or is_nan(float(actual)):
		_failed += 1
		push_error("ASSERTION FAILED (%s): expected %.6f, got %s" % [label, expected, str(actual)])
		return
	var diff: float = absf(float(actual) - expected)
	if diff <= tol:
		_passed += 1
	else:
		_failed += 1
		push_error(
			(
				"ASSERTION FAILED (%s): expected %.6f, got %.6f (diff %.6f)"
				% [label, expected, float(actual), diff]
			)
		)


func _test_empty_window() -> void:
	var monitor: Node = MonitorScript.new()
	var snap: Dictionary = monitor.get_snapshot()
	var cpu: Dictionary = snap["cpu_frame_metrics"]
	_check(cpu["has_samples"] == false, "empty: has_samples is false")
	_check(cpu["current_fps"] == null, "empty: current_fps is null (not 0)")
	_check(cpu["average_fps"] == null, "empty: average_fps is null (not 0)")
	_check(cpu["current_frame_time_ms"] == null, "empty: current_frame_time_ms is null")
	_check(cpu["average_frame_time_ms"] == null, "empty: average_frame_time_ms is null")
	_check(cpu["min_frame_time_ms"] == null, "empty: min_frame_time_ms is null")
	_check(cpu["max_frame_time_ms"] == null, "empty: max_frame_time_ms is null")
	_check(cpu["p50_frame_time_ms"] == null, "empty: p50_frame_time_ms is null")
	_check(cpu["p95_frame_time_ms"] == null, "empty: p95_frame_time_ms is null")
	_check(cpu["p99_frame_time_ms"] == null, "empty: p99_frame_time_ms is null")
	_check(monitor.get_percentile_ms(50.0) == null, "empty: get_percentile_ms returns null")
	monitor.free()


func _test_known_statistics_and_percentiles() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.set_window_size(100)
	for v in [10.0, 20.0, 30.0, 40.0, 50.0]:
		_check(monitor.record_frame_time_ms(v), "record sample %.1f" % v)

	var cpu: Dictionary = monitor.get_snapshot()["cpu_frame_metrics"]
	_check(cpu["has_samples"] == true, "known5: has_samples true")
	_check_near(cpu["current_frame_time_ms"], 50.0, "known5: current_frame_time_ms")
	_check_near(cpu["average_frame_time_ms"], 30.0, "known5: average_frame_time_ms")
	_check_near(cpu["min_frame_time_ms"], 10.0, "known5: min_frame_time_ms")
	_check_near(cpu["max_frame_time_ms"], 50.0, "known5: max_frame_time_ms")
	_check_near(cpu["p50_frame_time_ms"], 30.0, "known5: p50")
	_check_near(cpu["p95_frame_time_ms"], 48.0, "known5: p95")
	_check_near(cpu["p99_frame_time_ms"], 49.6, "known5: p99")
	_check_near(cpu["current_fps"], 20.0, "known5: current_fps")
	_check_near(cpu["average_fps"], 1000.0 / 30.0, "known5: harmonic average_fps")

	# 100-frame spike distribution: 95x 16ms, 4x 25ms, 1x 50ms -> mean = 16.70ms
	monitor.reset()
	for _i in range(95):
		monitor.record_frame_time_ms(16.0)
	for _i in range(4):
		monitor.record_frame_time_ms(25.0)
	monitor.record_frame_time_ms(50.0)

	var spike_snap: Dictionary = monitor.get_snapshot()
	var spike_cpu: Dictionary = spike_snap["cpu_frame_metrics"]
	_check_near(spike_cpu["average_frame_time_ms"], 16.7, "spike100: mean 16.7ms")
	_check_near(spike_cpu["p50_frame_time_ms"], 16.0, "spike100: p50 16.0ms")
	_check_near(spike_cpu["p95_frame_time_ms"], 16.45, "spike100: p95 16.45ms")
	_check_near(spike_cpu["p99_frame_time_ms"], 25.25, "spike100: p99 25.25ms")
	var slow: Dictionary = spike_snap["slow_frames"]
	_check(slow["window_counts"] == [5, 1], "spike100: slow frame window counts [5, 1]")
	_check(slow["cumulative_counts"] == [5, 1], "spike100: slow frame cumulative counts [5, 1]")
	monitor.free()


func _test_percentile_edge_cases() -> void:
	var rb: RefCounted = RingBufferScript.new(10)
	rb.push_sample_ms(16.6667)
	_check_near(rb.get_percentile_ms(0.0), 16.6667, "single: P0")
	_check_near(rb.get_percentile_ms(50.0), 16.6667, "single: P50")
	_check_near(rb.get_percentile_ms(99.0), 16.6667, "single: P99")
	_check_near(rb.get_percentile_ms(100.0), 16.6667, "single: P100")

	rb.clear()
	rb.push_sample_ms(30.0)
	rb.push_sample_ms(10.0)
	_check_near(rb.get_percentile_ms(0.0), 10.0, "pair: P0")
	_check_near(rb.get_percentile_ms(25.0), 15.0, "pair: P25")
	_check_near(rb.get_percentile_ms(50.0), 20.0, "pair: P50")
	_check_near(rb.get_percentile_ms(75.0), 25.0, "pair: P75")
	_check_near(rb.get_percentile_ms(100.0), 30.0, "pair: P100")
	_check_near(rb.get_last_sample_ms(), 10.0, "pair: last sample preserved unsorted")

	_check(rb.get_percentile_ms(-0.1) == null, "bounds: negative percentile returns null")
	_check(rb.get_percentile_ms(100.1) == null, "bounds: >100 percentile returns null")
	_check(rb.get_percentile_ms(NAN) == null, "bounds: NAN percentile returns null")
	_check(rb.get_percentile_ms(INF) == null, "bounds: INF percentile returns null")

	# Zero-ms sample does not divide by zero
	rb.clear()
	_check(rb.push_sample_ms(0.0), "zero sample accepted")
	var zero_summary: Dictionary = rb.compute_summary()
	_check(zero_summary["current_fps"] == null, "zero sample: current_fps is null (no div0)")
	_check(zero_summary["average_fps"] == null, "zero sample: average_fps is null (no div0)")


func _test_ring_buffer_wraparound_and_resize() -> void:
	var rb: RefCounted = RingBufferScript.new(5)
	for i in range(1, 13):
		rb.push_sample_ms(float(i))
	_check(rb.is_full(), "ring5: buffer is full")
	_check(rb.get_count() == 5, "ring5: count capped at 5")
	_check(rb.get_capacity() == 5, "ring5: capacity stays 5")
	var ordered: PackedFloat64Array = rb.get_ordered_samples_ms()
	_check(
		ordered == PackedFloat64Array([8.0, 9.0, 10.0, 11.0, 12.0]),
		"ring5: chronological oldest-to-newest preserved across wraparound"
	)

	# Stress boundedness over 5,000 samples
	var stress_rb: RefCounted = RingBufferScript.new(60)
	var objects_before: int = int(Performance.get_monitor(Performance.OBJECT_COUNT))
	for i in range(1, 5001):
		stress_rb.push_sample_ms(float(i))
	var objects_after: int = int(Performance.get_monitor(Performance.OBJECT_COUNT))
	_check(stress_rb.get_count() == 60, "stress: count strictly bounded to 60")
	_check(objects_after == objects_before, "stress: zero ObjectDB growth during 5000 pushes")
	_check_near(stress_rb.compute_summary()["min_frame_time_ms"], 4941.0, "stress: min is 4941")
	_check_near(stress_rb.compute_summary()["max_frame_time_ms"], 5000.0, "stress: max is 5000")

	_check(stress_rb.resize_capacity(4), "resize down to 4 succeeds")
	_check(
		stress_rb.get_ordered_samples_ms() == PackedFloat64Array([4997.0, 4998.0, 4999.0, 5000.0]),
		"resize down keeps newest 4 samples"
	)
	_check(not stress_rb.resize_capacity(0), "resize to 0 rejected")
	_check(not stress_rb.resize_capacity(-3), "resize negative rejected")
	_check(
		not stress_rb.resize_capacity(RingBufferScript.MAX_CAPACITY + 1),
		"resize above MAX_CAPACITY rejected"
	)
	_check(stress_rb.get_capacity() == 4, "capacity unchanged after rejected resizes")


func _test_slow_frame_thresholds() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.set_window_size(4)
	_check(
		monitor.set_slow_frame_thresholds_ms(PackedFloat64Array([20.0, 10.0])),
		"custom thresholds sorted and accepted"
	)
	_check(
		monitor.slow_frame_thresholds_ms == PackedFloat64Array([10.0, 20.0]),
		"thresholds sorted ascending"
	)
	for ms in [25.0, 15.0, 5.0, 8.0, 9.0, 12.0]:
		monitor.record_frame_time_ms(ms)
	# Window of 4 holds [5.0, 8.0, 9.0, 12.0]: >10ms has 1, >20ms has 0.
	# Cumulative across all 6 samples: >10ms has 3 (25, 15, 12), >20ms has 1 (25).
	var slow: Dictionary = monitor.get_snapshot()["slow_frames"]
	_check(slow["window_counts"] == [1, 0], "slow window evicted old spikes -> [1, 0]")
	_check(slow["cumulative_counts"] == [3, 1], "slow cumulative retained -> [3, 1]")
	monitor.free()


func _test_error_handling_and_invalid_inputs() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.record_frame_time_ms(16.0)
	_check(not monitor.record_frame_time_ms(-1.0), "negative ms rejected")
	_check(not monitor.record_frame_time_ms(NAN), "NAN ms rejected")
	_check(not monitor.record_frame_time_ms(INF), "INF ms rejected")
	_check(not monitor.record_frame_delta_sec(-0.016), "negative delta rejected")
	_check(not monitor.record_frame_delta_sec(NAN), "NAN delta rejected")
	_check(monitor.get_rejected_sample_count() == 5, "rejected_sample_count == 5")
	_check(monitor.get_sample_count() == 1, "valid sample count unaffected by invalid inputs")

	_check(
		not monitor.set_slow_frame_thresholds_ms(PackedFloat64Array([16.0, 0.0])),
		"zero threshold rejected"
	)
	_check(
		not monitor.set_slow_frame_thresholds_ms(PackedFloat64Array([-5.0])),
		"negative threshold rejected"
	)
	_check(
		not monitor.set_slow_frame_thresholds_ms(PackedFloat64Array([NAN])),
		"NAN threshold rejected"
	)

	_check(monitor.save_json("") == ERR_INVALID_PARAMETER, "save_json empty path rejected")
	_check(monitor.save_csv("   ") == ERR_INVALID_PARAMETER, "save_csv whitespace path rejected")
	_check(
		ExporterScript.write_text_file("res://demo", "data") == ERR_FILE_BAD_PATH,
		"write_text_file directory target rejected"
	)
	_check(
		monitor.save_json("user://nonexistent_subdir_xyz_987/out.json") != OK,
		"save_json missing parent directory returns non-OK Error"
	)
	_check(ExporterScript.snapshot_to_json({}) == "", "empty dict JSON export returns empty")
	_check(ExporterScript.snapshot_to_csv({}) == "", "empty dict CSV export returns empty")
	monitor.free()


func _test_csv_and_json_export() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.record_frame_time_ms(16.0)
	monitor.record_frame_time_ms(20.0)

	var json_no_samples: String = monitor.export_json_string(false)
	var parsed: Variant = JSON.parse_string(json_no_samples)
	_check(typeof(parsed) == TYPE_DICTIONARY, "json parses as Dictionary")
	var parsed_dict: Dictionary = parsed
	_check(not parsed_dict.has("window_samples_ms"), "json omits samples when false")
	_check(
		parsed_dict["gpu_metrics"]["gpu_frame_time_ms"] == null, "json preserves null GPU metric"
	)

	var json_with_samples: String = monitor.export_json_string(true)
	var parsed_with: Dictionary = JSON.parse_string(json_with_samples)
	_check(parsed_with["window_samples_ms"] == [16.0, 20.0], "json embeds ordered window samples")

	var csv_str: String = monitor.export_csv_string()
	var csv_lines: PackedStringArray = csv_str.strip_edges().split("\n")
	_check(csv_lines.size() == 2, "csv has header + 1 data row")
	var header_cols: PackedStringArray = csv_lines[0].split(",")
	_check(header_cols.size() == ExporterScript.CSV_COLUMNS.size(), "csv header column count")
	# Last column is gpu_frame_time_ms, which must be empty (not 0) when unavailable.
	_check(csv_lines[1].ends_with(","), "csv unavailable trailing gpu_frame_time_ms is empty cell")

	var raw_samples_csv: String = ExporterScript.samples_to_csv(monitor.get_window_samples_ms())
	_check(
		raw_samples_csv.begins_with("sample_index,frame_time_ms,instantaneous_fps\n0,16.000000,"),
		"samples_to_csv formats index, ms, and fps"
	)

	# Formula injection guard check via crafted snapshot
	var crafted: Dictionary = monitor.get_snapshot()
	crafted["environment"]["video_adapter_name"] = "=CMD|'/C calc'!A0"
	var safe_csv: String = ExporterScript.snapshot_to_csv(crafted)
	_check(safe_csv.contains("'=CMD"), "csv escapes leading '=' formula injection")

	var json_path: String = "user://test_perf_export.json"
	var csv_path: String = "user://test_perf_export.csv"
	_check(monitor.save_json(json_path, true) == OK, "save_json to user:// succeeds")
	_check(monitor.save_csv(csv_path) == OK, "save_csv to user:// succeeds")
	_check(FileAccess.file_exists(json_path), "saved json file exists")
	_check(FileAccess.file_exists(csv_path), "saved csv file exists")
	DirAccess.remove_absolute(ProjectSettings.globalize_path(json_path))
	DirAccess.remove_absolute(ProjectSettings.globalize_path(csv_path))
	monitor.free()


func _test_scene_tree_lifecycle_and_overlay() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.autostart = false
	monitor.window_size = 32
	monitor.enable_viewport_gpu_timing = true

	var overlay: CanvasLayer = OverlayScript.new()
	overlay.set_monitor(monitor)

	root.add_child(monitor)
	root.add_child(overlay)

	await process_frame
	await process_frame
	_check(not monitor.is_running(), "lifecycle: autostart=false stays stopped")
	_check(monitor.get_sample_count() == 0, "lifecycle: zero samples recorded while stopped")
	_check(
		overlay.get_overlay_text().contains("no samples recorded"),
		"overlay shows empty-window message before start"
	)

	monitor.start()
	_check(monitor.is_running(), "lifecycle: start() sets running=true")
	await process_frame
	await process_frame
	await process_frame
	var recorded_after_start: int = monitor.get_sample_count()
	_check(recorded_after_start >= 2, "lifecycle: live frames recorded after start()")

	overlay.refresh_now()
	var hud_text: String = overlay.get_overlay_text()
	_check(hud_text.contains("CPU FPS (measured):"), "overlay renders measured CPU FPS")
	_check(
		hud_text.contains("Hardware GPU Frame: unavailable"),
		"overlay explicitly marks unavailable hardware GPU timing"
	)

	var snap: Dictionary = monitor.get_snapshot()
	var env: Dictionary = snap["environment"]
	if DisplayServer.get_name() == "headless":
		_check(bool(env["is_headless_or_dummy"]), "headless detected accurately")
		_check(
			not bool(snap["engine_metrics"]["rendering"]["available"]),
			"headless rendering stats marked unavailable"
		)
		_check(
			snap["engine_metrics"]["rendering"]["total_draw_calls_in_frame"] == null,
			"headless draw calls null (not fabricated 0)"
		)
	else:
		_check(not bool(env["is_headless_or_dummy"]), "windowed/Xvfb non-dummy detected")
		_check(
			bool(snap["engine_metrics"]["rendering"]["available"]),
			"windowed/Xvfb rendering stats available"
		)
		if bool(env["is_software_renderer"]):
			_check(
				(
					not bool(snap["gpu_metrics"]["available"])
					and snap["gpu_metrics"]["gpu_frame_time_ms"] == null
				),
				"software rasterizer never impersonates hardware GPU frame time"
			)

	monitor.stop()
	var count_at_stop: int = monitor.get_sample_count()
	await process_frame
	await process_frame
	_check(monitor.get_sample_count() == count_at_stop, "lifecycle: stop() halts frame recording")

	monitor.reset()
	_check(monitor.get_sample_count() == 0, "lifecycle: reset() clears window samples")
	_check(monitor.get_total_frames_recorded() == 0, "lifecycle: reset() clears total count")
	_check(monitor.window_size == 32, "lifecycle: reset() preserves window_size")

	overlay.queue_free()
	monitor.queue_free()
	await process_frame
	await process_frame
	_check(
		int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)) == 0,
		"cleanup: zero orphan nodes after freeing monitor and overlay"
	)
