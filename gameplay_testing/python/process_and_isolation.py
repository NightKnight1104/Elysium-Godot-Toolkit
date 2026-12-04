"""Isolated test-profile sentinel enforcement & multi-process Godot runner orchestration.

Enforces two strict invariants:
1. Test-profile isolation (`IsolatedTestProfileDir`): refuses to write to or delete any non-empty
   directory that lacks `.elysium_test_profile_owner.json` (`owner == "elysium_gameplay_testing"`).
2. Explicit execution authorization (`GodotTestProcessManager`): refuses to spawn any Godot OS
   process unless `allow_project_execution=True` is explicitly passed, uses list-only `subprocess`
   arguments (`shell=False`), enforces timeouts with process-tree cleanup, verifies active renderer
   when requested, and orchestrates real two-process OS restart persistence verification.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gameplay_testing.python.security_and_scenarios import (
    GameplaySecurityError,
    GameplayTestingError,
    GameplayTestingLimits,
    parse_safe_json_bytes,
    reject_symlinks_within_root,
    utc_iso_now,
    validate_safe_id,
)

TEST_PROFILE_SENTINEL = ".elysium_test_profile_owner.json"
TEST_PROFILE_OWNER = "elysium_gameplay_testing"
_SAFE_ENV_PASSTHROUGH = (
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


class IsolatedTestProfileDir:
    """Manages an isolated gameplay-test profile root guarded by `.elysium_test_profile_owner.json`."""

    def __init__(self, root_dir: Path, *, profile_label: str = "default") -> None:
        self.root_dir = root_dir
        self.profile_label = validate_safe_id(profile_label, "profile_label")
        self._verified = False

    @property
    def sentinel_path(self) -> Path:
        return self.root_dir / TEST_PROFILE_SENTINEL

    def initialize(self) -> Path:
        if self.root_dir.is_symlink():
            raise GameplaySecurityError(
                "symlink_prohibited",
                f"Test profile root '{self.root_dir}' must not be a symbolic link.",
            )
        if self.root_dir.exists():
            if not self.root_dir.is_dir():
                raise GameplaySecurityError(
                    "invalid_profile_root",
                    f"Test profile root '{self.root_dir}' is not a directory.",
                )
            if self.sentinel_path.exists():
                self._verify_sentinel()
            elif any(self.root_dir.iterdir()):
                raise GameplaySecurityError(
                    "unowned_profile_directory_refused",
                    f"Refusing to use non-empty directory '{self.root_dir}' without "
                    f"valid '{TEST_PROFILE_SENTINEL}' ownership marker.",
                )
        else:
            self.root_dir.mkdir(parents=True, exist_ok=True)

        if not self.sentinel_path.exists():
            payload = {
                "owner": TEST_PROFILE_OWNER,
                "schema_version": "1.0.0",
                "profile_label": self.profile_label,
                "created_utc": utc_iso_now(),
            }
            self.sentinel_path.write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )

        for sub in ("profiles", "xdg_data", "xdg_config", "repro_bundles", "reports"):
            sub_p = self.root_dir / sub
            sub_p.mkdir(parents=True, exist_ok=True)
            reject_symlinks_within_root(self.root_dir, sub_p)

        self._verified = True
        return self.root_dir

    def verify_owned(self) -> None:
        if not self._verified:
            self._verify_sentinel()
            self._verified = True
        else:
            self._verify_sentinel()

    def cleanup(self) -> None:
        """Delete the isolated profile directory ONLY after verifying ownership sentinel."""
        self.verify_owned()
        if self.root_dir.is_symlink():
            raise GameplaySecurityError(
                "symlink_prohibited", "Refusing to cleanup symlinked root."
            )
        shutil.rmtree(self.root_dir)
        self._verified = False

    def build_isolated_os_env(
        self, extra_vars: dict[str, str] | None = None
    ) -> dict[str, str]:
        """Construct a sanitized subprocess env redirecting OS user/config dirs into the test sandbox."""
        self.verify_owned()
        env: dict[str, str] = {}
        for k in _SAFE_ENV_PASSTHROUGH:
            val = os.environ.get(k)
            if val is not None:
                env[k] = val

        xdg_data = str((self.root_dir / "xdg_data").resolve())
        xdg_cfg = str((self.root_dir / "xdg_config").resolve())
        env["XDG_DATA_HOME"] = xdg_data
        env["XDG_CONFIG_HOME"] = xdg_cfg
        env["APPDATA"] = xdg_data
        env["LOCALAPPDATA"] = xdg_data
        env["ELYSIUM_TEST_PROFILE_ROOT"] = str(self.root_dir.resolve())
        if extra_vars:
            for ek, ev in extra_vars.items():
                if not ek.startswith("ELYSIUM_"):
                    raise GameplaySecurityError(
                        "disallowed_env_override",
                        f"Only ELYSIUM_* env vars may be injected into test runner, got '{ek}'.",
                    )
                env[ek] = str(ev)
        return env

    def _verify_sentinel(self) -> None:
        if self.root_dir.is_symlink() or self.sentinel_path.is_symlink():
            raise GameplaySecurityError(
                "symlink_prohibited", "Profile sentinel or root is a symbolic link."
            )
        if not self.sentinel_path.is_file():
            raise GameplaySecurityError(
                "unowned_profile_directory_refused",
                f"Missing ownership sentinel '{TEST_PROFILE_SENTINEL}' in '{self.root_dir}'.",
            )
        doc = parse_safe_json_bytes(self.sentinel_path.read_bytes(), max_bytes=65536)
        if doc.get("owner") != TEST_PROFILE_OWNER:
            raise GameplaySecurityError(
                "invalid_profile_owner",
                f"Invalid sentinel owner '{doc.get('owner')}' in '{self.sentinel_path}'.",
            )


@dataclass(frozen=True)
class ProcessRunOutcome:
    status: str
    exit_code: int
    pid: int
    process_instance_id: str
    duration_ms: float
    stdout_tail: str
    stderr_tail: str
    parsed_report: dict[str, Any] | None
    error_code: str = ""
    error_message: str = ""


class GodotTestProcessManager:
    """Spawns isolated Godot test processes safely with explicit authorization & timeout control."""

    def __init__(self, limits: GameplayTestingLimits | None = None) -> None:
        self.limits = limits or GameplayTestingLimits()
        self.limits.validate()

    def execute_godot_script(
        self,
        *,
        allow_project_execution: bool,
        godot_bin: str,
        project_dir: Path,
        script_res_path: str,
        profile_sandbox: IsolatedTestProfileDir,
        headless: bool = True,
        rendering_method: str = "",
        strict_renderer_check: bool = False,
        user_args: list[str] | None = None,
        extra_env: dict[str, str] | None = None,
        timeout_sec: float = 30.0,
        expected_json_out: Path | None = None,
    ) -> ProcessRunOutcome:
        if not allow_project_execution:
            raise GameplaySecurityError(
                "execution_not_authorized",
                "Executing a Godot project runs GDScript, autoloads, and plugins outside a sandbox. "
                "Pass --allow-project-execution explicitly to authorize test execution.",
            )

        resolved_bin = self._resolve_godot_binary(godot_bin)
        self._verify_project_dir(project_dir)
        profile_sandbox.verify_owned()

        if (
            not script_res_path.startswith("res://")
            or not script_res_path.endswith(".gd")
            or ".." in script_res_path
        ):
            raise GameplaySecurityError(
                "unsafe_script_path",
                f"Test harness script '{script_res_path}' must be a safe 'res://.../*.gd' path.",
            )

        bounded_timeout = min(
            max(float(timeout_sec), 0.5), self.limits.max_process_timeout_sec
        )
        instance_id = uuid.uuid4().hex
        cmd: list[str] = [resolved_bin]
        if headless:
            cmd.append("--headless")
        if rendering_method:
            if rendering_method not in ("forward_plus", "mobile", "gl_compatibility"):
                raise GameplaySecurityError(
                    "invalid_rendering_method",
                    f"Unsupported rendering_method '{rendering_method}'.",
                )
            cmd.extend(["--rendering-method", rendering_method])
        cmd.extend(["--path", str(project_dir.resolve()), "-s", script_res_path])
        if user_args:
            cmd.append("--")
            cmd.extend(str(a) for a in user_args)

        merged_extra = dict(extra_env or {})
        merged_extra["ELYSIUM_PROCESS_INSTANCE_ID"] = instance_id
        env = profile_sandbox.build_isolated_os_env(merged_extra)

        t0 = time.monotonic()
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

        proc = subprocess.Popen(cmd, **popen_kwargs)
        pid = proc.pid
        try:
            out_s, err_s = proc.communicate(timeout=bounded_timeout)
        except subprocess.TimeoutExpired:
            self._terminate_process_tree(proc)
            dur = (time.monotonic() - t0) * 1000.0
            return ProcessRunOutcome(
                status="TIMEOUT",
                exit_code=124,
                pid=pid,
                process_instance_id=instance_id,
                duration_ms=round(dur, 2),
                stdout_tail="",
                stderr_tail=f"Process timed out after {bounded_timeout:.2f}s and was terminated.",
                parsed_report=None,
                error_code="process_timeout",
                error_message=f"Godot process (pid={pid}) timed out after {bounded_timeout:.2f}s.",
            )

        dur = (time.monotonic() - t0) * 1000.0
        rc = int(proc.returncode or 0)
        out_tail = out_s[-8192:] if out_s else ""
        err_tail = err_s[-8192:] if err_s else ""

        parsed_doc: dict[str, Any] | None = None
        if expected_json_out is not None:
            if not expected_json_out.is_file():
                return ProcessRunOutcome(
                    status="ERROR",
                    exit_code=rc if rc != 0 else 2,
                    pid=pid,
                    process_instance_id=instance_id,
                    duration_ms=round(dur, 2),
                    stdout_tail=out_tail,
                    stderr_tail=err_tail,
                    parsed_report=None,
                    error_code="missing_runner_output",
                    error_message=(
                        "Godot runner exited without producing structured report JSON "
                        "(crashed or interrupted run cannot be marked green)."
                    ),
                )
            parsed_doc = parse_safe_json_bytes(
                expected_json_out.read_bytes(),
                max_bytes=self.limits.max_json_bytes,
                max_depth=self.limits.max_json_depth,
            )

        if strict_renderer_check and rendering_method and parsed_doc is not None:
            actual_rm = str(parsed_doc.get("rendering_method", ""))
            if actual_rm != rendering_method:
                return ProcessRunOutcome(
                    status="ERROR",
                    exit_code=3,
                    pid=pid,
                    process_instance_id=instance_id,
                    duration_ms=round(dur, 2),
                    stdout_tail=out_tail,
                    stderr_tail=err_tail,
                    parsed_report=parsed_doc,
                    error_code="renderer_mismatch",
                    error_message=(
                        f"Requested renderer '{rendering_method}', but active renderer was '{actual_rm}'."
                    ),
                )

        if rc != 0:
            status = (
                "FAIL"
                if (parsed_doc and not parsed_doc.get("aborted", False))
                else "ERROR"
            )
            return ProcessRunOutcome(
                status=status,
                exit_code=rc,
                pid=pid,
                process_instance_id=instance_id,
                duration_ms=round(dur, 2),
                stdout_tail=out_tail,
                stderr_tail=err_tail,
                parsed_report=parsed_doc,
                error_code="nonzero_exit",
                error_message=f"Godot exited with code {rc}.",
            )

        if parsed_doc is not None and not bool(parsed_doc.get("suite_passed", False)):
            return ProcessRunOutcome(
                status="FAIL",
                exit_code=1,
                pid=pid,
                process_instance_id=instance_id,
                duration_ms=round(dur, 2),
                stdout_tail=out_tail,
                stderr_tail=err_tail,
                parsed_report=parsed_doc,
                error_code="suite_failed",
                error_message="Suite reported failing, skipped-only, or incomplete results.",
            )

        return ProcessRunOutcome(
            status="PASS",
            exit_code=0,
            pid=pid,
            process_instance_id=instance_id,
            duration_ms=round(dur, 2),
            stdout_tail=out_tail,
            stderr_tail=err_tail,
            parsed_report=parsed_doc,
        )

    def run_two_process_persistence_test(
        self,
        *,
        allow_project_execution: bool,
        godot_bin: str,
        project_dir: Path,
        script_res_path: str,
        profile_sandbox: IsolatedTestProfileDir,
        phase1_args: list[str],
        phase2_args: list[str],
        phase1_json_out: Path,
        phase2_json_out: Path,
        headless: bool = True,
        timeout_sec: float = 30.0,
    ) -> dict[str, Any]:
        """Run Phase 1 (play + save + quit OS process) then Phase 2 (fresh OS process + load + assert)."""
        p1 = self.execute_godot_script(
            allow_project_execution=allow_project_execution,
            godot_bin=godot_bin,
            project_dir=project_dir,
            script_res_path=script_res_path,
            profile_sandbox=profile_sandbox,
            headless=headless,
            user_args=phase1_args,
            timeout_sec=timeout_sec,
            expected_json_out=phase1_json_out,
        )
        if p1.status != "PASS":
            return {
                "passed": False,
                "failed_phase": "phase_1_save_and_exit",
                "phase_1": p1.__dict__,
                "phase_2": None,
            }

        p2 = self.execute_godot_script(
            allow_project_execution=allow_project_execution,
            godot_bin=godot_bin,
            project_dir=project_dir,
            script_res_path=script_res_path,
            profile_sandbox=profile_sandbox,
            headless=headless,
            user_args=phase2_args,
            timeout_sec=timeout_sec,
            expected_json_out=phase2_json_out,
        )
        distinct_instances = p1.process_instance_id != p2.process_instance_id
        passed = p2.status == "PASS" and distinct_instances
        return {
            "passed": passed,
            "distinct_os_process_runs": distinct_instances,
            "phase_1_pid": p1.pid,
            "phase_2_pid": p2.pid,
            "phase_1_instance_id": p1.process_instance_id,
            "phase_2_instance_id": p2.process_instance_id,
            "phase_1": p1.__dict__,
            "phase_2": p2.__dict__,
        }

    @staticmethod
    def _resolve_godot_binary(godot_bin: str) -> str:
        if not godot_bin or "\x00" in godot_bin:
            raise GameplayTestingError(
                "missing_godot_binary", "Godot binary not specified."
            )
        found = shutil.which(godot_bin)
        if found:
            return found
        cand = Path(godot_bin)
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand.resolve())
        raise GameplayTestingError(
            "godot_binary_not_found", f"Godot executable '{godot_bin}' not found."
        )

    @staticmethod
    def _verify_project_dir(project_dir: Path) -> None:
        if project_dir.is_symlink():
            raise GameplaySecurityError(
                "symlink_prohibited",
                "Godot project directory must not be a symbolic link.",
            )
        proj_file = project_dir / "project.godot"
        if not proj_file.is_file() or proj_file.is_symlink():
            raise GameplayTestingError(
                "invalid_godot_project",
                f"Directory '{project_dir}' does not contain a valid 'project.godot'.",
            )

    @staticmethod
    def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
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
