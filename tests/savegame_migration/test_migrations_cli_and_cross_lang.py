"""Tests for multi-step migrations (v1->v2->v3), failure rollback, comparator, and all 9 CLI subcommands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from savegame_migration.python import cli
from savegame_migration.python.format_codec import (
    Vec3Val,
    build_savegame_container,
    decode_domain_value,
    parse_strict_json_bytes,
    verify_container_integrity,
)
from savegame_migration.python.migrations_and_diff import (
    MigrationExecutor,
    MigrationRegistry,
    MigrationStep,
    build_reference_identity_registry,
    build_reference_migration_executor,
    build_reference_validators,
    compare_savegames,
)
from savegame_migration.python.safety_and_limits import SavegameError
from savegame_migration.python.storage_and_backups import SavegameStorageManager


def test_v1_to_v2_to_v3_multistep_migration_and_explicit_downgrade(
    sample_saves_dir: Path,
) -> None:
    v1_doc = parse_strict_json_bytes(
        (sample_saves_dir / "v1_legacy_flat.esav.json").read_bytes()
    )
    executor = build_reference_migration_executor()

    migrated_v3, log = executor.migrate_container(v1_doc, 3)
    verify_container_integrity(migrated_v3)
    assert migrated_v3["schema_version"] == 3
    assert log["step_count"] == 2
    assert [s["step_id"] for s in log["steps_executed"]] == [
        "mig_1_to_2_inventory_vec3",
        "mig_2_to_3_modular_identities",
    ]

    decoded_p = decode_domain_value(migrated_v3["payload"])
    # Unknown mod field preserved across BOTH hops!
    assert decoded_p["mod_custom_banner"] == "emerald_crest"
    assert decoded_p["character"]["level"] == 5
    assert decoded_p["character"]["xp_total"] == 4000
    assert decoded_p["world_state"]["world_position"] == Vec3Val(12.5, 2.0, -8.25)
    # Controlled rename alias resolved: wpn_rusty_sword -> item_iron_shortsword
    assert decoded_p["inventory"]["items"][0]["resource_id"] == "item_iron_shortsword"

    # Automatic downgrade MUST be blocked!
    with pytest.raises(SavegameError) as newer_exc:
        executor.migrate_container(migrated_v3, 2, allow_downgrade=False)
    assert newer_exc.value.code == "unsupported_newer_save_version"

    # Explicit tested downgrade (allow_downgrade=True) succeeds!
    downgraded_v2, down_log = executor.migrate_container(
        migrated_v3, 2, allow_downgrade=True
    )
    assert downgraded_v2["schema_version"] == 2
    assert down_log["steps_executed"][0]["step_id"] == "downgrade_3_to_2_explicit"
    assert downgraded_v2["payload"]["mod_custom_banner"] == "emerald_crest"


def test_migration_cycle_ambiguity_missing_path_and_failed_hop_rollback(
    tmp_path: Path,
) -> None:
    reg = MigrationRegistry()
    reg.register_step(MigrationStep(1, 2, "s_1_2", "1->2", lambda p: p))
    reg.register_step(MigrationStep(2, 3, "s_2_3", "2->3", lambda p: p))

    # Cycle detection (3 -> 1 would create 1->2->3->1)
    with pytest.raises(SavegameError) as cyc_exc:
        reg.register_step(MigrationStep(3, 1, "s_3_1_bad", "bad", lambda p: p))
    assert cyc_exc.value.code in (
        "implicit_downgrade_prohibited",
        "migration_cycle_detected",
    )

    # Equal-length shortest-path ambiguity detection: 1->2->4 vs 1->3->4
    amb_reg = MigrationRegistry()
    amb_reg.register_step(MigrationStep(1, 2, "a_1_2", "a", lambda p: p))
    amb_reg.register_step(MigrationStep(2, 4, "a_2_4", "a", lambda p: p))
    amb_reg.register_step(MigrationStep(1, 3, "b_1_3", "b", lambda p: p))
    amb_reg.register_step(MigrationStep(3, 4, "b_3_4", "b", lambda p: p))
    with pytest.raises(SavegameError) as amb_exc:
        amb_reg.resolve_path(1, 4)
    assert amb_exc.value.code == "ambiguous_migration_path"

    # Missing path detection
    with pytest.raises(SavegameError) as miss_exc:
        reg.resolve_path(1, 99)
    assert miss_exc.value.code == "missing_migration_path"

    # Failed mid-chain migration on stored slot MUST leave original v1 slot untouched + backup intact!
    storage = SavegameStorageManager(tmp_path / "saves")
    storage.save_slot(
        profile_id="p1",
        slot_id="s1",
        payload={
            "player_name": "Kira",
            "level": 2,
            "gold": 10,
            "pos_x": 0.0,
            "pos_y": 0.0,
            "pos_z": 0.0,
            "equipped_weapon_id": "wpn_rusty_sword",
        },
        schema_version=1,
    )

    fail_reg = MigrationRegistry()
    fail_reg.register_step(
        MigrationStep(
            1,
            2,
            "ok_1_to_2",
            "ok",
            lambda p: {
                "player_name": p["player_name"],
                "level": p["level"],
                "xp_total": 1000,
                "gold": p["gold"],
                "world_position": Vec3Val(0.0, 0.0, 0.0),
                "inventory": [],
            },
        )
    )

    def _boom_2_to_3(_p: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("Simulated bug in v2->v3 step")

    fail_reg.register_step(MigrationStep(2, 3, "boom_2_to_3", "fails", _boom_2_to_3))
    fail_exec = MigrationExecutor(
        fail_reg, validators_by_version=build_reference_validators()
    )

    with pytest.raises(SavegameError) as step_exc:
        fail_exec.migrate_stored_slot(storage, "p1", "s1", 3)
    assert step_exc.value.code == "migration_step_failed"

    # Original v1 save on disk is 100% untouched!
    still_v1 = storage.load_slot("p1", "s1")
    assert still_v1["schema_version"] == 1
    assert still_v1["transaction_generation"] == 1
    assert still_v1["payload"]["player_name"] == "Kira"


def test_savegame_comparator_detects_data_loss_and_missing_resources() -> None:
    base = build_savegame_container(
        profile_id="p1",
        slot_id="s1",
        schema_version=3,
        transaction_generation=1,
        payload={
            "character": {"name": "Astra", "level": 5},
            "inventory": {
                "items": [
                    {
                        "object_id": "obj_sword",
                        "resource_id": "item_iron_shortsword",
                        "quantity": 1,
                    },
                    {
                        "object_id": "obj_shield",
                        "resource_id": "item_oak_shield",
                        "quantity": 1,
                    },
                ]
            },
            "quest_flags": {"dragon_slain": True},
        },
    )
    cand = build_savegame_container(
        profile_id="p1",
        slot_id="s1",
        schema_version=3,
        transaction_generation=2,
        payload={
            "character": {"name": "Astra", "level": 6},
            "inventory": {
                "items": [
                    {
                        "object_id": "obj_sword",
                        "resource_id": "nonexistent_broken_item",
                        "quantity": 1,
                    }
                ]
            },
        },
    )
    diff = compare_savegames(
        base, cand, identity_registry=build_reference_identity_registry()
    )
    assert diff["identical_effective_state"] is False
    assert diff["potential_unintended_data_loss"] is True
    assert "$.payload.quest_flags" in diff["removed_fields"]
    assert "obj_shield" in diff["object_identity_changes"]["removed_object_ids"]
    assert "nonexistent_broken_item" in diff["missing_resource_references"]


def test_all_9_cli_subcommands_exit_codes_and_injection_escaping(
    tmp_path: Path,
    sample_saves_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save_root = tmp_path / "cli_saves"
    mgr = SavegameStorageManager(save_root)
    # Include CSV formula injection & HTML XSS strings in display_name to verify escaping!
    mgr.save_slot(
        profile_id="p_cli",
        slot_id="slot_a",
        payload={
            "player_name": "Hero",
            "level": 2,
            "gold": 50,
            "pos_x": 1.0,
            "pos_y": 2.0,
            "pos_z": 3.0,
            "equipped_weapon_id": "wpn_rusty_sword",
        },
        schema_version=1,
        display_name='=CMD|"/C calc"!A0 <script>alert(1)</script>',
    )
    mgr.save_slot(
        profile_id="p_cli",
        slot_id="slot_a",
        payload={
            "player_name": "Hero",
            "level": 3,
            "gold": 90,
            "pos_x": 1.0,
            "pos_y": 2.0,
            "pos_z": 3.0,
            "equipped_weapon_id": "wpn_rusty_sword",
        },
        schema_version=1,
        display_name='=CMD|"/C calc"!A0 <script>alert(1)</script>',
    )

    # 1. list (JSON & CSV)
    assert (
        cli.main(["savegame", "list", "--save-root", str(save_root), "--format", "csv"])
        == 0
    )
    csv_out = capsys.readouterr().out
    assert "'=CMD" in csv_out

    # 2. inspect (valid -> 0, damaged -> 1)
    slot_a_path = mgr.slot_file_path("p_cli", "slot_a")
    assert cli.main(["inspect", "--file", str(slot_a_path)]) == 0
    capsys.readouterr()
    assert (
        cli.main(
            [
                "inspect",
                "--file",
                str(sample_saves_dir / "damaged_bad_checksum.esav.json"),
            ]
        )
        == 1
    )
    capsys.readouterr()

    # 3. verify (valid -> 0, truncated -> 1, missing -> 2)
    assert cli.main(["verify", "--file", str(slot_a_path)]) == 0
    assert (
        cli.main(
            ["verify", "--file", str(sample_saves_dir / "damaged_truncated.esav.json")]
        )
        == 1
    )
    assert cli.main(["verify", "--file", str(tmp_path / "does_not_exist.json")]) == 2
    capsys.readouterr()

    # 4. validate
    assert (
        cli.main(
            [
                "validate",
                "--file",
                str(sample_saves_dir / "v3_modular_current.esav.json"),
                "--use-reference-schemas",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 5. migrate (dry-run -> 0, missing confirm -> 2, full output -> 0)
    assert (
        cli.main(
            [
                "migrate",
                "--input",
                str(sample_saves_dir / "v1_legacy_flat.esav.json"),
                "--target-version",
                "3",
                "--dry-run",
            ]
        )
        == 0
    )
    assert (
        cli.main(
            [
                "migrate",
                "--input",
                str(sample_saves_dir / "v1_legacy_flat.esav.json"),
                "--target-version",
                "3",
            ]
        )
        == 2
    )
    mig_out_file = tmp_path / "migrated_v3.esav.json"
    assert (
        cli.main(
            [
                "migrate",
                "--input",
                str(sample_saves_dir / "v1_legacy_flat.esav.json"),
                "--target-version",
                "3",
                "--output",
                str(mig_out_file),
                "--confirm-write",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 6. compare
    assert (
        cli.main(
            [
                "compare",
                "--base",
                str(sample_saves_dir / "v3_modular_current.esav.json"),
                "--candidate",
                str(mig_out_file),
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 7. backups & 8. recover
    assert (
        cli.main(
            [
                "backups",
                "--save-root",
                str(save_root),
                "--profile",
                "p_cli",
                "--slot",
                "slot_a",
            ]
        )
        == 0
    )
    # Corrupt slot_a then recover via CLI
    slot_a_path.write_text('{"broken":', encoding="utf-8")
    assert (
        cli.main(
            [
                "recover",
                "--save-root",
                str(save_root),
                "--profile",
                "p_cli",
                "--slot",
                "slot_a",
            ]
        )
        == 2
    )
    assert (
        cli.main(
            [
                "recover",
                "--save-root",
                str(save_root),
                "--profile",
                "p_cli",
                "--slot",
                "slot_a",
                "--confirm-write",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 9. report (JSON, CSV, HTML with XSS escaping)
    rep_dir = tmp_path / "reports"
    assert (
        cli.main(
            [
                "report",
                "--save-root",
                str(save_root),
                "--output-dir",
                str(rep_dir),
            ]
        )
        == 0
    )
    html_txt = (rep_dir / "savegame_report.html").read_text(encoding="utf-8")
    assert "<script>" not in html_txt
    assert "&lt;script&gt;" in html_txt
    rep_json = json.loads(
        (rep_dir / "savegame_report.json").read_text(encoding="utf-8")
    )
    assert rep_json["slot_count"] == 1
