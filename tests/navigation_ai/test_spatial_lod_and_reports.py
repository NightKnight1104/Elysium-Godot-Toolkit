"""Spatial index parity (negative coords, multi-floor, dense cells, teleports) & metrics tests."""

from __future__ import annotations

import random

from navigation_ai.python.metrics_and_reports import (
    analyze_diagnostic_or_benchmark_payload,
    compute_percentiles,
)
from navigation_ai.python.spatial_and_scheduling_ref import (
    SpatialHashIndex3DRef,
    benchmark_spatial_vs_linear,
)


def test_spatial_index_exact_parity_with_linear_reference() -> None:
    rng = random.Random(1337)
    for xz_mode in (False, True):
        idx = SpatialHashIndex3DRef(
            cell_size=6.0, vertical_cell_size=3.5, xz_only=xz_mode
        )

        # Populate negative, boundary-aligned, multi-floor, and high-density cluster positions
        for i in range(180):
            if i < 30:
                # High local density cluster on cell boundary (-6.0, 0.0, -6.0)
                pos = (
                    -6.0 + rng.uniform(-0.2, 0.2),
                    0.0,
                    -6.0 + rng.uniform(-0.2, 0.2),
                )
            else:
                pos = (
                    rng.uniform(-90.0, 90.0),
                    rng.choice((-5.0, 0.0, 5.0, 10.0)),
                    rng.uniform(-90.0, 90.0),
                )
            cls = "combat" if (i % 3 == 0) else "neutral"
            grp = ("guards",) if (i % 2 == 0) else ("citizens",)
            idx.upsert(f"npc_{i:03d}", pos, cls, grp)

        # Dynamic teleports & updates across negative/positive cells
        for i in range(0, 60, 3):
            idx.upsert(
                f"npc_{i:03d}",
                (rng.uniform(-50.0, 50.0), 5.0, rng.uniform(-50.0, 50.0)),
                "combat",
                ("guards",),
            )

        # Remove a subset and verify no stale entries remain
        for i in range(150, 180):
            assert idx.remove(f"npc_{i:03d}") is True
        assert idx.total_bucket_entries == 150

        # Verify 40 random radius queries with class, group, and floor filters match linear ground truth!
        for _ in range(40):
            q_orig = (
                rng.uniform(-60.0, 60.0),
                rng.choice((0.0, 5.0)),
                rng.uniform(-60.0, 60.0),
            )
            r = rng.uniform(1.0, 28.0)
            f_cls = rng.choice(("", "combat"))
            f_grp = rng.choice(("", "guards"))
            v_diff = rng.choice((-1.0, 2.0))

            sp_hits = idx.query_radius(
                q_orig,
                r,
                filter_class=f_cls,
                filter_group=f_grp,
                exclude_id="npc_000",
                max_vertical_diff=v_diff,
            )
            lin_hits = idx.query_linear_reference(
                q_orig,
                r,
                filter_class=f_cls,
                filter_group=f_grp,
                exclude_id="npc_000",
                max_vertical_diff=v_diff,
            )
            assert [h[0] for h in sp_hits] == [h[0] for h in lin_hits]

        # Remove all remaining entries -> zero non-empty cells left
        for i in range(150):
            idx.remove(f"npc_{i:03d}")
        assert idx.non_empty_cell_count == 0
        assert idx.total_bucket_entries == 0


def test_spatial_vs_linear_benchmark_includes_favorable_and_unfavorable_cases() -> None:
    rows = benchmark_spatial_vs_linear(seed=42)
    by_name = {r["scenario"]: r for r in rows}
    assert by_name["large_world_1000_local_r12"]["spatial_faster"] is True
    # Explicitly reports tiny-N and whole-map-radius scenarios honestly!
    assert "tiny_15_agents_overhead_case" in by_name
    assert "whole_map_radius_no_advantage" in by_name


def test_percentile_calculation_and_honest_offline_vs_engine_labeling() -> None:
    dist = compute_percentiles([100.0, 200.0, 300.0, 400.0, 1000.0])
    assert dist["count"] == 5
    assert dist["median"] == 300.0
    assert dist["p95"] > dist["median"]
    assert dist["max"] == 1000.0

    offline_rep = analyze_diagnostic_or_benchmark_payload(
        {
            "mode": "trace_only",
            "agent_count": 50,
            "frame_samples_usec": [400.0, 500.0, 600.0],
        }
    )
    assert offline_rep["execution_source"] == "offline_analysis"
    assert offline_rep["gpu_time_ms"] is None
    assert offline_rep["vram_bytes"] is None
