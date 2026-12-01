"""Reproducible synthetic savegame serialization, validation, I/O, and migration benchmarks."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from savegame_migration import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from savegame_migration.python.format_codec import Vec3Val, build_savegame_container
from savegame_migration.python.migrations_and_diff import (
    build_reference_migration_executor,
)
from savegame_migration.python.safety_and_limits import (
    reject_symlinks_in_chain,
    sanitize_csv_cell,
)
from savegame_migration.python.storage_and_backups import (
    BackupPolicy,
    SavegameStorageManager,
)

BENCHMARK_DISCLAIMER: str = (
    "Controlled synthetic savegame persistence benchmark separating CPU codec/validation/migration "
    "time from filesystem read/write I/O. Results depend on OS page cache and storage media."
)


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = (p / 100.0) * (len(sorted_vals) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return round(sorted_vals[lo], 2)
    return round(sorted_vals[lo] * (1.0 - (pos - lo)) + sorted_vals[hi] * (pos - lo), 2)


def _build_synthetic_v2_payload(item_count: int) -> dict[str, Any]:
    return {
        "player_name": "BenchmarkExplorer",
        "level": 42,
        "xp_total": 9_007_199_254_740_999,  # > 2^53 int64 tag path!
        "gold": 125_000,
        "world_position": Vec3Val(128.5, 14.25, -512.75),
        "inventory": [
            {
                "object_id": f"obj_item_{i:05d}",
                "resource_id": "wpn_rusty_sword" if (i % 2 == 0) else "item_oak_shield",
                "quantity": (i % 20) + 1,
            }
            for i in range(item_count)
        ],
    }


def run_synthetic_benchmarks(iterations: int = 12) -> dict[str, Any]:
    tiers = [
        ("small_10_entities", 10),
        ("medium_250_entities", 250),
        ("large_2000_entities", 2000),
    ]
    executor = build_reference_migration_executor()
    tier_results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="elysium_save_bench_") as tmp_dir:
        mgr = SavegameStorageManager(
            Path(tmp_dir) / "saves",
            backup_policy=BackupPolicy(max_backups_per_slot=3),
        )
        for tier_id, count in tiers:
            payload = _build_synthetic_v2_payload(count)
            # Warm-up pass
            mgr.save_slot(
                profile_id="bench", slot_id=tier_id, payload=payload, schema_version=2
            )

            ser_samples: list[float] = []
            wio_samples: list[float] = []
            des_samples: list[float] = []
            rio_samples: list[float] = []
            mig_samples: list[float] = []
            file_bytes = 0

            for _ in range(max(iterations, 2)):
                s_res = mgr.save_slot(
                    profile_id="bench",
                    slot_id=tier_id,
                    payload=payload,
                    schema_version=2,
                )
                ser_samples.append(float(s_res["cpu_serialize_usec"]))
                wio_samples.append(float(s_res["io_write_usec"]))
                file_bytes = int(s_res["size_bytes"])

                l_res = mgr.load_slot("bench", tier_id, decode_types=True)
                diag = l_res["_diagnostics"]
                des_samples.append(float(diag["cpu_deserialize_usec"]))
                rio_samples.append(float(diag["io_read_usec"]))

                base_c = build_savegame_container(
                    profile_id="bench",
                    slot_id=tier_id,
                    payload=payload,
                    schema_version=2,
                )
                _, m_log = executor.migrate_container(base_c, 3)
                mig_samples.append(float(m_log["total_migration_usec"]))

            for arr in (
                ser_samples,
                wio_samples,
                des_samples,
                rio_samples,
                mig_samples,
            ):
                arr.sort()

            tier_results.append(
                {
                    "tier_id": tier_id,
                    "entity_count": count,
                    "iterations": iterations,
                    "file_bytes": file_bytes,
                    "cpu_serialize_median_usec": _pct(ser_samples, 50.0),
                    "cpu_serialize_p95_usec": _pct(ser_samples, 95.0),
                    "fs_write_io_median_usec": _pct(wio_samples, 50.0),
                    "fs_write_io_p95_usec": _pct(wio_samples, 95.0),
                    "cpu_deserialize_median_usec": _pct(des_samples, 50.0),
                    "fs_read_io_median_usec": _pct(rio_samples, 50.0),
                    "migration_v2_to_v3_median_usec": _pct(mig_samples, 50.0),
                }
            )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "disclaimer": BENCHMARK_DISCLAIMER,
        "platform": sys.platform,
        "python_version": sys.version.split()[0],
        "tiers": tier_results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="run_savegame_benchmark.py")
    p.add_argument("--iterations", type=int, default=12)
    p.add_argument("--output-dir", type=Path, required=True)
    args = p.parse_args(argv)

    reject_symlinks_in_chain(args.output_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    rep = run_synthetic_benchmarks(iterations=max(args.iterations, 2))
    rep["wall_elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

    (args.output_dir / "savegame_benchmark.json").write_text(
        json.dumps(rep, indent=2) + "\n", encoding="utf-8"
    )
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    cols = [
        "tier_id",
        "entity_count",
        "file_bytes",
        "cpu_serialize_median_usec",
        "fs_write_io_median_usec",
        "cpu_deserialize_median_usec",
        "fs_read_io_median_usec",
        "migration_v2_to_v3_median_usec",
    ]
    writer.writerow(cols)
    for row in rep["tiers"]:
        writer.writerow([sanitize_csv_cell(row.get(c)) for c in cols])
    (args.output_dir / "savegame_benchmark.csv").write_text(
        buf.getvalue(), encoding="utf-8"
    )
    sys.stdout.write(
        f"[savegame-bench] Completed {len(rep['tiers'])} tiers in {rep['wall_elapsed_ms']} ms\n"
    )
    return 0
