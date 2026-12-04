"""Flaky test detection across multi-seed/timing runs & before/after regression comparison.

CRITICAL INVARIANT (Sections 17 & 28):
`FlakyTestDetector` NEVER masks an intermittent failure as a clean green run. Every single
attempt (`status`, `seed`, `duration_ms`, `failed_step_id`, `message`) and `initial_failure`
are preserved verbatim in the flaky analysis report.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from gameplay_testing import REPRO_BUNDLE_SCHEMA_VERSION
from gameplay_testing.python.security_and_scenarios import (
    GameplaySecurityError,
    GameplayTestingError,
    GameplayTestingLimits,
    parse_safe_json_bytes,
    require_int_bounds,
    utc_iso_now,
    validate_safe_id,
    validate_scenario_dict,
)


def load_repro_bundle_statically(
    bundle_path: Path,
    *,
    limits: GameplayTestingLimits | None = None,
) -> dict[str, Any]:
    """Load and validate a `.repro.json` failure bundle statically without executing code."""
    lim = limits or GameplayTestingLimits()
    lim.validate()
    if bundle_path.is_symlink():
        raise GameplaySecurityError(
            "symlink_prohibited", "Repro bundle file must not be a symbolic link."
        )
    if not bundle_path.is_file():
        raise GameplayTestingError(
            "missing_repro_bundle", f"Bundle '{bundle_path}' not found."
        )

    doc = parse_safe_json_bytes(
        bundle_path.read_bytes(),
        max_bytes=lim.max_repro_bundle_bytes,
        max_depth=lim.max_json_depth,
    )
    schema = str(doc.get("schema_version", ""))
    if schema != REPRO_BUNDLE_SCHEMA_VERSION:
        raise GameplayTestingError(
            "unsupported_repro_schema",
            f"Unsupported repro bundle schema_version '{schema}'.",
        )
    validate_safe_id(doc.get("scenario_id"), "scenario_id")
    snap = doc.get("scenario_snapshot")
    if not isinstance(snap, dict):
        raise GameplayTestingError(
            "missing_scenario_snapshot", "Repro bundle lacks 'scenario_snapshot'."
        )
    doc["scenario_snapshot"] = validate_scenario_dict(snap, limits=lim)
    return doc


class FlakyTestDetector:
    """Executes repeated runs with fixed or varied seeds to classify stability vs flakiness."""

    def __init__(self, limits: GameplayTestingLimits | None = None) -> None:
        self.limits = limits or GameplayTestingLimits()
        self.limits.validate()

    def analyze_repeated_runs(
        self,
        *,
        run_iteration_fn: Callable[[int, int], dict[str, Any]],
        num_runs: int = 5,
        base_seed: int = 42,
        vary_seeds: bool = True,
    ) -> dict[str, Any]:
        """Execute `num_runs` iterations via `run_iteration_fn(run_index, seed)` and classify each scenario."""
        bounded_runs = require_int_bounds(num_runs, "num_runs", 2, 100)
        require_int_bounds(base_seed, "base_seed", 0, 2_147_483_647)

        per_scenario_attempts: dict[str, list[dict[str, Any]]] = {}
        run_summaries: list[dict[str, Any]] = []

        for idx in range(bounded_runs):
            seed = (base_seed + idx * 9973) % 2_147_483_647 if vary_seeds else base_seed
            suite_doc = run_iteration_fn(idx, seed)
            run_summaries.append(
                {
                    "run_index": idx,
                    "seed": seed,
                    "suite_passed": bool(suite_doc.get("suite_passed", False)),
                    "aborted": bool(suite_doc.get("aborted", False)),
                }
            )
            for res in suite_doc.get("results", []):
                if not isinstance(res, dict):
                    continue
                sid = str(res.get("scenario_id", "unknown"))
                per_scenario_attempts.setdefault(sid, []).append(
                    {
                        "run_index": idx,
                        "seed": seed,
                        "status": str(res.get("status", "ERROR")),
                        "duration_ms": float(res.get("duration_ms", 0.0)),
                        "failed_step_id": str(res.get("failed_step_id", "")),
                        "message": str(res.get("message", "")),
                    }
                )

        classifications: list[dict[str, Any]] = []
        flaky_count = 0
        deterministic_fail_count = 0

        for sid in sorted(per_scenario_attempts.keys()):
            attempts = per_scenario_attempts[sid]
            total = len(attempts)
            passes = sum(1 for a in attempts if a["status"] in ("PASS", "XFAIL"))
            fails = total - passes
            initial_failure: dict[str, Any] | None = next(
                (a for a in attempts if a["status"] not in ("PASS", "XFAIL")),
                None,
            )
            if passes == total and total == bounded_runs:
                verdict = "STABLE_PASS"
            elif passes == 0:
                verdict = "DETERMINISTIC_FAIL"
                deterministic_fail_count += 1
            else:
                verdict = "FLAKY"
                flaky_count += 1

            classifications.append(
                {
                    "scenario_id": sid,
                    "classification": verdict,
                    "total_runs": total,
                    "pass_count": passes,
                    "fail_count": fails,
                    "pass_rate": round(passes / max(total, 1), 4),
                    "initial_failure": initial_failure,
                    "attempts": attempts,
                }
            )

        any_aborted = any(r["aborted"] for r in run_summaries)
        all_clean = (
            not any_aborted
            and len(classifications) > 0
            and flaky_count == 0
            and deterministic_fail_count == 0
        )
        return {
            "generated_utc": utc_iso_now(),
            "num_runs": bounded_runs,
            "base_seed": base_seed,
            "vary_seeds": vary_seeds,
            "all_stable_and_passing": all_clean,
            "flaky_scenario_count": flaky_count,
            "deterministic_fail_count": deterministic_fail_count,
            "scenarios": classifications,
            "run_summaries": run_summaries,
        }


class RegressionRunComparator:
    """Compares two gameplay test suite JSON reports (baseline vs candidate)."""

    @staticmethod
    def compare_suite_reports(
        baseline_doc: dict[str, Any],
        candidate_doc: dict[str, Any],
    ) -> dict[str, Any]:
        base_map = RegressionRunComparator._index_by_id(baseline_doc)
        cand_map = RegressionRunComparator._index_by_id(candidate_doc)

        all_ids = sorted(set(base_map.keys()) | set(cand_map.keys()))
        newly_failing: list[dict[str, Any]] = []
        newly_fixed: list[dict[str, Any]] = []
        still_failing: list[str] = []
        still_passing: list[str] = []
        added_or_removed: list[dict[str, Any]] = []
        timing_deltas: list[dict[str, Any]] = []

        good_statuses = {"PASS", "XFAIL"}
        bad_statuses = {"FAIL", "ERROR", "TIMEOUT", "XPASS"}

        for sid in all_ids:
            b = base_map.get(sid)
            c = cand_map.get(sid)
            if b is None or c is None:
                added_or_removed.append(
                    {
                        "scenario_id": sid,
                        "baseline_status": b["status"] if b else "ABSENT",
                        "candidate_status": c["status"] if c else "ABSENT",
                    }
                )
                continue

            b_st = str(b.get("status", "ERROR"))
            c_st = str(c.get("status", "ERROR"))
            b_ms = float(b.get("duration_ms", 0.0))
            c_ms = float(c.get("duration_ms", 0.0))
            timing_deltas.append(
                {
                    "scenario_id": sid,
                    "baseline_ms": round(b_ms, 2),
                    "candidate_ms": round(c_ms, 2),
                    "delta_ms": round(c_ms - b_ms, 2),
                }
            )

            if b_st in good_statuses and c_st in bad_statuses:
                newly_failing.append(
                    {
                        "scenario_id": sid,
                        "baseline_status": b_st,
                        "candidate_status": c_st,
                        "failed_step_id": str(c.get("failed_step_id", "")),
                        "message": str(c.get("message", "")),
                    }
                )
            elif b_st in bad_statuses and c_st in good_statuses:
                newly_fixed.append(
                    {
                        "scenario_id": sid,
                        "baseline_status": b_st,
                        "candidate_status": c_st,
                    }
                )
            elif c_st in bad_statuses:
                still_failing.append(sid)
            elif c_st in good_statuses:
                still_passing.append(sid)

        has_regressions = len(newly_failing) > 0 or bool(
            candidate_doc.get("aborted", False)
        )
        return {
            "generated_utc": utc_iso_now(),
            "has_regressions": has_regressions,
            "newly_failing_count": len(newly_failing),
            "newly_fixed_count": len(newly_fixed),
            "still_failing_count": len(still_failing),
            "still_passing_count": len(still_passing),
            "newly_failing": newly_failing,
            "newly_fixed": newly_fixed,
            "still_failing": still_failing,
            "still_passing": still_passing,
            "added_or_removed": added_or_removed,
            "timing_deltas": timing_deltas,
        }

    @staticmethod
    def _index_by_id(report_doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for item in report_doc.get("results", []):
            if isinstance(item, dict) and "scenario_id" in item:
                out[str(item["scenario_id"])] = item
        return out
