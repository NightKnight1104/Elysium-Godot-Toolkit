"""Isolated Godot 4 `.tres` material builder, reload verifier, and preview renderer."""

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

from pbr_materials.python.io_safety import (
    PbrToolkitError,
    PbrValidationError,
    atomic_write_bytes,
    atomic_write_json,
    compute_sha256,
    reject_symlinks_in_chain,
    sanitize_identifier,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PBR_GODOT_PROJECT = ROOT / "pbr_materials" / "godot"

LEAK_WARNING_RE = re.compile(
    r"^WARNING:[ \t]+(?:\d+[ \t]+)?ObjectDB instances?[ \t]+(?:(?:was|were)[ \t]+)?leaked at exit\b",
    re.MULTILINE,
)
ENGINE_ERROR_RE = re.compile(r"^\s*(?:SCRIPT ERROR|ERROR):", re.MULTILINE)
PBR_BUILD_OK_RE = re.compile(
    r"^PBR_GODOT_OK mode=(headless_logic|rendered_preview) materials=(\d+) renderer=([^\s/]+)/([^\s]+)\s*$",
    re.MULTILINE,
)
RES_PREFIX_RE = re.compile(r"res://(?:[A-Za-z0-9_.-]+/?)*")
PBR_GDTEST_OK_RE = re.compile(
    r"^PBR_TEST_SUMMARY passed=(\d+) failed=(\d+)\s*$", re.MULTILINE
)


def _run_isolated(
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
        msg = f"ERROR: Could not start command: {exc.strerror or type(exc).__name__}\n"
        return msg, None, False, time.monotonic() - t0


def _verify_active_renderer(
    env_info: dict[str, Any], expected_renderer: str, rendered: bool
) -> None:
    is_dummy = bool(env_info.get("is_headless_or_dummy", True))
    active_method = str(env_info.get("rendering_method", ""))
    active_driver = str(env_info.get("rendering_driver", ""))

    if rendered:
        if is_dummy:
            raise PbrValidationError(
                "renderer_mismatch",
                "Rendered preview requested, but active backend is headless/dummy.",
            )
        if active_method != expected_renderer:
            raise PbrValidationError(
                "renderer_mismatch",
                f"Renderer fallback/mismatch: expected '{expected_renderer}', "
                f"got '{active_method}' (driver='{active_driver}').",
            )
        if expected_renderer == "forward_plus" and active_driver in (
            "",
            "dummy",
            "opengl3",
        ):
            raise PbrValidationError(
                "renderer_mismatch",
                f"Invalid driver '{active_driver}' for forward_plus (OpenGL/dummy fallback).",
            )
        if expected_renderer == "gl_compatibility" and active_driver != "opengl3":
            raise PbrValidationError(
                "renderer_mismatch",
                f"Unexpected driver '{active_driver}' for gl_compatibility.",
            )


def run_godot_material_build(
    godot_bin: str,
    prepared_dir: Path,
    material_spec: dict[str, Any],
    output_dir: Path,
    render_preview: bool = False,
    renderer: str = "gl_compatibility",
    use_xvfb: bool = True,
    res_prefix_override: str | None = None,
    godot_project_dir: Path = DEFAULT_PBR_GODOT_PROJECT,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Generate and verify `.tres` material resource(s) (and optional rendered preview PNGs)."""
    resolved_godot = shutil.which(godot_bin) or (
        str(Path(godot_bin).resolve()) if Path(godot_bin).is_file() else None
    )
    if not resolved_godot:
        raise PbrValidationError(
            "missing_godot", f"Godot executable not found: '{godot_bin}'."
        )
    if render_preview and renderer not in (
        "gl_compatibility",
        "forward_plus",
        "mobile",
    ):
        raise PbrValidationError(
            "invalid_renderer", f"Unsupported renderer: '{renderer}'."
        )
    if res_prefix_override is not None and (
        not RES_PREFIX_RE.fullmatch(res_prefix_override)
        or ".." in res_prefix_override.split("/")
    ):
        raise PbrValidationError(
            "invalid_res_prefix",
            "--godot-res-prefix must be a res:// path of [A-Za-z0-9_.-] segments "
            "without '..' (it is written verbatim into the .tres).",
        )
    if render_preview and use_xvfb and not shutil.which("xvfb-run"):
        raise PbrValidationError(
            "missing_xvfb", "xvfb-run is required when use_xvfb=True."
        )

    reject_symlinks_in_chain(prepared_dir)
    reject_symlinks_in_chain(output_dir)
    mat_name = sanitize_identifier(
        str(material_spec.get("material_name", "material")), "material_name"
    )

    with tempfile.TemporaryDirectory(prefix="elysium-pbr-godot-") as tmp:
        work = Path(tmp)
        proj_copy = work / "pbr_project"
        shutil.copytree(
            godot_project_dir, proj_copy, ignore=shutil.ignore_patterns(".godot")
        )

        stage_mat_dir = proj_copy / "generated_materials" / mat_name
        stage_tex_dir = stage_mat_dir / "textures"
        stage_tex_dir.mkdir(parents=True, exist_ok=True)

        src_tex_dir = prepared_dir / "textures"
        if src_tex_dir.is_dir():
            for png in sorted(src_tex_dir.glob("*.png")):
                if png.is_symlink():
                    raise PbrValidationError(
                        "symlink_prohibited", f"Symlink texture: {png.name}"
                    )
                shutil.copyfile(png, stage_tex_dir / png.name)

        job_out = work / "job_out"
        job_out.mkdir(parents=True, exist_ok=True)

        spec_payload = dict(material_spec)
        spec_payload["stage_res_base"] = f"res://generated_materials/{mat_name}"
        if res_prefix_override:
            spec_payload["PortableResPrefix"] = res_prefix_override
        spec_file = work / "material_build_spec.json"
        atomic_write_json(spec_file, spec_payload)

        # Import textures cleanly so Godot generates valid CompressedTexture2D imports
        imp_log, imp_code, imp_to, imp_sec = _run_isolated(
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
            raise PbrToolkitError(
                "godot_import_failed",
                f"Godot texture import failed (exit={imp_code}, timeout={imp_to}).",
            )

        cmd: list[str] = []
        expected_rnd = renderer if render_preview else "dummy"
        if render_preview:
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
                    "res://addons/elysium_pbr_materials/pbr_cli_entry.tscn",
                    "--",
                    f"--spec={spec_file}",
                    f"--output-dir={job_out}",
                    "--render-preview",
                    f"--expect-renderer={renderer}",
                ]
            )
        else:
            cmd.extend(
                [
                    resolved_godot,
                    "--headless",
                    "--verbose",
                    "--path",
                    str(proj_copy),
                    "res://addons/elysium_pbr_materials/pbr_cli_entry.tscn",
                    "--",
                    f"--spec={spec_file}",
                    f"--output-dir={job_out}",
                    "--expect-renderer=dummy",
                ]
            )

        run_log, run_code, run_to, run_sec = _run_isolated(
            cmd, work / "profile-run", timeout_sec
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(output_dir / "godot_build.log", run_log.encode("utf-8"))

        if run_to or run_code != 0:
            raise PbrToolkitError(
                "godot_build_failed",
                f"Godot material build failed (exit={run_code}, timeout={run_to}).",
            )
        if ENGINE_ERROR_RE.search(run_log):
            raise PbrToolkitError(
                "godot_engine_error", "Engine/script error during material build."
            )
        if LEAK_WARNING_RE.search(run_log):
            raise PbrToolkitError(
                "godot_leak_warning", "ObjectDB leak warning at Godot exit."
            )

        if len(PBR_BUILD_OK_RE.findall(run_log)) != 1:
            raise PbrToolkitError(
                "missing_build_summary", "Missing PBR_GODOT_OK summary line."
            )

        result_json_path = job_out / "godot_material_result.json"
        if not result_json_path.is_file():
            raise PbrToolkitError(
                "missing_result_json", "godot_material_result.json not produced."
            )
        result_data = json.loads(result_json_path.read_text(encoding="utf-8"))
        _verify_active_renderer(
            result_data.get("environment", {}), expected_rnd, render_preview
        )

        # Atomically publish generated `.tres` and any preview PNGs into `output_dir`
        tres_name = str(result_data["tres_file"])
        stage_tres = stage_mat_dir / tres_name
        if not stage_tres.is_file():
            raise PbrToolkitError(
                "missing_tres", f"Generated .tres missing: {tres_name}"
            )

        tres_text = stage_tres.read_text(encoding="utf-8")
        if res_prefix_override:
            clean_prefix = res_prefix_override.rstrip("/")
            tres_text = tres_text.replace(
                f"res://generated_materials/{mat_name}", clean_prefix
            )
        out_tres = output_dir / tres_name
        atomic_write_bytes(out_tres, tres_text.encode("utf-8"))

        published_previews: list[dict[str, Any]] = []
        for prev in result_data.get("previews", []):
            p_name = str(prev["file"])
            src_p = job_out / p_name
            if not src_p.is_file() or src_p.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                raise PbrToolkitError(
                    "invalid_preview_png", f"Invalid preview PNG: {p_name}"
                )
            dst_p = output_dir / p_name
            atomic_write_bytes(dst_p, src_p.read_bytes())
            published_previews.append(
                {
                    "camera": prev.get("camera"),
                    "file": p_name,
                    "sha256": compute_sha256(dst_p),
                    "bytes": dst_p.stat().st_size,
                }
            )

        return {
            "execution_kind": "rendered_preview"
            if render_preview
            else "headless_logic",
            "import_seconds": round(imp_sec, 3),
            "build_seconds": round(run_sec, 3),
            "environment": result_data.get("environment", {}),
            "material_class": result_data.get("material_class"),
            "tres_file": tres_name,
            "tres_sha256": compute_sha256(out_tres),
            "tres_reload_verified": bool(result_data.get("reload_verified", False)),
            "previews": published_previews,
        }


def run_godot_pbr_tests(
    godot_bin: str,
    mode: str = "headless_logic",
    renderer: str = "dummy",
    use_xvfb: bool = False,
    godot_project_dir: Path = DEFAULT_PBR_GODOT_PROJECT,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Run `test_pbr_godot.gd` either as `headless_logic` or `rendered_preview` under Xvfb."""
    resolved_godot = shutil.which(godot_bin) or (
        str(Path(godot_bin).resolve()) if Path(godot_bin).is_file() else None
    )
    if not resolved_godot:
        raise PbrValidationError(
            "missing_godot", f"Godot executable not found: '{godot_bin}'."
        )

    with tempfile.TemporaryDirectory(prefix="elysium-pbr-gdtest-") as tmp:
        work = Path(tmp)
        proj_copy = work / "pbr_project"
        shutil.copytree(
            godot_project_dir, proj_copy, ignore=shutil.ignore_patterns(".godot")
        )

        imp_log, imp_code, imp_to, _ = _run_isolated(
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
            return {"status": "failed", "execution_kind": mode, "log": imp_log}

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
                    "res://tests/test_pbr_godot.gd",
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
                    "res://tests/test_pbr_godot.gd",
                    "--",
                    f"--expect-renderer={renderer}",
                ]
            )

        log, code, timed_out, sec = _run_isolated(
            cmd, work / "profile-test", timeout_sec
        )
        matches = PBR_GDTEST_OK_RE.findall(log)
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
