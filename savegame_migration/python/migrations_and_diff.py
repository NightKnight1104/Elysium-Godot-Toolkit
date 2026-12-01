"""Multi-step & per-module migration engine, savegame comparator, and v1/v2/v3 reference schemas."""

from __future__ import annotations

import collections
import copy
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from savegame_migration.python.format_codec import (
    Vec3Val,
    build_savegame_container,
    encode_domain_value,
    verify_container_integrity,
)
from savegame_migration.python.safety_and_limits import (
    SavegameError,
    SaveLimits,
    require_int,
    validate_stable_identifier,
)
from savegame_migration.python.schema_and_identities import (
    SaveSchemaValidator,
    StableIdentityRegistry,
    ValidationFinding,
)
from savegame_migration.python.storage_and_backups import SavegameStorageManager

MigrationTransformFn = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class MigrationStep:
    """Trusted application-registered schema migration step (`source_version -> target_version`)."""

    source_version: int
    target_version: int
    step_id: str
    description: str
    transform: MigrationTransformFn
    is_downgrade: bool = False
    module_id: str | None = None


class MigrationRegistry:
    """Registry resolving unambiguous, cycle-free migration chains without auto-downgrading."""

    def __init__(self) -> None:
        self._steps: dict[tuple[str | None, int, int], MigrationStep] = {}
        self._adj_forward: dict[tuple[str | None, int], list[int]] = (
            collections.defaultdict(list)
        )
        self._adj_downgrade: dict[tuple[str | None, int], list[int]] = (
            collections.defaultdict(list)
        )

    def register_step(self, step: MigrationStep) -> None:
        validate_stable_identifier(step.step_id, "step_id")
        require_int(step.source_version, "source_version", 1, 1_000_000)
        require_int(step.target_version, "target_version", 1, 1_000_000)
        if step.module_id is not None:
            validate_stable_identifier(step.module_id, "module_id")
        if step.source_version == step.target_version:
            raise SavegameError(
                "self_migration_prohibited", "Source and target versions match."
            )
        if not step.is_downgrade and step.target_version < step.source_version:
            raise SavegameError(
                "implicit_downgrade_prohibited",
                f"Step '{step.step_id}' ({step.source_version}->{step.target_version}) decreases "
                "version without is_downgrade=True.",
            )
        if step.is_downgrade and step.target_version > step.source_version:
            raise SavegameError(
                "invalid_downgrade_direction", "Downgrade step increases version."
            )

        edge_key = (step.module_id, step.source_version, step.target_version)
        if edge_key in self._steps:
            raise SavegameError(
                "ambiguous_migration_path",
                f"Duplicate migration registered for ({step.module_id}, "
                f"v{step.source_version} -> v{step.target_version}).",
            )

        # Cycle check before committing forward edge
        if not step.is_downgrade and self._can_reach(
            step.module_id, step.target_version, step.source_version, forward=True
        ):
            raise SavegameError(
                "migration_cycle_detected",
                f"Adding {step.source_version}->{step.target_version} creates a cycle.",
            )

        self._steps[edge_key] = step
        if step.is_downgrade:
            self._adj_downgrade[(step.module_id, step.source_version)].append(
                step.target_version
            )
        else:
            self._adj_forward[(step.module_id, step.source_version)].append(
                step.target_version
            )

    def resolve_path(
        self,
        source_version: int,
        target_version: int,
        *,
        module_id: str | None = None,
        allow_downgrade: bool = False,
    ) -> list[MigrationStep]:
        """Resolve an unambiguous shortest sequence of migration steps."""
        if source_version == target_version:
            return []
        if source_version > target_version and not allow_downgrade:
            raise SavegameError(
                "unsupported_newer_save_version",
                f"Savegame schema v{source_version} is newer than supported v{target_version}; "
                "automatic downgrade is prohibited.",
            )

        forward = target_version > source_version
        adj = self._adj_forward if forward else self._adj_downgrade

        # BFS tracking path count per shortest distance to detect equal-length ambiguity!
        dist: dict[int, int] = {source_version: 0}
        ways: dict[int, int] = {source_version: 1}
        parent: dict[int, int] = {}
        queue: collections.deque[int] = collections.deque([source_version])

        while queue:
            cur = queue.popleft()
            d_cur = dist[cur]
            for nxt in sorted(adj.get((module_id, cur), ())):
                if nxt not in dist:
                    dist[nxt] = d_cur + 1
                    ways[nxt] = ways[cur]
                    parent[nxt] = cur
                    queue.append(nxt)
                elif dist[nxt] == d_cur + 1:
                    ways[nxt] += ways[cur]

        if target_version not in dist:
            raise SavegameError(
                "missing_migration_path",
                f"No registered migration path from v{source_version} to v{target_version} "
                f"(module={module_id or 'root'}).",
            )
        if ways[target_version] > 1:
            raise SavegameError(
                "ambiguous_migration_path",
                f"Multiple equal-length migration paths exist from v{source_version} to v{target_version}.",
            )

        chain_vers: list[int] = [target_version]
        while chain_vers[-1] != source_version:
            chain_vers.append(parent[chain_vers[-1]])
        chain_vers.reverse()

        return [
            self._steps[(module_id, chain_vers[i], chain_vers[i + 1])]
            for i in range(len(chain_vers) - 1)
        ]

    def _can_reach(
        self, module_id: str | None, start_v: int, goal_v: int, *, forward: bool
    ) -> bool:
        adj = self._adj_forward if forward else self._adj_downgrade
        seen = {start_v}
        stack = [start_v]
        while stack:
            cur = stack.pop()
            if cur == goal_v:
                return True
            for nxt in adj.get((module_id, cur), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return False


class MigrationExecutor:
    """Safely executes validated multi-step migrations on isolated copies with backup & rollback."""

    def __init__(
        self,
        registry: MigrationRegistry,
        validators_by_version: dict[int, SaveSchemaValidator] | None = None,
        limits: SaveLimits | None = None,
    ) -> None:
        self.registry = registry
        self.validators = validators_by_version or {}
        self.limits = limits or SaveLimits()

    def migrate_container(
        self,
        container: dict[str, Any],
        target_version: int,
        *,
        allow_downgrade: bool = False,
        target_module_versions: dict[str, int] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Migrate an in-memory container dict on a deep working copy without mutating `container`."""
        t0 = time.perf_counter()
        verify_container_integrity(container)
        src_ver = int(container.get("schema_version", 1))

        # 1. Validate source payload before starting
        if src_ver in self.validators:
            _, src_findings = self.validators[src_ver].validate_payload(
                container["payload"]
            )
            src_errs = [f for f in src_findings if f.severity == "error"]
            if src_errs:
                raise SavegameError(
                    "source_save_invalid_before_migration",
                    f"Source v{src_ver} failed pre-migration validation: {src_errs[0].message}",
                )

        # 2. Resolve root path + any module-specific paths up front
        steps = self.registry.resolve_path(
            src_ver, target_version, module_id=None, allow_downgrade=allow_downgrade
        )
        mod_plans: dict[str, list[MigrationStep]] = {}
        cur_mod_vers = {
            str(k): int(v) for k, v in container.get("module_versions", {}).items()
        }
        for mod_id, tgt_mver in sorted((target_module_versions or {}).items()):
            cur_mv = cur_mod_vers.get(mod_id, src_ver)
            mod_plans[mod_id] = self.registry.resolve_path(
                cur_mv, tgt_mver, module_id=mod_id, allow_downgrade=allow_downgrade
            )

        # 3. Execute on an isolated working copy, validating EVERY intermediate hop
        working_payload = copy.deepcopy(container["payload"])
        step_logs: list[dict[str, Any]] = []

        for step in steps:
            hop_t0 = time.perf_counter()
            try:
                transformed = step.transform(copy.deepcopy(working_payload))
                encoded_hop = encode_domain_value(transformed, 0, self.limits)
            except SavegameError:
                raise
            except Exception as exc:
                raise SavegameError(
                    "migration_step_failed",
                    f"Migration step '{step.step_id}' (v{step.source_version}->v{step.target_version}) "
                    f"raised error: {exc}",
                ) from exc

            if not isinstance(encoded_hop, dict):
                raise SavegameError(
                    "invalid_intermediate_migration_state",
                    f"Step '{step.step_id}' did not return a payload object.",
                )

            if step.target_version in self.validators:
                _, hop_findings = self.validators[step.target_version].validate_payload(
                    encoded_hop
                )
                hop_errs = [f for f in hop_findings if f.severity == "error"]
                if hop_errs:
                    raise SavegameError(
                        "invalid_intermediate_migration_state",
                        f"Intermediate state after '{step.step_id}' (v{step.target_version}) failed "
                        f"validation: {hop_errs[0].message}",
                    )

            working_payload = encoded_hop
            step_logs.append(
                {
                    "step_id": step.step_id,
                    "from_version": step.source_version,
                    "to_version": step.target_version,
                    "module_id": None,
                    "duration_usec": round(
                        (time.perf_counter() - hop_t0) * 1_000_000.0, 2
                    ),
                }
            )

        # 4. Execute optional module-scoped migrations inside `working_payload["modules"]` or root keys
        for mod_id, msteps in mod_plans.items():
            if not msteps:
                continue
            if mod_id not in working_payload or not isinstance(
                working_payload[mod_id], dict
            ):
                raise SavegameError(
                    "missing_save_module", f"Cannot migrate missing module '{mod_id}'."
                )
            mod_data = copy.deepcopy(working_payload[mod_id])
            for mstep in msteps:
                hop_t0 = time.perf_counter()
                mod_data = encode_domain_value(
                    mstep.transform(mod_data), 0, self.limits
                )
                cur_mod_vers[mod_id] = mstep.target_version
                step_logs.append(
                    {
                        "step_id": mstep.step_id,
                        "from_version": mstep.source_version,
                        "to_version": mstep.target_version,
                        "module_id": mod_id,
                        "duration_usec": round(
                            (time.perf_counter() - hop_t0) * 1_000_000.0, 2
                        ),
                    }
                )
            working_payload[mod_id] = mod_data

        # Sync module_versions to target_version when root migrated
        if steps and not target_module_versions:
            for mk in list(cur_mod_vers):
                cur_mod_vers[mk] = target_version

        migrated_doc = build_savegame_container(
            profile_id=str(container["profile_id"]),
            slot_id=str(container["slot_id"]),
            payload=working_payload,
            schema_version=target_version,
            game_version=str(container["game_version"]),
            slot_kind=str(container["slot_kind"]),
            display_name=str(container["display_name"]),
            container_kind=str(container["container_kind"]),
            created_at_utc=str(container["created_at_utc"]),
            transaction_generation=int(container["transaction_generation"]) + 1,
            module_versions=cur_mod_vers,
            custom_metadata=container.get("custom_metadata", {}),
            preview_image_relpath=container.get("preview_image_relpath"),
            limits=self.limits,
        )
        verify_container_integrity(migrated_doc)

        log_summary = {
            "source_version": src_ver,
            "target_version": target_version,
            "steps_executed": step_logs,
            "step_count": len(step_logs),
            "total_migration_usec": round((time.perf_counter() - t0) * 1_000_000.0, 2),
        }
        return migrated_doc, log_summary

    def migrate_stored_slot(
        self,
        storage: SavegameStorageManager,
        profile_id: str,
        slot_id: str,
        target_version: int,
        *,
        dry_run: bool = False,
        allow_downgrade: bool = False,
    ) -> dict[str, Any]:
        """Safely migrate a stored slot on disk (creating a pre-migration backup unless `dry_run`)."""
        orig_doc = storage.load_slot(profile_id, slot_id, decode_types=False)
        orig_doc.pop("_diagnostics", None)

        backup_info: dict[str, Any] | None = None
        if not dry_run and storage.backup_policy.backup_on_migration:
            backup_info = storage.create_backup(
                profile_id, slot_id, reason="pre_migration"
            )

        migrated_doc, mig_log = self.migrate_container(
            orig_doc, target_version, allow_downgrade=allow_downgrade
        )

        if not dry_run:
            target_validator = self.validators.get(target_version)
            storage.save_slot(
                profile_id=profile_id,
                slot_id=slot_id,
                payload=migrated_doc["payload"],
                schema_version=target_version,
                game_version=str(migrated_doc["game_version"]),
                slot_kind=str(migrated_doc["slot_kind"]),
                display_name=str(migrated_doc["display_name"]),
                custom_metadata=migrated_doc["custom_metadata"],
                schema_validator=target_validator,
            )

        return {
            "dry_run": dry_run,
            "pre_migration_backup": backup_info,
            "migration_log": mig_log,
            "migrated_container": migrated_doc,
        }


# --- Structured Savegame Comparator & Regression Detector (Section 19) ---

DEFAULT_IGNORED_DIFF_PATHS: frozenset[str] = frozenset(
    {
        "$.modified_at_utc",
        "$.transaction_generation",
        "$.integrity.sha256",
        "$._diagnostics",
    }
)


def compare_savegames(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    ignore_paths: set[str] | frozenset[str] = DEFAULT_IGNORED_DIFF_PATHS,
    identity_registry: StableIdentityRegistry | None = None,
) -> dict[str, Any]:
    """Compare two savegame container dicts and flag structural, identity, and data-loss deltas."""
    added: list[str] = []
    removed: list[str] = []
    modified: list[dict[str, Any]] = []
    type_changes: list[dict[str, Any]] = []

    def _type_label(v: Any) -> str:
        if isinstance(v, dict) and "$type" in v:
            return f"$type:{v['$type']}"
        return type(v).__name__

    def _walk(a: Any, b: Any, path: str) -> None:
        if path in ignore_paths:
            return
        ta, tb = _type_label(a), _type_label(b)
        if ta != tb:
            type_changes.append({"path": path, "before_type": ta, "after_type": tb})
            return
        if isinstance(a, dict) and isinstance(b, dict) and "$type" not in a:
            all_keys = sorted(set(a.keys()) | set(b.keys()))
            for k in all_keys:
                sub_p = f"{path}.{k}"
                if sub_p in ignore_paths:
                    continue
                if k not in a:
                    added.append(sub_p)
                elif k not in b:
                    removed.append(sub_p)
                else:
                    _walk(a[k], b[k], sub_p)
            return
        if isinstance(a, list) and isinstance(b, list):
            min_len = min(len(a), len(b))
            for idx in range(min_len):
                _walk(a[idx], b[idx], f"{path}[{idx}]")
            for idx in range(min_len, len(b)):
                added.append(f"{path}[{idx}]")
            for idx in range(min_len, len(a)):
                removed.append(f"{path}[{idx}]")
            return
        if a != b:
            modified.append({"path": path, "before": a, "after": b})

    _walk(baseline, candidate, "$")

    # Collect persistent `object_id` sets and `resource_id` references across both payloads
    base_oids = _collect_field_values(baseline.get("payload", {}), "object_id")
    cand_oids = _collect_field_values(candidate.get("payload", {}), "object_id")
    cand_rids = _collect_field_values(candidate.get("payload", {}), "resource_id")

    missing_res_refs: list[str] = []
    if identity_registry is not None:
        for rid in sorted(cand_rids):
            if identity_registry.resolve_resource_id(rid)["status"] == "unresolved":
                missing_res_refs.append(rid)

    mod_ver_changes: list[dict[str, Any]] = []
    b_mv = baseline.get("module_versions", {})
    c_mv = candidate.get("module_versions", {})
    for mk in sorted(set(b_mv) | set(c_mv)):
        if b_mv.get(mk) != c_mv.get(mk):
            mod_ver_changes.append(
                {"module_id": mk, "before": b_mv.get(mk), "after": c_mv.get(mk)}
            )

    payload_removals = [p for p in removed if p.startswith("$.payload.")]
    removed_oids = sorted(base_oids - cand_oids)
    potential_data_loss = len(payload_removals) > 0 or len(removed_oids) > 0

    return {
        "identical_effective_state": (
            not added and not removed and not modified and not type_changes
        ),
        "schema_version_before": baseline.get("schema_version"),
        "schema_version_after": candidate.get("schema_version"),
        "added_fields": added,
        "removed_fields": removed,
        "modified_fields": modified,
        "type_changes": type_changes,
        "object_identity_changes": {
            "added_object_ids": sorted(cand_oids - base_oids),
            "removed_object_ids": removed_oids,
        },
        "missing_resource_references": missing_res_refs,
        "module_version_changes": mod_ver_changes,
        "potential_unintended_data_loss": potential_data_loss,
    }


def _collect_field_values(node: Any, key_name: str) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key_name and isinstance(v, str):
                found.add(v)
            else:
                found.update(_collect_field_values(v, key_name))
    elif isinstance(node, list):
        for item in node:
            found.update(_collect_field_values(item, key_name))
    return found


# --- Synthetic Reference Schemas (v1, v2, v3) & Trusted Reference Migrations ---


def build_reference_identity_registry() -> StableIdentityRegistry:
    reg = StableIdentityRegistry()
    reg.register_resource(
        "item_iron_shortsword", "res://items/iron_shortsword.tres", "weapon"
    )
    reg.register_resource("item_oak_shield", "res://items/oak_shield.tres", "armor")
    reg.register_resource(
        "item_healing_tonic", "res://items/healing_tonic.tres", "consumable"
    )
    reg.register_resource("skill_dash_v2", "res://skills/dash_v2.tres", "skill")
    # Controlled rename alias (v1/v2 -> v3)
    reg.register_alias("wpn_rusty_sword", "item_iron_shortsword")
    reg.register_alias("skill_sprint_old", "skill_dash_v2")
    # Removed obsolete alpha item -> deterministic placeholder
    reg.register_removed_resource_policy(
        "potion_obsolete_alpha",
        strategy="replace_with_placeholder",
        placeholder_id="item_healing_tonic",
        note="Alpha potion replaced by standard healing tonic in v3.",
    )
    return reg


def build_reference_validators(
    id_reg: StableIdentityRegistry | None = None,
) -> dict[int, SaveSchemaValidator]:
    reg = id_reg or build_reference_identity_registry()

    v1 = SaveSchemaValidator(
        schema_version=1,
        identity_registry=reg,
        root_spec={
            "fields": {
                "player_name": {
                    "type": "string",
                    "required": True,
                    "min_length": 1,
                    "max_length": 64,
                },
                "level": {"type": "int", "required": True, "min": 1, "max": 999},
                "gold": {"type": "int", "required": True, "min": 0},
                "pos_x": {"type": "float", "required": True},
                "pos_y": {"type": "float", "required": True},
                "pos_z": {"type": "float", "required": True},
                "equipped_weapon_id": {"type": "string", "required": True},
            }
        },
    )

    v2 = SaveSchemaValidator(
        schema_version=2,
        identity_registry=reg,
        root_spec={
            "fields": {
                "player_name": {
                    "type": "string",
                    "required": True,
                    "min_length": 1,
                    "max_length": 64,
                },
                "level": {"type": "int", "required": True, "min": 1, "max": 999},
                "xp_total": {"type": "int", "required": True, "min": 0},
                "gold": {"type": "int", "required": True, "min": 0},
                "world_position": {"type": "Vector3", "required": True},
                "inventory": {
                    "type": "array",
                    "required": True,
                    "max_items": 5000,
                    "items": {
                        "type": "object",
                        "fields": {
                            "object_id": {
                                "type": "string",
                                "required": True,
                                "is_object_id": True,
                            },
                            "resource_id": {
                                "type": "string",
                                "required": True,
                                "ref_kind": "resource_ref",
                            },
                            "quantity": {
                                "type": "int",
                                "required": True,
                                "min": 1,
                                "max": 9999,
                            },
                        },
                    },
                },
            }
        },
    )

    def _custom_v3_rule(payload: dict[str, Any]) -> list[ValidationFinding]:
        char_block = payload.get("character", {})
        if isinstance(char_block, dict):
            hp = char_block.get("hp", 100)
            max_hp = char_block.get("max_hp", 100)
            if isinstance(hp, int) and isinstance(max_hp, int) and hp > max_hp:
                return [
                    ValidationFinding(
                        severity="error",
                        path="$.character.hp",
                        code="hp_exceeds_max_hp",
                        message=f"Character hp ({hp}) cannot exceed max_hp ({max_hp}).",
                        remediation_hint="Clamp hp <= max_hp.",
                    )
                ]
        return []

    v3 = SaveSchemaValidator(
        schema_version=3,
        identity_registry=reg,
        custom_validators=[_custom_v3_rule],
        root_spec={
            "fields": {
                "character": {
                    "type": "object",
                    "required": True,
                    "fields": {
                        "player_name": {
                            "type": "string",
                            "required": True,
                            "min_length": 1,
                        },
                        "level": {
                            "type": "int",
                            "required": True,
                            "min": 1,
                            "max": 999,
                        },
                        "xp_total": {"type": "int", "required": True, "min": 0},
                        "hp": {
                            "type": "int",
                            "required": True,
                            "min": 0,
                            "default": 100,
                        },
                        "max_hp": {
                            "type": "int",
                            "required": True,
                            "min": 1,
                            "default": 100,
                        },
                    },
                },
                "inventory": {
                    "type": "object",
                    "required": True,
                    "fields": {
                        "gold": {"type": "int", "required": True, "min": 0},
                        "items": {
                            "type": "array",
                            "required": True,
                            "items": {
                                "type": "object",
                                "fields": {
                                    "object_id": {
                                        "type": "string",
                                        "required": True,
                                        "is_object_id": True,
                                    },
                                    "resource_id": {
                                        "type": "string",
                                        "required": True,
                                        "ref_kind": "resource_ref",
                                    },
                                    "quantity": {
                                        "type": "int",
                                        "required": True,
                                        "min": 1,
                                    },
                                },
                            },
                        },
                    },
                },
                "world_state": {
                    "type": "object",
                    "required": True,
                    "fields": {
                        "world_position": {"type": "Vector3", "required": True},
                        "chunk_states": {"type": "object", "required": False},
                    },
                },
            }
        },
    )
    return {1: v1, 2: v2, 3: v3}


def build_reference_migration_executor() -> MigrationExecutor:
    id_reg = build_reference_identity_registry()
    validators = build_reference_validators(id_reg)
    reg = MigrationRegistry()

    def _mig_v1_to_v2(p: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        # Preserve any unknown custom mod/extension keys!
        known_v1 = {
            "player_name",
            "level",
            "gold",
            "pos_x",
            "pos_y",
            "pos_z",
            "equipped_weapon_id",
        }
        for k, v in p.items():
            if k not in known_v1:
                out[k] = copy.deepcopy(v)
        lvl = int(p["level"])
        out["player_name"] = p["player_name"]
        out["level"] = lvl
        out["xp_total"] = (lvl - 1) * 1000
        out["gold"] = int(p["gold"])
        out["world_position"] = Vec3Val(
            float(p["pos_x"]), float(p["pos_y"]), float(p["pos_z"])
        )
        out["inventory"] = [
            {
                "object_id": "inv_primary_001",
                "resource_id": str(p["equipped_weapon_id"]),
                "quantity": 1,
            }
        ]
        return out

    def _mig_v2_to_v3(p: dict[str, Any]) -> dict[str, Any]:
        known_v2 = {
            "player_name",
            "level",
            "xp_total",
            "gold",
            "world_position",
            "inventory",
        }
        preserved = {k: copy.deepcopy(v) for k, v in p.items() if k not in known_v2}

        migrated_items: list[dict[str, Any]] = []
        for item in p.get("inventory", []):
            res_info = id_reg.resolve_resource_id(str(item["resource_id"]))
            if (
                res_info["status"] == "removed_handled"
                and res_info.get("strategy") == "drop_entry"
            ):
                continue
            new_rid = res_info.get("resolved_id") or str(item["resource_id"])
            migrated_items.append(
                {
                    "object_id": str(item["object_id"]),
                    "resource_id": str(new_rid),
                    "quantity": int(item["quantity"]),
                }
            )

        lvl = int(p["level"])
        max_hp = 100 + (lvl - 1) * 10
        return {
            **preserved,
            "character": {
                "player_name": p["player_name"],
                "level": lvl,
                "xp_total": p["xp_total"],
                "hp": max_hp,
                "max_hp": max_hp,
            },
            "inventory": {
                "gold": p["gold"],
                "items": migrated_items,
            },
            "world_state": {
                "world_position": p["world_position"],
                "chunk_states": {},
            },
        }

    def _downgrade_v3_to_v2(p: dict[str, Any]) -> dict[str, Any]:
        char_b = p["character"]
        inv_b = p["inventory"]
        ws_b = p["world_state"]
        known_v3 = {"character", "inventory", "world_state"}
        preserved = {k: copy.deepcopy(v) for k, v in p.items() if k not in known_v3}
        return {
            **preserved,
            "player_name": char_b["player_name"],
            "level": char_b["level"],
            "xp_total": char_b["xp_total"],
            "gold": inv_b["gold"],
            "world_position": ws_b["world_position"],
            "inventory": copy.deepcopy(inv_b["items"]),
        }

    reg.register_step(
        MigrationStep(
            1,
            2,
            "mig_1_to_2_inventory_vec3",
            "Upgrade flat v1 save to structured v2",
            _mig_v1_to_v2,
        )
    )
    reg.register_step(
        MigrationStep(
            2,
            3,
            "mig_2_to_3_modular_identities",
            "Upgrade v2 save to modular v3 & resolve aliases",
            _mig_v2_to_v3,
        )
    )
    reg.register_step(
        MigrationStep(
            3,
            2,
            "downgrade_3_to_2_explicit",
            "Explicit tested backward migration from v3 to v2",
            _downgrade_v3_to_v2,
            is_downgrade=True,
        )
    )
    return MigrationExecutor(reg, validators_by_version=validators)
