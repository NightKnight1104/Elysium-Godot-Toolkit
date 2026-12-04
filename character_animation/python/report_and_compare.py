"""Report exporting (JSON, XXE-safe JUnit XML, formula-safe CSV, CSP HTML) & comparison."""

from __future__ import annotations

import csv
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from character_animation import REPORT_SCHEMA_VERSION, TOOLKIT_NAME, TOOLKIT_VERSION
from character_animation.python.security_and_static_inspector import (
    CharacterToolkitError,
    CharacterToolkitLimits,
    escape_html,
    parse_safe_xml_bytes,
    sanitize_csv_cell,
    utc_iso_now,
)


def normalize_validation_report(doc: dict[str, Any]) -> dict[str, Any]:
    diags_raw = doc.get("diagnostics", [])
    if not isinstance(diags_raw, list):
        raise CharacterToolkitError(
            "invalid_diagnostics", "'diagnostics' must be a list."
        )

    aborted = bool(doc.get("aborted", False))
    empty_scan = (
        isinstance(doc.get("summary"), dict)
        and int(doc["summary"].get("scanned_files", 1)) == 0
    )
    err_cnt = sum(
        1 for d in diags_raw if isinstance(d, dict) and d.get("severity") == "ERROR"
    )
    warn_cnt = sum(
        1 for d in diags_raw if isinstance(d, dict) and d.get("severity") == "WARNING"
    )
    raw_passed = bool(doc.get("passed", err_cnt == 0))
    # Never report green if aborted, empty (0 scanned files), or errors > 0!
    passed = raw_passed and (not aborted) and (not empty_scan) and (err_cnt == 0)

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit": TOOLKIT_NAME,
        "toolkit_version": TOOLKIT_VERSION,
        "generated_utc": str(doc.get("generated_utc", utc_iso_now())),
        "execution_mode": str(doc.get("execution_mode", "unknown")),
        "gpu_provenance": str(doc.get("gpu_provenance", "not_applicable_static")),
        "passed": passed,
        "aborted": aborted,
        "empty_scan": empty_scan,
        "error_count": err_cnt,
        "warning_count": warn_cnt,
        "summary": doc.get("summary", {}),
        "diagnostics": diags_raw,
        "benchmarks": doc.get("benchmarks", []),
    }


def compare_reports(
    baseline_doc: dict[str, Any], candidate_doc: dict[str, Any]
) -> dict[str, Any]:
    b_norm = normalize_validation_report(baseline_doc)
    c_norm = normalize_validation_report(candidate_doc)

    base_codes = {
        (str(d.get("code", "")), str(d.get("target", "")))
        for d in b_norm["diagnostics"]
        if isinstance(d, dict) and d.get("severity") == "ERROR"
    }
    cand_codes = {
        (str(d.get("code", "")), str(d.get("target", "")))
        for d in c_norm["diagnostics"]
        if isinstance(d, dict) and d.get("severity") == "ERROR"
    }
    new_errors = sorted(cand_codes - base_codes)
    resolved_errors = sorted(base_codes - cand_codes)
    has_regression = (
        len(new_errors) > 0
        or c_norm["aborted"]
        or (b_norm["passed"] and not c_norm["passed"])
    )
    return {
        "generated_utc": utc_iso_now(),
        "has_regressions": has_regression,
        "baseline_passed": b_norm["passed"],
        "candidate_passed": c_norm["passed"],
        "baseline_errors": b_norm["error_count"],
        "candidate_errors": c_norm["error_count"],
        "new_errors": [{"code": c, "target": t} for c, t in new_errors],
        "resolved_errors": [{"code": c, "target": t} for c, t in resolved_errors],
    }


def render_json_report(doc: dict[str, Any]) -> str:
    return json.dumps(normalize_validation_report(doc), indent=2) + "\n"


def render_junit_xml(
    doc: dict[str, Any], suite_name: str = "ElysiumCharacterAnimation"
) -> str:
    norm = normalize_validation_report(doc)
    diags = [d for d in norm["diagnostics"] if isinstance(d, dict)]
    total = max(len(diags), 1)
    failures = int(norm["error_count"]) + (
        0 if norm["passed"] or norm["error_count"] > 0 else 1
    )

    root = ET.Element("testsuites")
    ts = ET.SubElement(
        root,
        "testsuite",
        {
            "name": suite_name,
            "tests": str(total),
            "failures": str(failures),
            "errors": "1" if norm["aborted"] else "0",
            "timestamp": str(norm["generated_utc"]),
        },
    )
    if not diags:
        tc = ET.SubElement(
            ts, "testcase", {"classname": suite_name, "name": "overall_validation"}
        )
        if not norm["passed"]:
            ET.SubElement(
                tc,
                "failure",
                {"type": "EMPTY_OR_FAILED", "message": "Empty or failed validation."},
            )
    else:
        for idx, d in enumerate(diags):
            code = str(d.get("code", f"diag_{idx}"))
            target = str(d.get("target", d.get("source_file", "rig")))
            tc = ET.SubElement(
                ts, "testcase", {"classname": suite_name, "name": f"{code}:{target}"}
            )
            if d.get("severity") == "ERROR":
                f_el = ET.SubElement(
                    tc, "failure", {"type": code, "message": str(d.get("message", ""))}
                )
                f_el.text = str(d.get("recommendation", ""))

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        + ET.tostring(root, encoding="unicode")
        + "\n"
    )


def load_junit_xml_safely(
    xml_path: Path, *, limits: CharacterToolkitLimits | None = None
) -> dict[str, Any]:
    lim = limits or CharacterToolkitLimits()
    lim.validate()
    root = parse_safe_xml_bytes(xml_path.read_bytes(), max_bytes=lim.max_xml_bytes)
    suite_el = root.find("testsuite") if root.tag == "testsuites" else root
    if suite_el is None or suite_el.tag != "testsuite":
        raise CharacterToolkitError("invalid_junit_xml", "Missing <testsuite> element.")
    return {
        "name": suite_el.attrib.get("name", ""),
        "tests": int(suite_el.attrib.get("tests", "0")),
        "failures": int(suite_el.attrib.get("failures", "0")),
        "errors": int(suite_el.attrib.get("errors", "0")),
    }


def render_csv_report(doc: dict[str, Any]) -> str:
    norm = normalize_validation_report(doc)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["severity", "code", "target", "message", "recommendation"])
    for d in norm["diagnostics"]:
        if isinstance(d, dict):
            writer.writerow(
                [
                    sanitize_csv_cell(d.get("severity", "")),
                    sanitize_csv_cell(d.get("code", "")),
                    sanitize_csv_cell(d.get("target", d.get("source_file", ""))),
                    sanitize_csv_cell(d.get("message", "")),
                    sanitize_csv_cell(d.get("recommendation", "")),
                ]
            )
    return buf.getvalue()


def render_html_report(doc: dict[str, Any]) -> str:
    norm = normalize_validation_report(doc)
    badge = "PASSED" if norm["passed"] else "FAILED"
    cls = "ok" if norm["passed"] else "bad"
    rows: list[str] = []
    for d in norm["diagnostics"]:
        if isinstance(d, dict):
            rows.append(
                "<tr>"
                f"<td>{escape_html(d.get('severity', ''))}</td>"
                f"<td><code>{escape_html(d.get('code', ''))}</code></td>"
                f"<td><code>{escape_html(d.get('target', d.get('source_file', '')))}</code></td>"
                f"<td>{escape_html(d.get('message', ''))}</td>"
                f"<td>{escape_html(d.get('recommendation', ''))}</td>"
                "</tr>"
            )
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline';\">\n"
        "<title>Elysium Character &amp; Animation Report</title>\n"
        "<style>body{font-family:system-ui,sans-serif;margin:2rem;background:#f8f9fa;}"
        ".badge{padding:0.2rem 0.6rem;border-radius:4px;color:#fff;font-weight:700;}"
        ".ok{background:#1a7f37;}.bad{background:#cf222e;}"
        "table{border-collapse:collapse;width:100%;background:#fff;margin-top:1rem;}"
        "th,td{border:1px solid #d0d7de;padding:0.5rem;text-align:left;font-size:0.9rem;}"
        "th{background:#f3f4f6;}</style>\n</head>\n<body>\n"
        f'<h1>Character &amp; Animation Report <span class="badge {cls}">{badge}</span></h1>\n'
        f"<p>Mode: <code>{escape_html(norm['execution_mode'])}</code> | "
        f"GPU Provenance: <code>{escape_html(norm['gpu_provenance'])}</code> | "
        f"Errors: {norm['error_count']} | Warnings: {norm['warning_count']}</p>\n"
        "<table><thead><tr><th>Severity</th><th>Code</th><th>Target</th>"
        "<th>Message</th><th>Recommendation</th></tr></thead><tbody>\n"
        + "\n".join(rows)
        + "\n</tbody></table>\n</body>\n</html>\n"
    )


def write_all_requested_formats(
    doc: dict[str, Any],
    *,
    json_out: Path | None = None,
    junit_out: Path | None = None,
    csv_out: Path | None = None,
    html_out: Path | None = None,
) -> dict[str, Any]:
    norm = normalize_validation_report(doc)
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(render_json_report(norm), encoding="utf-8")
    if junit_out is not None:
        junit_out.parent.mkdir(parents=True, exist_ok=True)
        junit_out.write_text(render_junit_xml(norm), encoding="utf-8")
    if csv_out is not None:
        csv_out.parent.mkdir(parents=True, exist_ok=True)
        csv_out.write_text(render_csv_report(norm), encoding="utf-8")
    if html_out is not None:
        html_out.parent.mkdir(parents=True, exist_ok=True)
        html_out.write_text(render_html_report(norm), encoding="utf-8")
    return norm
