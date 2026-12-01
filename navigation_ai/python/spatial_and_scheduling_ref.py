"""Pure-Python 3D/XZ SpatialHashIndex vs LinearReference verifier and comparative benchmark."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class SpatialEntry:
    entry_id: str
    pos: tuple[float, float, float]
    cell: tuple[int, int, int]
    agent_class: str
    groups: frozenset[str]


class SpatialHashIndex3DRef:
    """Deterministic 3D / XZ spatial hash grid matching `ElysiumSpatialIndex3D` semantics."""

    def __init__(
        self,
        cell_size: float = 8.0,
        vertical_cell_size: float = 4.0,
        xz_only: bool = False,
    ) -> None:
        if cell_size <= 0.0 or vertical_cell_size <= 0.0:
            raise ValueError("cell_size and vertical_cell_size must be positive.")
        self.cell_size = cell_size
        self.vertical_cell_size = vertical_cell_size
        self.xz_only = xz_only
        self._cells: dict[tuple[int, int, int], set[str]] = {}
        self._items: dict[str, SpatialEntry] = {}

    def _to_cell(self, pos: tuple[float, float, float]) -> tuple[int, int, int]:
        cx = math.floor(pos[0] / self.cell_size)
        cy = 0 if self.xz_only else math.floor(pos[1] / self.vertical_cell_size)
        cz = math.floor(pos[2] / self.cell_size)
        return (cx, cy, cz)

    def upsert(
        self,
        entry_id: str,
        pos: tuple[float, float, float],
        agent_class: str = "",
        groups: tuple[str, ...] = (),
    ) -> None:
        new_cell = self._to_cell(pos)
        old = self._items.get(entry_id)
        if old is not None:
            if old.cell != new_cell:
                bucket = self._cells.get(old.cell)
                if bucket is not None:
                    bucket.discard(entry_id)
                    if not bucket:
                        del self._cells[old.cell]
                self._cells.setdefault(new_cell, set()).add(entry_id)
            old.pos = pos
            old.cell = new_cell
            old.agent_class = agent_class
            old.groups = frozenset(groups)
        else:
            self._items[entry_id] = SpatialEntry(
                entry_id, pos, new_cell, agent_class, frozenset(groups)
            )
            self._cells.setdefault(new_cell, set()).add(entry_id)

    def remove(self, entry_id: str) -> bool:
        old = self._items.pop(entry_id, None)
        if old is None:
            return False
        bucket = self._cells.get(old.cell)
        if bucket is not None:
            bucket.discard(entry_id)
            if not bucket:
                del self._cells[old.cell]
        return True

    def query_radius(
        self,
        origin: tuple[float, float, float],
        radius: float,
        *,
        max_results: int = 0,
        filter_class: str = "",
        filter_group: str = "",
        exclude_id: str = "",
        max_vertical_diff: float = -1.0,
    ) -> list[tuple[str, float]]:
        r_sq = radius * radius
        min_c = self._to_cell(
            (origin[0] - radius, origin[1] - radius, origin[2] - radius)
        )
        max_c = self._to_cell(
            (origin[0] + radius, origin[1] + radius, origin[2] + radius)
        )
        ys = 0 if self.xz_only else min_c[1]
        ye = 0 if self.xz_only else max_c[1]

        hits: list[tuple[str, float]] = []
        for cx in range(min_c[0], max_c[0] + 1):
            for cy in range(ys, ye + 1):
                for cz in range(min_c[2], max_c[2] + 1):
                    bucket = self._cells.get((cx, cy, cz))
                    if not bucket:
                        continue
                    for eid in bucket:
                        if eid == exclude_id:
                            continue
                        item = self._items[eid]
                        if filter_class and item.agent_class != filter_class:
                            continue
                        if filter_group and filter_group not in item.groups:
                            continue
                        if (
                            max_vertical_diff >= 0.0
                            and abs(item.pos[1] - origin[1]) > max_vertical_diff
                        ):
                            continue
                        d_sq = self._dist_sq(origin, item.pos)
                        if d_sq <= r_sq + 1e-9:
                            hits.append((eid, d_sq))
        hits.sort(key=lambda t: (round(t[1], 7), t[0]))
        return hits[:max_results] if max_results > 0 else hits

    def query_linear_reference(
        self,
        origin: tuple[float, float, float],
        radius: float,
        *,
        max_results: int = 0,
        filter_class: str = "",
        filter_group: str = "",
        exclude_id: str = "",
        max_vertical_diff: float = -1.0,
    ) -> list[tuple[str, float]]:
        r_sq = radius * radius
        hits: list[tuple[str, float]] = []
        for eid, item in self._items.items():
            if eid == exclude_id:
                continue
            if filter_class and item.agent_class != filter_class:
                continue
            if filter_group and filter_group not in item.groups:
                continue
            if (
                max_vertical_diff >= 0.0
                and abs(item.pos[1] - origin[1]) > max_vertical_diff
            ):
                continue
            d_sq = self._dist_sq(origin, item.pos)
            if d_sq <= r_sq + 1e-9:
                hits.append((eid, d_sq))
        hits.sort(key=lambda t: (round(t[1], 7), t[0]))
        return hits[:max_results] if max_results > 0 else hits

    def _dist_sq(
        self, a: tuple[float, float, float], b: tuple[float, float, float]
    ) -> float:
        dx = a[0] - b[0]
        dz = a[2] - b[2]
        if self.xz_only:
            return dx * dx + dz * dz
        dy = a[1] - b[1]
        return dx * dx + dy * dy + dz * dz

    @property
    def non_empty_cell_count(self) -> int:
        return len(self._cells)

    @property
    def total_bucket_entries(self) -> int:
        return sum(len(b) for b in self._cells.values())


def benchmark_spatial_vs_linear(seed: int = 42) -> list[dict[str, Any]]:
    """Compare spatial hash vs linear search, explicitly including unfavorable cases."""
    rng = random.Random(seed)
    scenarios = [
        # Favorable: large world, local neighborhood radius
        ("large_world_1000_local_r12", 1000, 400.0, 12.0, 8.0, 200),
        ("medium_world_250_local_r10", 250, 200.0, 10.0, 8.0, 200),
        # Unfavorable 1: tiny agent count where dict-bucket overhead exceeds 15-item scan
        ("tiny_15_agents_overhead_case", 15, 40.0, 15.0, 4.0, 200),
        # Unfavorable 2: whole-map radius covering nearly every cell
        ("whole_map_radius_no_advantage", 300, 60.0, 85.0, 4.0, 100),
    ]
    results: list[dict[str, Any]] = []
    for name, count, extent, radius, cell_sz, queries in scenarios:
        idx = SpatialHashIndex3DRef(cell_size=cell_sz, vertical_cell_size=4.0)
        for i in range(count):
            pos = (
                rng.uniform(-extent, extent),
                rng.choice((0.0, 5.0)),
                rng.uniform(-extent, extent),
            )
            idx.upsert(f"ag_{i:04d}", pos, "npc", ("crowd",))

        q_points = [
            (rng.uniform(-extent, extent), 0.0, rng.uniform(-extent, extent))
            for _ in range(queries)
        ]

        t0 = time.perf_counter()
        sp_total_hits = 0
        for qp in q_points:
            sp_total_hits += len(idx.query_radius(qp, radius))
        sp_usec = (time.perf_counter() - t0) * 1_000_000.0 / queries

        t1 = time.perf_counter()
        lin_total_hits = 0
        for qp in q_points:
            lin_total_hits += len(idx.query_linear_reference(qp, radius))
        lin_usec = (time.perf_counter() - t1) * 1_000_000.0 / queries

        assert sp_total_hits == lin_total_hits
        speedup = round(lin_usec / sp_usec, 3) if sp_usec > 0.0 else 1.0
        results.append(
            {
                "scenario": name,
                "agent_count": count,
                "query_radius": radius,
                "cell_size": cell_sz,
                "spatial_mean_usec": round(sp_usec, 2),
                "linear_mean_usec": round(lin_usec, 2),
                "speedup_vs_linear": speedup,
                "spatial_faster": speedup > 1.0,
            }
        )
    return results
