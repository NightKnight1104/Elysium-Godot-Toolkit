"""Untrusted input bounds, cross-platform Windows/Linux path & filename safety, and sanitization."""

from __future__ import annotations

import datetime
import html
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CSV_DANGEROUS_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r", "\n")

WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_FORBIDDEN_FILENAME_CHARS = frozenset('<>:"/\\|?*')


class SavegameError(Exception):
    """Base error for savegame validation, integrity, migration, or technical failures."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class SavegameSecurityError(SavegameError):
    """Raised on path traversal, symlinks, Windows reserved names, or unauthorized writes."""


class SavegameLimitError(SavegameError):
    """Raised when file size, nesting depth, array length, or key count exceeds limits."""


class SavegameCorruptionError(SavegameError):
    """Raised when a savegame or backup fails container, UTF-8, JSON, or SHA-256 verification."""


@dataclass(frozen=True)
class SaveLimits:
    """Explicit bounds protecting against malformed or oversized untrusted save files."""

    max_file_bytes: int = 33_554_432  # 32 MiB
    max_recursion_depth: int = 32
    max_array_length: int = 50_000
    max_dict_keys: int = 10_000
    max_string_bytes: int = 1_048_576  # 1 MiB
    max_preview_bytes: int = 4_194_304  # 4 MiB

    def validate(self) -> None:
        require_int(self.max_file_bytes, "max_file_bytes", 512, 536_870_912)
        require_int(self.max_recursion_depth, "max_recursion_depth", 2, 256)
        require_int(self.max_array_length, "max_array_length", 1, 5_000_000)
        require_int(self.max_dict_keys, "max_dict_keys", 1, 1_000_000)
        require_int(self.max_string_bytes, "max_string_bytes", 64, 67_108_864)
        require_int(self.max_preview_bytes, "max_preview_bytes", 512, 67_108_864)


def require_int(
    value: Any,
    name: str,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SavegameError(
            "invalid_integer",
            f"Parameter '{name}' must be an integer, got {type(value).__name__}.",
        )
    if min_val is not None and value < min_val:
        raise SavegameError(
            "out_of_range", f"Parameter '{name}' ({value}) must be >= {min_val}."
        )
    if max_val is not None and value > max_val:
        raise SavegameError(
            "out_of_range", f"Parameter '{name}' ({value}) must be <= {max_val}."
        )
    return value


def require_finite_float(
    value: Any,
    name: str,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SavegameError(
            "invalid_number",
            f"Parameter '{name}' must be a finite number, got {type(value).__name__}.",
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise SavegameError("non_finite_number", f"Parameter '{name}' must be finite.")
    if min_val is not None and fval < min_val:
        raise SavegameError(
            "out_of_range", f"Parameter '{name}' ({fval}) must be >= {min_val}."
        )
    if max_val is not None and fval > max_val:
        raise SavegameError(
            "out_of_range", f"Parameter '{name}' ({fval}) must be <= {max_val}."
        )
    return fval


def validate_stable_identifier(raw_id: str, kind: str = "identifier") -> str:
    """Validate a cross-platform profile, slot, or module ID (rejecting Windows reserved names)."""
    if not isinstance(raw_id, str) or not _SAFE_ID_RE.match(raw_id):
        raise SavegameSecurityError(
            "invalid_identifier",
            f"Invalid {kind} '{raw_id}': use 1..64 ASCII letters, digits, '_', or '-'.",
        )
    stem_upper = raw_id.split(".", 1)[0].upper()
    if stem_upper in WINDOWS_RESERVED_STEMS:
        raise SavegameSecurityError(
            "windows_reserved_name",
            f"{kind.capitalize()} '{raw_id}' uses Windows reserved device name '{stem_upper}'.",
        )
    return raw_id


def validate_safe_filename_component(name: str) -> str:
    """Validate a single filename component across both Linux and Windows rules."""
    if not name or name in (".", "..") or "\x00" in name:
        raise SavegameSecurityError(
            "invalid_filename", "Empty or traversal filename component."
        )
    if name[-1] in (" ", "."):
        raise SavegameSecurityError(
            "windows_invalid_trailing_char",
            f"Filename '{name}' ends with space or period (invalid on Windows).",
        )
    if any(ch in _FORBIDDEN_FILENAME_CHARS or ord(ch) < 32 for ch in name):
        raise SavegameSecurityError(
            "invalid_filename_chars",
            f"Filename '{name}' contains prohibited characters.",
        )
    stem_upper = name.split(".", 1)[0].upper()
    if stem_upper in WINDOWS_RESERVED_STEMS:
        raise SavegameSecurityError(
            "windows_reserved_name",
            f"Filename '{name}' uses Windows reserved device name '{stem_upper}'.",
        )
    return name


def reject_symlinks_in_chain(target: Path, stop_at: Path | None = None) -> None:
    if "\x00" in str(target):
        raise SavegameSecurityError("null_byte_path", "Null byte prohibited in path.")
    stop_res = stop_at.resolve() if (stop_at is not None and stop_at.exists()) else None
    cur = target
    seen: set[str] = set()
    while True:
        key = str(cur)
        if key in seen:
            break
        seen.add(key)
        if cur.is_symlink():
            raise SavegameSecurityError(
                "symlink_prohibited", f"Symbolic link prohibited: '{cur.name}'."
            )
        if stop_res is not None and cur.exists() and cur.resolve() == stop_res:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def resolve_contained_save_path(root_dir: Path, relative_subpath: str | Path) -> Path:
    """Resolve `relative_subpath` strictly inside `root_dir`, enforcing cross-OS filename rules."""
    raw = str(relative_subpath)
    if "\x00" in raw or "\\" in raw:
        raise SavegameSecurityError(
            "invalid_path", f"Prohibited characters in path '{raw}'."
        )
    reject_symlinks_in_chain(root_dir)
    rel_p = Path(raw)
    if rel_p.is_absolute():
        raise SavegameSecurityError(
            "absolute_path_prohibited", "Absolute save path prohibited."
        )
    for part in rel_p.parts:
        validate_safe_filename_component(part)
    candidate = root_dir / rel_p
    reject_symlinks_in_chain(candidate, stop_at=root_dir)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root_dir.resolve()):
        raise SavegameSecurityError(
            "path_traversal_detected", f"Path '{raw}' escapes authorized save root."
        )
    return resolved


_UTC = getattr(datetime, "UTC", datetime.timezone.utc)  # noqa: UP017


def utc_iso_now() -> str:
    """Return deterministic ISO-8601 UTC timestamp (respecting `SOURCE_DATE_EPOCH` if set)."""
    epoch_env = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if epoch_env:
        try:
            dt = datetime.datetime.fromtimestamp(int(epoch_env), tz=_UTC)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OSError, OverflowError):
            pass
    return datetime.datetime.now(_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize_csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise SavegameError(
                "non_finite_number", "Non-finite float prohibited in CSV."
            )
        return str(value)
    text = str(value)
    if text and text[0] in CSV_DANGEROUS_PREFIXES:
        return "'" + text
    return text


def escape_html(value: Any) -> str:
    return html.escape(str(value), quote=True)
