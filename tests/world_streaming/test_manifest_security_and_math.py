"""Security, manifest/config validation, deterministic chunk math, and cross-module bridge tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from world_streaming.python.benchmark_analysis import (
    build_asset_pipeline_manifest_hints,
    render_benchmark_csv,
    render_benchmark_markdown,
    validate_and_enrich_benchmark_report,
)
from world_streaming.python.safety_and_manifest import (
    StreamingConfigSpec,
    WorldStreamingError,
    WorldStreamingSecurityError,
    format_chunk_id,
    load_and_validate_manifest_file,
    parse_chunk_id,
    sanitize_csv_cell,
    validate_chunk_manifest,
    validate_safe_res_uri,
    world_to_chunk_coords,
)


def test_negative_and_positive_chunk_coordinates_and_ids() -> None:
    assert world_to_chunk_coords(0.0, 0.0, 0.0, 64.0, use_3d=False) == (0, 0, 0)
    assert world_to_chunk_coords(63.99, 999.0, 64.0, 64.0, use_3d=False) == (0, 0, 1)
    assert world_to_chunk_coords(-0.01, -10.0, -64.01, 64.0, use_3d=False) == (
        -1,
        0,
        -2,
    )
    assert world_to_chunk_coords(-0.01, -10.0, -64.01, 32.0, use_3d=True) == (
        -1,
        -1,
        -3,
    )

    cid2 = format_chunk_id(-3, 0, 5, use_3d=False)
    assert cid2 == "chunk_-3_5"
    assert parse_chunk_id(cid2) == (-3, 0, 5, False)

    cid3 = format_chunk_id(-3, 2, 5, use_3d=True)
    assert cid3 == "chunk_-3_2_5"
    assert parse_chunk_id(cid3) == (-3, 2, 5, True)

    with pytest.raises(WorldStreamingError):
        format_chunk_id(2_000_000, 0, 0)
    with pytest.raises(WorldStreamingError):
        world_to_chunk_coords(float("nan"), 0.0, 0.0, 64.0)


def test_untrusted_manifest_and_config_security_guards(tmp_path: Path) -> None:
    proj = tmp_path / "godot_proj"
    proj.mkdir()
    outside = tmp_path / "secret.tscn"
    outside.write_text("[gd_scene format=3]\n", encoding="utf-8")

    # Path traversal, backslashes, null bytes, non-res schemes, and symlinks must fail
    for bad_uri in (
        "res://../secret.tscn",
        "res://chunks/../../secret.tscn",
        "res://chunks\\bad.tscn",
        "res://chunks/\x00bad.tscn",
        "user://evil.tscn",
        "/etc/passwd",
    ):
        with pytest.raises(WorldStreamingSecurityError):
            validate_safe_res_uri(bad_uri, project_root=proj)

    sym = proj / "link_chunk.tscn"
    os.symlink(outside, sym)
    with pytest.raises(WorldStreamingSecurityError):
        validate_safe_res_uri("res://link_chunk.tscn", project_root=proj)

    # Validate demo manifest & config shipped in the repository
    repo_root = Path(__file__).resolve().parents[2]
    demo_man = load_and_validate_manifest_file(
        repo_root / "world_streaming" / "godot" / "demo" / "world_manifest.json",
        project_root=repo_root / "world_streaming" / "godot",
    )
    assert len(demo_man["chunks"]) == 3

    # Reject mismatched ID, duplicate ID, out-of-bounds chunk, incompatible schema, NaN instance
    with pytest.raises(WorldStreamingError):
        validate_chunk_manifest({"schema_version": "2.0.0", "chunks": []})
    with pytest.raises(WorldStreamingError):
        validate_chunk_manifest(
            {
                "schema_version": "1.0.0",
                "chunks": [{"chunk_id": "chunk_9_9", "coords": [0, 0, 0]}],
            }
        )
    with pytest.raises(WorldStreamingError):
        validate_chunk_manifest(
            {
                "schema_version": "1.0.0",
                "world_bounds": {"min_chunk": [-1, 0, -1], "max_chunk": [1, 0, 1]},
                "chunks": [{"coords": [5, 0, 0]}],
            }
        )
    with pytest.raises(WorldStreamingError):
        validate_chunk_manifest(
            {
                "schema_version": "1.0.0",
                "chunks": [
                    {
                        "coords": [0, 0, 0],
                        "instances": [{"position": [float("inf"), 0.0, 0.0]}],
                    }
                ],
            }
        )

    # Config validation: reject bool-as-int, non-monotonic LOD bands, unknown fields
    valid_cfg = StreamingConfigSpec.from_dict(
        {"chunk_size": 64.0, "active_radius_chunks": 3}
    )
    assert valid_cfg.active_radius_chunks == 3
    with pytest.raises(WorldStreamingError):
        StreamingConfigSpec.from_dict({"active_radius_chunks": True})
    with pytest.raises(WorldStreamingError):
        StreamingConfigSpec.from_dict({"lod_distances": [100.0, 50.0]})
    with pytest.raises(WorldStreamingError):
        StreamingConfigSpec.from_dict({"unexpected_key": 123})


def test_benchmark_enrichment_csv_sanitization_and_cross_toolkit_adapter() -> None:
    assert sanitize_csv_cell("=HYPERLINK()") == "'=HYPERLINK()"
    raw_bench = {
        "environment": {
            "godot_version": "4.6.3.stable",
            "rendering_method": "forward_plus",
            "rendering_device": "llvmpipe",
        },
        "import_duration_ms": 210.5,
        "scenarios": [
            {
                "scenario_id": "=inject_test",
                "warmup_frames": 8,
                "measured_frames": 5,
                "initial_setup_usec": 1200,
                "frame_times_usec": [1000, 1200, 1100, 1500, 2000],
                "activation_times_usec": [250, 300],
                "release_times_usec": [90, 110],
                "peak_active_chunks": 9,
                "peak_active_render_nodes": 45,
                "multimesh_batched_instances": 180,
                "engine_static_peak_bytes": 16_000_000,
            }
        ],
    }
    enriched = validate_and_enrich_benchmark_report(raw_bench)
    sc = enriched["scenarios"][0]
    assert sc["frame_time_stats"]["median_usec"] == 1200.0
    assert sc["memory"]["hardware_gpu_vram_bytes"] is None

    csv_txt = render_benchmark_csv(enriched)
    md_txt = render_benchmark_markdown(enriched)
    assert "'=inject_test" in csv_txt
    assert "NOT hardware GPU benchmarks" in md_txt

    # Cross-module optional adapter with Asset Pipeline JSON schema
    manifest = {
        "chunks": [
            {"coords": [0, 0, 0], "resource_path": "res://chunks/c0.glb"},
            {"coords": [1, 0, 0], "resource_path": "res://chunks/c1.glb"},
        ]
    }
    hints_detached = build_asset_pipeline_manifest_hints(manifest, None)
    assert hints_detached["asset_pipeline_attached"] is False
    hints_attached = build_asset_pipeline_manifest_hints(
        manifest,
        {
            "assets": [
                {
                    "relative_path": "chunks/c0.glb",
                    "size_bytes": 4096,
                    "geometry": {"triangle_count": 12},
                }
            ]
        },
    )
    assert hints_attached["matched_assets"] == 1
    assert hints_attached["unmatched_assets"] == ["chunks/c1.glb"]
