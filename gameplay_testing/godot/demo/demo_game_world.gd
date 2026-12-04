@tool
class_name ElysiumDemoGameWorld
extends RefCounted

signal enemy_defeated(enemy_id: String)
signal reward_granted(reward_id: String)
signal zone_switched(next_zone: String)
signal player_died
signal player_respawned

const ALLOWED_PLAYER_TRANSITIONS := {
	"ALIVE": ["EQUIPPED", "DIALOGUE", "COMBAT", "DEAD", "PAUSED", "ALIVE"],
	"EQUIPPED": ["COMBAT", "DIALOGUE", "DEAD", "PAUSED", "ALIVE", "EQUIPPED"],
	"DIALOGUE": ["ALIVE", "EQUIPPED", "PAUSED"],
	"COMBAT": ["ALIVE", "EQUIPPED", "DEAD"],
	"DEAD": ["ALIVE"],
	"PAUSED": ["ALIVE", "EQUIPPED"],
}

var active_mutator := ""
var active_seed := 42
var host_parent: Node = null
var lifecycle := ElysiumSceneAndDeterminism.SceneLifecycleController.new()
var save_adapter: ElysiumProfileAndSaveTesting.SavegameTestAdapter = null
var event_engine: ElysiumEventAssertionEngine = null

var _state := {}
var _reward_grant_counts := {}
var _pending_npc_tasks := {}
var _intentional_leaks: Array[Node] = []


func reset_world(seed_val: int = 42) -> void:
	active_seed = seed_val
	_reward_grant_counts.clear()
	_pending_npc_tasks.clear()
	_state = {
		"zone_id": "zone_a",
		"player_state": "ALIVE",
		"prev_player_state": "ALIVE",
		"player_pos": [0.0, 0.9, 0.0],
		"attributes":
		{
			"hp": 100.0,
			"max_hp": 100.0,
			"stamina": 100.0,
			"max_stamina": 100.0,
			"attack_power": 15.0,
			"gold": 0,
			"xp": 0,
		},
		"inventory": [],
		"equipped_weapon": "",
		"storage_chest": [],
		"quests": {},
		"persistent_world_ids": [],
		"active_npc_dialogue": "",
		"pause_menu_open": false,
		"enemy_hp": {"enemy_guard_01": 40.0},
	}


func cleanup_intentional_leaks() -> void:
	for n in _intentional_leaks:
		if n != null and is_instance_valid(n):
			n.free()
	_intentional_leaks.clear()


func get_snapshot() -> Dictionary:
	var snap := _state.duplicate(true)
	snap["reward_grant_counts"] = _reward_grant_counts.duplicate(true)
	snap["pending_npc_tasks"] = _pending_npc_tasks.duplicate(true)
	snap["pause_panel_visible"] = _is_pause_panel_visible()
	return snap


func get_reward_grant_counts() -> Dictionary:
	return _reward_grant_counts.duplicate(true)


func register_all_demo_actions(
	adapter: ElysiumGameplayActionAdapter, registry: ElysiumScenarioAndContext
) -> void:
	adapter.register_action("talk_to_npc", "npcs", _act_talk_to_npc, registry)
	adapter.register_action("cancel_interaction", "npcs", _act_cancel_interaction, registry)
	adapter.register_action("accept_quest", "quests", _act_accept_quest, registry)
	adapter.register_action("gather_resource", "collectibles", _act_gather_resource, registry)
	adapter.register_action("pickup_item", "inventory", _act_pickup_item, registry)
	adapter.register_action("equip_item", "equipment", _act_equip_item, registry)
	adapter.register_action("melee_attack", "combat", _act_melee_attack, registry)
	adapter.register_action("claim_reward", "quests", _act_claim_reward, registry)
	adapter.register_action("deposit_to_container", "storage", _act_deposit, registry)
	adapter.register_action("withdraw_from_container", "storage", _act_withdraw, registry)
	adapter.register_action("open_menu", "ui_menus", _act_open_menu, registry)
	adapter.register_action("close_menu", "ui_menus", _act_close_menu, registry)
	adapter.register_action("apply_fatal_damage", "combat", _act_fatal_damage, registry)
	adapter.register_action("respawn_player", "combat", _act_respawn, registry)
	adapter.register_action("enter_portal", "world_transitions", _act_enter_portal, registry)


func move_player_to(target_pos: Array) -> Dictionary:
	if active_mutator == "unresponsive_input":
		return {"ok": true, "dropped": true}
	if target_pos.size() == 3:
		_state["player_pos"] = [float(target_pos[0]), float(target_pos[1]), float(target_pos[2])]
	_sync_scene()
	return {"ok": true}


func load_or_switch_zone(scene_path: String) -> Dictionary:
	var res := lifecycle.load_scene_into(host_parent, scene_path)
	if not bool(res.get("ok", false)):
		return res
	if active_mutator == "leaked_orphan_node":
		var leaked := Node3D.new()
		leaked.name = "IntentionalLeakedOrphan"
		_intentional_leaks.append(leaked)
	var zid := "zone_b" if scene_path.contains("zone_b") else "zone_a"
	_state["zone_id"] = zid
	_sync_scene()
	zone_switched.emit(zid)
	return res


func save_to_profile(profile_id: String, slot_id: String) -> Dictionary:
	if save_adapter == null:
		return {"ok": false, "error": "no_save_adapter"}
	var persist_slice := {
		"zone_id": _state["zone_id"],
		"player_pos": _state["player_pos"],
		"attributes": _state["attributes"],
		"inventory": _state["inventory"],
		"equipped_weapon": _state["equipped_weapon"],
		"storage_chest": _state["storage_chest"],
		"quests": _state["quests"],
		"persistent_world_ids": _state["persistent_world_ids"],
		"reward_grant_counts": _reward_grant_counts.duplicate(true),
	}
	var res := save_adapter.save_state(profile_id, slot_id, persist_slice)
	if bool(res.get("ok", false)) and active_mutator == "corrupted_save":
		var sp := str(res["path"])
		var raw := FileAccess.get_file_as_string(sp)
		var tampered := raw.replace('"gold":', '"gold": 999999, "_tamper":')
		var wf := FileAccess.open(sp, FileAccess.WRITE)
		if wf != null:
			wf.store_string(tampered)
			wf.close()
	return res


func load_from_profile(profile_id: String, slot_id: String) -> Dictionary:
	if save_adapter == null:
		return {"ok": false, "error": "no_save_adapter"}
	var res := save_adapter.load_state(profile_id, slot_id)
	if not bool(res.get("ok", false)):
		return res
	var loaded: Dictionary = res["state"]
	for k in [
		"zone_id",
		"player_pos",
		"attributes",
		"inventory",
		"equipped_weapon",
		"storage_chest",
		"quests",
		"persistent_world_ids",
	]:
		if loaded.has(k):
			_state[k] = loaded[k]
	_reward_grant_counts = (loaded.get("reward_grant_counts", {}) as Dictionary).duplicate(true)
	var target_scene := (
		"res://demo/zone_b_vault.tscn"
		if str(_state["zone_id"]) == "zone_b"
		else "res://demo/zone_a_courtyard.tscn"
	)
	load_or_switch_zone(target_scene)
	return res


func _transition_state(next_st: String) -> bool:
	var prev := str(_state["player_state"])
	if active_mutator == "invalid_state_transition" and prev == "DEAD":
		_state["prev_player_state"] = prev
		_state["player_state"] = "COMBAT"
		return false
	var allowed: Array = ALLOWED_PLAYER_TRANSITIONS.get(prev, [])
	if not allowed.has(next_st):
		return false
	_state["prev_player_state"] = prev
	_state["player_state"] = next_st
	return true


func _act_talk_to_npc(params: Dictionary, _ctx: Variant) -> Dictionary:
	var npc_id := str(params.get("npc_id", "merchant_01"))
	_state["active_npc_dialogue"] = npc_id
	_transition_state("DIALOGUE")
	return {"ok": true, "npc_id": npc_id}


func _act_cancel_interaction(_params: Dictionary, _ctx: Variant) -> Dictionary:
	_state["active_npc_dialogue"] = ""
	_transition_state("ALIVE")
	return {"ok": true}


func _act_accept_quest(params: Dictionary, _ctx: Variant) -> Dictionary:
	var qid := str(params.get("quest_id", "clear_courtyard"))
	(_state["quests"] as Dictionary)[qid] = "ACTIVE"
	_state["active_npc_dialogue"] = ""
	_transition_state("ALIVE")
	return {"ok": true}


func _act_gather_resource(params: Dictionary, _ctx: Variant) -> Dictionary:
	var item := str(params.get("item_id", "sunleaf_herb"))
	var node_id := str(params.get("resource_id", "herb_node_01"))
	var p_ids := _state["persistent_world_ids"] as Array
	if not p_ids.has(node_id):
		p_ids.append(node_id)
		(_state["inventory"] as Array).append(item)
	return {"ok": true}


func _act_pickup_item(params: Dictionary, _ctx: Variant) -> Dictionary:
	var item := str(params.get("item_id", "iron_blade"))
	var inv := _state["inventory"] as Array
	if not inv.has(item):
		inv.append(item)
	return {"ok": true}


func _act_equip_item(params: Dictionary, _ctx: Variant) -> Dictionary:
	var item := str(params.get("item_id", "iron_blade"))
	var inv := _state["inventory"] as Array
	if not inv.has(item):
		return {"ok": false, "message": "Cannot equip missing item: " + item}
	_state["equipped_weapon"] = item
	(_state["attributes"] as Dictionary)["attack_power"] = 45.0
	_transition_state("EQUIPPED")
	return {"ok": true}


func _act_melee_attack(params: Dictionary, _ctx: Variant) -> Dictionary:
	if active_mutator == "flaky_every_other_seed" and (active_seed % 2 == 1):
		return {"ok": false, "message": "Simulated seed-sensitive intermittent combat miss."}
	var target_id := str(params.get("enemy_id", "enemy_guard_01"))
	var ehp_map := _state["enemy_hp"] as Dictionary
	var cur_hp := float(ehp_map.get(target_id, 40.0))
	var atk := float((_state["attributes"] as Dictionary)["attack_power"])
	var attrs := _state["attributes"] as Dictionary
	attrs["stamina"] = maxf(float(attrs["stamina"]) - 15.0, 0.0)
	cur_hp = maxf(cur_hp - atk, 0.0)
	ehp_map[target_id] = cur_hp
	if cur_hp <= 0.0:
		var def_tag := target_id + "_defeated"
		var p_ids := _state["persistent_world_ids"] as Array
		if not p_ids.has(def_tag):
			p_ids.append(def_tag)
			attrs["xp"] = int(attrs["xp"]) + 100
			enemy_defeated.emit(target_id)
	_sync_scene()
	return {"ok": true, "remaining_enemy_hp": cur_hp}


func _act_claim_reward(params: Dictionary, _ctx: Variant) -> Dictionary:
	var reward_id := str(params.get("reward_id", "courtyard_bounty"))
	var qid := str(params.get("quest_id", "clear_courtyard"))
	var prev_cnt := int(_reward_grant_counts.get(reward_id, 0))
	var attrs := _state["attributes"] as Dictionary
	var inv := _state["inventory"] as Array

	if prev_cnt == 0:
		_reward_grant_counts[reward_id] = 1
		attrs["gold"] = int(attrs["gold"]) + 50
		if not inv.has("ancient_sigil"):
			inv.append("ancient_sigil")
		(_state["quests"] as Dictionary)[qid] = "COMPLETED"
		reward_granted.emit(reward_id)

	if active_mutator == "double_reward":
		_reward_grant_counts[reward_id] = int(_reward_grant_counts.get(reward_id, 0)) + 1
		attrs["gold"] = int(attrs["gold"]) + 50
		reward_granted.emit(reward_id)
	_sync_scene()
	return {"ok": int(_reward_grant_counts.get(reward_id, 0)) == 1}


func _act_deposit(params: Dictionary, _ctx: Variant) -> Dictionary:
	var item := str(params.get("item_id", "sunleaf_herb"))
	var inv := _state["inventory"] as Array
	var chest := _state["storage_chest"] as Array
	if not inv.has(item):
		return {"ok": false, "message": "Item not in inventory: " + item}
	if active_mutator != "item_duplication":
		inv.erase(item)
	if not chest.has(item):
		chest.append(item)
	return {"ok": true}


func _act_withdraw(params: Dictionary, _ctx: Variant) -> Dictionary:
	var item := str(params.get("item_id", "sunleaf_herb"))
	var inv := _state["inventory"] as Array
	var chest := _state["storage_chest"] as Array
	if not chest.has(item):
		return {"ok": false, "message": "Item not in chest: " + item}
	chest.erase(item)
	if active_mutator != "item_loss" and not inv.has(item):
		inv.append(item)
	return {"ok": true}


func _act_open_menu(_params: Dictionary, _ctx: Variant) -> Dictionary:
	if active_mutator == "unresponsive_input":
		return {"ok": true}
	_state["pause_menu_open"] = true
	_transition_state("PAUSED")
	_sync_scene()
	return {"ok": true}


func _act_close_menu(_params: Dictionary, _ctx: Variant) -> Dictionary:
	_state["pause_menu_open"] = false
	_transition_state("ALIVE")
	_sync_scene()
	return {"ok": true}


func _act_fatal_damage(_params: Dictionary, _ctx: Variant) -> Dictionary:
	var attrs := _state["attributes"] as Dictionary
	attrs["hp"] = 0.0
	_transition_state("DEAD")
	player_died.emit()
	_sync_scene()
	return {"ok": true}


func _act_respawn(_params: Dictionary, _ctx: Variant) -> Dictionary:
	var attrs := _state["attributes"] as Dictionary
	var ok := _transition_state("ALIVE")
	if ok:
		attrs["hp"] = float(attrs["max_hp"])
		attrs["stamina"] = float(attrs["max_stamina"])
		_state["player_pos"] = [0.0, 0.9, 0.0]
		player_respawned.emit()
	_sync_scene()
	return {"ok": ok, "message": "Respawned" if ok else "Invalid respawn state transition"}


func _act_enter_portal(params: Dictionary, _ctx: Variant) -> Dictionary:
	var target := str(params.get("scene_path", "res://demo/zone_b_vault.tscn"))
	var res := load_or_switch_zone(target)
	return {"ok": bool(res.get("ok", false)), "message": str(res.get("error", "Switched"))}


func _sync_scene() -> void:
	var sc := lifecycle.active_test_scene
	if sc != null and is_instance_valid(sc) and sc.has_method("sync_visuals_from_state"):
		sc.call("sync_visuals_from_state", _state)


func _is_pause_panel_visible() -> bool:
	var sc := lifecycle.active_test_scene
	if sc == null or not is_instance_valid(sc):
		return false
	var panel := sc.get_node_or_null("HUDLayer/GameHUD/PauseMenuPanel") as Control
	return panel != null and panel.visible
