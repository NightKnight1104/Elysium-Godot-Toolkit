"""Statistical benchmark analysis, CSV/Markdown exporters, and cross-toolkit optional bridges."""

from __future__ import annotations

import csv
import io
import math
from typing import Any

from world_streaming import BENCHMARK_SCHEMA_VERSION, TOOLKIT_VERSION
from world_streaming.python.safety_and_manifest import (
    WorldStreamingError,
    sanitize_csv_cell,
)

BENCHMARK_HONESTY_DISCLAIMER: str = (
    "Controlled synthetic world-streaming benchmark. Headless and CPU software-rendering "
    "(Xvfb + Mesa llvmpipe / Lavapipe) runs validate relative algorithmic scaling and memory/object "
    "bounds only — they are NOT hardware GPU benchmarks or guaranteed FPS targets."
)


def compute_percentile(sorted_vals: list[float], pct: float) -> float | None:
    """Compute linear-interpolated percentile (`0..100`) on pre-sorted finite floats."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 4)
    clamped = max(0.0, min(100.0, pct))
    pos = (clamped / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(sorted_vals[lo], 4)
    frac = pos - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 4)


def summarize_samples_usec(
    raw_samples: list[float | int],
) -> dict[str, float | int | None]:
    clean = sorted(
        float(x) for x in raw_samples if math.isfinite(float(x)) and float(x) >= 0.0
    )
    if not clean:
        return {
            "sample_count": 0,
            "mean_usec": None,
            "median_usec": None,
            "p95_usec": None,
            "p99_usec": None,
            "max_usec": None,
        }
    return {
        "sample_count": len(clean),
        "mean_usec": round(sum(clean) / len(clean), 2),
        "median_usec": compute_percentile(clean, 50.0),
        "p95_usec": compute_percentile(clean, 95.0),
        "p99_usec": compute_percentile(clean, 99.0),
        "max_usec": round(clean[-1], 2),
    }


def validate_and_enrich_benchmark_report(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate raw Godot benchmark JSON output and compute percentile comparisons."""
    if not isinstance(raw, dict) or "scenarios" not in raw:
        raise WorldStreamingError(
            "invalid_benchmark_payload", "Benchmark JSON missing 'scenarios'."
        )

    scenarios_in = raw["scenarios"]
    if not isinstance(scenarios_in, list) or not scenarios_in:
        raise WorldStreamingError(
            "empty_benchmark_scenarios", "No benchmark scenarios recorded."
        )

    enriched_scenarios: list[dict[str, Any]] = []
    for sc in scenarios_in:
        if not isinstance(sc, dict):
            continue
        frame_stats = summarize_samples_usec(sc.get("frame_times_usec", []))
        act_stats = summarize_samples_usec(sc.get("activation_times_usec", []))
        rel_stats = summarize_samples_usec(sc.get("release_times_usec", []))
        enriched_scenarios.append(
            {
                "scenario_id": str(sc.get("scenario_id", "unknown")),
                "description": str(sc.get("description", "")),
                "warmup_frames": int(sc.get("warmup_frames", 0)),
                "measured_frames": int(sc.get("measured_frames", 0)),
                "initial_setup_usec": round(
                    float(sc.get("initial_setup_usec", 0.0)), 2
                ),
                "frame_time_stats": frame_stats,
                "activation_time_stats": act_stats,
                "release_time_stats": rel_stats,
                "peak_active_chunks": int(sc.get("peak_active_chunks", 0)),
                "peak_active_render_nodes": int(sc.get("peak_active_render_nodes", 0)),
                "multimesh_batched_instances": int(
                    sc.get("multimesh_batched_instances", 0)
                ),
                "lod_distribution_last_frame": sc.get(
                    "lod_distribution_last_frame", {}
                ),
                "budget_overruns": int(sc.get("budget_overruns", 0)),
                "memory": {
                    "engine_static_peak_bytes": sc.get("engine_static_peak_bytes"),
                    "estimated_cache_peak_bytes": sc.get("estimated_cache_peak_bytes"),
                    "estimated_cache_is_estimate": True,
                    "hardware_gpu_vram_bytes": None,
                },
            }
        )

    return {
        "schema_version": BENCHMARK_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "disclaimer": BENCHMARK_HONESTY_DISCLAIMER,
        "environment": raw.get("environment", {}),
        "import_duration_ms": raw.get("import_duration_ms"),
        "scenarios": enriched_scenarios,
    }


def render_benchmark_csv(report: dict[str, Any]) -> str:
    """Render formula-safe CSV summary table across benchmark scenarios."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    headers = [
        "scenario_id",
        "warmup_frames",
        "measured_frames",
        "initial_setup_usec",
        "frame_median_usec",
        "frame_p95_usec",
        "frame_p99_usec",
        "frame_max_usec",
        "activation_median_usec",
        "release_median_usec",
        "peak_active_chunks",
        "peak_active_render_nodes",
        "multimesh_batched_instances",
        "engine_static_peak_bytes",
    ]
    writer.writerow(headers)
    for sc in report.get("scenarios", []):
        ft = sc.get("frame_time_stats", {})
        at = sc.get("activation_time_stats", {})
        rt = sc.get("release_time_stats", {})
        mem = sc.get("memory", {})
        row = [
            sc.get("scenario_id"),
            sc.get("warmup_frames"),
            sc.get("measured_frames"),
            sc.get("initial_setup_usec"),
            ft.get("median_usec"),
            ft.get("p95_usec"),
            ft.get("p99_usec"),
            ft.get("max_usec"),
            at.get("median_usec"),
            rt.get("median_usec"),
            sc.get("peak_active_chunks"),
            sc.get("peak_active_render_nodes"),
            sc.get("multimesh_batched_instances"),
            mem.get("engine_static_peak_bytes"),
        ]
        writer.writerow([sanitize_csv_cell(v) for v in row])
    return buf.getvalue()


def render_benchmark_markdown(report: dict[str, Any]) -> str:
    """Render human-readable Markdown summary with environment & measurement disclaimers."""
    env = report.get("environment", {})
    lines = [
        "# World Streaming & LOD Controlled Benchmark Summary",
        "",
        f"> **Important:** {report.get('disclaimer', BENCHMARK_HONESTY_DISCLAIMER)}",
        "",
        f"- **Godot Version:** `{env.get('godot_version', 'unknown')}`",
        f"- **Active Renderer:** `{env.get('rendering_method', 'unknown')}` (`{env.get('rendering_device', 'headless_or_software')}`)",
        f"- **OS / CPU:** `{env.get('os_name', 'Linux')}` / `{env.get('processor_name', 'unknown')}`",
        f"- **Import Phase Duration:** `{report.get('import_duration_ms', 'n/a')} ms` (excluded from run measurements)",
        "",
        "| Scenario | Initial Setup (us) | Frame Median (us) | Frame P95 (us) | Frame P99 (us) | Peak Chunks | Peak Render Nodes | Batched MultiMesh Instances |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for sc in report.get("scenarios", []):
        ft = sc.get("frame_time_stats", {})
        lines.append(
            f"| `{sc.get('scenario_id')}` | {sc.get('initial_setup_usec')} | "
            f"{ft.get('median_usec')} | {ft.get('p95_usec')} | {ft.get('p99_usec')} | "
            f"{sc.get('peak_active_chunks')} | {sc.get('peak_active_render_nodes')} | "
            f"{sc.get('multimesh_batched_instances')} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_asset_pipeline_manifest_hints(
    manifest: dict[str, Any], asset_audit_report: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Optional zero-dependency adapter cross-referencing a chunk manifest with an Asset Pipeline JSON."""
    chunk_paths = sorted(
        {
            str(c["resource_path"]).removeprefix("res://")
            for c in manifest.get("chunks", [])
            if isinstance(c, dict) and c.get("resource_path")
        }
    )
    if asset_audit_report is None:
        return {
            "asset_pipeline_attached": False,
            "referenced_chunk_resources": chunk_paths,
            "matched_assets": 0,
            "unmatched_assets": chunk_paths,
        }

    audited_by_rel = {
        str(a.get("relative_path")): a
        for a in asset_audit_report.get("assets", [])
        if isinstance(a, dict)
    }
    matched: list[dict[str, Any]] = []
    unmatched: list[str] = []
    for rp in chunk_paths:
        if rp in audited_by_rel:
            ao = audited_by_rel[rp]
            matched.append(
                {
                    "relative_path": rp,
                    "size_bytes": ao.get("size_bytes"),
                    "triangle_count": (ao.get("geometry") or {}).get("triangle_count"),
                }
            )
        else:
            unmatched.append(rp)
    return {
        "asset_pipeline_attached": True,
        "referenced_chunk_resources": chunk_paths,
        "matched_assets": len(matched),
        "matched_details": matched,
        "unmatched_assets": unmatched,
    }
