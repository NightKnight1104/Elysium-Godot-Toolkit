extends SceneTree
## Deterministic GDScript unit and SceneTree integration test suite for
## Elysium Performance Monitor.

const RingBufferScript = preload("res://addons/elysium_perf_monitor/perf_ring_buffer.gd")
const MonitorScript = preload("res://addons/elysium_perf_monitor/perf_monitor.gd")
const ExporterScript = preload("res://addons/elysium_perf_monitor/perf_exporter.gd")
const OverlayScript = preload("res://addons/elysium_perf_monitor/perf_overlay.gd")

const EPSILON: float = 1e-4

var _passed: int = 0
var _failed: int = 0
var _expected_renderer: String = ""


func _initialize() -> void:
	_parse_args()
	_run_all.call_deferred()


func _parse_args() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--expect-renderer="):
			_expected_renderer = arg.substr("--expect-renderer=".length()).strip_edges()


func _run_all() -> void:
	print(
		"Running Elysium Performance Monitor tests on ", Engine.get_version_info().get("string", "")
	)
	_test_empty_window()
	_test_known_statistics_and_percentiles()
	_test_percentile_edge_cases()
	_test_ring_buffer_wraparound_and_resize()
	_test_slow_frame_thresholds_and_epochs()
	_test_sorted_window_counts_match_linear_counts()
	_test_error_handling_and_invalid_inputs()
	_test_csv_and_json_export()
	await _test_scene_tree_lifecycle_and_renderer_match()
	await _test_monotonic_timing_time_scale_delay_and_pause()
	await _test_viewport_gpu_timing_lifecycle_and_multi_instance()
	await _test_viewport_timings_never_report_placeholder_zero()
	await _test_pause_flag_effective_with_default_process_mode()
	await _test_overlay_freed_monitor_safety()

	Engine.time_scale = 1.0
	paused = false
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
	var interval: Dictionary = snap["frame_interval_metrics"]
	var sim: Dictionary = snap["simulation_metrics"]
	_check(interval["source"] == "monotonic_ticks_usec", "empty: interval source is monotonic")
	_check(interval["has_samples"] == false, "empty: has_samples is false")
	_check(interval["current_fps"] == null, "empty: current_fps is null (not 0)")
	_check(interval["average_fps"] == null, "empty: average_fps is null (not 0)")
	_check(interval["current_frame_time_ms"] == null, "empty: current_frame_time_ms is null")
	_check(interval["average_frame_time_ms"] == null, "empty: average_frame_time_ms is null")
	_check(interval["min_frame_time_ms"] == null, "empty: min_frame_time_ms is null")
	_check(interval["max_frame_time_ms"] == null, "empty: max_frame_time_ms is null")
	_check(interval["p50_frame_time_ms"] == null, "empty: p50_frame_time_ms is null")
	_check(interval["p95_frame_time_ms"] == null, "empty: p95_frame_time_ms is null")
	_check(interval["p99_frame_time_ms"] == null, "empty: p99_frame_time_ms is null")
	_check(sim["last_simulation_delta_ms"] == null, "empty: last_simulation_delta_ms is null")
	_check_near(sim["cumulative_simulation_time_sec"], 0.0, "empty: cumulative sim time 0")
	_check(monitor.get_percentile_ms(50.0) == null, "empty: get_percentile_ms returns null")
	monitor.free()


func _test_known_statistics_and_percentiles() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.set_window_size(100)
	for v in [10.0, 20.0, 30.0, 40.0, 50.0]:
		_check(monitor.record_frame_time_ms(v), "record sample %.1f" % v)

	var interval: Dictionary = monitor.get_snapshot()["frame_interval_metrics"]
	_check(interval["has_samples"] == true, "known5: has_samples true")
	_check_near(interval["current_frame_time_ms"], 50.0, "known5: current_frame_time_ms")
	_check_near(interval["average_frame_time_ms"], 30.0, "known5: average_frame_time_ms")
	_check_near(interval["min_frame_time_ms"], 10.0, "known5: min_frame_time_ms")
	_check_near(interval["max_frame_time_ms"], 50.0, "known5: max_frame_time_ms")
	_check_near(interval["p50_frame_time_ms"], 30.0, "known5: p50")
	_check_near(interval["p95_frame_time_ms"], 48.0, "known5: p95")
	_check_near(interval["p99_frame_time_ms"], 49.6, "known5: p99")
	_check_near(interval["current_fps"], 20.0, "known5: current_fps")
	_check_near(interval["average_fps"], 1000.0 / 30.0, "known5: harmonic average_fps")

	# 100-frame spike distribution: 95x 16ms, 4x 25ms, 1x 50ms -> mean = 16.70ms
	monitor.reset()
	for _i in range(95):
		monitor.record_frame_time_ms(16.0)
	for _i in range(4):
		monitor.record_frame_time_ms(25.0)
	monitor.record_frame_time_ms(50.0)

	var spike_snap: Dictionary = monitor.get_snapshot()
	var spike_int: Dictionary = spike_snap["frame_interval_metrics"]
	_check_near(spike_int["average_frame_time_ms"], 16.7, "spike100: mean 16.7ms")
	_check_near(spike_int["p50_frame_time_ms"], 16.0, "spike100: p50 16.0ms")
	_check_near(spike_int["p95_frame_time_ms"], 16.45, "spike100: p95 16.45ms")
	_check_near(spike_int["p99_frame_time_ms"], 25.25, "spike100: p99 25.25ms")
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


func _test_slow_frame_thresholds_and_epochs() -> void:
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
	# Cumulative across all 6 samples in epoch 2: >10ms has 3 (25, 15, 12), >20ms has 1 (25).
	var slow_initial: Dictionary = monitor.get_snapshot()["slow_frames"]
	_check(slow_initial["window_counts"] == [1, 0], "slow window evicted old spikes -> [1, 0]")
	_check(slow_initial["window_frames_evaluated"] == 4, "slow window_frames_evaluated == 4")
	_check(slow_initial["cumulative_counts"] == [3, 1], "slow cumulative retained -> [3, 1]")
	_check(slow_initial["cumulative_frames_evaluated"] == 6, "slow cumulative_frames == 6")
	_check(slow_initial["threshold_epoch"] == 2, "threshold_epoch incremented to 2")

	# Re-assigning the exact same threshold values (even unsorted) must NOT reset cumulative stats.
	_check(
		monitor.set_slow_frame_thresholds_ms(PackedFloat64Array([20.0, 10.0])),
		"identical thresholds accepted as no-op"
	)
	var slow_same: Dictionary = monitor.get_snapshot()["slow_frames"]
	_check(slow_same["cumulative_counts"] == [3, 1], "identical thresholds keep cumulative counts")
	_check(slow_same["cumulative_frames_evaluated"] == 6, "identical thresholds keep frame count")
	_check(slow_same["threshold_epoch"] == 2, "identical thresholds keep epoch 2")

	# Changing thresholds starts a clean forward-only cumulative epoch at 0 without fabricating
	# partial history from evicted samples, while window_counts immediately reflects the buffer.
	_check(
		monitor.set_slow_frame_thresholds_ms(PackedFloat64Array([11.0, 25.0])),
		"modified thresholds start new epoch"
	)
	var slow_new_epoch: Dictionary = monitor.get_snapshot()["slow_frames"]
	_check(slow_new_epoch["threshold_epoch"] == 3, "threshold_epoch incremented to 3")
	_check(slow_new_epoch["window_counts"] == [1, 0], "window_counts re-evaluated immediately")
	_check(slow_new_epoch["cumulative_counts"] == [0, 0], "new epoch starts cumulative at [0, 0]")
	_check(
		slow_new_epoch["cumulative_frames_evaluated"] == 0,
		"new epoch starts cumulative_frames_evaluated at 0"
	)
	_check(monitor.get_total_frames_recorded() == 6, "total_frames_recorded preserved across epoch")

	monitor.record_frame_time_ms(30.0)
	var slow_after_push: Dictionary = monitor.get_snapshot()["slow_frames"]
	_check(slow_after_push["cumulative_counts"] == [1, 1], "new epoch counts subsequent slow frame")
	_check(slow_after_push["cumulative_frames_evaluated"] == 1, "new epoch evaluated 1 frame")
	_check(monitor.get_total_frames_recorded() == 7, "total_frames_recorded incremented to 7")
	monitor.free()


func _test_sorted_window_counts_match_linear_counts() -> void:
	# Review optimization (PR #4): binary-search window counts must equal the
	# linear count, including samples exactly on a threshold and wrapped buffers.
	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = 404
	var thresholds: PackedFloat64Array = [8.0, 16.6667, 33.3333, 50.0]
	for cap in [1, 7, 300]:
		var rb: RefCounted = RingBufferScript.new(cap)
		var empty_counts: Array = rb.compute_summary(thresholds)["window_counts"]
		_check(empty_counts == [0, 0, 0, 0], "sorted counts: empty buffer gives zeros")
		for i in range(cap * 3 + 2):
			var v: float = thresholds[i % 4] if i % 5 == 0 else rng.randf_range(0.0, 60.0)
			rb.push_sample_ms(v)
			var counts: Array = rb.compute_summary(thresholds)["window_counts"]
			for t in range(thresholds.size()):
				_check(
					int(counts[t]) == rb.count_above_threshold_ms(thresholds[t]),
					"sorted counts: cap %d step %d threshold %d" % [cap, i, t]
				)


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
	_check(parsed_dict["schema_version"] == 2, "json schema_version == 2")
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
	_check(csv_lines[1].ends_with(","), "csv unavailable trailing gpu_frame_time_ms is empty cell")

	var raw_samples_csv: String = ExporterScript.samples_to_csv(monitor.get_window_samples_ms())
	_check(
		raw_samples_csv.begins_with("sample_index,frame_time_ms,instantaneous_fps\n0,16.000000,"),
		"samples_to_csv formats index, ms, and fps"
	)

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


func _test_scene_tree_lifecycle_and_renderer_match() -> void:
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
	# Tick 1 establishes the monotonic anchor; ticks 2..4 record intervals.
	await process_frame
	_check(monitor.get_sample_count() == 0, "lifecycle: first process tick anchors without sample")
	await process_frame
	await process_frame
	await process_frame
	_check(monitor.get_sample_count() == 3, "lifecycle: 3 intervals recorded across 4 ticks")

	overlay.refresh_now()
	var hud_text: String = overlay.get_overlay_text()
	_check(hud_text.contains("Wall FPS (monotonic):"), "overlay renders monotonic Wall FPS")
	_check(hud_text.contains("Sim Delta:"), "overlay renders separated Sim Delta & CPU Step")
	_check(
		hud_text.contains("Hardware GPU Frame: unavailable"),
		"overlay explicitly marks unavailable hardware GPU timing"
	)

	var snap: Dictionary = monitor.get_snapshot()
	var env: Dictionary = snap["environment"]
	if not _expected_renderer.is_empty():
		_check(
			str(env["rendering_method"]) == _expected_renderer,
			(
				"renderer match: expected '%s', got '%s'"
				% [_expected_renderer, str(env["rendering_method"])]
			)
		)
		if _expected_renderer == "forward_plus":
			_check(
				(
					str(env["rendering_driver"]) != "opengl3"
					and str(env["rendering_driver"]) != "dummy"
				),
				(
					"forward_plus did not fall back to opengl3/dummy (driver=%s)"
					% str(env["rendering_driver"])
				)
			)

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


func _test_monotonic_timing_time_scale_delay_and_pause() -> void:
	var monitor: Node = MonitorScript.new()
	monitor.window_size = 32
	root.add_child(monitor)

	# Alter Engine.time_scale drastically (0.2x) and inject real 12 ms delays per frame.
	Engine.time_scale = 0.2
	await process_frame  # Anchor tick
	for _i in range(4):
		OS.delay_usec(12000)
		await process_frame

	var snap: Dictionary = monitor.get_snapshot()
	var interval: Dictionary = snap["frame_interval_metrics"]
	var sim: Dictionary = snap["simulation_metrics"]
	var cpu_proc: Dictionary = snap["engine_metrics"]["cpu_processing"]

	_check(monitor.get_sample_count() == 4, "monotonic: recorded 4 delayed intervals")
	_check(
		float(interval["min_frame_time_ms"]) >= 11.0,
		(
			"monotonic: min_frame_time_ms (%.2f) reflects >=12ms real wall stall despite time_scale=0.2"
			% float(interval["min_frame_time_ms"])
		)
	)
	_check_near(float(sim["engine_time_scale"]), 0.2, "sim: engine_time_scale recorded as 0.2")
	_check(sim["last_simulation_delta_ms"] != null, "sim: last_simulation_delta_ms populated")
	_check(
		float(sim["last_simulation_delta_ms"]) < float(interval["current_frame_time_ms"]) * 0.6,
		(
			"sim: scaled simulation delta (%.2f ms) separated from real wall interval (%.2f ms)"
			% [float(sim["last_simulation_delta_ms"]), float(interval["current_frame_time_ms"])]
		)
	)
	_check(cpu_proc["process_step_ms"] != null, "engine: cpu_processing.process_step_ms populated")

	# Verify stop() -> 40ms wait -> start() never records the stopped gap as a slow frame.
	Engine.time_scale = 1.0
	monitor.stop()
	monitor.reset()
	OS.delay_usec(40000)
	monitor.start()
	await process_frame  # Anchor tick after restart
	OS.delay_usec(3000)
	await process_frame
	var post_stop_max: float = float(
		monitor.get_snapshot()["frame_interval_metrics"]["max_frame_time_ms"]
	)
	_check(
		post_stop_max < 30.0,
		"stop/start gap excluded from recorded intervals (max=%.2f ms)" % post_stop_max
	)

	# Verify SceneTree.paused = true -> 45ms wait -> paused = false excludes pause duration,
	# even when monitor uses PROCESS_MODE_ALWAYS with pause_when_tree_paused = true.
	monitor.process_mode = Node.PROCESS_MODE_ALWAYS
	monitor.pause_when_tree_paused = true
	monitor.reset()
	await process_frame  # Anchor tick
	OS.delay_usec(3000)
	await process_frame
	_check(monitor.get_sample_count() == 1, "pause test: 1 sample before pause")

	paused = true
	OS.delay_usec(45000)
	await process_frame
	await process_frame
	_check(monitor.get_sample_count() == 1, "pause test: no samples recorded while paused")

	paused = false
	await process_frame  # Re-anchor tick after unpause
	OS.delay_usec(3000)
	await process_frame
	_check(monitor.get_sample_count() == 2, "pause test: resumed recording after unpause")
	var post_pause_max: float = float(
		monitor.get_snapshot()["frame_interval_metrics"]["max_frame_time_ms"]
	)
	_check(
		post_pause_max < 30.0,
		"pause duration excluded from recorded intervals (max=%.2f ms)" % post_pause_max
	)

	monitor.queue_free()
	await process_frame


func _test_viewport_gpu_timing_lifecycle_and_multi_instance() -> void:
	var vp_rid: RID = root.get_viewport_rid()
	var is_headless: bool = DisplayServer.get_name() == "headless"
	var expected_unit: int = 0 if is_headless else 1

	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == 0, "vp_refcount: starts at 0"
	)

	var mon_a: Node = MonitorScript.new()
	mon_a.autostart = false
	mon_a.enable_viewport_gpu_timing = true

	var mon_b: Node = MonitorScript.new()
	mon_b.autostart = false
	mon_b.enable_viewport_gpu_timing = true

	root.add_child(mon_a)
	root.add_child(mon_b)
	await process_frame

	# Stopped monitors must NOT enable viewport timing on _ready().
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == 0,
		"vp_refcount: autostart=false keeps viewport timing disabled while stopped"
	)

	mon_a.start()
	mon_a.start()  # Idempotent repeat start() must not double-increment.
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == expected_unit,
		"vp_refcount: mon_a start claims 1 ref (idempotent)"
	)

	mon_b.start()
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == expected_unit * 2,
		"vp_refcount: mon_a + mon_b hold 2 independent claims"
	)

	# Stopping mon_b must leave mon_a's viewport measurement active.
	mon_b.stop()
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == expected_unit,
		"vp_refcount: mon_b.stop() decrements without disabling mon_a"
	)

	# Removing running mon_a from SceneTree releases claim; re-adding restores it.
	root.remove_child(mon_a)
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == 0,
		"vp_refcount: removing mon_a from SceneTree releases claim"
	)
	root.add_child(mon_a)
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == expected_unit,
		"vp_refcount: re-adding running mon_a restores claim"
	)

	# Toggling enable_viewport_gpu_timing while running updates claim immediately.
	mon_a.enable_viewport_gpu_timing = false
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == 0,
		"vp_refcount: disabling property releases claim"
	)
	mon_a.enable_viewport_gpu_timing = true
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == expected_unit,
		"vp_refcount: re-enabling property restores claim"
	)

	# Stopping mon_a releases claim; restarting and freeing directly releases via PREDELETE.
	mon_a.stop()
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == 0,
		"vp_refcount: mon_a.stop() releases final claim"
	)
	mon_a.start()
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == expected_unit,
		"vp_refcount: mon_a restart claims again"
	)
	mon_a.free()
	mon_b.free()
	_check(
		MonitorScript.get_active_viewport_timing_refcount(vp_rid) == 0,
		"vp_refcount: freeing monitors leaves refcount strictly 0"
	)


func _test_viewport_timings_never_report_placeholder_zero() -> void:
	# Review regression (PR #4): RenderingServer returns 0.0 until the first
	# timestamps are read back, and gl_compatibility never measures viewports.
	# Neither may surface as a measured 0.0 ms value.
	var mon: Node = MonitorScript.new()
	mon.enable_viewport_gpu_timing = true
	root.add_child(mon)
	var snap: Dictionary = mon.get_snapshot()
	var is_headless: bool = bool(snap["environment"]["is_headless_or_dummy"])
	var method: String = str(snap["environment"]["rendering_method"])
	if not is_headless and method != "gl_compatibility":
		_check(
			str(snap["gpu_metrics"]["reason"]) == "viewport_timing_warming_up",
			"vp_zero: freshly enabled measurement reports warming_up"
		)
	for _i in range(8):
		await process_frame
		snap = mon.get_snapshot()
		var cpu_ms: Variant = snap["engine_metrics"]["cpu_processing"]["viewport_render_cpu_ms"]
		var gpu: Dictionary = snap["gpu_metrics"]
		for value in [cpu_ms, gpu["gpu_frame_time_ms"], gpu["software_rasterizer_frame_time_ms"]]:
			_check(value == null or float(value) > 0.0, "vp_zero: timing is null or > 0")
		if method == "gl_compatibility":
			_check(cpu_ms == null, "vp_zero: gl_compatibility viewport cpu time is null")
	mon.free()


func _test_pause_flag_effective_with_default_process_mode() -> void:
	# Review regression (PR #4): with the default process mode, Godot skipped
	# `_process` while paused, so pause_when_tree_paused = false recorded nothing.
	var keep: Node = MonitorScript.new()
	keep.pause_when_tree_paused = false
	var skip: Node = MonitorScript.new()
	root.add_child(keep)
	root.add_child(skip)
	_check(keep.process_mode == Node.PROCESS_MODE_ALWAYS, "pause flag: default ALWAYS")
	await process_frame
	await process_frame
	var keep_before: int = keep.get_total_frames_recorded()
	var skip_before: int = skip.get_total_frames_recorded()
	paused = true
	for _i in range(6):
		await process_frame
	paused = false
	_check(
		keep.get_total_frames_recorded() - keep_before >= 4,
		"pause flag: false keeps recording while the tree is paused"
	)
	_check(
		skip.get_total_frames_recorded() == skip_before,
		"pause flag: true records nothing while the tree is paused"
	)
	keep.free()
	skip.free()


func _test_overlay_freed_monitor_safety() -> void:
	var overlay: CanvasLayer = OverlayScript.new()
	overlay.refresh_interval_sec = 0.05
	var temp_mon: Node = MonitorScript.new()
	temp_mon.record_frame_time_ms(16.0)

	root.add_child(temp_mon)
	root.add_child(overlay)
	overlay.set_monitor(temp_mon)
	await process_frame
	_check(
		overlay.get_overlay_text().contains("Wall FPS (monotonic):"),
		"overlay_freed: bound monitor renders metrics"
	)

	# Immediately free monitor while overlay stays alive and refreshes.
	temp_mon.free()
	_check(overlay.get_monitor() == null, "overlay_freed: get_monitor() safely returns null")
	OS.delay_usec(60000)
	await process_frame
	overlay.refresh_now()
	_check(
		overlay.get_overlay_text().contains("no monitor bound"),
		"overlay_freed: refresh after monitor.free() falls back cleanly without error"
	)

	# Also verify deferred queue_free() across frames.
	var queued_mon: Node = MonitorScript.new()
	queued_mon.record_frame_time_ms(12.0)
	root.add_child(queued_mon)
	overlay.set_monitor(queued_mon)
	overlay.refresh_now()
	_check(overlay.get_monitor() == queued_mon, "overlay_freed: rebound to second monitor")
	queued_mon.queue_free()
	await process_frame
	await process_frame
	overlay.refresh_now()
	_check(
		overlay.get_monitor() == null and overlay.get_overlay_text().contains("no monitor bound"),
		"overlay_freed: queue_free() handled cleanly across frames"
	)

	overlay.queue_free()
	await process_frame
