"""Tests for canonical container codec, strict JSON, limits, cross-OS paths, schemas & identities."""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

import pytest

from savegame_migration.python.format_codec import (
    INT64_MAX,
    INT64_MIN,
    ColorVal,
    QuatVal,
    Transform2DVal,
    Transform3DVal,
    Vec2Val,
    Vec3Val,
    build_savegame_container,
    canonical_json_string,
    compute_container_sha256,
    decode_domain_value,
    encode_domain_value,
    parse_strict_json_bytes,
    verify_container_integrity,
)
from savegame_migration.python.migrations_and_diff import (
    build_reference_identity_registry,
    build_reference_validators,
)
from savegame_migration.python.safety_and_limits import (
    SavegameCorruptionError,
    SavegameError,
    SavegameLimitError,
    SavegameSecurityError,
    SaveLimits,
    resolve_contained_save_path,
    validate_safe_filename_component,
    validate_stable_identifier,
)
from savegame_migration.python.schema_and_identities import (
    SaveSchemaValidator,
    StableIdentityRegistry,
)


def test_all_13_supported_types_and_64bit_int_roundtrip() -> None:
    payload: dict[str, Any] = {
        "int_small": 42,
        "int_max64": INT64_MAX,
        "int_min64": INT64_MIN,
        "int_beyond_ieee53": (1 << 53) + 7,
        "float_val": -123.456789,
        "bool_true": True,
        "bool_false": False,
        "str_unicode": "Savegame ÄÖÜ ⚔️",
        "null_val": None,
        "array_mixed": [1, "two", Vec2Val(-3.5, 9.25)],
        "nested_dict": {"inner": True},
        "vec2": Vec2Val(10.5, -20.25),
        "vec3": Vec3Val(1.0, 2.5, -3.75),
        "quat": QuatVal(0.0, 0.70710678, 0.0, 0.70710678),
        "color": ColorVal(0.25, 0.5, 0.75, 1.0),
        "xform2d": Transform2DVal((1.0, 0.0), (0.0, 1.0), (128.0, 256.0)),
        "xform3d": Transform3DVal(
            ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            (10.0, 20.0, 30.0),
        ),
    }
    doc = build_savegame_container(
        profile_id="prof_01",
        slot_id="slot_types",
        payload=payload,
        schema_version=3,
        transaction_generation=1,
    )
    verify_container_integrity(doc)
    # Verify beyond-2^53 integers use explicit int64 string wrapper
    assert doc["payload"]["int_max64"] == {
        "$type": "int64",
        "value": str(INT64_MAX),
    }
    assert doc["payload"]["int_min64"] == {
        "$type": "int64",
        "value": str(INT64_MIN),
    }

    decoded = decode_domain_value(doc["payload"])
    assert decoded == payload
    assert isinstance(decoded["int_max64"], int)
    assert decoded["int_max64"] == INT64_MAX
    assert decoded["int_min64"] == INT64_MIN
    assert decoded["int_beyond_ieee53"] == (1 << 53) + 7


def test_canonical_sha256_is_key_order_independent() -> None:
    doc_a = build_savegame_container(
        profile_id="p1",
        slot_id="s1",
        payload={"z": 1, "a": {"y": 2.5, "b": [True, None]}},
        created_at_utc="2026-01-01T00:00:00Z",
        modified_at_utc="2026-01-01T00:00:00Z",
        transaction_generation=1,
    )
    doc_b = build_savegame_container(
        profile_id="p1",
        slot_id="s1",
        payload={"a": {"b": [True, None], "y": 2.5}, "z": 1},
        created_at_utc="2026-01-01T00:00:00Z",
        modified_at_utc="2026-01-01T00:00:00Z",
        transaction_generation=1,
    )
    assert canonical_json_string(doc_a["payload"]) == canonical_json_string(
        doc_b["payload"]
    )
    assert compute_container_sha256(doc_a) == compute_container_sha256(doc_b)


@pytest.mark.parametrize("bad_float", [math.nan, math.inf, -math.inf])
def test_non_finite_floats_rejected(bad_float: float) -> None:
    with pytest.raises(SavegameError, match="must be finite") as exc_info:
        encode_domain_value({"bad": bad_float})
    assert exc_info.value.code == "non_finite_number"


def test_duplicate_json_keys_and_invalid_utf8_rejected() -> None:
    dup_bytes = b'{"format_version": "1.0.0", "payload": {"gold": 10, "gold": 99999}}'
    with pytest.raises(SavegameCorruptionError) as exc_info:
        parse_strict_json_bytes(dup_bytes)
    assert exc_info.value.code == "duplicate_json_key"

    with pytest.raises(SavegameCorruptionError) as utf_exc:
        parse_strict_json_bytes(b"\xff\xfe\x00invalid")
    assert utf_exc.value.code == "invalid_utf8"


@pytest.mark.parametrize(
    "forbidden_type",
    ["Object", "Resource", "GDScript", "PackedScene", "Callable", "EvilClass"],
)
def test_arbitrary_object_or_script_deserialization_blocked(
    forbidden_type: str,
) -> None:
    malicious = {"$type": forbidden_type, "script_source": "OS.execute('sh', [])"}
    with pytest.raises(SavegameError) as exc_info:
        decode_domain_value(malicious)
    assert exc_info.value.code == "unsupported_serialized_type"


def test_resource_limits_enforced_depth_size_array_and_keys() -> None:
    tight = SaveLimits(
        max_file_bytes=1024,
        max_recursion_depth=4,
        max_array_length=5,
        max_dict_keys=4,
        max_string_bytes=64,
    )
    # 1. File bytes
    with pytest.raises(SavegameLimitError):
        parse_strict_json_bytes(b'{"a": "' + b"x" * 1200 + b'"}', tight)

    # 2. Nesting depth
    deep: Any = {"v": 1}
    for _ in range(8):
        deep = {"n": deep}
    with pytest.raises(SavegameLimitError):
        encode_domain_value(deep, 0, tight)

    # 3. Array length
    with pytest.raises(SavegameLimitError):
        encode_domain_value({"arr": [1, 2, 3, 4, 5, 6]}, 0, tight)

    # 4. Dict keys
    with pytest.raises(SavegameLimitError):
        encode_domain_value({"k1": 1, "k2": 2, "k3": 3, "k4": 4, "k5": 5}, 0, tight)

    # 5. String length
    with pytest.raises(SavegameLimitError):
        encode_domain_value({"s": "a" * 96}, 0, tight)


@pytest.mark.parametrize(
    "bad_name",
    [
        "CON",
        "con",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "LPT9",
        "../escape",
        "..\\escape",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "slot\x00null",
        "-leading_dash",
    ],
)
def test_windows_reserved_and_unsafe_identifiers_rejected(bad_name: str) -> None:
    with pytest.raises(SavegameSecurityError):
        validate_stable_identifier(bad_name, "slot_id")


@pytest.mark.parametrize(
    "bad_comp",
    [
        "CON.esav.json",
        "nul.txt",
        "trailing_dot.",
        "trailing_space ",
        "sub/slash",
        "a:b",
    ],
)
def test_safe_filename_component_blocks_windows_hazards(bad_comp: str) -> None:
    with pytest.raises(SavegameSecurityError):
        validate_safe_filename_component(bad_comp)


def test_path_traversal_and_symlink_containment(tmp_path: Path) -> None:
    root = tmp_path / "saves"
    root.mkdir()
    with pytest.raises(SavegameSecurityError):
        resolve_contained_save_path(root, "../outside.esav.json")

    outside = tmp_path / "secret_dir"
    outside.mkdir()
    sym = root / "linked_profile"
    try:
        os.symlink(outside, sym, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation requires elevated privileges on this OS.")

    with pytest.raises(SavegameSecurityError) as exc_info:
        resolve_contained_save_path(root, "linked_profile/slot.esav.json")
    assert exc_info.value.code == "symlink_prohibited"


def test_schema_validation_unknown_fields_and_identities() -> None:
    id_reg = build_reference_identity_registry()
    validators = build_reference_validators(id_reg)
    v3 = validators[3]

    valid_v3_encoded = encode_domain_value(
        {
            "character": {
                "player_name": "Hero",
                "level": 3,
                "xp_total": 2000,
                "hp": 90,
                "max_hp": 120,
            },
            "inventory": {
                "gold": 50,
                "items": [
                    {
                        "object_id": "obj_1",
                        "resource_id": "wpn_rusty_sword",
                        "quantity": 1,
                    },
                    {
                        "object_id": "obj_2",
                        "resource_id": "potion_obsolete_alpha",
                        "quantity": 2,
                    },
                ],
            },
            "world_state": {"world_position": Vec3Val(0.0, 0.0, 0.0)},
            "future_mod_extension": {"quest_stage": 4},
        }
    )
    norm, findings = v3.validate_payload(valid_v3_encoded)
    errs = [f for f in findings if f.severity == "error"]
    assert not errs
    # Unknown field preserved!
    assert norm["future_mod_extension"] == {"quest_stage": 4}
    codes = {f.code for f in findings}
    assert "unknown_field_preserved" in codes
    assert "legacy_resource_alias_used" in codes
    assert "removed_resource_referenced" in codes

    # Duplicate persistent object_id must produce an error!
    dup_id_payload = encode_domain_value(
        {
            "character": {
                "player_name": "Hero",
                "level": 1,
                "xp_total": 0,
                "hp": 120,
                "max_hp": 100,  # Also triggers custom rule hp > max_hp!
            },
            "inventory": {
                "gold": 0,
                "items": [
                    {
                        "object_id": "dup_01",
                        "resource_id": "item_iron_shortsword",
                        "quantity": 1,
                    },
                    {
                        "object_id": "dup_01",
                        "resource_id": "item_oak_shield",
                        "quantity": 1,
                    },
                ],
            },
            "world_state": {"world_position": Vec3Val(0.0, 0.0, 0.0)},
        }
    )
    _, bad_findings = v3.validate_payload(dup_id_payload)
    err_codes = {f.code for f in bad_findings if f.severity == "error"}
    assert "duplicate_object_identity" in err_codes
    assert "hp_exceeds_max_hp" in err_codes

    # Strict mode rejects unknown fields when preserve_unknown_fields=False
    strict_v = SaveSchemaValidator(
        schema_version=1,
        preserve_unknown_fields=False,
        root_spec={"fields": {"a": {"type": "int", "required": True}}},
    )
    _, strict_f = strict_v.validate_payload({"a": 1, "extra": 2})
    assert any(f.code == "unknown_field_rejected" for f in strict_f)

    # Alias cycle detection in StableIdentityRegistry
    reg = StableIdentityRegistry()
    reg.register_alias("old_a", "old_b")
    with pytest.raises(SavegameError, match="Alias cycle") as cyc_exc:
        reg.register_alias("old_b", "old_a")
    assert cyc_exc.value.code == "alias_cycle_detected"
