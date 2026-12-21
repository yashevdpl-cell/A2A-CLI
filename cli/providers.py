"""Extensible CLI & model provider adapters for A2A (Developer + Reviewer).

Supports Agy, Codex, Gemini CLI, and Claude Code using Python 3.11 stdlib only.
Never stores authentication tokens or credentials.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any

def _machine_registry_path_dirs() -> list[Path]:
    """Read Windows User and System PATH entries from the registry cleanly."""
    if os.name != "nt":
        return []
    dirs: list[Path] = []
    try:
        import winreg  # type: ignore

        roots = (
            (winreg.HKEY_CURRENT_USER, r"Environment"),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            ),
        )
        for root, subkey in roots:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "Path")
                    if isinstance(val, str):
                        for raw in val.split(os.pathsep):
                            cleaned = os.path.expandvars(raw.strip().strip('"'))
                            if cleaned:
                                dirs.append(Path(cleaned))
            except OSError:
                continue
    except Exception:
        return []
    return dirs


_POSIX_SHELL_PATH_CACHE: tuple[float, list[Path]] | None = None


def _posix_login_shell_path_dirs() -> list[Path]:
    """Resolve user login-shell PATH directories on macOS/Linux (cached 60s)."""
    global _POSIX_SHELL_PATH_CACHE
    if os.name == "nt":
        return []
    now = time.time()
    if _POSIX_SHELL_PATH_CACHE is not None and (now - _POSIX_SHELL_PATH_CACHE[0]) < 60.0:
        return list(_POSIX_SHELL_PATH_CACHE[1])

    shells: list[str] = []
    env_shell = (os.environ.get("SHELL") or "").strip()
    if env_shell and Path(env_shell).exists():
        shells.append(env_shell)
    for fallback in ("/bin/bash", "/bin/zsh", "/usr/bin/bash", "/usr/bin/zsh"):
        if fallback not in shells and Path(fallback).exists():
            shells.append(fallback)
    if not shells:
        shells.append("bash")

    dirs: list[Path] = []
    for sh in shells[:2]:
        for flag in ("-lic", "-lc"):
            try:
                proc = subprocess.run(
                    [sh, flag, 'printf "__A2A_PATH__%s__A2A_END__" "$PATH"'],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=3,
                    check=False,
                )
                out = proc.stdout or ""
                start = out.find("__A2A_PATH__")
                end = out.find("__A2A_END__", start + 12) if start != -1 else -1
                if start != -1 and end != -1:
                    raw_path = out[start + 12 : end]
                    for entry in raw_path.split(":"):
                        cleaned = entry.strip()
                        if cleaned:
                            dirs.append(Path(cleaned))
                    break
            except (OSError, subprocess.TimeoutExpired):
                continue
    _POSIX_SHELL_PATH_CACHE = (now, dirs)
    return list(dirs)


def _common_cli_bin_dirs() -> list[Path]:
    """Return common user/global CLI bin directories often missing from GUI IDE PATHs."""
    home = Path.home()
    dirs: list[Path] = []
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming_app = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        dirs.extend(
            [
                home / ".local" / "bin",
                roaming_app / "npm",
                local_app / "npm",
                prog_files / "nodejs",
                local_app / "Programs" / "nodejs",
                home / "scoop" / "shims",
                home / ".volta" / "bin",
                local_app / "pnpm",
                local_app / "Yarn" / "bin",
                local_app / "Microsoft" / "WinGet" / "Links",
                local_app / "Microsoft" / "WindowsApps",
                local_app / "agy" / "bin",
                local_app / "Programs" / "OpenAI" / "Codex" / "bin",
                local_app / "Programs" / "Microsoft VS Code" / "bin",
                local_app / "Programs" / "Microsoft VS Code" / "bin" / "copilot-shim",
                prog_files / "Microsoft VS Code" / "bin",
                prog_files / "Microsoft VS Code" / "bin" / "copilot-shim",
                roaming_app / "Code" / "User" / "globalStorage" / "github.copilot-chat" / "copilotCli",
                home / ".copilot" / "bin",
                home / ".claude" / "local",
                home / ".minimax-code",
                home / ".bun" / "bin",
            ]
        )
        for env_var in ("NVM_SYMLINK", "NVM_HOME", "PNPM_HOME", "VOLTA_HOME", "BUN_INSTALL"):
            raw = (os.environ.get(env_var) or "").strip()
            if raw:
                p = Path(raw)
                dirs.append(p / "bin" if env_var in ("VOLTA_HOME", "BUN_INSTALL") else p)
        dirs.extend(_machine_registry_path_dirs())
    else:
        dirs.extend(_posix_login_shell_path_dirs())
        dirs.extend(
            [
                home / ".local" / "bin",
                home / ".claude" / "local",
                home / ".copilot" / "bin",
                home / ".npm-global" / "bin",
                home / ".volta" / "bin",
                home / ".bun" / "bin",
                home / ".local" / "share" / "pnpm",
                home / ".cargo" / "bin",
                home / "bin",
                Path("/opt/homebrew/bin"),
                Path("/opt/homebrew/sbin"),
                Path("/usr/local/bin"),
                Path("/Applications/Antigravity.app/Contents/Resources/app/bin"),
            ]
        )
        for glob_parent, pattern in (
            (home / ".nvm" / "versions" / "node", "*/bin"),
            (home / ".fnm" / "node-versions", "*/installation/bin"),
        ):
            try:
                if glob_parent.is_dir():
                    dirs.extend(sorted(glob_parent.glob(pattern), reverse=True))
            except OSError:
                pass

    unique: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        try:
            key = str(d).lower() if os.name == "nt" else str(d)
            if key in seen:
                continue
            seen.add(key)
            if d.is_dir():
                unique.append(d)
        except OSError:
            continue
    return unique


def _probe_env() -> dict[str, str]:
    """Return environment dict with common CLI & runtime bin directories prepended to PATH."""
    env = os.environ.copy()
    extra = [str(d) for d in _common_cli_bin_dirs()]
    if not extra:
        return env
    path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
    current = env.get(path_key, "")
    merged: list[str] = []
    seen: set[str] = set()
    for entry in [*extra, *current.split(os.pathsep)]:
        cleaned = entry.strip()
        if not cleaned:
            continue
        key = cleaned.lower() if os.name == "nt" else cleaned
        if key in seen:
            continue
        seen.add(key)
        merged.append(cleaned)
    env[path_key] = os.pathsep.join(merged)
    return env


def _codex_extension_bins() -> tuple[Path, ...]:
    """Return any Codex CLI binary bundled inside OpenAI's VS Code extension."""
    ext_root = Path.home() / ".vscode" / "extensions"
    if not ext_root.is_dir():
        return ()
    exe_name = "codex.exe" if os.name == "nt" else "codex"
    found: list[Path] = []
    try:
        for ext_dir in sorted(ext_root.glob("openai.chatgpt-*"), reverse=True):
            bin_dir = ext_dir / "bin"
            if not bin_dir.is_dir():
                continue
            for match in bin_dir.rglob(exe_name):
                if match.is_file():
                    found.append(match)
    except OSError:
        pass
    return tuple(found)


DEFAULT_AGY_PATH = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
DEFAULT_CODEX_PATH = (
    Path.home() / "AppData" / "Local" / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
)

STRICT_DEVELOPER_INSTRUCTIONS = (
    "A2A Developer Mode (STRICT): For any coding or fix task: "
    "(1) Create '.workflow/requirement.md' first if missing; whenever the user requests new or modified "
    "features on an existing project, automatically update/append them to '.workflow/requirement.md' before coding. "
    "(2) Write or edit application source files plus required project config/docs/lockfiles (e.g., package.json, README.md, tsconfig.json); "
    "NEVER create test files or edit '.workflow/generated_tests/'. "
    "(3) You may run necessary non-destructive setup/dependency commands (e.g., npm install, pip install, lockfile generation) "
    "when needed or requested by the Reviewer, but ALWAYS ask the user for permission before running dangerous/destructive commands "
    "(deletes outside project, global installs, git push/force, system changes). "
    "NEVER run pytest/unittest/npm test/linters or manual smoke checks to self-verify; leave ALL testing and verification to the independent Reviewer."
)

AUTH_ERROR_MARKERS = (
    "not logged in",
    "login required",
    "unauthorized",
    "unauthenticated",
    "authentication",
    "expired",
    "invalid token",
    "api key",
    "sign in",
    "re-authenticate",
)


def _looks_like_auth_error(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in AUTH_ERROR_MARKERS)


def _run_probe(
    cmd: list[str], timeout: int = 15
) -> tuple[int, str, str, str | None]:
    """Run a quick read-only CLI probe without touching user stdin."""
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_probe_env(),
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", None
    except subprocess.TimeoutExpired:
        return 124, "", "", f"Command timed out after {timeout}s."
    except OSError as exc:
        return 127, "", "", str(exc)


class CLIAdapter(ABC):
    """Base adapter interface for an AI coding/review CLI."""

    id: str = ""
    display_name: str = ""
    binary_names: tuple[str, ...] = ()
    fallback_paths: tuple[Path, ...] = ()
    discovery_supported: bool = False
    supports_reasoning_effort: bool = False
    default_efforts: tuple[str, ...] = ()
    supports_native_stop_hook: bool = False
    hook_protocol: str = "runner"
    hook_timeout_limit_sec: int | None = None
    supports_session_resume: bool = False
    supports_interactive_prompt: bool = True

    def resolve_executable(self, configured_path: str = "") -> str | None:
        """Locate the CLI executable from explicit path, PATH, or known fallbacks."""
        if configured_path:
            candidate = Path(configured_path).expanduser()
            if candidate.exists() and candidate.is_file():
                return str(candidate)
            found = shutil.which(configured_path)
            if found:
                return found

        for name in self.binary_names:
            found = shutil.which(name)
            if found:
                return found

        extra_dirs = _common_cli_bin_dirs()
        if extra_dirs:
            aug_path = os.pathsep.join(
                [*(str(d) for d in extra_dirs), os.environ.get("PATH", "")]
            )
            for name in self.binary_names:
                found = shutil.which(name, path=aug_path)
                if found:
                    return found

        for fallback in self.fallback_paths:
            if fallback.exists() and fallback.is_file():
                return str(fallback)
        return None

    @abstractmethod
    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        """Return (authenticated, auth_detail, models, discovery_error)."""

    def probe(self, configured_path: str = "") -> dict[str, Any]:
        """Inspect installation, executable path, auth status, and accessible models."""
        exe = self.resolve_executable(configured_path)
        if not exe:
            return {
                "id": self.id,
                "display_name": self.display_name,
                "installed": False,
                "executable": None,
                "authenticated": False,
                "auth_detail": f"'{self.binary_names[0]}' executable not found on PATH.",
                "discovery_supported": self.discovery_supported,
                "discovery_error": "CLI not installed.",
                "models": [],
                "supports_manual_model": True,
                "supports_reasoning_effort": self.supports_reasoning_effort,
                "supported_efforts": list(self.default_efforts),
                "supports_native_stop_hook": self.supports_native_stop_hook,
                "hook_protocol": self.hook_protocol,
                "hook_timeout_limit_sec": self.hook_timeout_limit_sec,
                "supports_session_resume": self.supports_session_resume,
                "supports_interactive_prompt": self.supports_interactive_prompt,
            }

        authed, auth_detail, models, disc_err = self.check_auth_and_models(exe)
        return {
            "id": self.id,
            "display_name": self.display_name,
            "installed": True,
            "executable": exe,
            "authenticated": authed,
            "auth_detail": auth_detail,
            "discovery_supported": self.discovery_supported,
            "discovery_error": disc_err,
            "models": models,
            "supports_manual_model": True,
            "supports_reasoning_effort": self.supports_reasoning_effort,
            "supported_efforts": list(self.default_efforts),
            "supports_native_stop_hook": self.supports_native_stop_hook,
            "hook_protocol": self.hook_protocol,
            "hook_timeout_limit_sec": self.hook_timeout_limit_sec,
            "supports_session_resume": self.supports_session_resume,
            "supports_interactive_prompt": self.supports_interactive_prompt,
        }

    @abstractmethod
    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        """Build subprocess argv for Developer (code generation/fixing) step."""

    @abstractmethod
    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        """Build subprocess argv for Reviewer (audit + test generation/execution) step."""

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        """Build subprocess argv to launch the interactive CLI TUI."""
        return [executable]


class AgyAdapter(CLIAdapter):
    """Adapter for Antigravity CLI (`agy`)."""

    id = "agy"
    display_name = "Agy"
    binary_names = ("agy",)
    fallback_paths = (DEFAULT_AGY_PATH,)
    discovery_supported = True
    supports_reasoning_effort = True
    default_efforts = ("none", "low", "medium", "high", "xhigh", "max")
    supports_native_stop_hook = True
    hook_protocol = "agy"
    supports_session_resume = True

    @staticmethod
    def parse_models_output(stdout: str) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        for raw_line in (stdout or "").splitlines():
            line = raw_line.strip()
            if not line or line.lower().startswith("fetching "):
                continue
            if "\t" in line:
                slug, label = line.split("\t", 1)
                slug = slug.strip()
                label = label.strip() or slug
            else:
                parts = line.split(None, 1)
                slug = parts[0].strip()
                label = parts[1].strip() if len(parts) > 1 else slug
            if not slug or slug.startswith("-"):
                continue
            models.append(
                {
                    "id": slug,
                    "label": label,
                    "reasoning_efforts": list(AgyAdapter.default_efforts),
                    "default_effort": "",
                }
            )
        return models

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, out, err, run_err = _run_probe([executable, "models"], timeout=15)
        if run_err:
            return None, f"Model probe failed: {run_err}", [], run_err
        combined = f"{out}\n{err}".strip()
        if rc != 0:
            if _looks_like_auth_error(combined):
                return False, "Authentication missing or expired (run 'agy' to sign in).", [], combined[-300:]
            return None, f"agy models exited with code {rc}.", [], (err or out).strip()[-300:] or f"Exit code {rc}"

        models = self.parse_models_output(out)
        if not models:
            if _looks_like_auth_error(combined):
                return False, "Authentication missing or expired.", [], combined[-300:]
            return None, "No models returned by 'agy models'.", [], "Empty model catalog returned."
        return True, f"Authenticated ({len(models)} accessible model(s))", models, None

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        cmd = [executable]
        if role == "reviewer":
            cmd.extend(["--mode", "auto"])
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        if resume_last:
            cmd.append("--continue")
        if initial_prompt:
            cmd.extend(["-i", initial_prompt])
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, "-p", prompt, "--mode", "auto", "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the validated JSON audit report strictly to '{audit_json_rel}'."
            )
        cmd = [executable, "-p", full_prompt, "--mode", "auto", "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        return cmd


class CodexAdapter(CLIAdapter):
    """Adapter for OpenAI Codex CLI (`codex`)."""

    id = "codex"
    display_name = "Codex"
    binary_names = ("codex",)
    fallback_paths = (
        DEFAULT_CODEX_PATH,
        Path.home() / "AppData" / "Roaming" / "npm" / "codex.cmd",
        *_codex_extension_bins(),
    )
    discovery_supported = True
    supports_reasoning_effort = True
    default_efforts = ("low", "medium", "high", "xhigh", "max")
    supports_native_stop_hook = True
    hook_protocol = "codex"
    supports_session_resume = True

    @staticmethod
    def parse_models_json(stdout: str) -> list[dict[str, Any]]:
        raw = (stdout or "").strip()
        idx = raw.find("{")
        if idx == -1:
            return []
        payload = json.loads(raw[idx:])
        entries = payload.get("models")
        if not isinstance(entries, list):
            return []

        visible = [
            m
            for m in entries
            if isinstance(m, dict) and m.get("visibility", "list") != "hide"
        ]
        chosen = visible if visible else [m for m in entries if isinstance(m, dict)]

        models: list[dict[str, Any]] = []
        for item in chosen:
            slug = str(item.get("slug", "")).strip()
            if not slug:
                continue
            label = str(item.get("display_name") or slug).strip()
            levels = item.get("supported_reasoning_levels") or []
            efforts = [
                str(r.get("effort")).strip()
                for r in levels
                if isinstance(r, dict) and r.get("effort")
            ]
            default_effort = str(item.get("default_reasoning_level") or "").strip()
            models.append(
                {
                    "id": slug,
                    "label": label,
                    "reasoning_efforts": efforts or list(CodexAdapter.default_efforts),
                    "default_effort": default_effort,
                }
            )
        return models

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        auth_rc, auth_out, auth_err, auth_run_err = _run_probe(
            [executable, "login", "status"], timeout=10
        )
        if auth_run_err:
            return None, f"Auth check failed: {auth_run_err}", [], auth_run_err
        auth_msg = (auth_out or auth_err).strip().splitlines()[0] if (auth_out or auth_err).strip() else ""
        if auth_rc != 0:
            detail = auth_msg or "Not logged in (run 'codex login')."
            return False, detail, [], "Authentication required before listing accessible models."

        rc, out, err, run_err = _run_probe([executable, "debug", "models"], timeout=15)
        if run_err:
            return True, auth_msg or "Authenticated", [], run_err
        if rc != 0:
            err_msg = (err or out).strip()[-300:] or f"codex debug models exited with code {rc}"
            if _looks_like_auth_error(err_msg):
                return False, err_msg, [], err_msg
            return True, auth_msg or "Authenticated", [], err_msg

        try:
            models = self.parse_models_json(out)
        except (json.JSONDecodeError, ValueError) as exc:
            return True, auth_msg or "Authenticated", [], f"Invalid JSON from 'codex debug models': {exc}"

        if not models:
            return True, auth_msg or "Authenticated", [], "No accessible models found in 'codex debug models'."
        return True, auth_msg or f"Authenticated ({len(models)} model(s))", models, None

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        approval = "never" if role == "reviewer" else "on-request"
        # On Windows, Codex's restricted-token workspace-write sandbox frequently
        # fails to spawn PowerShell with "Access is denied" in Downloads/non-git dirs.
        sandbox_mode = "danger-full-access" if os.name == "nt" else "workspace-write"
        if resume_last:
            cmd = [
                executable,
                "resume",
                "--last",
                "-s",
                sandbox_mode,
                "-a",
                approval,
                "--dangerously-bypass-hook-trust",
            ]
            if model:
                cmd.extend(["-m", model])
            if reasoning_effort:
                cmd.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
            if initial_prompt:
                cmd.append(initial_prompt)
            return cmd

        if role == "reviewer":
            cmd = [
                executable,
                "-s",
                sandbox_mode,
                "-a",
                "never",
                "--dangerously-bypass-hook-trust",
            ]
        else:
            cmd = [
                executable,
                "-s",
                sandbox_mode,
                "-a",
                approval,
                "--dangerously-bypass-hook-trust",
                "-c",
                f"developer_instructions={json.dumps(STRICT_DEVELOPER_INSTRUCTIONS)}",
            ]
        if model:
            cmd.extend(["-m", model])
        if reasoning_effort:
            cmd.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
        if initial_prompt:
            cmd.append(initial_prompt)
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        sandbox_mode = "danger-full-access" if os.name == "nt" else "workspace-write"
        cmd = [
            executable,
            "exec",
            "--sandbox",
            sandbox_mode,
            "-c",
            'approval_policy="never"',
            "--skip-git-repo-check",
        ]
        if model:
            cmd.extend(["-m", model])
        if reasoning_effort:
            cmd.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
        cmd.append(prompt)
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        sandbox_mode = "danger-full-access" if os.name == "nt" else "workspace-write"
        cmd = [
            executable,
            "exec",
            "--sandbox",
            sandbox_mode,
            "-c",
            'approval_policy="never"',
            "--skip-git-repo-check",
        ]
        if schema_rel:
            cmd.extend(["--output-schema", schema_rel])
        if audit_json_rel:
            cmd.extend(["-o", audit_json_rel])
        if model:
            cmd.extend(["-m", model])
        if reasoning_effort:
            cmd.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
        cmd.append(prompt)
        return cmd


class GeminiCLIAdapter(CLIAdapter):
    """Adapter for Google Gemini CLI (`gemini`)."""

    id = "gemini"
    display_name = "Gemini CLI"
    binary_names = ("gemini.cmd", "gemini")
    fallback_paths = (Path.home() / "AppData" / "Roaming" / "npm" / "gemini.cmd",)
    discovery_supported = True
    supports_reasoning_effort = False
    default_efforts = ()
    supports_native_stop_hook = True
    hook_protocol = "gemini"
    supports_session_resume = True

    @staticmethod
    def parse_models_output(stdout: str) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        for raw_line in (stdout or "").splitlines():
            if not raw_line or raw_line[0].isspace():
                continue
            line = raw_line.strip()
            if line.lower().startswith("available "):
                continue
            if " (" in line and line.endswith(")"):
                slug, rest = line.split(" (", 1)
                slug = slug.strip()
                label = rest[:-1].strip() or slug
            else:
                slug = line.split()[0].strip()
                label = slug
            if not slug or slug.lower() == "auto":
                continue
            models.append(
                {
                    "id": slug,
                    "label": label,
                    "reasoning_efforts": [],
                    "default_effort": "",
                }
            )
        return models

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, out, err, run_err = _run_probe([executable, "--list-models"], timeout=15)
        if not run_err and rc == 0:
            models = self.parse_models_output(out)
            if models:
                return True, f"Authenticated ({len(models)} accessible model(s))", models, None

        combined = f"{out}\n{err}".strip()
        if not run_err and rc != 0 and _looks_like_auth_error(combined):
            return False, "Authentication missing or expired (run 'gemini' to sign in).", [], combined[-300:]

        has_env = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
        creds_file = Path.home() / ".gemini" / "oauth_creds.json"
        if has_env or creds_file.exists():
            return (
                True,
                "Credentials detected (env or ~/.gemini/oauth_creds.json)",
                [],
                "Use Default/Auto or manual model entry.",
            )
        return (
            None,
            "Installed (auth status unverified)",
            [],
            run_err or "Use Default/Auto or manual model entry.",
        )

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        cmd = [executable, "--skip-trust"]
        if role == "reviewer":
            cmd.extend(["--approval-mode", "yolo"])
        else:
            cmd.extend(["--approval-mode", "auto_edit"])
        if model:
            cmd.extend(["-m", model])
        if resume_last:
            cmd.extend(["--resume", "latest"])
        if initial_prompt:
            cmd.extend(["-i", initial_prompt])
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, "-p", prompt, "--approval-mode", "auto_edit", "--skip-trust", "-o", "json"]
        if model:
            cmd.extend(["-m", model])
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the validated JSON audit report strictly to '{audit_json_rel}'."
            )
        cmd = [executable, "-p", full_prompt, "--approval-mode", "yolo", "--skip-trust", "-o", "json"]
        if model:
            cmd.extend(["-m", model])
        return cmd


class ClaudeCodeAdapter(CLIAdapter):
    """Adapter for Anthropic Claude Code CLI (`claude`)."""

    id = "claude"
    display_name = "Claude Code"
    binary_names = ("claude",)
    fallback_paths = (
        Path.home() / ".local" / "bin" / "claude.exe",
        Path.home() / ".local" / "bin" / "claude",
        Path.home() / ".claude" / "local" / "claude",
        Path.home() / "AppData" / "Roaming" / "npm" / "claude.cmd",
    )
    discovery_supported = True
    supports_reasoning_effort = True
    default_efforts = ("low", "medium", "high", "max")
    supports_native_stop_hook = True
    hook_protocol = "claude"
    supports_session_resume = True

    @staticmethod
    def _parse_auth_status_summary(out: str, err: str) -> tuple[bool | None, str]:
        raw = (out or err or "").strip()
        if raw.startswith("{"):
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    if data.get("loggedIn") is False:
                        return False, "Not logged in (run 'claude auth login')."
                    sub = str(
                        data.get("subscriptionType")
                        or data.get("billing")
                        or data.get("authMethod")
                        or ""
                    ).strip()
                    email = str(data.get("email") or "").strip()
                    parts = [p for p in (sub, email) if p]
                    return True, f"Authenticated ({', '.join(parts)})" if parts else "Authenticated"
            except (json.JSONDecodeError, ValueError):
                pass
        first_line = raw.splitlines()[0] if raw else "Authenticated"
        return True, first_line

    @classmethod
    def _available_models(cls) -> list[dict[str, Any]]:
        efforts = list(cls.default_efforts)
        presets = [
            ("best", "Best (Account highest tier)"),
            ("opus", "Claude Opus (Latest)"),
            ("sonnet", "Claude Sonnet (Latest)"),
            ("haiku", "Claude Haiku (Fast)"),
            ("opusplan", "Opus Plan (Opus plan + Sonnet exec)"),
            ("sonnet[1m]", "Claude Sonnet [1M context]"),
        ]
        seen: set[str] = set()
        models: list[dict[str, Any]] = []
        settings_path = Path.home() / ".claude" / "settings.json"
        if settings_path.is_file():
            try:
                cfg = json.loads(settings_path.read_text(encoding="utf-8-sig"))
                if isinstance(cfg, dict):
                    cur_model = str(cfg.get("model") or "").strip()
                    if cur_model and cur_model.lower() not in {p[0] for p in presets}:
                        seen.add(cur_model.lower())
                        models.append(
                            {
                                "id": cur_model,
                                "label": f"{cur_model} (Configured)",
                                "reasoning_efforts": list(efforts),
                                "default_effort": "",
                            }
                        )
            except (OSError, json.JSONDecodeError):
                pass
        for slug, label in presets:
            if slug.lower() in seen:
                continue
            seen.add(slug.lower())
            models.append(
                {
                    "id": slug,
                    "label": label,
                    "reasoning_efforts": list(efforts),
                    "default_effort": "",
                }
            )
        return models

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, out, err, run_err = _run_probe([executable, "auth", "status"], timeout=10)
        models = self._available_models()
        if not run_err and rc == 0:
            authed, msg = self._parse_auth_status_summary(out, err)
            if authed is False:
                return False, msg, [], "Authentication required."
            return True, msg, models, None
        if not run_err and rc != 0 and _looks_like_auth_error(f"{out}\n{err}"):
            return False, (err or out).strip().splitlines()[0], [], "Authentication required."

        has_env = bool(os.environ.get("ANTHROPIC_API_KEY"))
        creds_file = Path.home() / ".claude" / ".credentials.json"
        if has_env or creds_file.exists():
            return (
                True,
                "Credentials detected (env or ~/.claude/.credentials.json)",
                models,
                None,
            )
        return (
            None,
            "Installed (auth status unverified)",
            models,
            None,
        )

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        cmd = [executable]
        if role == "reviewer":
            cmd.append("--dangerously-skip-permissions")
        else:
            cmd.extend(["--append-system-prompt", STRICT_DEVELOPER_INSTRUCTIONS])
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        if resume_last:
            cmd.append("--continue")
        if initial_prompt:
            cmd.append(initial_prompt)
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, "-p", prompt, "--dangerously-skip-permissions", "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the validated JSON audit report strictly to '{audit_json_rel}'."
            )
        cmd = [executable, "-p", full_prompt, "--dangerously-skip-permissions", "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        return cmd


class CopilotAdapter(CLIAdapter):
    """Adapter for GitHub Copilot CLI (`copilot`)."""

    id = "copilot"
    display_name = "Copilot CLI"
    binary_names = ("copilot",)
    fallback_paths = (
        Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "bin" / "copilot-shim" / "copilot.exe",
        Path.home() / "AppData" / "Roaming" / "npm" / "copilot.cmd",
    )
    discovery_supported = False
    supports_reasoning_effort = True
    default_efforts = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
    supports_native_stop_hook = True
    hook_protocol = "copilot"
    supports_session_resume = True

    @classmethod
    def _discover_models(cls, executable: str) -> list[dict[str, Any]]:
        efforts = list(cls.default_efforts)
        seen: set[str] = set()
        models: list[dict[str, Any]] = []
        cfg_file = Path.home() / ".copilot" / "config.json"
        if cfg_file.is_file():
            try:
                cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
                if isinstance(cfg, dict):
                    cur_model = str(cfg.get("model") or "").strip()
                    if cur_model:
                        seen.add(cur_model.lower())
                        models.append(
                            {
                                "id": cur_model,
                                "label": f"{cur_model} (Configured)",
                                "reasoning_efforts": list(efforts),
                                "default_effort": "",
                            }
                        )
            except (OSError, json.JSONDecodeError):
                pass
        rc, out, _, run_err = _run_probe([executable, "--help"], timeout=10)
        if not run_err and rc == 0 and out:
            match = re.search(r"--model\b.*?\(choices:\s*([^)]+)\)", out, flags=re.IGNORECASE | re.DOTALL)
            if match:
                for raw_choice in re.findall(r'"([^"]+)"', match.group(1)):
                    slug = raw_choice.strip()
                    if slug and slug.lower() not in seen:
                        seen.add(slug.lower())
                        models.append(
                            {
                                "id": slug,
                                "label": slug,
                                "reasoning_efforts": list(efforts),
                                "default_effort": "",
                            }
                        )
        return models

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, out, err, run_err = _run_probe([executable, "version"], timeout=10)
        if run_err or rc != 0:
            return None, f"CLI check failed: {run_err or err.strip()}", [], "Model discovery unsupported."

        has_env = bool(
            os.environ.get("COPILOT_GITHUB_TOKEN")
            or os.environ.get("GH_TOKEN")
            or os.environ.get("GITHUB_TOKEN")
        )
        copilot_dir = Path.home() / ".copilot"
        ver_line = (out or "").strip().splitlines()[0] if (out or "").strip() else "Installed"
        models = self._discover_models(executable)
        note = None if models else "Copilot CLI does not expose a local model list command; use Default/Auto or manual entry."
        if has_env or (copilot_dir / "config.json").exists() or copilot_dir.exists():
            return (
                True,
                f"{ver_line} (authenticated/configured)",
                models,
                note,
            )
        return (
            None,
            f"{ver_line} (auth unverified; run 'copilot login' if needed)",
            models,
            note,
        )

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        cmd = [executable]
        if role == "reviewer":
            cmd.append("--allow-all-tools")
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort and model and model.lower() not in ("auto", "default"):
            cmd.extend(["--reasoning-effort", reasoning_effort])
        if resume_last:
            cmd.append("--continue")
        if initial_prompt:
            cmd.extend(["-i", initial_prompt])
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, "-p", prompt, "--allow-all-tools"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort and model and model.lower() not in ("auto", "default"):
            cmd.extend(["--reasoning-effort", reasoning_effort])
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the validated JSON audit report strictly to '{audit_json_rel}'."
            )
        cmd = [executable, "-p", full_prompt, "--allow-all-tools"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort and model and model.lower() not in ("auto", "default"):
            cmd.extend(["--reasoning-effort", reasoning_effort])
        return cmd


class MiniMaxAdapter(CLIAdapter):
    """Adapter for MiniMax Code CLI (`mcode`)."""

    id = "minimax"
    display_name = "MiniMax"
    binary_names = ("mcode.cmd", "mcode", "minimax", "minimax-cli", "mm")
    fallback_paths = (Path.home() / ".minimax-code" / "mcode.cmd",)
    discovery_supported = True
    supports_reasoning_effort = True
    default_efforts = ("low", "medium", "high", "xhigh", "max")
    supports_native_stop_hook = True
    hook_protocol = "minimax"
    hook_timeout_limit_sec = 10
    supports_session_resume = True

    @staticmethod
    def parse_config_yaml_models(config_text: str) -> list[dict[str, Any]]:
        """Extract configured MiniMax models and effort levels without reading secrets."""
        models: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        section = ""
        curr_model = ""
        in_efforts = False
        in_order = False
        for raw in (config_text or "").splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if stripped.endswith(":"):
                key = stripped[:-1].strip()
                if indent <= 4:
                    if key in ("models", "model_order", "whitelist"):
                        section = key
                        in_order = key in ("model_order", "whitelist")
                        in_efforts = False
                        curr_model = ""
                        continue
                    elif key not in ("provider", "minimax"):
                        section = ""
                        in_order = False
                        curr_model = ""
                if section == "models" and indent == 6 and " " not in key:
                    curr_model = key
                    full_id = key if "/" in key else f"minimax/{key}"
                    models.setdefault(
                        key,
                        {
                            "id": full_id,
                            "label": key,
                            "reasoning_efforts": [],
                            "default_effort": "",
                        },
                    )
                    in_efforts = False
                    continue
            if section in ("model_order", "whitelist") and in_order and stripped.startswith("- "):
                item = stripped[2:].strip().strip('"').strip("'")
                if item:
                    order.append(item)
                continue
            if section == "models" and curr_model:
                if stripped.startswith("name:"):
                    lbl = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                    if lbl:
                        models[curr_model]["label"] = lbl
                elif stripped == "effortOptions:":
                    in_efforts = True
                elif in_efforts and stripped.startswith("- "):
                    eff = stripped[2:].strip().strip('"').strip("'")
                    if eff and eff != "default" and eff not in models[curr_model]["reasoning_efforts"]:
                        models[curr_model]["reasoning_efforts"].append(eff)
                elif not stripped.startswith("- ") and indent <= 8:
                    in_efforts = False
                if stripped.startswith("defaultEffort:"):
                    de = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                    if de and de != "default":
                        models[curr_model]["default_effort"] = de

        ordered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for key in [*order, *models.keys()]:
            if key in models and key not in seen:
                seen.add(key)
                entry = dict(models[key])
                if not entry["reasoning_efforts"]:
                    entry["reasoning_efforts"] = list(MiniMaxAdapter.default_efforts)
                ordered.append(entry)
        return ordered

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, out, err, run_err = _run_probe([executable, "--version"], timeout=10)
        if run_err or rc != 0:
            return None, f"CLI check failed: {run_err or err.strip()}", [], "Model discovery unsupported."

        has_env = bool(os.environ.get("MINIMAX_API_KEY") or os.environ.get("MINIMAX_GROUP_ID"))
        mm_dir = Path.home() / ".minimax"
        cfg_yaml = mm_dir / "config.yaml"
        models: list[dict[str, Any]] = []
        if cfg_yaml.exists():
            try:
                models = self.parse_config_yaml_models(cfg_yaml.read_text(encoding="utf-8-sig"))
            except OSError:
                models = []

        ver_line = (out or "").strip().splitlines()[0] if (out or "").strip() else "Installed"
        note = None if models else "Use Default/Auto or manual model entry."
        if has_env or mm_dir.exists():
            return (
                True,
                f"mcode {ver_line} (authenticated/configured)",
                models,
                note,
            )
        return (
            None,
            f"mcode {ver_line} (auth unverified; run 'mcode login' if needed)",
            models,
            note,
        )

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        if role == "reviewer":
            cmd = [executable]
        else:
            cmd = [executable, "--append-system-prompt", STRICT_DEVELOPER_INSTRUCTIONS]
        if model:
            cmd.extend(["-m", model])
        if resume_last:
            cmd.append("--continue")
        if initial_prompt:
            cmd.append(initial_prompt)
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, "exec", "--permission", "full", "--output-format", "stream-json"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort and model and not model.endswith("#"):
            cmd.extend(["--effort", reasoning_effort])
        cmd.append(prompt)
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the valid JSON audit report strictly to '{audit_json_rel}' "
                "and also include the JSON block in your final response."
            )
        cmd = [executable, "exec", "--permission", "full", "--output-format", "stream-json"]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort and model and not model.endswith("#"):
            cmd.extend(["--effort", reasoning_effort])
        cmd.append(full_prompt)
        return cmd


class KiloCodeAdapter(CLIAdapter):
    """Adapter for Kilo Code CLI (`kilocode` / `kilo`)."""

    id = "kilocode"
    display_name = "Kilo Code"
    binary_names = ("kilocode.cmd", "kilo.cmd", "kilocode", "kilo")
    fallback_paths = (
        Path.home() / "AppData" / "Roaming" / "npm" / "kilocode.cmd",
        Path.home() / "AppData" / "Roaming" / "npm" / "kilo.cmd",
    )
    discovery_supported = True
    supports_reasoning_effort = False
    default_efforts = ()
    supports_native_stop_hook = True
    hook_protocol = "kilocode"
    supports_session_resume = True

    @staticmethod
    def parse_models_output(stdout: str) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_line in (stdout or "").splitlines():
            line = raw_line.strip()
            if not line or "/" not in line or line.startswith(("INFO", "WARN", "ERROR", "█", "▀", "▄", "~")):
                continue
            slug = line.split()[0].strip()
            if not slug or slug in seen:
                continue
            seen.add(slug)
            models.append(
                {
                    "id": slug,
                    "label": slug,
                    "reasoning_efforts": [],
                    "default_effort": "",
                }
            )
        return models

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, out, err, run_err = _run_probe([executable, "models"], timeout=15)
        if run_err:
            return None, f"Model probe failed: {run_err}", [], run_err
        combined = f"{out}\n{err}".strip()
        if rc != 0:
            if _looks_like_auth_error(combined):
                return False, "Authentication missing or expired (run 'kilo auth').", [], combined[-300:]
            return None, f"kilo models exited with code {rc}.", [], (err or out).strip()[-300:] or f"Exit code {rc}"

        models = self.parse_models_output(out)
        if not models:
            return None, "No models returned by 'kilo models'.", [], "Empty model catalog returned."
        return True, f"Authenticated ({len(models)} accessible model(s))", models, None

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        cmd = [executable]
        if role == "reviewer":
            cmd.append("--auto")
        if model:
            cmd.extend(["-m", model])
        if resume_last:
            cmd.append("--continue")
        if initial_prompt:
            cmd.extend(["--prompt", initial_prompt])
        return cmd

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, "run", "--auto", "--format", "json"]
        if model:
            cmd.extend(["-m", model])
        cmd.append(prompt)
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the validated JSON audit report strictly to '{audit_json_rel}'."
            )
        cmd = [executable, "run", "--auto", "--format", "json"]
        if model:
            cmd.extend(["-m", model])
        cmd.append(full_prompt)
        return cmd


class CustomCLIAdapter(CLIAdapter):
    """Declarative adapter loaded from ~/.gemini/config/custom_providers.json."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.id = str(spec["id"]).strip().lower()
        self.display_name = str(spec.get("display_name") or self.id).strip()
        bins = spec.get("binary_names") or [self.id]
        self.binary_names = tuple(str(b).strip() for b in bins if str(b).strip())
        self.fallback_paths = tuple(
            Path(str(p)) for p in (spec.get("fallback_paths") or []) if str(p).strip()
        )
        self.prompt_flag = str(spec.get("prompt_flag") or "-p").strip()
        self.model_flag = str(spec.get("model_flag") or "--model").strip()
        self.effort_flag = str(spec.get("effort_flag") or "").strip()
        self.extra_args = [str(a) for a in (spec.get("extra_args") or [])]
        self.default_efforts = tuple(
            str(e).strip().lower() for e in (spec.get("supported_efforts") or []) if str(e).strip()
        )
        self.supports_reasoning_effort = bool(self.effort_flag and self.default_efforts)
        self.discovery_supported = False
        self.supports_native_stop_hook = False
        self.hook_protocol = "runner"
        self.interactive_prompt_flag = str(spec.get("interactive_prompt_flag") or "").strip()
        self.supports_interactive_prompt = bool(self.interactive_prompt_flag)

    def build_interactive_cmd(
        self,
        executable: str,
        model: str = "",
        reasoning_effort: str = "",
        initial_prompt: str = "",
        resume_last: bool = False,
        role: str = "developer",
    ) -> list[str]:
        cmd = [executable, *self.extra_args]
        if model and self.model_flag:
            cmd.extend([self.model_flag, model])
        if reasoning_effort and self.effort_flag:
            cmd.extend([self.effort_flag, reasoning_effort])
        if initial_prompt and self.interactive_prompt_flag:
            cmd.extend([self.interactive_prompt_flag, initial_prompt])
        return cmd

    def check_auth_and_models(
        self, executable: str
    ) -> tuple[bool | None, str, list[dict[str, Any]], str | None]:
        rc, _, err, run_err = _run_probe([executable, "--version"], timeout=10)
        if run_err or rc != 0:
            return None, f"CLI probe warning: {run_err or err.strip()}", [], "Custom CLI; use Default/Auto or manual entry."
        return True, "Custom CLI executable verified", [], "Custom CLI; use Default/Auto or manual entry."

    def build_developer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
    ) -> list[str]:
        cmd = [executable, *self.extra_args, self.prompt_flag, prompt]
        if model and self.model_flag:
            cmd.extend([self.model_flag, model])
        if reasoning_effort and self.effort_flag:
            cmd.extend([self.effort_flag, reasoning_effort])
        return cmd

    def build_reviewer_cmd(
        self,
        executable: str,
        prompt: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_rel: str = "",
        audit_json_rel: str = "",
    ) -> list[str]:
        full_prompt = prompt
        if audit_json_rel:
            full_prompt = (
                f"{prompt} Write the validated JSON audit report strictly to '{audit_json_rel}'."
            )
        return self.build_developer_cmd(
            executable, full_prompt, model=model, reasoning_effort=reasoning_effort
        )


CUSTOM_PROVIDERS_PATH = Path.home() / ".gemini" / "config" / "custom_providers.json"
PROVIDER_CACHE_PATH = Path.home() / ".gemini" / "config" / ".provider_cache.json"
PROVIDER_CACHE_TTL = 86400.0
PROVIDER_NEGATIVE_CACHE_TTL = 300.0

BUILTIN_ADAPTERS: dict[str, CLIAdapter] = {
    "agy": AgyAdapter(),
    "codex": CodexAdapter(),
    "copilot": CopilotAdapter(),
    "minimax": MiniMaxAdapter(),
    "gemini": GeminiCLIAdapter(),
    "kilocode": KiloCodeAdapter(),
    "claude": ClaudeCodeAdapter(),
}
ADAPTERS: dict[str, CLIAdapter] = dict(BUILTIN_ADAPTERS)


def register_adapter(adapter: CLIAdapter) -> None:
    """Register or override a CLI adapter dynamically at runtime."""
    ADAPTERS[adapter.id.strip().lower()] = adapter


def load_custom_providers(path: Path | None = None) -> None:
    """Load declarative custom CLI definitions from custom_providers.json."""
    target = path or CUSTOM_PROVIDERS_PATH
    ADAPTERS.clear()
    ADAPTERS.update(BUILTIN_ADAPTERS)
    if not target.exists():
        return
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(raw, list):
        return
    for spec in raw:
        if isinstance(spec, dict) and str(spec.get("id", "")).strip():
            register_adapter(CustomCLIAdapter(spec))


load_custom_providers()


def list_provider_ids() -> tuple[str, ...]:
    return tuple(ADAPTERS.keys())


def get_adapter(provider_id: str) -> CLIAdapter:
    norm = (provider_id or "").strip().lower()
    if norm not in ADAPTERS:
        valid = ", ".join(ADAPTERS.keys())
        raise ValueError(f"Unsupported CLI provider '{provider_id}'. Supported: {valid}.")
    return ADAPTERS[norm]


def _load_provider_cache() -> dict[str, Any]:
    if not PROVIDER_CACHE_PATH.exists():
        return {}
    try:
        raw = json.loads(PROVIDER_CACHE_PATH.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_provider_cache(cache: dict[str, Any]) -> None:
    try:
        PROVIDER_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PROVIDER_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp, PROVIDER_CACHE_PATH)
    except OSError:
        pass


def discover_all_providers(
    executables: dict[str, str] | None = None,
    provider_ids: list[str] | set[str] | tuple[str, ...] | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Probe registered CLI adapters concurrently, using a short TTL cache for healthy CLIs."""
    overrides = executables or {}
    if provider_ids is not None:
        wanted = {str(p).strip().lower() for p in provider_ids}
        items = [(pid, adapter) for pid, adapter in ADAPTERS.items() if pid in wanted]
    else:
        items = list(ADAPTERS.items())
    if not items:
        return []

    now = time.time()
    cache = {} if refresh else _load_provider_cache()
    cached_results: dict[str, dict[str, Any]] = {}
    to_probe: list[tuple[str, CLIAdapter]] = []

    for pid, adapter in items:
        override = overrides.get(pid, "")
        entry = cache.get(pid)
        cached_status = entry.get("status") if isinstance(entry, dict) else None
        override_matches = (
            not override
            or (
                isinstance(cached_status, dict)
                and str(cached_status.get("executable") or "").lower() == str(override).lower()
            )
        )
        if not refresh and override_matches and isinstance(entry, dict) and isinstance(cached_status, dict):
            age = now - float(entry.get("ts", 0))
            is_healthy = (
                cached_status.get("installed") is True
                and cached_status.get("authenticated") is not False
            )
            ttl = PROVIDER_CACHE_TTL if is_healthy else PROVIDER_NEGATIVE_CACHE_TTL
            exe_ok = (
                not cached_status.get("installed")
                or bool(cached_status.get("executable") and Path(str(cached_status["executable"])).exists())
            )
            if 0 <= age <= ttl and exe_ok:
                cached_results[pid] = cached_status
                continue
        to_probe.append((pid, adapter))

    probed_results: dict[str, dict[str, Any]] = {}
    if to_probe:
        probe_map = dict(to_probe)
        with ThreadPoolExecutor(max_workers=min(8, len(to_probe))) as pool:
            futs = {
                pid: pool.submit(adapter.probe, overrides.get(pid, ""))
                for pid, adapter in to_probe
            }
            for pid, fut in futs.items():
                try:
                    status = fut.result()
                except Exception as exc:
                    adapter = probe_map[pid]
                    status = {
                        "id": pid,
                        "display_name": adapter.display_name,
                        "installed": False,
                        "executable": None,
                        "authenticated": False,
                        "auth_detail": f"Probe failed: {exc}",
                        "discovery_supported": adapter.discovery_supported,
                        "discovery_error": str(exc),
                        "models": [],
                        "supports_manual_model": True,
                        "supports_reasoning_effort": adapter.supports_reasoning_effort,
                        "supported_efforts": list(adapter.default_efforts),
                        "supports_native_stop_hook": adapter.supports_native_stop_hook,
                        "hook_protocol": adapter.hook_protocol,
                        "hook_timeout_limit_sec": adapter.hook_timeout_limit_sec,
                        "supports_session_resume": adapter.supports_session_resume,
                        "supports_interactive_prompt": adapter.supports_interactive_prompt,
                    }
                probed_results[pid] = status
                cache[pid] = {"ts": time.time(), "status": status}
        _save_provider_cache(cache)

    return [
        cached_results[pid] if pid in cached_results else probed_results[pid]
        for pid, _ in items
    ]


def resolve_model_query(status: dict[str, Any], query: str) -> tuple[str, str | None]:
    """Resolve exact, alias ('default'/'auto'), or unique substring model query."""
    raw = (query or "").strip()
    if not raw or raw.lower() in ("default", "auto"):
        return "", None
    models = status.get("models") or []
    if not models:
        return raw, None
    low = raw.lower()
    for m in models:
        mid = str(m.get("id") or "")
        lbl = str(m.get("label") or "")
        if mid.lower() == low or lbl.lower() == low:
            return mid, None
    matches = [
        str(m.get("id") or "")
        for m in models
        if low in str(m.get("id") or "").lower() or low in str(m.get("label") or "").lower()
    ]
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        preview = ", ".join(matches[:4])
        return raw, f"Ambiguous model filter '{raw}' matched {len(matches)} models ({preview}...)."
    return raw, None


def validate_role_selection(
    provider_id: str,
    model: str = "",
    reasoning_effort: str = "",
    executable: str = "",
    provider_status: dict[str, Any] | None = None,
    allow_manual_when_discovered: bool = False,
) -> tuple[bool, str, dict[str, Any]]:
    """Validate CLI availability, auth, model accessibility, and reasoning effort."""
    try:
        adapter = get_adapter(provider_id)
    except ValueError as exc:
        return False, str(exc), {}

    status = provider_status if provider_status is not None else adapter.probe(executable)
    if not status.get("installed"):
        return False, f"{adapter.display_name} CLI is not installed or executable was not found.", status

    if status.get("authenticated") is False:
        return False, f"{adapter.display_name} authentication invalid or expired: {status.get('auth_detail')}", status

    clean_model = (model or "").strip()
    clean_effort = (reasoning_effort or "").strip().lower()
    models: list[dict[str, Any]] = status.get("models") or []

    matched_model: dict[str, Any] | None = None
    if clean_model:
        for m in models:
            if m.get("id") == clean_model:
                matched_model = m
                break
        if models and matched_model is None and not allow_manual_when_discovered:
            available_ids = ", ".join(m["id"] for m in models[:8])
            return (
                False,
                f"Model '{clean_model}' is not in {adapter.display_name}'s confirmed accessible catalog ({available_ids}).",
                status,
            )

    if clean_effort:
        if not adapter.supports_reasoning_effort:
            return (
                False,
                f"{adapter.display_name} does not support reasoning effort configuration.",
                status,
            )
        allowed_efforts = (
            matched_model.get("reasoning_efforts")
            if matched_model and matched_model.get("reasoning_efforts")
            else status.get("supported_efforts") or list(adapter.default_efforts)
        )
        if allowed_efforts and clean_effort not in allowed_efforts:
            return (
                False,
                f"Reasoning effort '{clean_effort}' is not supported by {adapter.display_name}"
                + (f" ({clean_model})" if clean_model else "")
                + f". Allowed: {', '.join(allowed_efforts)}.",
                status,
            )

    return True, "OK", status
