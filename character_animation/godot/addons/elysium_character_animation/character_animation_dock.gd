@tool
class_name ElysiumCharacterAnimationDock
extends VBoxContainer

var auto_executed_on_startup := false

var _undo_redo: Object = null
var _skel_validator := ElysiumSkeletonValidator.new()
var _anim_inspector := ElysiumAnimationInspector.new()
var _retarget_assistant := ElysiumRetargetingAssistant.new()
var _bound_customizer: ElysiumMorphCustomizer = null
var _retarget_overrides := {}
var _last_report := {}

var _tabs: TabContainer = null
var _skel_summary: RichTextLabel = null
var _anim_summary: RichTextLabel = null
var _retarget_summary: RichTextLabel = null
var _morph_summary: RichTextLabel = null


func _ready() -> void:
	name = "CharacterAnimationDock"
	custom_minimum_size = Vector2(560.0, 250.0)
	_build_tabs()


func set_undo_redo(undo_redo_mgr: Object) -> void:
	_undo_redo = undo_redo_mgr


func get_retarget_overrides() -> Dictionary:
	return _retarget_overrides.duplicate(true)


func get_last_report() -> Dictionary:
	return _last_report.duplicate(true)


func inspect_skeleton_node(
	skeleton: Skeleton3D, meshes: Array[MeshInstance3D] = [], require_humanoid: bool = false
) -> Dictionary:
	var rep := _skel_validator.validate_character_rig(skeleton, meshes, require_humanoid)
	_last_report = {"section": "skeleton", "report": rep}
	if _skel_summary != null:
		_skel_summary.text = (
			"[b]Skeleton Audit:[/b] valid=%s | bones=%d | humanoid=%d | errors=%d | warnings=%d"
			% [
				str(rep["valid"]),
				int(rep["bone_count"]),
				int(rep["humanoid_mapped_count"]),
				int(rep["error_count"]),
				int(rep["warning_count"]),
			]
		)
	return rep


func inspect_animation_setup(
	player: AnimationPlayer, anim_tree: AnimationTree = null, profile_name: String = "standard"
) -> Dictionary:
	var refs: Array[String] = []
	var tree_rep := {}
	if anim_tree != null:
		tree_rep = _anim_inspector.validate_animation_tree(anim_tree)
		for r in tree_rep.get("referenced_clips", []):
			refs.append(str(r))
	var player_rep := _anim_inspector.inspect_and_validate_player(player, profile_name, refs)
	_last_report = {"section": "animation", "player": player_rep, "tree": tree_rep}
	if _anim_summary != null:
		_anim_summary.text = (
			"[b]Animation Audit (%s):[/b] valid=%s | clips=%d | errors=%d | warnings=%d"
			% [
				profile_name,
				str(player_rep["valid"]),
				int(player_rep["clip_count"]),
				int(player_rep["error_count"]),
				int(player_rep["warning_count"]),
			]
		)
	return _last_report


func preview_retargeting(source_skel: Skeleton3D, target_skel: Skeleton3D) -> Dictionary:
	var compat := _retarget_assistant.analyze_compatibility(
		source_skel, target_skel, _retarget_overrides
	)
	_last_report = {"section": "retargeting", "compatibility": compat}
	if _retarget_summary != null:
		_retarget_summary.text = (
			"[b]Retargeting Compatibility:[/b] compatible=%s | mapped=%d | humanoid=%.0f%%"
			% [
				str(compat.get("compatible", false)),
				int(compat.get("mapped_bone_count", 0)),
				float(compat.get("core_humanoid_coverage", 0.0)) * 100.0,
			]
		)
	return compat


func set_bone_override_with_undo(source_bone: String, target_bone: String) -> bool:
	if source_bone.is_empty():
		return false
	var prev_val: Variant = _retarget_overrides.get(source_bone, null)
	if _undo_redo != null and _undo_redo.has_method("create_action"):
		_undo_redo.call("create_action", "Set Retarget Bone Override")
		_undo_redo.call("add_do_method", self, "_apply_bone_override_raw", source_bone, target_bone)
		_undo_redo.call("add_undo_method", self, "_apply_bone_override_raw", source_bone, prev_val)
		_undo_redo.call("commit_action")
		return true
	_apply_bone_override_raw(source_bone, target_bone)
	return true


func bind_morph_customizer(customizer: ElysiumMorphCustomizer) -> void:
	_bound_customizer = customizer
	_refresh_morph_label()


func set_morph_with_undo(morph_name: String, new_value: float) -> bool:
	if _bound_customizer == null:
		return false
	var prev_value := _bound_customizer.get_morph_value(morph_name)
	if _undo_redo != null and _undo_redo.has_method("create_action"):
		_undo_redo.call("create_action", "Adjust Character Morph " + morph_name)
		_undo_redo.call("add_do_method", self, "_apply_morph_raw", morph_name, new_value)
		_undo_redo.call("add_undo_method", self, "_apply_morph_raw", morph_name, prev_value)
		_undo_redo.call("commit_action")
		return true
	_apply_morph_raw(morph_name, new_value)
	return true


func export_last_report_json(global_path: String) -> bool:
	var clean := global_path.strip_edges().replace("\\", "/")
	if clean.is_empty() or clean.contains("..") or _is_path_symlink(clean):
		return false
	var base := clean.get_base_dir()
	if not base.is_empty() and not DirAccess.dir_exists_absolute(base):
		DirAccess.make_dir_recursive_absolute(base)
	var wf := FileAccess.open(clean, FileAccess.WRITE)
	if wf == null:
		return false
	wf.store_string(JSON.stringify(_last_report, "  ", true))
	wf.close()
	return true


static func _is_path_symlink(global_path: String) -> bool:
	var parent_dir := global_path.get_base_dir()
	var leaf := global_path.get_file()
	if parent_dir.is_empty() or leaf.is_empty():
		return false
	var pda := DirAccess.open(parent_dir)
	return pda != null and pda.is_link(leaf)


func _apply_bone_override_raw(source_bone: String, target_bone: Variant) -> void:
	if target_bone == null or str(target_bone).is_empty():
		_retarget_overrides.erase(source_bone)
	else:
		_retarget_overrides[source_bone] = str(target_bone)


func _apply_morph_raw(morph_name: String, val: float) -> void:
	if _bound_customizer != null:
		_bound_customizer.set_morph_value(morph_name, val, false)
		_refresh_morph_label()


func _refresh_morph_label() -> void:
	if _morph_summary == null or _bound_customizer == null:
		return
	var val_rep := _bound_customizer.validate_current_combination()
	_morph_summary.text = (
		"[b]Morph Customizer:[/b] morphs=%d | total_abs=%.2f | valid=%s"
		% [
			_bound_customizer.list_morph_names().size(),
			float(val_rep["total_abs_sum"]),
			str(val_rep["valid"]),
		]
	)


func _build_tabs() -> void:
	var title := Label.new()
	title.text = "Elysium Character & Animation Toolkit [Non-Destructive Inspector]"
	add_child(title)

	_tabs = TabContainer.new()
	_tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL

	_skel_summary = _make_tab_label(
		"Skeleton & Skin", "Select a Skeleton3D to validate hierarchy, rests & weights."
	)
	_anim_summary = _make_tab_label(
		"Animation Audit", "Inspect AnimationPlayer libraries & AnimationTree graphs."
	)
	_retarget_summary = _make_tab_label(
		"Retargeting", "Analyze humanoid mappings & set Undo-backed bone overrides."
	)
	_morph_summary = _make_tab_label(
		"Morph & Presets", "Preview BlendShape sliders, symmetry & preset exports."
	)
	add_child(_tabs)


func _make_tab_label(tab_title: String, placeholder: String) -> RichTextLabel:
	var rtl := RichTextLabel.new()
	rtl.name = tab_title
	rtl.bbcode_enabled = true
	rtl.text = placeholder
	_tabs.add_child(rtl)
	return rtl
