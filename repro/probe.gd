extends SceneTree
## Standalone observation tool, not a proof of a leak.

const TEXTURE_COUNT := 12
const TIMEOUT_MS := 30000

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	var cycles := 60
	var batch_size := 12
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--cycles="):
			cycles = clampi(int(arg.get_slice("=", 1)), 1, 1000)
		elif arg.begins_with("--batch-size="):
			batch_size = clampi(int(arg.get_slice("=", 1)), 1, TEXTURE_COUNT)
	print("Engine: ", Engine.get_version_info())
	print("Cycles: ", cycles, "; batch size: ", batch_size)
	var paths: Array[String] = []
	for i in range(TEXTURE_COUNT):
		var path := "res://textures/texture_%02d.svg" % i
		if not ResourceLoader.exists(path, "Texture2D"):
			push_error("Missing imported texture: " + path + ". Run editor import first.")
			quit(2)
			return
		paths.append(path)
	var completed := 0
	var failures := 0
	var cached_observations := 0
	for cycle in range(cycles):
		for start in range(0, TEXTURE_COUNT, batch_size):
			var pending: Array[String] = []
			var retrieved: Array[String] = []
			for i in range(start, mini(start + batch_size, TEXTURE_COUNT)):
				var path := paths[i]
				var err := ResourceLoader.load_threaded_request(path, "Texture2D", false, ResourceLoader.CACHE_MODE_REUSE)
				if err == OK:
					pending.append(path)
				else:
					failures += 1
					push_warning("Request failed: %s (%d)" % [path, err])
			var deadline := Time.get_ticks_msec() + TIMEOUT_MS
			while not pending.is_empty():
				for i in range(pending.size() - 1, -1, -1):
					var path := pending[i]
					var status := ResourceLoader.load_threaded_get_status(path)
					if status == ResourceLoader.THREAD_LOAD_IN_PROGRESS:
						continue
					if status == ResourceLoader.THREAD_LOAD_LOADED:
						var resource: Resource = ResourceLoader.load_threaded_get(path)
						if resource != null:
							completed += 1
							retrieved.append(path)
						else:
							failures += 1
						resource = null
					else:
						failures += 1
						# Drain a failed request if it still has a valid loading token.
						if status == ResourceLoader.THREAD_LOAD_FAILED:
							var failed_resource: Resource = ResourceLoader.load_threaded_get(path)
							failed_resource = null
						push_warning("Load failed: %s (status %d)" % [path, status])
					pending.remove_at(i)
				if Time.get_ticks_msec() > deadline and not pending.is_empty():
					push_error("Timeout with outstanding requests; this run is inconclusive.")
					quit(2)
					return
				if not pending.is_empty():
					await process_frame
			await process_frame
			for path in retrieved:
				if ResourceLoader.has_cached(path):
					cached_observations += 1
		if (cycle + 1) % 10 == 0:
			print("Completed cycle ", cycle + 1)
	print("Successful request/get pairs: ", completed)
	print("Failures: ", failures)
	print("Cache-retention observations (NOT a leak count): ", cached_observations)
	print("Inspect engine shutdown diagnostics separately.")
	quit(0 if failures == 0 else 1)
