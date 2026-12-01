"""Performance metrics analysis, benchmark comparator, and JSON/CSV/HTML report generators."""

from __future__ import annotations

import csv
import io
import math
from typing import Any

from navigation_ai import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from navigation_ai.python.safety_and_config import (
    NavigationToolkitError,
    escape_html,
    require_finite_float,
    require_int_range,
    sanitize_csv_cell,
    utc_iso_now,
)

MEASUREMENT_DISCLAIMER: str = (
    "Reports CPU/wall-clock microseconds and queue/cache counters only. "
    "GPU render times, VRAM consumption, and display FPS are NOT measured or claimed."
)


def compute_percentiles(samples: list[float]) -> dict[str, float | int]:
    """Compute count, mean, median (P50), P95, P99, and max using inclusive linear interpolation."""
    clean = [require_finite_float(v, "sample", 0.0, 1e12) for v in samples]
    if not clean:
        return {
            "count": 0,
            "mean": 0.0,
            "median": 0.0,
            "p95": 0.0,
            "p99": 0.0,
            "max": 0.0,
        }
    clean.sort()
    n = len(clean)

    def _pct(p: float) -> float:
        pos = (p / 100.0) * (n - 1)
        lo, hi = math.floor(pos), math.ceil(pos)
        if lo == hi:
            return round(clean[lo], 2)
        frac = pos - lo
        return round(clean[lo] * (1.0 - frac) + clean[hi] * frac, 2)

    return {
        "count": n,
        "mean": round(sum(clean) / n, 2),
        "median": _pct(50.0),
        "p95": _pct(95.0),
        "p99": _pct(99.0),
        "max": round(clean[-1], 2),
    }


def analyze_diagnostic_or_benchmark_payload(
    doc: dict[str, Any],
    *,
    max_frame_p95_usec: float | None = None,
    max_unwanted_stuck: int | None = None,
) -> dict[str, Any]:
    """Analyze a Godot benchmark suite, single Godot run, or offline diagnostic snapshot."""
    source = str(doc.get("execution_source", "offline_analysis"))
    if source not in ("godot_engine", "offline_analysis"):
        source = "offline_analysis"

    findings: list[dict[str, str]] = []
    runs: list[dict[str, Any]] = []

    if isinstance(doc.get("runs"), list):
        for r in doc["runs"]:
            if not isinstance(r, dict):
                raise NavigationToolkitError(
                    "invalid_run_entry", "Run entry must be an object."
                )
            runs.append(_normalize_single_run(r))
    elif "metrics" in doc and "correctness" in doc:
        runs.append(_normalize_single_run(doc))
    elif "frame_samples_usec" in doc:
        raw_samples = doc["frame_samples_usec"]
        if not isinstance(raw_samples, list):
            raise NavigationToolkitError(
                "invalid_samples", "frame_samples_usec must be a list."
            )
        dist = compute_percentiles(raw_samples)
        runs.append(
            {
                "mode": str(doc.get("mode", "offline_trace")),
                "agent_count": require_int_range(
                    doc.get("agent_count", 0), "agent_count", 0, 500_000
                ),
                "execution_source": "offline_analysis",
                "godot_version": None,
                "frame_mean_usec": dist["mean"],
                "frame_median_usec": dist["median"],
                "frame_p95_usec": dist["p95"],
                "frame_p99_usec": dist["p99"],
                "path_cpu_mean_usec": 0.0,
                "ai_cpu_mean_usec": 0.0,
                "goals_reached": 0,
                "total_distance_moved_m": 0.0,
                "unwanted_stuck_agents": 0,
                "cache_hit_ratio": 0.0,
                "estimated_cache_bytes": 0,
            }
        )
    else:
        raise NavigationToolkitError(
            "unrecognized_analysis_payload",
            "Expected benchmark 'runs', single Godot run ('metrics'+'correctness'), or 'frame_samples_usec'.",
        )

    for r in runs:
        if (
            max_frame_p95_usec is not None
            and float(r["frame_p95_usec"]) > max_frame_p95_usec
        ):
            findings.append(
                {
                    "severity": "error",
                    "code": "frame_p95_budget_exceeded",
                    "message": (
                        f"Mode {r['mode']} ({r['agent_count']} agents) frame P95 "
                        f"{r['frame_p95_usec']} usec > threshold {max_frame_p95_usec} usec."
                    ),
                }
            )
        if (
            max_unwanted_stuck is not None
            and int(r["unwanted_stuck_agents"]) > max_unwanted_stuck
        ):
            findings.append(
                {
                    "severity": "error",
                    "code": "unwanted_stuck_threshold_exceeded",
                    "message": (
                        f"Mode {r['mode']} ({r['agent_count']} agents) stuck count "
                        f"{r['unwanted_stuck_agents']} > threshold {max_unwanted_stuck}."
                    ),
                }
            )

    passed = not any(f["severity"] == "error" for f in findings)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "generated_at_utc": utc_iso_now(),
        "execution_source": source,
        "disclaimer": MEASUREMENT_DISCLAIMER,
        "gpu_time_ms": None,
        "vram_bytes": None,
        "passed": passed,
        "run_count": len(runs),
        "runs": runs,
        "spatial_vs_linear": doc.get("spatial_vs_linear", []),
        "findings": findings,
    }


def _normalize_single_run(r: dict[str, Any]) -> dict[str, Any]:
    metrics = r.get("metrics", {})
    corr = r.get("correctness", {})
    ft = metrics.get("frame_time_usec", {})
    pt = metrics.get("pathfinding_cpu_usec", {})
    at = metrics.get("ai_simulation_cpu_usec", {})
    return {
        "mode": str(r.get("mode", "unknown")),
        "agent_count": require_int_range(
            r.get("agent_count", 0), "agent_count", 0, 500_000
        ),
        "execution_source": str(r.get("execution_source", "offline_analysis")),
        "godot_version": r.get("godot_version"),
        "frame_mean_usec": require_finite_float(
            ft.get("mean", 0.0), "frame_time.mean", 0.0
        ),
        "frame_median_usec": require_finite_float(
            ft.get("median", 0.0), "frame_time.median", 0.0
        ),
        "frame_p95_usec": require_finite_float(
            ft.get("p95", 0.0), "frame_time.p95", 0.0
        ),
        "frame_p99_usec": require_finite_float(
            ft.get("p99", 0.0), "frame_time.p99", 0.0
        ),
        "path_cpu_mean_usec": require_finite_float(
            pt.get("mean", 0.0), "path_cpu.mean", 0.0
        ),
        "ai_cpu_mean_usec": require_finite_float(
            at.get("mean", 0.0), "ai_cpu.mean", 0.0
        ),
        "paths_per_simulated_sec": require_finite_float(
            r.get("paths_per_simulated_sec", 0.0), "paths_per_simulated_sec", 0.0
        ),
        "soft_budget_overruns": require_int_range(
            metrics.get("soft_budget_overruns", 0),
            "soft_budget_overruns",
            0,
            10_000_000,
        ),
        "cache_hit_ratio": require_finite_float(
            metrics.get("cache_hit_ratio", 0.0), "cache_hit_ratio", 0.0, 1.0
        ),
        "estimated_cache_bytes": require_int_range(
            metrics.get("estimated_cache_bytes", 0),
            "estimated_cache_bytes",
            0,
            2_000_000_000,
        ),
        "goals_reached": require_int_range(
            corr.get("goals_reached_in_window", 0), "goals_reached", 0, 10_000_000
        ),
        "total_distance_moved_m": require_finite_float(
            corr.get("total_distance_moved_m", 0.0), "total_distance_moved_m", 0.0
        ),
        "successful_paths": require_int_range(
            corr.get("successful_path_computations", 0),
            "successful_paths",
            0,
            10_000_000,
        ),
        "remaining_queue_size": require_int_range(
            corr.get("remaining_queue_size", 0), "remaining_queue_size", 0, 1_000_000
        ),
        "max_request_wait_usec": require_finite_float(
            corr.get("max_request_wait_usec", 0.0), "max_request_wait_usec", 0.0
        ),
        "unwanted_stuck_agents": require_int_range(
            corr.get("unwanted_stuck_agents", 0), "unwanted_stuck_agents", 0, 1_000_000
        ),
        "simulation_tasks_executed": require_int_range(
            corr.get("simulation_tasks_executed", 0),
            "simulation_tasks_executed",
            0,
            100_000_000,
        ),
    }


def compare_benchmark_runs(
    baseline_doc: dict[str, Any],
    candidate_doc: dict[str, Any],
    *,
    max_p95_regression_pct: float = 25.0,
    min_distance_retention_ratio: float = 0.70,
) -> dict[str, Any]:
    """Compare two benchmark analyses across both CPU cost AND gameplay movement correctness."""
    base_a = analyze_diagnostic_or_benchmark_payload(baseline_doc)
    cand_a = analyze_diagnostic_or_benchmark_payload(candidate_doc)

    base_map = {(r["mode"], r["agent_count"]): r for r in base_a["runs"]}
    cand_map = {(r["mode"], r["agent_count"]): r for r in cand_a["runs"]}

    comparisons: list[dict[str, Any]] = []
    regressions: list[dict[str, str]] = []

    for key in sorted(set(base_map) & set(cand_map)):
        b = base_map[key]
        c = cand_map[key]
        b_p95 = max(float(b["frame_p95_usec"]), 1.0)
        c_p95 = float(c["frame_p95_usec"])
        p95_delta_pct = round(((c_p95 - b_p95) / b_p95) * 100.0, 2)

        b_dist = float(b["total_distance_moved_m"])
        c_dist = float(c["total_distance_moved_m"])
        dist_ratio = round(c_dist / b_dist, 3) if b_dist > 0.1 else 1.0

        # Guard against "false speedups" that simply stopped moving agents!
        work_preserved = dist_ratio >= min_distance_retention_ratio
        if p95_delta_pct > max_p95_regression_pct:
            regressions.append(
                {
                    "code": "frame_p95_regression",
                    "pair": f"{key[0]}@{key[1]}",
                    "message": f"Frame P95 regressed by {p95_delta_pct}% ({b_p95} -> {c_p95} usec).",
                }
            )
        if not work_preserved:
            regressions.append(
                {
                    "code": "gameplay_movement_dropped",
                    "pair": f"{key[0]}@{key[1]}",
                    "message": (
                        f"Total movement dropped to {dist_ratio * 100:.1f}% of baseline "
                        f"({b_dist}m -> {c_dist}m); potential skipped work!"
                    ),
                }
            )
        if int(c["unwanted_stuck_agents"]) > int(b["unwanted_stuck_agents"]):
            regressions.append(
                {
                    "code": "stuck_agents_increased",
                    "pair": f"{key[0]}@{key[1]}",
                    "message": (
                        f"Unwanted stuck agents increased from {b['unwanted_stuck_agents']} "
                        f"to {c['unwanted_stuck_agents']}."
                    ),
                }
            )

        comparisons.append(
            {
                "mode": key[0],
                "agent_count": key[1],
                "baseline_frame_p95_usec": b["frame_p95_usec"],
                "candidate_frame_p95_usec": c["frame_p95_usec"],
                "frame_p95_delta_pct": p95_delta_pct,
                "baseline_distance_moved_m": b_dist,
                "candidate_distance_moved_m": c_dist,
                "distance_retention_ratio": dist_ratio,
                "work_preserved": work_preserved,
            }
        )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "passed": len(regressions) == 0,
        "matched_scenarios": len(comparisons),
        "comparisons": comparisons,
        "regressions": regressions,
    }


def render_runs_csv(analysis: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    cols = [
        "mode",
        "agent_count",
        "execution_source",
        "godot_version",
        "frame_mean_usec",
        "frame_median_usec",
        "frame_p95_usec",
        "frame_p99_usec",
        "path_cpu_mean_usec",
        "ai_cpu_mean_usec",
        "cache_hit_ratio",
        "estimated_cache_bytes",
        "goals_reached",
        "total_distance_moved_m",
        "unwanted_stuck_agents",
    ]
    writer.writerow(cols)
    for r in analysis.get("runs", []):
        writer.writerow([sanitize_csv_cell(r.get(c)) for c in cols])
    return buf.getvalue()


def render_standalone_html_report(analysis: dict[str, Any]) -> str:
    rows = "".join(
        f"<tr>"
        f"<td><code>{escape_html(r.get('mode'))}</code></td>"
        f"<td>{escape_html(r.get('agent_count'))}</td>"
        f"<td><code>{escape_html(r.get('execution_source'))}</code></td>"
        f"<td>{escape_html(r.get('frame_median_usec'))}</td>"
        f"<td>{escape_html(r.get('frame_p95_usec'))}</td>"
        f"<td>{escape_html(r.get('path_cpu_mean_usec'))}</td>"
        f"<td>{escape_html(r.get('ai_cpu_mean_usec'))}</td>"
        f"<td>{escape_html(r.get('total_distance_moved_m'))}</td>"
        f"<td>{escape_html(r.get('goals_reached'))}</td>"
        f"<td>{escape_html(r.get('unwanted_stuck_agents'))}</td>"
        f"</tr>"
        for r in analysis.get("runs", [])
    )
    tbody = rows or "<tr><td colspan='10'>No benchmark runs recorded.</td></tr>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>Elysium Navigation &amp; AI Performance Report</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #0f172a; color: #e2e8f0; }}
  .note {{ background: #1e293b; border-left: 4px solid #38bdf8; padding: 0.75rem 1rem; margin: 1rem 0; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 1rem; background: #1e293b; }}
  th, td {{ border: 1px solid #334155; padding: 0.5rem 0.7rem; text-align: left; }}
  th {{ background: #0f172a; }}
  code {{ color: #93c5fd; }}
</style>
</head>
<body>
  <h1>Elysium Navigation &amp; AI Report (v{escape_html(analysis.get("toolkit_version"))})</h1>
  <div class="note">
    <strong>Source:</strong> <code>{escape_html(analysis.get("execution_source"))}</code> &mdash;
    {escape_html(analysis.get("disclaimer"))}
  </div>
  <table>
    <thead>
      <tr>
        <th>Mode</th><th>Agents</th><th>Source</th><th>Frame Med (&mu;s)</th>
        <th>Frame P95 (&mu;s)</th><th>Path CPU (&mu;s)</th><th>AI CPU (&mu;s)</th>
        <th>Moved (m)</th><th>Goals</th><th>Stuck</th>
      </tr>
    </thead>
    <tbody>{tbody}</tbody>
  </table>
</body>
</html>
"""
