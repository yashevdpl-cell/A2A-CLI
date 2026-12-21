"""Lightweight Python coordinator for the agy (Developer) + Codex (Reviewer) loop.

Uses only the Python 3.11 standard library.
"""

from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import py_compile
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Iterator
import uuid

_SELF_DIR = str(Path(__file__).resolve().parent)
if _SELF_DIR not in sys.path:
    sys.path.insert(0, _SELF_DIR)

import providers  # noqa: E402

DEFAULT_AGY_PATH = Path(r"C:\Users\Yash-Nanda\AppData\Local\agy\bin\agy.exe")
DEFAULT_CODEX_PATH = Path(
    r"C:\Users\Yash-Nanda\AppData\Local\Programs\OpenAI\Codex\bin\codex.exe"
)

DEFAULT_AUDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["approved", "changes_requested", "needs_user_input"],
        },
        "summary": {"type": "string"},
        "tests_run": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "exit_code": {"type": "integer"},
                "executed": {"type": "integer", "minimum": 0},
                "passed": {"type": "integer", "minimum": 0},
                "failed": {"type": "integer", "minimum": 0},
                "notes": {"type": "string"},
            },
            "required": ["command", "exit_code", "executed", "passed", "failed", "notes"],
            "additionalProperties": False,
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {
                        "type": "string",
                        "enum": ["critical", "high", "medium", "low"],
                    },
                    "file": {"type": "string"},
                    "line": {"type": ["integer", "null"]},
                    "description": {"type": "string"},
                    "suggested_fix": {"type": "string"},
                },
                "required": [
                    "severity",
                    "file",
                    "line",
                    "description",
                    "suggested_fix",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdict", "summary", "tests_run", "issues"],
    "additionalProperties": False,
}

DEFAULT_PROJECT_CONFIG: dict[str, Any] = {
    "max_iterations": 0,
    "timeout": 600,
    "block_on_severities": ["critical", "high", "medium"],
    "preflight_checks": True,
    "diff_scoped": True,
    "reviewer_profile": "default",
    "test_command": "",
}

PROFILE_INSTRUCTIONS: dict[str, str] = {
    "default": "",
    "security": "Prioritize security audit: input validation, injection, path traversal, auth, and secret handling.",
    "qa": "Prioritize edge cases, boundary conditions, error paths, and test coverage.",
    "performance": "Prioritize algorithmic complexity, I/O bottlenecks, and resource leaks.",
}

SKIP_SCAN_DIRS = {
    ".git",
    ".workflow",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
    "AppData",
    "OneDrive",
    ".vscode",
    ".gemini",
    ".agents",
    ".antigravity-ide",
    ".antigravity",
    ".cursor",
    ".codex",
    ".copilot",
    ".claude",
    ".npm",
    ".nvm",
    ".conda",
    ".cargo",
    ".rustup",
    ".pyenv",
    ".ipython",
    ".jupyter",
    ".cache",
    ".next",
    "coverage",
    ".turbo",
}
HOME_PROFILE_NOISE_DIRS = {
    "Desktop",
    "Documents",
    "Downloads",
    "Pictures",
    "Music",
    "Videos",
    "Favorites",
    "Contacts",
    "Links",
    "Searches",
    "Saved Games",
    "3D Objects",
    "Public",
    "Library",
    "Movies",
}
SKIP_SNAPSHOT_ARCHIVE_EXTS = {
    ".exe",
    ".msi",
    ".iso",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".rar",
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".mp3",
    ".wav",
    ".dmg",
    ".pkg",
    ".dll",
    ".so",
    ".dylib",
}
MAX_SNAPSHOT_FILE_BYTES = 5 * 1024 * 1024
MAX_NON_REPO_SCAN_FILES = 1500


def is_unsafe_project_root(project_root: Path) -> str | None:
    """Return an error reason only when project_root is a drive root or OS system directory."""
    try:
        resolved = Path(project_root).resolve()
    except OSError:
        return f"Invalid project directory: {project_root}"

    if resolved == resolved.parent:
        return (
            f"Refusing to run A2A on filesystem root ({resolved}). "
            "cd into a project or user folder first or pass --workdir <dir>."
        )

    blocked = (
        {
            Path("C:/Users").resolve(),
            Path("C:/Windows").resolve(),
            Path("C:/Program Files").resolve(),
            Path("C:/Program Files (x86)").resolve(),
        }
        if os.name == "nt"
        else {
            Path("/home").resolve(),
            Path("/Users").resolve(),
            Path("/usr").resolve(),
            Path("/etc").resolve(),
            Path("/var").resolve(),
            Path("/bin").resolve(),
        }
    )
    if resolved in blocked:
        return (
            f"Refusing to run A2A in system directory ({resolved}). "
            "cd into a project or user folder first or pass --workdir <dir>."
        )
    return None

CONFIG_DIR = Path.home() / ".gemini" / "config"
BRIDGE_REGISTRY_DIR = CONFIG_DIR / "bridges"
A2A_SETTINGS_PATH = CONFIG_DIR / "a2a_config.json"
STATS_PATH = CONFIG_DIR / "a2a_stats.jsonl"
LOG_PATH = CONFIG_DIR / "logs" / "a2a.log"
MAX_LOG_BYTES = 1_048_576

STATE_IDLE = "IDLE"
STATE_DEVELOPER_ACTIVE = "DEVELOPER_ACTIVE"
STATE_REVIEW_PENDING = "REVIEW_PENDING"
STATE_REVIEWER_ACTIVE = "REVIEWER_ACTIVE"
STATE_CHANGES_REQUESTED = "CHANGES_REQUESTED"
STATE_NEEDS_USER_INPUT = "NEEDS_USER_INPUT"
STATE_APPROVED = "APPROVED"
STATE_ERROR = "ERROR"
STATE_CANCELLED = "CANCELLED"
STATE_INTERRUPTED = "INTERRUPTED"
MAX_BACKUP_FILE_BYTES = 5 * 1024 * 1024

DEFAULT_A2A_SETTINGS: dict[str, Any] = {
    "version": 2,
    "developer": {
        "cli": "agy",
        "executable": "",
        "model": "",
        "reasoning_effort": "",
    },
    "reviewer": {
        "cli": "codex",
        "executable": "",
        "model": "",
        "reasoning_effort": "",
    },
}

_FORBIDDEN_SECRET_KEYS = {"token", "api_key", "apikey", "secret", "password", "credentials", "oauth"}


BANNER_STREAM = sys.stdout


def atomic_write_text(
    path: Path, content: str, encoding: str = "utf-8"
) -> None:
    """Write text atomically via a same-directory temp file and os.replace()."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp_path.open("w", encoding=encoding, newline="\n") as fh:
            fh.write(content)
            fh.flush()
        for attempt in range(4):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.025)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def atomic_write_json(
    path: Path, data: Any, indent: int | None = None
) -> None:
    """Serialize data as UTF-8 JSON (no BOM) and write atomically."""
    suffix = "\n" if indent is not None else ""
    atomic_write_text(path, json.dumps(data, indent=indent) + suffix, encoding="utf-8")


def append_log(
    component: str, message: str, log_path: Path | None = None
) -> None:
    """Append a structured log line to ~/.gemini/config/logs/a2a.log with 1 MB rotation."""
    target = log_path or LOG_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size >= MAX_LOG_BYTES:
            backup = target.with_suffix(target.suffix + ".1")
            os.replace(target, backup)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with target.open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] [{component}] {message}\n")
    except OSError:
        pass


def banner(tag: str, message: str) -> None:
    """Print a clear status banner to the configured stream."""
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"\n[{ts}] [{tag}] {message}", file=BANNER_STREAM, flush=True)


def resolve_binary(name: str, fallback: Path) -> str:
    """Find a CLI binary on PATH or at its known Windows install location."""
    found = shutil.which(name)
    if found:
        return found
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError(
        f"Could not find '{name}' on PATH or at '{fallback}'."
    )


def _format_stream_json_line(line: str) -> str | None:
    """Format stream-json events from mcode/kilo into readable live progress lines."""
    stripped = line.strip()
    if not stripped.startswith("{"):
        return None
    try:
        ev = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(ev, dict) or "type" not in ev:
        return None
    ev_type = ev.get("type")
    if ev_type == "assistant" and isinstance(ev.get("message"), dict):
        parts: list[str] = []
        for item in ev["message"].get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and item.get("text"):
                parts.append(str(item["text"]).strip())
            elif item.get("type") == "tool_use":
                name = item.get("name", "tool")
                inp = item.get("input") or {}
                detail = inp.get("command") or inp.get("file_path") or inp.get("path") or ""
                parts.append(f"[tool:{name}] {str(detail)[:120]}".strip())
        return "\n".join(parts) if parts else ""
    if ev_type == "result" and ev.get("result"):
        return str(ev["result"]).strip()
    if ev_type == "tool_use" and isinstance(ev.get("part"), dict):
        part = ev["part"]
        tool = part.get("tool", "tool")
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        title = state.get("title") or ""
        return f"[tool:{tool}] {title}".strip()
    if ev_type == "text" and isinstance(ev.get("part"), dict) and ev["part"].get("text"):
        return str(ev["part"]["text"]).strip()
    if ev_type in ("system", "user", "step_start", "step_finish"):
        return ""
    return None


def done_path_for(workflow_dir: Path, request_id: str | None) -> Path:
    """Return request-scoped completion file path (prevents concurrent overwrite)."""
    if not request_id:
        return workflow_dir / ".review_done.json"
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(request_id).strip())
    return workflow_dir / f".review_done_{safe}.json"


def write_done_signal(
    workflow_dir: Path, payload: dict[str, Any], request_id: str | None = None
) -> Path:
    """Write request-scoped completion JSON plus legacy .review_done.json."""
    rid = request_id or (payload.get("request_id") if isinstance(payload, dict) else None)
    body = dict(payload)
    if rid and not body.get("request_id"):
        body["request_id"] = rid
    scoped = done_path_for(workflow_dir, str(rid) if rid else None)
    atomic_write_json(scoped, body)
    legacy = workflow_dir / ".review_done.json"
    if scoped != legacy:
        atomic_write_json(legacy, body)
    return scoped


@contextmanager
def workflow_lock(workflow_dir: Path, timeout_sec: float = 10.0) -> Iterator[None]:
    """Cross-process exclusive file lock inside .workflow/ using O_CREAT | O_EXCL."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    lock_path = workflow_dir / ".a2a.lock"
    deadline = time.time() + max(0.5, float(timeout_sec))
    acquired = False
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, f"{os.getpid()} {time.time()}\n".encode("utf-8"))
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            try:
                if (time.time() - lock_path.stat().st_mtime) > 30.0:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.time() >= deadline:
                break
            time.sleep(0.05)
        except OSError:
            break
    try:
        yield
    finally:
        if acquired:
            lock_path.unlink(missing_ok=True)


def is_pid_alive(pid: int) -> bool:
    """Return True if process PID exists and is still running."""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if not ctypes.windll.kernel32.GetExitCodeProcess(
                    handle, ctypes.byref(exit_code)
                ):
                    return False
                return exit_code.value == STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def kill_process_tree(pid: int) -> None:
    """Terminate a subprocess and any child processes cleanly across Windows & POSIX."""
    if not pid or pid <= 0:
        return
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(int(pid))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            if res.returncode != 0:
                os.kill(int(pid), signal.SIGTERM)
        else:
            os.kill(int(pid), signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        if os.name == "nt":
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass


def run_cli(
    cmd: list[str], cwd: Path, timeout: int, label: str
) -> subprocess.CompletedProcess[str]:
    """Run a CLI subprocess with non-blocking output drain, cancellation check, and tree kill."""
    env = os.environ.copy()
    env["A2A_SKIP_STOP_HOOK"] = "1"
    tail_lines: list[str] = []
    workflow_dir = cwd / ".workflow"
    pid_path = workflow_dir / ".active_pid.json"
    stop_flag = workflow_dir / ".stop_requested"

    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        if workflow_dir.exists():
            atomic_write_json(
                pid_path, {"pid": proc.pid, "label": label, "started_at": time.time()}
            )
    except OSError:
        pass

    line_queue: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line_queue.put(line)
        except (OSError, ValueError):
            pass
        finally:
            line_queue.put(None)

    reader = threading.Thread(target=_reader, daemon=True)
    reader.start()

    started = time.time()
    deadline = started + max(1, int(timeout))
    last_output = started
    eof_reached = False
    try:
        while not eof_reached:
            if stop_flag.exists():
                kill_process_tree(proc.pid)
                proc.kill()
                raise RuntimeError(f"{label} stopped by user (a2a stop).")
            now = time.time()
            if now > deadline:
                kill_process_tree(proc.pid)
                proc.kill()
                raise RuntimeError(f"{label} timed out after {timeout}s.")
            try:
                item = line_queue.get(timeout=0.4)
            except queue.Empty:
                now2 = time.time()
                if now2 - last_output >= 15.0:
                    elapsed = int(now2 - started)
                    sys.stdout.write(f"  [{label}] still running... ({elapsed}s elapsed)\n")
                    sys.stdout.flush()
                    last_output = now2
                continue
            if item is None:
                eof_reached = True
                break
            last_output = time.time()
            formatted = _format_stream_json_line(item)
            if formatted is None:
                sys.stdout.write(item)
                sys.stdout.flush()
            elif formatted:
                sys.stdout.write(formatted + "\n")
                sys.stdout.flush()
            tail_lines.append(item)
            if len(tail_lines) > 40:
                tail_lines.pop(0)

        remaining = max(0.5, deadline - time.time())
        rc = proc.wait(timeout=remaining)
    except subprocess.TimeoutExpired as exc:
        kill_process_tree(proc.pid)
        proc.kill()
        proc.wait()
        raise RuntimeError(f"{label} timed out after {timeout}s.") from exc
    finally:
        pid_path.unlink(missing_ok=True)
        if proc.stdout:
            try:
                proc.stdout.close()
            except OSError:
                pass
        reader.join(timeout=1.0)

    if rc != 0:
        detail = "".join(tail_lines).strip()[-800:] or "(no output)"
        classified = classify_cli_failure(detail, rc)
        if classified:
            raise RuntimeError(f"{label} ({classified['kind']}): {classified['summary']}\n{detail}")
        raise RuntimeError(f"{label} exited with code {rc}:\n{detail}")
    return subprocess.CompletedProcess(cmd, rc, stdout="".join(tail_lines), stderr="")


def ensure_workflow_files(workflow_dir: Path) -> Path:
    """Ensure .workflow/, history/, generated_tests/, and audit_schema.json exist."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    (workflow_dir / "history").mkdir(parents=True, exist_ok=True)
    (workflow_dir / "generated_tests").mkdir(parents=True, exist_ok=True)
    schema_path = workflow_dir / "audit_schema.json"
    atomic_write_json(schema_path, DEFAULT_AUDIT_SCHEMA, indent=2)
    return schema_path


def load_session_state(workflow_dir: Path) -> dict[str, Any]:
    """Load explicit workflow lifecycle state from .workflow/session_state.json."""
    state_path = workflow_dir / "session_state.json"
    if not state_path.exists():
        return {"state": STATE_IDLE, "iteration": 0}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"state": STATE_IDLE, "iteration": 0}


_QUOTA_PATTERNS = (
    "exceeded your current quota",
    "quota exceeded",
    "resource_exhausted",
    "insufficient_quota",
    "generate_content_free_tier_requests",
    "billing details",
    "credit balance",
    "usage limit",
    "out of credits",
)
_RATE_LIMIT_PATTERNS = (
    "rate limit",
    "rate-limit",
    "rate_limit",
    "too many requests",
    "retry after",
)
_AUTH_PATTERNS = (
    "not logged in",
    "login required",
    "unauthorized",
    "unauthenticated",
    "invalid api key",
    "authentication failed",
    "re-authenticate",
    "token expired",
)
_ABORT_PATTERNS = (
    "conversation interrupted",
    "operation cancelled by user",
    "operation canceled by user",
    "interrupted by user",
    "stopped by user",
    "keyboardinterrupt",
)
_MODEL_UNAVAILABLE_PATTERNS = (
    "requested entity was not found",
    "model not found",
    "model_not_found",
    "model is not available",
    "model unavailable",
    "model does not exist",
    "does not exist or you do not have access",
    "not authorized for model",
    "unsupported model",
    "unknown model",
    "invalid model",
    "no such model",
    "model_capacity_exhausted",
    "capacity_exhausted",
    "no capacity available",
)
_TOKEN_LIMIT_PATTERNS = (
    "context_length_exceeded",
    "maximum context length",
    "context length exceeded",
    "exceeds the maximum number of tokens",
    "token limit exceeded",
    "token limit reached",
    "tokens limit exceeded",
    "prompt is too long",
    "input is too long",
    "too many tokens",
)
_NETWORK_PATTERNS = (
    "econnrefused",
    "econnreset",
    "etimedout",
    "enotfound",
    "ehostunreach",
    "network error",
    "fetch failed",
    "connection refused",
    "connection reset",
    "socket hang up",
)
_API_ERROR_PATTERNS = (
    "[api error:",
    "api error:",
    "internal server error",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "server overloaded",
    "overloaded_error",
    "502 bad gateway",
    "503 service",
    "504 gateway",
)


def classify_cli_failure(text: str, exit_code: int | None = None) -> dict[str, str] | None:
    """Classify fatal CLI output across any CLI/model into structured failure categories."""
    low = (text or "").lower()
    if low.strip():
        retry_match = re.search(r"retry\s+(?:in|after)\s+([0-9]+(?:\.[0-9]+)?\s*[smh]?)", low)
        retry_after = retry_match.group(1).strip() if retry_match else ""
        retry_hint = f" (retry after {retry_after})" if retry_after else ""

        if any(p in low for p in _MODEL_UNAVAILABLE_PATTERNS):
            return {
                "kind": "model_unavailable",
                "retry_after": "",
                "summary": "Configured model is unavailable or unsupported. Switch model/CLI (`a2a use`), then resume.",
            }
        if any(p in low for p in _TOKEN_LIMIT_PATTERNS):
            return {
                "kind": "token_limit",
                "retry_after": "",
                "summary": "Context/token limit exceeded for this session. Compact or switch model/CLI, then resume.",
            }
        if any(p in low for p in _QUOTA_PATTERNS) or ("429" in low and "quota" in low):
            return {
                "kind": "quota_exceeded",
                "retry_after": retry_after,
                "summary": f"Provider quota exhausted{retry_hint}. Switch CLI (`a2a use`) or wait, then run `a2a resume`.",
            }
        if any(p in low for p in _RATE_LIMIT_PATTERNS) or (re.search(r"\b429\b", low) is not None):
            return {
                "kind": "rate_limit",
                "retry_after": retry_after,
                "summary": f"Provider rate limit hit{retry_hint}. Switch CLI (`a2a use`) or run `a2a resume` shortly.",
            }
        if any(p in low for p in _AUTH_PATTERNS):
            return {
                "kind": "auth_error",
                "retry_after": "",
                "summary": "CLI authentication failed or expired. Re-authenticate the CLI, then run `a2a resume`.",
            }
        if any(p in low for p in _ABORT_PATTERNS):
            return {
                "kind": "interrupted",
                "retry_after": "",
                "summary": "Session interrupted or cancelled by user.",
            }
        if any(p in low for p in _NETWORK_PATTERNS):
            return {
                "kind": "network_error",
                "retry_after": "",
                "summary": "Network/connection failure talking to provider. Check connection or switch CLI, then resume.",
            }
        if any(p in low for p in _API_ERROR_PATTERNS):
            return {
                "kind": "api_error",
                "retry_after": "",
                "summary": "Provider API/server error occurred. Retry or switch CLI/model, then resume.",
            }
    if exit_code not in (None, 0):
        return {
            "kind": "cli_error",
            "retry_after": "",
            "summary": f"CLI exited unexpectedly (code {exit_code}). Inspect output or switch CLI/model, then resume.",
        }
    return None


def signal_reviewer_changed(new_reviewer: dict[str, Any], reason: str = "") -> list[Path]:
    """Notify any workspace with an active .review_pending that the Reviewer CLI changed."""
    flagged: list[Path] = []
    # Check CWD and registered active VS Code bridge workspaces without heavy disk walks.
    candidates: list[Path] = []
    try:
        candidates.append(Path.cwd().resolve())
    except OSError:
        pass
    if BRIDGE_REGISTRY_DIR.exists():
        for reg_file in BRIDGE_REGISTRY_DIR.glob("window_*.json"):
            try:
                data = json.loads(reg_file.read_text(encoding="utf-8-sig"))
                for ws in data.get("workspaces") or []:
                    candidates.append(Path(ws))
            except (OSError, json.JSONDecodeError):
                pass
    seen: set[str] = set()
    for root in candidates:
        try:
            resolved = root.resolve()
            key = str(resolved).lower()
            if key in seen:
                continue
            seen.add(key)
            wf = resolved / ".workflow"
            pending = wf / ".review_pending"
            if pending.exists():
                atomic_write_json(
                    wf / ".reviewer_changed.json",
                    {
                        "reviewer": dict(new_reviewer),
                        "reason": reason or "Reviewer CLI updated mid-review.",
                        "timestamp": time.time(),
                    },
                )
                flagged.append(wf)
        except OSError:
            continue
    return flagged


def transition_session_state(
    workflow_dir: Path, state: str, **fields: Any
) -> dict[str, Any]:
    """Atomically transition and persist .workflow/session_state.json."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    curr = load_session_state(workflow_dir)
    curr["state"] = state
    curr["updated_at"] = time.time()
    if state in (
        STATE_IDLE,
        STATE_DEVELOPER_ACTIVE,
        STATE_REVIEW_PENDING,
        STATE_REVIEWER_ACTIVE,
        STATE_APPROVED,
    ) and "error" not in fields:
        curr.pop("error", None)
        curr.pop("error_kind", None)
    for key, val in fields.items():
        if val is not None:
            curr[key] = val
    if not curr.get("session_id"):
        curr["session_id"] = str(uuid.uuid4())
    atomic_write_json(workflow_dir / "session_state.json", curr, indent=2)
    append_log(
        "state",
        f"{workflow_dir.parent.name}: -> {state} (iter={curr.get('iteration', 0)}, req={curr.get('request_id', '')})",
    )
    return curr


def mark_review_approved(
    project_root: Path,
    workflow_dir: Path,
    iteration: int,
    request_id: str | None = None,
) -> None:
    """Persist approval acknowledgment and mark active dev session approved."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    approved_payload: dict[str, Any] = {
        "iteration": int(iteration),
        "approved_at": time.time(),
        "snapshot": compute_file_snapshot(project_root),
    }
    if request_id:
        approved_payload["request_id"] = request_id
    atomic_write_json(workflow_dir / ".final_approved", approved_payload)
    (workflow_dir / ".dev_feedback_prompt.md").unlink(missing_ok=True)

    dev_session_path = workflow_dir / ".dev_session.json"
    if dev_session_path.exists():
        try:
            sess = json.loads(dev_session_path.read_text(encoding="utf-8-sig"))
            if isinstance(sess, dict):
                sess["review_approved"] = True
                sess["baseline_snapshot"] = dict(approved_payload["snapshot"])
                atomic_write_json(dev_session_path, sess)
        except (OSError, json.JSONDecodeError):
            pass


_APPROVED_KEEP_FILES = frozenset(
    {
        "config.json",
        "requirement.md",
        "audit.md",
    }
)


def _purge_workflow_entries(workflow_dir: Path, keep: set[str] | frozenset[str]) -> int:
    """Remove all files and subdirectories in .workflow/ except names in `keep`."""
    removed = 0
    for child in list(workflow_dir.iterdir()):
        if child.name in keep:
            continue
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
            else:
                child.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed


def _purge_project_bridge_requests(project_root: Path) -> int:
    """Delete pending VS Code bridge request files belonging to `project_root`."""
    req_dir = CONFIG_DIR / "bridge_requests"
    if not req_dir.exists():
        return 0
    removed = 0
    norm_proj = str(project_root.resolve()).lower()
    for req_file in req_dir.glob("*.json"):
        try:
            rdata = json.loads(req_file.read_text(encoding="utf-8-sig"))
            rcwd = (
                str(Path(str(rdata.get("cwd") or "")).resolve()).lower()
                if isinstance(rdata, dict) and rdata.get("cwd")
                else ""
            )
            if rcwd == norm_proj:
                req_file.unlink(missing_ok=True)
                removed += 1
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return removed


def cleanup_approved_workflow(
    project_root: Path, *, keep_final_approved: bool = False
) -> int:
    """Remove temporary/scratch files in .workflow/ ONLY when state is APPROVED.

    Preserves only user/output artifacts: requirement.md, audit.md, and config.json
    (plus .final_approved and session_state.json while an interactive Stop-hook
    ack turn is pending).
    """
    workflow_dir = project_root / ".workflow"
    if not workflow_dir.is_dir():
        return 0
    sess = load_session_state(workflow_dir)
    if str(sess.get("state") or "") != STATE_APPROVED:
        return 0

    keep = set(_APPROVED_KEEP_FILES)
    if keep_final_approved:
        keep.add(".final_approved")
        keep.add("session_state.json")

    removed = _purge_workflow_entries(workflow_dir, keep)
    removed += _purge_project_bridge_requests(project_root)
    return removed


def reset_workflow(
    project_root: Path,
    *,
    keep_config: bool = True,
    keep_requirement: bool = False,
    reason: str = "Reset by user (a2a reset).",
) -> dict[str, Any]:
    """Stop active processes and clear all .workflow/ runtime state, audits, and external caches.

    Preserves per-project config.json (by default) and .a2a_disabled opt-out flag so
    a stuck or errored project can start completely fresh.
    """
    workflow_dir = project_root / ".workflow"
    stopped_pid = False
    if workflow_dir.is_dir():
        pid_path = workflow_dir / ".active_pid.json"
        if pid_path.exists():
            stopped_pid = True
        interrupt_workflow(project_root, reason=reason, target_state=STATE_IDLE)

    keep: set[str] = {".a2a_disabled"}
    if keep_config:
        keep.add("config.json")
    if keep_requirement:
        keep.add("requirement.md")

    removed = 0
    preserved: list[str] = []
    if workflow_dir.is_dir():
        removed += _purge_workflow_entries(workflow_dir, keep)
        for child in sorted(workflow_dir.iterdir()):
            preserved.append(child.name)
        if not preserved:
            try:
                workflow_dir.rmdir()
            except OSError:
                pass

    removed += _purge_project_bridge_requests(project_root)

    proj_hash = hashlib.sha256(str(project_root.resolve()).lower().encode("utf-8")).hexdigest()[:16]
    for backup_root in (
        CONFIG_DIR / "review_backups" / proj_hash,
        Path(tempfile.gettempdir()) / "a2a_review_backups" / proj_hash,
    ):
        if backup_root.exists():
            shutil.rmtree(backup_root, ignore_errors=True)
            removed += 1

    return {
        "ok": True,
        "workdir": str(project_root),
        "removed": removed,
        "stopped_pid": stopped_pid,
        "preserved": preserved,
    }


def _is_watcher_hb_fresh(workflow_dir: Path, max_age_sec: float = 12.0) -> bool:
    hb = workflow_dir / ".watcher_heartbeat"
    if not hb.exists():
        return False
    try:
        return (time.time() - float(hb.read_text(encoding="utf-8-sig").strip())) <= max_age_sec
    except (OSError, ValueError):
        return False


def clear_stale_review_pending(
    project_root: Path, workflow_dir: Path, stale_after_sec: float = 120.0
) -> bool:
    """Clean orphaned .review_pending left behind after crashes/restarts/interrupts."""
    pending = workflow_dir / ".review_pending"
    if not pending.exists():
        return False
    try:
        info = json.loads(pending.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        info = {}
    age = time.time() - float((info or {}).get("timestamp") or 0)
    if age < stale_after_sec:
        return False
    # If an active child process is tracked and still alive, keep pending up to project timeout.
    pid_path = workflow_dir / ".active_pid.json"
    pid_alive = False
    if pid_path.exists():
        try:
            pdata = json.loads(pid_path.read_text(encoding="utf-8-sig"))
            if isinstance(pdata, dict) and isinstance(pdata.get("pid"), int):
                pid_alive = is_pid_alive(int(pdata["pid"]))
        except (OSError, ValueError, json.JSONDecodeError):
            pid_alive = False
    cfg_timeout = float(load_project_config(workflow_dir).get("timeout") or 300)
    if (pid_alive or _is_watcher_hb_fresh(workflow_dir)) and age < max(cfg_timeout + 30.0, 330.0):
        return False
    pending.unlink(missing_ok=True)
    curr = load_session_state(workflow_dir)
    if curr.get("state") in (STATE_REVIEW_PENDING, STATE_REVIEWER_ACTIVE):
        transition_session_state(
            workflow_dir,
            STATE_INTERRUPTED,
            interrupted_from=curr.get("state"),
            active_role="user",
            error="Cleared stale orphaned .review_pending marker.",
        )
    return True


def interrupt_workflow(
    project_root: Path,
    reason: str = "Stopped by user (a2a stop).",
    target_state: str = STATE_INTERRUPTED,
) -> dict[str, Any]:
    """Safely stop active review/loop + child process trees and save a resumable checkpoint."""
    workflow_dir = project_root / ".workflow"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(workflow_dir / ".stop_requested", f"{time.time()}\n{reason}\n")

    pid_path = workflow_dir / ".active_pid.json"
    if pid_path.exists():
        try:
            pdata = json.loads(pid_path.read_text(encoding="utf-8-sig"))
            if isinstance(pdata, dict) and isinstance(pdata.get("pid"), int):
                kill_process_tree(int(pdata["pid"]))
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        pid_path.unlink(missing_ok=True)

    curr = load_session_state(workflow_dir)
    prev_state = str(curr.get("state") or STATE_IDLE)
    iteration = int(curr.get("iteration") or 0)
    req_id = curr.get("request_id")

    pending = workflow_dir / ".review_pending"
    if pending.exists():
        try:
            p_info = json.loads(pending.read_text(encoding="utf-8-sig"))
            if isinstance(p_info, dict):
                req_id = p_info.get("request_id") or req_id
                iteration = int(p_info.get("iteration") or iteration)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        pending.unlink(missing_ok=True)

    (workflow_dir / ".review_request.json").unlink(missing_ok=True)

    if req_id and prev_state in (STATE_REVIEW_PENDING, STATE_REVIEWER_ACTIVE):
        write_done_signal(
            workflow_dir,
            {"status": "error", "error": reason, "request_id": str(req_id)},
            request_id=str(req_id),
        )

    _purge_project_bridge_requests(project_root)

    dev_sess = workflow_dir / ".dev_session.json"
    if dev_sess.exists():
        try:
            sdata = json.loads(dev_sess.read_text(encoding="utf-8-sig"))
            if isinstance(sdata, dict):
                sdata["active"] = False
                sdata["interrupted_at"] = time.time()
                atomic_write_json(dev_sess, sdata)
        except (OSError, json.JSONDecodeError):
            pass

    return transition_session_state(
        workflow_dir,
        target_state,
        iteration=iteration,
        interrupted_from=prev_state,
        active_role="user",
        error=reason,
    )


def is_bridge_alive_for_cwd(
    project_root: Path | None = None,
    max_age_sec: float = 15.0,
    legacy_alive_path: Path | None = None,
) -> bool:
    """Check per-window VS Code bridge registry (falling back to vscode_bridge_alive.json)."""
    now = time.time()
    norm_target = str(project_root.resolve()).lower() if project_root else ""
    if BRIDGE_REGISTRY_DIR.exists():
        saw_live_registry = False
        for reg_file in BRIDGE_REGISTRY_DIR.glob("window_*.json"):
            try:
                data = json.loads(reg_file.read_text(encoding="utf-8-sig"))
                if (now - float(data.get("timestamp", 0))) > max_age_sec:
                    continue
                saw_live_registry = True
                if not norm_target:
                    return True
                for ws in data.get("workspaces") or []:
                    norm_ws = str(Path(ws).resolve()).lower()
                    if norm_target == norm_ws or norm_target.startswith(norm_ws + os.sep):
                        return True
            except (OSError, ValueError, json.JSONDecodeError):
                continue
        if saw_live_registry:
            return False if norm_target else True

    alive_path = legacy_alive_path or (CONFIG_DIR / "vscode_bridge_alive.json")
    if not alive_path.exists():
        return False
    try:
        data = json.loads(alive_path.read_text(encoding="utf-8-sig"))
        return (now - float(data.get("timestamp", 0))) <= max_age_sec
    except (OSError, ValueError, json.JSONDecodeError):
        return False


ALLOWED_SEVERITIES = ("critical", "high", "medium", "low")


def validate_config_entry(key: str, value: Any) -> Any:
    """Validate type, range, and allowed values for a single config key."""
    if key not in DEFAULT_PROJECT_CONFIG:
        valid = ", ".join(sorted(DEFAULT_PROJECT_CONFIG))
        raise ValueError(f"Unknown config key '{key}'. Valid keys: {valid}")

    if key in ("preflight_checks", "diff_scoped"):
        if not isinstance(value, bool):
            raise ValueError(f"Key '{key}' must be a boolean.")
        return value

    if key == "max_iterations":
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("Key 'max_iterations' must be an integer >= 0 (0 = dynamic/unlimited).")
        return value

    if key == "timeout":
        if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 3600):
            raise ValueError("Key 'timeout' must be an integer between 1 and 3600 seconds.")
        return value

    if key == "block_on_severities":
        if not isinstance(value, list) or not value:
            raise ValueError("Key 'block_on_severities' must be a non-empty list of severities.")
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str) or item.strip().lower() not in ALLOWED_SEVERITIES:
                raise ValueError(
                    f"Invalid severity '{item}' in 'block_on_severities'. "
                    f"Allowed: {', '.join(ALLOWED_SEVERITIES)}."
                )
            sev = item.strip().lower()
            if sev not in normalized:
                normalized.append(sev)
        return normalized

    if key == "reviewer_profile":
        if not isinstance(value, str) or value.strip().lower() not in PROFILE_INSTRUCTIONS:
            raise ValueError(
                f"Invalid reviewer_profile '{value}'. "
                f"Allowed: {', '.join(sorted(PROFILE_INSTRUCTIONS))}."
            )
        return value.strip().lower()

    if key == "test_command":
        if not isinstance(value, str):
            raise ValueError("Key 'test_command' must be a string.")
        return value.strip()

    return value


def validate_config_dict(raw: Any, strict: bool = False) -> dict[str, Any]:
    """Validate a project config dict against types, ranges, and allowed values."""
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("Project config must be a JSON object.")
        return dict(DEFAULT_PROJECT_CONFIG)

    cfg = dict(DEFAULT_PROJECT_CONFIG)
    for key, val in raw.items():
        if key not in DEFAULT_PROJECT_CONFIG:
            if strict:
                raise ValueError(
                    f"Unknown config key '{key}'. Valid keys: {', '.join(sorted(DEFAULT_PROJECT_CONFIG))}"
                )
            append_log("config", f"Ignoring unknown config key '{key}'.")
            continue
        try:
            cfg[key] = validate_config_entry(key, val)
        except ValueError as exc:
            if strict:
                raise
            append_log("config", f"Invalid config value for '{key}': {exc}; using default.")
    return cfg


def parse_config_value(key: str, raw_value: str) -> Any:
    """Parse and validate a string CLI value against DEFAULT_PROJECT_CONFIG rules."""
    if key not in DEFAULT_PROJECT_CONFIG:
        valid = ", ".join(sorted(DEFAULT_PROJECT_CONFIG))
        raise ValueError(f"Unknown config key '{key}'. Valid keys: {valid}")
    default_val = DEFAULT_PROJECT_CONFIG[key]
    if isinstance(default_val, bool):
        norm = raw_value.strip().lower()
        if norm in ("1", "true", "yes", "on"):
            return validate_config_entry(key, True)
        if norm in ("0", "false", "no", "off"):
            return validate_config_entry(key, False)
        raise ValueError(f"Key '{key}' requires a boolean (true/false).")
    if isinstance(default_val, int):
        norm = raw_value.strip().lower()
        if key == "max_iterations" and norm in ("unlimited", "dynamic", "inf", "none"):
            return 0
        try:
            val = int(raw_value)
        except ValueError as exc:
            raise ValueError(f"Key '{key}' requires an integer.") from exc
        return validate_config_entry(key, val)
    if isinstance(default_val, list):
        items = [part.strip().lower() for part in raw_value.split(",") if part.strip()]
        return validate_config_entry(key, items)
    return validate_config_entry(key, raw_value)


def load_project_config(workflow_dir: Path) -> dict[str, Any]:
    """Load per-project .workflow/config.json merged and validated with defaults."""
    cfg_path = workflow_dir / "config.json"
    if not cfg_path.exists():
        return dict(DEFAULT_PROJECT_CONFIG)
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        append_log("config", f"Failed to parse {cfg_path}: {exc}; using defaults.")
        return dict(DEFAULT_PROJECT_CONFIG)
    return validate_config_dict(raw, strict=False)


def _validate_role_dict(raw: Any, default_cli: str) -> dict[str, str]:
    """Validate and sanitize a Developer or Reviewer role config (never stores secrets)."""
    base = {
        "cli": default_cli,
        "executable": "",
        "model": "",
        "reasoning_effort": "",
    }
    if not isinstance(raw, dict):
        return base

    for k in raw:
        if str(k).lower() in _FORBIDDEN_SECRET_KEYS:
            raise ValueError(f"Credentials or secret field '{k}' cannot be stored in A2A config.")

    cli_val = str(raw.get("cli", default_cli)).strip().lower()
    if cli_val in providers.list_provider_ids():
        base["cli"] = cli_val
    else:
        append_log("config", f"Unknown CLI '{cli_val}'; falling back to '{default_cli}'.")

    for field in ("executable", "model"):
        val = raw.get(field, "")
        if isinstance(val, str):
            base[field] = val.strip()
    eff = raw.get("reasoning_effort", "")
    if isinstance(eff, str):
        base["reasoning_effort"] = eff.strip().lower()
    return base


def load_a2a_settings(settings_path: Path | None = None) -> dict[str, Any]:
    """Load persistent global multi-CLI A2A settings, migrating smoothly from defaults."""
    target = settings_path or A2A_SETTINGS_PATH
    defaults = {
        "version": 2,
        "developer": dict(DEFAULT_A2A_SETTINGS["developer"]),
        "reviewer": dict(DEFAULT_A2A_SETTINGS["reviewer"]),
    }
    if not target.exists():
        return defaults
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        append_log("config", f"Failed to parse {target}: {exc}; using defaults.")
        return defaults
    if not isinstance(raw, dict):
        return defaults
    try:
        dev = _validate_role_dict(raw.get("developer"), "agy")
        rev = _validate_role_dict(raw.get("reviewer"), "codex")
    except ValueError as exc:
        append_log("config", f"Sanitized invalid A2A config: {exc}")
        return defaults
    return {"version": 2, "developer": dev, "reviewer": rev}


def save_a2a_settings(
    settings: dict[str, Any], settings_path: Path | None = None
) -> dict[str, Any]:
    """Validate and atomically save multi-CLI A2A settings (never stores credentials)."""
    if not isinstance(settings, dict):
        raise ValueError("A2A settings must be an object.")
    dev = _validate_role_dict(settings.get("developer"), "agy")
    rev = _validate_role_dict(settings.get("reviewer"), "codex")
    clean = {"version": 2, "developer": dev, "reviewer": rev}
    target = settings_path or A2A_SETTINGS_PATH
    atomic_write_json(target, clean, indent=2)
    return clean


def resolve_role_runtime(
    role_name: str,
    settings: dict[str, Any] | None = None,
) -> tuple[providers.CLIAdapter, str, dict[str, str]]:
    """Resolve the configured CLI adapter and executable path for 'developer' or 'reviewer'."""
    cfg = settings if settings is not None else load_a2a_settings()
    role_cfg = cfg.get(role_name) or {}
    default_cli = "agy" if role_name == "developer" else "codex"
    cli_id = str(role_cfg.get("cli") or default_cli).strip().lower()
    adapter = providers.get_adapter(cli_id)
    exe = adapter.resolve_executable(str(role_cfg.get("executable") or ""))
    if not exe:
        raise FileNotFoundError(
            f"Configured {role_name} CLI '{adapter.display_name}' was not found. "
            "Run 'a2a on' or 'a2a configure' to choose an installed CLI."
        )
    return adapter, exe, {
        "cli": cli_id,
        "executable": exe,
        "model": str(role_cfg.get("model") or ""),
        "reasoning_effort": str(role_cfg.get("reasoning_effort") or ""),
    }


def iter_project_files(project_root: Path) -> list[Path]:
    """Walk project files fast while skipping build, venv, home noise, and huge uninitialized subtrees."""
    files: list[Path] = []
    try:
        resolved_root = Path(project_root).resolve()
    except OSError:
        resolved_root = Path(project_root)
    home_dir = Path.home().resolve()
    is_home = resolved_root == home_dir
    is_parent_dropzone = resolved_root == (home_dir / "Downloads").resolve()
    is_git_repo = (resolved_root / ".git").exists()
    cap_files = MAX_NON_REPO_SCAN_FILES if (is_home or is_parent_dropzone or not is_git_repo) else 10000

    for root, dirs, filenames in os.walk(project_root, followlinks=False):
        root_path = Path(root)
        next_dirs: list[str] = []
        for d in sorted(dirs):
            if d in SKIP_SCAN_DIRS:
                continue
            if is_home and root_path.resolve() == resolved_root and (
                d in HOME_PROFILE_NOISE_DIRS or d.startswith(".")
            ):
                continue
            # Avoid crawling unrelated nested repositories inside broad folders like Downloads.
            if (is_home or is_parent_dropzone) and root_path != resolved_root and (root_path / d / ".git").exists():
                continue
            next_dirs.append(d)
        dirs[:] = next_dirs
        for name in sorted(filenames):
            p = root_path / name
            if p.suffix.lower() in SKIP_SNAPSHOT_ARCHIVE_EXTS:
                continue
            files.append(p)
            if len(files) >= cap_files:
                return files
    return files


def compute_file_snapshot(project_root: Path) -> dict[str, str]:
    """Capture {rel_path: sha256_hex} for application files outside .workflow/ safely and fast."""
    if is_unsafe_project_root(project_root):
        return {}
    snap: dict[str, str] = {}
    for path in iter_project_files(project_root):
        try:
            st = path.stat()
            if st.st_size > MAX_SNAPSHOT_FILE_BYTES:
                continue
            rel = path.relative_to(project_root).as_posix()
            snap[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return snap


def diff_file_snapshots(
    prev: dict[str, Any], curr: dict[str, str]
) -> dict[str, list[str]]:
    """Return sorted added, modified, and deleted relative paths between snapshots."""
    added = sorted(rel for rel in curr if rel not in prev)
    modified = sorted(rel for rel, digest in curr.items() if rel in prev and prev.get(rel) != digest)
    deleted = sorted(rel for rel in prev if rel not in curr)
    return {"added": added, "modified": modified, "deleted": deleted}


def has_dev_session_changes(
    project_root: Path, workflow_dir: Path
) -> tuple[bool, list[str], dict[str, Any]]:
    """Return (has_changes, changed_files, session_info) for an active `a2a dev` session."""
    session_path = workflow_dir / ".dev_session.json"
    if not session_path.exists():
        return False, [], {}
    try:
        info = json.loads(session_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return False, [], {}
    if not isinstance(info, dict) or not info.get("active"):
        return False, [], {}
    baseline = info.get("baseline_snapshot")
    if not isinstance(baseline, dict):
        baseline = {}
    diff = diff_file_snapshots(baseline, compute_file_snapshot(project_root))
    changed = sorted(set(diff["added"] + diff["modified"]))
    return bool(changed), changed, info


def ensure_requirement_for_dev_session(
    project_root: Path,
    workflow_dir: Path,
    prompt_hint: str = "",
    assistant_hint: str = "",
    changed_files: list[str] | None = None,
) -> Path:
    """Create a minimal .workflow/requirement.md from interactive session context if missing."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    req_path = workflow_dir / "requirement.md"
    if req_path.exists():
        return req_path

    schema_path = workflow_dir / "audit_schema.json"
    if not schema_path.exists():
        atomic_write_json(schema_path, DEFAULT_AUDIT_SCHEMA, indent=2)

    files = changed_files or sorted(compute_file_snapshot(project_root).keys())
    file_bullets = "\n".join(f"- `{f}`" for f in files[:25]) or "- (workspace files)"
    summary_text = (prompt_hint or assistant_hint or "").strip()
    if len(summary_text) > 1200:
        summary_text = summary_text[:1200].rstrip() + "..."
    context_block = summary_text or "Interactive A2A development session changes."

    content = (
        "# Project Requirements (Auto-Captured from Interactive A2A Session)\n\n"
        "## Overview\n\n"
        f"{context_block}\n\n"
        "## Generated / Modified Files\n\n"
        f"{file_bullets}\n\n"
        "## Verification Expectations\n\n"
        "- Verify all implemented functionality works end-to-end without runtime or syntax errors.\n"
        "- Verify interactive controls (buttons, forms, validation, navigation) work properly.\n"
        "- Report only real bugs, broken flows, security issues, or missing core functionality (do not reject for cosmetic style/color/contrast opinions).\n"
    )
    atomic_write_text(req_path, content)
    return req_path


def get_file_changes(project_root: Path, workflow_dir: Path) -> dict[str, list[str]]:
    """Return added, modified, and deleted files since .last_reviewed_snapshot.json."""
    empty = {"added": [], "modified": [], "deleted": []}
    snap_path = workflow_dir / ".last_reviewed_snapshot.json"
    if not snap_path.exists():
        return empty
    try:
        prev = json.loads(snap_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(prev, dict):
        return empty
    return diff_file_snapshots(prev, compute_file_snapshot(project_root))


def get_changed_files(project_root: Path, workflow_dir: Path) -> list[str]:
    """Return relative paths added, modified, or deleted since the last snapshot."""
    changes = get_file_changes(project_root, workflow_dir)
    return sorted(set(changes["added"] + changes["modified"] + changes["deleted"]))


def verify_source_unmodified(
    project_root: Path, pre_snapshot: dict[str, str]
) -> list[dict[str, Any]]:
    """Ensure Codex did not add, modify, or delete any application source files."""
    curr = compute_file_snapshot(project_root)
    changes = diff_file_snapshots(pre_snapshot, curr)
    violations: list[dict[str, Any]] = []
    for rel in changes["modified"]:
        violations.append(
            {
                "severity": "critical",
                "file": rel,
                "line": None,
                "description": (
                    f"Codex permission violation: application file '{rel}' was modified during review. "
                    "Only '.workflow/generated_tests/' may be written."
                ),
                "suggested_fix": "Restore the application file and keep Codex writes strictly inside '.workflow/generated_tests/'.",
            }
        )
    for rel in changes["added"]:
        violations.append(
            {
                "severity": "critical",
                "file": rel,
                "line": None,
                "description": (
                    f"Codex permission violation: unexpected file '{rel}' was created outside '.workflow/generated_tests/'."
                ),
                "suggested_fix": "Move generated tests into '.workflow/generated_tests/' and remove extra files.",
            }
        )
    for rel in changes["deleted"]:
        violations.append(
            {
                "severity": "critical",
                "file": rel,
                "line": None,
                "description": f"Codex permission violation: application file '{rel}' was deleted during review.",
                "suggested_fix": "Restore the deleted application file.",
            }
        )
    return violations


def save_file_snapshot(project_root: Path, workflow_dir: Path) -> None:
    """Persist the current workspace file snapshot for the next iteration."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    snap_path = workflow_dir / ".last_reviewed_snapshot.json"
    atomic_write_json(snap_path, compute_file_snapshot(project_root))


def _external_backup_dir(project_root: Path, request_id: str | None = None) -> Path:
    """Resolve tamper-resistant backup directory strictly OUTSIDE project_root."""
    proj_hash = hashlib.sha256(str(project_root.resolve()).lower().encode("utf-8")).hexdigest()[:16]
    req_tag = re.sub(r"[^A-Za-z0-9._-]", "_", str(request_id or "active").strip()) or "active"
    primary = CONFIG_DIR / "review_backups" / proj_hash / req_tag
    try:
        primary.parent.mkdir(parents=True, exist_ok=True)
        return primary
    except OSError:
        return Path(tempfile.gettempdir()) / "a2a_review_backups" / proj_hash / req_tag


def backup_pre_review_files(
    project_root: Path,
    workflow_dir: Path,
    snapshot: dict[str, str],
    request_id: str | None = None,
) -> Path:
    """Create protected pre-review backup + snapshot outside project_root so Reviewers cannot tamper."""
    if not isinstance(snapshot, dict):
        raise ValueError("Pre-review snapshot must be a valid dict.")
    backup_dir = _external_backup_dir(project_root, request_id=request_id)
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)
    files_dir = backup_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(backup_dir / "_snapshot.json", snapshot)

    for rel in snapshot:
        src = project_root / rel
        if not src.exists() or not src.is_file():
            continue
        try:
            if src.stat().st_size > MAX_BACKUP_FILE_BYTES:
                continue
            dst = files_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        except OSError:
            continue
    return backup_dir


def restore_source_violations(
    project_root: Path,
    workflow_dir: Path,
    pre_snapshot: dict[str, str] | None,
    request_id: str | None = None,
) -> list[dict[str, Any]]:
    """Verify snapshot integrity, detect unauthorized edits, and restore from protected external backup."""
    backup_dir = _external_backup_dir(project_root, request_id=request_id)
    ext_snap_file = backup_dir / "_snapshot.json"
    authoritative_snapshot: dict[str, str] | None = None

    if ext_snap_file.exists():
        try:
            loaded = json.loads(ext_snap_file.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                authoritative_snapshot = {str(k): str(v) for k, v in loaded.items()}
        except (OSError, json.JSONDecodeError):
            authoritative_snapshot = None

    if not isinstance(pre_snapshot, dict):
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        return [
            {
                "severity": "critical",
                "file": ".workflow/audit_report.json",
                "line": None,
                "description": "Pre-review snapshot was missing or corrupted (possible tampering).",
                "suggested_fix": "Re-run review cleanly with valid host snapshot.",
            }
        ]

    if authoritative_snapshot is not None and authoritative_snapshot != pre_snapshot:
        effective_snap = authoritative_snapshot
    else:
        effective_snap = pre_snapshot

    violations = verify_source_unmodified(project_root, effective_snap)
    if authoritative_snapshot is not None and authoritative_snapshot != pre_snapshot:
        violations.append(
            {
                "severity": "critical",
                "file": ".workflow/.pre_review_snapshot.json",
                "line": None,
                "description": "Local .workflow/.pre_review_snapshot.json diverged from host-protected snapshot.",
                "suggested_fix": "Do not modify review snapshots inside .workflow/.",
            }
        )

    files_dir = backup_dir / "files"
    legacy_bak = workflow_dir / ".pre_review_backup"
    src_bak_root = files_dir if files_dir.exists() else (legacy_bak if legacy_bak.exists() else None)
    if violations and src_bak_root is not None:
        curr = compute_file_snapshot(project_root)
        changes = diff_file_snapshots(effective_snap, curr)
        for rel in changes["added"]:
            try:
                (project_root / rel).unlink(missing_ok=True)
            except OSError:
                pass
        for rel in changes["modified"] + changes["deleted"]:
            bak = src_bak_root / rel
            if bak.exists() and bak.is_file():
                try:
                    dst = project_root / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(bak, dst)
                except OSError:
                    pass
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)
    if legacy_bak.exists():
        shutil.rmtree(legacy_bak, ignore_errors=True)
    return violations


JSONC_SKIP_NAMES = {"argv.json", "tsconfig.json", "jsconfig.json"}


def run_preflight_checks(
    project_root: Path,
    only_files: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Run zero-quota local syntax checks on Python and JSON files."""
    issues: list[dict[str, Any]] = []
    for path in iter_project_files(project_root):
        rel = path.relative_to(project_root).as_posix()
        if only_files is not None and rel not in only_files:
            continue
        suffix = path.suffix.lower()
        if suffix == ".py":
            try:
                source = path.read_text(encoding="utf-8-sig")
                ast.parse(source, filename=str(path))
            except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                lineno = getattr(exc, "lineno", None)
                msg = getattr(exc, "msg", str(exc))
                issues.append(
                    {
                        "severity": "critical",
                        "file": rel,
                        "line": lineno if isinstance(lineno, int) else None,
                        "description": f"Python syntax error (caught by 0-quota preflight): {msg}",
                        "suggested_fix": "Fix the Python syntax error before Codex review.",
                    }
                )
        elif suffix == ".json":
            if path.name.lower() in JSONC_SKIP_NAMES:
                continue
            try:
                if path.stat().st_size <= 512_000:
                    json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                issues.append(
                    {
                        "severity": "high",
                        "file": rel,
                        "line": getattr(exc, "lineno", None),
                        "description": f"Invalid JSON syntax (caught by 0-quota preflight): {exc}",
                        "suggested_fix": "Fix the malformed JSON syntax.",
                    }
                )
    return issues


def build_codex_prompt(
    project_root: Path,
    workflow_dir: Path,
    iteration: int,
    config: dict[str, Any],
    interactive: bool = False,
) -> str:
    """Build a context-aware Codex prompt with diff scoping and profile guidance."""
    parts: list[str] = []
    has_prev_review = (workflow_dir / ".last_reviewed_snapshot.json").exists()
    if iteration > 1 or has_prev_review:
        if iteration > 1:
            parts.append(f"Iteration {iteration} re-review after Developer fixes.")
        else:
            parts.append("Incremental review of updated features against '.workflow/requirement.md'.")
        if config.get("diff_scoped", True):
            changes = get_file_changes(project_root, workflow_dir)
            summary_parts: list[str] = []
            for label, key in (
                ("added", "added"),
                ("modified", "modified"),
                ("deleted", "deleted"),
            ):
                items = changes[key]
                if items:
                    listed = ", ".join(items[:10])
                    extra = f" (+{len(items) - 10} more)" if len(items) > 10 else ""
                    summary_parts.append(f"{label}: {listed}{extra}")
            if summary_parts:
                parts.append(
                    f"Focus audit and new test generation on updated requirements and changed files ({'; '.join(summary_parts)}), "
                    "and run existing tests to verify no regressions."
                )

    parts.append(
        "Read '.workflow/requirement.md' and independently audit all application code "
        "in the current directory against every requirement for functional correctness, "
        "runtime errors, broken buttons/interactions/handlers, security issues, and real bugs."
    )
    parts.append(
        "Do NOT reject or create blocking issues for subjective cosmetic/UI nitpicks "
        "(such as color shades, contrast ratios, fonts, or spacing preferences); "
        "only report real functional, behavioral, or security defects as critical/high/medium, "
        "and keep any optional cosmetic notes as 'low' (non-blocking)."
    )
    parts.append(
        "Generate test cases from '.workflow/requirement.md' and save them ONLY under "
        "'.workflow/generated_tests/' (keep generated tests separate from application source code). "
        "Update or remove any obsolete pre-fix assertions in '.workflow/generated_tests/' that contradict current requirements so stale tests do not block approval. "
        "Do NOT modify any application source files."
    )
    test_cmd = str(config.get("test_command", "")).strip()
    if test_cmd:
        parts.append(
            f"Execute both existing tests (`{test_cmd}`) and the newly generated tests in "
            "'.workflow/generated_tests/' (use `python -B` / `PYTHONDONTWRITEBYTECODE=1`)."
        )
    else:
        parts.append(
            "Execute both any existing project tests and the newly generated tests in "
            "'.workflow/generated_tests/' (use `python -B ...` or `PYTHONDONTWRITEBYTECODE=1`) "
            "and report all bugs, security issues, and test failures."
        )

    parts.append(
        "For browser/UI or E2E tests, run headlessly with explicit short timeouts and ALWAYS stop any "
        "temporary dev server or browser process before finishing. "
        "Report combined results for ALL tests you ran in 'tests_run' (never omit failing browser tests "
        "or report 'approved' when required tests failed or could not run). "
        "If a required browser runtime or display is unavailable headlessly, use verdict 'needs_user_input' "
        "and explain what is missing instead of approving."
    )

    profile = str(config.get("reviewer_profile", "default")).lower()
    if PROFILE_INSTRUCTIONS.get(profile):
        parts.append(PROFILE_INSTRUCTIONS[profile])

    parts.append(
        "Use verdict 'needs_user_input' only if requirements are ambiguous and require user clarification."
    )
    if interactive:
        parts.append(
            'End with a JSON code block: {"verdict":"approved"|"changes_requested"|"needs_user_input",'
            '"summary":"...","tests_run":{"command":"...","exit_code":0,"executed":0,"passed":0,"failed":0,"notes":"..."},'
            '"issues":[{"severity":"critical"|"high"|"medium"|"low","file":"...","line":1,'
            '"description":"...","suggested_fix":"..."}]}'
        )
    else:
        parts.append("Output only the structured audit report.")
    return " ".join(parts)


def write_review_task_prompt(
    project_root: Path,
    workflow_dir: Path,
    iteration: int,
    config: dict[str, Any],
    interactive: bool = True,
) -> Path:
    """Write the current review instructions to .workflow/.review_task_prompt.md to avoid shell quoting limits."""
    ensure_workflow_files(workflow_dir)
    prompt_body = build_codex_prompt(
        project_root, workflow_dir, iteration, config, interactive=interactive
    )
    content = (
        f"# A2A Review Task (Iteration {iteration})\n\n"
        f"{prompt_body}\n\n"
        "IMPORTANT: Also write the complete validated JSON audit report directly to "
        "`.workflow/audit_report.json` before ending your turn.\n"
    )
    target = workflow_dir / ".review_task_prompt.md"
    atomic_write_text(target, content)
    return target


def write_dev_feedback_prompt(
    workflow_dir: Path,
    reviewer_label: str,
    iteration: int,
    verdict: str,
    summary: str,
    issue_count: int = 0,
    repeated_count: int = 0,
) -> Path:
    """Write actionable Reviewer feedback for the Developer session into .workflow/.dev_feedback_prompt.md."""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    target = workflow_dir / ".dev_feedback_prompt.md"
    repeat_line = (
        f"\nWarning: {repeated_count} issue(s) repeated from the previous iteration—fix the root cause directly.\n"
        if repeated_count > 0
        else ""
    )
    content = (
        f"# Reviewer Feedback ({reviewer_label}, Iteration {iteration})\n\n"
        f"- **Verdict:** {verdict}\n"
        f"- **Blocking Issues:** {issue_count}\n"
        f"- **Summary:** {summary}\n"
        f"{repeat_line}\n"
        "## Instructions\n"
        "1. Read `.workflow/audit.md` and `.workflow/audit_report.json`.\n"
        "2. Fix every blocking issue in application code and required project config/docs/lockfiles while preserving all requirements in `.workflow/requirement.md`.\n"
        "3. You may run necessary non-destructive setup/dependency commands (e.g., `npm install`, `pip install`) when requested by the Reviewer; ask user permission before dangerous/destructive commands. "
        "Do NOT create test files or run tests/linters/manual smoke checks yourself—the Reviewer handles ALL testing and verification.\n"
    )
    atomic_write_text(target, content)
    return target


def extract_assistant_text_from_transcript(transcript_path: str | Path | None) -> str:
    """Extract the latest assistant text from JSON/JSONL CLI transcripts (Copilot events.jsonl, etc.)."""
    if not transcript_path:
        return ""
    path = Path(str(transcript_path))
    if not path.exists() or not path.is_file():
        return ""
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""

    latest_texts: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            ev = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = ev.get("type")
        if ev_type == "assistant.message" and isinstance(ev.get("data"), dict):
            txt = str(ev["data"].get("content") or "").strip()
            if txt:
                latest_texts.append(txt)
        elif ev_type == "assistant" and isinstance(ev.get("message"), dict):
            chunks: list[str] = []
            for item in ev["message"].get("content") or []:
                if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                    chunks.append(str(item["text"]).strip())
            if chunks:
                latest_texts.append("\n".join(chunks))
        elif isinstance(ev.get("last_assistant_message"), str) and ev["last_assistant_message"].strip():
            latest_texts.append(ev["last_assistant_message"].strip())
        elif isinstance(ev.get("prompt_response"), str) and ev["prompt_response"].strip():
            latest_texts.append(ev["prompt_response"].strip())
        elif isinstance(ev.get("response"), str) and ev["response"].strip():
            latest_texts.append(ev["response"].strip())

    if latest_texts:
        return latest_texts[-1]
    return raw[-16000:] if len(raw) > 16000 else raw


def has_valid_test_evidence(tests_run: Any) -> tuple[bool, str]:
    """Verify actual test execution evidence (command, exit_code == 0, executed > 0, passed > 0, failed == 0)."""
    if not isinstance(tests_run, dict):
        return False, "Missing tests_run evidence."
    cmd = str(tests_run.get("command", "")).strip()
    if not cmd or cmd.lower() in ("unspecified", "none", "n/a", "interactive review"):
        return False, "No test command was executed."
    exit_code = tests_run.get("exit_code")
    executed = tests_run.get("executed")
    passed = tests_run.get("passed")
    failed = tests_run.get("failed")
    for name, val in (
        ("exit_code", exit_code),
        ("executed", executed),
        ("passed", passed),
        ("failed", failed),
    ):
        if isinstance(val, bool) or not isinstance(val, int):
            return False, f"tests_run.{name} must be an integer."
    skipped_val = tests_run.get("skipped", 0)
    if isinstance(skipped_val, bool) or not isinstance(skipped_val, int) or skipped_val < 0:
        return False, "tests_run.skipped must be a non-negative integer."
    if exit_code != 0:
        return False, f"Test command exited with non-zero code {exit_code}."
    if executed <= 0:
        return False, "No tests were executed (tests_run.executed must be > 0)."
    if failed > 0:
        return False, f"{failed} test(s) failed."
    if passed <= 0:
        return False, "No passing tests recorded (tests_run.passed must be > 0)."
    if passed + failed + skipped_val != executed:
        return False, "passed + failed + skipped must equal executed test count."
    return True, ""


def run_host_test_verification(
    project_root: Path,
    workflow_dir: Path,
    test_command: str,
    timeout: int = 120,
    request_id: str | None = None,
) -> dict[str, Any] | None:
    """Independently run configured host test_command to verify Reviewer's passing claim."""
    cmd_str = (test_command or "").strip()
    if not cmd_str:
        return None
    env = os.environ.copy()
    env["A2A_SKIP_STOP_HOOK"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.time()
    try:
        proc = subprocess.run(
            cmd_str,
            cwd=str(project_root),
            env=env,
            shell=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(10, int(timeout)),
            check=False,
        )
        duration = round(time.time() - started, 2)
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-600:]
        result = {
            "command": cmd_str,
            "exit_code": int(proc.returncode),
            "duration_sec": duration,
            "request_id": request_id or "",
            "output_tail": tail,
        }
        atomic_write_json(workflow_dir / ".host_test_evidence.json", result)
        return result
    except subprocess.TimeoutExpired:
        return {
            "command": cmd_str,
            "exit_code": 124,
            "duration_sec": float(timeout),
            "request_id": request_id or "",
            "output_tail": f"Host verification command timed out after {timeout}s.",
        }


def apply_severity_gate(
    audit: dict[str, Any], block_on: list[str]
) -> tuple[str, int, int]:
    """Enforce approval criteria: require valid test evidence and zero blocking issues."""
    raw_verdict = audit.get("verdict", "changes_requested")
    issues = audit.setdefault("issues", [])
    tests_run = audit.get("tests_run") or {}

    allowed = {s.lower() for s in block_on}
    blocking = sum(
        1 for item in issues if str(item.get("severity", "medium")).lower() in allowed
    )
    warnings = len(issues) - blocking

    if raw_verdict == "needs_user_input":
        return "needs_user_input", blocking, warnings

    tests_ok, test_reason = has_valid_test_evidence(tests_run)

    if raw_verdict == "approved":
        if not tests_ok:
            issues.append(
                {
                    "severity": "high",
                    "file": ".workflow/audit_report.json",
                    "line": None,
                    "description": f"Approval blocked by coordinator: {test_reason}",
                    "suggested_fix": "Execute both existing and generated tests and report valid test evidence.",
                }
            )
            audit["verdict"] = "changes_requested"
            return "changes_requested", blocking + 1, warnings
        if blocking > 0:
            audit["verdict"] = "changes_requested"
            return "changes_requested", blocking, warnings

    if raw_verdict == "changes_requested" and issues and blocking == 0:
        if not tests_ok:
            issues.append(
                {
                    "severity": "high",
                    "file": ".workflow/audit_report.json",
                    "line": None,
                    "description": f"Approval blocked by coordinator: {test_reason}",
                    "suggested_fix": "Execute both existing and generated tests and report valid test evidence.",
                }
            )
            return "changes_requested", blocking + 1, warnings
        audit["verdict"] = "approved"
        audit["summary"] = (
            f"{audit.get('summary', '').rstrip()} "
            f"(Auto-approved: {warnings} non-blocking low-severity note(s) only.)"
        ).strip()
        return "approved", 0, warnings
    return raw_verdict, blocking, warnings


def _issue_key(issue: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(issue.get("severity", "")).lower(),
        str(issue.get("file", "")),
        str(issue.get("description", ""))[:100].strip(),
    )


def analyze_iteration_delta(
    workflow_dir: Path, iteration: int, audit: dict[str, Any]
) -> dict[str, int]:
    """Detect repeated issues across consecutive iterations."""
    if iteration <= 1:
        return {"repeated": 0, "resolved": 0}
    prev_path = workflow_dir / "history" / f"audit_iter_{iteration - 1}.json"
    if not prev_path.exists():
        return {"repeated": 0, "resolved": 0}
    try:
        prev = json.loads(prev_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {"repeated": 0, "resolved": 0}

    prev_keys = {_issue_key(i) for i in prev.get("issues") or []}
    curr_keys = {_issue_key(i) for i in audit.get("issues") or []}
    return {
        "repeated": len(prev_keys & curr_keys),
        "resolved": len(prev_keys - curr_keys),
    }


def record_stats(
    project_root: Path,
    iteration: int,
    verdict: str,
    blocking: int,
    warnings: int,
    duration_sec: float,
    source: str,
    mock: bool = False,
) -> None:
    """Append a lightweight telemetry entry to ~/.gemini/config/a2a_stats.jsonl."""
    try:
        STATS_PATH.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "project": project_root.name,
            "cwd": str(project_root),
            "iteration": iteration,
            "verdict": verdict,
            "blocking_issues": blocking,
            "warning_issues": warnings,
            "duration_sec": round(duration_sec, 2),
            "source": source,
            "mock": mock,
        }
        with STATS_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def finalize_audit_outputs(
    project_root: Path,
    workflow_dir: Path,
    audit: dict[str, Any],
    iteration: int,
    duration_sec: float,
    source: str,
    mock: bool = False,
    pre_review_snapshot: dict[str, str] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Verify source integrity, host test_command, severity gate, delta, and write outputs under lock."""
    with workflow_lock(workflow_dir):
        if pre_review_snapshot is not None:
            violations = restore_source_violations(
                project_root, workflow_dir, pre_review_snapshot, request_id=request_id
            )
            if violations:
                audit.setdefault("issues", []).extend(violations)
                audit["verdict"] = "changes_requested"

        cfg = load_project_config(workflow_dir)
        host_cmd = str(cfg.get("test_command") or "").strip()
        if not mock and host_cmd and audit.get("verdict") == "approved":
            host_res = run_host_test_verification(
                project_root,
                workflow_dir,
                host_cmd,
                timeout=min(300, int(cfg.get("timeout") or 120)),
                request_id=request_id,
            )
            if host_res is not None:
                audit.setdefault("tests_run", {})["host_verified"] = host_res
                if host_res["exit_code"] != 0:
                    audit["verdict"] = "changes_requested"
                    audit.setdefault("issues", []).append(
                        {
                            "severity": "critical",
                            "file": ".workflow/config.json",
                            "line": None,
                            "description": (
                                f"Host test_command '{host_cmd}' exited with code {host_res['exit_code']}."
                            ),
                            "suggested_fix": host_res["output_tail"] or "Fix failing test_command.",
                        }
                    )

        effective_verdict, blocking, warnings = apply_severity_gate(
            audit, cfg.get("block_on_severities", ["critical", "high", "medium"])
        )
        delta = analyze_iteration_delta(workflow_dir, iteration, audit)

        audit["iteration"] = int(iteration)
        if request_id:
            audit["request_id"] = request_id
        atomic_write_json(workflow_dir / "audit_report.json", audit, indent=2)
        md_text = render_audit_markdown(audit, iteration, delta=delta)
        atomic_write_text(workflow_dir / "audit.md", md_text)

        hist_dir = workflow_dir / "history"
        hist_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(hist_dir / f"audit_iter_{iteration}.json", audit, indent=2)
        atomic_write_text(hist_dir / f"audit_iter_{iteration}.md", md_text)

        save_file_snapshot(project_root, workflow_dir)
        record_stats(
            project_root,
            iteration,
            effective_verdict,
            blocking,
            warnings,
            duration_sec,
            source,
            mock=mock,
        )

        return {
            "verdict": effective_verdict,
            "issue_count": blocking,
            "warning_count": warnings,
            "repeated_count": delta["repeated"],
            "resolved_count": delta["resolved"],
        }


def validate_audit_report(data: Any) -> dict[str, Any]:
    """Strict shared validator for audit reports from both watcher and VS Code bridge."""
    if not isinstance(data, dict):
        raise RuntimeError("Audit report JSON must be an object.")

    for key in ("verdict", "summary", "tests_run", "issues"):
        if key not in data:
            raise RuntimeError(f"Audit report missing required key: '{key}'.")

    if data["verdict"] not in ("approved", "changes_requested", "needs_user_input"):
        raise RuntimeError(f"Unexpected verdict '{data['verdict']}' in audit report.")

    if not isinstance(data["summary"], str) or not data["summary"].strip():
        raise RuntimeError("Audit report 'summary' must be a non-empty string.")

    tests_run = data["tests_run"]
    if not isinstance(tests_run, dict):
        raise RuntimeError("Audit report 'tests_run' must be an object.")
    for field in ("command", "exit_code", "executed", "passed", "failed", "notes"):
        if field not in tests_run:
            raise RuntimeError(f"Audit report 'tests_run' missing required key: '{field}'.")
    if not isinstance(tests_run["command"], str):
        raise RuntimeError("Audit report 'tests_run.command' must be a string.")
    if not isinstance(tests_run["notes"], str):
        raise RuntimeError("Audit report 'tests_run.notes' must be a string.")
    for int_field in ("exit_code", "executed", "passed", "failed"):
        val = tests_run[int_field]
        if isinstance(val, bool) or not isinstance(val, int):
            raise RuntimeError(f"Audit report 'tests_run.{int_field}' must be an integer.")
        if int_field != "exit_code" and val < 0:
            raise RuntimeError(f"Audit report 'tests_run.{int_field}' must be >= 0.")
    if "skipped" in tests_run:
        sk = tests_run["skipped"]
        if isinstance(sk, bool) or not isinstance(sk, int) or sk < 0:
            raise RuntimeError("Audit report 'tests_run.skipped' must be an integer >= 0.")

    issues = data["issues"]
    if not isinstance(issues, list):
        raise RuntimeError("Audit report 'issues' field must be a list.")
    for idx, issue in enumerate(issues):
        if not isinstance(issue, dict):
            raise RuntimeError(f"Audit report issue #{idx + 1} must be an object.")
        for req_key in ("severity", "file", "line", "description", "suggested_fix"):
            if req_key not in issue:
                raise RuntimeError(
                    f"Audit report issue #{idx + 1} missing required key: '{req_key}'."
                )
        if issue["severity"] not in ALLOWED_SEVERITIES:
            raise RuntimeError(
                f"Audit report issue #{idx + 1} has invalid severity '{issue['severity']}'."
            )
        if not isinstance(issue["file"], str):
            raise RuntimeError(f"Audit report issue #{idx + 1} 'file' must be a string.")
        line_val = issue["line"]
        if line_val is not None and (isinstance(line_val, bool) or not isinstance(line_val, int)):
            raise RuntimeError(
                f"Audit report issue #{idx + 1} 'line' must be an integer or null."
            )
        if not isinstance(issue["description"], str) or not isinstance(
            issue["suggested_fix"], str
        ):
            raise RuntimeError(
                f"Audit report issue #{idx + 1} 'description' and 'suggested_fix' must be strings."
            )

    return data


def extract_audit_from_text(text: str) -> dict[str, Any] | None:
    """Extract and strictly validate structured audit JSON from CLI stdout/assistant text."""
    if not text:
        return None
    stripped = text.strip()
    texts_to_scan: list[str] = [stripped]

    # Unwrap common CLI JSON wrappers (e.g., gemini/agy {"response": "..."} or NDJSON events)
    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            for key in ("response", "result", "text", "content", "last_assistant_message"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    texts_to_scan.insert(0, val.strip())
            part = obj.get("part")
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                texts_to_scan.insert(0, part["text"].strip())

    candidates: list[str] = []
    for chunk in texts_to_scan:
        candidates.append(chunk)
        fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", chunk, flags=re.DOTALL)
        candidates.extend(reversed(fenced))
        start = chunk.find("{")
        end = chunk.rfind("}")
        if start != -1 and end > start:
            candidates.append(chunk[start : end + 1])

    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        try:
            return validate_audit_report(data)
        except RuntimeError:
            continue
    return None


def load_and_validate_audit(
    report_path: Path, fallback_stdout: str = ""
) -> dict[str, Any]:
    """Parse and strictly validate audit_report.json, with stdout JSON fallback."""
    if report_path.exists():
        raw = report_path.read_text(encoding="utf-8-sig").strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Audit report is not valid JSON ({exc}): {raw[:300]}"
            ) from exc
        return validate_audit_report(data)

    if fallback_stdout:
        extracted = extract_audit_from_text(fallback_stdout)
        if extracted is not None:
            atomic_write_json(report_path, extracted, indent=2)
            return extracted

    raise RuntimeError(f"Audit report was not created at {report_path}.")


def is_approved_audit_current(project_root: Path, workflow_dir: Path) -> bool:
    """Return True if audit.md records PASSED (APPROVED) and no app file changed since it was written."""
    audit_md = workflow_dir / "audit.md"
    if not audit_md.exists():
        return False
    try:
        raw = audit_md.read_text(encoding="utf-8-sig")
        if "PASSED (APPROVED)" not in raw.upper():
            return False
        audit_mtime = audit_md.stat().st_mtime
        for proj_file in iter_project_files(project_root):
            try:
                if proj_file.stat().st_mtime > audit_mtime:
                    return False
            except OSError:
                continue
        for snap_path in (workflow_dir / ".final_approved", workflow_dir / ".last_reviewed_snapshot.json"):
            if not snap_path.exists():
                continue
            try:
                loaded = json.loads(snap_path.read_text(encoding="utf-8-sig"))
                saved_snap = loaded.get("snapshot") if snap_path.name == ".final_approved" and isinstance(loaded, dict) else loaded
                if isinstance(saved_snap, dict) and saved_snap:
                    if compute_file_snapshot(project_root) != saved_snap:
                        return False
            except (OSError, json.JSONDecodeError):
                continue
        return True
    except OSError:
        return False


def parse_audit_markdown_summary(audit_md_path: Path) -> dict[str, Any] | None:
    """Parse verdict, iteration, summary, and tests_run from .workflow/audit.md fallback."""
    if not audit_md_path.exists():
        return None
    try:
        raw = audit_md_path.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    if not raw.strip():
        return None
    iter_m = re.search(r"\(Iteration\s+(\d+)\)", raw, flags=re.IGNORECASE)
    verdict_m = re.search(r"^-\s+\*\*Verdict:\*\*\s*(.+)$", raw, flags=re.IGNORECASE | re.MULTILINE)
    summary_m = re.search(r"^-\s+\*\*Summary:\*\*\s*(.+)$", raw, flags=re.IGNORECASE | re.MULTILINE)
    tests_m = re.search(
        r"^-\s+\*\*Tests Run:\*\*\s*`([^`]*)`\s*\(exit_code:\s*([^,]+),\s*executed:\s*(\d+),\s*passed:\s*(\d+),\s*failed:\s*(\d+)\)",
        raw,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    verdict_raw = (verdict_m.group(1) if verdict_m else "").upper()
    if "APPROVED" in verdict_raw:
        verdict = "approved"
    elif "NEEDS USER INPUT" in verdict_raw:
        verdict = "needs_user_input"
    else:
        verdict = "changes_requested"
    payload: dict[str, Any] = {
        "iteration": int(iter_m.group(1)) if iter_m else 1,
        "verdict": verdict,
        "summary": summary_m.group(1).strip() if summary_m else "",
        "issues": [],
    }
    if tests_m:
        try:
            exit_code: int | None = int(tests_m.group(2).strip())
        except ValueError:
            exit_code = None
        payload["tests_run"] = {
            "command": tests_m.group(1),
            "exit_code": exit_code,
            "executed": int(tests_m.group(3)),
            "passed": int(tests_m.group(4)),
            "failed": int(tests_m.group(5)),
        }
    return payload


def render_audit_markdown(
    audit: dict[str, Any],
    iteration: int,
    delta: dict[str, int] | None = None,
    reviewer_label: str = "A2A",
) -> str:
    """Render a human-readable Markdown audit report from the JSON audit data."""
    verdict_map = {
        "approved": "PASSED (APPROVED)",
        "changes_requested": "CHANGES REQUESTED",
        "needs_user_input": "NEEDS USER INPUT",
    }
    verdict_label = verdict_map.get(audit["verdict"], "CHANGES REQUESTED")
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    tests_run = audit.get("tests_run") or {}
    lines = [
        f"# {reviewer_label} Audit Report (Iteration {iteration})",
        "",
        f"- **Verdict:** {verdict_label}",
        f"- **Timestamp:** {timestamp}",
        f"- **Summary:** {audit['summary']}",
    ]
    if tests_run.get("command"):
        lines.append(
            f"- **Tests Run:** `{tests_run.get('command')}` "
            f"(exit_code: {tests_run.get('exit_code', 'n/a')}, "
            f"executed: {tests_run.get('executed', 0)}, "
            f"passed: {tests_run.get('passed', 0)}, "
            f"failed: {tests_run.get('failed', 0)})"
        )
    if delta and iteration > 1:
        lines.append(
            f"- **Iteration Delta:** {delta.get('resolved', 0)} resolved, "
            f"{delta.get('repeated', 0)} repeated from iteration {iteration - 1}"
        )
    lines.extend(["", "## Issues"])
    issues = audit["issues"]
    if not issues:
        lines.append("- None. All requirements satisfied.")
    else:
        for idx, issue in enumerate(issues, start=1):
            loc = issue.get("file", "unknown")
            if issue.get("line") is not None:
                loc = f"{loc}:{issue['line']}"
            lines.extend(
                [
                    f"### {idx}. [{issue.get('severity', 'medium').upper()}] `{loc}`",
                    f"- **Description:** {issue.get('description', '')}",
                    f"- **Suggested Fix:** {issue.get('suggested_fix', '')}",
                    "",
                ]
            )
    return "\n".join(lines).rstrip() + "\n"


def generate_requirement_md(
    dev_bin: str,
    user_prompt: str,
    req_path: Path,
    workdir: Path,
    timeout: int,
    adapter: providers.CLIAdapter | None = None,
    model: str = "",
    reasoning_effort: str = "",
) -> None:
    """Use the configured Developer CLI to turn a prompt into .workflow/requirement.md."""
    active_adapter = adapter or providers.get_adapter("agy")
    banner(
        active_adapter.display_name,
        f"Generating {req_path.relative_to(workdir)} from your prompt...",
    )
    prompt = (
        "Convert the following user request into a clear, structured, testable "
        f"Markdown requirements document and write it to '{req_path.as_posix()}'. "
        "Include concrete functional requirements and test expectations. "
        "Do NOT write application code yet—only write the requirements file.\n\n"
        f"User request:\n{user_prompt}"
    )
    cmd = active_adapter.build_developer_cmd(
        dev_bin, prompt, model=model, reasoning_effort=reasoning_effort
    )
    run_cli(cmd, workdir, timeout, f"{active_adapter.display_name} (requirement generation)")
    if not req_path.exists() or not req_path.read_text(encoding="utf-8").strip():
        raise RuntimeError(
            f"{active_adapter.display_name} finished but {req_path} was not created or is empty."
        )


def run_developer_step(
    dev_bin: str,
    req_rel: str,
    audit_rel: str,
    workdir: Path,
    iteration: int,
    timeout: int,
    adapter: providers.CLIAdapter | None = None,
    model: str = "",
    reasoning_effort: str = "",
) -> None:
    """Invoke configured Developer CLI to build or fix application code only."""
    active_adapter = adapter or providers.get_adapter("agy")
    label = active_adapter.display_name
    if iteration == 1:
        banner(label, "Implementing application code from requirement.md...")
        prompt = (
            f"Read '{req_rel}' and implement all required application code and project config/docs "
            "in the current workspace. You may run necessary non-destructive setup/dependency commands (ask user permission before dangerous commands). "
            "Do NOT create test files or run any tests/linters/smoke checks yourself."
        )
    else:
        banner(
            label,
            f"Fixing reported issues from {audit_rel} (Iteration {iteration})...",
        )
        prompt = (
            f"Read '{req_rel}' and the reviewer's audit report in '{audit_rel}'. "
            "Fix every reported issue in application code and required project config/docs/lockfiles while keeping all "
            "requirements intact. You may run necessary non-destructive setup/dependency commands (ask user permission before dangerous commands). "
            "Do NOT create test files or run any tests/linters/smoke checks yourself."
        )

    cmd = active_adapter.build_developer_cmd(
        dev_bin, prompt, model=model, reasoning_effort=reasoning_effort
    )
    run_cli(cmd, workdir, timeout, f"{label} (iteration {iteration})")


def run_reviewer_step(
    rev_bin: str,
    req_rel: str,
    schema_rel: str,
    audit_json_rel: str,
    workdir: Path,
    iteration: int,
    timeout: int,
    adapter: providers.CLIAdapter | None = None,
    model: str = "",
    reasoning_effort: str = "",
    request_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Invoke configured Reviewer CLI to audit code and generate/run tests in .workflow/generated_tests/."""
    active_adapter = adapter or providers.get_adapter("codex")
    label = active_adapter.display_name
    banner("Coordinator", f"Task sent to {label} CLI for independent review...")
    banner(label, f"Reviewing workspace against {req_rel} (source read-only)...")

    workflow_dir = workdir / ".workflow"
    pre_snapshot = compute_file_snapshot(workdir)
    rev_req_id = request_id or f"coord-{iteration}-{uuid.uuid4().hex[:8]}"
    backup_pre_review_files(workdir, workflow_dir, pre_snapshot, request_id=rev_req_id)
    prompt = build_codex_prompt(
        workdir,
        workflow_dir,
        iteration,
        load_project_config(workflow_dir),
        interactive=False,
    )
    cmd = active_adapter.build_reviewer_cmd(
        rev_bin,
        prompt,
        model=model,
        reasoning_effort=reasoning_effort,
        schema_rel=schema_rel,
        audit_json_rel=audit_json_rel,
    )
    try:
        proc = run_cli(cmd, workdir, timeout, f"{label} (iteration {iteration})")
        return load_and_validate_audit(workdir / audit_json_rel, fallback_stdout=proc.stdout), pre_snapshot
    except BaseException:
        restore_source_violations(workdir, workflow_dir, pre_snapshot, request_id=rev_req_id)
        raise


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for coordinator.py."""
    parser = argparse.ArgumentParser(
        description="Automated agy (Developer) + Codex (Reviewer) workflow."
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        help="Natural-language development requirement (generates .workflow/requirement.md).",
    )
    parser.add_argument(
        "--requirement",
        type=Path,
        help="Path to an existing requirement Markdown file (skips requirement generation).",
    )
    parser.add_argument(
        "--workdir",
        type=Path,
        default=Path("."),
        help="Project root directory (default: current directory).",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=0,
        help="Maximum review-fix iterations (0 = dynamic/unlimited until approved; default: 0).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Per-CLI-call timeout in seconds (default: 300).",
    )
    parser.add_argument(
        "--start-iteration",
        type=int,
        default=1,
        help="Starting iteration number (used when resuming headless sessions; default: 1).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate binaries, paths, and settings without invoking CLIs.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point for the Developer-Reviewer coordinator loop."""
    args = parse_args(argv)

    if args.max_iterations < 0:
        print("Error: --max-iterations must be >= 0.", file=sys.stderr)
        return 1
    if not args.prompt and not args.requirement:
        print(
            "Error: Provide either a prompt string or --requirement <file>.",
            file=sys.stderr,
        )
        return 1

    workdir = args.workdir.resolve()
    workflow_dir = workdir / ".workflow"
    schema_path = ensure_workflow_files(workflow_dir)
    req_path = workflow_dir / "requirement.md"
    audit_json_path = workflow_dir / "audit_report.json"
    audit_md_path = workflow_dir / "audit.md"

    try:
        settings = load_a2a_settings()
        dev_adapter, dev_bin, dev_cfg = resolve_role_runtime("developer", settings)
        rev_adapter, rev_bin, rev_cfg = resolve_role_runtime("reviewer", settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        banner("Coordinator", "Dry run OK.")
        print(f"  workdir:        {workdir}")
        print(
            f"  developer CLI:  {dev_adapter.display_name} ({dev_bin}) "
            f"model={dev_cfg['model'] or 'default'} effort={dev_cfg['reasoning_effort'] or 'default'}"
        )
        print(
            f"  reviewer CLI:   {rev_adapter.display_name} ({rev_bin}) "
            f"model={rev_cfg['model'] or 'default'} effort={rev_cfg['reasoning_effort'] or 'default'}"
        )
        print(f"  schema:         {schema_path}")
        print(f"  max_iterations: {args.max_iterations}")
        print(f"  timeout:        {args.timeout}s")
        return 0

    req_rel = ".workflow/requirement.md"
    schema_rel = ".workflow/audit_schema.json"
    audit_json_rel = ".workflow/audit_report.json"

    iteration = max(1, int(getattr(args, "start_iteration", 1) or 1)) - 1
    active_role = "developer"
    try:
        if args.requirement:
            src_req = args.requirement.resolve()
            if not src_req.exists():
                raise FileNotFoundError(f"Requirement file not found: {src_req}")
            if src_req != req_path:
                req_path.write_text(
                    src_req.read_text(encoding="utf-8"), encoding="utf-8"
                )
            banner("Coordinator", f"Using requirement file: {req_path}")
        else:
            transition_session_state(
                workflow_dir,
                STATE_DEVELOPER_ACTIVE,
                iteration=iteration,
                active_role="developer",
                developer=dev_cfg,
                reviewer=rev_cfg,
            )
            generate_requirement_md(
                dev_bin,
                args.prompt,
                req_path,
                workdir,
                args.timeout,
                adapter=dev_adapter,
                model=dev_cfg["model"],
                reasoning_effort=dev_cfg["reasoning_effort"],
            )

        (workflow_dir / ".stop_requested").unlink(missing_ok=True)
        while args.max_iterations == 0 or iteration < args.max_iterations:
            iteration += 1
            iter_label = (
                f"{iteration}"
                if args.max_iterations == 0
                else f"{iteration} of {args.max_iterations}"
            )
            banner("Coordinator", f"=== Iteration {iter_label} ===")
            active_role = "developer"
            transition_session_state(
                workflow_dir,
                STATE_DEVELOPER_ACTIVE,
                iteration=iteration,
                active_role="developer",
                developer=dev_cfg,
                reviewer=rev_cfg,
            )
            snap_before_dev = compute_file_snapshot(workdir)
            run_developer_step(
                dev_bin,
                req_rel,
                audit_json_rel,
                workdir,
                iteration,
                args.timeout,
                adapter=dev_adapter,
                model=dev_cfg["model"],
                reasoning_effort=dev_cfg["reasoning_effort"],
            )
            snap_after_dev = compute_file_snapshot(workdir)
            if not snap_after_dev or (iteration > 1 and snap_after_dev == snap_before_dev):
                msg = "Developer made no application file changes; stopping loop to prevent wasted iterations."
                transition_session_state(
                    workflow_dir,
                    STATE_NEEDS_USER_INPUT,
                    iteration=iteration,
                    active_role="user",
                    error=msg,
                )
                banner("Coordinator", msg)
                return 2
            started = time.time()
            iter_req_id = f"coord-{iteration}-{uuid.uuid4().hex[:8]}"
            active_role = "reviewer"
            transition_session_state(
                workflow_dir,
                STATE_REVIEWER_ACTIVE,
                iteration=iteration,
                request_id=iter_req_id,
                active_role="reviewer",
                developer=dev_cfg,
                reviewer=rev_cfg,
            )
            audit, pre_snapshot = run_reviewer_step(
                rev_bin,
                req_rel,
                schema_rel,
                audit_json_rel,
                workdir,
                iteration,
                args.timeout,
                adapter=rev_adapter,
                model=rev_cfg["model"],
                reasoning_effort=rev_cfg["reasoning_effort"],
                request_id=iter_req_id,
            )

            summary = finalize_audit_outputs(
                project_root=workdir,
                workflow_dir=workflow_dir,
                audit=audit,
                iteration=iteration,
                duration_sec=time.time() - started,
                source="coordinator",
                mock=False,
                pre_review_snapshot=pre_snapshot,
                request_id=iter_req_id,
            )

            verdict = summary["verdict"]
            issue_count = summary["issue_count"]
            if verdict == "approved":
                transition_session_state(
                    workflow_dir,
                    STATE_APPROVED,
                    iteration=iteration,
                    request_id=iter_req_id,
                    active_role="user",
                )
                cleanup_approved_workflow(workdir, keep_final_approved=False)
                banner(
                    rev_adapter.display_name,
                    f"PASSED! Project meets all requirements (iteration {iteration}).",
                )
                print(f"Audit report saved to: {audit_md_path}")
                return 0

            if verdict == "needs_user_input":
                transition_session_state(
                    workflow_dir,
                    STATE_NEEDS_USER_INPUT,
                    iteration=iteration,
                    request_id=iter_req_id,
                    active_role="user",
                )
                banner(
                    rev_adapter.display_name,
                    f"NEEDS USER INPUT: clarify requirements in {audit_md_path}",
                )
                print(f"Audit report saved to: {audit_md_path}")
                return 2

            transition_session_state(
                workflow_dir,
                STATE_CHANGES_REQUESTED,
                iteration=iteration,
                request_id=iter_req_id,
                active_role="developer",
            )
            banner(
                rev_adapter.display_name,
                f"CHANGES REQUESTED ({issue_count} issue(s) found). See {audit_md_path}",
            )

        banner(
            "Coordinator",
            f"Reached max iterations ({args.max_iterations}) without approval.",
        )
        print(f"Latest audit report: {audit_md_path}")
        return 2

    except KeyboardInterrupt:
        interrupt_workflow(workdir, reason=f"Interrupted by user during {active_role} step (Iteration {max(1, iteration)}).")
        banner("Interrupted", f"Saved checkpoint at {active_role} (Iteration {max(1, iteration)}). Run 'a2a resume'.")
        return 130
    except Exception as exc:  # noqa: BLE001
        classified = classify_cli_failure(str(exc))
        err_kind = classified["kind"] if classified else "cli_error"
        interrupted_state = STATE_REVIEWER_ACTIVE if active_role == "reviewer" else STATE_DEVELOPER_ACTIVE
        transition_session_state(
            workflow_dir,
            STATE_INTERRUPTED,
            iteration=max(1, iteration),
            interrupted_from=interrupted_state,
            active_role="user",
            developer=dev_cfg,
            reviewer=rev_cfg,
            error=str(exc),
            error_kind=err_kind,
        )
        banner("Error", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
