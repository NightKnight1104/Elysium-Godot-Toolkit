"""Pure-Python static morph-preset & character customization catalog validator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from character_animation import PRESET_SCHEMA_VERSION, REPORT_SCHEMA_VERSION
from character_animation.python.security_and_static_inspector import (
    CharacterSecurityError,
    CharacterToolkitError,
    CharacterToolkitLimits,
    parse_safe_json_bytes,
    require_finite_float,
    utc_iso_now,
    validate_safe_token,
)


def validate_morph_preset_dict(
    preset_doc: dict[str, Any],
    *,
    catalog_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a serialized morph customization preset statically without invoking Godot."""
    schema = str(preset_doc.get("schema_version", ""))
    if schema != PRESET_SCHEMA_VERSION:
        raise CharacterToolkitError(
            "unsupported_preset_schema",
            f"Unsupported preset schema_version '{schema}' (expected '{PRESET_SCHEMA_VERSION}').",
        )
    preset_id = validate_safe_token(preset_doc.get("preset_id"), "preset_id")
    values_raw = preset_doc.get("values")
    if not isinstance(values_raw, dict):
        raise CharacterToolkitError(
            "invalid_preset_values", "'values' must be an object."
        )

    diagnostics: list[dict[str, Any]] = []
    clean_values: dict[str, float] = {}
    total_abs = 0.0

    for raw_k, raw_v in values_raw.items():
        mname = validate_safe_token(raw_k, "morph_name")
        weight = require_finite_float(raw_v, f"values.{mname}", -10.0, 10.0)
        clean_values[mname] = weight
        total_abs += abs(weight)

    if catalog_doc is not None:
        _validate_against_catalog(clean_values, catalog_doc, diagnostics)
    elif total_abs > 6.0:
        diagnostics.append(
            {
                "code": "extreme_total_morph_sum",
                "severity": "WARNING",
                "target": preset_id,
                "message": f"Preset '{preset_id}' total abs weight ({total_abs:.2f}) exceeds 6.0.",
            }
        )

    errors = sum(1 for d in diagnostics if d["severity"] == "ERROR")
    warnings = sum(1 for d in diagnostics if d["severity"] == "WARNING")
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "generated_utc": utc_iso_now(),
        "execution_mode": "static_pure_python",
        "preset_id": preset_id,
        "valid": errors == 0,
        "error_count": errors,
        "warning_count": warnings,
        "morph_count": len(clean_values),
        "total_abs_weight": round(total_abs, 4),
        "diagnostics": diagnostics,
    }


def validate_preset_file_statically(
    preset_path: Path,
    *,
    catalog_path: Path | None = None,
    limits: CharacterToolkitLimits | None = None,
) -> dict[str, Any]:
    lim = limits or CharacterToolkitLimits()
    lim.validate()
    if preset_path.is_symlink():
        raise CharacterSecurityError(
            "symlink_prohibited", "Morph preset file must not be a symbolic link."
        )
    if not preset_path.is_file():
        raise CharacterToolkitError(
            "missing_preset", f"Preset '{preset_path}' not found."
        )

    preset_doc = parse_safe_json_bytes(
        preset_path.read_bytes(),
        max_bytes=lim.max_file_bytes,
        max_depth=lim.max_json_depth,
    )
    catalog_doc: dict[str, Any] | None = None
    if catalog_path is not None:
        if catalog_path.is_symlink():
            raise CharacterSecurityError(
                "symlink_prohibited", "Catalog file must not be a symbolic link."
            )
        catalog_doc = parse_safe_json_bytes(
            catalog_path.read_bytes(),
            max_bytes=lim.max_file_bytes,
            max_depth=lim.max_json_depth,
        )
    return validate_morph_preset_dict(preset_doc, catalog_doc=catalog_doc)


def _validate_against_catalog(
    values: dict[str, float],
    catalog: dict[str, Any],
    diags: list[dict[str, Any]],
) -> None:
    morphs_meta = catalog.get("morphs", {})
    if isinstance(morphs_meta, dict):
        for mname, w in values.items():
            if mname not in morphs_meta:
                diags.append(
                    {
                        "code": "unknown_morph_target",
                        "severity": "ERROR",
                        "target": mname,
                        "message": f"Preset references morph '{mname}' absent from character catalog.",
                    }
                )
                continue
            spec = morphs_meta[mname]
            if isinstance(spec, dict):
                lo = float(spec.get("min", -1.0))
                hi = float(spec.get("max", 1.0))
                if w < lo or w > hi:
                    diags.append(
                        {
                            "code": "morph_value_out_of_bounds",
                            "severity": "ERROR",
                            "target": mname,
                            "message": f"Morph '{mname}' weight {w} outside [{lo}, {hi}].",
                        }
                    )

    excl_groups = catalog.get("exclusive_groups", {})
    if isinstance(excl_groups, dict):
        for gid, members in excl_groups.items():
            if isinstance(members, list):
                active = [
                    str(m) for m in members if abs(values.get(str(m), 0.0)) > 1e-3
                ]
                if len(active) > 1:
                    diags.append(
                        {
                            "code": "mutually_exclusive_morphs_active",
                            "severity": "ERROR",
                            "target": str(gid),
                            "message": f"Exclusive group '{gid}' has multiple active morphs: {active}.",
                        }
                    )

    max_total = float(catalog.get("max_total_abs_sum", 6.0))
    total = sum(abs(v) for v in values.values())
    if total > max_total:
        diags.append(
            {
                "code": "extreme_total_morph_sum",
                "severity": "WARNING",
                "target": "all_categories",
                "message": f"Total abs morph weight ({total:.2f}) exceeds limit ({max_total:.2f}).",
            }
        )
