"""Transactional storage, fault-injection hooks, modular multi-part commits, backups & recovery."""

from __future__ import annotations

import copy
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from savegame_migration.python.format_codec import (
    build_savegame_container,
    decode_domain_value,
    parse_strict_json_bytes,
    serialize_pretty_json,
    verify_container_integrity,
)
from savegame_migration.python.safety_and_limits import (
    SavegameCorruptionError,
    SavegameError,
    SavegameSecurityError,
    SaveLimits,
    reject_symlinks_in_chain,
    require_int,
    resolve_contained_save_path,
    utc_iso_now,
    validate_stable_identifier,
)
from savegame_migration.python.schema_and_identities import SaveSchemaValidator

FaultHookFn = Callable[[str], None]


@dataclass(frozen=True)
class BackupPolicy:
    """Configurable retention policy for pre-overwrite and pre-migration backups."""

    backup_on_overwrite: bool = True
    backup_on_migration: bool = True
    max_backups_per_slot: int = 5
    max_backup_bytes_per_profile: int = 67_108_864  # 64 MiB
    max_age_seconds: int | None = None

    def validate(self) -> None:
        require_int(self.max_backups_per_slot, "max_backups_per_slot", 0, 1000)
        require_int(
            self.max_backup_bytes_per_profile,
            "max_backup_bytes_per_profile",
            1024,
            17_179_869_184,
        )
        if self.max_age_seconds is not None:
            require_int(self.max_age_seconds, "max_age_seconds", 1, 315_360_000)


_ACTIVE_IN_PROCESS_LOCKS: set[str] = set()


class _SingleWriterSlotLock:
    """Cooperative single-writer slot lock using in-process tracking + `O_CREAT | O_EXCL` lockfile."""

    def __init__(self, lock_path: Path) -> None:
        self._lock_path = lock_path
        self._key = str(lock_path.resolve())
        self._acquired = False

    def __enter__(self) -> None:
        if self._key in _ACTIVE_IN_PROCESS_LOCKS:
            raise SavegameError(
                "concurrent_save_in_progress",
                f"Concurrent save already active on slot '{self._lock_path.name}'.",
            )
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(
                str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            os.close(fd)
        except FileExistsError as exc:
            raise SavegameError(
                "concurrent_save_in_progress",
                f"Slot lockfile '{self._lock_path.name}' is held by another active writer.",
            ) from exc
        _ACTIVE_IN_PROCESS_LOCKS.add(self._key)
        self._acquired = True

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._acquired:
            _ACTIVE_IN_PROCESS_LOCKS.discard(self._key)
            self._lock_path.unlink(missing_ok=True)
            self._acquired = False


def _fsync_directory_best_effort(dir_path: Path) -> None:
    """Best-effort directory fsync on POSIX; no-op on Windows where directory fd open is unsupported."""
    if os.name != "posix":
        return
    try:
        dfd = os.open(str(dir_path), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


class SavegameStorageManager:
    """Modular profile, slot, transactional write, backup, and recovery manager."""

    def __init__(
        self,
        save_root: Path,
        backup_policy: BackupPolicy | None = None,
        limits: SaveLimits | None = None,
    ) -> None:
        reject_symlinks_in_chain(save_root)
        self.save_root = save_root.resolve()
        self.backup_policy = backup_policy or BackupPolicy()
        self.backup_policy.validate()
        self.limits = limits or SaveLimits()
        self.limits.validate()
        self.save_root.mkdir(parents=True, exist_ok=True)
        self.telemetry_events: list[dict[str, Any]] = []

    # --- Profile Management ---

    def _profile_dir(self, profile_id: str) -> Path:
        validate_stable_identifier(profile_id, "profile_id")
        return resolve_contained_save_path(self.save_root, f"profiles/{profile_id}")

    def create_profile(
        self,
        profile_id: str,
        display_name: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pdir = self._profile_dir(profile_id)
        for sub in ("slots", "backups", "quarantine", "archive"):
            (pdir / sub).mkdir(parents=True, exist_ok=True)
        meta_path = pdir / "profile_meta.json"
        now_s = utc_iso_now()
        created_s = now_s
        if meta_path.is_file():
            existing = parse_strict_json_bytes(meta_path.read_bytes(), self.limits)
            created_s = str(existing.get("created_at_utc", now_s))
        doc = {
            "profile_id": profile_id,
            "display_name": display_name or profile_id,
            "created_at_utc": created_s,
            "modified_at_utc": now_s,
            "metadata": copy.deepcopy(metadata or {}),
        }
        self._atomic_write_raw_bytes(
            meta_path, serialize_pretty_json(doc).encode("utf-8")
        )
        return doc

    def list_profiles(self) -> list[dict[str, Any]]:
        profiles_base = self.save_root / "profiles"
        if not profiles_base.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for child in sorted(profiles_base.iterdir(), key=lambda p: p.name):
            if child.is_symlink():
                raise SavegameSecurityError(
                    "symlink_prohibited", f"Symlink profile '{child.name}'."
                )
            if not child.is_dir():
                continue
            meta_p = child / "profile_meta.json"
            if meta_p.is_file():
                out.append(parse_strict_json_bytes(meta_p.read_bytes(), self.limits))
            else:
                out.append({"profile_id": child.name, "display_name": child.name})
        return out

    def delete_profile(self, profile_id: str, *, confirm_delete: bool = False) -> bool:
        if not confirm_delete:
            raise SavegameSecurityError(
                "destructive_confirmation_required",
                "Deleting a profile requires explicit confirm_delete=True.",
            )
        pdir = self._profile_dir(profile_id)
        if not pdir.is_dir():
            return False
        shutil.rmtree(pdir)
        return True

    # --- Monolithic & Modular Save Slot Paths ---

    def slot_file_path(self, profile_id: str, slot_id: str) -> Path:
        validate_stable_identifier(slot_id, "slot_id")
        return resolve_contained_save_path(
            self.save_root, f"profiles/{profile_id}/slots/{slot_id}.esav.json"
        )

    def modular_manifest_path(self, profile_id: str, slot_id: str) -> Path:
        validate_stable_identifier(slot_id, "slot_id")
        return resolve_contained_save_path(
            self.save_root, f"profiles/{profile_id}/slots/{slot_id}.manifest.esav.json"
        )

    def modular_part_path(self, profile_id: str, slot_id: str, module_id: str) -> Path:
        validate_stable_identifier(slot_id, "slot_id")
        validate_stable_identifier(module_id, "module_id")
        return resolve_contained_save_path(
            self.save_root,
            f"profiles/{profile_id}/slots/{slot_id}.mod.{module_id}.esav.json",
        )

    # --- Interrupted Transaction Cleanup ---

    def cleanup_interrupted_transactions(self, profile_id: str) -> dict[str, Any]:
        """Remove orphan `.tmp.*`, `.txn_*.json`, and stale `.lock_*` files after a crash."""
        pdir = self._profile_dir(profile_id)
        if not pdir.is_dir():
            return {"cleaned_temp_files": [], "interrupted_journals": []}

        cleaned_temps: list[str] = []
        journals: list[dict[str, Any]] = []

        for txn_file in sorted(pdir.glob(".txn_*.json")):
            if txn_file.is_symlink():
                raise SavegameSecurityError(
                    "symlink_prohibited", f"Symlink '{txn_file.name}'."
                )
            try:
                j_doc = parse_strict_json_bytes(txn_file.read_bytes(), self.limits)
                journals.append(j_doc)
            except SavegameError:
                journals.append({"journal_file": txn_file.name, "corrupted": True})
            txn_file.unlink(missing_ok=True)

        slots_dir = pdir / "slots"
        if slots_dir.is_dir():
            for pattern in ("*.tmp.*", ".*.tmp.*"):
                for tmp_f in sorted(slots_dir.glob(pattern)):
                    if tmp_f.is_symlink():
                        raise SavegameSecurityError(
                            "symlink_prohibited", f"Symlink '{tmp_f.name}'."
                        )
                    cleaned_temps.append(tmp_f.name)
                    tmp_f.unlink(missing_ok=True)
        for lock_f in sorted(pdir.glob(".lock_*")):
            if str(lock_f.resolve()) not in _ACTIVE_IN_PROCESS_LOCKS:
                lock_f.unlink(missing_ok=True)

        return {
            "cleaned_temp_files": cleaned_temps,
            "interrupted_journals": journals,
        }

    # --- Transactional Monolithic Save & Load ---

    def save_slot(
        self,
        *,
        profile_id: str,
        slot_id: str,
        payload: dict[str, Any],
        schema_version: int = 1,
        game_version: str = "0.1.0",
        slot_kind: str = "manual",
        display_name: str = "",
        custom_metadata: dict[str, Any] | None = None,
        preview_png_bytes: bytes | None = None,
        schema_validator: SaveSchemaValidator | None = None,
        fault_hook: FaultHookFn | None = None,
    ) -> dict[str, Any]:
        """Execute a full validated, journaled, backup-protected transactional save."""
        t_cpu0 = time.perf_counter()
        self.create_profile(profile_id)
        pdir = self._profile_dir(profile_id)
        target_path = self.slot_file_path(profile_id, slot_id)
        lock_path = pdir / f".lock_{slot_id}"
        journal_path = pdir / f".txn_{slot_id}.json"

        with _SingleWriterSlotLock(lock_path):
            prev_gen = 0
            created_ts: str | None = None
            if target_path.is_file():
                try:
                    prev_doc = parse_strict_json_bytes(
                        target_path.read_bytes(), self.limits
                    )
                    verify_container_integrity(prev_doc)
                    prev_gen = int(prev_doc.get("transaction_generation", 0))
                    created_ts = str(prev_doc.get("created_at_utc", "")) or None
                    if not display_name:
                        display_name = str(prev_doc.get("display_name", slot_id))
                    if self.backup_policy.backup_on_overwrite:
                        if fault_hook:
                            fault_hook("before_backup")
                        self.create_backup(profile_id, slot_id, reason="pre_overwrite")
                except SavegameCorruptionError:
                    # Preserve damaged existing file in quarantine before writing fresh valid save
                    self._quarantine_damaged_file(profile_id, slot_id, target_path)

            preview_rel: str | None = None
            if preview_png_bytes is not None:
                if len(preview_png_bytes) > self.limits.max_preview_bytes:
                    raise SavegameError(
                        "preview_too_large", "Preview image exceeds limit."
                    )
                preview_name = f"{slot_id}.preview.png"
                preview_path = resolve_contained_save_path(
                    self.save_root, f"profiles/{profile_id}/slots/{preview_name}"
                )
                self._atomic_write_raw_bytes(preview_path, preview_png_bytes)
                preview_rel = preview_name

            next_gen = prev_gen + 1
            container = build_savegame_container(
                profile_id=profile_id,
                slot_id=slot_id,
                payload=payload,
                schema_version=schema_version,
                game_version=game_version,
                slot_kind=slot_kind,
                display_name=display_name or slot_id,
                created_at_utc=created_ts,
                transaction_generation=next_gen,
                custom_metadata=custom_metadata,
                preview_image_relpath=preview_rel,
                limits=self.limits,
            )

            if schema_validator is not None:
                _, findings = schema_validator.validate_payload(container["payload"])
                errs = [f for f in findings if f.severity == "error"]
                if errs:
                    raise SavegameError(
                        "pre_save_schema_invalid",
                        f"Refusing to save invalid payload ({len(errs)} error(s)): {errs[0].message}",
                    )

            serialized_bytes = serialize_pretty_json(container).encode("utf-8")
            cpu_serialize_usec = round((time.perf_counter() - t_cpu0) * 1_000_000.0, 2)

            t_io0 = time.perf_counter()
            nonce = f"{os.getpid()}_{time.time_ns()}"
            tmp_path = target_path.parent / f"{target_path.name}.tmp.{nonce}"

            journal_doc = {
                "slot_id": slot_id,
                "generation": next_gen,
                "status": "staging",
                "temp_file": tmp_path.name,
                "started_at_utc": utc_iso_now(),
            }
            self._atomic_write_raw_bytes(
                journal_path, serialize_pretty_json(journal_doc).encode("utf-8")
            )

            try:
                if fault_hook:
                    fault_hook("before_write_temp")
                self._write_temp_with_optional_mid_fault(
                    tmp_path, serialized_bytes, fault_hook
                )

                if fault_hook:
                    fault_hook("before_validate_temp")
                # Full read-back & SHA-256 verification of staged temp file before atomic publish!
                staged_doc = parse_strict_json_bytes(tmp_path.read_bytes(), self.limits)
                verify_container_integrity(staged_doc)

                if fault_hook:
                    fault_hook("before_atomic_replace")
                os.replace(tmp_path, target_path)
                _fsync_directory_best_effort(target_path.parent)
                journal_path.unlink(missing_ok=True)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                journal_path.unlink(missing_ok=True)
                raise

            io_write_usec = round((time.perf_counter() - t_io0) * 1_000_000.0, 2)
            rec = {
                "profile_id": profile_id,
                "slot_id": slot_id,
                "transaction_generation": next_gen,
                "sha256": container["integrity"]["sha256"],
                "size_bytes": len(serialized_bytes),
                "cpu_serialize_usec": cpu_serialize_usec,
                "io_write_usec": io_write_usec,
            }
            self.telemetry_events.append({"op": "save_slot", **rec})
            return rec

    def load_slot(
        self,
        profile_id: str,
        slot_id: str,
        *,
        decode_types: bool = True,
        schema_validator: SaveSchemaValidator | None = None,
    ) -> dict[str, Any]:
        t_io0 = time.perf_counter()
        target_path = self.slot_file_path(profile_id, slot_id)
        if not target_path.is_file():
            raise SavegameError(
                "slot_not_found", f"Save slot '{slot_id}' does not exist."
            )
        raw_bytes = target_path.read_bytes()
        io_read_usec = round((time.perf_counter() - t_io0) * 1_000_000.0, 2)

        t_cpu0 = time.perf_counter()
        container = parse_strict_json_bytes(raw_bytes, self.limits)
        verify_container_integrity(container)

        findings_out: list[dict[str, Any]] = []
        if schema_validator is not None:
            _, findings = schema_validator.validate_payload(container["payload"])
            findings_out = [f.to_dict() for f in findings]
            errs = [f for f in findings if f.severity == "error"]
            if errs:
                raise SavegameError(
                    "schema_validation_failed",
                    f"Loaded save '{slot_id}' failed schema validation: {errs[0].message}",
                )

        result = copy.deepcopy(container)
        if decode_types:
            result["payload"] = decode_domain_value(result["payload"], 0, self.limits)
            result["custom_metadata"] = decode_domain_value(
                result["custom_metadata"], 0, self.limits
            )
        cpu_deserialize_usec = round((time.perf_counter() - t_cpu0) * 1_000_000.0, 2)
        result["_diagnostics"] = {
            "io_read_usec": io_read_usec,
            "cpu_deserialize_usec": cpu_deserialize_usec,
            "file_bytes": len(raw_bytes),
            "validation_findings": findings_out,
        }
        return result

    # --- Generation-Committed Modular Multi-Part Save & Selective Load (Section 13) ---

    def save_modular_slot(
        self,
        *,
        profile_id: str,
        slot_id: str,
        modules: dict[str, dict[str, Any]],
        module_versions: dict[str, int] | None = None,
        schema_version: int = 3,
        game_version: str = "0.1.0",
        slot_kind: str = "manual",
        display_name: str = "",
        partial_update: bool = False,
    ) -> dict[str, Any]:
        """Commit multi-module save atomically via generation-sealed manifest (preserving unknown modules)."""
        self.create_profile(profile_id)
        pdir = self._profile_dir(profile_id)
        man_path = self.modular_manifest_path(profile_id, slot_id)
        lock_path = pdir / f".lock_{slot_id}_modular"

        with _SingleWriterSlotLock(lock_path):
            prev_gen = 0
            created_ts: str | None = None
            merged_modules: dict[str, dict[str, Any]] = {}
            merged_versions: dict[str, int] = {}

            if man_path.is_file():
                existing_man = parse_strict_json_bytes(
                    man_path.read_bytes(), self.limits
                )
                verify_container_integrity(existing_man)
                prev_gen = int(existing_man.get("transaction_generation", 0))
                created_ts = str(existing_man.get("created_at_utc", "")) or None
                if partial_update:
                    # Load all existing modules (including unknown custom modules!) to re-seal under next_gen
                    for mod_k in existing_man.get("module_digests", {}):
                        mp = self.modular_part_path(profile_id, slot_id, str(mod_k))
                        part_doc = parse_strict_json_bytes(mp.read_bytes(), self.limits)
                        verify_container_integrity(part_doc)
                        merged_modules[str(mod_k)] = copy.deepcopy(part_doc["payload"])
                    merged_versions.update(
                        {
                            str(k): int(v)
                            for k, v in existing_man.get("module_versions", {}).items()
                        }
                    )

            for mk, mpayload in modules.items():
                validate_stable_identifier(mk, "module_id")
                merged_modules[mk] = copy.deepcopy(mpayload)
                merged_versions[mk] = int(
                    (module_versions or {}).get(mk, schema_version)
                )

            next_gen = prev_gen + 1
            staged_parts: list[tuple[Path, Path]] = []
            mod_digests: dict[str, str] = {}

            try:
                for mk in sorted(merged_modules):
                    part_target = self.modular_part_path(profile_id, slot_id, mk)
                    part_tmp = (
                        part_target.parent / f"{part_target.name}.tmp.gen{next_gen}"
                    )
                    part_doc = build_savegame_container(
                        profile_id=profile_id,
                        slot_id=slot_id,
                        payload=merged_modules[mk],
                        schema_version=merged_versions[mk],
                        game_version=game_version,
                        slot_kind=slot_kind,
                        display_name=f"{slot_id}:{mk}",
                        container_kind="module_part",
                        created_at_utc=created_ts,
                        transaction_generation=next_gen,
                        module_versions={mk: merged_versions[mk]},
                        limits=self.limits,
                    )
                    self._atomic_write_raw_bytes(
                        part_tmp, serialize_pretty_json(part_doc).encode("utf-8")
                    )
                    staged_parts.append((part_tmp, part_target))
                    mod_digests[mk] = part_doc["integrity"]["sha256"]

                manifest_doc = build_savegame_container(
                    profile_id=profile_id,
                    slot_id=slot_id,
                    payload={"module_names": sorted(merged_modules.keys())},
                    schema_version=schema_version,
                    game_version=game_version,
                    slot_kind=slot_kind,
                    display_name=display_name or slot_id,
                    container_kind="modular_manifest",
                    created_at_utc=created_ts,
                    transaction_generation=next_gen,
                    module_versions=merged_versions,
                    module_digests=mod_digests,
                    limits=self.limits,
                )
                man_tmp = man_path.parent / f"{man_path.name}.tmp.gen{next_gen}"
                self._atomic_write_raw_bytes(
                    man_tmp, serialize_pretty_json(manifest_doc).encode("utf-8")
                )

                for p_tmp, p_dst in staged_parts:
                    os.replace(p_tmp, p_dst)
                os.replace(man_tmp, man_path)
                _fsync_directory_best_effort(man_path.parent)
            except Exception:
                for p_tmp, _ in staged_parts:
                    p_tmp.unlink(missing_ok=True)
                raise

            return {
                "profile_id": profile_id,
                "slot_id": slot_id,
                "transaction_generation": next_gen,
                "modules": sorted(merged_modules.keys()),
                "manifest_sha256": manifest_doc["integrity"]["sha256"],
            }

    def load_modular_slot(
        self,
        profile_id: str,
        slot_id: str,
        *,
        selected_modules: list[str] | None = None,
        decode_types: bool = True,
    ) -> dict[str, Any]:
        """Load all or a subset of modules while enforcing generation & digest consistency."""
        man_path = self.modular_manifest_path(profile_id, slot_id)
        if not man_path.is_file():
            raise SavegameError(
                "slot_not_found", f"Modular manifest '{slot_id}' not found."
            )
        man_doc = parse_strict_json_bytes(man_path.read_bytes(), self.limits)
        verify_container_integrity(man_doc)

        expected_gen = int(man_doc["transaction_generation"])
        mod_digests: dict[str, str] = man_doc.get("module_digests", {})
        targets = (
            selected_modules
            if selected_modules is not None
            else sorted(mod_digests.keys())
        )

        loaded_modules: dict[str, Any] = {}
        for mk in targets:
            if mk not in mod_digests:
                raise SavegameError(
                    "missing_save_module", f"Module '{mk}' is not in manifest."
                )
            mp = self.modular_part_path(profile_id, slot_id, mk)
            if not mp.is_file():
                raise SavegameCorruptionError(
                    "missing_module_file",
                    f"Module file '{mp.name}' is missing on disk.",
                )
            part_doc = parse_strict_json_bytes(mp.read_bytes(), self.limits)
            verify_container_integrity(part_doc)
            if int(part_doc.get("transaction_generation", -1)) != expected_gen:
                raise SavegameCorruptionError(
                    "modular_generation_mismatch",
                    f"Module '{mk}' generation ({part_doc.get('transaction_generation')}) "
                    f"does not match manifest generation ({expected_gen}).",
                )
            if part_doc["integrity"]["sha256"] != mod_digests[mk]:
                raise SavegameCorruptionError(
                    "modular_digest_mismatch",
                    f"Module '{mk}' SHA-256 does not match manifest module_digests.",
                )
            loaded_modules[mk] = (
                decode_domain_value(part_doc["payload"], 0, self.limits)
                if decode_types
                else part_doc["payload"]
            )

        return {
            "manifest": man_doc,
            "modules": loaded_modules,
            "available_modules": sorted(mod_digests.keys()),
        }

    # --- Slot Registry Operations (List, Rename Display Name, Duplicate, Archive, Delete) ---

    def list_slots(self, profile_id: str) -> list[dict[str, Any]]:
        pdir = self._profile_dir(profile_id)
        slots_dir = pdir / "slots"
        if not slots_dir.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for fpath in sorted(slots_dir.glob("*.esav.json")):
            if ".mod." in fpath.name:
                continue
            if fpath.is_symlink():
                raise SavegameSecurityError(
                    "symlink_prohibited", f"Symlink '{fpath.name}'."
                )
            try:
                doc = parse_strict_json_bytes(fpath.read_bytes(), self.limits)
                verify_container_integrity(doc)
                out.append(
                    {
                        "profile_id": profile_id,
                        "slot_id": doc["slot_id"],
                        "display_name": doc["display_name"],
                        "slot_kind": doc["slot_kind"],
                        "container_kind": doc["container_kind"],
                        "schema_version": doc["schema_version"],
                        "game_version": doc["game_version"],
                        "created_at_utc": doc["created_at_utc"],
                        "modified_at_utc": doc["modified_at_utc"],
                        "transaction_generation": doc["transaction_generation"],
                        "size_bytes": fpath.stat().st_size,
                        "corrupted": False,
                        "error_code": None,
                    }
                )
            except SavegameError as exc:
                stem_slot = fpath.name.split(".", 1)[0]
                out.append(
                    {
                        "profile_id": profile_id,
                        "slot_id": stem_slot,
                        "display_name": stem_slot,
                        "slot_kind": "unknown",
                        "container_kind": "unknown",
                        "schema_version": None,
                        "game_version": None,
                        "created_at_utc": None,
                        "modified_at_utc": None,
                        "transaction_generation": None,
                        "size_bytes": fpath.stat().st_size,
                        "corrupted": True,
                        "error_code": exc.code,
                    }
                )
        return out

    def rename_slot_display_name(
        self, profile_id: str, slot_id: str, new_display_name: str
    ) -> dict[str, Any]:
        """Update human-readable `display_name` WITHOUT changing stable `slot_id` or filename."""
        loaded = self.load_slot(profile_id, slot_id, decode_types=False)
        return self.save_slot(
            profile_id=profile_id,
            slot_id=slot_id,
            payload=loaded["payload"],
            schema_version=int(loaded["schema_version"]),
            game_version=str(loaded["game_version"]),
            slot_kind=str(loaded["slot_kind"]),
            display_name=new_display_name,
            custom_metadata=loaded["custom_metadata"],
        )

    def duplicate_slot(
        self,
        profile_id: str,
        source_slot_id: str,
        target_slot_id: str,
        display_name: str = "",
    ) -> dict[str, Any]:
        validate_stable_identifier(target_slot_id, "target_slot_id")
        src = self.load_slot(profile_id, source_slot_id, decode_types=False)
        return self.save_slot(
            profile_id=profile_id,
            slot_id=target_slot_id,
            payload=src["payload"],
            schema_version=int(src["schema_version"]),
            game_version=str(src["game_version"]),
            slot_kind=str(src["slot_kind"]),
            display_name=display_name or f"{src['display_name']} (Copy)",
            custom_metadata=src["custom_metadata"],
        )

    def archive_slot(
        self, profile_id: str, slot_id: str, *, confirm_archive: bool = False
    ) -> Path:
        if not confirm_archive:
            raise SavegameSecurityError(
                "destructive_confirmation_required",
                "Archiving requires confirm_archive=True.",
            )
        src_p = self.slot_file_path(profile_id, slot_id)
        if not src_p.is_file():
            raise SavegameError("slot_not_found", f"Slot '{slot_id}' not found.")
        arch_p = resolve_contained_save_path(
            self.save_root, f"profiles/{profile_id}/archive/{slot_id}.esav.json"
        )
        arch_p.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src_p, arch_p)
        return arch_p

    def delete_slot(
        self, profile_id: str, slot_id: str, *, confirm_delete: bool = False
    ) -> bool:
        if not confirm_delete:
            raise SavegameSecurityError(
                "destructive_confirmation_required",
                "Deleting a slot requires confirm_delete=True.",
            )
        src_p = self.slot_file_path(profile_id, slot_id)
        if not src_p.is_file():
            return False
        src_p.unlink()
        return True

    # --- Rotating Backups & Verified Recovery (Section 8) ---

    def _slot_backup_dir(self, profile_id: str, slot_id: str) -> Path:
        validate_stable_identifier(slot_id, "slot_id")
        return resolve_contained_save_path(
            self.save_root, f"profiles/{profile_id}/backups/{slot_id}"
        )

    def create_backup(
        self, profile_id: str, slot_id: str, reason: str = "manual"
    ) -> dict[str, Any] | None:
        if self.backup_policy.max_backups_per_slot <= 0:
            return None
        validate_stable_identifier(reason, "backup_reason")
        src_p = self.slot_file_path(profile_id, slot_id)
        if not src_p.is_file():
            return None
        raw = src_p.read_bytes()
        doc = parse_strict_json_bytes(raw, self.limits)
        verify_container_integrity(doc)

        gen = int(doc.get("transaction_generation", 0))
        bdir = self._slot_backup_dir(profile_id, slot_id)
        bdir.mkdir(parents=True, exist_ok=True)
        bname = f"bak_g{gen:06d}_{reason}_{time.time_ns()}.esav.json"
        bpath = bdir / bname
        self._atomic_write_raw_bytes(bpath, raw)
        self._enforce_backup_retention(profile_id, slot_id)
        return {
            "backup_file": bpath.name,
            "slot_id": slot_id,
            "transaction_generation": gen,
            "reason": reason,
            "sha256": doc["integrity"]["sha256"],
            "size_bytes": len(raw),
        }

    def list_backups(self, profile_id: str, slot_id: str) -> list[dict[str, Any]]:
        bdir = self._slot_backup_dir(profile_id, slot_id)
        if not bdir.is_dir():
            return []
        entries: list[dict[str, Any]] = []
        for bp in sorted(bdir.glob("bak_*.esav.json"), reverse=True):
            if bp.is_symlink():
                raise SavegameSecurityError(
                    "symlink_prohibited", f"Symlink backup '{bp.name}'."
                )
            try:
                doc = parse_strict_json_bytes(bp.read_bytes(), self.limits)
                verify_container_integrity(doc)
                entries.append(
                    {
                        "backup_file": bp.name,
                        "valid": True,
                        "transaction_generation": int(
                            doc.get("transaction_generation", 0)
                        ),
                        "schema_version": int(doc.get("schema_version", 1)),
                        "modified_at_utc": doc.get("modified_at_utc"),
                        "sha256": doc["integrity"]["sha256"],
                        "size_bytes": bp.stat().st_size,
                        "error_code": None,
                    }
                )
            except SavegameError as exc:
                entries.append(
                    {
                        "backup_file": bp.name,
                        "valid": False,
                        "transaction_generation": -1,
                        "schema_version": None,
                        "modified_at_utc": None,
                        "sha256": None,
                        "size_bytes": bp.stat().st_size,
                        "error_code": exc.code,
                    }
                )
        entries.sort(
            key=lambda e: (e["valid"], e["transaction_generation"], e["backup_file"]),
            reverse=True,
        )
        return entries

    def suggest_recovery_plan(self, profile_id: str, slot_id: str) -> dict[str, Any]:
        """Inspect live slot health and suggest the highest-generation verified backup if needed."""
        live_path = self.slot_file_path(profile_id, slot_id)
        live_valid = False
        live_gen = 0
        live_err: str | None = None
        if live_path.is_file():
            try:
                doc = parse_strict_json_bytes(live_path.read_bytes(), self.limits)
                verify_container_integrity(doc)
                live_valid = True
                live_gen = int(doc.get("transaction_generation", 0))
            except SavegameError as exc:
                live_err = exc.code
        else:
            live_err = "slot_not_found"

        backups = self.list_backups(profile_id, slot_id)
        valid_backups = [b for b in backups if b["valid"]]
        recommended = valid_backups[0] if valid_backups else None
        return {
            "profile_id": profile_id,
            "slot_id": slot_id,
            "live_slot_valid": live_valid,
            "live_transaction_generation": live_gen if live_valid else None,
            "live_error_code": live_err,
            "valid_backup_count": len(valid_backups),
            "corrupted_backup_count": len(backups) - len(valid_backups),
            "recommended_backup": recommended,
        }

    def recover_slot(
        self,
        profile_id: str,
        slot_id: str,
        *,
        backup_filename: str | None = None,
        allow_overwrite_newer_valid: bool = False,
    ) -> dict[str, Any]:
        """Restore a verified backup, preserving damaged originals and protecting newer valid saves."""
        backups = self.list_backups(profile_id, slot_id)
        if backup_filename is not None:
            chosen = next(
                (b for b in backups if b["backup_file"] == backup_filename), None
            )
            if chosen is None:
                raise SavegameError(
                    "backup_not_found", f"Backup '{backup_filename}' not found."
                )
        else:
            chosen = next((b for b in backups if b["valid"]), None)
            if chosen is None:
                raise SavegameError(
                    "no_valid_backup_available",
                    f"No integrity-verified backup available for slot '{slot_id}'.",
                )

        if not chosen["valid"]:
            raise SavegameCorruptionError(
                "backup_corrupted",
                f"Refusing to restore corrupted backup '{chosen['backup_file']}' ({chosen['error_code']}).",
            )

        bpath = resolve_contained_save_path(
            self.save_root,
            f"profiles/{profile_id}/backups/{slot_id}/{chosen['backup_file']}",
        )
        raw_bak = bpath.read_bytes()
        bak_doc = parse_strict_json_bytes(raw_bak, self.limits)
        verify_container_integrity(bak_doc)
        bak_gen = int(bak_doc.get("transaction_generation", 0))

        target_path = self.slot_file_path(profile_id, slot_id)
        quarantined_file: str | None = None
        if target_path.is_file():
            try:
                live_doc = parse_strict_json_bytes(
                    target_path.read_bytes(), self.limits
                )
                verify_container_integrity(live_doc)
                live_gen = int(live_doc.get("transaction_generation", 0))
                if live_gen > bak_gen and not allow_overwrite_newer_valid:
                    raise SavegameSecurityError(
                        "newer_valid_save_protected",
                        f"Live save (gen {live_gen}) is valid and newer than backup (gen {bak_gen}); "
                        "pass allow_overwrite_newer_valid=True to force rollback.",
                    )
                if self.backup_policy.backup_on_overwrite:
                    self.create_backup(profile_id, slot_id, reason="pre_recovery")
            except SavegameCorruptionError:
                quarantined_file = self._quarantine_damaged_file(
                    profile_id, slot_id, target_path
                )

        self._atomic_write_raw_bytes(target_path, raw_bak)
        return {
            "recovered": True,
            "slot_id": slot_id,
            "restored_backup": chosen["backup_file"],
            "restored_generation": bak_gen,
            "quarantined_original": quarantined_file,
        }

    # --- Internal Helpers ---

    def _quarantine_damaged_file(
        self, profile_id: str, slot_id: str, target_path: Path
    ) -> str:
        qdir = self._profile_dir(profile_id) / "quarantine"
        qdir.mkdir(parents=True, exist_ok=True)
        qname = f"corrupted_{slot_id}_{time.time_ns()}.esav.json"
        qpath = qdir / qname
        shutil.copy2(target_path, qpath)
        return qname

    def _enforce_backup_retention(self, profile_id: str, slot_id: str) -> None:
        bdir = self._slot_backup_dir(profile_id, slot_id)
        if not bdir.is_dir():
            return
        now = time.time()
        files = sorted(
            bdir.glob("bak_*.esav.json"),
            key=lambda p: p.stat().st_mtime_ns,
            reverse=True,
        )

        # 1. Age-based pruning
        if self.backup_policy.max_age_seconds is not None:
            keep: list[Path] = []
            for fp in files:
                if (
                    now - fp.stat().st_mtime
                ) > self.backup_policy.max_age_seconds and len(keep) >= 1:
                    fp.unlink(missing_ok=True)
                else:
                    keep.append(fp)
            files = keep

        # 2. Per-slot count cap
        while len(files) > self.backup_policy.max_backups_per_slot:
            victim = files.pop()
            victim.unlink(missing_ok=True)

        # 3. Profile-wide byte budget cap
        prof_bak_root = self._profile_dir(profile_id) / "backups"
        all_baks = sorted(
            prof_bak_root.rglob("bak_*.esav.json"), key=lambda p: p.stat().st_mtime_ns
        )
        total_b = sum(p.stat().st_size for p in all_baks)
        while (
            total_b > self.backup_policy.max_backup_bytes_per_profile
            and len(all_baks) > 1
        ):
            oldest = all_baks.pop(0)
            sz = oldest.stat().st_size
            oldest.unlink(missing_ok=True)
            total_b -= sz

    def _write_temp_with_optional_mid_fault(
        self, tmp_path: Path, data: bytes, fault_hook: FaultHookFn | None
    ) -> None:
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(tmp_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            half = max(1, len(data) // 2)
            os.write(fd, data[:half])
            if fault_hook:
                fault_hook("mid_write_temp")
            os.write(fd, data[half:])
            os.fsync(fd)
        finally:
            os.close(fd)

    def _atomic_write_raw_bytes(self, target: Path, data: bytes) -> None:
        reject_symlinks_in_chain(target.parent)
        if target.is_symlink():
            raise SavegameSecurityError(
                "symlink_prohibited", f"Symlink target '{target.name}'."
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".{target.name}.tmp.{os.getpid()}_{time.time_ns()}"
        fd = os.open(str(tmp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, data)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            tmp.unlink(missing_ok=True)
            raise
        os.close(fd)
        os.replace(tmp, target)
        _fsync_directory_best_effort(target.parent)
