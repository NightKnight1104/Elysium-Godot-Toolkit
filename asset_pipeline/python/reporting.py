"""Deterministic JSON, formula-safe CSV, and self-contained offline escaped HTML report writers."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from asset_pipeline.python.provenance_db import (
    render_attribution_csv,
    render_attribution_markdown,
)
from asset_pipeline.python.safety import (
    atomic_write_json,
    atomic_write_text,
    escape_html,
    sanitize_csv_cell,
)


def render_inventory_csv(audit_report: dict[str, Any]) -> str:
    """Render formula-injection-safe CSV inventory of all scanned assets and key metrics."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    headers = [
        "relative_path",
        "category",
        "extension",
        "supported",
        "size_bytes",
        "sha256",
        "measurement_precision",
        "vertex_count",
        "triangle_count",
        "material_count",
        "bone_count",
        "morph_target_count",
        "texture_width",
        "texture_height",
        "decoded_ram_bytes",
        "selected_gpu_format",
        "estimated_gpu_vram_bytes",
        "finding_count",
    ]
    writer.writerow(headers)

    for asset in audit_report.get("assets", []):
        geom = asset.get("geometry") or {}
        tex = asset.get("texture") or {}
        mem = tex.get("memory") or {}
        vram = mem.get("estimated_gpu_vram") or {}
        prec = (
            geom.get("measurement_precision")
            or mem.get("decoded_ram_precision")
            or "exact"
        )

        row = [
            asset.get("relative_path", ""),
            asset.get("category", ""),
            asset.get("extension", ""),
            asset.get("supported", False),
            asset.get("size_bytes", 0),
            asset.get("sha256") or "",
            prec,
            geom.get("vertex_count") if geom.get("vertex_count") is not None else "",
            geom.get("triangle_count")
            if geom.get("triangle_count") is not None
            else "",
            geom.get("material_count")
            if geom.get("material_count") is not None
            else "",
            geom.get("total_bone_count")
            if geom.get("total_bone_count") is not None
            else "",
            geom.get("morph_target_count")
            if geom.get("morph_target_count") is not None
            else "",
            tex.get("width") if tex.get("width") is not None else "",
            tex.get("height") if tex.get("height") is not None else "",
            mem.get("decoded_ram_bytes")
            if mem.get("decoded_ram_bytes") is not None
            else "",
            vram.get("selected_format") or "",
            (
                vram.get("selected_estimated_vram_bytes")
                if vram.get("selected_estimated_vram_bytes") is not None
                else ""
            ),
            len(asset.get("findings", [])),
        ]
        writer.writerow([sanitize_csv_cell(v) for v in row])
    return buf.getvalue()


def render_findings_csv(audit_report: dict[str, Any]) -> str:
    """Render formula-injection-safe CSV of all validation findings."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    headers = ["severity", "category", "code", "asset_path", "message"]
    writer.writerow(headers)
    for f in audit_report.get("findings", []):
        writer.writerow(
            [
                sanitize_csv_cell(f.get("severity", "")),
                sanitize_csv_cell(f.get("category", "")),
                sanitize_csv_cell(f.get("code", "")),
                sanitize_csv_cell(f.get("asset_path") or ""),
                sanitize_csv_cell(f.get("message", "")),
            ]
        )
    return buf.getvalue()


def _fmt_bytes(num: int | None) -> str:
    if num is None:
        return "N/A"
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024.0:.1f} KiB"
    return f"{num / (1024.0 * 1024.0):.2f} MiB"


def render_offline_html_report(audit_report: dict[str, Any]) -> str:
    """Render self-contained offline HTML report with strict HTML escaping on all untrusted strings."""
    summary = audit_report.get("summary", {})
    policy = audit_report.get("budget_policy", {})
    deps = audit_report.get("dependencies", {})
    prov = audit_report.get("provenance", {})

    status_badge = "PASSED" if summary.get("passed") else "ISSUES DETECTED"
    status_cls = "badge-pass" if summary.get("passed") else "badge-fail"

    finding_rows: list[str] = []
    for f in audit_report.get("findings", []):
        sev = escape_html(f.get("severity", "info"))
        finding_rows.append(
            f"<tr>"
            f"<td><span class='sev sev-{sev}'>{sev.upper()}</span></td>"
            f"<td><code>{escape_html(f.get('category', ''))}</code></td>"
            f"<td><code>{escape_html(f.get('code', ''))}</code></td>"
            f"<td><code>{escape_html(f.get('asset_path') or '(project)')}</code></td>"
            f"<td>{escape_html(f.get('message', ''))}</td>"
            f"</tr>"
        )
    findings_tbody = (
        "\n".join(finding_rows) or "<tr><td colspan='5'>No findings recorded.</td></tr>"
    )

    asset_rows: list[str] = []
    for a in audit_report.get("assets", []):
        geom = a.get("geometry") or {}
        tex = a.get("texture") or {}
        mem = tex.get("memory") or {}
        vram = mem.get("estimated_gpu_vram") or {}
        tris_txt = (
            str(geom["triangle_count"])
            if geom.get("triangle_count") is not None
            else (
                "unavailable"
                if geom.get("measurement_precision") == "unavailable"
                else "-"
            )
        )
        tex_txt = (
            f"{tex['width']}x{tex['height']} ({escape_html(tex.get('format', ''))})"
            if tex.get("width") is not None
            else "-"
        )
        vram_txt = _fmt_bytes(vram.get("selected_estimated_vram_bytes"))
        asset_rows.append(
            f"<tr>"
            f"<td><code>{escape_html(a.get('relative_path', ''))}</code></td>"
            f"<td>{escape_html(a.get('category', ''))}</td>"
            f"<td>{escape_html(_fmt_bytes(a.get('size_bytes', 0)))}</td>"
            f"<td>{escape_html(tris_txt)}</td>"
            f"<td>{tex_txt}</td>"
            f"<td>{escape_html(vram_txt)}</td>"
            f"<td><code>{escape_html((a.get('sha256') or '')[:12])}</code></td>"
            f"</tr>"
        )
    assets_tbody = (
        "\n".join(asset_rows) or "<tr><td colspan='7'>No assets scanned.</td></tr>"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Godot 4 Asset Pipeline &amp; Validation Audit Report</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem; background: #0f172a; color: #e2e8f0; line-height: 1.5; }}
  h1, h2 {{ color: #f8fafc; margin-top: 1.8rem; }}
  .header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; padding-bottom: 1rem; }}
  .badge {{ padding: 0.35rem 0.85rem; border-radius: 999px; font-weight: 700; font-size: 0.85rem; }}
  .badge-pass {{ background: #065f46; color: #a7f3d0; }}
  .badge-fail {{ background: #7f1d1d; color: #fecaca; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 1rem; margin: 1.25rem 0; }}
  .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 1rem; }}
  .card .k {{ font-size: 0.8rem; color: #94a3b8; text-transform: uppercase; }}
  .card .v {{ font-size: 1.35rem; font-weight: 700; margin-top: 0.25rem; color: #f8fafc; }}
  .notice {{ background: #1e293b; border-left: 4px solid #38bdf8; padding: 0.75rem 1rem; margin: 1rem 0; font-size: 0.9rem; color: #cbd5e1; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 0.75rem; background: #1e293b; font-size: 0.9rem; }}
  th, td {{ border: 1px solid #334155; padding: 0.55rem 0.75rem; text-align: left; vertical-align: top; }}
  th {{ background: #0f172a; color: #cbd5e1; }}
  code {{ font-family: ui-monospace, monospace; font-size: 0.85em; color: #93c5fd; }}
  .sev {{ padding: 0.15rem 0.45rem; border-radius: 4px; font-weight: 700; font-size: 0.75rem; }}
  .sev-error {{ background: #7f1d1d; color: #fecaca; }}
  .sev-warning {{ background: #78350f; color: #fde68a; }}
  .sev-info {{ background: #1e3a8a; color: #bfdbfe; }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <h1 style="margin:0;">Elysium Godot Toolkit — Asset Pipeline Audit</h1>
      <div style="color:#94a3b8;font-size:0.9rem;">
        Schema v{escape_html(audit_report.get("schema_version", ""))} &bull;
        Toolkit v{escape_html(audit_report.get("toolkit_version", ""))} &bull;
        Budget Profile: <code>{escape_html(policy.get("profile_name", ""))}</code> (starter example)
      </div>
    </div>
    <span class="badge {status_cls}">{status_badge}</span>
  </div>

  <div class="cards">
    <div class="card"><div class="k">Total Assets</div><div class="v">{escape_html(summary.get("total_files", 0))}</div></div>
    <div class="card"><div class="k">Errors / Warnings / Info</div><div class="v">{escape_html(summary.get("error_count", 0))} / {escape_html(summary.get("warning_count", 0))} / {escape_html(summary.get("info_count", 0))}</div></div>
    <div class="card"><div class="k">Exact Disk Size</div><div class="v">{escape_html(_fmt_bytes(summary.get("total_disk_bytes", 0)))}</div></div>
    <div class="card"><div class="k">Decoded Raster RAM</div><div class="v">{escape_html(_fmt_bytes(summary.get("total_decoded_ram_bytes", 0)))}</div></div>
    <div class="card"><div class="k">Estimated GPU VRAM</div><div class="v">{escape_html(_fmt_bytes(summary.get("total_estimated_gpu_vram_bytes", 0)))}</div></div>
    <div class="card"><div class="k">Exact Triangles</div><div class="v">{escape_html(summary.get("total_triangles_exact", 0))}</div></div>
  </div>

  <div class="notice">
    <strong>Measurement Honesty:</strong> Disk bytes and uncompressed raster RAM are exact. GPU VRAM figures are analytical block-compression estimates (not live GPU driver allocations; <code>measured_hardware_vram_bytes = null</code>).<br>
    <strong>Profile &amp; Provenance Notice:</strong> {escape_html(policy.get("disclaimer", ""))} {escape_html(prov.get("legal_disclaimer", ""))}
  </div>

  <h2>Validation Findings ({escape_html(len(audit_report.get("findings", [])))})</h2>
  <table>
    <thead><tr><th>Severity</th><th>Domain</th><th>Code</th><th>Asset</th><th>Message</th></tr></thead>
    <tbody>{findings_tbody}</tbody>
  </table>

  <h2>Asset Inventory ({escape_html(len(audit_report.get("assets", [])))})</h2>
  <table>
    <thead><tr><th>Relative Path</th><th>Category</th><th>Disk Size</th><th>Triangles</th><th>Texture</th><th>Est. GPU VRAM</th><th>SHA-256</th></tr></thead>
    <tbody>{assets_tbody}</tbody>
  </table>

  <h2>Dependency &amp; Provenance Overview</h2>
  <p>
    Directed Edges: <strong>{escape_html(deps.get("edge_count", 0))}</strong> &bull;
    Cycles: <strong>{escape_html(len(deps.get("cycles", [])))}</strong> &bull;
    Potential Uncertain Orphans: <strong>{escape_html(len(deps.get("potential_orphans", [])))}</strong> &bull;
    Documented Provenance Records: <strong>{escape_html(prov.get("documented_asset_count", 0))} / {escape_html(prov.get("tracked_asset_count", 0))}</strong>
  </p>
</body>
</html>
"""


def render_comparison_html_report(comparison: dict[str, Any]) -> str:
    """Render self-contained offline HTML report for audit-to-audit regression comparisons."""
    deltas = comparison.get("summary_deltas", {})
    status_badge = (
        "NO REGRESSION" if comparison.get("passed") else "REGRESSION DETECTED"
    )
    status_cls = "badge-pass" if comparison.get("passed") else "badge-fail"

    reasons_html = "".join(
        f"<li>{escape_html(r)}</li>" for r in comparison.get("failure_reasons", [])
    )
    reasons_block = (
        f"<ul>{reasons_html}</ul>"
        if reasons_html
        else "<p>All regression checks passed.</p>"
    )

    f_rows = "".join(
        f"<tr><td>{escape_html(f.get('severity', ''))}</td>"
        f"<td><code>{escape_html(f.get('code', ''))}</code></td>"
        f"<td><code>{escape_html(f.get('asset_path') or '(project)')}</code></td>"
        f"<td>{escape_html(f.get('message', ''))}</td></tr>"
        for f in comparison.get("new_findings", [])
    )
    f_tbody = f_rows or "<tr><td colspan='4'>No new findings introduced.</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>Asset Audit Regression Comparison</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #0f172a; color: #e2e8f0; }}
  .badge {{ padding: 0.35rem 0.85rem; border-radius: 999px; font-weight: 700; }}
  .badge-pass {{ background: #065f46; color: #a7f3d0; }}
  .badge-fail {{ background: #7f1d1d; color: #fecaca; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 1rem; background: #1e293b; }}
  th, td {{ border: 1px solid #334155; padding: 0.5rem 0.75rem; text-align: left; }}
  code {{ color: #93c5fd; }}
</style>
</head>
<body>
  <h1>Asset Pipeline Regression Comparison <span class="badge {status_cls}">{status_badge}</span></h1>
  {reasons_block}
  <p>
    Added: <strong>{escape_html(deltas.get("added_asset_count", 0))}</strong> &bull;
    Removed: <strong>{escape_html(deltas.get("removed_asset_count", 0))}</strong> &bull;
    Modified: <strong>{escape_html(deltas.get("modified_asset_count", 0))}</strong> &bull;
    Triangle Delta: <strong>{escape_html(deltas.get("total_triangles_delta", 0))}</strong> &bull;
    Est. VRAM Delta: <strong>{escape_html(_fmt_bytes(deltas.get("total_estimated_gpu_vram_delta_bytes", 0)))}</strong>
  </p>
  <h2>New Findings ({escape_html(len(comparison.get("new_findings", [])))})</h2>
  <table>
    <thead><tr><th>Severity</th><th>Code</th><th>Asset</th><th>Message</th></tr></thead>
    <tbody>{f_tbody}</tbody>
  </table>
</body>
</html>
"""


def write_audit_bundle(
    output_dir: Path,
    audit_report: dict[str, Any],
    formats: tuple[str, ...] = ("json", "csv", "html"),
) -> dict[str, str]:
    """Atomically write requested audit report artifacts into `output_dir`."""
    written: dict[str, str] = {}
    if "json" in formats:
        jp = output_dir / "audit_report.json"
        atomic_write_json(jp, audit_report)
        written["audit_json"] = jp.name
    if "csv" in formats:
        inv_p = output_dir / "inventory.csv"
        fnd_p = output_dir / "findings.csv"
        atomic_write_text(inv_p, render_inventory_csv(audit_report))
        atomic_write_text(fnd_p, render_findings_csv(audit_report))
        written["inventory_csv"] = inv_p.name
        written["findings_csv"] = fnd_p.name
        if audit_report.get("provenance", {}).get("database_loaded"):
            att_csv = output_dir / "attribution.csv"
            att_md = output_dir / "ATTRIBUTION.md"
            atomic_write_text(
                att_csv, render_attribution_csv(audit_report["provenance"])
            )
            atomic_write_text(
                att_md, render_attribution_markdown(audit_report["provenance"])
            )
            written["attribution_csv"] = att_csv.name
            written["attribution_markdown"] = att_md.name
    if "html" in formats:
        hp = output_dir / "report.html"
        atomic_write_text(hp, render_offline_html_report(audit_report))
        written["report_html"] = hp.name
    return written
