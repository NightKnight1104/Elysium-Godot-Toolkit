"""Transactional storage, fault injection, real subprocess crash recovery, modular saves & 100/1000 stress tests."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from savegame_migration.python.format_codec import Vec3Val, serialize_pretty_json
from savegame_migration.python.safety_and_limits import (
    SavegameCorruptionError,
    SavegameError,
    SavegameSecurityError,
)
from savegame_migration.python.storage_and_backups import (
    BackupPolicy,
    SavegameStorageManager,
)


def test_profiles_slots_rename_duplicate_archive_and_delete_guards(
    tmp_path: Path,
) -> None:
    mgr = SavegameStorageManager(tmp_path / "saves")
    mgr.save_slot(
        profile_id="prof_alpha",
        slot_id="slot_01",
        payload={"gold": 100},
        display_name="Initial Save",
    )
    mgr.save_slot(
        profile_id="prof_beta",
        slot_id="slot_01",
        payload={"gold": 999},
        display_name="Beta Save",
    )

    # Profiles are completely isolated
    assert mgr.load_slot("prof_alpha", "slot_01")["payload"]["gold"] == 100
    assert mgr.load_slot("prof_beta", "slot_01")["payload"]["gold"] == 999

    # Display name rename never changes stable slot_id or filename
    mgr.rename_slot_display_name("prof_alpha", "slot_01", "Castle Courtyard")
    reloaded = mgr.load_slot("prof_alpha", "slot_01")
    assert reloaded["slot_id"] == "slot_01"
    assert reloaded["display_name"] == "Castle Courtyard"
    assert mgr.slot_file_path("prof_alpha", "slot_01").is_file()

    # Duplicate slot
    mgr.duplicate_slot("prof_alpha", "slot_01", "slot_02", "Copied Slot")
    assert mgr.load_slot("prof_alpha", "slot_02")["payload"]["gold"] == 100

    # Explicit destructive confirmations required
    with pytest.raises(SavegameSecurityError):
        mgr.delete_slot("prof_alpha", "slot_02", confirm_delete=False)
    with pytest.raises(SavegameSecurityError):
        mgr.archive_slot("prof_alpha", "slot_02", confirm_archive=False)
    with pytest.raises(SavegameSecurityError):
        mgr.delete_profile("prof_beta", confirm_delete=False)

    arch_path = mgr.archive_slot("prof_alpha", "slot_02", confirm_archive=True)
    assert arch_path.is_file()
    assert mgr.delete_slot("prof_alpha", "slot_01", confirm_delete=True) is True
    assert mgr.delete_profile("prof_beta", confirm_delete=True) is True


@pytest.mark.parametrize(
    "hook_stage",
    [
        "before_backup",
        "before_write_temp",
        "mid_write_temp",
        "before_validate_temp",
        "before_atomic_replace",
    ],
)
def test_fault_injection_stages_preserve_previous_valid_save(
    tmp_path: Path, hook_stage: str
) -> None:
    mgr = SavegameStorageManager(tmp_path / "saves")
    first = mgr.save_slot(
        profile_id="p1",
        slot_id="main_slot",
        payload={"chapter": 1, "hp": 100},
        schema_version=1,
    )
    assert first["transaction_generation"] == 1

    def inject_fault(stage: str) -> None:
        if stage == hook_stage:
            raise OSError(f"Simulated disk I/O failure at {stage}")

    with pytest.raises(OSError, match=hook_stage):
        mgr.save_slot(
            profile_id="p1",
            slot_id="main_slot",
            payload={"chapter": 2, "hp": 50},
            schema_version=1,
            fault_hook=inject_fault,
        )

    # Previous save (generation 1) MUST remain 100% intact and checksum-valid!
    intact = mgr.load_slot("p1", "main_slot")
    assert intact["transaction_generation"] == 1
    assert intact["payload"] == {"chapter": 1, "hp": 100}

    # Zero leftover .tmp or .txn files
    slots_dir = tmp_path / "saves" / "profiles" / "p1" / "slots"
    assert list(slots_dir.glob("*.tmp.*")) == []
    assert list((tmp_path / "saves" / "profiles" / "p1").glob(".txn_*.json")) == []


def test_real_subprocess_abrupt_crash_mid_write_and_fresh_recovery(
    tmp_path: Path, repo_root: Path
) -> None:
    """Spawn a real child process that crashes via SIGKILL / os._exit mid-write, then verify recovery."""
    save_root = tmp_path / "crash_saves"
    mgr = SavegameStorageManager(save_root)
    mgr.save_slot(
        profile_id="crash_prof",
        slot_id="hero_slot",
        payload={"gold": 777, "pos": Vec3Val(1.0, 2.0, 3.0)},
        schema_version=1,
    )

    child_code = textwrap.dedent(
        """
        import os, signal, sys
        from pathlib import Path
        from savegame_migration.python.storage_and_backups import SavegameStorageManager

        root = Path(sys.argv[1])
        m = SavegameStorageManager(root)

        def hard_kill(stage: str) -> None:
            if stage == "mid_write_temp":
                if hasattr(signal, "SIGKILL"):
                    os.kill(os.getpid(), signal.SIGKILL)
                os._exit(9)

        m.save_slot(
            profile_id="crash_prof",
            slot_id="hero_slot",
            payload={"gold": 0, "corrupt_attempt": "x" * 4096},
            schema_version=1,
            fault_hook=hard_kill,
        )
        """
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root)
    proc = subprocess.run(
        [sys.executable, "-c", child_code, str(save_root)],
        env=env,
        capture_output=True,
        check=False,
    )
    assert proc.returncode != 0

    # Confirm the hard kill actually left an interrupted journal & partial .tmp file on disk!
    pdir = save_root / "profiles" / "crash_prof"
    assert len(list(pdir.glob(".txn_*.json"))) == 1
    assert len(list((pdir / "slots").glob("*.tmp.*"))) == 1

    # Fresh manager in new process: generation 1 save is STILL 100% readable & valid!
    fresh_mgr = SavegameStorageManager(save_root)
    loaded = fresh_mgr.load_slot("crash_prof", "hero_slot")
    assert loaded["transaction_generation"] == 1
    assert loaded["payload"]["gold"] == 777
    assert loaded["payload"]["pos"] == Vec3Val(1.0, 2.0, 3.0)

    # Cleanup removes orphan .tmp, .txn, and stale .lock files so next save succeeds!
    cleanup_report = fresh_mgr.cleanup_interrupted_transactions("crash_prof")
    assert len(cleanup_report["cleaned_temp_files"]) == 1
    assert len(cleanup_report["interrupted_journals"]) == 1
    assert list((pdir / "slots").glob("*.tmp.*")) == []
    assert list(pdir.glob(".txn_*.json")) == []
    assert list(pdir.glob(".lock_*")) == []

    next_save = fresh_mgr.save_slot(
        profile_id="crash_prof",
        slot_id="hero_slot",
        payload={"gold": 888, "pos": Vec3Val(4.0, 5.0, 6.0)},
        schema_version=1,
    )
    assert next_save["transaction_generation"] == 2


def test_backup_verification_corrupt_backup_skip_quarantine_and_newer_protection(
    tmp_path: Path,
) -> None:
    mgr = SavegameStorageManager(
        tmp_path / "saves",
        backup_policy=BackupPolicy(max_backups_per_slot=4),
    )
    mgr.save_slot(profile_id="p1", slot_id="s1", payload={"step": 1})
    mgr.save_slot(profile_id="p1", slot_id="s1", payload={"step": 2})
    mgr.save_slot(profile_id="p1", slot_id="s1", payload={"step": 3})

    # Live save is gen 3; backups exist for gen 2 and gen 1.
    # 1. Attempting to recover while live gen 3 is valid & newer MUST be blocked by default!
    with pytest.raises(SavegameSecurityError) as newer_exc:
        mgr.recover_slot("p1", "s1")
    assert newer_exc.value.code == "newer_valid_save_protected"

    # 2. Corrupt the newest backup (gen 2) AND corrupt the live slot (gen 3)!
    baks = mgr.list_backups("p1", "s1")
    assert len(baks) == 2
    newest_bak_file = (
        tmp_path
        / "saves"
        / "profiles"
        / "p1"
        / "backups"
        / "s1"
        / baks[0]["backup_file"]
    )
    newest_bak_file.write_text('{"corrupted_backup": true', encoding="utf-8")

    # Explicitly asking for the corrupted backup must fail with SavegameCorruptionError!
    with pytest.raises(SavegameCorruptionError) as bad_bak_exc:
        mgr.recover_slot("p1", "s1", backup_filename=baks[0]["backup_file"])
    assert bad_bak_exc.value.code == "backup_corrupted"

    # Corrupt the live save on disk
    live_file = mgr.slot_file_path("p1", "s1")
    live_file.write_text('{"truncated_live": ', encoding="utf-8")

    # Automatic recovery skips corrupted gen 2 backup, quarantines damaged live save, and restores valid gen 1!
    rec = mgr.recover_slot("p1", "s1")
    assert rec["recovered"] is True
    assert rec["restored_generation"] == 1
    assert rec["quarantined_original"] is not None
    q_file = (
        tmp_path
        / "saves"
        / "profiles"
        / "p1"
        / "quarantine"
        / rec["quarantined_original"]
    )
    assert q_file.is_file()
    assert mgr.load_slot("p1", "s1")["payload"] == {"step": 1}


def test_single_writer_lock_contention_and_readonly_permissions(
    tmp_path: Path,
) -> None:
    mgr = SavegameStorageManager(tmp_path / "saves")

    def reentrant_save(stage: str) -> None:
        if stage == "before_write_temp":
            mgr.save_slot(profile_id="p1", slot_id="locked", payload={"nested": 2})

    with pytest.raises(SavegameError) as lock_exc:
        mgr.save_slot(
            profile_id="p1",
            slot_id="locked",
            payload={"outer": 1},
            fault_hook=reentrant_save,
        )
    assert lock_exc.value.code == "concurrent_save_in_progress"

    # Read-only slots directory check on POSIX non-root
    if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() != 0:
        mgr.create_profile("ro_prof")
        slots_dir = tmp_path / "saves" / "profiles" / "ro_prof" / "slots"
        slots_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            with pytest.raises(PermissionError):
                mgr.save_slot(profile_id="ro_prof", slot_id="s1", payload={"x": 1})
        finally:
            slots_dir.chmod(stat.S_IRWXU)


def test_modular_multipart_commits_partial_updates_and_generation_consistency(
    tmp_path: Path,
) -> None:
    mgr = SavegameStorageManager(tmp_path / "saves")
    c1 = mgr.save_modular_slot(
        profile_id="mod_p",
        slot_id="world_01",
        modules={
            "character": {"name": "Lyra", "level": 10},
            "inventory": {"gold": 500},
            "world_state": {"pos": Vec3Val(12.0, 0.0, -4.0)},
            "custom_mod_weather": {"rain": True},
        },
        module_versions={
            "character": 3,
            "inventory": 3,
            "world_state": 3,
            "custom_mod_weather": 1,
        },
    )
    assert c1["transaction_generation"] == 1

    # Selective load of just character + world_state
    sel = mgr.load_modular_slot(
        "mod_p", "world_01", selected_modules=["character", "world_state"]
    )
    assert set(sel["modules"].keys()) == {"character", "world_state"}
    assert sel["modules"]["world_state"]["pos"] == Vec3Val(12.0, 0.0, -4.0)

    # Partial update of inventory MUST preserve unknown module `custom_mod_weather` and advance ALL to gen 2!
    c2 = mgr.save_modular_slot(
        profile_id="mod_p",
        slot_id="world_01",
        modules={"inventory": {"gold": 750}},
        partial_update=True,
    )
    assert c2["transaction_generation"] == 2
    full = mgr.load_modular_slot("mod_p", "world_01")
    assert full["modules"]["inventory"]["gold"] == 750
    assert full["modules"]["custom_mod_weather"] == {"rain": True}

    # Tamper with one module's generation to simulate cross-transaction mixing -> MUST fail!
    inv_path = mgr.modular_part_path("mod_p", "world_01", "inventory")
    from savegame_migration.python.format_codec import (
        build_savegame_container,
    )

    stale_part = build_savegame_container(
        profile_id="mod_p",
        slot_id="world_01",
        payload={"gold": 1},
        container_kind="module_part",
        transaction_generation=1,
    )
    inv_path.write_text(serialize_pretty_json(stale_part), encoding="utf-8")
    with pytest.raises(SavegameCorruptionError) as mix_exc:
        mgr.load_modular_slot("mod_p", "world_01")
    assert mix_exc.value.code == "modular_generation_mismatch"


@pytest.mark.parametrize("cycles", [100, 1000])
def test_100_and_1000_save_load_transaction_stress_cycles(
    tmp_path: Path, cycles: int
) -> None:
    mgr = SavegameStorageManager(
        tmp_path / f"stress_{cycles}",
        backup_policy=BackupPolicy(
            max_backups_per_slot=5,
            max_backup_bytes_per_profile=262_144,
        ),
    )
    for i in range(1, cycles + 1):
        res = mgr.save_slot(
            profile_id="stress_prof",
            slot_id="active_slot",
            payload={"iteration": i, "gold": i * 10},
            schema_version=3,
        )
        assert res["transaction_generation"] == i
        if i % 200 == 0 or i == cycles:
            loaded = mgr.load_slot("stress_prof", "active_slot")
            assert loaded["payload"]["iteration"] == i

    baks = mgr.list_backups("stress_prof", "active_slot")
    assert 1 <= len(baks) <= 5
    slots_dir = tmp_path / f"stress_{cycles}" / "profiles" / "stress_prof" / "slots"
    assert list(slots_dir.glob("*tmp*")) == []
