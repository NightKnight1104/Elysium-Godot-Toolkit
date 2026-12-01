"""Command-line interface for the Savegame & Migration Toolkit (`savegame <subcommand>`).

Exit codes:
- `0`: Command succeeded and all integrity/schema/comparison/migration checks passed.
- `1`: Integrity mismatch, schema validation error, migration failure, or unintended data-loss regression.
- `2`: Invalid CLI usage, path/symlink/filename security block, limit breach, or missing write confirmation.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from savegame_migration import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from savegame_migration.python.format_codec import (
    parse_strict_json_bytes,
    serialize_pretty_json,
    verify_container_integrity,
)
from savegame_migration.python.migrations_and_diff import (
    build_reference_identity_registry,
    build_reference_migration_executor,
    build_reference_validators,
    compare_savegames,
)
from savegame_migration.python.safety_and_limits import (
    SavegameCorruptionError,
    SavegameError,
    SavegameLimitError,
    SavegameSecurityError,
    escape_html,
    reject_symlinks_in_chain,
    sanitize_csv_cell,
)
from savegame_migration.python.storage_and_backups import SavegameStorageManager


def _load_file_container(path: Path) -> dict[str, Any]:
    reject_symlinks_in_chain(path)
    if not path.is_file():
        raise SavegameError("missing_file", f"Savegame file not found: '{path.name}'.")
    return parse_strict_json_bytes(path.read_bytes())


def _render_slots_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    cols = [
        "profile_id",
        "slot_id",
        "display_name",
        "slot_kind",
        "schema_version",
        "transaction_generation",
        "size_bytes",
        "corrupted",
        "error_code",
    ]
    writer.writerow(cols)
    for r in rows:
        writer.writerow([sanitize_csv_cell(r.get(c)) for c in cols])
    return buf.getvalue()


def _render_html_report(summary_payload: dict[str, Any]) -> str:
    slots: list[dict[str, Any]] = summary_payload.get("slots", [])
    rows_html = "".join(
        f"<tr>"
        f"<td><code>{escape_html(s.get('profile_id', ''))}</code></td>"
        f"<td><code>{escape_html(s.get('slot_id', ''))}</code></td>"
        f"<td>{escape_html(s.get('display_name', ''))}</td>"
        f"<td>{escape_html(s.get('schema_version', ''))}</td>"
        f"<td>{escape_html(s.get('transaction_generation', ''))}</td>"
        f"<td>{escape_html('CORRUPTED (' + str(s.get('error_code')) + ')' if s.get('corrupted') else 'OK')}</td>"
        f"</tr>"
        for s in slots
    )
    tbody = rows_html or "<tr><td colspan='6'>No slots found.</td></tr>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>Savegame &amp; Migration Audit Report</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #0f172a; color: #e2e8f0; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 1rem; background: #1e293b; }}
  th, td {{ border: 1px solid #334155; padding: 0.55rem 0.75rem; text-align: left; }}
  th {{ background: #0f172a; }}
  code {{ color: #93c5fd; }}
</style>
</head>
<body>
  <h1>Elysium Savegame &amp; Migration Report (v{escape_html(summary_payload.get("toolkit_version", ""))})</h1>
  <p>Profiles: <strong>{escape_html(summary_payload.get("profile_count", 0))}</strong> &bull;
     Total Slots: <strong>{escape_html(len(slots))}</strong> &bull;
     Corrupted Slots: <strong>{escape_html(summary_payload.get("corrupted_count", 0))}</strong></p>
  <table>
    <thead><tr><th>Profile</th><th>Slot ID</th><th>Display Name</th><th>Schema</th><th>Gen</th><th>Status</th></tr></thead>
    <tbody>{tbody}</tbody>
  </table>
</body>
</html>
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="savegame",
        description="Elysium Godot 4 Savegame & Migration Toolkit CLI",
    )
    sub = p.add_subparsers(dest="command", required=True)

    # 1. list
    p_list = sub.add_parser("list", help="List profiles and save slots.")
    p_list.add_argument("--save-root", type=Path, required=True)
    p_list.add_argument("--profile", type=str, default=None)
    p_list.add_argument("--format", choices=("json", "csv"), default="json")

    # 2. inspect
    p_ins = sub.add_parser(
        "inspect", help="Read-only metadata & payload summary of a savegame."
    )
    p_ins.add_argument("--file", type=Path, required=True)

    # 3. validate
    p_val = sub.add_parser(
        "validate", help="Validate container integrity and payload schema."
    )
    p_val.add_argument("--file", type=Path, required=True)
    p_val.add_argument("--use-reference-schemas", action="store_true")
    p_val.add_argument("--fail-on-warnings", action="store_true")

    # 4. compare
    p_cmp = sub.add_parser(
        "compare", help="Compare two savegame files for structural/data-loss diffs."
    )
    p_cmp.add_argument("--base", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--fail-on-data-loss", action="store_true")
    p_cmp.add_argument("--output-json", type=Path, default=None)

    # 5. verify
    p_ver = sub.add_parser(
        "verify", help="Verify canonical SHA-256 checksum & container headers."
    )
    p_ver.add_argument("--file", type=Path, required=True)

    # 6. backups
    p_bak = sub.add_parser(
        "backups", help="List rotating backups and recovery plan for a slot."
    )
    p_bak.add_argument("--save-root", type=Path, required=True)
    p_bak.add_argument("--profile", type=str, required=True)
    p_bak.add_argument("--slot", type=str, required=True)

    # 7. recover
    p_rec = sub.add_parser(
        "recover", help="Restore a verified backup into a save slot."
    )
    p_rec.add_argument("--save-root", type=Path, required=True)
    p_rec.add_argument("--profile", type=str, required=True)
    p_rec.add_argument("--slot", type=str, required=True)
    p_rec.add_argument("--backup-file", type=str, default=None)
    p_rec.add_argument("--dry-run", action="store_true")
    p_rec.add_argument("--allow-overwrite-newer", action="store_true")
    p_rec.add_argument("--confirm-write", action="store_true")

    # 8. migrate
    p_mig = sub.add_parser(
        "migrate", help="Migrate a savegame to a target schema version."
    )
    p_mig.add_argument("--input", type=Path, required=True)
    p_mig.add_argument("--target-version", type=int, required=True)
    p_mig.add_argument("--output", type=Path, default=None)
    p_mig.add_argument("--dry-run", action="store_true")
    p_mig.add_argument("--allow-downgrade", action="store_true")
    p_mig.add_argument("--confirm-write", action="store_true")

    # 9. report
    p_rep = sub.add_parser(
        "report", help="Export JSON, CSV, and offline HTML savegame reports."
    )
    p_rep.add_argument("--save-root", type=Path, required=True)
    p_rep.add_argument("--output-dir", type=Path, required=True)
    p_rep.add_argument("--formats", type=str, default="json,csv,html")

    return p


def main(argv: Sequence[str] | None = None) -> int:
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    # Accept optional leading `savegame` token (`savegame list ...` or `list ...`)
    if raw_args and raw_args[0] == "savegame":
        raw_args = raw_args[1:]

    parser = build_parser()
    try:
        args = parser.parse_args(raw_args)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    try:
        cmd = str(args.command)
        if cmd == "list":
            mgr = SavegameStorageManager(args.save_root)
            profiles = (
                [args.profile]
                if args.profile
                else [p["profile_id"] for p in mgr.list_profiles()]
            )
            all_slots: list[dict[str, Any]] = []
            for pid in profiles:
                all_slots.extend(mgr.list_slots(str(pid)))
            if args.format == "csv":
                sys.stdout.write(_render_slots_csv(all_slots))
            else:
                sys.stdout.write(
                    json.dumps({"profiles": profiles, "slots": all_slots}, indent=2)
                    + "\n"
                )
            return 0

        if cmd == "inspect":
            doc = _load_file_container(args.file)
            integ_ok = True
            integ_err: str | None = None
            try:
                verify_container_integrity(doc)
            except SavegameCorruptionError as exc:
                integ_ok = False
                integ_err = exc.code
            info = {
                "format_version": doc.get("format_version"),
                "container_kind": doc.get("container_kind"),
                "schema_version": doc.get("schema_version"),
                "game_version": doc.get("game_version"),
                "profile_id": doc.get("profile_id"),
                "slot_id": doc.get("slot_id"),
                "slot_kind": doc.get("slot_kind"),
                "display_name": doc.get("display_name"),
                "transaction_generation": doc.get("transaction_generation"),
                "module_versions": doc.get("module_versions"),
                "integrity_valid": integ_ok,
                "integrity_error": integ_err,
                "payload_top_keys": sorted(doc.get("payload", {}).keys())
                if isinstance(doc.get("payload"), dict)
                else [],
            }
            sys.stdout.write(json.dumps(info, indent=2) + "\n")
            return 0 if integ_ok else 1

        if cmd == "verify":
            doc = _load_file_container(args.file)
            ver = verify_container_integrity(doc)
            sys.stdout.write(json.dumps(ver, indent=2) + "\n")
            return 0

        if cmd == "validate":
            doc = _load_file_container(args.file)
            verify_container_integrity(doc)
            findings_list: list[dict[str, Any]] = []
            if args.use_reference_schemas:
                validators = build_reference_validators()
                sv = int(doc.get("schema_version", 1))
                if sv not in validators:
                    raise SavegameError(
                        "unsupported_schema_version",
                        f"No reference schema validator for v{sv}.",
                    )
                _, fnds = validators[sv].validate_payload(doc["payload"])
                findings_list = [f.to_dict() for f in fnds]
            err_c = sum(1 for f in findings_list if f["severity"] == "error")
            warn_c = sum(1 for f in findings_list if f["severity"] == "warning")
            passed = err_c == 0 and (not args.fail_on_warnings or warn_c == 0)
            sys.stdout.write(
                json.dumps(
                    {
                        "passed": passed,
                        "error_count": err_c,
                        "warning_count": warn_c,
                        "findings": findings_list,
                    },
                    indent=2,
                )
                + "\n"
            )
            return 0 if passed else 1

        if cmd == "compare":
            b_doc = _load_file_container(args.base)
            c_doc = _load_file_container(args.candidate)
            diff = compare_savegames(
                b_doc, c_doc, identity_registry=build_reference_identity_registry()
            )
            if args.output_json is not None:
                reject_symlinks_in_chain(args.output_json.parent)
                args.output_json.parent.mkdir(parents=True, exist_ok=True)
                args.output_json.write_text(
                    json.dumps(diff, indent=2) + "\n", encoding="utf-8"
                )
            else:
                sys.stdout.write(json.dumps(diff, indent=2) + "\n")
            if args.fail_on_data_loss and diff["potential_unintended_data_loss"]:
                return 1
            return 0

        if cmd == "backups":
            mgr = SavegameStorageManager(args.save_root)
            plan = mgr.suggest_recovery_plan(args.profile, args.slot)
            plan["backups"] = mgr.list_backups(args.profile, args.slot)
            sys.stdout.write(json.dumps(plan, indent=2) + "\n")
            return 0

        if cmd == "recover":
            mgr = SavegameStorageManager(args.save_root)
            if args.dry_run:
                plan = mgr.suggest_recovery_plan(args.profile, args.slot)
                sys.stdout.write(
                    json.dumps({"dry_run": True, "plan": plan}, indent=2) + "\n"
                )
                return 0 if plan["recommended_backup"] is not None else 1
            if not args.confirm_write:
                raise SavegameSecurityError(
                    "write_confirmation_required",
                    "Pass --confirm-write (or --dry-run) to execute slot recovery.",
                )
            res = mgr.recover_slot(
                args.profile,
                args.slot,
                backup_filename=args.backup_file,
                allow_overwrite_newer_valid=bool(args.allow_overwrite_newer),
            )
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            return 0

        if cmd == "migrate":
            src_doc = _load_file_container(args.input)
            executor = build_reference_migration_executor()
            migrated_doc, mig_log = executor.migrate_container(
                src_doc,
                int(args.target_version),
                allow_downgrade=bool(args.allow_downgrade),
            )
            if args.dry_run:
                sys.stdout.write(
                    json.dumps({"dry_run": True, "migration_log": mig_log}, indent=2)
                    + "\n"
                )
                return 0
            if args.output is None or not args.confirm_write:
                raise SavegameSecurityError(
                    "write_confirmation_required",
                    "Non-dry-run migrate requires explicit --output <path> and --confirm-write.",
                )
            reject_symlinks_in_chain(args.output.parent)
            if args.output.resolve() == args.input.resolve():
                raise SavegameSecurityError(
                    "in_place_cli_migrate_prohibited",
                    "Specify a distinct --output path so original input file stays preserved.",
                )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                serialize_pretty_json(migrated_doc), encoding="utf-8"
            )
            sys.stdout.write(
                json.dumps(
                    {"written": args.output.name, "migration_log": mig_log}, indent=2
                )
                + "\n"
            )
            return 0

        if cmd == "report":
            reject_symlinks_in_chain(args.output_dir)
            if args.output_dir.resolve().is_relative_to(args.save_root.resolve()):
                raise SavegameSecurityError(
                    "overlapping_save_and_output",
                    "--output-dir must not reside inside --save-root.",
                )
            args.output_dir.mkdir(parents=True, exist_ok=True)
            mgr = SavegameStorageManager(args.save_root)
            profs = mgr.list_profiles()
            slots_all: list[dict[str, Any]] = []
            for pr in profs:
                slots_all.extend(mgr.list_slots(str(pr["profile_id"])))
            corrupted_c = sum(1 for s in slots_all if s["corrupted"])
            rep_obj = {
                "schema_version": REPORT_SCHEMA_VERSION,
                "toolkit_version": TOOLKIT_VERSION,
                "profile_count": len(profs),
                "slot_count": len(slots_all),
                "corrupted_count": corrupted_c,
                "slots": slots_all,
            }
            fmts = {
                t.strip().lower() for t in str(args.formats).split(",") if t.strip()
            }
            if "json" in fmts:
                (args.output_dir / "savegame_report.json").write_text(
                    json.dumps(rep_obj, indent=2) + "\n", encoding="utf-8"
                )
            if "csv" in fmts:
                (args.output_dir / "savegame_slots.csv").write_text(
                    _render_slots_csv(slots_all), encoding="utf-8"
                )
            if "html" in fmts:
                (args.output_dir / "savegame_report.html").write_text(
                    _render_html_report(rep_obj), encoding="utf-8"
                )
            sys.stdout.write(
                json.dumps({"written_formats": sorted(fmts)}, indent=2) + "\n"
            )
            return 0

        return 2
    except (SavegameSecurityError, SavegameLimitError) as exc:
        sys.stderr.write(f"[savegame][security_or_limit:{exc.code}] {exc.message}\n")
        return 2
    except SavegameError as exc:
        if exc.code in ("missing_file", "write_confirmation_required"):
            sys.stderr.write(f"[savegame][error:{exc.code}] {exc.message}\n")
            return 2
        sys.stderr.write(
            f"[savegame][validation_or_integrity:{exc.code}] {exc.message}\n"
        )
        return 1
