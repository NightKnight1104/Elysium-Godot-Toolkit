"""Authorized Godot subprocess runner with timeout, renderer verification & GPU provenance."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from character_animation.python.security_and_static_inspector import (
    CharacterSecurityError,
    CharacterToolkitError,
    CharacterToolkitLimits,
    parse_safe_json_bytes,
)

_SAFE_ENV_KEYS = (
    "PATH",
    "HOME",
    "USER",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "XDG_RUNTIME_DIR",
    "LIBGL_ALWAYS_SOFTWARE",
    "VK_ICD_FILENAMES",
    "VK_DRIVER_FILES",
    "MESA_VK_DEVICE_SELECT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "SOURCE_DATE_EPOCH",
)

_SOFTWARE_ADAPTER_KEYWORDS = (
    "llvmpipe",
    "lavapipe",
    "softpipe",
    "swiftshader",
    "microsoft basic render",
    "warp",
    "dummy",
    "headless",
)


def classify_gpu_provenance(
    display_driver: str, rendering_method: str, adapter_name: str
) -> str:
    low_disp = display_driver.lower()
    low_rm = rendering_method.lower()
    low_ad = adapter_name.lower()
    if low_disp == "headless" or low_rm == "dummy" or not low_ad:
        return "headless_or_dummy_no_gpu"
    if any(kw in low_ad for kw in _SOFTWARE_ADAPTER_KEYWORDS):
        return "cpu_software_rasterizer"
    return "physical_or_virtualized_hardware_gpu"


@dataclass(frozen=True)
class GodotRunResult:
    status: str
    exit_code: int
    duration_ms: float
    stdout_tail: str
    stderr_tail: str
    parsed_json: dict[str, Any] | None
    error_code: str = ""
    error_message: str = ""


class GodotCharacterRunner:
    """Executes Godot harnesses only when `--allow-project-execution` is explicitly enabled."""

    def __init__(self, limits: CharacterToolkitLimits | None = None) -> None:
        self.limits = limits or CharacterToolkitLimits()
        self.limits.validate()

    def run_harness(
        self,
        *,
        allow_project_execution: bool,
        godot_bin: str,
        project_dir: Path,
        script_res_path: str = "res://demo/demo_cli_harness.gd",
        headless: bool = True,
        rendering_method: str = "",
        strict_renderer_check: bool = False,
        user_args: list[str] | None = None,
        timeout_sec: float = 60.0,
    ) -> GodotRunResult:
        if not allow_project_execution:
            raise CharacterSecurityError(
                "execution_not_authorized",
                "Launching Godot executes project GDScript, Autoloads, EditorPlugins, and "
                "_static_init() outside a sandbox. Pass --allow-project-execution to authorize.",
            )
        resolved_bin = self._resolve_godot(godot_bin)
        self._verify_project(project_dir)
        if (
            not script_res_path.startswith("res://")
            or not script_res_path.endswith(".gd")
            or ".." in script_res_path
        ):
            raise CharacterSecurityError(
                "unsafe_script_path", f"Unsafe script '{script_res_path}'."
            )

        bounded_timeout = min(
            max(float(timeout_sec), 0.5), self.limits.max_process_timeout_sec
        )
        with tempfile.TemporaryDirectory(prefix="elysium_charanim_") as tmp_s:
            tmp_root = Path(tmp_s)
            json_out = tmp_root / "harness_out.json"
            env = self._build_isolated_env(tmp_root)

            cmd: list[str] = [resolved_bin]
            if headless:
                cmd.append("--headless")
            if rendering_method:
                if rendering_method not in (
                    "forward_plus",
                    "mobile",
                    "gl_compatibility",
                ):
                    raise CharacterSecurityError(
                        "invalid_rendering_method",
                        f"Unsupported rendering_method '{rendering_method}'.",
                    )
                cmd.extend(["--rendering-method", rendering_method])
            cmd.extend(
                ["--path", str(project_dir.resolve()), "-s", script_res_path, "--"]
            )
            if user_args:
                cmd.extend(str(a) for a in user_args)
            cmd.append(f"--json-out={json_out}")

            popen_kwargs: dict[str, Any] = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "env": env,
                "cwd": str(project_dir.resolve()),
            }
            if os.name == "posix":
                popen_kwargs["start_new_session"] = True
            else:
                popen_kwargs["creationflags"] = getattr(
                    subprocess, "CREATE_NEW_PROCESS_GROUP", 0
                )

            t0 = time.monotonic()
            proc = subprocess.Popen(cmd, **popen_kwargs)
            try:
                out_s, err_s = proc.communicate(timeout=bounded_timeout)
            except subprocess.TimeoutExpired:
                self._kill_tree(proc)
                return GodotRunResult(
                    status="TIMEOUT",
                    exit_code=124,
                    duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    stdout_tail="",
                    stderr_tail=f"Godot timed out after {bounded_timeout:.2f}s.",
                    parsed_json=None,
                    error_code="process_timeout",
                    error_message=f"Godot timed out after {bounded_timeout:.2f}s.",
                )

            dur = round((time.monotonic() - t0) * 1000.0, 2)
            rc = int(proc.returncode or 0)
            out_tail = out_s[-8192:] if out_s else ""
            err_tail = err_s[-8192:] if err_s else ""

            if not json_out.is_file():
                return GodotRunResult(
                    status="ERROR",
                    exit_code=rc if rc != 0 else 2,
                    duration_ms=dur,
                    stdout_tail=out_tail,
                    stderr_tail=err_tail,
                    parsed_json=None,
                    error_code="missing_runner_output",
                    error_message="Godot exited without writing structured report JSON.",
                )

            doc = parse_safe_json_bytes(
                json_out.read_bytes(),
                max_bytes=self.limits.max_file_bytes,
                max_depth=self.limits.max_json_depth,
            )
            doc["gpu_provenance"] = classify_gpu_provenance(
                str(doc.get("display_driver", "")),
                str(doc.get("rendering_method", "")),
                str(doc.get("video_adapter_name", "")),
            )

            if strict_renderer_check and rendering_method:
                actual_rm = str(doc.get("rendering_method", ""))
                if actual_rm != rendering_method:
                    return GodotRunResult(
                        status="ERROR",
                        exit_code=3,
                        duration_ms=dur,
                        stdout_tail=out_tail,
                        stderr_tail=err_tail,
                        parsed_json=doc,
                        error_code="renderer_mismatch",
                        error_message=(
                            f"Requested renderer '{rendering_method}', got '{actual_rm}'."
                        ),
                    )

            passed = rc == 0 and bool(doc.get("passed", False))
            return GodotRunResult(
                status="PASS" if passed else ("ERROR" if rc >= 2 else "FAIL"),
                exit_code=0 if passed else (rc if rc != 0 else 1),
                duration_ms=dur,
                stdout_tail=out_tail,
                stderr_tail=err_tail,
                parsed_json=doc,
                error_code="" if passed else "check_failed",
                error_message="" if passed else "One or more checks reported failure.",
            )

    @staticmethod
    def _resolve_godot(godot_bin: str) -> str:
        if not godot_bin or "\x00" in godot_bin:
            raise CharacterToolkitError(
                "missing_godot_binary", "Godot binary not specified."
            )
        w = shutil.which(godot_bin)
        if w:
            return w
        p = Path(godot_bin)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p.resolve())
        raise CharacterToolkitError(
            "godot_binary_not_found", f"Godot executable '{godot_bin}' not found."
        )

    @staticmethod
    def _verify_project(project_dir: Path) -> None:
        if project_dir.is_symlink():
            raise CharacterSecurityError(
                "symlink_prohibited", "Godot project directory must not be a symlink."
            )
        pf = project_dir / "project.godot"
        if not pf.is_file() or pf.is_symlink():
            raise CharacterToolkitError(
                "invalid_godot_project",
                f"Missing valid 'project.godot' in '{project_dir}'.",
            )

    @staticmethod
    def _build_isolated_env(tmp_root: Path) -> dict[str, str]:
        env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
        xdg_d = tmp_root / "xdg_data"
        xdg_c = tmp_root / "xdg_config"
        xdg_d.mkdir(parents=True, exist_ok=True)
        xdg_c.mkdir(parents=True, exist_ok=True)
        env["XDG_DATA_HOME"] = str(xdg_d)
        env["XDG_CONFIG_HOME"] = str(xdg_c)
        env["APPDATA"] = str(xdg_d)
        env["LOCALAPPDATA"] = str(xdg_d)
        return env

    @staticmethod
    def _kill_tree(proc: subprocess.Popen[str]) -> None:
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.communicate(timeout=2.0)
        except (subprocess.TimeoutExpired, OSError):
            pass
