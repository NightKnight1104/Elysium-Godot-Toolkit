extends SceneTree

var _failures := 0


func _initialize() -> void:
	call_deferred("_run_all")


func _run_all() -> void:
	var args := OS.get_cmdline_user_args()
	var expected_renderer := ""
	var custom_export_dir := ""
	for i in range(args.size()):
		if args[i] == "--expect-renderer" and i + 1 < args.size():
			expected_renderer = args[i + 1]
		elif args[i] == "--export-dir" and i + 1 < args.size():
			custom_export_dir = args[i + 1]

	_verify_renderer(expected_renderer)
	_test_scanner_core_and_binary_res()
	await _test_editor_audit_panel_ui(custom_export_dir)

	if _failures > 0:
		printerr("[FAIL] test_asset_pipeline_godot failed with %d error(s)." % _failures)
		quit(1)
		return
	print("[PASS] All Godot Asset Pipeline & Editor Panel tests passed.")
	quit(0)


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		_failures += 1
		printerr("ASSERTION FAILED: " + msg)


func _verify_renderer(expected: String) -> void:
	if expected.is_empty():
		return
	var actual := str(RenderingServer.get_current_rendering_method())
	_assert_true(
		actual == expected,
		(
			"Renderer mismatch: expected '%s', got '%s' (silent fallback prohibited)."
			% [expected, actual]
		)
	)


func _test_scanner_core_and_binary_res() -> void:
	# Create a temporary binary `.res` ArrayMesh in `user://` and verify native Mesh inspection
	var am := ArrayMesh.new()
	var verts := PackedVector3Array(
		[
			Vector3(0, 0, 0),
			Vector3(1, 0, 0),
			Vector3(0, 1, 0),
			Vector3(1, 0, 0),
			Vector3(1, 1, 0),
			Vector3(0, 1, 0),
		]
	)
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	am.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	var save_err := ResourceSaver.save(am, "user://temp_binary_mesh.res")
	_assert_true(save_err == OK, "ResourceSaver saves binary .res ArrayMesh")
	var loaded_res := ResourceLoader.load("user://temp_binary_mesh.res")
	_assert_true(loaded_res is ArrayMesh, "Binary .res ArrayMesh reloads cleanly")

	# Test stepped scanning + cancellation on ElysiumAssetAuditCore
	var core := ElysiumAssetAuditCore.new()
	core.begin_scan("res://demo_assets", "low_spec")
	_assert_true(core.is_running(), "Core scanner starts in running state")
	var more := core.step_scan(2)
	_assert_true(more, "Stepped batch of 2 leaves remaining demo assets")
	core.cancel_scan()
	_assert_true(
		core.was_cancelled() and not core.is_running(), "Core scanner honours cancel_scan()"
	)

	# Full sync scan under low_spec (triggers budget warning on statue_highpoly_overbudget.glb)
	var rep := core.run_full_scan_sync("res://demo_assets", "low_spec")
	var sum_d: Dictionary = rep.get("summary", {})
	_assert_true(int(sum_d.get("total_files", 0)) >= 10, "Demo scan finds >= 10 assets")
	_assert_true(int(sum_d.get("error_count", -1)) == 0, "Valid demo_assets has 0 errors")
	_assert_true(
		int(sum_d.get("warning_count", 0)) >= 2,
		"low_spec scan flags over-budget sphere, duplicate texture, and disabled normal map"
	)


func _test_editor_audit_panel_ui(custom_export_dir: String = "") -> void:
	var panel := ElysiumAssetAuditPanel.new()
	root.add_child(panel)
	await process_frame

	# Start stepped UI scan and cancel mid-flight
	panel.start_audit("res://demo_assets")
	panel.cancel_audit()
	await process_frame

	# Run full immediate UI scan and verify filters, selection, signal, and export
	var rep := panel.run_audit_immediate("res://demo_assets")
	_assert_true(rep.has("summary"), "Panel returns full audit report dictionary")
	var all_vis := panel.get_visible_asset_count()
	_assert_true(all_vis >= 10, "Panel displays all scanned demo assets")

	panel.set_category_filter("texture")
	var tex_vis := panel.get_visible_asset_count()
	_assert_true(
		tex_vis >= 3 and tex_vis < all_vis, "Category filter narrows visible assets to textures"
	)

	panel.set_category_filter("all")
	panel.set_severity_filter("warning")
	_assert_true(panel.get_visible_finding_count() >= 1, "Severity filter shows warning findings")

	panel.set_severity_filter("all")
	panel.set_category_filter("texture")
	panel.set_search_query("crate_albedo")
	_assert_true(panel.get_visible_asset_count() == 2, "Search filter matches crate_albedo + copy")

	var located_box := [""]
	panel.locate_in_filesystem_requested.connect(func(p: String) -> void: located_box[0] = p)
	var sel_uri := panel.select_first_visible_asset()
	_assert_true(sel_uri.begins_with("res://demo_assets/"), "Selecting asset populates res:// URI")
	_assert_true(panel.get_detail_summary_text().contains("SHA-256"), "Detail view renders SHA-256")
	panel.request_locate_selected()
	_assert_true(
		located_box[0] == sel_uri, "Locate in FileSystem signal emits selected res:// path"
	)

	var export_dir := (
		custom_export_dir
		if not custom_export_dir.is_empty()
		else ProjectSettings.globalize_path("user://panel_test_export")
	)
	var written := panel.export_audit_bundle(export_dir)
	_assert_true(FileAccess.file_exists(str(written["json"])), "Panel exports audit_report.json")
	_assert_true(FileAccess.file_exists(str(written["csv"])), "Panel exports findings.csv")
	_assert_true(FileAccess.file_exists(str(written["html"])), "Panel exports report.html")

	panel.queue_free()
	await process_frame
