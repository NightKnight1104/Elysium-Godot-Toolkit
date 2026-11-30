"""Isolated Godot 4 scene capture and GDScript test runner with strict renderer validation."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GODOT_PROJECT = ROOT / "visual_regression" / "godot"

LEAK_WARNING_RE = re.compile(
    r"^WARNING:[ \t]+(?:\d+[ \t]+)?ObjectDB instances?[ \t]+(?:(?:was|were)[ \t]+)?leaked at exit\b",
    re.MULTILINE,
)
ENGINE_ERROR_RE = re.compile(r"^\s*(?:SCRIPT ERROR|ERROR):", re.MULTILINE)
CAPTURE_DONE_RE = re.compile(
    r"^VR_CAPTURE_OK shots=(\d+) renderer=([^\s/]+)/([^\s]+) sw=(true|false)\s*$",
    re.MULTILINE,
)
VR_TEST_SUMMARY_RE = re.compile(
    r"^VR_TEST_SUMMARY passed=(\d+) failed=(\d+)\s*$", re.MULTILINE
)


class CaptureExecutionError(Exception):
    """Raised when Godot scene capture or renderer validation fails."""


def _run_isolated_process(
    command: list[str], profile_dir: Path, timeout_sec: int
) -> tuple[str, int | None, bool, float]:
    env = os.environ.copy()
    for var_name, subdir in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        target = profile_dir / subdir
        target.mkdir(parents=True, exist_ok=True)
        env[var_name] = str(target)

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout_sec,
            check=False,
        )
        return (
            proc.stdout.decode("utf-8", "replace"),
            proc.returncode,
            False,
            time.monotonic() - t0,
        )
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or b""
        return raw.decode("utf-8", "replace"), None, True, time.monotonic() - t0
    except OSError as exc:
        msg = f"ERROR: Failed to start process: {exc.strerror or type(exc).__name__}\n"
        return msg, None, False, time.monotonic() - t0


def validate_renderer_environment(
    env_info: dict[str, Any], expected_renderer: str
) -> list[str]:
    """Ensure active renderer matches requested renderer without dummy/OpenGL fallback."""
    errors: list[str] = []
    if bool(env_info.get("is_headless_or_dummy", True)):
        errors.append(
            "Active backend is headless/dummy; real visual rendering is required."
        )
    active_method = str(env_info.get("rendering_method", ""))
    active_driver = str(env_info.get("rendering_driver", ""))
    if active_method != expected_renderer:
        errors.append(
            f"Renderer fallback/mismatch: expected '{expected_renderer}', got '{active_method}' "
            f"(driver='{active_driver}')."
        )
    if expected_renderer == "forward_plus" and active_driver in (
        "",
        "dummy",
        "opengl3",
    ):
        errors.append(
            f"Invalid driver '{active_driver}' for forward_plus (silent OpenGL/dummy fallback)."
        )
    if expected_renderer == "gl_compatibility" and active_driver != "opengl3":
        errors.append(
            f"Unexpected driver '{active_driver}' for gl_compatibility (expected 'opengl3')."
        )
    return errors


def run_godot_capture(
    godot_bin: str,
    capture_manifest: dict[str, Any],
    output_dir: Path,
    renderer: str = "gl_compatibility",
    use_xvfb: bool = True,
    godot_project_dir: Path = DEFAULT_GODOT_PROJECT,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Execute deterministic multi-scene/multi-camera Godot capture in an isolated temp copy."""
    resolved_godot = shutil.which(godot_bin) or (
        str(Path(godot_bin).resolve()) if Path(godot_bin).is_file() else None
    )
    if not resolved_godot:
        raise CaptureExecutionError(f"Godot executable not found: {godot_bin}")
    if renderer not in ("gl_compatibility", "forward_plus", "mobile"):
        raise CaptureExecutionError(f"Unsupported rendering method: {renderer}")
    if use_xvfb and not shutil.which("xvfb-run"):
        raise CaptureExecutionError(
            "use_xvfb=True requested, but xvfb-run is not on PATH."
        )
    if not (godot_project_dir / "project.godot").is_file():
        raise CaptureExecutionError(
            f"project.godot not found in {godot_project_dir.name}"
        )

    abs_out = output_dir.resolve()
    abs_out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="elysium-vr-capture-") as tmp:
        work = Path(tmp)
        proj_copy = work / "godot_project"
        shutil.copytree(
            godot_project_dir, proj_copy, ignore=shutil.ignore_patterns(".godot")
        )

        manifest_file = work / "capture_manifest.json"
        manifest_file.write_text(
            json.dumps(capture_manifest, indent=2) + "\n", encoding="utf-8"
        )

        import_log, import_code, import_to, import_sec = _run_isolated_process(
            [
                resolved_godot,
                "--headless",
                "--path",
                str(proj_copy),
                "--editor",
                "--import",
            ],
            work / "profile-import",
            timeout_sec,
        )
        (abs_out / "godot_import.log").write_text(import_log, encoding="utf-8")
        if import_to or import_code != 0 or ENGINE_ERROR_RE.search(import_log):
            raise CaptureExecutionError(
                f"Godot project import failed (exit={import_code}, timeout={import_to})."
            )

        cmd: list[str] = []
        if use_xvfb:
            cmd.extend(["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24"])
        cmd.extend(
            [
                resolved_godot,
                "--rendering-method",
                renderer,
                "--audio-driver",
                "Dummy",
                "--fixed-fps",
                "60",
                "--path",
                str(proj_copy),
                "res://addons/elysium_visual_regression/vr_capture_runner.tscn",
                "--",
                f"--manifest={manifest_file}",
                f"--output-dir={abs_out}",
                f"--expect-renderer={renderer}",
            ]
        )

        cap_log, cap_code, cap_to, cap_sec = _run_isolated_process(
            cmd, work / "profile-capture", timeout_sec
        )
        (abs_out / "godot_capture.log").write_text(cap_log, encoding="utf-8")

        if cap_to:
            raise CaptureExecutionError(
                f"Godot capture timed out after {timeout_sec}s."
            )
        if cap_code != 0:
            raise CaptureExecutionError(
                f"Godot capture exited with code {cap_code}. Check godot_capture.log."
            )
        if ENGINE_ERROR_RE.search(cap_log):
            raise CaptureExecutionError(
                "Engine/script error detected during Godot capture."
            )
        if LEAK_WARNING_RE.search(cap_log):
            raise CaptureExecutionError(
                "ObjectDB leak warning detected at Godot capture exit."
            )

        matches = CAPTURE_DONE_RE.findall(cap_log)
        if len(matches) != 1:
            raise CaptureExecutionError(
                "Missing or duplicate VR_CAPTURE_OK summary line in log."
            )

        summary_path = abs_out / "capture_summary.json"
        if not summary_path.is_file():
            raise CaptureExecutionError(
                "capture_summary.json was not written by Godot runner."
            )

        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CaptureExecutionError(f"Invalid capture_summary.json: {exc}") from exc

        env_errors = validate_renderer_environment(
            summary.get("environment", {}), renderer
        )
        if env_errors:
            raise CaptureExecutionError("; ".join(env_errors))

        shots = summary.get("shots", [])
        if not isinstance(shots, list) or len(shots) == 0:
            raise CaptureExecutionError("Capture summary reported zero captured shots.")

        for shot in shots:
            png_file = abs_out / str(shot.get("image_file", ""))
            meta_file = abs_out / str(shot.get("meta_file", ""))
            if not png_file.is_file() or png_file.stat().st_size < 128:
                raise CaptureExecutionError(
                    f"Captured PNG missing or empty: {png_file.name}"
                )
            if png_file.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                raise CaptureExecutionError(
                    f"Captured file has invalid PNG signature: {png_file.name}"
                )
            if not meta_file.is_file():
                raise CaptureExecutionError(
                    f"Captured metadata missing: {meta_file.name}"
                )
            shot_meta = json.loads(meta_file.read_text(encoding="utf-8"))
            shot_env_errs = validate_renderer_environment(
                shot_meta.get("environment", {}), renderer
            )
            if shot_env_errs:
                raise CaptureExecutionError("; ".join(shot_env_errs))

        summary["runner"] = {
            "import_seconds": round(import_sec, 3),
            "capture_seconds": round(cap_sec, 3),
            "execution_kind": "rendered_viewport",
            "xvfb_used": use_xvfb,
        }
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return dict(summary)


def run_godot_vr_tests(
    godot_bin: str,
    mode: str = "headless_logic",
    renderer: str = "dummy",
    use_xvfb: bool = False,
    godot_project_dir: Path = DEFAULT_GODOT_PROJECT,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Run GDScript unit/capture tests (`headless_logic` vs `rendered_viewport`)."""
    resolved_godot = shutil.which(godot_bin) or (
        str(Path(godot_bin).resolve()) if Path(godot_bin).is_file() else None
    )
    if not resolved_godot:
        raise CaptureExecutionError(f"Godot executable not found: {godot_bin}")

    with tempfile.TemporaryDirectory(prefix="elysium-vr-gdtest-") as tmp:
        work = Path(tmp)
        proj_copy = work / "godot_project"
        shutil.copytree(
            godot_project_dir, proj_copy, ignore=shutil.ignore_patterns(".godot")
        )

        imp_log, imp_code, imp_to, _ = _run_isolated_process(
            [
                resolved_godot,
                "--headless",
                "--path",
                str(proj_copy),
                "--editor",
                "--import",
            ],
            work / "profile-import",
            timeout_sec,
        )
        if imp_to or imp_code != 0 or ENGINE_ERROR_RE.search(imp_log):
            return {
                "status": "failed",
                "execution_kind": mode,
                "reason": "import_failed",
                "log": imp_log,
            }

        cmd: list[str] = []
        if mode == "headless_logic":
            cmd.extend(
                [
                    resolved_godot,
                    "--headless",
                    "--verbose",
                    "--path",
                    str(proj_copy),
                    "--script",
                    "res://tests/test_vr_capture.gd",
                    "--",
                    "--expect-renderer=dummy",
                ]
            )
        else:
            if use_xvfb:
                cmd.extend(["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24"])
            cmd.extend(
                [
                    resolved_godot,
                    "--rendering-method",
                    renderer,
                    "--audio-driver",
                    "Dummy",
                    "--fixed-fps",
                    "60",
                    "--path",
                    str(proj_copy),
                    "--script",
                    "res://tests/test_vr_capture.gd",
                    "--",
                    f"--expect-renderer={renderer}",
                ]
            )

        log, code, timed_out, sec = _run_isolated_process(
            cmd, work / "profile-test", timeout_sec
        )
        matches = VR_TEST_SUMMARY_RE.findall(log)
        passed = int(matches[0][0]) if len(matches) == 1 else None
        failed = int(matches[0][1]) if len(matches) == 1 else None
        leaks = bool(LEAK_WARNING_RE.search(log))
        errors = bool(ENGINE_ERROR_RE.search(log))
        ok = (
            not timed_out
            and code == 0
            and not leaks
            and not errors
            and passed is not None
            and passed > 0
            and failed == 0
        )
        return {
            "status": "passed" if ok else "failed",
            "execution_kind": mode,
            "requested_renderer": renderer,
            "passed_assertions": passed,
            "failed_assertions": failed,
            "exit_code": code,
            "timed_out": timed_out,
            "leak_warning": leaks,
            "engine_errors": errors,
            "seconds": round(sec, 3),
            "log": log,
        }
