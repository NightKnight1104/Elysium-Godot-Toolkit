"""Report generation & validation for JSON, JUnit XML (XXE-hardened), CSV, and CSP HTML.

Enforces strict reporting truthfulness (Sections 4, 25, 28):
- Duplicate `scenario_id` entries are rejected so test counts are never inflated.
- Aborted, incomplete, crashed, or skipped-only suites (`executed_non_skipped == 0`) NEVER
  produce `suite_passed == True`.
- CSV cells escape spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\\t`, `\\r`).
- HTML reports embed a strict `Content-Security-Policy` and escape all dynamic fields.
- JUnit XML inputs are parsed via `parse_safe_xml_bytes` (full-document DTD/ENTITY ban).
"""

from __future__ import annotations

import csv
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from gameplay_testing import REPORT_SCHEMA_VERSION, TOOLKIT_NAME, TOOLKIT_VERSION
from gameplay_testing.python.security_and_scenarios import (
    VALID_TEST_STATUSES,
    GameplayTestingError,
    GameplayTestingLimits,
    escape_html,
    parse_safe_xml_bytes,
    sanitize_csv_cell,
    utc_iso_now,
    validate_safe_id,
)


def normalize_and_verify_suite_report(raw_doc: dict[str, Any]) -> dict[str, Any]:
    """Validate, deduplicate-check, and recompute truthful summary flags on a suite report."""
    results_in = raw_doc.get("results")
    if not isinstance(results_in, list):
        raise GameplayTestingError(
            "invalid_report_results", "'results' must be a list."
        )

    aborted = bool(raw_doc.get("aborted", False))
    complete = bool(raw_doc.get("complete", not aborted))
    if not complete:
        aborted = True

    counts: dict[str, int] = {st: 0 for st in sorted(VALID_TEST_STATUSES)}
    seen_ids: set[str] = set()
    normalized_results: list[dict[str, Any]] = []

    for idx, item in enumerate(results_in):
        if not isinstance(item, dict):
            raise GameplayTestingError(
                "invalid_result_entry", f"Result #{idx} must be an object."
            )
        sid = validate_safe_id(item.get("scenario_id"), f"results[{idx}].scenario_id")
        if sid in seen_ids:
            raise GameplayTestingError(
                "duplicate_scenario_result",
                f"Duplicate scenario_id '{sid}' in suite report (double-counting prohibited).",
            )
        seen_ids.add(sid)

        st = str(item.get("status", "ERROR"))
        if st not in VALID_TEST_STATUSES:
            raise GameplayTestingError(
                "invalid_test_status", f"Scenario '{sid}' has invalid status '{st}'."
            )
        counts[st] += 1
        normalized_results.append(
            {
                "scenario_id": sid,
                "name": str(item.get("name", sid)),
                "status": st,
                "duration_ms": round(float(item.get("duration_ms", 0.0)), 2),
                "failed_step_id": str(item.get("failed_step_id", "")),
                "message": str(item.get("message", "")),
                "seed": int(item.get("seed", 42)),
                "attempt_count": int(item.get("attempt_count", 1)),
                "attempt_history": list(item.get("attempt_history", [st])),
                "initial_failure": str(item.get("initial_failure", "")),
                "flaky_candidate": bool(item.get("flaky_candidate", False)),
                "repro_bundle": str(item.get("repro_bundle", "")),
            }
        )

    total = len(normalized_results)
    non_skipped = total - counts["SKIP"]
    bad_count = counts["FAIL"] + counts["ERROR"] + counts["TIMEOUT"] + counts["XPASS"]
    suite_passed = (not aborted) and complete and (non_skipped > 0) and (bad_count == 0)
    exit_code = 0 if suite_passed else (2 if aborted or counts["ERROR"] > 0 else 1)

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit": TOOLKIT_NAME,
        "toolkit_version": TOOLKIT_VERSION,
        "generated_utc": str(raw_doc.get("generated_utc", utc_iso_now())),
        "suite_passed": suite_passed,
        "aborted": aborted,
        "complete": complete and not aborted,
        "exit_code": exit_code,
        "godot_version": str(raw_doc.get("godot_version", "unknown")),
        "os_name": str(raw_doc.get("os_name", "unknown")),
        "rendering_method": str(raw_doc.get("rendering_method", "unknown")),
        "total_scenarios": total,
        "executed_non_skipped": non_skipped,
        "counts": counts,
        "duration_ms": round(float(raw_doc.get("duration_ms", 0.0)), 2),
        "results": normalized_results,
    }


def render_json_report(suite_doc: dict[str, Any]) -> str:
    norm = normalize_and_verify_suite_report(suite_doc)
    return json.dumps(norm, indent=2, sort_keys=False) + "\n"


def render_junit_xml(
    suite_doc: dict[str, Any], suite_name: str = "ElysiumGameplayTests"
) -> str:
    norm = normalize_and_verify_suite_report(suite_doc)
    counts = norm["counts"]
    total = int(norm["total_scenarios"])
    failures = int(counts["FAIL"]) + int(counts["XPASS"])
    errors = (
        int(counts["ERROR"]) + int(counts["TIMEOUT"]) + (1 if norm["aborted"] else 0)
    )
    skipped = int(counts["SKIP"]) + int(counts["XFAIL"])
    time_sec = f"{float(norm['duration_ms']) / 1000.0:.3f}"

    root = ET.Element("testsuites")
    ts = ET.SubElement(
        root,
        "testsuite",
        {
            "name": suite_name,
            "tests": str(total),
            "failures": str(failures),
            "errors": str(errors),
            "skipped": str(skipped),
            "time": time_sec,
            "timestamp": str(norm["generated_utc"]),
        },
    )
    props = ET.SubElement(ts, "properties")
    for pk in (
        "godot_version",
        "os_name",
        "rendering_method",
        "suite_passed",
        "complete",
    ):
        ET.SubElement(props, "property", {"name": pk, "value": str(norm[pk])})

    if norm["aborted"]:
        ab_tc = ET.SubElement(
            ts,
            "testcase",
            {
                "classname": suite_name,
                "name": "_suite_execution_integrity",
                "time": "0.000",
            },
        )
        err_el = ET.SubElement(
            ab_tc, "error", {"message": "Suite execution was aborted or incomplete."}
        )
        err_el.text = "Incomplete/aborted suite run cannot pass."

    for r in norm["results"]:
        tc = ET.SubElement(
            ts,
            "testcase",
            {
                "classname": suite_name,
                "name": str(r["scenario_id"]),
                "time": f"{float(r['duration_ms']) / 1000.0:.3f}",
            },
        )
        st = str(r["status"])
        msg = str(r["message"])
        step = str(r["failed_step_id"])
        detail = f"status={st} failed_step={step} seed={r['seed']} initial_failure={r['initial_failure']}"
        if st in ("FAIL", "XPASS"):
            f_el = ET.SubElement(tc, "failure", {"type": st, "message": msg})
            f_el.text = detail
        elif st in ("ERROR", "TIMEOUT"):
            e_el = ET.SubElement(tc, "error", {"type": st, "message": msg})
            e_el.text = detail
        elif st in ("SKIP", "XFAIL"):
            ET.SubElement(tc, "skipped", {"type": st, "message": msg})

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        + ET.tostring(root, encoding="unicode")
        + "\n"
    )


def load_junit_xml_safely(
    xml_path: Path, *, limits: GameplayTestingLimits | None = None
) -> dict[str, Any]:
    """Read and parse a JUnit XML report with full-buffer XXE/DTD protection."""
    lim = limits or GameplayTestingLimits()
    lim.validate()
    root = parse_safe_xml_bytes(xml_path.read_bytes(), max_bytes=lim.max_xml_bytes)
    suite_el = root.find("testsuite") if root.tag == "testsuites" else root
    if suite_el is None or suite_el.tag != "testsuite":
        raise GameplayTestingError("invalid_junit_xml", "Missing <testsuite> element.")
    return {
        "name": suite_el.attrib.get("name", ""),
        "tests": int(suite_el.attrib.get("tests", "0")),
        "failures": int(suite_el.attrib.get("failures", "0")),
        "errors": int(suite_el.attrib.get("errors", "0")),
        "skipped": int(suite_el.attrib.get("skipped", "0")),
    }


def render_csv_report(suite_doc: dict[str, Any]) -> str:
    norm = normalize_and_verify_suite_report(suite_doc)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "scenario_id",
            "name",
            "status",
            "duration_ms",
            "failed_step_id",
            "seed",
            "attempt_count",
            "flaky_candidate",
            "message",
        ]
    )
    for r in norm["results"]:
        writer.writerow(
            [
                sanitize_csv_cell(r["scenario_id"]),
                sanitize_csv_cell(r["name"]),
                sanitize_csv_cell(r["status"]),
                sanitize_csv_cell(r["duration_ms"]),
                sanitize_csv_cell(r["failed_step_id"]),
                sanitize_csv_cell(r["seed"]),
                sanitize_csv_cell(r["attempt_count"]),
                sanitize_csv_cell(r["flaky_candidate"]),
                sanitize_csv_cell(r["message"]),
            ]
        )
    return buf.getvalue()


def render_html_report(suite_doc: dict[str, Any]) -> str:
    norm = normalize_and_verify_suite_report(suite_doc)
    badge = "PASSED" if norm["suite_passed"] else "FAILED"
    badge_cls = "ok" if norm["suite_passed"] else "bad"
    counts = norm["counts"]

    rows_html: list[str] = []
    for r in norm["results"]:
        rows_html.append(
            "<tr>"
            f"<td><code>{escape_html(r['scenario_id'])}</code></td>"
            f"<td>{escape_html(r['status'])}</td>"
            f"<td>{escape_html(r['duration_ms'])}</td>"
            f"<td><code>{escape_html(r['failed_step_id'])}</code></td>"
            f"<td>{escape_html(r['attempt_count'])}</td>"
            f"<td>{escape_html(r['message'])}</td>"
            "</tr>"
        )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:;\">\n"
        "<title>Elysium Gameplay Test Report</title>\n"
        "<style>"
        "body{font-family:system-ui,sans-serif;margin:2rem;color:#1b1f23;background:#f8f9fa;}"
        ".badge{padding:0.25rem 0.6rem;border-radius:4px;font-weight:700;color:#fff;}"
        ".ok{background:#1a7f37;}.bad{background:#cf222e;}"
        "table{border-collapse:collapse;width:100%;margin-top:1rem;background:#fff;}"
        "th,td{border:1px solid #d0d7de;padding:0.5rem;text-align:left;font-size:0.9rem;}"
        "th{background:#f3f4f6;}"
        "</style>\n</head>\n<body>\n"
        f'<h1>Elysium Gameplay Testing Report <span class="badge {badge_cls}">{badge}</span></h1>\n'
        f"<p>Godot: <code>{escape_html(norm['godot_version'])}</code> | "
        f"OS: <code>{escape_html(norm['os_name'])}</code> | "
        f"Renderer: <code>{escape_html(norm['rendering_method'])}</code> | "
        f"Duration: <code>{escape_html(norm['duration_ms'])} ms</code></p>\n"
        f"<p>Total: {norm['total_scenarios']} | PASS: {counts['PASS']} | FAIL: {counts['FAIL']} | "
        f"ERROR: {counts['ERROR']} | TIMEOUT: {counts['TIMEOUT']} | SKIP: {counts['SKIP']} | "
        f"XFAIL: {counts['XFAIL']} | XPASS: {counts['XPASS']}</p>\n"
        "<table><thead><tr>"
        "<th>Scenario ID</th><th>Status</th><th>Duration (ms)</th>"
        "<th>Failed Step</th><th>Attempts</th><th>Message</th>"
        "</tr></thead><tbody>\n"
        + "\n".join(rows_html)
        + "\n</tbody></table>\n</body>\n</html>\n"
    )


def write_requested_reports(
    suite_doc: dict[str, Any],
    *,
    json_out: Path | None = None,
    junit_out: Path | None = None,
    csv_out: Path | None = None,
    html_out: Path | None = None,
) -> dict[str, Any]:
    norm = normalize_and_verify_suite_report(suite_doc)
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
