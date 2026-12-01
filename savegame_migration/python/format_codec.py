"""Versioned savegame container codec, strict JSON parser, Godot type tags, and canonical SHA-256."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
from typing import Any

from savegame_migration import (
    CONTAINER_FORMAT_VERSION,
    INTEGRITY_ALGORITHM,
)
from savegame_migration.python.safety_and_limits import (
    SavegameCorruptionError,
    SavegameError,
    SavegameLimitError,
    SaveLimits,
    require_finite_float,
    require_int,
    utc_iso_now,
    validate_stable_identifier,
)

INT64_MIN: int = -(1 << 63)  # -9223372036854775808
INT64_MAX: int = (1 << 63) - 1  # 9223372036854775807
JS_SAFE_INT_MAX: int = (1 << 53) - 1  # 9007199254740991

COVERED_HEADER_FIELDS: tuple[str, ...] = (
    "container_kind",
    "created_at_utc",
    "custom_metadata",
    "display_name",
    "format_version",
    "game_version",
    "modified_at_utc",
    "module_digests",
    "module_versions",
    "payload",
    "preview_image_relpath",
    "profile_id",
    "schema_version",
    "slot_id",
    "slot_kind",
    "transaction_generation",
)


# --- Explicit Cross-Language Godot Value Representations ---


@dataclasses.dataclass(frozen=True)
class Vec2Val:
    x: float
    y: float


@dataclasses.dataclass(frozen=True)
class Vec3Val:
    x: float
    y: float
    z: float


@dataclasses.dataclass(frozen=True)
class QuatVal:
    x: float
    y: float
    z: float
    w: float


@dataclasses.dataclass(frozen=True)
class ColorVal:
    r: float
    g: float
    b: float
    a: float = 1.0


@dataclasses.dataclass(frozen=True)
class Transform2DVal:
    x: tuple[float, float]
    y: tuple[float, float]
    origin: tuple[float, float]


@dataclasses.dataclass(frozen=True)
class Transform3DVal:
    basis: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    origin: tuple[float, float, float]


ALLOWED_TYPE_TAGS: frozenset[str] = frozenset(
    {"int64", "Vector2", "Vector3", "Quaternion", "Color", "Transform2D", "Transform3D"}
)


def encode_domain_value(
    val: Any, depth: int = 0, limits: SaveLimits | None = None
) -> Any:
    """Convert Python / Godot-equivalent domain values into safe tagged JSON-serializable trees."""
    lim = limits or SaveLimits()
    if depth > lim.max_recursion_depth:
        raise SavegameLimitError(
            "recursion_depth_exceeded",
            f"Data nesting depth ({depth}) exceeds max_recursion_depth ({lim.max_recursion_depth}).",
        )
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, int):
        if val < INT64_MIN or val > INT64_MAX:
            raise SavegameError(
                "int64_overflow",
                f"Integer {val} exceeds signed 64-bit range [INT64_MIN, INT64_MAX].",
            )
        if abs(val) > JS_SAFE_INT_MAX:
            return {"$type": "int64", "value": str(val)}
        return val
    if isinstance(val, float):
        f = require_finite_float(val, "float_value")
        return 0.0 if f == 0.0 else f
    if isinstance(val, str):
        if len(val.encode("utf-8")) > lim.max_string_bytes:
            raise SavegameLimitError(
                "string_size_exceeded", "String exceeds max_string_bytes."
            )
        return val
    if isinstance(val, Vec2Val):
        return {
            "$type": "Vector2",
            "x": require_finite_float(val.x, "Vector2.x"),
            "y": require_finite_float(val.y, "Vector2.y"),
        }
    if isinstance(val, Vec3Val):
        return {
            "$type": "Vector3",
            "x": require_finite_float(val.x, "Vector3.x"),
            "y": require_finite_float(val.y, "Vector3.y"),
            "z": require_finite_float(val.z, "Vector3.z"),
        }
    if isinstance(val, QuatVal):
        return {
            "$type": "Quaternion",
            "x": require_finite_float(val.x, "Quaternion.x"),
            "y": require_finite_float(val.y, "Quaternion.y"),
            "z": require_finite_float(val.z, "Quaternion.z"),
            "w": require_finite_float(val.w, "Quaternion.w"),
        }
    if isinstance(val, ColorVal):
        return {
            "$type": "Color",
            "r": require_finite_float(val.r, "Color.r"),
            "g": require_finite_float(val.g, "Color.g"),
            "b": require_finite_float(val.b, "Color.b"),
            "a": require_finite_float(val.a, "Color.a"),
        }
    if isinstance(val, Transform2DVal):
        return {
            "$type": "Transform2D",
            "x": [require_finite_float(c, "Transform2D.x") for c in val.x],
            "y": [require_finite_float(c, "Transform2D.y") for c in val.y],
            "origin": [
                require_finite_float(c, "Transform2D.origin") for c in val.origin
            ],
        }
    if isinstance(val, Transform3DVal):
        return {
            "$type": "Transform3D",
            "basis": [
                [require_finite_float(c, "Transform3D.basis") for c in row]
                for row in val.basis
            ],
            "origin": [
                require_finite_float(c, "Transform3D.origin") for c in val.origin
            ],
        }
    if isinstance(val, (list, tuple)):
        if len(val) > lim.max_array_length:
            raise SavegameLimitError(
                "array_length_exceeded", "Array exceeds max_array_length."
            )
        return [encode_domain_value(item, depth + 1, lim) for item in val]
    if isinstance(val, dict):
        if "$type" in val and val["$type"] not in ALLOWED_TYPE_TAGS:
            raise SavegameError(
                "unsupported_serialized_type",
                f"Prohibited or unknown '$type' tag: '{val['$type']}'.",
            )
        if len(val) > lim.max_dict_keys:
            raise SavegameLimitError(
                "dict_keys_exceeded", "Dictionary exceeds max_dict_keys."
            )
        out: dict[str, Any] = {}
        for k, v in val.items():
            if not isinstance(k, str):
                raise SavegameError(
                    "invalid_dict_key", "Dictionary keys must be strings."
                )
            out[k] = encode_domain_value(v, depth + 1, lim)
        return out
    raise SavegameError(
        "unsupported_python_object",
        f"Refusing to serialize arbitrary object of type '{type(val).__name__}'.",
    )


def decode_domain_value(
    raw: Any, depth: int = 0, limits: SaveLimits | None = None
) -> Any:
    """Decode tagged JSON trees back into typed domain values while blocking arbitrary objects."""
    lim = limits or SaveLimits()
    if depth > lim.max_recursion_depth:
        raise SavegameLimitError(
            "recursion_depth_exceeded", "Decoded depth exceeds limit."
        )
    if raw is None or isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        if raw < INT64_MIN or raw > INT64_MAX:
            raise SavegameError(
                "int64_overflow", f"Integer {raw} outside signed 64-bit range."
            )
        return raw
    if isinstance(raw, float):
        return require_finite_float(raw, "float")
    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > lim.max_string_bytes:
            raise SavegameLimitError(
                "string_size_exceeded", "String exceeds max_string_bytes."
            )
        return raw
    if isinstance(raw, list):
        if len(raw) > lim.max_array_length:
            raise SavegameLimitError(
                "array_length_exceeded", "Array exceeds max_array_length."
            )
        return [decode_domain_value(item, depth + 1, lim) for item in raw]
    if isinstance(raw, dict):
        if len(raw) > lim.max_dict_keys:
            raise SavegameLimitError(
                "dict_keys_exceeded", "Object exceeds max_dict_keys."
            )
        if "$type" in raw:
            tag = raw["$type"]
            if tag not in ALLOWED_TYPE_TAGS:
                raise SavegameError(
                    "unsupported_serialized_type",
                    f"Unsupported or unsafe '$type' tag '{tag}' in savegame.",
                )
            if tag == "int64":
                v_str = raw.get("value")
                if not isinstance(v_str, str):
                    raise SavegameCorruptionError(
                        "corrupted_int64", "int64 tag requires string 'value'."
                    )
                try:
                    iv = int(v_str, 10)
                except ValueError as exc:
                    raise SavegameCorruptionError(
                        "corrupted_int64", f"Invalid int64 '{v_str}'."
                    ) from exc
                if iv < INT64_MIN or iv > INT64_MAX:
                    raise SavegameError(
                        "int64_overflow", f"int64 '{v_str}' overflows signed 64-bit."
                    )
                return iv
            if tag == "Vector2":
                return Vec2Val(
                    require_finite_float(raw.get("x"), "Vector2.x"),
                    require_finite_float(raw.get("y"), "Vector2.y"),
                )
            if tag == "Vector3":
                return Vec3Val(
                    require_finite_float(raw.get("x"), "Vector3.x"),
                    require_finite_float(raw.get("y"), "Vector3.y"),
                    require_finite_float(raw.get("z"), "Vector3.z"),
                )
            if tag == "Quaternion":
                return QuatVal(
                    require_finite_float(raw.get("x"), "Quaternion.x"),
                    require_finite_float(raw.get("y"), "Quaternion.y"),
                    require_finite_float(raw.get("z"), "Quaternion.z"),
                    require_finite_float(raw.get("w"), "Quaternion.w"),
                )
            if tag == "Color":
                return ColorVal(
                    require_finite_float(raw.get("r"), "Color.r"),
                    require_finite_float(raw.get("g"), "Color.g"),
                    require_finite_float(raw.get("b"), "Color.b"),
                    require_finite_float(raw.get("a", 1.0), "Color.a"),
                )
            if tag == "Transform2D":
                tx, ty, to = raw.get("x"), raw.get("y"), raw.get("origin")
                if not (
                    isinstance(tx, list)
                    and isinstance(ty, list)
                    and isinstance(to, list)
                    and len(tx) == 2
                    and len(ty) == 2
                    and len(to) == 2
                ):
                    raise SavegameCorruptionError(
                        "corrupted_transform2d", "Invalid Transform2D."
                    )
                return Transform2DVal(
                    (
                        require_finite_float(tx[0], "x0"),
                        require_finite_float(tx[1], "x1"),
                    ),
                    (
                        require_finite_float(ty[0], "y0"),
                        require_finite_float(ty[1], "y1"),
                    ),
                    (
                        require_finite_float(to[0], "o0"),
                        require_finite_float(to[1], "o1"),
                    ),
                )
            if tag == "Transform3D":
                tb, to = raw.get("basis"), raw.get("origin")
                if not (
                    isinstance(tb, list)
                    and len(tb) == 3
                    and all(isinstance(r, list) and len(r) == 3 for r in tb)
                    and isinstance(to, list)
                    and len(to) == 3
                ):
                    raise SavegameCorruptionError(
                        "corrupted_transform3d", "Invalid Transform3D."
                    )
                b_rows = tuple(
                    (
                        require_finite_float(r[0], "b0"),
                        require_finite_float(r[1], "b1"),
                        require_finite_float(r[2], "b2"),
                    )
                    for r in tb
                )
                return Transform3DVal(
                    (b_rows[0], b_rows[1], b_rows[2]),
                    (
                        require_finite_float(to[0], "o0"),
                        require_finite_float(to[1], "o1"),
                        require_finite_float(to[2], "o2"),
                    ),
                )
        return {str(k): decode_domain_value(v, depth + 1, lim) for k, v in raw.items()}
    raise SavegameCorruptionError(
        "invalid_json_value", f"Unexpected type: {type(raw).__name__}."
    )


# --- Strict JSON Parsing (Duplicate-Key, NaN/Inf, Depth & Size Protected) ---


def parse_strict_json_bytes(
    raw_bytes: bytes, limits: SaveLimits | None = None
) -> dict[str, Any]:
    """Decode UTF-8 JSON strictly, rejecting duplicate keys, NaN/Infinity, and oversized payloads."""
    lim = limits or SaveLimits()
    lim.validate()
    if len(raw_bytes) == 0:
        raise SavegameCorruptionError("empty_file", "Savegame file is empty (0 bytes).")
    if len(raw_bytes) > lim.max_file_bytes:
        raise SavegameLimitError(
            "file_size_exceeded",
            f"Savegame ({len(raw_bytes)} B) exceeds max_file_bytes ({lim.max_file_bytes} B).",
        )
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise SavegameCorruptionError(
            "invalid_utf8", f"Invalid UTF-8 byte sequence: {exc}"
        ) from exc

    return parse_strict_json_text(text, lim)


def parse_strict_json_text(
    text: str, limits: SaveLimits | None = None
) -> dict[str, Any]:
    lim = limits or SaveLimits()

    def _reject_constants(tok: str) -> Any:
        raise SavegameCorruptionError(
            "non_finite_json_constant", f"Prohibited JSON constant '{tok}'."
        )

    def _pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        if len(pairs) > lim.max_dict_keys:
            raise SavegameLimitError(
                "dict_keys_exceeded", "JSON object exceeds max_dict_keys."
            )
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise SavegameCorruptionError(
                    "duplicate_json_key", f"Ambiguous duplicate JSON key '{k}'."
                )
            obj[k] = v
        return obj

    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_pairs_hook,
            parse_constant=_reject_constants,
        )
    except (SavegameError, SavegameLimitError, SavegameCorruptionError):
        raise
    except RecursionError as exc:
        raise SavegameLimitError(
            "recursion_depth_exceeded", "JSON nesting too deep."
        ) from exc
    except json.JSONDecodeError as exc:
        raise SavegameCorruptionError(
            "corrupted_json", f"Malformed or truncated JSON: {exc}"
        ) from exc

    if not isinstance(parsed, dict):
        raise SavegameCorruptionError(
            "invalid_container_root", "Savegame root must be a JSON object."
        )

    # Enforce recursion depth and array/int64 limits across parsed tree
    _validate_raw_json_bounds(parsed, 0, lim)
    return parsed


def _validate_raw_json_bounds(node: Any, depth: int, lim: SaveLimits) -> None:
    if depth > lim.max_recursion_depth:
        raise SavegameLimitError(
            "recursion_depth_exceeded",
            f"JSON depth ({depth}) exceeds max_recursion_depth ({lim.max_recursion_depth}).",
        )
    if isinstance(node, bool) or node is None:
        return
    if isinstance(node, int):
        if node < INT64_MIN or node > INT64_MAX:
            raise SavegameError(
                "int64_overflow", f"Integer {node} exceeds signed 64-bit bounds."
            )
        return
    if isinstance(node, float):
        if not math.isfinite(node):
            raise SavegameCorruptionError(
                "non_finite_number", "Non-finite float in JSON."
            )
        return
    if isinstance(node, str):
        if len(node.encode("utf-8")) > lim.max_string_bytes:
            raise SavegameLimitError(
                "string_size_exceeded", "JSON string exceeds max_string_bytes."
            )
        return
    if isinstance(node, list):
        if len(node) > lim.max_array_length:
            raise SavegameLimitError(
                "array_length_exceeded", "JSON array exceeds max_array_length."
            )
        for item in node:
            _validate_raw_json_bounds(item, depth + 1, lim)
        return
    if isinstance(node, dict):
        if len(node) > lim.max_dict_keys:
            raise SavegameLimitError(
                "dict_keys_exceeded", "JSON object exceeds max_dict_keys."
            )
        if "$type" in node and node["$type"] not in ALLOWED_TYPE_TAGS:
            raise SavegameError(
                "unsupported_serialized_type",
                f"Prohibited or unknown '$type' tag '{node['$type']}'.",
            )
        for v in node.values():
            _validate_raw_json_bounds(v, depth + 1, lim)


# --- Cross-Language Canonical Serialization & SHA-256 Integrity ---


def format_canonical_float(val: float) -> str:
    """Format finite float into normalized 12-decimal scientific notation identical in Python and GDScript."""
    if not math.isfinite(val):
        raise SavegameError("non_finite_number", "Cannot canonicalize NaN/Infinity.")
    if val == 0.0:
        return "0.000000000000e+00"
    sign_p = "-" if val < 0.0 else ""
    av = abs(float(val))
    exp_i = math.floor(math.log10(av))
    scaled = av / (10.0**exp_i)
    if scaled >= 10.0:
        scaled /= 10.0
        exp_i += 1
    elif scaled < 1.0:
        scaled *= 10.0
        exp_i -= 1
    mant = f"{scaled:.12f}"
    if mant.startswith("10."):
        mant = f"{1.0:.12f}"
        exp_i += 1
    esign = "-" if exp_i < 0 else "+"
    return f"{sign_p}{mant}e{esign}{abs(exp_i):02d}"


def canonical_json_string(value: Any) -> str:
    """Produce deterministic canonical JSON text matching GDScript `canonical_json_string` byte-for-byte."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        if value < INT64_MIN or value > INT64_MAX:
            raise SavegameError(
                "int64_overflow", f"Integer {value} outside signed 64-bit range."
            )
        return str(value)
    if isinstance(value, float):
        return format_canonical_float(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(canonical_json_string(item) for item in value) + "]"
    if isinstance(value, dict):
        parts: list[str] = []
        for k in sorted(value.keys()):
            parts.append(
                json.dumps(str(k), ensure_ascii=False)
                + ":"
                + canonical_json_string(value[k])
            )
        return "{" + ",".join(parts) + "}"
    raise SavegameError(
        "unsupported_canonical_type", f"Cannot canonicalize {type(value).__name__}."
    )


def serialize_pretty_json(doc: dict[str, Any]) -> str:
    """Serialize container dictionary to human-readable UTF-8 JSON while preserving `.0` on floats."""
    return _pretty_emit(doc, 0) + "\n"


def _pretty_emit(val: Any, indent_level: int) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        if val < INT64_MIN or val > INT64_MAX:
            raise SavegameError(
                "int64_overflow", f"Integer {val} outside signed 64-bit range."
            )
        return str(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            raise SavegameError(
                "non_finite_number", "Non-finite float prohibited in JSON."
            )
        f = 0.0 if val == 0.0 else val
        s = repr(f)
        if "." not in s and "e" not in s and "E" not in s:
            s += ".0"
        return s
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    pad = "  " * indent_level
    child_pad = "  " * (indent_level + 1)
    if isinstance(val, list):
        if not val:
            return "[]"
        items = [f"{child_pad}{_pretty_emit(x, indent_level + 1)}" for x in val]
        return "[\n" + ",\n".join(items) + f"\n{pad}]"
    if isinstance(val, dict):
        if not val:
            return "{}"
        entries = [
            f"{child_pad}{json.dumps(str(k), ensure_ascii=False)}: {_pretty_emit(v, indent_level + 1)}"
            for k, v in val.items()
        ]
        return "{\n" + ",\n".join(entries) + f"\n{pad}}}"
    raise SavegameError(
        "unsupported_json_type", f"Unsupported type {type(val).__name__}."
    )


def compute_container_sha256(container: dict[str, Any]) -> str:
    """Compute `sha256-canonical-v1` over the covered container fields."""
    subset: dict[str, Any] = {}
    for field_name in COVERED_HEADER_FIELDS:
        if field_name not in container:
            raise SavegameCorruptionError(
                "missing_container_field",
                f"Savegame container is missing covered header field '{field_name}'.",
            )
        subset[field_name] = container[field_name]
    canonical_bytes = canonical_json_string(subset).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()


def build_savegame_container(
    *,
    profile_id: str,
    slot_id: str,
    payload: dict[str, Any],
    schema_version: int = 1,
    game_version: str = "0.1.0",
    slot_kind: str = "manual",
    display_name: str = "",
    container_kind: str = "monolithic",
    created_at_utc: str | None = None,
    modified_at_utc: str | None = None,
    transaction_generation: int = 1,
    module_versions: dict[str, int] | None = None,
    module_digests: dict[str, str] | None = None,
    custom_metadata: dict[str, Any] | None = None,
    preview_image_relpath: str | None = None,
    limits: SaveLimits | None = None,
) -> dict[str, Any]:
    """Build a complete, encoded, integrity-sealed savegame container dictionary."""
    lim = limits or SaveLimits()
    validate_stable_identifier(profile_id, "profile_id")
    validate_stable_identifier(slot_id, "slot_id")
    require_int(schema_version, "schema_version", 1, 1_000_000)
    require_int(transaction_generation, "transaction_generation", 1, INT64_MAX)
    if slot_kind not in ("manual", "autosave", "quicksave"):
        raise SavegameError(
            "invalid_slot_kind", f"Unsupported slot_kind '{slot_kind}'."
        )
    if container_kind not in ("monolithic", "modular_manifest", "module_part"):
        raise SavegameError(
            "invalid_container_kind", f"Unsupported container_kind '{container_kind}'."
        )

    now_s = utc_iso_now()
    encoded_payload = encode_domain_value(copy.deepcopy(payload), 0, lim)
    encoded_meta = encode_domain_value(copy.deepcopy(custom_metadata or {}), 0, lim)
    mod_vers = {
        validate_stable_identifier(str(k), "module_id"): require_int(
            v, f"module_versions.{k}", 1
        )
        for k, v in sorted((module_versions or {}).items())
    }
    mod_digs = {str(k): str(v) for k, v in sorted((module_digests or {}).items())}

    doc: dict[str, Any] = {
        "format_version": CONTAINER_FORMAT_VERSION,
        "container_kind": container_kind,
        "schema_version": schema_version,
        "game_version": str(game_version),
        "profile_id": profile_id,
        "slot_id": slot_id,
        "slot_kind": slot_kind,
        "display_name": display_name or slot_id,
        "created_at_utc": created_at_utc or now_s,
        "modified_at_utc": modified_at_utc or now_s,
        "transaction_generation": transaction_generation,
        "module_versions": mod_vers,
        "custom_metadata": encoded_meta,
        "preview_image_relpath": preview_image_relpath,
        "module_digests": mod_digs,
        "payload": encoded_payload,
    }
    digest = compute_container_sha256(doc)
    doc["integrity"] = {
        "algorithm": INTEGRITY_ALGORITHM,
        "covered_fields": list(COVERED_HEADER_FIELDS),
        "sha256": digest,
        "anti_tamper_disclaimer": (
            "Detects accidental disk/transfer corruption only; unkeyed SHA-256 is NOT anti-cheat."
        ),
    }
    return doc


def verify_container_integrity(container: dict[str, Any]) -> dict[str, Any]:
    """Verify container format version, required fields, and canonical SHA-256 checksum."""
    fmt_ver = str(container.get("format_version", ""))
    if fmt_ver.split(".", 1)[0] != CONTAINER_FORMAT_VERSION.split(".", 1)[0]:
        raise SavegameCorruptionError(
            "incompatible_format_version",
            f"Container format_version '{fmt_ver}' is incompatible with '{CONTAINER_FORMAT_VERSION}'.",
        )
    integ = container.get("integrity")
    if not isinstance(integ, dict):
        raise SavegameCorruptionError(
            "missing_integrity_block", "Missing 'integrity' object."
        )
    algo = str(integ.get("algorithm", ""))
    if algo != INTEGRITY_ALGORITHM:
        raise SavegameCorruptionError(
            "unsupported_integrity_algorithm",
            f"Unsupported integrity algorithm '{algo}'.",
        )
    declared_sha = str(integ.get("sha256", "")).lower()
    if len(declared_sha) != 64:
        raise SavegameCorruptionError(
            "invalid_integrity_sha256", "Malformed integrity SHA-256."
        )

    computed_sha = compute_container_sha256(container)
    if computed_sha != declared_sha:
        raise SavegameCorruptionError(
            "integrity_checksum_mismatch",
            f"SHA-256 mismatch: expected {declared_sha[:16]}..., computed {computed_sha[:16]}...",
        )
    return {
        "valid": True,
        "algorithm": algo,
        "sha256": computed_sha,
        "schema_version": container.get("schema_version"),
        "transaction_generation": container.get("transaction_generation"),
    }
