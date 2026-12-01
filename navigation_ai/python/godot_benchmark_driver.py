"""Driver spawning actual Godot 4 processes to execute controlled A-E Navigation & AI benchmarks."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from navigation_ai import REPORT_SCHEMA_VERSION, TOOLKIT_VERSION
from navigation_ai.python.safety_and_config import (
    NavigationToolkitError,
    reject_symlinks_in_path,
    require_int_range,
    utc_iso_now,
)
from navigation_ai.python.spatial_and_scheduling_ref import (
    benchmark_spatial_vs_linear,
)

DEFAULT_TIERS: tuple[int, ...] = (25, 100, 250, 500, 1000)
DEFAULT_MODES: tuple[str, ...] = ("A", "B", "C", "D", "E")


def resolve_godot_binary(explicit_godot: str | None = None) -> str:
    if explicit_godot:
        found = shutil.which(explicit_godot)
        if found:
            return found
        cand = Path(explicit_godot)
        if cand.is_file():
            return str(cand.resolve())
        raise NavigationToolkitError(
            "godot_binary_not_found",
            f"Requested Godot binary '{explicit_godot}' was not found.",
        )
    for name in ("godot-4.6.3", "godot-4.7.2", "godot4", "godot"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    raise NavigationToolkitError(
        "godot_binary_not_found",
        "No Godot 4 binary ('godot-4.6.3', 'godot-4.7.2', 'godot4') found on PATH; "
        "real engine benchmarks require an actual Godot process.",
    )


def ensure_godot_project_imported(godot_bin: str, project_dir: Path) -> None:
    cache_cfg = project_dir / ".godot" / "global_script_class_cache.cfg"
    if cache_cfg.is_file():
        return
    subprocess.run(
        [godot_bin, "--headless", "--import", "--path", str(project_dir)],
        capture_output=True,
        timeout=90,
        check=False,
    )
    for uid_file in project_dir.rglob("*.uid"):
        uid_file.unlink(missing_ok=True)


def run_godot_navigation_benchmark_suite(
    *,
    repo_root: Path,
    godot_binary: str | None = None,
    agent_counts: list[int] | None = None,
    modes: list[str] | None = None,
    warmup_frames: int = 6,
    measured_frames: int = 24,
    seed: int = 42,
) -> dict[str, Any]:
    """Execute controlled A-E benchmarks inside real Godot processes (separating import & warmup)."""
    g_bin = resolve_godot_binary(godot_binary)
    project_dir = repo_root / "navigation_ai" / "godot"
    reject_symlinks_in_path(project_dir)
    ensure_godot_project_imported(g_bin, project_dir)

    tiers = agent_counts if agent_counts is not None else list(DEFAULT_TIERS)
    sel_modes = modes if modes is not None else list(DEFAULT_MODES)

    runs: list[dict[str, Any]] = []
    for count in tiers:
        require_int_range(count, "agent_count", 1, 5000)
        for mode in sel_modes:
            mode_u = mode.strip().upper()
            if mode_u not in ("A", "B", "C", "D", "E"):
                raise NavigationToolkitError(
                    "invalid_benchmark_mode",
                    f"Unsupported benchmark mode '{mode}'; expected A..E.",
                )
            cmd = [
                g_bin,
                "--headless",
                "--path",
                str(project_dir),
                "--script",
                "res://demo/godot_benchmark_runner.gd",
                "--",
                "--agents",
                str(count),
                "--mode",
                mode_u,
                "--warmup",
                str(max(warmup_frames, 1)),
                "--frames",
                str(max(measured_frames, 2)),
                "--seed",
                str(seed),
            ]
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120, check=False
            )
            combined = proc.stdout + "\n" + proc.stderr
            if proc.returncode != 0 or "SCRIPT ERROR" in combined:
                raise NavigationToolkitError(
                    "godot_benchmark_failed",
                    f"Godot benchmark failed for mode={mode_u} agents={count}:\n{combined[:600]}",
                )
            marker_lines = [
                ln
                for ln in proc.stdout.splitlines()
                if ln.startswith("NAV_BENCHMARK_JSON:")
            ]
            if not marker_lines:
                raise NavigationToolkitError(
                    "missing_benchmark_json",
                    f"Godot process did not emit NAV_BENCHMARK_JSON marker:\n{combined[:400]}",
                )
            run_doc = json.loads(marker_lines[-1].split("NAV_BENCHMARK_JSON:", 1)[1])
            runs.append(run_doc)

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "generated_at_utc": utc_iso_now(),
        "execution_source": "godot_engine",
        "godot_binary": Path(g_bin).name,
        "seed": seed,
        "warmup_frames": warmup_frames,
        "measured_frames": measured_frames,
        "runs": runs,
        "spatial_vs_linear": benchmark_spatial_vs_linear(seed=seed),
    }
