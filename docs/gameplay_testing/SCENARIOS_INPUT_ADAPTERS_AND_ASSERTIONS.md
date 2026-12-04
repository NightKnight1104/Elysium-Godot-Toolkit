# Scenarios, Input Simulation, Action Adapters & Assertions

## 1. Programmatic GDScript Scenarios (`ScenarioBuilder`)

Build reusable scenarios and composable sub-flows directly in typed GDScript using `ElysiumScenarioAndContext.ScenarioBuilder`:

```gdscript
var registry := ElysiumScenarioAndContext.new()
registry.allow_action_id("pickup_item")
registry.allow_action_id("equip_item")

var combat_prep: Array[Dictionary] = [
    {"step_id": "loot", "type": "execute_action", "params": {"action_id": "pickup_item", "item_id": "iron_blade"}},
    {"step_id": "equip", "type": "execute_action", "params": {"action_id": "equip_item", "item_id": "iron_blade"}},
]

var doc := (
    ElysiumScenarioAndContext.ScenarioBuilder.new("knight_loadout", "Equip Knight Weapon")
    .with_tags(["combat", "smoke"])
    .with_seed(101)
    .with_timeout(10.0)
    .add_step("load", "load_scene", {"scene_path": "res://demo/zone_a_courtyard.tscn"})
    .include_subflow("prep", combat_prep)
    .add_step("verify", "assert_state", {"key": "equipped_weapon", "op": "equals", "expected": "iron_blade"})
    .build()
)
registry.register_scenario(doc, true)
```

## 2. Declarative JSON Scenarios

Declarative `.json` scenarios use schema `"1.0.0"` and strictly allowlisted step types (`load_scene`, `wait_ready`, `spawn_entity`, `move_actor`, `simulate_input`, `execute_action`, `assert_state`, `expect_event`, `save_game`, `load_game`, `compare_state`, `switch_scene`, `capture_screenshot`, `capture_diagnostics`):

```json
{
  "scenario_id": "03_inventory_storage_conservation",
  "schema_version": "1.0.0",
  "name": "Lossless Inventory <-> Storage Transfer",
  "tags": ["inventory", "storage"],
  "seed": 303,
  "timeout_sec": 10.0,
  "expected_failure": false,
  "skip_reason": "",
  "requires_process_restart": false,
  "steps": [
    {
      "step_id": "s1_load",
      "type": "load_scene",
      "params": {"scene_path": "res://demo/zone_a_courtyard.tscn"}
    },
    {
      "step_id": "s2_gather",
      "type": "execute_action",
      "depends_on": "s1_load",
      "params": {"action_id": "gather_resource", "item_id": "sunleaf_herb"}
    },
    {
      "step_id": "s3_deposit",
      "type": "execute_action",
      "depends_on": "s2_gather",
      "params": {"action_id": "deposit_to_container", "item_id": "sunleaf_herb"}
    },
    {
      "step_id": "s4_disjoint",
      "type": "assert_state",
      "params": {"key": "inventory", "op": "disjoint_sets", "other_key": "storage_chest"}
    }
  ]
}
```

> **Security Rule:** Declarative step parameters forbid raw code-execution keys (`script`, `gdscript`, `eval`, `expression`, `method_name`, `call_method`, `autoload`, `shell`). Every `execute_action` step must reference an explicitly registered `action_id`.

## 3. Registering `ElysiumGameplayActionAdapter` Handlers

`ElysiumGameplayActionAdapter` decouples scenario definitions from game internals across 13 supported gameplay domains:

- `movement`, `combat`, `inventory`, `equipment`, `storage`, `collectibles`, `progression`, `quests`, `npcs`, `companions_mounts`, `persistence`, `ui_menus`, `world_transitions`.

```gdscript
var adapter := ElysiumGameplayActionAdapter.new()
adapter.register_action(
    "deposit_to_container",
    "storage",
    func(params: Dictionary, _ctx: Variant) -> Dictionary:
        var ok := game_inventory.move_to_chest(str(params["item_id"]))
        return {"ok": ok, "message": "Deposited item"},
    registry
)
```

## 4. Input Simulation & Provenance (`ElysiumInputSimulationController`)

`ElysiumInputSimulationController` simulates:

- **Keyboard:** `press_key`, `release_key`, `tap_key` (`InputEventKey` with Shift/Ctrl modifiers)
- **Mouse:** `press_mouse_button`, `release_mouse_button`, `move_mouse`
- **Input Actions (Pipeline vs. Direct):**
  - `trigger_action_event(action, pressed, strength)` -> routes `InputEventAction` through `Viewport.push_input` + `Input.parse_input_event` (`delivery_mode = "godot_input_event"`).
  - `trigger_action_direct(action, pressed, strength)` -> calls `Input.action_press` / `Input.action_release` directly (`delivery_mode = "direct_input_action"`).
- **Joypad / Controller:** `press_joypad_button` (`InputEventJoypadButton`) and `set_joypad_axis` (`InputEventJoypadMotion`, clamped to `[-1.0, 1.0]`).
- **Held Durations:** `hold_action_for_duration(action, duration_sec)` advanced deterministically via `step_timers(delta_sec)`.

**Guaranteed Input Cleanup:** Always invoke `input_ctrl.release_all_inputs()` inside `runner.teardown_callback`. Even if a scenario fails mid-combo, all held keys, mouse buttons, Input Actions, joypad buttons, and non-zero analog axes are released and flushed before the next test starts.

## 5. State & Event Assertions

### `ElysiumStateAssertionEngine`

- Value & numeric checks: `assert_equals` (deep JSON `int`/`float`-safe), `assert_not_equals`, `assert_approx`, `assert_in_range`, `assert_not_null`.
- Engine & gameplay invariants: `assert_node_alive` (`is_instance_valid`), `assert_state_transition`, `assert_collection_contains`, `assert_disjoint_sets` (zero item duplication between inventory and storage), `assert_distance_3d_lte`, `assert_distance_2d_lte`, `assert_vital_bounds` (`0 <= hp <= max_hp`), `assert_single_reward_grant` (idempotent quest rewards), `assert_freed_npc_no_pending_tasks`, and `assert_custom(Callable)`.

### `ElysiumEventAssertionEngine`

Avoids arbitrary `OS.delay_msec` sleeps in favor of frame-stepped condition polling and signal history:

- `watch_signal(source, signal_name, alias, arg_count)` & `disconnect_all()` (guarantees zero dangling test listeners after teardown).
- `poll_until(condition_fn, step_frame_fn, max_frames, step_id)`
- `assert_event_within_frames`, `assert_event_absent`, `assert_event_exactly_once`, `assert_events_in_order`, `assert_stable_for_frames`.

## 6. Three-Tier UI, HUD & Menu Testing (`UITestHelper`)

`ElysiumUIStressAndPerf.UITestHelper` labels every UI check with its honest verification tier:

1. `static_control_properties` (`inspect_control_state`): inspects `Control.is_visible_in_tree()`, `has_focus()`, `disabled`, `text`, and `size` (safe in `--headless`).
2. `processed_viewport_input` (`click_control_via_viewport`): dispatches mouse press/release events at the control's global center via `Viewport.push_input`.
3. `rendered_viewport_pixels` (`capture_rendered_viewport_stats`): requires a real display/Xvfb renderer (`DisplayServer.get_name() != "headless"` and `rendering_method != "dummy"`). Refuses to fabricate pixel assertions when running headless.
