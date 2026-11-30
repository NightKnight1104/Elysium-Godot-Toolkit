"""Safe, offline JSON, console, and HTML report generation for visual regression runs.

Security & privacy properties:
- Zero external CSS, font, script, or CDN dependencies (100% offline self-contained HTML).
- Every string interpolated into HTML passes through `html.escape(..., quote=True)`.
- File paths in JSON and HTML reports are normalized to report-relative or sanitized
  basenames so confidential local machine paths (`/home/...`, `/Users/...`, `/tmp/...`)
  are never published.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

UTC_TZ = timezone(timedelta(0))

REPORT_SCHEMA_VERSION: int = 1


def sanitize_display_path(
    target: Path | str | None, relative_root: Path | None = None
) -> str:
    """Return a clean relative POSIX path without leaking host-specific parent directories."""
    if target is None:
        return ""
    p = Path(target)
    if relative_root is not None:
        try:
            return p.resolve().relative_to(relative_root.resolve()).as_posix()
        except ValueError:
            pass
    # Never expose multi-directory absolute host paths; keep only safe filename
    return p.name


def build_suite_report(
    title: str,
    entries: list[dict[str, Any]],
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate individual comparison records into a structured suite report."""
    counts = {
        "total": len(entries),
        "passed": 0,
        "regression": 0,
        "incompatible_environment": 0,
        "missing_baseline": 0,
        "corrupted_baseline": 0,
        "execution_error": 0,
    }
    for item in entries:
        st = str(item.get("status", "execution_error"))
        if st in counts:
            counts[st] += 1
        else:
            counts["execution_error"] += 1

    technical_failures = (
        counts["incompatible_environment"]
        + counts["missing_baseline"]
        + counts["corrupted_baseline"]
        + counts["execution_error"]
    )
    if counts["total"] == 0 or technical_failures > 0:
        overall_status = "error"
        recommended_exit_code = 2
    elif counts["regression"] > 0:
        overall_status = "regression"
        recommended_exit_code = 1
    else:
        overall_status = "passed"
        recommended_exit_code = 0

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "title": title,
        "generated_at_utc": datetime.now(UTC_TZ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall_status": overall_status,
        "exit_code": recommended_exit_code,
        "summary_counts": counts,
        "metadata": metadata or {},
        "entries": entries,
    }


def format_console_summary(report: dict[str, Any]) -> str:
    """Render a concise human-readable terminal table."""
    counts = report["summary_counts"]
    lines = [
        f"=== {report['title']} ===",
        (
            f"Overall: {report['overall_status'].upper()} (exit={report['exit_code']}) | "
            f"total={counts['total']} passed={counts['passed']} "
            f"regressions={counts['regression']} "
            f"env_mismatch={counts['incompatible_environment']} "
            f"missing_base={counts['missing_baseline']} "
            f"corrupt_base={counts['corrupted_baseline']} "
            f"errors={counts['execution_error']}"
        ),
    ]
    for item in report.get("entries", []):
        cid = str(item.get("id", "item"))
        st = str(item.get("status", "unknown")).upper()
        metrics = item.get("metrics")
        if isinstance(metrics, dict):
            psnr_str = (
                "inf"
                if metrics.get("psnr_is_infinite")
                else f"{metrics.get('psnr_db', 0.0):.2f}dB"
            )
            ssim_val = metrics.get("ssim")
            ssim_str = (
                f"{ssim_val:.5f}" if isinstance(ssim_val, (int, float)) else "n/a"
            )
            detail = (
                f"MAE={metrics['mae']:.4f} RMSE={metrics['rmse']:.4f} "
                f"PSNR={psnr_str} SSIM={ssim_str} "
                f"changed={metrics['changed_pixel_ratio'] * 100.0:.3f}%"
            )
        else:
            detail = "; ".join(str(r) for r in item.get("reasons", [])) or "no metrics"
        lines.append(f"  [{st:<24}] {cid}: {detail}")
    return "\n".join(lines)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _badge_class(status: str) -> str:
    if status == "passed":
        return "badge-pass"
    if status == "regression":
        return "badge-reg"
    return "badge-err"


def render_html_report(report: dict[str, Any]) -> str:
    """Render a self-contained offline HTML report with escaped strings and relative image links."""
    counts = report["summary_counts"]
    overall = str(report.get("overall_status", "error"))

    cards_html: list[str] = []
    for entry in report.get("entries", []):
        cid = _esc(entry.get("id", "comparison"))
        status = str(entry.get("status", "execution_error"))
        badge_cls = _badge_class(status)
        reasons = entry.get("reasons", [])
        env_summary = entry.get("environment_summary", {})
        metrics = entry.get("metrics")
        artifacts = entry.get("artifacts", {})

        env_bits: list[str] = []
        for k in (
            "engine_version",
            "rendering_method",
            "rendering_driver",
            "graphics_profile",
        ):
            if env_summary.get(k):
                env_bits.append(
                    f"<span><strong>{_esc(k)}:</strong> {_esc(env_summary[k])}</span>"
                )
        env_line = (
            " &middot; ".join(env_bits)
            if env_bits
            else "<span>Standalone image comparison</span>"
        )

        reasons_block = ""
        if reasons:
            items = "".join(f"<li>{_esc(r)}</li>" for r in reasons)
            reasons_block = f"<ul class='reasons'>{items}</ul>"

        metrics_block = ""
        if isinstance(metrics, dict):
            dims = metrics.get("dimensions", {})
            cov = metrics.get("coverage", {})
            psnr_txt = (
                "&infin; (exact)"
                if metrics.get("psnr_is_infinite")
                else f"{metrics.get('psnr_db', 0.0):.2f} dB"
            )
            ssim_v = metrics.get("ssim")
            ssim_txt = (
                f"{ssim_v:.6f}"
                if isinstance(ssim_v, (int, float))
                else _esc(metrics.get("ssim_reason", "n/a"))
            )
            peak = metrics.get("peak_difference_pixel", {})
            metrics_block = f"""
            <table class="metrics-table">
              <thead>
                <tr>
                  <th>Resolution</th>
                  <th>Color Space</th>
                  <th>Active Pixels</th>
                  <th>Exact</th>
                  <th>Max &Delta;</th>
                  <th>Changed %</th>
                  <th>MAE</th>
                  <th>RMSE</th>
                  <th>PSNR</th>
                  <th>SSIM</th>
                  <th>Peak (x,y)</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>{_esc(dims.get("width"))}&times;{_esc(dims.get("height"))} ({_esc(dims.get("channels"))}ch)</td>
                  <td>{_esc(metrics.get("color_space"))}</td>
                  <td>{_esc(cov.get("active_pixels"))}/{_esc(cov.get("total_pixels"))} ({float(cov.get("active_pixel_ratio", 0.0)) * 100.0:.1f}%)</td>
                  <td>{_esc(metrics.get("exact_match"))}</td>
                  <td>{_esc(metrics.get("max_channel_diff"))}</td>
                  <td>{float(metrics.get("changed_pixel_ratio", 0.0)) * 100.0:.4f}%</td>
                  <td>{float(metrics.get("mae", 0.0)):.4f}</td>
                  <td>{float(metrics.get("rmse", 0.0)):.4f}</td>
                  <td>{psnr_txt}</td>
                  <td>{ssim_txt}</td>
                  <td>({_esc(peak.get("x"))}, {_esc(peak.get("y"))})</td>
                </tr>
              </tbody>
            </table>
            """

        images_block = ""
        if isinstance(artifacts, dict) and artifacts.get("reference_png"):
            img_panels: list[str] = []
            for key, label in (
                ("reference_png", "Reference"),
                ("candidate_png", "Candidate"),
                ("heatmap_png", "Diff Heatmap (Fixed 0..255)"),
                ("highlight_overlay_png", "Tolerance Highlight"),
                ("pixel_diff_png", "Raw |I - J| (Unnormalized)"),
                ("hotspot_zoom_png", "4x Peak Hotspot Zoom"),
            ):
                rel_src = artifacts.get(key)
                if rel_src:
                    safe_src = _esc(rel_src)
                    img_panels.append(
                        f"<figure class='img-card'>"
                        f"<figcaption>{_esc(label)}</figcaption>"
                        f"<a href='{safe_src}'><img src='{safe_src}' alt='{_esc(label)}' loading='lazy'></a>"
                        f"</figure>"
                    )
            images_block = f"<div class='img-grid'>{''.join(img_panels)}</div>"

        cards_html.append(
            f"""
            <section class="entry-card">
              <div class="entry-header">
                <h2>{cid}</h2>
                <span class="badge {badge_cls}">{_esc(status.upper())}</span>
              </div>
              <div class="env-meta">{env_line}</div>
              {reasons_block}
              {metrics_block}
              {images_block}
            </section>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(report.get("title", "Visual Regression Report"))}</title>
  <style>
    :root {{
      --bg: #0f141c;
      --panel: #171f2c;
      --border: #2a364b;
      --text: #e6edf5;
      --muted: #9fb0c7;
      --pass: #1ea672;
      --reg: #e05252;
      --err: #d9822b;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }}
    header {{
      max-width: 1440px;
      margin: 0 auto 24px auto;
      padding: 20px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
    }}
    h1 {{ margin: 0 0 8px 0; font-size: 1.45rem; }}
    .sub {{ color: var(--muted); font-size: 0.9rem; }}
    .summary-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
      gap: 12px;
      margin-top: 16px;
    }}
    .stat-box {{
      background: #111823;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 14px;
    }}
    .stat-box .num {{ font-size: 1.35rem; font-weight: 700; }}
    .stat-box .lbl {{ font-size: 0.8rem; color: var(--muted); }}
    main {{ max-width: 1440px; margin: 0 auto; display: flex; flex-direction: column; gap: 20px; }}
    .entry-card {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px 20px;
    }}
    .entry-header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 8px;
    }}
    .entry-header h2 {{ margin: 0; font-size: 1.12rem; word-break: break-all; }}
    .badge {{
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 700;
      letter-spacing: 0.03em;
    }}
    .badge-pass {{ background: rgba(30,166,114,0.2); color: #5ce0a8; border: 1px solid var(--pass); }}
    .badge-reg {{ background: rgba(224,82,82,0.2); color: #ff8a8a; border: 1px solid var(--reg); }}
    .badge-err {{ background: rgba(217,130,43,0.2); color: #ffc078; border: 1px solid var(--err); }}
    .env-meta {{ color: var(--muted); font-size: 0.85rem; margin-bottom: 10px; }}
    .reasons {{
      margin: 8px 0 12px 0;
      padding: 10px 14px 10px 30px;
      background: rgba(224,82,82,0.1);
      border: 1px solid rgba(224,82,82,0.35);
      border-radius: 6px;
      font-size: 0.88rem;
    }}
    .metrics-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.84rem;
      margin-bottom: 14px;
    }}
    .metrics-table th, .metrics-table td {{
      border: 1px solid var(--border);
      padding: 6px 8px;
      text-align: left;
    }}
    .metrics-table th {{ background: #111823; color: var(--muted); font-weight: 600; }}
    .img-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 12px;
    }}
    .img-card {{
      margin: 0;
      background: #111823;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px;
    }}
    .img-card figcaption {{
      font-size: 0.8rem;
      color: var(--muted);
      margin-bottom: 6px;
      font-weight: 600;
    }}
    .img-card img {{
      width: 100%;
      height: auto;
      display: block;
      border-radius: 4px;
      image-rendering: pixelated;
    }}
  </style>
</head>
<body>
  <header>
    <div class="entry-header">
      <h1>{_esc(report.get("title", "Elysium Visual Regression Report"))}</h1>
      <span class="badge {_badge_class(overall)}">{_esc(overall.upper())}</span>
    </div>
    <div class="sub">Generated at {_esc(report.get("generated_at_utc"))} &middot; Offline self-contained HTML report (schema v{_esc(report.get("schema_version"))})</div>
    <div class="summary-grid">
      <div class="stat-box"><div class="num">{counts["total"]}</div><div class="lbl">Total Checks</div></div>
      <div class="stat-box"><div class="num">{counts["passed"]}</div><div class="lbl">Passed</div></div>
      <div class="stat-box"><div class="num">{counts["regression"]}</div><div class="lbl">Visual Regressions</div></div>
      <div class="stat-box"><div class="num">{counts["incompatible_environment"]}</div><div class="lbl">Env Mismatches</div></div>
      <div class="stat-box"><div class="num">{counts["missing_baseline"] + counts["corrupted_baseline"]}</div><div class="lbl">Baseline Issues</div></div>
      <div class="stat-box"><div class="num">{counts["execution_error"]}</div><div class="lbl">Technical Errors</div></div>
    </div>
  </header>
  <main>
    {"".join(cards_html)}
  </main>
</body>
</html>
"""


def write_reports(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Write `report.json` and `report.html` into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    html_path = output_dir / "report.html"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    html_path.write_text(render_html_report(report), encoding="utf-8")
    return json_path, html_path
