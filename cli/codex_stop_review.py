"""Universal Stop hook that triggers Reviewer & testing inside VS Code or any terminal.

Priority order:
  1. If `codex-watch` is already running in a split pane
     (`.workflow/.watcher_heartbeat` is fresh), delegates via `.review_request.json`.
  2. Otherwise, if the `a2a-codex-bridge` VS Code extension is active
     (`~/.gemini/config/vscode_bridge_alive.json` is fresh), writes
     `~/.gemini/config/bridge_requests/<id>.json` so VS Code itself
     automatically splits/opens the Right pane and runs the Reviewer live.
  3. Otherwise, when running interactively outside VS Code, automatically
     splits/pops open a standalone native Reviewer pane (`wt split-pane`,
     `tmux split-window`, or new console window) running the real Reviewer CLI.
     (Disabled under `CODEX_HOOK_MOCK=1` unless `A2A_STANDALONE_POPUP=1`, or
     when `A2A_NO_POPUP=1`.)

Outputs strict JSON to stdout (`{"decision": "continue", ...}` or `{"decision": "allow"}`).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid

HOOK_DIR = Path(__file__).resolve().parent
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))

import coordinator  # noqa: E402
import providers  # noqa: E402

MAX_HOOK_ITERATIONS = 0
HEARTBEAT_MAX_AGE = 10.0
BRIDGE_MAX_AGE = 15.0
WATCHER_TIMEOUT = 600.0

CONFIG_DIR = Path.home() / ".gemini" / "config"
DISABLED_FLAG_PATH = CONFIG_DIR / "a2a_disabled"
BRIDGE_ALIVE_PATH = CONFIG_DIR / "vscode_bridge_alive.json"
BRIDGE_REQUESTS_DIR = CONFIG_DIR / "bridge_requests"


def log(msg: str) -> None:
    """Write diagnostics to stderr and rotating log so stdout stays strictly JSON."""
    print(f"[codex-stop-hook] {msg}", file=sys.stderr, flush=True)
    coordinator.append_log("stop-hook", msg)


ALL_HOOK_PROTOCOLS = ("agy", "codex", "claude", "gemini", "copilot", "minimax", "kilocode")


def format_hook_response(
    decision: str, reason: str | None = None, protocol: str = "agy"
) -> dict[str, str] | None:
    """Format Stop hook JSON per CLI protocol."""
    norm = (protocol or "agy").strip().lower()
    if norm == "gemini":
        if decision == "allow":
            return {"decision": "allow"}
        return {"decision": "block", "reason": reason or "Reviewer feedback pending."}
    if norm in ("codex", "claude", "copilot", "minimax", "kilocode"):
        if decision == "allow":
            return None
        return {"decision": "block", "reason": reason or "Reviewer feedback pending."}
    payload: dict[str, str] = {"decision": decision}
    if reason:
        payload["reason"] = reason
    return payload


def extract_hook_assistant_message(hook_input: dict) -> str:
    """Extract assistant response across Agy, Codex, Gemini, Copilot, MiniMax, and Kilo hooks."""
    for key in ("last_assistant_message", "prompt_response", "response", "content"):
        val = hook_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    transcript = hook_input.get("transcript_path") or hook_input.get("transcriptPath")
    return coordinator.extract_assistant_text_from_transcript(transcript)


def emit(decision: str, reason: str | None = None, protocol: str = "agy") -> int:
    """Emit strict JSON response to stdout when required by protocol."""
    payload = format_hook_response(decision, reason=reason, protocol=protocol)
    if payload is not None:
        print(json.dumps(payload), flush=True)
    return 0


def resolve_project_root(hook_input: dict) -> Path:
    """Determine the active project directory from agy's Stop hook payload."""
    cwd = hook_input.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return Path(cwd).resolve()
    workspaces = hook_input.get("workspacePaths")
    if isinstance(workspaces, list) and workspaces and isinstance(workspaces[0], str):
        return Path(workspaces[0]).resolve()
    return Path.cwd().resolve()


def is_watcher_alive(workflow_dir: Path) -> bool:
    """Return True if `codex-watch` in the Right VS Code pane updated its heartbeat."""
    hb_path = workflow_dir / ".watcher_heartbeat"
    if not hb_path.exists():
        return False
    try:
        hb_ts = float(hb_path.read_text(encoding="utf-8").strip())
        return (time.time() - hb_ts) <= HEARTBEAT_MAX_AGE
    except (ValueError, OSError):
        return False


def is_vscode_bridge_alive(project_root: Path | None = None) -> bool:
    """Return True only if a VS Code `a2a-codex-bridge` window owning project_root (or legacy single-window bridge) is active."""
    return coordinator.is_bridge_alive_for_cwd(
        project_root,
        max_age_sec=BRIDGE_MAX_AGE,
        legacy_alive_path=BRIDGE_ALIVE_PATH,
    )


class ReviewerSwapError(RuntimeError):
    """Raised when the user switches Reviewer CLI mid-review for immediate hot-swap."""


def _detect_hook_abort_reason(hook_input: dict, text: str, workflow_dir: Path) -> str:
    """Return a non-empty reason if this CLI turn was cancelled, interrupted, or hit quota/auth."""
    if (workflow_dir / ".stop_requested").exists():
        return "stop_requested"
    if (workflow_dir / ".reviewer_changed.json").exists():
        return "reviewer_changed"
    if hook_input.get("interrupted") or hook_input.get("aborted"):
        return "interrupted"
    for field in (
        "stop_reason",
        "stopReason",
        "termination_reason",
        "terminationReason",
        "outcome",
        "status",
        "reason",
    ):
        val = str(hook_input.get(field) or "").strip().lower()
        if not val:
            continue
        if any(tok in val for tok in ("interrupt", "cancel", "abort", "user_stop", "quota", "rate_limit")) or val == "error":
            return val
    err_obj = hook_input.get("error") or hook_input.get("errorMessage") or ""
    if isinstance(err_obj, dict):
        err_text = json.dumps(err_obj)
    else:
        err_text = str(err_obj)
    if err_text:
        classified_err = coordinator.classify_cli_failure(err_text)
        if classified_err:
            return f"{classified_err['kind']}:{classified_err['summary']}"
    msg_low = (text or "").strip().lower()
    tail = msg_low[-600:] if len(msg_low) > 600 else msg_low
    classified_tail = coordinator.classify_cli_failure(tail)
    if classified_tail:
        return f"{classified_tail['kind']}:{classified_tail['summary']}"
    return ""


def wait_for_review_done(
    workflow_dir: Path,
    timeout_sec: float = WATCHER_TIMEOUT,
    expected_request_id: str | None = None,
) -> dict:
    """Wait for request-scoped `.review_done_<id>.json` or `.review_done.json` with exact request_id."""
    if not expected_request_id:
        raise ValueError("expected_request_id is required for IPC validation.")
    scoped_signal = coordinator.done_path_for(workflow_dir, expected_request_id)
    done_signal = workflow_dir / ".review_done.json"
    pending_file = workflow_dir / ".review_pending"
    stop_flag = workflow_dir / ".stop_requested"
    started = time.time()
    deadline = started + timeout_sec
    max_extended_deadline = started + max(timeout_sec, 900.0)
    swap_signal = workflow_dir / ".reviewer_changed.json"
    while time.time() < deadline:
        if stop_flag.exists():
            raise RuntimeError("Stopped by user (a2a stop).")
        if swap_signal.exists():
            # Give companion standalone watcher a brief beat to notice, then request clean abort of stale pane.
            time.sleep(0.4)
            swap_info = ""
            try:
                swap_data = json.loads(swap_signal.read_text(encoding="utf-8-sig"))
                new_cli = str((swap_data.get("reviewer") or {}).get("cli") or "new reviewer")
                swap_info = f"Reviewer switched to {new_cli}"
            except (OSError, json.JSONDecodeError):
                swap_info = "Reviewer switched"
            try:
                coordinator.atomic_write_text(workflow_dir / f".abort_review_{expected_request_id}", "swap\n")
            except OSError:
                pass
            swap_signal.unlink(missing_ok=True)
            pending_file.unlink(missing_ok=True)
            raise ReviewerSwapError(swap_info)
        for sig_path in (scoped_signal, done_signal):
            if not sig_path.exists():
                continue
            try:
                raw = sig_path.read_text(encoding="utf-8-sig").strip()
                data = json.loads(raw)
            except (OSError, json.JSONDecodeError):
                time.sleep(0.1)
                continue
            resp_id = data.get("request_id") if isinstance(data, dict) else None
            if not isinstance(resp_id, str) or resp_id != expected_request_id:
                if sig_path == done_signal:
                    # Only unlink shared legacy signal if unclaimed/stale without stealing another concurrent ID
                    log(
                        f"Rejecting .review_done.json: missing or mismatched request_id "
                        f"(got {resp_id!r}, expected {expected_request_id!r})."
                    )
                    if not resp_id:
                        sig_path.unlink(missing_ok=True)
                continue
            sig_path.unlink(missing_ok=True)
            if sig_path != done_signal and done_signal.exists():
                try:
                    legacy_d = json.loads(done_signal.read_text(encoding="utf-8-sig"))
                    if isinstance(legacy_d, dict) and legacy_d.get("request_id") == expected_request_id:
                        done_signal.unlink(missing_ok=True)
                except (OSError, json.JSONDecodeError):
                    pass
            if data.get("status") != "ok":
                if data.get("error_kind") == "reviewer_changed":
                    raise ReviewerSwapError(data.get("error") or "Reviewer switched.")
                raise RuntimeError(data.get("error", "Reviewer reported an error."))
            return data
        if timeout_sec >= 60.0 and pending_file.exists() and time.time() >= (deadline - 1.0):
            deadline = min(max_extended_deadline, time.time() + 15.0)
        time.sleep(0.5)

    raise RuntimeError(f"Timed out waiting {int(timeout_sec)}s for Codex review.")


def delegate_to_watcher(
    workflow_dir: Path,
    iteration: int,
    timeout_sec: float = WATCHER_TIMEOUT,
    async_handoff: bool = False,
    resume_session: bool | None = None,
) -> dict | None:
    """Signal running `codex-watch` and optionally wait for matching `.review_done.json`."""
    req_signal = workflow_dir / ".review_request.json"
    done_signal = workflow_dir / ".review_done.json"
    pending_file = workflow_dir / ".review_pending"
    done_signal.unlink(missing_ok=True)
    req_id = str(uuid.uuid4())
    project_root = workflow_dir.parent
    cfg = coordinator.load_project_config(workflow_dir)
    rev_cfg = coordinator.load_a2a_settings()["reviewer"]
    rev_cli = str(rev_cfg.get("cli") or "codex").lower()
    handoff_mode = "async_terminal" if async_handoff else "sync_hook"
    coordinator.write_review_task_prompt(project_root, workflow_dir, iteration, cfg, interactive=True)
    pre_snapshot = coordinator.compute_file_snapshot(project_root)
    coordinator.atomic_write_json(workflow_dir / ".pre_review_snapshot.json", pre_snapshot)
    coordinator.backup_pre_review_files(
        project_root, workflow_dir, pre_snapshot, request_id=req_id
    )
    coordinator.atomic_write_json(
        pending_file,
        {
            "request_id": req_id,
            "iteration": iteration,
            "reviewer_cli": rev_cli,
            "handoff_mode": handoff_mode,
            "timestamp": time.time(),
        },
    )
    coordinator.transition_session_state(
        workflow_dir,
        coordinator.STATE_REVIEW_PENDING,
        iteration=iteration,
        request_id=req_id,
        active_role="reviewer",
        transport="watcher",
        handoff_mode=handoff_mode,
    )
    req_payload: dict[str, Any] = {
        "request_id": req_id,
        "iteration": iteration,
        "timestamp": time.time(),
        "handoff_mode": handoff_mode,
    }
    if resume_session is not None:
        req_payload["resume"] = bool(resume_session)
    coordinator.atomic_write_json(req_signal, req_payload)
    if async_handoff:
        return {"request_id": req_id, "async": True}
    try:
        return wait_for_review_done(
            workflow_dir,
            timeout_sec=timeout_sec,
            expected_request_id=req_id,
        )
    finally:
        req_signal.unlink(missing_ok=True)
        pending_file.unlink(missing_ok=True)


def _prepare_review_handoff(
    project_root: Path,
    iteration: int,
    config: dict,
    reviewer_settings: dict[str, str] | None = None,
    async_handoff: bool = False,
    developer_settings: dict[str, str] | None = None,
    transport: str | None = None,
    write_pending: bool = False,
) -> tuple[str, Path, dict[str, str], dict[str, str], Path]:
    """Prepare prompt, protected external backups, and REVIEW_PENDING state."""
    workflow_dir = project_root / ".workflow"
    done_signal = workflow_dir / ".review_done.json"
    done_signal.unlink(missing_ok=True)

    req_id = str(uuid.uuid4())
    all_settings = coordinator.load_a2a_settings()
    rev_cfg = reviewer_settings or all_settings["reviewer"]
    dev_cfg = developer_settings or all_settings["developer"]
    prompt_path = coordinator.write_review_task_prompt(
        project_root, workflow_dir, iteration, config, interactive=True
    )
    pre_snapshot = coordinator.compute_file_snapshot(project_root)
    coordinator.atomic_write_json(
        workflow_dir / ".pre_review_snapshot.json",
        pre_snapshot,
    )
    coordinator.backup_pre_review_files(
        project_root, workflow_dir, pre_snapshot, request_id=req_id
    )
    handoff_mode = "async_terminal" if async_handoff else "sync_hook"
    if write_pending:
        coordinator.atomic_write_json(
            workflow_dir / ".review_pending",
            {
                "request_id": req_id,
                "iteration": iteration,
                "reviewer_cli": str(rev_cfg.get("cli") or "codex").lower(),
                "handoff_mode": handoff_mode,
                "timestamp": time.time(),
            },
        )
    coordinator.transition_session_state(
        workflow_dir,
        coordinator.STATE_REVIEW_PENDING,
        iteration=iteration,
        request_id=req_id,
        active_role="reviewer",
        developer=dev_cfg,
        reviewer=rev_cfg,
        transport=transport or handoff_mode,
        handoff_mode=handoff_mode,
    )
    return req_id, workflow_dir, dev_cfg, rev_cfg, prompt_path


def _can_launch_standalone_reviewer() -> bool:
    """Return True when standalone Reviewer pane/window can launch outside VS Code."""
    if os.environ.get("A2A_NO_POPUP") == "1":
        return False
    if os.environ.get("CODEX_HOOK_MOCK") == "1" and os.environ.get("A2A_STANDALONE_POPUP") != "1":
        return False
    if os.name == "nt":
        return True
    if os.environ.get("TMUX") and shutil.which("tmux"):
        return True
    if sys.platform == "darwin" and shutil.which("osascript"):
        return True
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return any(
            shutil.which(term)
            for term in (
                "x-terminal-emulator",
                "gnome-terminal",
                "konsole",
                "xfce4-terminal",
                "kitty",
                "alacritty",
            )
        )
    return False


def _spawn_standalone_reviewer(runner_cmd: list[str], project_root: Path) -> None:
    """Split current terminal (WT/tmux) or open a standalone Reviewer terminal window."""
    if os.name == "nt":
        if os.environ.get("WT_SESSION") and shutil.which("wt"):
            wt_cmd = [
                "wt",
                "-w",
                "0",
                "split-pane",
                "-V",
                "-s",
                "0.5",
                "-d",
                str(project_root),
                *runner_cmd,
            ]
            try:
                wt_proc = subprocess.Popen(wt_cmd, cwd=str(project_root))
                if wt_proc.wait(timeout=3.0) == 0:
                    return
                log(f"wt split-pane exited {wt_proc.returncode}; falling back to separate console window.")
            except (OSError, subprocess.SubprocessError) as exc:
                log(f"wt split-pane failed ({exc}); falling back to separate console window.")
        create_new = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
        subprocess.Popen(
            runner_cmd,
            cwd=str(project_root),
            creationflags=create_new,
        )
        return

    if os.environ.get("TMUX") and shutil.which("tmux"):
        subprocess.Popen(
            ["tmux", "split-window", "-h", "-c", str(project_root), shlex.join(runner_cmd)],
            cwd=str(project_root),
        )
        return

    if sys.platform == "darwin" and shutil.which("osascript"):
        script_cmd = f"cd {shlex.quote(str(project_root))} && {shlex.join(runner_cmd)}"
        escaped = script_cmd.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(
            ["osascript", "-e", f'tell application "Terminal" to do script "{escaped}"'],
            cwd=str(project_root),
        )
        return

    for term in (
        "x-terminal-emulator",
        "gnome-terminal",
        "konsole",
        "xfce4-terminal",
        "kitty",
        "alacritty",
    ):
        exe = shutil.which(term)
        if exe:
            flag = "--" if term in ("gnome-terminal",) else "-e"
            subprocess.Popen([exe, flag, *runner_cmd], cwd=str(project_root))
            return

    raise RuntimeError("No supported terminal multiplexer or GUI terminal found for standalone Reviewer.")


def delegate_to_standalone_terminal(
    project_root: Path,
    iteration: int,
    config: dict,
    timeout_sec: float = WATCHER_TIMEOUT,
    reviewer_settings: dict[str, str] | None = None,
    async_handoff: bool = False,
    developer_settings: dict[str, str] | None = None,
    resume_session: bool = False,
) -> dict:
    """Launch real interactive Reviewer CLI in a split pane or standalone terminal window."""
    req_id, workflow_dir, _, _, _ = _prepare_review_handoff(
        project_root,
        iteration,
        config,
        reviewer_settings=reviewer_settings,
        async_handoff=async_handoff,
        developer_settings=developer_settings,
        transport="standalone_terminal",
        write_pending=True,
    )
    handoff_mode = "async_terminal" if async_handoff else "sync_hook"
    runner_cmd = [
        sys.executable,
        "-B",
        str(HOOK_DIR / "codex_watcher.py"),
        "--interactive-pane",
        "--workdir",
        str(project_root),
        "--iteration",
        str(iteration),
        "--timeout",
        str(max(1, int(timeout_sec))),
        "--request-id",
        req_id,
        "--handoff-mode",
        handoff_mode,
        "--persistent",
    ]
    if resume_session:
        runner_cmd.append("--resume")
    _spawn_standalone_reviewer(runner_cmd, project_root)
    if async_handoff:
        return {"request_id": req_id, "async": True}
    try:
        return wait_for_review_done(
            workflow_dir,
            timeout_sec=timeout_sec,
            expected_request_id=req_id,
        )
    finally:
        (workflow_dir / ".review_pending").unlink(missing_ok=True)


def delegate_to_vscode_bridge(
    project_root: Path,
    iteration: int,
    config: dict,
    timeout_sec: float = WATCHER_TIMEOUT,
    reviewer_settings: dict[str, str] | None = None,
    async_handoff: bool = False,
    developer_settings: dict[str, str] | None = None,
    resume_session: bool = False,
) -> dict:
    """Ask the VS Code extension to auto-open/reuse the Right split pane and run Reviewer CLI."""
    req_id, workflow_dir, dev_cfg, rev_cfg, prompt_path = _prepare_review_handoff(
        project_root,
        iteration,
        config,
        reviewer_settings=reviewer_settings,
        async_handoff=async_handoff,
        developer_settings=developer_settings,
        write_pending=False,
    )
    req_payload = {
        "id": req_id,
        "cwd": str(project_root),
        "iteration": iteration,
        "timestamp": time.time(),
        "handoff_mode": "async_terminal" if async_handoff else "sync_hook",
        "developer": dev_cfg,
        "reviewer": rev_cfg,
        "promptFile": str(prompt_path),
        "prompt": coordinator.build_codex_prompt(
            project_root, workflow_dir, iteration, config, interactive=True
        ),
        "mock": os.environ.get("CODEX_HOOK_MOCK") == "1",
        "mockVerdict": os.environ.get("CODEX_HOOK_MOCK_VERDICT", "approved"),
        "resume": bool(resume_session),
    }
    BRIDGE_REQUESTS_DIR.mkdir(parents=True, exist_ok=True)
    req_path = BRIDGE_REQUESTS_DIR / f"{req_id}.json"
    coordinator.atomic_write_json(req_path, req_payload)
    if async_handoff:
        return {"request_id": req_id, "async": True}
    try:
        return wait_for_review_done(
            workflow_dir,
            timeout_sec=timeout_sec,
            expected_request_id=req_id,
        )
    finally:
        req_path.unlink(missing_ok=True)


def _extract_audit_from_text(text: str) -> dict | None:
    """Extract and strictly validate structured audit JSON from interactive assistant output."""
    if not text:
        return None
    stripped = text.strip()
    candidates: list[str] = [stripped]
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL)
    candidates.extend(reversed(fenced))
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        try:
            return coordinator.validate_audit_report(data)
        except RuntimeError:
            continue
    return None


def _is_approved_audit_current(project_root: Path, workflow_dir: Path) -> bool:
    return coordinator.is_approved_audit_current(project_root, workflow_dir)


def _skip_reason_for_unchanged_code(
    project_root: Path, workflow_dir: Path, is_iter_1: bool
) -> str | None:
    """Return skip reason when Developer created 0 app files or changed nothing."""
    curr_snap = coordinator.compute_file_snapshot(project_root)
    if not curr_snap:
        return "No application files exist outside .workflow/; skipping Reviewer until Developer creates code."

    if _is_approved_audit_current(project_root, workflow_dir):
        return "Project is already APPROVED and no application files changed since .workflow/audit.md; skipping review."

    if is_iter_1:
        dev_sess = workflow_dir / ".dev_session.json"
        if dev_sess.exists():
            try:
                sess = json.loads(dev_sess.read_text(encoding="utf-8-sig"))
                base = sess.get("baseline_snapshot") if isinstance(sess, dict) else None
                if isinstance(base, dict) and curr_snap == base:
                    return "Developer made no application file changes outside .workflow/; skipping Reviewer."
            except (OSError, json.JSONDecodeError):
                pass

    last_snap_file = workflow_dir / ".last_reviewed_snapshot.json"
    if last_snap_file.exists():
        try:
            last_snap = json.loads(last_snap_file.read_text(encoding="utf-8-sig"))
            if isinstance(last_snap, dict) and curr_snap == last_snap:
                return "No application file changes since last review; skipping duplicate Reviewer run."
        except (OSError, json.JSONDecodeError):
            pass

    return None


def _handle_interactive_reviewer_turn(
    hook_input: dict,
    project_root: Path,
    workflow_dir: Path,
    pending_file: Path,
    protocol: str = "agy",
    reviewer_cli: str = "agy",
) -> tuple[int, dict[str, str] | None]:
    """Capture interactive Reviewer output across any CLI and write .review_done.json."""
    try:
        pending_info = json.loads(pending_file.read_text(encoding="utf-8-sig"))
        iteration = int(pending_info.get("iteration", 1))
        started_ts = float(pending_info.get("timestamp", time.time()))
        request_id = pending_info.get("request_id")
        rev_cli = str(pending_info.get("reviewer_cli") or reviewer_cli or "reviewer").lower()
    except (ValueError, json.JSONDecodeError, OSError):
        iteration = 1
        started_ts = time.time()
        request_id = None
        rev_cli = (reviewer_cli or "reviewer").lower()

    last_msg = extract_hook_assistant_message(hook_input)
    audit = coordinator.extract_audit_from_text(last_msg)

    # Also allow Reviewers that wrote .workflow/audit_report.json directly during their turn
    report_path = workflow_dir / "audit_report.json"
    if audit is None and report_path.exists():
        try:
            if report_path.stat().st_mtime >= (started_ts - 2.0):
                audit = coordinator.load_and_validate_audit(report_path)
        except (OSError, RuntimeError):
            audit = None

    if audit is None:
        rev_abort = _detect_hook_abort_reason(hook_input, last_msg, workflow_dir)
        if rev_abort:
            pending_file.unlink(missing_ok=True)
            ext_snap = coordinator._external_backup_dir(project_root, request_id=request_id) / "_snapshot.json"
            pre_snap = None
            if ext_snap.exists():
                try:
                    loaded = json.loads(ext_snap.read_text(encoding="utf-8-sig"))
                    if isinstance(loaded, dict):
                        pre_snap = {str(k): str(v) for k, v in loaded.items()}
                except (OSError, json.JSONDecodeError):
                    pre_snap = None
            if pre_snap is not None:
                coordinator.restore_source_violations(
                    project_root, workflow_dir, pre_snap, request_id=request_id
                )
            if ":" in rev_abort and rev_abort.split(":", 1)[0] in ("quota_exceeded", "rate_limit", "auth_error", "interrupted"):
                err_kind, err = rev_abort.split(":", 1)
            else:
                err_kind = "reviewer_changed" if rev_abort == "reviewer_changed" else "interrupted"
                err = f"{rev_cli} review interrupted ({rev_abort})."
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_INTERRUPTED,
                iteration=iteration,
                request_id=request_id,
                interrupted_from=coordinator.STATE_REVIEWER_ACTIVE,
                active_role="user",
                error=err,
                error_kind=err_kind,
            )
            err_payload: dict[str, Any] = {"status": "error", "error": err, "error_kind": err_kind}
            if request_id:
                err_payload["request_id"] = request_id
            coordinator.write_done_signal(
                workflow_dir, err_payload, request_id=str(request_id) if request_id else None
            )
            log(f"Interactive {rev_cli} review stopped cleanly ({err_kind}, request_id={request_id}).")
            return 0, format_hook_response("allow", protocol=protocol)

        if not hook_input.get("stop_hook_active", False):
            retry_decision = "continue" if protocol == "agy" else "block"
            return 0, format_hook_response(
                retry_decision,
                "Write the validated audit JSON to '.workflow/audit_report.json' and end your response "
                "with a valid JSON code block matching: "
                '{"verdict": "approved" | "changes_requested" | "needs_user_input", '
                '"summary": "...", '
                '"tests_run": {"command": "...", "exit_code": 0, "executed": 0, "passed": 0, "failed": 0, "notes": "..."}, '
                '"issues": [{"severity": "critical" | "high" | "medium" | "low", '
                '"file": "...", "line": 1, "description": "...", "suggested_fix": "..."}]}.',
                protocol=protocol,
            )
        audit = {
            "verdict": "changes_requested",
            "summary": f"{rev_cli} completed review without valid structured JSON; see raw response.",
            "tests_run": {
                "command": "interactive review",
                "exit_code": 1,
                "executed": 0,
                "passed": 0,
                "failed": 0,
                "notes": "Fallback report generated.",
            },
            "issues": [
                {
                    "severity": "medium",
                    "file": ".workflow/audit.md",
                    "line": None,
                    "description": last_msg[:1000] or "No structured output produced.",
                    "suggested_fix": "Review the raw output and re-verify.",
                }
            ],
        }

    if audit.get("verdict") == "approved" and not hook_input.get("stop_hook_active", False):
        cfg_block = {
            str(s).lower()
            for s in coordinator.load_project_config(workflow_dir).get(
                "block_on_severities", ["critical", "high", "medium"]
            )
        }
        has_blocking_issue = any(
            str(i.get("severity", "medium")).lower() in cfg_block
            for i in (audit.get("issues") or [])
            if isinstance(i, dict)
        )
        if not has_blocking_issue:
            tests_ok, test_reason = coordinator.has_valid_test_evidence(audit.get("tests_run"))
            if not tests_ok:
                retry_decision = "continue" if protocol == "agy" else "block"
                log(
                    f"Interactive {rev_cli} returned approved with no blocking issues but invalid/failing tests_run "
                    f"({test_reason}); bouncing once to Reviewer."
                )
                return 0, format_hook_response(
                    retry_decision,
                    f"Approval blocked because tests_run is failing or invalid ({test_reason}). "
                    "If failures are obsolete pre-fix assertions in '.workflow/generated_tests/', "
                    "update or remove them and re-run tests so exit_code=0 and failed=0 before approving; "
                    "if real application defects remain, set verdict='changes_requested' and list them in 'issues'; "
                    "if a required browser/E2E runtime is unavailable in this environment, set verdict='needs_user_input' and explain why.",
                    protocol=protocol,
                )

    pending_file.unlink(missing_ok=True)
    pre_snapshot = None
    ext_snap_file = coordinator._external_backup_dir(project_root, request_id=request_id) / "_snapshot.json"
    if ext_snap_file.exists():
        try:
            loaded_ext = json.loads(ext_snap_file.read_text(encoding="utf-8-sig"))
            if isinstance(loaded_ext, dict):
                pre_snapshot = {str(k): str(v) for k, v in loaded_ext.items()}
        except (OSError, json.JSONDecodeError):
            pre_snapshot = None
    snap_file = workflow_dir / ".pre_review_snapshot.json"
    if snap_file.exists():
        try:
            loaded = json.loads(snap_file.read_text(encoding="utf-8-sig"))
            if pre_snapshot is None and isinstance(loaded, dict):
                pre_snapshot = {str(k): str(v) for k, v in loaded.items()}
        except (OSError, json.JSONDecodeError):
            pass
        finally:
            snap_file.unlink(missing_ok=True)

    summary = coordinator.finalize_audit_outputs(
        project_root=project_root,
        workflow_dir=workflow_dir,
        audit=audit,
        iteration=iteration,
        duration_sec=max(0.0, time.time() - started_ts),
        source=f"{rev_cli}-interactive",
        mock=False,
        pre_review_snapshot=pre_snapshot,
        request_id=request_id,
    )
    verdict = summary["verdict"]
    try:
        rev_label = providers.get_adapter(rev_cli).display_name
    except ValueError:
        rev_label = rev_cli.upper()
    if verdict == "approved":
        coordinator.mark_review_approved(
            project_root, workflow_dir, iteration, request_id=request_id
        )
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_APPROVED,
            iteration=iteration,
            request_id=request_id,
            active_role="user",
        )
    elif verdict == "needs_user_input":
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_NEEDS_USER_INPUT,
            iteration=iteration,
            request_id=request_id,
            active_role="user",
        )
    else:
        coordinator.write_dev_feedback_prompt(
            workflow_dir,
            rev_label,
            iteration,
            verdict,
            audit.get("summary", ""),
            issue_count=summary["issue_count"],
            repeated_count=summary["repeated_count"],
        )
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_CHANGES_REQUESTED,
            iteration=iteration,
            request_id=request_id,
            active_role="developer",
        )

    done_payload = {
        "status": "ok",
        "verdict": verdict,
        "summary": str(audit.get("summary") or "")[:300],
        "issue_count": summary["issue_count"],
        "warning_count": summary["warning_count"],
        "repeated_count": summary["repeated_count"],
    }
    if request_id:
        done_payload["request_id"] = request_id
    coordinator.write_done_signal(
        workflow_dir, done_payload, request_id=str(request_id) if request_id else None
    )
    log(
        f"Captured interactive {rev_cli} review for {project_root} "
        f"(iteration={iteration}, verdict={verdict}, request_id={request_id})."
    )
    return 0, format_hook_response("allow", protocol=protocol)


def _handle_agy_interactive_review(
    hook_input: dict,
    project_root: Path,
    workflow_dir: Path,
    pending_file: Path,
) -> tuple[int, dict[str, str] | None]:
    """Backward-compatible wrapper for interactive Agy Reviewer capture."""
    return _handle_interactive_reviewer_turn(
        hook_input,
        project_root,
        workflow_dir,
        pending_file,
        protocol="agy",
        reviewer_cli="agy",
    )


def _auto_disable_if_extension_uninstalled() -> bool:
    """If A2A was deployed by the VS Code extension and that extension is gone/obsolete, disarm hooks."""
    stamp_path = CONFIG_DIR / ".ext_install_path"
    if not stamp_path.exists():
        return False
    try:
        raw_path = stamp_path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return False
    if not raw_path:
        return False
    ext_path = Path(raw_path)
    ext_parent = ext_path.parent
    obsolete: dict[str, Any] = {}
    obsolete_file = ext_parent / ".obsolete"
    if obsolete_file.is_file():
        try:
            loaded = json.loads(obsolete_file.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                obsolete = loaded
        except (OSError, json.JSONDecodeError):
            obsolete = {}

    has_active_ext = False
    if ext_path.is_dir() and not obsolete.get(ext_path.name, False):
        has_active_ext = True
    elif ext_parent.is_dir():
        for candidate in ext_parent.glob("a2a-orchestrator.a2a-multi-cli-*"):
            if candidate.is_dir() and not obsolete.get(candidate.name, False):
                has_active_ext = True
                break

    if has_active_ext:
        return False

    try:
        coordinator.atomic_write_text(DISABLED_FLAG_PATH, "off\n")
    except OSError:
        pass
    try:
        import a2a_toggle  # type: ignore

        a2a_toggle.sync_developer_hooks(coordinator.load_a2a_settings(), enabled=False)
    except Exception:
        pass
    try:
        stamp_path.unlink(missing_ok=True)
    except OSError:
        pass
    log("VS Code extension uninstalled; auto-disabled A2A and disarmed CLI hooks.")
    return True


def run_stop_review(
    hook_input: dict,
    protocol: str = "agy",
    caller_cli: str | None = None,
    async_handoff: bool = False,
) -> tuple[int, dict[str, str] | None]:
    """Core Stop hook handler shared across all supported Developer and Reviewer CLIs."""
    def _done(decision: str, reason: str | None = None) -> tuple[int, dict[str, str] | None]:
        return 0, format_hook_response(decision, reason=reason, protocol=protocol)

    if os.environ.get("A2A_SKIP_STOP_HOOK") == "1":
        log("A2A_SKIP_STOP_HOOK=1; allowing stop.")
        return _done("allow")

    if DISABLED_FLAG_PATH.exists() or _auto_disable_if_extension_uninstalled():
        log("A2A mode is OFF (a2a_disabled flag present); allowing stop.")
        return _done("allow")

    project_root = resolve_project_root(hook_input)
    unsafe_err = coordinator.is_unsafe_project_root(project_root)
    if unsafe_err:
        log(f"Unsafe project root ({project_root}); skipping A2A stop hook.")
        return _done("allow")
    workflow_dir = project_root / ".workflow"
    pending_early = workflow_dir / ".review_pending"
    caller_norm = (caller_cli or "").strip().lower()
    active_role_env = os.environ.get("A2A_ACTIVE_ROLE", "").strip().lower()
    hook_sid = str(hook_input.get("session_id") or hook_input.get("sessionId") or "").strip()
    dev_session_file = workflow_dir / ".dev_session.json"
    dev_sid = ""
    if dev_session_file.exists():
        try:
            ds = json.loads(dev_session_file.read_text(encoding="utf-8-sig"))
            if isinstance(ds, dict):
                dev_sid = str(ds.get("developer_session_id") or "").strip()
                if not dev_sid and hook_sid and active_role_env != "reviewer" and not pending_early.exists():
                    ds["developer_session_id"] = hook_sid
                    coordinator.atomic_write_json(dev_session_file, ds)
        except (OSError, json.JSONDecodeError):
            pass

    if pending_early.exists():
        try:
            p_info = json.loads(pending_early.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            p_info = {}
        pending_ts = float(p_info.get("timestamp") or 0.0) if isinstance(p_info, dict) else 0.0
        if pending_ts > 0 and (time.time() - pending_ts) > 900.0 and not is_watcher_alive(workflow_dir):
            log("Removing stale orphaned .review_pending (>900s old with dead watcher).")
            pending_early.unlink(missing_ok=True)
            p_info = {}
    if pending_early.exists():
        pending_rev = str(p_info.get("reviewer_cli") or "").strip().lower()
        is_dev_session = (active_role_env == "developer") or (
            bool(dev_sid) and bool(hook_sid) and hook_sid == dev_sid
        )
        if not is_dev_session and pending_rev and (
            (caller_norm and pending_rev == caller_norm)
            or (not caller_norm and protocol == pending_rev)
        ):
            return _handle_interactive_reviewer_turn(
                hook_input,
                project_root,
                workflow_dir,
                pending_early,
                protocol=protocol,
                reviewer_cli=pending_rev,
            )
        if is_dev_session:
            log("Same-CLI Developer turn stopped while Reviewer pane is active; allowing cleanly.")
            return _done("allow")

    a2a_settings = coordinator.load_a2a_settings()
    active_dev_cli = a2a_settings["developer"]["cli"]
    if caller_norm and active_dev_cli != caller_norm:
        log(
            f"Caller CLI '{caller_norm}' is not active Developer CLI ('{active_dev_cli}'); allowing stop."
        )
        return _done("allow")

    term_reason = hook_input.get("terminationReason", "")
    if term_reason and term_reason != "NO_TOOL_CALL":
        log(f"Skipping review for terminationReason={term_reason}.")
        return _done("allow")

    assistant_hint = extract_hook_assistant_message(hook_input)
    abort_reason = _detect_hook_abort_reason(hook_input, assistant_hint, workflow_dir)
    if abort_reason:
        if ":" in abort_reason and abort_reason.split(":", 1)[0] in ("quota_exceeded", "rate_limit", "auth_error", "interrupted"):
            err_kind, err_msg = abort_reason.split(":", 1)
        else:
            err_kind = "interrupted"
            err_msg = f"Developer turn interrupted or stopped ({abort_reason})."
        log(f"Developer turn interrupted/aborted (kind={err_kind}); saving INTERRUPTED checkpoint.")
        coordinator.interrupt_workflow(project_root, reason=err_msg)
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_INTERRUPTED,
            error=err_msg,
            error_kind=err_kind,
        )
        return _done("allow")

    if (workflow_dir / ".a2a_disabled").exists():
        log(f"A2A disabled for {project_root}; allowing stop.")
        return _done("allow")

    req_path = workflow_dir / "requirement.md"
    if not req_path.exists():
        has_changes, changed_files, _ = coordinator.has_dev_session_changes(
            project_root, workflow_dir
        )
        if not has_changes:
            log(f"No .workflow/requirement.md in {project_root}; skipping review.")
            return _done("allow")
        prompt_hint = str(hook_input.get("prompt") or "")
        assistant_hint = extract_hook_assistant_message(hook_input)
        coordinator.ensure_requirement_for_dev_session(
            project_root,
            workflow_dir,
            prompt_hint=prompt_hint,
            assistant_hint=assistant_hint,
            changed_files=changed_files,
        )
        log(
            f"Auto-created .workflow/requirement.md for active a2a dev session "
            f"({len(changed_files)} changed file(s))."
        )

    state_path = workflow_dir / ".hook_state.json"
    approved_ack = workflow_dir / ".final_approved"

    if approved_ack.exists():
        ack_unchanged = False
        try:
            ack_data = json.loads(approved_ack.read_text(encoding="utf-8-sig"))
            if (
                isinstance(ack_data, dict)
                and "snapshot" in ack_data
                and isinstance(ack_data["snapshot"], dict)
            ):
                ack_unchanged = (
                    coordinator.compute_file_snapshot(project_root) == ack_data["snapshot"]
                )
        except (OSError, json.JSONDecodeError):
            ack_unchanged = False
        approved_ack.unlink(missing_ok=True)
        state_path.unlink(missing_ok=True)
        if ack_unchanged:
            coordinator.cleanup_approved_workflow(project_root, keep_final_approved=False)
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_APPROVED,
                active_role="user",
            )
            log("Final approval acknowledged by Developer CLI; allowing stop.")
            return _done("allow")
        log("Approval ack invalid or workspace changed; running fresh review.")

    sess_state = coordinator.load_session_state(workflow_dir)
    if sess_state.get("state") == coordinator.STATE_NEEDS_USER_INPUT:
        last_snap_file = workflow_dir / ".last_reviewed_snapshot.json"
        if last_snap_file.exists():
            try:
                last_snap = json.loads(last_snap_file.read_text(encoding="utf-8-sig"))
                if (
                    isinstance(last_snap, dict)
                    and coordinator.compute_file_snapshot(project_root) == last_snap
                ):
                    log("Waiting for user clarification (needs_user_input); allowing stop.")
                    return _done("allow")
            except (OSError, json.JSONDecodeError):
                pass

    launch_host = os.environ.get("A2A_LAUNCH_HOST", "").strip().lower()
    if not launch_host and dev_session_file.exists():
        try:
            ds_host = json.loads(dev_session_file.read_text(encoding="utf-8-sig"))
            if isinstance(ds_host, dict):
                launch_host = str(ds_host.get("launch_host") or "").strip().lower()
        except (OSError, json.JSONDecodeError):
            launch_host = ""

    watcher_up = is_watcher_alive(workflow_dir)
    external_terminal = launch_host in ("wt", "console")
    bridge_up = (
        False
        if (watcher_up or external_terminal)
        else is_vscode_bridge_alive(project_root)
    )
    standalone_popup = (not watcher_up and not bridge_up) and _can_launch_standalone_reviewer()

    if not watcher_up and not bridge_up and not standalone_popup:
        log(
            f"Neither codex-watch nor VS Code bridge is active for {project_root}; "
            "skipping review (no external window opened)."
        )
        state_path.unlink(missing_ok=True)
        return _done("allow")

    config = coordinator.load_project_config(workflow_dir)
    raw_max = config.get("max_iterations", MAX_HOOK_ITERATIONS)
    max_iters = max(0, int(raw_max if raw_max is not None else 0))
    timeout_sec = float(config.get("timeout", WATCHER_TIMEOUT) or WATCHER_TIMEOUT)

    iteration = 1
    if state_path.exists():
        try:
            iteration = (
                int(json.loads(state_path.read_text(encoding="utf-8")).get("iteration", 0))
                + 1
            )
        except (ValueError, json.JSONDecodeError):
            iteration = 1

    if max_iters > 0 and iteration > max_iters:
        log(
            f"Reached max_iterations ({max_iters}); "
            "resetting counter and allowing stop."
        )
        state_path.unlink(missing_ok=True)
        return _done("allow")

    is_mock = os.environ.get("CODEX_HOOK_MOCK") == "1"
    if not is_mock:
        skip_reason = _skip_reason_for_unchanged_code(
            project_root, workflow_dir, is_iter_1=(iteration == 1)
        )
        if skip_reason:
            log(skip_reason)
            if iteration == 1:
                state_path.unlink(missing_ok=True)
            if _is_approved_audit_current(project_root, workflow_dir):
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_APPROVED,
                    active_role="user",
                )
            return _done("allow")

    coordinator.atomic_write_json(state_path, {"iteration": iteration})

    if not watcher_up and not is_mock and config.get("preflight_checks", True):
        # Scope preflight to files touched in this session when a baseline/prior snapshot exists
        # so pre-existing unrelated files (e.g., dotfiles in Home) never ambush the Developer.
        scoped_files: set[str] | None = None
        has_dev_delta, dev_changed, _ = coordinator.has_dev_session_changes(project_root, workflow_dir)
        if has_dev_delta and dev_changed:
            scoped_files = set(dev_changed)
        else:
            prev_snap_path = workflow_dir / ".last_reviewed_snapshot.json"
            if prev_snap_path.exists():
                try:
                    prev_rev_snap = json.loads(prev_snap_path.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    prev_rev_snap = None
                if isinstance(prev_rev_snap, dict):
                    curr_snap = coordinator.compute_file_snapshot(project_root)
                    diff = coordinator.diff_file_snapshots(prev_rev_snap, curr_snap)
                    touched = set(diff["added"]) | set(diff["modified"])
                    if touched:
                        scoped_files = touched
        preflight_issues = coordinator.run_preflight_checks(project_root, only_files=scoped_files)
        if preflight_issues:
            log(f"0-quota preflight caught {len(preflight_issues)} syntax issue(s); skipping Reviewer.")
            audit = {
                "verdict": "changes_requested",
                "summary": "Local 0-quota preflight check failed; fix syntax errors before review.",
                "tests_run": {
                    "command": "local preflight (ast / json)",
                    "exit_code": 1,
                    "executed": len(preflight_issues),
                    "passed": 0,
                    "failed": len(preflight_issues),
                    "notes": "Skipped Reviewer call to conserve quota.",
                },
                "issues": preflight_issues,
            }
            result = coordinator.finalize_audit_outputs(
                project_root, workflow_dir, audit, iteration, 0.0, "preflight", mock=False
            )
            coordinator.write_dev_feedback_prompt(
                workflow_dir,
                "Preflight",
                iteration,
                "changes_requested",
                audit["summary"],
                issue_count=result["issue_count"],
            )
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_CHANGES_REQUESTED,
                iteration=iteration,
                active_role="developer",
            )
            return _done(
                "continue",
                f"Local 0-quota preflight check caught {result['issue_count']} syntax error(s) "
                "(Reviewer was not called). Read .workflow/audit.md and fix them.",
            )

    rev_cfg = a2a_settings["reviewer"]
    for _swap_attempt in range(4):
        try:
            rev_label = providers.get_adapter(rev_cfg["cli"]).display_name
        except ValueError:
            rev_label = "Reviewer"

        try:
            if watcher_up:
                log(
                    f"Delegating to running watcher in Right pane "
                    f"(iteration {iteration}, reviewer={rev_label}, async={async_handoff})."
                )
                result = delegate_to_watcher(
                    workflow_dir,
                    iteration,
                    timeout_sec=timeout_sec,
                    async_handoff=async_handoff,
                )
            elif bridge_up:
                log(
                    f"Delegating to VS Code extension bridge to split/open {rev_label} pane "
                    f"(iteration {iteration}, async={async_handoff})."
                )
                result = delegate_to_vscode_bridge(
                    project_root,
                    iteration,
                    config,
                    timeout_sec=timeout_sec,
                    reviewer_settings=rev_cfg,
                    async_handoff=async_handoff,
                    developer_settings=a2a_settings["developer"],
                )
            else:
                log(
                    f"Launching standalone interactive {rev_label} pane "
                    f"(iteration {iteration}, async={async_handoff})."
                )
                result = delegate_to_standalone_terminal(
                    project_root,
                    iteration,
                    config,
                    timeout_sec=timeout_sec,
                    reviewer_settings=rev_cfg,
                    async_handoff=async_handoff,
                    developer_settings=a2a_settings["developer"],
                )
            break
        except ReviewerSwapError as swap_exc:
            a2a_settings = coordinator.load_a2a_settings()
            rev_cfg = a2a_settings["reviewer"]
            log(f"Hot-swapped Reviewer mid-review ({swap_exc}); retrying Iteration {iteration}.")
            if _swap_attempt == 3:
                return _done("allow")
            continue
        except Exception as exc:  # noqa: BLE001
            log(f"Delegation failed ({exc}); allowing stop.")
            err_low = str(exc).lower()
            is_resumable = any(
                tok in err_low
                for tok in (
                    "stopped by user",
                    "cancelled",
                    "canceled",
                    "quota",
                    "rate limit",
                    "auth",
                    "model",
                    "token",
                    "unavailable",
                    "exceeded",
                    "closed",
                )
            )
            next_state = (
                coordinator.STATE_INTERRUPTED
                if is_resumable
                else coordinator.STATE_ERROR
            )
            coordinator.transition_session_state(
                workflow_dir,
                next_state,
                iteration=iteration,
                interrupted_from=coordinator.STATE_REVIEW_PENDING,
                active_role="user",
                error=str(exc),
            )
            state_path.unlink(missing_ok=True)
            return _done("allow")

    if async_handoff and isinstance(result, dict) and result.get("async"):
        log(f"Dispatched async handoff to {rev_label} (iteration {iteration}, req={result.get('request_id')}).")
        if protocol in ("minimax", "gemini"):
            msg = f"A2A: Developer turn complete. {rev_label} review running in Right pane (Iter {iteration})..."
            payload: dict[str, str] = {"systemMessage": msg}
            if protocol == "gemini":
                payload["decision"] = "allow"
            return 0, payload
        return _done("allow")

    verdict = result.get("verdict")
    if verdict == "approved":
        log(f"{rev_label} APPROVED on iteration {iteration}; asking developer to confirm.")
        state_path.unlink(missing_ok=True)
        coordinator.mark_review_approved(
            project_root,
            workflow_dir,
            iteration,
            request_id=result.get("request_id") if isinstance(result, dict) else None,
        )
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_APPROVED,
            iteration=iteration,
            active_role="user",
        )
        coordinator.cleanup_approved_workflow(project_root, keep_final_approved=True)
        warn_count = int(result.get("warning_count", 0))
        warn_note = f" ({warn_count} non-blocking low note(s) in audit.md)" if warn_count else ""
        return _done(
            "continue",
            f"{rev_label} APPROVED the project on iteration {iteration}{warn_note} (see .workflow/audit.md). "
            "Inform the user clearly that review and tests passed and the project is ready. "
            "Do NOT edit files or run tests or scripts.",
        )

    if verdict == "needs_user_input":
        log(f"{rev_label} requested user clarification on iteration {iteration}; pausing loop.")
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_NEEDS_USER_INPUT,
            iteration=iteration,
            active_role="user",
        )
        state_path.unlink(missing_ok=True)
        return _done(
            "continue",
            f"{rev_label} flagged ambiguous requirements ('needs_user_input' in .workflow/audit.md). "
            "Ask the user to clarify the ambiguity before making more code changes.",
        )

    issue_count = int(result.get("issue_count", 0))
    repeated = int(result.get("repeated_count", 0))
    coordinator.write_dev_feedback_prompt(
        workflow_dir,
        rev_label,
        iteration,
        "changes_requested",
        "Blocking issues detected during review and test execution.",
        issue_count=issue_count,
        repeated_count=repeated,
    )
    coordinator.transition_session_state(
        workflow_dir,
        coordinator.STATE_CHANGES_REQUESTED,
        iteration=iteration,
        active_role="developer",
    )
    repeat_note = (
        f" Warning: {repeated} issue(s) repeated from the previous iteration—fix the root cause directly."
        if repeated > 0
        else ""
    )
    log(f"{rev_label} requested changes ({issue_count} blocking issue(s)) on iteration {iteration}.")
    pane_loc = (
        "in Right VS Code terminal"
        if bridge_up
        else "in Reviewer terminal"
    )
    return _done(
        "continue",
        f"{rev_label} review & tests ({pane_loc}) found {issue_count} blocking issue(s).{repeat_note} "
        "Read .workflow/audit.md and .workflow/audit_report.json and fix the reported issues (code and required project config/docs/lockfiles). "
        "You may run necessary non-destructive setup/dependency commands (ask user permission before dangerous commands). "
        "Do NOT create test files or run tests/linters/manual smoke checks yourself—the Reviewer handles ALL testing and verification.",
    )


def run_pre_turn_context(
    hook_input: dict,
    protocol: str = "gemini",
    caller_cli: str | None = None,
    hook_event: str = "BeforeAgent",
) -> dict | None:
    """Inject strict Developer-role context before agent turns when CLI is active Developer."""
    norm = (protocol or "").strip().lower()
    if os.environ.get("A2A_SKIP_STOP_HOOK") == "1" or DISABLED_FLAG_PATH.exists():
        return {} if norm in ("gemini", "codex") else None

    project_root = resolve_project_root(hook_input)
    unsafe_err = coordinator.is_unsafe_project_root(project_root)
    if unsafe_err:
        log(f"Unsafe project root ({project_root}); skipping pre-turn context.")
        return {} if norm in ("gemini", "codex") else None
    workflow_dir = project_root / ".workflow"
    if (workflow_dir / ".a2a_disabled").exists() or (workflow_dir / ".review_pending").exists():
        return {} if norm in ("gemini", "codex") else None

    caller_norm = (caller_cli or norm).strip().lower()
    active_dev_cli = coordinator.load_a2a_settings()["developer"]["cli"]
    if caller_norm != active_dev_cli:
        return {} if norm in ("gemini", "codex") else None

    if not (workflow_dir / ".review_pending").exists() and not (workflow_dir / ".final_approved").exists():
        cur_state = str(coordinator.load_session_state(workflow_dir).get("state") or "").upper()
        if cur_state in (
            coordinator.STATE_IDLE,
            coordinator.STATE_APPROVED,
            coordinator.STATE_INTERRUPTED,
            coordinator.STATE_CANCELLED,
            coordinator.STATE_ERROR,
            coordinator.STATE_CHANGES_REQUESTED,
            coordinator.STATE_NEEDS_USER_INPUT,
        ):
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_DEVELOPER_ACTIVE,
                active_role="developer",
                error="",
                error_kind="",
            )

    if norm == "gemini" and hook_event == "BeforeAgent":
        return {
            "hookSpecificOutput": {
                "hookEventName": "BeforeAgent",
                "additionalContext": providers.STRICT_DEVELOPER_INSTRUCTIONS,
            }
        }
    if norm == "copilot" and hook_event.lower() in ("userpromptsubmitted", "userpromptsubmit"):
        return {"additionalContext": providers.STRICT_DEVELOPER_INSTRUCTIONS}
    return {} if norm in ("gemini", "codex") else None


def _configure_utf8_streams() -> None:
    """Force UTF-8 on stdio so Windows cp1252 pipes never crash hook JSON parsing."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_streams()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--protocol", choices=ALL_HOOK_PROTOCOLS, default="agy")
    parser.add_argument("--caller-cli", default=None)
    parser.add_argument("--async-handoff", action="store_true")
    parser.add_argument("--hook-event", default="Stop")
    args, _ = parser.parse_known_args(argv)

    try:
        raw_bytes = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8", errors="replace")
        raw_stdin = raw_bytes.decode("utf-8", errors="replace").strip()
    except OSError:
        raw_stdin = ""
    try:
        hook_input = json.loads(raw_stdin) if raw_stdin else {}
    except json.JSONDecodeError:
        log("Invalid JSON on stdin; allowing stop.")
        return emit("allow", protocol=args.protocol)

    if args.hook_event != "Stop":
        ctx_payload = run_pre_turn_context(
            hook_input,
            protocol=args.protocol,
            caller_cli=args.caller_cli,
            hook_event=args.hook_event,
        )
        if ctx_payload is not None:
            print(json.dumps(ctx_payload), flush=True)
        return 0

    rc, payload = run_stop_review(
        hook_input,
        protocol=args.protocol,
        caller_cli=args.caller_cli,
        async_handoff=args.async_handoff,
    )
    if payload is not None:
        print(json.dumps(payload), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
