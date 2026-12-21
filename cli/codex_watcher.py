"""Live Codex Reviewer & Tester watcher for a second VS Code PowerShell tab.

Run `codex-watch` inside any project folder in Terminal Tab 2.
When `agy` finishes a turn in Terminal Tab 1, the Stop hook signals this
watcher, which runs `codex exec --sandbox read-only` visibly in Tab 2 to
audit code and run tests against `.workflow/requirement.md`.

Set CODEX_HOOK_MOCK=1 to test the Tab 1 <-> Tab 2 handoff without Codex quota.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HOOK_DIR = Path(__file__).resolve().parent
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))

import coordinator  # noqa: E402
import providers  # noqa: E402

HEARTBEAT_INTERVAL = 2.0


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def write_heartbeat(workflow_dir: Path) -> None:
    workflow_dir.mkdir(parents=True, exist_ok=True)
    hb_path = workflow_dir / ".watcher_heartbeat"
    coordinator.atomic_write_text(hb_path, str(time.time()))


def run_codex_live(
    project_root: Path,
    iteration: int,
    timeout: int,
    config: dict,
    request_id: str | None = None,
) -> tuple[dict, str, dict[str, str]]:
    """Run 0-quota preflight checks, then Reviewer with protected external backup & guaranteed rollback."""
    workflow_dir = project_root / ".workflow"
    schema_path = coordinator.ensure_workflow_files(workflow_dir)
    schema_rel = str(schema_path.relative_to(project_root))
    audit_json_rel = ".workflow/audit_report.json"
    pre_snapshot = coordinator.compute_file_snapshot(project_root)
    bak_req_id = request_id or f"watch-{iteration}"
    coordinator.backup_pre_review_files(
        project_root, workflow_dir, pre_snapshot, request_id=bak_req_id
    )

    is_mock = os.environ.get("CODEX_HOOK_MOCK") == "1"
    if not is_mock and config.get("preflight_checks", True):
        preflight_issues = coordinator.run_preflight_checks(project_root)
        if preflight_issues:
            print(
                f"[{ts()}] [Preflight] Caught {len(preflight_issues)} syntax issue(s) at 0 Codex quota.",
                flush=True,
            )
            audit = {
                "verdict": "changes_requested",
                "summary": "Local 0-quota preflight check failed; fix syntax errors before Codex review.",
                "tests_run": {
                    "command": "local preflight (ast / json)",
                    "exit_code": 1,
                    "executed": len(preflight_issues),
                    "passed": 0,
                    "failed": len(preflight_issues),
                    "notes": "Skipped Codex call to conserve quota.",
                },
                "issues": preflight_issues,
            }
            return audit, "preflight", pre_snapshot

    if is_mock:
        print(
            f"[{ts()}] [Codex-Watch] Mock review & test (iteration {iteration})...",
            flush=True,
        )
        raw_verdict = os.environ.get("CODEX_HOOK_MOCK_VERDICT", "approved")
        issues = []
        verdict = raw_verdict
        if raw_verdict == "changes_requested":
            issues = [
                {
                    "severity": "medium",
                    "file": "app.py",
                    "line": 1,
                    "description": "Mock review issue for watcher test.",
                    "suggested_fix": "Fix the mock issue.",
                }
            ]
        elif raw_verdict == "low_only":
            verdict = "changes_requested"
            issues = [
                {
                    "severity": "low",
                    "file": "app.py",
                    "line": 1,
                    "description": "Minor style nitpick (non-blocking).",
                    "suggested_fix": "Optional docstring cleanup.",
                }
            ]
        elif raw_verdict == "needs_user_input":
            issues = [
                {
                    "severity": "high",
                    "file": ".workflow/requirement.md",
                    "line": 1,
                    "description": "Requirement is ambiguous and needs user clarification.",
                    "suggested_fix": "Clarify requirement details with the user.",
                }
            ]
        passed_cnt = 1 if verdict == "approved" else 0
        failed_cnt = 0 if verdict == "approved" else 1
        audit = {
            "verdict": verdict,
            "summary": f"Mock Codex review & test ({raw_verdict}).",
            "tests_run": {
                "command": "mock pytest",
                "exit_code": 0 if failed_cnt == 0 else 1,
                "executed": 1,
                "passed": passed_cnt,
                "failed": failed_cnt,
                "notes": "Mocked test run.",
            },
            "issues": issues,
        }
        return audit, "mock", pre_snapshot

    rev_adapter, rev_bin, rev_cfg = coordinator.resolve_role_runtime("reviewer")
    prompt = coordinator.build_codex_prompt(
        project_root, workflow_dir, iteration, config, interactive=False
    )
    cmd = rev_adapter.build_reviewer_cmd(
        rev_bin,
        prompt,
        model=rev_cfg["model"],
        reasoning_effort=rev_cfg["reasoning_effort"],
        schema_rel=schema_rel,
        audit_json_rel=audit_json_rel,
    )
    print(
        f"[{ts()}] [{rev_adapter.display_name}] Model={rev_cfg['model'] or 'default'} "
        f"Effort={rev_cfg['reasoning_effort'] or 'default'}",
        flush=True,
    )
    try:
        proc = coordinator.run_cli(
            cmd,
            project_root,
            timeout,
            f"{rev_adapter.display_name} (iteration {iteration})",
        )
        return (
            coordinator.load_and_validate_audit(
                project_root / audit_json_rel, fallback_stdout=proc.stdout
            ),
            f"{rev_cfg['cli']}-watch",
            pre_snapshot,
        )
    except BaseException:
        coordinator.restore_source_violations(
            project_root, workflow_dir, pre_snapshot, request_id=bak_req_id
        )
        raise


def execute_review_cycle(
    project_root: Path,
    iteration: int,
    timeout: int,
    request_id: str | None = None,
) -> int:
    """Shared review runner for both single-shot and continuous watcher modes."""
    workflow_dir = project_root / ".workflow"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    write_heartbeat(workflow_dir)
    done_signal = workflow_dir / ".review_done.json"
    if request_id:
        coordinator.done_path_for(workflow_dir, request_id).unlink(missing_ok=True)
    else:
        done_signal.unlink(missing_ok=True)

    config = coordinator.load_project_config(workflow_dir)
    effective_timeout = int(config.get("timeout", timeout) or timeout)
    started = time.time()
    coordinator.transition_session_state(
        workflow_dir,
        coordinator.STATE_REVIEWER_ACTIVE,
        iteration=iteration,
        request_id=request_id,
        active_role="reviewer",
    )
    coordinator.append_log(
        "watcher",
        f"Starting review cycle for {project_root} (iteration={iteration}, request_id={request_id}).",
    )

    try:
        audit, source, pre_snapshot = run_codex_live(
            project_root, iteration, effective_timeout, config, request_id=request_id
        )
        summary = coordinator.finalize_audit_outputs(
            project_root=project_root,
            workflow_dir=workflow_dir,
            audit=audit,
            iteration=iteration,
            duration_sec=time.time() - started,
            source=source,
            mock=(source == "mock"),
            pre_review_snapshot=pre_snapshot,
            request_id=request_id,
        )
        verdict = summary["verdict"]
        issue_count = summary["issue_count"]
        warning_count = summary["warning_count"]
        rev_tag = source.replace("-watch", "").upper()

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
            warn_note = f" ({warning_count} low warning(s))" if warning_count else ""
            print(
                f"\n[{ts()}] === {rev_tag} VERDICT: PASSED{warn_note} (Iteration {iteration}) ===",
                flush=True,
            )
        elif verdict == "needs_user_input":
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_NEEDS_USER_INPUT,
                iteration=iteration,
                request_id=request_id,
                active_role="user",
            )
            print(
                f"\n[{ts()}] === {rev_tag} VERDICT: NEEDS USER INPUT (Iteration {iteration}) ===",
                flush=True,
            )
        else:
            coordinator.write_dev_feedback_prompt(
                workflow_dir,
                rev_tag,
                iteration,
                verdict,
                audit.get("summary", ""),
                issue_count=issue_count,
                repeated_count=summary["repeated_count"],
            )
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_CHANGES_REQUESTED,
                iteration=iteration,
                request_id=request_id,
                active_role="developer",
            )
            print(
                f"\n[{ts()}] === {rev_tag} VERDICT: CHANGES REQUESTED ({issue_count} blocking issue(s)) ===",
                flush=True,
            )
            if summary["repeated_count"] > 0:
                print(
                    f"[{ts()}] [Warning] {summary['repeated_count']} issue(s) repeated from previous iteration.",
                    flush=True,
                )
            print(f"[{ts()}] Sending feedback back to Developer CLI...\n", flush=True)

        (workflow_dir / ".review_pending").unlink(missing_ok=True)
        done_payload = {
            "status": "ok",
            "verdict": verdict,
            "summary": str(audit.get("summary") or "")[:300],
            "issue_count": issue_count,
            "warning_count": warning_count,
            "repeated_count": summary["repeated_count"],
        }
        if request_id:
            done_payload["request_id"] = request_id
        coordinator.write_done_signal(workflow_dir, done_payload, request_id=request_id)
        coordinator.append_log(
            "watcher",
            f"Completed review cycle for {project_root}: verdict={verdict}, issues={issue_count}, request_id={request_id}.",
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        rev_cli = str(coordinator.load_a2a_settings()["reviewer"].get("cli") or "reviewer")
        print(f"\n[{ts()}] [ERROR] {rev_cli} review failed: {exc}", flush=True)
        coordinator.append_log(
            "watcher",
            f"Review cycle failed for {project_root} (request_id={request_id}): {exc}",
        )
        (workflow_dir / ".review_pending").unlink(missing_ok=True)
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_ERROR,
            iteration=iteration,
            request_id=request_id,
            active_role="user",
            error=str(exc),
        )
        err_payload: dict[str, str] = {"status": "error", "error": str(exc)}
        if request_id:
            err_payload["request_id"] = request_id
        coordinator.write_done_signal(workflow_dir, err_payload, request_id=request_id)
        return 1


def _read_console_tail_text(max_lines: int = 28) -> str:
    """Safely peek the visible bottom lines of the active Windows console buffer (read-only)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        class _COORD(ctypes.Structure):
            _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

        class _SMALL_RECT(ctypes.Structure):
            _fields_ = [
                ("Left", wintypes.SHORT),
                ("Top", wintypes.SHORT),
                ("Right", wintypes.SHORT),
                ("Bottom", wintypes.SHORT),
            ]

        class _CSBI(ctypes.Structure):
            _fields_ = [
                ("dwSize", _COORD),
                ("dwCursorPosition", _COORD),
                ("wAttributes", wintypes.WORD),
                ("srWindow", _SMALL_RECT),
                ("dwMaximumWindowSize", _COORD),
            ]

        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        if not handle or handle == -1:
            return ""
        csbi = _CSBI()
        if not k32.GetConsoleScreenBufferInfo(handle, ctypes.byref(csbi)):
            return ""
        width = max(40, int(csbi.dwSize.X))
        bottom_y = int(csbi.dwCursorPosition.Y)
        top_y = max(0, bottom_y - max_lines + 1)
        lines: list[str] = []
        buf = ctypes.create_unicode_buffer(width + 1)
        read_n = wintypes.DWORD(0)
        for row in range(top_y, bottom_y + 1):
            if k32.ReadConsoleOutputCharacterW(
                handle, buf, width, _COORD(0, row), ctypes.byref(read_n)
            ):
                lines.append(buf.value[: int(read_n.value)].rstrip())
        return "\n".join(lines)
    except Exception:  # noqa: BLE001
        return ""


def _read_gemini_session_error(project_root: Path, since_ts: float) -> str:
    """Inspect recent Gemini CLI chat JSONL for API/model/quota error events emitted after `since_ts`."""
    try:
        tmp_root = Path.home() / ".gemini" / "tmp"
        if not tmp_root.is_dir():
            return ""
        from datetime import datetime

        resolved_proj = str(project_root.resolve()).lower()
        proj_slug = project_root.name.lower()
        cand_dirs: list[Path] = []
        for sub in tmp_root.iterdir():
            if not sub.is_dir():
                continue
            pr_file = sub / ".project_root"
            if pr_file.exists():
                try:
                    if pr_file.read_text(encoding="utf-8-sig").strip().lower() == resolved_proj:
                        cand_dirs.insert(0, sub / "chats")
                        continue
                except OSError:
                    pass
            if sub.name.lower() == proj_slug:
                cand_dirs.append(sub / "chats")

        for chats_dir in cand_dirs:
            if not chats_dir.is_dir():
                continue
            files = sorted(
                chats_dir.glob("session-*.jsonl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for jf in files[:2]:
                if jf.stat().st_mtime < since_ts - 2.0:
                    continue
                tail = jf.read_text(encoding="utf-8", errors="replace").splitlines()[-16:]
                for raw in reversed(tail):
                    if '"type":"error"' not in raw and '"type": "error"' not in raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict) or obj.get("type") != "error":
                        continue
                    ts_val = str(obj.get("timestamp") or "")
                    if ts_val:
                        try:
                            ev_epoch = datetime.fromisoformat(
                                ts_val.replace("Z", "+00:00")
                            ).timestamp()
                            if ev_epoch < since_ts - 2.0:
                                continue
                        except ValueError:
                            pass
                    content = str(obj.get("content") or "").strip()
                    if content:
                        return content
    except Exception:  # noqa: BLE001
        pass
    return ""


_FATAL_FAILURE_KINDS = (
    "quota_exceeded",
    "rate_limit",
    "auth_error",
    "model_unavailable",
    "token_limit",
    "network_error",
    "api_error",
    "interrupted",
    "cli_error",
)
_BUSY_CONSOLE_TOKENS = (
    "thinking",
    "working",
    "running",
    "generating",
    "auditing",
    "testing",
    "streaming",
    "playwright",
    "chromium",
    "puppeteer",
    "selenium",
    "launching",
    "browser",
    "esc to cancel",
    "ctrl+c interrupt",
    "ctrl+c to interrupt",
)


def _workflow_activity_stamp(workflow_dir: Path) -> tuple[float, int]:
    """Return latest mtime + file count under generated_tests/ and audit_report.json."""
    latest = 0.0
    count = 0
    for target in (workflow_dir / "audit_report.json", workflow_dir / "audit.md"):
        try:
            if target.exists():
                latest = max(latest, target.stat().st_mtime)
        except OSError:
            pass
    tests_dir = workflow_dir / "generated_tests"
    try:
        if tests_dir.is_dir():
            for child in tests_dir.rglob("*"):
                if child.is_file():
                    count += 1
                    latest = max(latest, child.stat().st_mtime)
    except OSError:
        pass
    return latest, count


def _complete_watcher_audit(
    project_root: Path,
    workflow_dir: Path,
    audit: dict,
    iteration: int,
    started: float,
    source: str,
    pre_snapshot: dict[str, str],
    req_id: str,
    rev_label: str,
) -> dict:
    """Finalize audit, transition session_state, write feedback prompt if needed, and signal done."""
    summary = coordinator.finalize_audit_outputs(
        project_root=project_root,
        workflow_dir=workflow_dir,
        audit=audit,
        iteration=iteration,
        duration_sec=max(0.0, time.time() - started),
        source=source,
        mock=False,
        pre_review_snapshot=pre_snapshot,
        request_id=req_id,
    )
    verdict = summary["verdict"]
    (workflow_dir / ".review_pending").unlink(missing_ok=True)
    if verdict == "approved":
        coordinator.mark_review_approved(
            project_root, workflow_dir, iteration, request_id=req_id
        )
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_APPROVED,
            iteration=iteration,
            request_id=req_id,
            active_role="user",
        )
    elif verdict == "needs_user_input":
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_NEEDS_USER_INPUT,
            iteration=iteration,
            request_id=req_id,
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
            request_id=req_id,
            active_role="developer",
        )
    coordinator.write_done_signal(
        workflow_dir,
        {
            "status": "ok",
            "verdict": verdict,
            "summary": str(audit.get("summary") or "")[:300],
            "issue_count": summary["issue_count"],
            "warning_count": summary["warning_count"],
            "repeated_count": summary["repeated_count"],
            "request_id": req_id,
        },
        request_id=req_id,
    )
    return summary


def _run_single_interactive_pane_iteration(
    project_root: Path,
    iteration: int,
    timeout: int,
    request_id: str | None = None,
    handoff_mode: str = "sync_hook",
    resume_last: bool = False,
    persistent: bool = False,
    existing_proc: Any = None,
    keep_alive_on_changes: bool = False,
    _proc_holder: dict[str, Any] | None = None,
) -> tuple[int, str | None, str]:
    """Run one interactive Reviewer CLI iteration in the current standalone pane."""
    workflow_dir = project_root / ".workflow"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    write_heartbeat(workflow_dir)
    req_id = request_id or f"pane-{iteration}-{int(time.time())}"
    config = coordinator.load_project_config(workflow_dir)
    effective_timeout = max(1, int(config.get("timeout", timeout) or timeout))

    settings = coordinator.load_a2a_settings()
    rev_adapter, rev_bin, rev_cfg = coordinator.resolve_role_runtime("reviewer", settings)
    rev_tag = rev_adapter.display_name.upper()
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW(
                f"A2A {rev_tag} Reviewer - {project_root.name} (Iter {iteration})"
            )
        except Exception:  # noqa: BLE001
            pass

    reused_live = existing_proc is not None and existing_proc.poll() is None
    mode_label = (
        "LIVE OPEN SESSION"
        if reused_live
        else ("RESUMING SESSION" if resume_last else "NEW SESSION")
    )
    print("============================================================", flush=True)
    print(f"  {rev_tag} INTERACTIVE REVIEWER (Iteration {iteration} · {mode_label})", flush=True)
    print(f"  Project: {project_root}", flush=True)
    print(f"  Model:   {rev_cfg['model'] or 'default'} | Effort: {rev_cfg['reasoning_effort'] or 'default'}", flush=True)
    print("============================================================\n", flush=True)

    prompt_path = workflow_dir / ".review_task_prompt.md"
    if not prompt_path.exists() or iteration > 1:
        coordinator.write_review_task_prompt(
            project_root, workflow_dir, iteration, config, interactive=True
        )
    short_prompt = (
        f"Read .workflow/.review_task_prompt.md for Iteration {iteration} — "
        "audit code against .workflow/requirement.md, generate and run tests ONLY in .workflow/generated_tests/, "
        "write the validated JSON report to .workflow/audit_report.json, and end with the JSON summary block."
    )

    pre_snapshot = coordinator.compute_file_snapshot(project_root)
    ext_snap = coordinator._external_backup_dir(project_root, req_id) / "_snapshot.json"
    if not ext_snap.exists():
        coordinator.backup_pre_review_files(
            project_root, workflow_dir, pre_snapshot, request_id=req_id
        )

    audit_path = workflow_dir / "audit_report.json"
    audit_mtime_before = audit_path.stat().st_mtime if audit_path.exists() else 0.0
    audit_md_path = workflow_dir / "audit.md"
    audit_md_mtime_before = audit_md_path.stat().st_mtime if audit_md_path.exists() else 0.0
    scoped_done = coordinator.done_path_for(workflow_dir, req_id)
    legacy_done = workflow_dir / ".review_done.json"

    env = os.environ.copy()
    env["A2A_ACTIVE_ROLE"] = "reviewer"
    env["A2A_REQUEST_ID"] = req_id

    coordinator.transition_session_state(
        workflow_dir,
        coordinator.STATE_REVIEWER_ACTIVE,
        iteration=iteration,
        request_id=req_id,
        active_role="reviewer",
    )
    coordinator.append_log(
        "watcher",
        f"{'Reusing live open' if reused_live else 'Launched interactive standalone'} Reviewer pane for {project_root} "
        f"(cli={rev_cfg['cli']}, iteration={iteration}, request_id={req_id}).",
    )

    started = time.time()
    use_resume = False
    if reused_live:
        proc = existing_proc
    else:
        use_resume = bool(resume_last and rev_adapter.supports_session_resume)
        cmd = rev_adapter.build_interactive_cmd(
            rev_bin,
            model=rev_cfg["model"],
            reasoning_effort=rev_cfg["reasoning_effort"],
            initial_prompt=short_prompt,
            resume_last=use_resume,
            role="reviewer",
        )
        proc = subprocess.Popen(cmd, cwd=str(project_root), env=env)
    if _proc_holder is not None:
        _proc_holder["proc"] = proc
    pid_path = workflow_dir / ".active_pid.json"
    coordinator.atomic_write_json(
        pid_path,
        {"pid": proc.pid, "label": f"{rev_adapter.display_name} (iter {iteration})", "started_at": started},
    )

    def _read_matching_done() -> dict | None:
        for cand in (scoped_done, legacy_done):
            if cand.exists():
                try:
                    d = json.loads(cand.read_text(encoding="utf-8-sig"))
                    if isinstance(d, dict) and d.get("request_id") == req_id:
                        return d
                except (OSError, json.JSONDecodeError):
                    pass
        # If codex_stop_review.wait_for_review_done already consumed .review_done_<req_id>.json,
        # session_state.json still holds the completed verdict for this exact req_id.
        sess_now = coordinator.load_session_state(workflow_dir)
        st_name = str(sess_now.get("state") or "").upper()
        if sess_now.get("request_id") == req_id and st_name in (
            coordinator.STATE_APPROVED,
            coordinator.STATE_CHANGES_REQUESTED,
            coordinator.STATE_NEEDS_USER_INPUT,
        ):
            verdict_map = {
                coordinator.STATE_APPROVED: "approved",
                coordinator.STATE_CHANGES_REQUESTED: "changes_requested",
                coordinator.STATE_NEEDS_USER_INPUT: "needs_user_input",
            }
            audit_obj: dict[str, Any] = {}
            if audit_path.exists():
                try:
                    audit_obj = json.loads(audit_path.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    audit_obj = {}
            issues_list = audit_obj.get("issues") if isinstance(audit_obj, dict) else None
            return {
                "status": "ok",
                "verdict": verdict_map[st_name],
                "issue_count": len(issues_list) if isinstance(issues_list, list) else 0,
                "request_id": req_id,
            }
        # If approved_ack already cleaned session_state.json, match .final_approved or fresh audit.md.
        final_ack = workflow_dir / ".final_approved"
        if final_ack.exists():
            try:
                ack_obj = json.loads(final_ack.read_text(encoding="utf-8-sig"))
                if isinstance(ack_obj, dict) and ack_obj.get("request_id") == req_id:
                    return {
                        "status": "ok",
                        "verdict": "approved",
                        "issue_count": 0,
                        "request_id": req_id,
                    }
            except (OSError, json.JSONDecodeError):
                pass
        if (
            not (workflow_dir / ".review_pending").exists()
            and audit_md_path.exists()
            and audit_md_path.stat().st_mtime > audit_md_mtime_before
        ):
            parsed_md = coordinator.parse_audit_markdown_summary(audit_md_path)
            if parsed_md and parsed_md.get("verdict") == "approved":
                return {
                    "status": "ok",
                    "verdict": "approved",
                    "issue_count": 0,
                    "request_id": req_id,
                }
        # If Developer already finished fixes and queued the next iteration's .review_request.json,
        # exit this iteration cleanly so persistent loop advances immediately.
        req_sig = workflow_dir / ".review_request.json"
        if req_sig.exists():
            try:
                nxt = json.loads(req_sig.read_text(encoding="utf-8-sig"))
                if isinstance(nxt, dict) and nxt.get("request_id") != req_id:
                    return {
                        "status": "ok",
                        "verdict": "changes_requested",
                        "issue_count": 0,
                        "request_id": req_id,
                    }
            except (OSError, json.JSONDecodeError):
                pass
        return None

    swap_signal = workflow_dir / ".reviewer_changed.json"
    abort_signal = workflow_dir / f".abort_review_{req_id}"
    last_console_scan = started
    last_hb = 0.0
    last_fatal_hit: str = ""
    last_screen_text: str = ""
    last_disk_stamp = _workflow_activity_stamp(workflow_dir)
    last_activity_at = started
    retried_fresh = False
    enter_nudged = False

    try:
        while True:
            now_hb = time.time()
            if now_hb - last_hb >= HEARTBEAT_INTERVAL:
                write_heartbeat(workflow_dir)
                last_hb = now_hb

            if (workflow_dir / ".stop_requested").exists():
                coordinator.kill_process_tree(proc.pid)
                coordinator.restore_source_violations(
                    project_root, workflow_dir, pre_snapshot, request_id=req_id
                )
                (workflow_dir / ".review_pending").unlink(missing_ok=True)
                coordinator.write_done_signal(
                    workflow_dir,
                    {"status": "error", "error": "Stopped by user.", "request_id": req_id},
                    request_id=req_id,
                )
                print(f"\n[{ts()}] Stopped by user.", flush=True)
                return 130, None, rev_cfg["cli"]

            if swap_signal.exists() or abort_signal.exists():
                coordinator.kill_process_tree(proc.pid)
                coordinator.restore_source_violations(
                    project_root, workflow_dir, pre_snapshot, request_id=req_id
                )
                (workflow_dir / ".review_pending").unlink(missing_ok=True)
                abort_signal.unlink(missing_ok=True)
                swap_signal.unlink(missing_ok=True)
                msg = "Reviewer switched mid-review; handing off cleanly."
                coordinator.write_done_signal(
                    workflow_dir,
                    {"status": "error", "error": msg, "error_kind": "reviewer_changed", "request_id": req_id},
                    request_id=req_id,
                )
                print(f"\n[{ts()}] {msg}", flush=True)
                return 0, None, rev_cfg["cli"]

            done_data = _read_matching_done()
            if done_data is not None:
                verdict_raw = str(done_data.get("verdict") or "").lower()
                verdict = verdict_raw.upper() or str(done_data.get("status") or "done").upper()
                issues = done_data.get("issue_count", 0)
                if verdict_raw == "approved":
                    (workflow_dir / ".watcher_heartbeat").unlink(missing_ok=True)
                    if persistent:
                        time.sleep(1.0)
                        if proc.poll() is None:
                            coordinator.kill_process_tree(proc.pid)
                    elif type(proc).__name__ == "Popen":
                        while proc.poll() is None:
                            if (workflow_dir / ".stop_requested").exists():
                                coordinator.kill_process_tree(proc.pid)
                                break
                            time.sleep(0.5)
                    print(
                        f"\n[{ts()}] === {rev_tag} REVIEW COMPLETE: {verdict} ({issues} issue(s)) ===",
                        flush=True,
                    )
                    return 0, "approved", rev_cfg["cli"]

                if not keep_alive_on_changes:
                    time.sleep(1.0)
                    if proc.poll() is None:
                        coordinator.kill_process_tree(proc.pid)
                print(
                    f"\n[{ts()}] === {rev_tag} REVIEW COMPLETE: {verdict} ({issues} issue(s)) ===",
                    flush=True,
                )
                if handoff_mode == "async_terminal":
                    sys.stdout.write("\a")
                    sys.stdout.flush()
                    print(
                        f"[{ts()}] See .workflow/audit.md — feedback ready for Developer CLI.",
                        flush=True,
                    )
                    time.sleep(2.0)
                rc = 0 if done_data.get("status") != "error" else 1
                return rc, verdict_raw.lower() or None, rev_cfg["cli"]

            now_t = time.time()
            if (now_t - started) >= 2.0 and (now_t - last_console_scan) >= 1.0:
                last_console_scan = now_t
                screen_tail = _read_console_tail_text(28)
                gemini_err = (
                    _read_gemini_session_error(project_root, started)
                    if rev_cfg["cli"] == "gemini"
                    else ""
                )
                classified = coordinator.classify_cli_failure(
                    f"{gemini_err}\n{screen_tail}" if gemini_err else screen_tail
                )
                immediate_gemini = bool(gemini_err and classified)
                if classified and classified["kind"] in _FATAL_FAILURE_KINDS:
                    sig_key = f"{classified['kind']}:{classified['summary']}"
                    if immediate_gemini or last_fatal_hit == sig_key:
                        coordinator.kill_process_tree(proc.pid)
                        coordinator.restore_source_violations(
                            project_root, workflow_dir, pre_snapshot, request_id=req_id
                        )
                        (workflow_dir / ".review_pending").unlink(missing_ok=True)
                        err = f"{rev_adapter.display_name}: {classified['summary']}"
                        coordinator.transition_session_state(
                            workflow_dir,
                            coordinator.STATE_INTERRUPTED,
                            iteration=iteration,
                            request_id=req_id,
                            interrupted_from=coordinator.STATE_REVIEWER_ACTIVE,
                            active_role="user",
                            error=err,
                            error_kind=classified["kind"],
                        )
                        coordinator.write_done_signal(
                            workflow_dir,
                            {
                                "status": "error",
                                "error": err,
                                "error_kind": classified["kind"],
                                "request_id": req_id,
                            },
                            request_id=req_id,
                        )
                        print(f"\n[{ts()}] [{classified['kind'].upper()}] {err}", flush=True)
                        return 1, None, rev_cfg["cli"]
                    last_fatal_hit = sig_key
                else:
                    last_fatal_hit = ""

                disk_stamp = _workflow_activity_stamp(workflow_dir)
                stripped_screen = screen_tail.strip()
                if stripped_screen and (
                    stripped_screen != last_screen_text or disk_stamp != last_disk_stamp
                ):
                    last_screen_text = stripped_screen
                    last_disk_stamp = disk_stamp
                    last_activity_at = now_t
                else:
                    disk_fresh = (
                        audit_path.exists()
                        and audit_path.stat().st_mtime > audit_mtime_before
                        and (now_t - max(audit_path.stat().st_mtime, last_activity_at)) >= 6.0
                    )
                    screen_audit = None
                    if (
                        not disk_fresh
                        and stripped_screen
                        and (now_t - started) >= 12.0
                        and (now_t - last_activity_at) >= 6.0
                        and not any(tok in stripped_screen.lower() for tok in _BUSY_CONSOLE_TOKENS)
                    ):
                        screen_audit = coordinator.extract_audit_from_text(stripped_screen)
                    captured = False
                    if disk_fresh or screen_audit is not None:
                        try:
                            audit = (
                                coordinator.load_and_validate_audit(audit_path)
                                if disk_fresh
                                else screen_audit
                            )
                            summary = _complete_watcher_audit(
                                project_root,
                                workflow_dir,
                                audit,
                                iteration,
                                started,
                                f"{rev_cfg['cli']}-interactive",
                                pre_snapshot,
                                req_id,
                                rev_adapter.display_name,
                            )
                            verdict = summary["verdict"]
                            if not keep_alive_on_changes or verdict in ("approved", "needs_user_input"):
                                if verdict == "approved":
                                    (workflow_dir / ".watcher_heartbeat").unlink(missing_ok=True)
                                if not keep_alive_on_changes or persistent:
                                    coordinator.kill_process_tree(proc.pid)
                            print(
                                f"\n[{ts()}] === {rev_tag} REVIEW COMPLETE ({'disk' if disk_fresh else 'screen'} capture): {verdict.upper()} ({summary['issue_count']} issue(s)) ===",
                                flush=True,
                            )
                            return 0, verdict, rev_cfg["cli"]
                        except (OSError, RuntimeError):
                            captured = False
                    if (
                        reused_live
                        and not enter_nudged
                        and rev_cfg["cli"] != "kilocode"
                        and not disk_fresh
                        and last_activity_at == started
                        and (now_t - started) >= 10.0
                    ):
                        enter_nudged = True
                        try:
                            bridge_req_dir = Path.home() / ".gemini" / "config" / "bridge_requests"
                            bridge_req_dir.mkdir(parents=True, exist_ok=True)
                            coordinator.atomic_write_json(
                                bridge_req_dir / f"inject-enter-{req_id}.json",
                                {
                                    "id": f"inject-enter-{req_id}",
                                    "action": "inject_reviewer_prompt",
                                    "cwd": str(project_root),
                                    "request_id": req_id,
                                    "iteration": iteration,
                                    "enter_only": True,
                                    "timestamp": now_t,
                                },
                            )
                        except OSError:
                            pass
                    if not captured and stripped_screen and (now_t - started) >= 30.0:
                        low_screen = stripped_screen.lower()
                        shows_busy = any(tok in low_screen for tok in _BUSY_CONSOLE_TOKENS)
                        idle_limit = 180.0 if shows_busy else 75.0
                        if (now_t - last_activity_at) >= idle_limit:
                            coordinator.kill_process_tree(proc.pid)
                            coordinator.restore_source_violations(
                                project_root, workflow_dir, pre_snapshot, request_id=req_id
                            )
                            (workflow_dir / ".review_pending").unlink(missing_ok=True)
                            err_kind = classified["kind"] if classified else "stalled"
                            err = (
                                f"{rev_adapter.display_name}: {classified['summary']}"
                                if classified
                                else f"{rev_adapter.display_name} stopped responding or sat idle at prompt without completing Iteration {iteration}."
                            )
                            coordinator.transition_session_state(
                                workflow_dir,
                                coordinator.STATE_INTERRUPTED,
                                iteration=iteration,
                                request_id=req_id,
                                interrupted_from=coordinator.STATE_REVIEWER_ACTIVE,
                                active_role="user",
                                error=err,
                                error_kind=err_kind,
                            )
                            coordinator.write_done_signal(
                                workflow_dir,
                                {
                                    "status": "error",
                                    "error": err,
                                    "error_kind": err_kind,
                                    "request_id": req_id,
                                },
                                request_id=req_id,
                            )
                            print(f"\n[{ts()}] [INTERRUPTED] {err}", flush=True)
                            return 1, None, rev_cfg["cli"]

            if (time.time() - started) > effective_timeout:
                coordinator.kill_process_tree(proc.pid)
                coordinator.restore_source_violations(
                    project_root, workflow_dir, pre_snapshot, request_id=req_id
                )
                (workflow_dir / ".review_pending").unlink(missing_ok=True)
                err = f"{rev_adapter.display_name} interactive review timed out after {effective_timeout}s."
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    iteration=iteration,
                    request_id=req_id,
                    interrupted_from=coordinator.STATE_REVIEW_PENDING,
                    active_role="user",
                    error=err,
                )
                coordinator.write_done_signal(
                    workflow_dir,
                    {"status": "error", "error": err, "request_id": req_id},
                    request_id=req_id,
                )
                print(f"\n[{ts()}] [ERROR] {err}", flush=True)
                return 1, None, rev_cfg["cli"]

            if proc.poll() is not None:
                exit_rc = proc.returncode
                if (
                    use_resume
                    and not retried_fresh
                    and exit_rc not in (None, 0)
                    and (time.time() - started) < 4.0
                    and not (workflow_dir / ".stop_requested").exists()
                ):
                    retried_fresh = True
                    use_resume = False
                    fresh_cmd = rev_adapter.build_interactive_cmd(
                        rev_bin,
                        model=rev_cfg["model"],
                        reasoning_effort=rev_cfg["reasoning_effort"],
                        initial_prompt=short_prompt,
                        resume_last=False,
                        role="reviewer",
                    )
                    started = time.time()
                    proc = subprocess.Popen(fresh_cmd, cwd=str(project_root), env=env)
                    coordinator.atomic_write_json(
                        pid_path,
                        {"pid": proc.pid, "label": f"{rev_adapter.display_name} (iter {iteration})", "started_at": started},
                    )
                    continue
                time.sleep(0.3)
                done_data = _read_matching_done()
                if done_data is not None:
                    rc = 0 if done_data.get("status") != "error" else 1
                    v = str(done_data.get("verdict") or "").lower() or None
                    return rc, v, rev_cfg["cli"]
                curr_mtime = audit_path.stat().st_mtime if audit_path.exists() else 0.0
                if audit_path.exists() and curr_mtime > audit_mtime_before:
                    try:
                        audit = coordinator.load_and_validate_audit(audit_path)
                        summary = _complete_watcher_audit(
                            project_root,
                            workflow_dir,
                            audit,
                            iteration,
                            started,
                            f"{rev_cfg['cli']}-interactive",
                            pre_snapshot,
                            req_id,
                            rev_adapter.display_name,
                        )
                        return 0, summary["verdict"], rev_cfg["cli"]
                    except Exception:  # noqa: BLE001
                        pass
                coordinator.restore_source_violations(
                    project_root, workflow_dir, pre_snapshot, request_id=req_id
                )
                (workflow_dir / ".review_pending").unlink(missing_ok=True)
                exit_classified = coordinator.classify_cli_failure(
                    _read_console_tail_text(28), exit_rc
                )
                err = (
                    f"{rev_adapter.display_name}: {exit_classified['summary']}"
                    if exit_classified
                    else "Reviewer window closed before review completed."
                )
                err_kind = exit_classified["kind"] if exit_classified else ""
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    iteration=iteration,
                    request_id=req_id,
                    interrupted_from=coordinator.STATE_REVIEW_PENDING,
                    active_role="user",
                    error=err,
                    error_kind=err_kind,
                )
                done_err = {"status": "error", "error": err, "request_id": req_id}
                if err_kind:
                    done_err["error_kind"] = err_kind
                coordinator.write_done_signal(
                    workflow_dir,
                    done_err,
                    request_id=req_id,
                )
                print(f"\n[{ts()}] [ERROR] {err}", flush=True)
                return 1, None, rev_cfg["cli"]

            time.sleep(0.4)
    finally:
        if pid_path.exists():
            try:
                cur = json.loads(pid_path.read_text(encoding="utf-8-sig"))
                if isinstance(cur, dict) and cur.get("pid") == proc.pid:
                    pid_path.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                pass


def _trigger_open_kilo_iteration(
    project_root: Path,
    workflow_dir: Path,
    req_id: str | None,
    iteration: int,
    timeout_wait: float | None = None,
) -> bool:
    """Deliver Iteration 2+ prompt into an already-open Kilo Code TUI via its A2A plugin."""
    effective_req_id = req_id or f"kilo-{iteration}-{int(time.time())}"
    config = coordinator.load_project_config(workflow_dir)
    coordinator.write_review_task_prompt(
        project_root, workflow_dir, iteration, config, interactive=True
    )
    pending_file = workflow_dir / ".review_pending"
    if not pending_file.exists():
        coordinator.atomic_write_json(
            pending_file,
            {
                "request_id": effective_req_id,
                "iteration": iteration,
                "reviewer_cli": "kilocode",
                "handoff_mode": "sync_hook",
                "timestamp": time.time(),
            },
        )
    short_prompt = (
        f"Read .workflow/.review_task_prompt.md for Iteration {iteration} — "
        "audit code against .workflow/requirement.md, generate and run tests ONLY in .workflow/generated_tests/, "
        "write the validated JSON report to .workflow/audit_report.json, and end with the JSON summary block."
    )
    trig_path = workflow_dir / ".kilo_prompt_trigger.json"
    ack_path = workflow_dir / f".kilo_prompt_ack_{effective_req_id}.json"
    ack_path.unlink(missing_ok=True)
    coordinator.atomic_write_json(
        trig_path,
        {
            "request_id": effective_req_id,
            "iteration": iteration,
            "prompt": short_prompt,
            "timestamp": time.time(),
        },
    )
    wait_sec = (
        timeout_wait
        if timeout_wait is not None
        else float(os.environ.get("A2A_KILO_TRIGGER_TIMEOUT", "6.0") or "6.0")
    )
    deadline = time.time() + max(0.05, wait_sec)
    while time.time() < deadline:
        if ack_path.exists():
            ack_path.unlink(missing_ok=True)
            return True
        if (workflow_dir / ".stop_requested").exists():
            break
        time.sleep(0.1)
    trig_path.unlink(missing_ok=True)
    return False


def _trigger_open_bridge_reviewer_iteration(
    project_root: Path,
    workflow_dir: Path,
    req_id: str | None,
    iteration: int,
    reviewer_cli: str,
    timeout_wait: float | None = None,
) -> bool:
    """Inject Iteration 2+ prompt into an already-open VS Code Reviewer terminal without closing it."""
    bridge_alive_path = Path.home() / ".gemini" / "config" / "vscode_bridge_alive.json"
    if not coordinator.is_bridge_alive_for_cwd(
        project_root, max_age_sec=15.0, legacy_alive_path=bridge_alive_path
    ):
        return False
    effective_req_id = req_id or f"rev-{iteration}-{int(time.time())}"
    config = coordinator.load_project_config(workflow_dir)
    coordinator.write_review_task_prompt(
        project_root, workflow_dir, iteration, config, interactive=True
    )
    pending_file = workflow_dir / ".review_pending"
    if not pending_file.exists():
        coordinator.atomic_write_json(
            pending_file,
            {
                "request_id": effective_req_id,
                "iteration": iteration,
                "reviewer_cli": reviewer_cli,
                "handoff_mode": "sync_hook",
                "timestamp": time.time(),
            },
        )
    short_prompt = (
        f"Read .workflow/.review_task_prompt.md for Iteration {iteration} — "
        "audit code against .workflow/requirement.md, generate and run tests ONLY in .workflow/generated_tests/, "
        "write the validated JSON report to .workflow/audit_report.json, and end with the JSON summary block."
    )
    bridge_req_dir = Path.home() / ".gemini" / "config" / "bridge_requests"
    bridge_req_dir.mkdir(parents=True, exist_ok=True)
    req_file = bridge_req_dir / f"inject-{effective_req_id}.json"
    ack_file = workflow_dir / f".watcher_inject_ack_{effective_req_id}.json"
    ack_file.unlink(missing_ok=True)
    coordinator.atomic_write_json(
        req_file,
        {
            "id": f"inject-{effective_req_id}",
            "action": "inject_reviewer_prompt",
            "cwd": str(project_root),
            "request_id": effective_req_id,
            "iteration": iteration,
            "prompt": short_prompt,
            "timestamp": time.time(),
        },
    )
    wait_sec = (
        timeout_wait
        if timeout_wait is not None
        else float(os.environ.get("A2A_BRIDGE_INJECT_TIMEOUT", "6.0") or "6.0")
    )
    deadline = time.time() + max(0.05, wait_sec)
    while time.time() < deadline:
        if ack_file.exists():
            ack_file.unlink(missing_ok=True)
            return True
        if (workflow_dir / ".stop_requested").exists():
            break
        time.sleep(0.1)
    req_file.unlink(missing_ok=True)
    return False


def run_interactive_pane(
    project_root: Path,
    iteration: int,
    timeout: int,
    request_id: str | None = None,
    handoff_mode: str = "sync_hook",
    persistent: bool = False,
    resume_last: bool = False,
) -> int:
    """Launch real interactive Reviewer CLI in one persistent standalone pane across iterations."""
    workflow_dir = project_root / ".workflow"
    req_signal = workflow_dir / ".review_request.json"
    dev_session_file = workflow_dir / ".dev_session.json"
    curr_iter = iteration
    curr_req_id = request_id
    curr_mode = handoff_mode
    curr_resume = bool(resume_last)
    prev_rev_cli = ""
    live_proc: Any = None
    next_existing_proc: Any = None

    try:
        while True:
            proc_holder: dict[str, Any] = {}
            rc, verdict, used_cli = _run_single_interactive_pane_iteration(
                project_root,
                iteration=curr_iter,
                timeout=timeout,
                request_id=curr_req_id,
                handoff_mode=curr_mode,
                resume_last=curr_resume,
                persistent=persistent,
                existing_proc=next_existing_proc,
                keep_alive_on_changes=persistent,
                _proc_holder=proc_holder,
            )
            next_existing_proc = None
            live_proc = proc_holder.get("proc")
            prev_rev_cli = used_cli or prev_rev_cli
            if not persistent or rc != 0 or verdict in ("approved", "needs_user_input", None):
                if live_proc is not None and live_proc.poll() is None and rc != 0:
                    coordinator.kill_process_tree(live_proc.pid)
                return rc

            print(
                f"\n[{ts()}] {prev_rev_cli.upper()} staying open while Developer fixes issues "
                f"(ready for Iteration {curr_iter + 1})...",
                flush=True,
            )
            last_hb = 0.0
            while True:
                now = time.time()
                if now - last_hb >= HEARTBEAT_INTERVAL:
                    write_heartbeat(workflow_dir)
                    last_hb = now

                if (workflow_dir / ".stop_requested").exists():
                    if live_proc is not None and live_proc.poll() is None:
                        coordinator.kill_process_tree(live_proc.pid)
                    return 0

                if dev_session_file.exists():
                    try:
                        ds = json.loads(dev_session_file.read_text(encoding="utf-8-sig"))
                        if isinstance(ds, dict) and ds.get("active") is False:
                            if live_proc is not None and live_proc.poll() is None:
                                coordinator.kill_process_tree(live_proc.pid)
                            return 0
                    except (OSError, json.JSONDecodeError):
                        pass

                if req_signal.exists():
                    try:
                        req_data = json.loads(req_signal.read_text(encoding="utf-8-sig"))
                    except (OSError, json.JSONDecodeError):
                        req_data = {}
                    req_signal.unlink(missing_ok=True)
                    curr_iter = int(req_data.get("iteration", curr_iter + 1))
                    curr_req_id = req_data.get("request_id")
                    curr_mode = str(req_data.get("handoff_mode") or curr_mode)
                    settings_now = coordinator.load_a2a_settings()
                    next_cli = str(settings_now["reviewer"].get("cli") or "").lower()
                    dev_cli_now = str(settings_now["developer"].get("cli") or "").lower()
                    req_resume = req_data.get("resume")
                    same_cli_as_dev = bool(next_cli and next_cli == dev_cli_now and next_cli == "codex")

                    if (
                        next_cli == "kilocode"
                        and prev_rev_cli == "kilocode"
                        and live_proc is not None
                        and live_proc.poll() is None
                        and _trigger_open_kilo_iteration(project_root, workflow_dir, curr_req_id, curr_iter)
                    ):
                        next_existing_proc = live_proc
                        curr_resume = False
                        break

                    if (
                        next_cli
                        and next_cli == prev_rev_cli
                        and live_proc is not None
                        and live_proc.poll() is None
                        and _trigger_open_bridge_reviewer_iteration(
                            project_root, workflow_dir, curr_req_id, curr_iter, next_cli
                        )
                    ):
                        next_existing_proc = live_proc
                        curr_resume = False
                        break

                    if live_proc is not None and live_proc.poll() is None:
                        coordinator.kill_process_tree(live_proc.pid)
                        live_proc = None
                    if next_cli == "kilocode":
                        # Kilo CLI ignores --prompt when --continue is passed; launch fresh if not triggered in-process.
                        curr_resume = False
                    else:
                        curr_resume = (
                            bool(req_resume)
                            if req_resume is not None
                            else bool(next_cli and next_cli == prev_rev_cli and not same_cli_as_dev)
                        )
                    break

                time.sleep(0.4)
    except KeyboardInterrupt:
        print(f"\n[{ts()}] Reviewer pane closed.", flush=True)
        return 130
    finally:
        (workflow_dir / ".watcher_heartbeat").unlink(missing_ok=True)


def handle_single_review(
    project_root: Path,
    iteration: int,
    timeout: int,
    request_id: str | None = None,
) -> int:
    """Execute one Codex review + test run visibly in the current VS Code pane."""
    rev_cli = str(coordinator.load_a2a_settings()["reviewer"].get("cli") or "codex").upper()
    print("============================================================", flush=True)
    print(f"  {rev_cli} REVIEWER & TESTER (Iteration {iteration})", flush=True)
    print(f"  Project: {project_root}", flush=True)
    print("============================================================", flush=True)
    print(
        f"\n[{ts()}] >>> Starting {rev_cli} Review & Test (Iteration {iteration}) <<<\n",
        flush=True,
    )
    return execute_review_cycle(project_root, iteration, timeout, request_id=request_id)


def watch_loop(project_root: Path, timeout: int = 300, once: bool = False) -> int:
    """Poll for review requests from agy's Stop hook and execute Codex visibly."""
    workflow_dir = project_root / ".workflow"
    req_signal = workflow_dir / ".review_request.json"
    done_signal = workflow_dir / ".review_done.json"

    rev_cli = str(coordinator.load_a2a_settings()["reviewer"].get("cli") or "codex").upper()
    print("============================================================", flush=True)
    print(f"  {rev_cli} REVIEWER & TESTER (VS Code Tab 2 Watcher)", flush=True)
    print(f"  Project: {project_root}", flush=True)
    print("  Waiting for Developer CLI to finish coding... (Ctrl+C to stop)", flush=True)
    print("============================================================", flush=True)

    last_hb = 0.0
    try:
        while True:
            now = time.time()
            if now - last_hb >= HEARTBEAT_INTERVAL:
                write_heartbeat(workflow_dir)
                last_hb = now

            if req_signal.exists():
                try:
                    req_data = json.loads(req_signal.read_text(encoding="utf-8-sig"))
                except (json.JSONDecodeError, OSError):
                    req_data = {"iteration": 1}

                iteration = int(req_data.get("iteration", 1))
                request_id = req_data.get("request_id")
                req_signal.unlink(missing_ok=True)
                done_signal.unlink(missing_ok=True)

                rev_cli = str(coordinator.load_a2a_settings()["reviewer"].get("cli") or "reviewer").upper()
                print(
                    f"\n[{ts()}] >>> Developer finished! Starting {rev_cli} Review & Test (Iteration {iteration}) <<<\n",
                    flush=True,
                )
                execute_review_cycle(
                    project_root, iteration, timeout, request_id=request_id
                )

                if once:
                    return 0

                print(
                    f"\n[{ts()}] Waiting for Developer's next update...",
                    flush=True,
                )

            time.sleep(0.5)
    except KeyboardInterrupt:
        print(f"\n[{ts()}] Codex watcher stopped.", flush=True)
        return 0
    finally:
        (workflow_dir / ".watcher_heartbeat").unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Watch a project folder and visibly run Codex review + tests."
    )
    parser.add_argument(
        "--workdir",
        type=Path,
        default=Path("."),
        help="Project directory to watch (default: current directory).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Timeout per Codex review run in seconds (default: 300).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Handle one review request and exit (useful for testing).",
    )
    parser.add_argument(
        "--iteration",
        type=int,
        default=0,
        help="Run a single review iteration immediately and exit (used by VS Code bridge).",
    )
    parser.add_argument(
        "--request-id",
        default=None,
        help="Optional request_id to echo into .review_done.json.",
    )
    parser.add_argument(
        "--interactive-pane",
        action="store_true",
        help="Launch the real interactive Reviewer CLI inside a standalone split/popup pane.",
    )
    parser.add_argument(
        "--handoff-mode",
        default="sync_hook",
        choices=("sync_hook", "async_terminal"),
        help="Handoff mode when invoked from standalone terminal hook.",
    )
    parser.add_argument(
        "--persistent",
        action="store_true",
        help="Keep standalone interactive pane alive across iterations, resuming the same Reviewer session.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume the previous Reviewer CLI session when restarting an interrupted iteration.",
    )
    args = parser.parse_args()
    if args.interactive_pane:
        return run_interactive_pane(
            args.workdir.resolve(),
            iteration=max(1, int(args.iteration or 1)),
            timeout=args.timeout,
            request_id=args.request_id,
            handoff_mode=args.handoff_mode,
            persistent=args.persistent,
            resume_last=args.resume,
        )
    if args.iteration > 0:
        return handle_single_review(
            args.workdir.resolve(),
            iteration=args.iteration,
            timeout=args.timeout,
            request_id=args.request_id,
        )
    return watch_loop(args.workdir.resolve(), timeout=args.timeout, once=args.once)


if __name__ == "__main__":
    sys.exit(main())
