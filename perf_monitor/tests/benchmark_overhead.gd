extends SceneTree
## Reproducible self-overhead microbenchmark for ElysiumPerfMonitor across
## multiple rolling window sizes (`60`, `300`, `1000`, `3600`).

const MonitorScript = preload("res://addons/elysium_perf_monitor/perf_monitor.gd")
const OverlayScript = preload("res://addons/elysium_perf_monitor/perf_overlay.gd")

const WINDOW_SIZES: PackedInt32Array = [60, 300, 1000, 3600]
const RECORD_ITERATIONS: int = 20000
const SNAPSHOT_ITERATIONS: int = 500


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var results: Array[Dictionary] = []
	for win_size in WINDOW_SIZES:
		var monitor: Node = MonitorScript.new()
		monitor.set_window_size(win_size)

		# Warm-fill ring buffer completely so steady-state wraparound is measured.
		for i in range(win_size * 2):
			monitor.record_frame_time_ms(14.0 + float(i % 10) * 0.8)

		var t0_rec: int = Time.get_ticks_usec()
		for i in range(RECORD_ITERATIONS):
			monitor.record_frame_time_ms(15.0 + float(i % 7) * 0.5)
		var elapsed_rec_usec: int = Time.get_ticks_usec() - t0_rec

		# Warm scratch sort buffer once before timing snapshots.
		var warm_snap: Dictionary = monitor.get_snapshot()
		var last_snap: Dictionary = warm_snap

		var t0_snap: int = Time.get_ticks_usec()
		for _i in range(SNAPSHOT_ITERATIONS):
			last_snap = monitor.get_snapshot()
		var elapsed_snap_usec: int = Time.get_ticks_usec() - t0_snap

		var t0_hud: int = Time.get_ticks_usec()
		var formatted_len: int = 0
		for _i in range(SNAPSHOT_ITERATIONS):
			formatted_len += OverlayScript.format_snapshot_text(last_snap).length()
		if formatted_len < 0:
			push_error("Unreachable negative length")
		var elapsed_hud_usec: int = Time.get_ticks_usec() - t0_hud

		var rec_usec_per_call: float = float(elapsed_rec_usec) / float(RECORD_ITERATIONS)
		var snap_usec_per_call: float = float(elapsed_snap_usec) / float(SNAPSHOT_ITERATIONS)
		var hud_usec_per_call: float = float(elapsed_hud_usec) / float(SNAPSHOT_ITERATIONS)
		# At default 4 Hz HUD refresh and 60 FPS, 1 snapshot+format occurs every 15 frames.
		var amortized_60fps_usec: float = (
			rec_usec_per_call + (snap_usec_per_call + hud_usec_per_call) / 15.0
		)

		(
			results
			. append(
				{
					"window_size": win_size,
					"record_frame_usec": snappedf(rec_usec_per_call, 0.001),
					"get_snapshot_usec": snappedf(snap_usec_per_call, 0.01),
					"overlay_format_usec": snappedf(hud_usec_per_call, 0.01),
					"amortized_frame_overhead_60fps_4hz_usec": snappedf(amortized_60fps_usec, 0.01),
				}
			)
		)
		monitor.free()

	var payload: Dictionary = {
		"engine_version": str(Engine.get_version_info().get("string", "")),
		"record_iterations": RECORD_ITERATIONS,
		"snapshot_iterations": SNAPSHOT_ITERATIONS,
		"windows": results,
	}
	print("BENCHMARK_JSON:" + JSON.stringify(payload))
	quit(0)
