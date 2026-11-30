"""SPDX-aware asset provenance & license database validator and deterministic attribution exporter."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from asset_pipeline.python.safety import (
    AssetPipelineError,
    reject_symlinks_in_chain,
    sanitize_csv_cell,
)
from asset_pipeline.python.scanner import ScanInventoryResult

LEGAL_DISCLAIMER: str = (
    "Technical provenance & license metadata check only — NOT legal advice. "
    "Verify license terms, sublicensing clauses, and redistribution rights with qualified review."
)

# Common SPDX identifiers and metadata: `(requires_attribution, non_commercial_or_restricted)`
KNOWN_SPDX_LICENSES: dict[str, tuple[bool, bool]] = {
    "CC0-1.0": (False, False),
    "Unlicense": (False, False),
    "0BSD": (False, False),
    "MIT": (True, False),
    "Apache-2.0": (True, False),
    "BSD-2-Clause": (True, False),
    "BSD-3-Clause": (True, False),
    "ISC": (True, False),
    "Zlib": (True, False),
    "OFL-1.1": (True, False),
    "CC-BY-3.0": (True, False),
    "CC-BY-4.0": (True, False),
    "CC-BY-SA-3.0": (True, False),
    "CC-BY-SA-4.0": (True, False),
    "LGPL-2.1-only": (True, False),
    "LGPL-3.0-only": (True, False),
    "GPL-3.0-only": (True, False),
    "MPL-2.0": (True, False),
    "CC-BY-NC-4.0": (True, True),
    "CC-BY-NC-SA-4.0": (True, True),
    "CC-BY-ND-4.0": (True, True),
    "CC-BY-NC-ND-4.0": (True, True),
}

_CUSTOM_LICENSEREF_RE = re.compile(r"^LicenseRef-[A-Za-z0-9.-]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

REQUIRED_RECORD_FIELDS: tuple[str, ...] = (
    "asset_name",
    "relative_path",
    "source_url",
    "author",
    "source_version",
    "license_id",
    "attribution_requirements",
    "acquired_date",
    "original_sha256",
    "current_sha256",
    "modification_history",
    "verification_status",
    "redistribution_confirmed",
    "notes",
)

# Sidecars like `.import` inherit provenance from their primary source asset rather than requiring duplicate DB rows:
_SIDECAR_CATEGORIES: frozenset[str] = frozenset(
    {"godot_import", "gltf_buffer", "unsupported"}
)


def load_provenance_database(db_path: Path) -> list[dict[str, Any]]:
    """Load and structurally validate a provenance JSON database."""
    reject_symlinks_in_chain(db_path)
    if not db_path.is_file():
        raise AssetPipelineError(
            "missing_provenance_db", f"Provenance database not found: '{db_path.name}'."
        )
    try:
        raw = json.loads(db_path.read_text(encoding="utf-8", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AssetPipelineError(
            "corrupted_provenance_db",
            f"Malformed provenance JSON in '{db_path.name}': {exc}",
        ) from exc

    if isinstance(raw, dict):
        records = raw.get("assets", [])
    elif isinstance(raw, list):
        records = raw
    else:
        raise AssetPipelineError(
            "invalid_provenance_db",
            "Provenance JSON root must be an object with 'assets' or a list.",
        )

    if not isinstance(records, list):
        raise AssetPipelineError(
            "invalid_provenance_db", "'assets' field must be an array."
        )

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(records):
        if not isinstance(item, dict):
            raise AssetPipelineError(
                "invalid_provenance_record",
                f"Provenance record at index {idx} must be an object.",
            )
        rec: dict[str, Any] = {}
        for k in REQUIRED_RECORD_FIELDS:
            if k == "modification_history":
                val = item.get(k, [])
                rec[k] = list(val) if isinstance(val, list) else [str(val)]
            elif k == "redistribution_confirmed":
                raw_bool = item.get(k, False)
                if not isinstance(raw_bool, bool):
                    raise AssetPipelineError(
                        "invalid_provenance_record",
                        f"Record {idx} 'redistribution_confirmed' must be a boolean.",
                    )
                rec[k] = raw_bool
            else:
                rec[k] = str(item.get(k, "") or "").strip()
        normalized.append(rec)
    return normalized


def validate_provenance(
    inventory: ScanInventoryResult,
    records: list[dict[str, Any]] | None,
    strict_provenance: bool = False,
) -> dict[str, Any]:
    """Validate provenance records against scanned assets without inferring licenses from names/URLs."""
    findings: list[dict[str, Any]] = []
    missing_sev = "error" if strict_provenance else "warning"

    inv_by_path = {e.relative_path: e for e in inventory.entries}
    trackable_paths = sorted(
        e.relative_path
        for e in inventory.entries
        if e.category not in _SIDECAR_CATEGORIES
    )

    if records is None:
        return {
            "database_loaded": False,
            "legal_disclaimer": LEGAL_DISCLAIMER,
            "tracked_asset_count": len(trackable_paths),
            "documented_asset_count": 0,
            "undocumented_asset_count": len(trackable_paths),
            "records": [],
            "findings": (
                [
                    {
                        "severity": "error",
                        "code": "missing_provenance_database",
                        "asset_path": None,
                        "message": "Strict provenance requested, but no provenance database was provided.",
                    }
                ]
                if strict_provenance
                else []
            ),
        }

    records_by_path: dict[str, list[dict[str, Any]]] = {}
    licenses_by_sha: dict[str, set[str]] = {}

    for rec in records:
        rel_p = rec["relative_path"]
        if not rel_p:
            findings.append(
                {
                    "severity": "error",
                    "code": "invalid_provenance_record",
                    "asset_path": None,
                    "message": f"Provenance entry for '{rec['asset_name']}' is missing relative_path.",
                }
            )
            continue
        records_by_path.setdefault(rel_p, []).append(rec)

        cur_sha = rec["current_sha256"].lower()
        lic_id = rec["license_id"]
        if cur_sha and lic_id:
            licenses_by_sha.setdefault(cur_sha, set()).add(lic_id)

    for sha, lic_set in sorted(licenses_by_sha.items()):
        if len(lic_set) > 1:
            findings.append(
                {
                    "severity": "error",
                    "code": "conflicting_license_for_identical_sha256",
                    "asset_path": None,
                    "message": (
                        f"Identical SHA-256 '{sha[:16]}...' has conflicting license_id entries: "
                        f"{sorted(lic_set)}."
                    ),
                }
            )

    documented_count = 0
    validated_records: list[dict[str, Any]] = []

    for rel_p in trackable_paths:
        inv_entry = inv_by_path[rel_p]
        matched = records_by_path.get(rel_p, [])
        if not matched:
            findings.append(
                {
                    "severity": missing_sev,
                    "code": "missing_provenance_record",
                    "asset_path": rel_p,
                    "message": (
                        f"Asset '{rel_p}' has no provenance/license record "
                        "(toolkit never guesses licenses from filenames or URLs)."
                    ),
                }
            )
            continue

        documented_count += 1
        if len(matched) > 1:
            findings.append(
                {
                    "severity": "error",
                    "code": "duplicate_provenance_entry",
                    "asset_path": rel_p,
                    "message": f"Asset '{rel_p}' has {len(matched)} duplicate provenance entries.",
                }
            )

        rec = dict(matched[0])
        lic_id = rec["license_id"]
        attr_req = rec["attribution_requirements"]
        orig_sha = rec["original_sha256"].lower()
        cur_sha = rec["current_sha256"].lower()
        actual_sha = (inv_entry.sha256 or "").lower()
        acq_date = rec["acquired_date"]
        ver_status = rec["verification_status"]

        if not lic_id:
            findings.append(
                {
                    "severity": "error",
                    "code": "missing_license_id",
                    "asset_path": rel_p,
                    "message": f"Provenance record for '{rel_p}' is missing SPDX license_id.",
                }
            )
        elif lic_id in KNOWN_SPDX_LICENSES:
            needs_attr, is_restricted = KNOWN_SPDX_LICENSES[lic_id]
            if needs_attr and not attr_req:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "missing_attribution_requirements",
                        "asset_path": rel_p,
                        "message": (
                            f"License '{lic_id}' on '{rel_p}' requires attribution, "
                            "but 'attribution_requirements' is empty."
                        ),
                    }
                )
            if is_restricted:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "restricted_spdx_license",
                        "asset_path": rel_p,
                        "message": (
                            f"Asset '{rel_p}' uses restricted license '{lic_id}' "
                            "(NonCommercial / NoDerivatives)."
                        ),
                    }
                )
        elif not _CUSTOM_LICENSEREF_RE.match(lic_id):
            findings.append(
                {
                    "severity": "warning",
                    "code": "unrecognized_spdx_license",
                    "asset_path": rel_p,
                    "message": (
                        f"License '{lic_id}' on '{rel_p}' is not in the standard SPDX catalog "
                        "and does not use 'LicenseRef-<Name>'."
                    ),
                }
            )

        if not rec["author"]:
            findings.append(
                {
                    "severity": "warning",
                    "code": "missing_provenance_author",
                    "asset_path": rel_p,
                    "message": f"Provenance record for '{rel_p}' is missing 'author'.",
                }
            )

        if acq_date and not _ISO_DATE_RE.match(acq_date):
            findings.append(
                {
                    "severity": "warning",
                    "code": "invalid_acquired_date",
                    "asset_path": rel_p,
                    "message": f"Provenance 'acquired_date' ('{acq_date}') is not YYYY-MM-DD.",
                }
            )

        if not cur_sha or not _SHA256_RE.match(cur_sha):
            findings.append(
                {
                    "severity": "warning",
                    "code": "invalid_provenance_sha256",
                    "asset_path": rel_p,
                    "message": f"Provenance 'current_sha256' for '{rel_p}' is missing or invalid.",
                }
            )
        elif actual_sha and cur_sha != actual_sha:
            findings.append(
                {
                    "severity": "error",
                    "code": "provenance_checksum_mismatch",
                    "asset_path": rel_p,
                    "message": (
                        f"Asset '{rel_p}' SHA-256 on disk ({actual_sha[:12]}...) does not match "
                        f"provenance current_sha256 ({cur_sha[:12]}...)."
                    ),
                }
            )

        if (
            orig_sha
            and _SHA256_RE.match(orig_sha)
            and actual_sha
            and orig_sha != actual_sha
            and not rec["modification_history"]
        ):
            findings.append(
                {
                    "severity": "warning",
                    "code": "unrecorded_asset_modification",
                    "asset_path": rel_p,
                    "message": (
                        f"Asset '{rel_p}' differs from original_sha256, but modification_history is empty."
                    ),
                }
            )

        if not rec["redistribution_confirmed"]:
            findings.append(
                {
                    "severity": missing_sev,
                    "code": "redistribution_not_confirmed",
                    "asset_path": rel_p,
                    "message": f"Redistribution rights are not confirmed for '{rel_p}'.",
                }
            )

        if ver_status not in ("verified", "pending_review", "self_authored"):
            findings.append(
                {
                    "severity": "info",
                    "code": "unverified_provenance_status",
                    "asset_path": rel_p,
                    "message": (
                        f"Provenance verification_status for '{rel_p}' is '{ver_status or 'unset'}'."
                    ),
                }
            )

        rec["disk_sha256"] = actual_sha or None
        rec["checksum_matches_disk"] = bool(actual_sha and cur_sha == actual_sha)
        validated_records.append(rec)

    # Check for stale records referencing files no longer in the scanned inventory
    for rel_p in sorted(records_by_path):
        if rel_p not in inv_by_path:
            findings.append(
                {
                    "severity": "warning",
                    "code": "stale_provenance_record",
                    "asset_path": rel_p,
                    "message": f"Provenance database references non-existent/unscanned file '{rel_p}'.",
                }
            )

    validated_records.sort(key=lambda r: str(r["relative_path"]))
    return {
        "database_loaded": True,
        "legal_disclaimer": LEGAL_DISCLAIMER,
        "tracked_asset_count": len(trackable_paths),
        "documented_asset_count": documented_count,
        "undocumented_asset_count": len(trackable_paths) - documented_count,
        "records": validated_records,
        "findings": findings,
    }


def render_attribution_markdown(provenance_report: dict[str, Any]) -> str:
    """Render deterministic third-party attribution & provenance Markdown document."""
    lines = [
        "# Asset Attribution & Provenance Summary",
        "",
        f"> **Notice:** {LEGAL_DISCLAIMER}",
        "",
    ]
    records: list[dict[str, Any]] = provenance_report.get("records", [])
    if not records:
        lines.append("_No documented provenance records available._")
        lines.append("")
        return "\n".join(lines)

    for rec in records:
        lines.append(
            f"## `{rec['relative_path']}` — {rec['asset_name'] or Path(rec['relative_path']).name}"
        )
        lines.append("")
        lines.append(f"- **Author:** {rec['author'] or 'Unspecified'}")
        lines.append(f"- **License (SPDX):** `{rec['license_id'] or 'UNSPECIFIED'}`")
        lines.append(f"- **Source URL:** {rec['source_url'] or 'N/A'}")
        lines.append(f"- **Source Version:** {rec['source_version'] or 'N/A'}")
        lines.append(
            f"- **Attribution Notice:** {rec['attribution_requirements'] or 'None specified'}"
        )
        lines.append(
            f"- **Redistribution Confirmed:** `{'true' if rec['redistribution_confirmed'] else 'false'}`"
        )
        lines.append(f"- **SHA-256:** `{rec['current_sha256'] or 'N/A'}`")
        if rec.get("modification_history"):
            mods = "; ".join(str(m) for m in rec["modification_history"])
            lines.append(f"- **Modifications:** {mods}")
        lines.append("")

    return "\n".join(lines)


def render_attribution_csv(provenance_report: dict[str, Any]) -> str:
    """Render formula-injection-safe CSV inventory of provenance & license records."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    headers = [
        "relative_path",
        "asset_name",
        "author",
        "license_id",
        "redistribution_confirmed",
        "verification_status",
        "source_url",
        "source_version",
        "acquired_date",
        "current_sha256",
        "checksum_matches_disk",
        "attribution_requirements",
    ]
    writer.writerow(headers)
    for rec in provenance_report.get("records", []):
        writer.writerow([sanitize_csv_cell(rec.get(col, "")) for col in headers])
    return buf.getvalue()
