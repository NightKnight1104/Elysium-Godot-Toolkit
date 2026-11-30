"""Strict RFC 8259 JSON, console, and offline escaped HTML reports for PBR Material Toolkit."""

from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pbr_materials.python.io_safety import atomic_write_json, atomic_write_text

UTC_TZ = timezone(timedelta(0))
PBR_REPORT_SCHEMA_VERSION: int = 1


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _fmt_kib(num_bytes: int | None) -> str:
    if num_bytes is None:
        return "n/a"
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024.0 * 1024.0):.2f} MiB"
    return f"{num_bytes / 1024.0:.1f} KiB"


def build_pbr_report(
    title: str,
    material_name: str,
    analysis_dict: dict[str, Any] | None = None,
    preparation_dict: dict[str, Any] | None = None,
    provenance_dict: dict[str, Any] | None = None,
    godot_build_dict: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a machine-readable report dictionary with zero `NaN`/`Infinity` values."""
    valid = True
    if analysis_dict is not None and not bool(analysis_dict.get("valid", False)):
        valid = False

    return {
        "schema_version": PBR_REPORT_SCHEMA_VERSION,
        "title": title,
        "material_name": material_name,
        "generated_at_utc": datetime.now(UTC_TZ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "passed" if valid else "validation_failed",
        "analysis": analysis_dict,
        "preparation": preparation_dict,
        "provenance": provenance_dict,
        "godot_build": godot_build_dict,
    }


def format_pbr_console_summary(report: dict[str, Any]) -> str:
    """Render a compact, readable CLI summary."""
    lines = [
        f"=== {report['title']} [{report['material_name']}] ===",
        f"Status: {str(report['status']).upper()}",
    ]
    analysis = report.get("analysis")
    if isinstance(analysis, dict):
        counts = analysis.get("counts", {})
        mem = analysis.get("memory_estimate", {})
        lines.append(
            f"Validation: errors={counts.get('errors', 0)} "
            f"warnings={counts.get('warnings', 0)} info={counts.get('info', 0)}"
        )
        lines.append(
            "Estimated Memory (with mipmaps): "
            f"uncompressed={_fmt_kib(mem.get('total_uncompressed_with_mipmaps_bytes'))}, "
            f"desktop_vram={_fmt_kib(mem.get('total_estimated_desktop_vram_bytes'))}, "
            f"compat_mobile_vram={_fmt_kib(mem.get('total_estimated_compatibility_mobile_vram_bytes'))}"
        )
        for f in analysis.get("findings", []):
            sev = str(f.get("severity", "info")).upper()
            slot = f.get("slot") or "material"
            lines.append(f"  [{sev:<7}] ({slot}) {f.get('code')}: {f.get('message')}")

    prep = report.get("preparation")
    if isinstance(prep, dict):
        lines.append(
            f"Prepared {len(prep.get('generated_files', []))} texture(s) -> "
            f"target class {prep.get('material_type')}"
        )
        for step in prep.get("transformations", []):
            lines.append(f"  * {step}")

    prov = report.get("provenance")
    if isinstance(prov, dict):
        lines.append(
            f"Provenance: license='{prov.get('license_id')}' "
            f"({prov.get('license_status')}), author='{prov.get('author')}'"
        )

    gb = report.get("godot_build")
    if isinstance(gb, dict):
        lines.append(
            f"Godot Build [{gb.get('execution_kind')}]: {gb.get('tres_file')} "
            f"({gb.get('material_class')}, reload_verified={gb.get('tres_reload_verified')})"
        )
    return "\n".join(lines)


def render_pbr_html_report(report: dict[str, Any]) -> str:
    """Render an offline self-contained HTML report with escaped strings and preview images."""
    status = str(report.get("status", "passed"))
    badge_cls = "badge-pass" if status == "passed" else "badge-fail"

    findings_html = ""
    textures_html = ""
    analysis = report.get("analysis")
    if isinstance(analysis, dict):
        f_items = []
        for f in analysis.get("findings", []):
            sev = _esc(f.get("severity", "info"))
            f_items.append(
                f"<li class='sev-{sev}'><strong>[{sev.upper()}]</strong> "
                f"<code>{_esc(f.get('slot') or 'general')}</code> &mdash; "
                f"{_esc(f.get('message'))}</li>"
            )
        if f_items:
            findings_html = f"<h2>Validation Findings</h2><ul class='findings'>{''.join(f_items)}</ul>"

        rows = []
        recs = analysis.get("godot_import_recommendations", {})
        for slot_name, tinfo in analysis.get("textures", {}).items():
            mem = tinfo.get("memory_estimate", {})
            rec = recs.get(slot_name, {})
            rows.append(
                f"<tr>"
                f"<td><code>{_esc(slot_name)}</code></td>"
                f"<td>{_esc(tinfo.get('file'))}</td>"
                f"<td>{_esc(tinfo.get('width'))}&times;{_esc(tinfo.get('height'))} ({_esc(tinfo.get('channels'))}ch)</td>"
                f"<td>{_esc(tinfo.get('color_space_policy'))}</td>"
                f"<td>{_esc(_fmt_kib(mem.get('uncompressed_with_mipmaps_bytes')))}</td>"
                f"<td>{_esc(mem.get('recommended_desktop_format'))}: {_esc(_fmt_kib(mem.get('estimated_desktop_vram_bytes')))}</td>"
                f"<td>{_esc(rec.get('godot_import_hint', ''))}</td>"
                f"</tr>"
            )
        if rows:
            textures_html = f"""
            <h2>Texture Inventory &amp; VRAM Estimates (Analytical Estimates)</h2>
            <table>
              <thead>
                <tr>
                  <th>Slot</th><th>File</th><th>Dimensions</th><th>Domain</th>
                  <th>Uncompressed + Mips (Est.)</th><th>Desktop GPU VRAM (Est.)</th><th>Godot 4 Import Guidance</th>
                </tr>
              </thead>
              <tbody>{"".join(rows)}</tbody>
            </table>
            """

    prov_html = ""
    prov = report.get("provenance")
    if isinstance(prov, dict):
        prov_html = f"""
        <h2>Asset Provenance &amp; License Metadata</h2>
        <p class="muted">{_esc(prov.get("legal_notice"))}</p>
        <table>
          <tbody>
            <tr><th>Asset Name</th><td>{_esc(prov.get("asset_name"))}</td></tr>
            <tr><th>Author</th><td>{_esc(prov.get("author"))}</td></tr>
            <tr><th>Source</th><td>{_esc(prov.get("source_name"))}</td></tr>
            <tr><th>License</th><td>{_esc(prov.get("license_id"))} ({_esc(prov.get("license_status"))})</td></tr>
          </tbody>
        </table>
        """

    previews_html = ""
    gb = report.get("godot_build")
    if isinstance(gb, dict) and gb.get("previews"):
        cards = []
        for p in gb["previews"]:
            fname = _esc(p.get("file"))
            cam = _esc(p.get("camera") or "preview")
            cards.append(
                f"<figure class='img-card'><figcaption>{cam} ({fname})</figcaption>"
                f"<a href='{fname}'><img src='{fname}' alt='{cam}'></a></figure>"
            )
        previews_html = f"<h2>Rendered Godot 4 Material Previews</h2><div class='img-grid'>{''.join(cards)}</div>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(report.get("title"))} — {_esc(report.get("material_name"))}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; background: #0f141c; color: #e6edf5; margin: 0; padding: 24px; }}
    main {{ max-width: 1280px; margin: 0 auto; background: #171f2c; border: 1px solid #2a364b; border-radius: 10px; padding: 22px; }}
    .hdr {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #2a364b; padding-bottom: 12px; }}
    h1 {{ margin: 0; font-size: 1.35rem; }}
    h2 {{ font-size: 1.05rem; margin-top: 22px; color: #b8c7dc; }}
    .muted {{ color: #95a6be; font-size: 0.86rem; }}
    .badge {{ padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; }}
    .badge-pass {{ background: rgba(30,166,114,0.2); color: #5ce0a8; border: 1px solid #1ea672; }}
    .badge-fail {{ background: rgba(224,82,82,0.2); color: #ff8a8a; border: 1px solid #e05252; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; margin-top: 8px; }}
    th, td {{ border: 1px solid #2a364b; padding: 7px 9px; text-align: left; }}
    th {{ background: #111823; color: #9fb0c7; }}
    .findings {{ padding-left: 20px; font-size: 0.88rem; }}
    .sev-error {{ color: #ff8a8a; }}
    .sev-warning {{ color: #ffd07b; }}
    .sev-info {{ color: #9ec5fe; }}
    .img-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }}
    .img-card {{ margin: 0; background: #111823; border: 1px solid #2a364b; border-radius: 8px; padding: 8px; }}
    .img-card figcaption {{ font-size: 0.8rem; color: #9fb0c7; margin-bottom: 6px; }}
    .img-card img {{ width: 100%; height: auto; display: block; border-radius: 4px; }}
  </style>
</head>
<body>
  <main>
    <div class="hdr">
      <h1>{_esc(report.get("title"))} &mdash; <code>{_esc(report.get("material_name"))}</code></h1>
      <span class="badge {badge_cls}">{_esc(status.upper())}</span>
    </div>
    <p class="muted">Generated at {_esc(report.get("generated_at_utc"))} &middot; Offline self-contained HTML report</p>
    {findings_html}
    {textures_html}
    {prov_html}
    {previews_html}
  </main>
</body>
</html>
"""


def write_pbr_reports(
    report: dict[str, Any], output_dir: Path, write_html: bool = True
) -> tuple[Path, Path | None]:
    """Atomically write `pbr_report.json` (and optional `pbr_report.html`) to `output_dir`."""
    json_path = output_dir / "pbr_report.json"
    atomic_write_json(json_path, report)
    html_path: Path | None = None
    if write_html:
        html_path = output_dir / "pbr_report.html"
        atomic_write_text(html_path, render_pbr_html_report(report))
    return json_path, html_path
