"""Machine-readable asset provenance and license tracking for processed PBR materials.

Important note:
- Provenance manifests record contributor-supplied attribution, source URLs, license
  identifiers, transformation history, and cryptographic SHA-256 checksums.
- Missing or unknown license fields are flagged explicitly (`license_status =
  "missing_or_unknown"`). This software never claims legal verification of upstream rights.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

UTC_TZ = timezone(timedelta(0))
PROVENANCE_SCHEMA_VERSION: int = 1
LEGAL_NON_GUARANTEE_NOTICE: str = (
    "This provenance manifest records user-provided attribution metadata and SHA-256 "
    "file checksums. It does not constitute legal advice or an automated guarantee of "
    "copyright/license validity."
)


def _clean_optional_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


@dataclass(frozen=True)
class AssetProvenance:
    """User-supplied upstream origin and licensing metadata for a PBR material set."""

    asset_name: str
    author: str = ""
    source_name: str = ""
    download_url: str = ""
    license_id: str = ""
    license_url: str = ""
    notes: str = ""

    @property
    def is_license_complete(self) -> bool:
        lic = self.license_id.lower()
        return bool(lic) and lic not in (
            "unknown",
            "missing",
            "unspecified",
            "none",
            "tbd",
        )

    @property
    def is_attribution_complete(self) -> bool:
        return (
            self.is_license_complete
            and bool(self.author)
            and self.author.lower() not in ("unknown", "missing")
            and bool(self.source_name)
            and self.source_name.lower() not in ("unknown", "missing")
        )

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], default_name: str = "material"
    ) -> AssetProvenance:
        return cls(
            asset_name=_clean_optional_str(data.get("asset_name")) or default_name,
            author=_clean_optional_str(data.get("author")),
            source_name=_clean_optional_str(data.get("source_name")),
            download_url=_clean_optional_str(data.get("download_url")),
            license_id=_clean_optional_str(data.get("license_id")),
            license_url=_clean_optional_str(data.get("license_url")),
            notes=_clean_optional_str(data.get("notes")),
        )


def build_provenance_record(
    provenance: AssetProvenance,
    source_files: list[dict[str, Any]],
    transformations: list[str],
    generated_files: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a machine-readable provenance dictionary with explicit missing-license warnings."""
    warnings: list[str] = []
    if not provenance.is_license_complete:
        warnings.append(
            "License identifier is missing or unknown; verify upstream license terms before "
            "redistribution."
        )
    if not provenance.author or provenance.author.lower() in ("unknown", "missing"):
        warnings.append("Author/creator attribution is missing or marked unknown.")
    if not provenance.source_name or provenance.source_name.lower() in (
        "unknown",
        "missing",
    ):
        warnings.append("Upstream source name is missing or marked unknown.")

    return {
        "schema_version": PROVENANCE_SCHEMA_VERSION,
        "generated_at_utc": datetime.now(UTC_TZ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "legal_notice": LEGAL_NON_GUARANTEE_NOTICE,
        "asset_name": provenance.asset_name,
        "author": provenance.author or "unknown",
        "source_name": provenance.source_name or "unknown",
        "download_url": provenance.download_url or None,
        "license_id": provenance.license_id or "unknown",
        "license_url": provenance.license_url or None,
        "license_status": (
            "declared" if provenance.is_license_complete else "missing_or_unknown"
        ),
        "attribution_complete": provenance.is_attribution_complete,
        "provenance_warnings": warnings,
        "notes": provenance.notes or None,
        "source_files": source_files,
        "transformations_applied": transformations,
        "generated_files": generated_files,
    }
