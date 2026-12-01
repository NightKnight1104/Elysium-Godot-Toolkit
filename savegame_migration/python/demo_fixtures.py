"""Deterministic synthetic sample savegame generator (v1, v2, v3, and damaged fixtures)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from savegame_migration.python.format_codec import (
    Vec3Val,
    build_savegame_container,
    serialize_pretty_json,
)

FIXED_TS = "2026-01-01T00:00:00Z"


def generate_synthetic_sample_saves(output_dir: Path) -> dict[str, Path]:
    """Write deterministic pure-JSON synthetic savegame fixtures into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    v1_doc = build_savegame_container(
        payload={
            "player_name": "Astra",
            "level": 5,
            "gold": 420,
            "pos_x": 12.5,
            "pos_y": 2.0,
            "pos_z": -8.25,
            "equipped_weapon_id": "wpn_rusty_sword",
            "mod_custom_banner": "emerald_crest",
        },
        schema_version=1,
        game_version="0.1.0",
        profile_id="hero_profile",
        slot_id="v1_legacy_flat",
        slot_kind="manual",
        display_name="Legacy Alpha Save (v1)",
        created_at_utc=FIXED_TS,
        modified_at_utc=FIXED_TS,
        transaction_generation=1,
    )
    p_v1 = output_dir / "v1_legacy_flat.esav.json"
    p_v1.write_text(serialize_pretty_json(v1_doc), encoding="utf-8")
    written["v1_legacy_flat"] = p_v1

    v2_doc = build_savegame_container(
        payload={
            "player_name": "Astra",
            "level": 8,
            "xp_total": 7000,
            "gold": 950,
            "world_position": Vec3Val(48.0, 4.5, -19.0),
            "inventory": [
                {
                    "object_id": "inv_primary_001",
                    "resource_id": "wpn_rusty_sword",
                    "quantity": 1,
                },
                {
                    "object_id": "inv_consumable_002",
                    "resource_id": "potion_obsolete_alpha",
                    "quantity": 3,
                },
            ],
        },
        schema_version=2,
        game_version="0.2.0",
        profile_id="hero_profile",
        slot_id="v2_inventory_vec3",
        slot_kind="manual",
        display_name="Beta Structured Save (v2)",
        created_at_utc=FIXED_TS,
        modified_at_utc=FIXED_TS,
        transaction_generation=2,
    )
    p_v2 = output_dir / "v2_inventory_vec3.esav.json"
    p_v2.write_text(serialize_pretty_json(v2_doc), encoding="utf-8")
    written["v2_inventory_vec3"] = p_v2

    v3_doc = build_savegame_container(
        payload={
            "character": {
                "player_name": "Astra",
                "level": 12,
                "xp_total": 11000,
                "hp": 210,
                "max_hp": 210,
            },
            "inventory": {
                "gold": 1840,
                "items": [
                    {
                        "object_id": "inv_primary_001",
                        "resource_id": "item_iron_shortsword",
                        "quantity": 1,
                    },
                    {
                        "object_id": "inv_consumable_002",
                        "resource_id": "item_healing_tonic",
                        "quantity": 3,
                    },
                ],
            },
            "world_state": {
                "world_position": Vec3Val(128.0, 10.0, 64.0),
                "chunk_states": {"chunk_0_0": {"visited": True}},
            },
        },
        schema_version=3,
        game_version="0.3.0",
        profile_id="hero_profile",
        slot_id="v3_modular_current",
        slot_kind="manual",
        display_name="Current Release Save (v3)",
        created_at_utc=FIXED_TS,
        modified_at_utc=FIXED_TS,
        transaction_generation=3,
        module_versions={"character": 3, "inventory": 3, "world_state": 3},
    )
    p_v3 = output_dir / "v3_modular_current.esav.json"
    v3_json = serialize_pretty_json(v3_doc)
    p_v3.write_text(v3_json, encoding="utf-8")
    written["v3_modular_current"] = p_v3

    # Intentionally truncated save (simulating unmediated non-transactional write cutoff)
    p_trunc = output_dir / "damaged_truncated.esav.json"
    p_trunc.write_text(v3_json[: len(v3_json) // 2], encoding="utf-8")
    written["damaged_truncated"] = p_trunc

    # Intentionally tampered/corrupted payload with stale SHA-256
    tampered: dict[str, Any] = dict(v3_doc)
    tampered["payload"] = {
        **v3_doc["payload"],
        "inventory": {"gold": 9999999, "items": []},
    }
    p_bad_sha = output_dir / "damaged_bad_checksum.esav.json"
    p_bad_sha.write_text(serialize_pretty_json(tampered), encoding="utf-8")
    written["damaged_bad_checksum"] = p_bad_sha

    return written


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "godot" / "demo" / "sample_saves"
    generate_synthetic_sample_saves(target)
