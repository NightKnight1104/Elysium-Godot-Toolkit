"""Configurable schema validator (preserving unknown fields) and persistent identity registry."""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from savegame_migration.python.format_codec import ALLOWED_TYPE_TAGS
from savegame_migration.python.safety_and_limits import (
    SavegameError,
    validate_stable_identifier,
)


@dataclass(frozen=True)
class ValidationFinding:
    """Structured schema or reference-integrity validation finding."""

    severity: str  # "error" | "warning" | "info"
    path: str
    code: str
    message: str
    remediation_hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "path": self.path,
            "code": self.code,
            "message": self.message,
            "remediation_hint": self.remediation_hint,
        }


CustomValidatorFn = Callable[[dict[str, Any]], list[ValidationFinding]]


class StableIdentityRegistry:
    """Generic registry for persistent resource/entity IDs, aliases, and missing-ref policies.

    Decouples savegames from volatile `SceneTree` paths or renamed `.tres`/`.tscn` filenames.
    """

    def __init__(self) -> None:
        self._active_resources: dict[str, dict[str, Any]] = {}
        self._aliases: dict[str, str] = {}
        self._removed_policies: dict[str, dict[str, Any]] = {}

    def register_resource(
        self, resource_id: str, canonical_target: str, category: str = "generic"
    ) -> None:
        validate_stable_identifier(resource_id, "resource_id")
        if resource_id in self._active_resources:
            raise SavegameError(
                "duplicate_resource_identity",
                f"Resource ID '{resource_id}' is already registered.",
            )
        self._active_resources[resource_id] = {
            "resource_id": resource_id,
            "canonical_target": canonical_target,
            "category": category,
        }

    def register_alias(self, legacy_id: str, target_id: str) -> None:
        validate_stable_identifier(legacy_id, "legacy_id")
        validate_stable_identifier(target_id, "target_id")
        if legacy_id == target_id:
            raise SavegameError(
                "self_alias_prohibited", f"Alias '{legacy_id}' points to itself."
            )
        # Prevent alias cycles
        cur = target_id
        seen = {legacy_id}
        while True:
            if cur in seen:
                raise SavegameError(
                    "alias_cycle_detected", f"Alias cycle involving '{legacy_id}'."
                )
            if cur not in self._aliases:
                break
            seen.add(cur)
            cur = self._aliases[cur]
        self._aliases[legacy_id] = target_id

    def register_removed_resource_policy(
        self,
        removed_id: str,
        strategy: str = "replace_with_placeholder",
        placeholder_id: str | None = None,
        note: str = "",
    ) -> None:
        """Define deterministic handling when an older save references a removed game item/skill.

        Supported strategies:
        - `"replace_with_placeholder"` (requires `placeholder_id`)
        - `"drop_entry"`
        - `"preserve_inert"`
        """
        validate_stable_identifier(removed_id, "removed_id")
        if strategy not in ("replace_with_placeholder", "drop_entry", "preserve_inert"):
            raise SavegameError(
                "invalid_removed_strategy", f"Unknown strategy '{strategy}'."
            )
        if strategy == "replace_with_placeholder" and not placeholder_id:
            raise SavegameError(
                "missing_placeholder_id",
                f"Strategy 'replace_with_placeholder' on '{removed_id}' requires placeholder_id.",
            )
        self._removed_policies[removed_id] = {
            "removed_id": removed_id,
            "strategy": strategy,
            "placeholder_id": placeholder_id,
            "note": note,
        }

    def resolve_resource_id(self, raw_id: str) -> dict[str, Any]:
        """Resolve `raw_id` through alias chains and removed-resource fallback policies."""
        cur = raw_id
        hops: list[str] = []
        while cur in self._aliases:
            hops.append(cur)
            cur = self._aliases[cur]
            if len(hops) > 32:
                return {"status": "error", "resolved_id": None, "reason": "alias_cycle"}

        if cur in self._active_resources:
            return {
                "status": "aliased" if hops else "active",
                "original_id": raw_id,
                "resolved_id": cur,
                "canonical_target": self._active_resources[cur]["canonical_target"],
                "alias_chain": hops,
            }
        if cur in self._removed_policies:
            pol = self._removed_policies[cur]
            return {
                "status": "removed_handled",
                "original_id": raw_id,
                "resolved_id": pol["placeholder_id"],
                "strategy": pol["strategy"],
                "note": pol["note"],
            }
        return {
            "status": "unresolved",
            "original_id": raw_id,
            "resolved_id": None,
        }

    def validate_entity_id_uniqueness(
        self,
        entities: list[dict[str, Any]],
        id_field: str = "object_id",
        base_path: str = "$.entities",
    ) -> list[ValidationFinding]:
        findings: list[ValidationFinding] = []
        seen: set[str] = set()
        for idx, ent in enumerate(entities):
            if not isinstance(ent, dict):
                continue
            oid = ent.get(id_field)
            if not isinstance(oid, str) or not oid:
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=f"{base_path}[{idx}].{id_field}",
                        code="missing_object_identity",
                        message="Persisted entity is missing a stable string object_id.",
                        remediation_hint="Assign a deterministic non-empty object_id.",
                    )
                )
                continue
            if oid in seen:
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=f"{base_path}[{idx}].{id_field}",
                        code="duplicate_object_identity",
                        message=f"Duplicate persistent object_id '{oid}' detected.",
                        remediation_hint="Ensure every saved entity has a unique persistent ID.",
                    )
                )
            seen.add(oid)
        return findings


@dataclass
class SaveSchemaValidator:
    """Declarative + custom-callback payload validator that preserves unknown fields safely."""

    schema_version: int
    root_spec: dict[str, Any]
    preserve_unknown_fields: bool = True
    identity_registry: StableIdentityRegistry | None = None
    custom_validators: list[CustomValidatorFn] = field(default_factory=list)

    def validate_payload(
        self, payload: dict[str, Any], apply_defaults: bool = False
    ) -> tuple[dict[str, Any], list[ValidationFinding]]:
        """Validate `payload` (optionally filling defaults on a copy) and return `(normalized, findings)`."""
        working = copy.deepcopy(payload)
        findings: list[ValidationFinding] = []
        declared_object_ids: set[str] = set()
        pending_ref_checks: list[
            tuple[str, str, str]
        ] = []  # (path, ref_kind, ref_value)

        self._validate_object(
            working,
            self.root_spec,
            "$",
            apply_defaults,
            findings,
            declared_object_ids,
            pending_ref_checks,
        )

        # Check internal object_id & resource_id reference integrity
        for ref_path, ref_kind, ref_val in pending_ref_checks:
            if ref_kind == "object_ref":
                if ref_val not in declared_object_ids:
                    findings.append(
                        ValidationFinding(
                            severity="error",
                            path=ref_path,
                            code="dangling_object_reference",
                            message=f"Referenced object_id '{ref_val}' does not exist in payload.",
                            remediation_hint="Remove the dangling reference or restore target entity.",
                        )
                    )
            elif ref_kind == "resource_ref" and self.identity_registry is not None:
                res_check = self.identity_registry.resolve_resource_id(ref_val)
                if res_check["status"] == "unresolved":
                    findings.append(
                        ValidationFinding(
                            severity="warning",
                            path=ref_path,
                            code="unresolved_resource_reference",
                            message=f"Resource ID '{ref_val}' is not registered or aliased.",
                            remediation_hint="Register an alias or removed-resource placeholder policy.",
                        )
                    )
                elif res_check["status"] == "aliased":
                    findings.append(
                        ValidationFinding(
                            severity="info",
                            path=ref_path,
                            code="legacy_resource_alias_used",
                            message=f"Legacy resource ID '{ref_val}' resolves to '{res_check['resolved_id']}'.",
                            remediation_hint="Run schema migration to rewrite legacy resource IDs.",
                        )
                    )
                elif res_check["status"] == "removed_handled":
                    findings.append(
                        ValidationFinding(
                            severity="info",
                            path=ref_path,
                            code="removed_resource_referenced",
                            message=(
                                f"Removed resource ID '{ref_val}' handled via strategy "
                                f"'{res_check.get('strategy')}'."
                            ),
                            remediation_hint="Run schema migration to apply removed-resource policy.",
                        )
                    )

        for custom_fn in self.custom_validators:
            findings.extend(custom_fn(working))

        return working, findings

    def _validate_object(
        self,
        obj: Any,
        spec: dict[str, Any],
        path: str,
        apply_defaults: bool,
        findings: list[ValidationFinding],
        declared_object_ids: set[str],
        pending_ref_checks: list[tuple[str, str, str]],
    ) -> None:
        if not isinstance(obj, dict):
            findings.append(
                ValidationFinding(
                    severity="error",
                    path=path,
                    code="invalid_type",
                    message=f"Expected object at '{path}', got {type(obj).__name__}.",
                )
            )
            return

        fields_spec: dict[str, dict[str, Any]] = spec.get("fields", {})
        for fname, fspec in fields_spec.items():
            fpath = f"{path}.{fname}"
            required = bool(fspec.get("required", False))
            if fname not in obj:
                if apply_defaults and "default" in fspec:
                    obj[fname] = copy.deepcopy(fspec["default"])
                elif required:
                    findings.append(
                        ValidationFinding(
                            severity="error",
                            path=fpath,
                            code="missing_required_field",
                            message=f"Missing required field '{fname}'.",
                            remediation_hint=(
                                f"Provide '{fname}' ({fspec.get('type', 'any')}) or define a migration."
                            ),
                        )
                    )
                continue

            self._validate_value(
                obj[fname],
                fspec,
                fpath,
                apply_defaults,
                findings,
                declared_object_ids,
                pending_ref_checks,
            )

        unknown_keys = sorted(k for k in obj if k not in fields_spec and k != "$type")
        for uk in unknown_keys:
            if self.preserve_unknown_fields:
                findings.append(
                    ValidationFinding(
                        severity="info",
                        path=f"{path}.{uk}",
                        code="unknown_field_preserved",
                        message=f"Unknown field '{uk}' preserved without data loss.",
                    )
                )
            else:
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=f"{path}.{uk}",
                        code="unknown_field_rejected",
                        message=f"Unknown field '{uk}' is not permitted by strict schema.",
                    )
                )

    def _validate_value(
        self,
        val: Any,
        fspec: dict[str, Any],
        fpath: str,
        apply_defaults: bool,
        findings: list[ValidationFinding],
        declared_object_ids: set[str],
        pending_ref_checks: list[tuple[str, str, str]],
    ) -> None:
        if val is None:
            if fspec.get("nullable", False):
                return
            findings.append(
                ValidationFinding(
                    severity="error",
                    path=fpath,
                    code="null_not_allowed",
                    message=f"Field '{fpath}' cannot be null.",
                )
            )
            return

        expected_t = str(fspec.get("type", "any"))
        if not self._matches_type(val, expected_t):
            findings.append(
                ValidationFinding(
                    severity="error",
                    path=fpath,
                    code="invalid_type",
                    message=f"Expected type '{expected_t}' at '{fpath}', got '{self._describe_type(val)}'.",
                )
            )
            return

        if "enum" in fspec and val not in fspec["enum"]:
            findings.append(
                ValidationFinding(
                    severity="error",
                    path=fpath,
                    code="invalid_enum_value",
                    message=f"Value '{val}' at '{fpath}' not in allowed set {fspec['enum']}.",
                )
            )

        if expected_t in ("int", "float"):
            num = (
                float(val["value"])
                if (isinstance(val, dict) and val.get("$type") == "int64")
                else float(val)
            )
            if not math.isfinite(num):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="non_finite_number",
                        message=f"Non-finite number at '{fpath}'.",
                    )
                )
                return
            if "min" in fspec and num < float(fspec["min"]):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="value_below_minimum",
                        message=f"Value ({val}) at '{fpath}' is < minimum ({fspec['min']}).",
                    )
                )
            if "max" in fspec and num > float(fspec["max"]):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="value_above_maximum",
                        message=f"Value ({val}) at '{fpath}' is > maximum ({fspec['max']}).",
                    )
                )

        if expected_t == "string" and isinstance(val, str):
            if "min_length" in fspec and len(val) < int(fspec["min_length"]):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="string_too_short",
                        message=f"String at '{fpath}' shorter than {fspec['min_length']} chars.",
                    )
                )
            if "max_length" in fspec and len(val) > int(fspec["max_length"]):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="string_too_long",
                        message=f"String at '{fpath}' exceeds {fspec['max_length']} chars.",
                    )
                )
            if fspec.get("is_object_id"):
                if val in declared_object_ids:
                    findings.append(
                        ValidationFinding(
                            severity="error",
                            path=fpath,
                            code="duplicate_object_identity",
                            message=f"Duplicate persistent object_id '{val}'.",
                        )
                    )
                declared_object_ids.add(val)
            if fspec.get("ref_kind") in ("object_ref", "resource_ref"):
                pending_ref_checks.append((fpath, str(fspec["ref_kind"]), val))

        if expected_t == "array" and isinstance(val, list):
            if "min_items" in fspec and len(val) < int(fspec["min_items"]):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="array_too_short",
                        message=f"Array at '{fpath}' has {len(val)} items (< {fspec['min_items']}).",
                    )
                )
            if "max_items" in fspec and len(val) > int(fspec["max_items"]):
                findings.append(
                    ValidationFinding(
                        severity="error",
                        path=fpath,
                        code="array_too_long",
                        message=f"Array at '{fpath}' has {len(val)} items (> {fspec['max_items']}).",
                    )
                )
            item_spec = fspec.get("items")
            if isinstance(item_spec, dict):
                for idx, elem in enumerate(val):
                    self._validate_value(
                        elem,
                        item_spec,
                        f"{fpath}[{idx}]",
                        apply_defaults,
                        findings,
                        declared_object_ids,
                        pending_ref_checks,
                    )

        if expected_t == "object" and isinstance(val, dict):
            self._validate_object(
                val,
                fspec,
                fpath,
                apply_defaults,
                findings,
                declared_object_ids,
                pending_ref_checks,
            )

    def _matches_type(self, val: Any, expected: str) -> bool:
        if expected == "any":
            return True
        if expected == "bool":
            return isinstance(val, bool)
        if expected == "int":
            if isinstance(val, bool):
                return False
            if isinstance(val, int):
                return True
            return isinstance(val, dict) and val.get("$type") == "int64"
        if expected == "float":
            return not isinstance(val, bool) and isinstance(val, (int, float))
        if expected == "string":
            return isinstance(val, str)
        if expected == "array":
            return isinstance(val, list)
        if expected == "object":
            return isinstance(val, dict) and "$type" not in val
        if expected in ALLOWED_TYPE_TAGS:
            return isinstance(val, dict) and val.get("$type") == expected
        return False

    def _describe_type(self, val: Any) -> str:
        if isinstance(val, dict) and "$type" in val:
            return f"$type:{val['$type']}"
        return type(val).__name__
