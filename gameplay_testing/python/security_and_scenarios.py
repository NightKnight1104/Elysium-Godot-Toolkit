"""Static scenario discovery/validation, untrusted JSON/XML guards, and security boundaries.

CRITICAL SECURITY INVARIANT (Section 24):
`discover_scenarios_statically()` and `validate_scenario_dict()` perform pure-Python static
inspection ONLY. They NEVER launch a Godot binary, NEVER load `.tscn`/`.tres`/`.gd` through
Godot's `ResourceLoader`, and NEVER trigger untrusted autoloads, EditorPlugins, or
`static func _static_init()` initializers.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gameplay_testing import SCENARIO_SCHEMA_VERSION

_UTC = getattr(datetime, "UTC", datetime.timezone.utc)  # noqa: UP017

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SAFE_RES_SCENE_RE = re.compile(r"^res://[A-Za-z0-9_./-]+\.tscn$")
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

ALLOWED_STEP_TYPES: frozenset[str] = frozenset(
    {
        "load_scene",
        "wait_ready",
        "spawn_entity",
        "move_actor",
        "simulate_input",
        "execute_action",
        "assert_state",
        "expect_event",
        "save_game",
        "load_game",
        "compare_state",
        "switch_scene",
        "capture_screenshot",
        "capture_diagnostics",
    }
)

ALLOWED_ASSERTION_OPS: frozenset[str] = frozenset(
    {
        "equals",
        "not_equals",
        "approx",
        "in_range",
        "not_null",
        "is_null",
        "contains",
        "not_contains",
        "disjoint_sets",
        "distance_lte",
        "invariant_non_negative",
        "invariant_lte_key",
    }
)

VALID_TEST_STATUSES: frozenset[str] = frozenset(
    {"PASS", "FAIL", "ERROR", "TIMEOUT", "SKIP", "XFAIL", "XPASS"}
)


class GameplayTestingError(Exception):
    """Base structured error with machine-readable `code`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GameplaySecurityError(GameplayTestingError):
    """Raised on unauthorized execution, path traversal, symlink breakout, XXE, or unsafe action."""


class GameplayLimitError(GameplayTestingError):
    """Raised when untrusted input exceeds configured byte, depth, step, or process limits."""


@dataclass(frozen=True)
class GameplayTestingLimits:
    """Configurable resource limits for static parsers, runners, and artifact recorders."""

    max_json_bytes: int = 4 * 1024 * 1024  # 4 MiB
    max_xml_bytes: int = 8 * 1024 * 1024  # 8 MiB
    max_json_depth: int = 24
    max_steps_per_scenario: int = 500
    max_scenarios_discovered: int = 1_000
    max_parallel_processes: int = 4
    max_process_timeout_sec: float = 120.0
    max_repro_artifacts: int = 25
    max_repro_bundle_bytes: int = 2 * 1024 * 1024  # 2 MiB

    def validate(self) -> None:
        require_int_bounds(self.max_json_bytes, "max_json_bytes", 512, 64 * 1024 * 1024)
        require_int_bounds(self.max_xml_bytes, "max_xml_bytes", 512, 64 * 1024 * 1024)
        require_int_bounds(self.max_json_depth, "max_json_depth", 4, 128)
        require_int_bounds(
            self.max_steps_per_scenario, "max_steps_per_scenario", 1, 10_000
        )
        require_int_bounds(
            self.max_scenarios_discovered, "max_scenarios_discovered", 1, 50_000
        )
        require_int_bounds(self.max_parallel_processes, "max_parallel_processes", 1, 32)
        require_finite_number(
            self.max_process_timeout_sec, "max_process_timeout_sec", 0.5, 3600.0
        )


def utc_iso_now() -> str:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch is not None:
        try:
            dt = datetime.datetime.fromtimestamp(int(epoch), tz=_UTC)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OSError):
            pass
    return datetime.datetime.now(tz=_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def require_int_bounds(val: Any, field: str, lo: int, hi: int) -> int:
    if isinstance(val, float) and math.isfinite(val) and val.is_integer():
        val = int(val)
    if isinstance(val, bool) or not isinstance(val, int):
        raise GameplayTestingError(
            "invalid_integer",
            f"'{field}' must be an integer, got {type(val).__name__}.",
        )
    if val < lo or val > hi:
        raise GameplayLimitError(
            "integer_out_of_bounds", f"'{field}' ({val}) outside [{lo}, {hi}]."
        )
    return val


def require_finite_number(
    val: Any,
    field: str,
    lo: float | None = None,
    hi: float | None = None,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise GameplayTestingError(
            "invalid_number", f"'{field}' must be numeric, got {type(val).__name__}."
        )
    f = float(val)
    if not math.isfinite(f):
        raise GameplayTestingError(
            "non_finite_number", f"'{field}' must be finite (NaN/Infinity prohibited)."
        )
    if lo is not None and f < lo:
        raise GameplayLimitError("number_below_min", f"'{field}' ({f}) < {lo}.")
    if hi is not None and f > hi:
        raise GameplayLimitError("number_above_max", f"'{field}' ({f}) > {hi}.")
    return f


def validate_safe_id(raw: Any, field: str = "id") -> str:
    if not isinstance(raw, str) or not raw:
        raise GameplaySecurityError(
            "invalid_id", f"'{field}' must be a non-empty string."
        )
    if "\x00" in raw or "/" in raw or "\\" in raw or ".." in raw:
        raise GameplaySecurityError(
            "unsafe_id_characters", f"'{field}' contains path separator or traversal."
        )
    stem = raw.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise GameplaySecurityError(
            "windows_reserved_name",
            f"'{field}' uses Windows reserved device name '{raw}'.",
        )
    if not _SAFE_ID_RE.match(raw) or raw.endswith((".", " ")):
        raise GameplaySecurityError(
            "invalid_id_format", f"'{field}' ('{raw}') violates safe identifier syntax."
        )
    return raw


def reject_symlinks_within_root(root_dir: Path, target_path: Path) -> None:
    """Reject symlinks on `root_dir` and any component between `root_dir` and `target_path`.

    Intentionally does NOT reject OS-managed symlinks above `root_dir` (e.g., `/var -> /private/var`
    on macOS or runner temp roots), avoiding false-positive rejections on temporary directories.
    """
    if root_dir.is_symlink():
        raise GameplaySecurityError(
            "symlink_prohibited",
            f"Root directory '{root_dir.name}' is a symbolic link.",
        )
    resolved_root = root_dir.resolve()
    try:
        rel_parts = target_path.relative_to(root_dir).parts
    except ValueError:
        try:
            rel_parts = target_path.relative_to(resolved_root).parts
            root_dir = resolved_root
        except ValueError as exc:
            raise GameplaySecurityError(
                "path_escape_prohibited", "Target path lies outside root directory."
            ) from exc

    cur = root_dir
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink():
            raise GameplaySecurityError(
                "symlink_prohibited",
                f"Symbolic link component '{part}' is prohibited inside workspace.",
            )


def resolve_contained_file(root_dir: Path, rel_path: str) -> Path:
    """Resolve `rel_path` strictly inside `root_dir`, blocking traversal, reserved names & symlinks."""
    if not rel_path or "\x00" in rel_path:
        raise GameplaySecurityError("invalid_path", "Empty or NUL-containing path.")
    p_obj = Path(rel_path)
    if p_obj.is_absolute() or (len(rel_path) >= 2 and rel_path[1] == ":"):
        raise GameplaySecurityError(
            "absolute_path_prohibited", "Absolute paths are prohibited."
        )
    if root_dir.is_symlink():
        raise GameplaySecurityError(
            "symlink_prohibited", f"Root '{root_dir.name}' must not be a symlink."
        )
    for part in p_obj.parts:
        if part in ("", ".", ".."):
            raise GameplaySecurityError(
                "path_traversal_prohibited", f"Traversal segment '{part}' prohibited."
            )
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES or part.endswith((".", " ")):
            raise GameplaySecurityError(
                "unsafe_filename", f"Unsafe cross-OS filename component '{part}'."
            )

    candidate = root_dir / p_obj
    reject_symlinks_within_root(root_dir, candidate)
    resolved_root = root_dir.resolve()
    resolved_cand = candidate.resolve()
    if not resolved_cand.is_relative_to(resolved_root):
        raise GameplaySecurityError(
            "path_escape_prohibited", "Path escapes root containment."
        )
    return resolved_cand


def parse_safe_json_bytes(
    raw: bytes,
    *,
    max_bytes: int,
    max_depth: int = 24,
) -> dict[str, Any]:
    """Parse untrusted JSON bytes blocking oversized files, duplicate keys, NaN/Inf, and deep trees."""
    if not raw:
        raise GameplayTestingError("empty_json", "JSON payload is empty.")
    if len(raw) > max_bytes:
        raise GameplayLimitError(
            "json_size_exceeded",
            f"JSON size ({len(raw)} B) exceeds limit ({max_bytes} B).",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GameplayTestingError("invalid_utf8", "Invalid UTF-8 encoding.") from exc

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise GameplayTestingError(
                    "duplicate_json_key", f"Duplicate JSON key '{k}'."
                )
            out[k] = v
        return out

    def _no_nan(tok: str) -> Any:
        raise GameplayTestingError(
            "non_finite_number", f"Non-finite JSON constant '{tok}' prohibited."
        )

    try:
        doc = json.loads(text, object_pairs_hook=_no_dups, parse_constant=_no_nan)
    except GameplayTestingError:
        raise
    except json.JSONDecodeError as exc:
        raise GameplayTestingError(
            "corrupted_json", f"Malformed JSON at line {exc.lineno}: {exc.msg}"
        ) from exc

    if not isinstance(doc, dict):
        raise GameplayTestingError(
            "invalid_json_root", "Root JSON value must be an object."
        )
    _verify_json_tree(doc, 0, max_depth)
    return doc


def _verify_json_tree(node: Any, depth: int, max_depth: int) -> None:
    if depth > max_depth:
        raise GameplayLimitError(
            "json_depth_exceeded", f"JSON nesting exceeds max_depth ({max_depth})."
        )
    if isinstance(node, float) and not math.isfinite(node):
        raise GameplayTestingError("non_finite_number", "Non-finite float prohibited.")
    if isinstance(node, dict):
        for v in node.values():
            _verify_json_tree(v, depth + 1, max_depth)
    elif isinstance(node, list):
        for item in node:
            _verify_json_tree(item, depth + 1, max_depth)


def parse_safe_xml_bytes(raw: bytes, *, max_bytes: int) -> ET.Element:
    """Parse JUnit XML safely after scanning the ENTIRE buffer for DOCTYPE / ENTITY (XXE/DTD ban)."""
    if not raw:
        raise GameplayTestingError("empty_xml", "XML payload is empty.")
    if len(raw) > max_bytes:
        raise GameplayLimitError(
            "xml_size_exceeded",
            f"XML size ({len(raw)} B) exceeds limit ({max_bytes} B).",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GameplayTestingError("invalid_utf8", "Invalid UTF-8 in XML.") from exc

    # Scan the ENTIRE document (never just a prefix!) for DTD / entity declarations
    upper_text = text.upper()
    if "<!DOCTYPE" in upper_text or "<!ENTITY" in upper_text:
        raise GameplaySecurityError(
            "xml_dtd_or_xxe_prohibited",
            "XML DOCTYPE and ENTITY declarations are strictly prohibited.",
        )
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise GameplayTestingError(
            "corrupted_xml", f"Invalid XML syntax: {exc}"
        ) from exc


def validate_scenario_dict(
    doc: dict[str, Any],
    *,
    allowed_actions: set[str] | None = None,
    limits: GameplayTestingLimits | None = None,
) -> dict[str, Any]:
    """Statically validate a declarative gameplay scenario without executing any external code."""
    lim = limits or GameplayTestingLimits()
    lim.validate()

    scenario_id = validate_safe_id(doc.get("scenario_id"), "scenario_id")
    schema_ver = str(doc.get("schema_version", SCENARIO_SCHEMA_VERSION))
    if not schema_ver.startswith("1."):
        raise GameplayTestingError(
            "unsupported_scenario_schema",
            f"Unsupported scenario schema_version '{schema_ver}'.",
        )

    tags_raw = doc.get("tags", [])
    if not isinstance(tags_raw, list) or len(tags_raw) > 32:
        raise GameplayTestingError(
            "invalid_tags", "'tags' must be a list of <= 32 strings."
        )
    tags = [validate_safe_id(t, "tag") for t in tags_raw]

    timeout_sec = require_finite_number(
        doc.get("timeout_sec", 15.0), "timeout_sec", 0.1, lim.max_process_timeout_sec
    )
    expected_failure = bool(doc.get("expected_failure", False))
    skip_reason = str(doc.get("skip_reason", "")).strip()
    seed = require_int_bounds(doc.get("seed", 42), "seed", 0, 2_147_483_647)

    steps_raw = doc.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise GameplayTestingError(
            "missing_steps",
            f"Scenario '{scenario_id}' must define a non-empty 'steps' list.",
        )
    if len(steps_raw) > lim.max_steps_per_scenario:
        raise GameplayLimitError(
            "too_many_steps",
            f"Scenario '{scenario_id}' exceeds max_steps_per_scenario ({lim.max_steps_per_scenario}).",
        )

    seen_step_ids: set[str] = set()
    validated_steps: list[dict[str, Any]] = []
    for idx, step in enumerate(steps_raw):
        if not isinstance(step, dict):
            raise GameplayTestingError(
                "invalid_step", f"Step #{idx} must be an object."
            )
        step_id = validate_safe_id(
            step.get("step_id", f"step_{idx + 1:03d}"), "step_id"
        )
        if step_id in seen_step_ids:
            raise GameplayTestingError(
                "duplicate_step_id",
                f"Duplicate step_id '{step_id}' in '{scenario_id}'.",
            )
        seen_step_ids.add(step_id)

        step_type = str(step.get("type", ""))
        if step_type not in ALLOWED_STEP_TYPES:
            raise GameplaySecurityError(
                "prohibited_step_type",
                f"Step '{step_id}' uses unrecognized or unsafe step type '{step_type}'.",
            )

        depends_on = step.get("depends_on")
        if depends_on is not None:
            dep_id = validate_safe_id(depends_on, "depends_on")
            if dep_id not in seen_step_ids or dep_id == step_id:
                raise GameplayTestingError(
                    "invalid_step_dependency",
                    f"Step '{step_id}' depends_on '{dep_id}' which has not executed prior.",
                )

        params = step.get("params", {})
        if not isinstance(params, dict):
            raise GameplayTestingError(
                "invalid_step_params", f"Step '{step_id}' params must be dict."
            )
        _validate_step_security_rules(step_id, step_type, params, allowed_actions)

        validated_steps.append(
            {
                "step_id": step_id,
                "type": step_type,
                "depends_on": depends_on,
                "params": params,
            }
        )

    return {
        "scenario_id": scenario_id,
        "schema_version": schema_ver,
        "name": str(doc.get("name", scenario_id))[:160],
        "tags": tags,
        "seed": seed,
        "timeout_sec": timeout_sec,
        "expected_failure": expected_failure,
        "skip_reason": skip_reason,
        "requires_process_restart": bool(doc.get("requires_process_restart", False)),
        "steps": validated_steps,
    }


def _validate_step_security_rules(
    step_id: str,
    step_type: str,
    params: dict[str, Any],
    allowed_actions: set[str] | None,
) -> None:
    # Prohibit raw method/script/eval keys in ALL declarative steps!
    forbidden_param_keys = {
        "script",
        "gdscript",
        "eval",
        "expression",
        "method_name",
        "call_method",
        "autoload",
        "shell",
    }
    bad_keys = forbidden_param_keys & set(params.keys())
    if bad_keys:
        raise GameplaySecurityError(
            "arbitrary_execution_key_prohibited",
            f"Step '{step_id}' contains prohibited code-execution key(s): {sorted(bad_keys)}.",
        )

    if step_type in ("load_scene", "switch_scene"):
        scene_p = str(params.get("scene_path", ""))
        if ".." in scene_p or not _SAFE_RES_SCENE_RE.match(scene_p):
            raise GameplaySecurityError(
                "unsafe_scene_path",
                f"Step '{step_id}' scene_path '{scene_p}' must be a safe 'res://.../*.tscn' path.",
            )
    elif step_type == "execute_action":
        action_id = validate_safe_id(params.get("action_id"), f"{step_id}.action_id")
        if allowed_actions is not None and action_id not in allowed_actions:
            raise GameplaySecurityError(
                "unregistered_gameplay_action",
                f"Step '{step_id}' references unregistered action_id '{action_id}'.",
            )
    elif step_type == "assert_state":
        op = str(params.get("op", "equals"))
        if op not in ALLOWED_ASSERTION_OPS:
            raise GameplaySecurityError(
                "unsupported_assertion_op",
                f"Step '{step_id}' uses unsupported assertion op '{op}'.",
            )


def discover_scenarios_statically(
    scenarios_dir: Path,
    *,
    tag_filter: str = "",
    scenario_filter: str = "",
    allowed_actions: set[str] | None = None,
    limits: GameplayTestingLimits | None = None,
) -> list[dict[str, Any]]:
    """Discover & statically validate `*.json` scenario files WITHOUT invoking Godot."""
    lim = limits or GameplayTestingLimits()
    lim.validate()
    if scenarios_dir.is_symlink():
        raise GameplaySecurityError(
            "symlink_prohibited", "Scenarios directory must not be a symbolic link."
        )
    if not scenarios_dir.is_dir():
        raise GameplayTestingError(
            "missing_directory", "Scenarios directory does not exist."
        )

    found: list[dict[str, Any]] = []
    for json_path in sorted(scenarios_dir.rglob("*.json")):
        reject_symlinks_within_root(scenarios_dir, json_path)
        if len(found) >= lim.max_scenarios_discovered:
            raise GameplayLimitError(
                "scenario_discovery_limit_exceeded",
                f"Exceeded max_scenarios_discovered ({lim.max_scenarios_discovered}).",
            )
        raw_doc = parse_safe_json_bytes(
            json_path.read_bytes(),
            max_bytes=lim.max_json_bytes,
            max_depth=lim.max_json_depth,
        )
        norm = validate_scenario_dict(
            raw_doc, allowed_actions=allowed_actions, limits=lim
        )
        if tag_filter and tag_filter not in norm["tags"]:
            continue
        if scenario_filter and scenario_filter not in norm["scenario_id"]:
            continue
        norm["source_relpath"] = json_path.relative_to(scenarios_dir).as_posix()
        found.append(norm)

    found.sort(key=lambda s: str(s["scenario_id"]))
    return found


def sanitize_csv_cell(value: Any) -> str:
    if value is None:
        return ""
    s = str(value)
    stripped = s.lstrip(" ")
    if stripped and stripped[0] in _CSV_FORMULA_PREFIXES:
        return "'" + s
    return s


def escape_html(value: Any) -> str:
    if value is None:
        return ""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )
