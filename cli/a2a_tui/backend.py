"""Backend integration facade connecting the TUI cleanly to existing A2A modules.

Reads only real workspace/global state from `coordinator`, `providers`, and `a2a_toggle`.
Never duplicates orchestration loops or injects synthetic dashboard metrics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import time
from typing import Any

import a2a_toggle
import coordinator
import providers


PIPELINE_STAGES: tuple[tuple[str, str], ...] = (
    ("DEVELOPER_ACTIVE", "1 Dev Coding"),
    ("REVIEW_PENDING", "2 Handoff"),
    ("REVIEWER_ACTIVE", "3 Review & Tests"),
    ("CHANGES_REQUESTED", "4 Fixes Needed"),
    ("APPROVED", "5 Approved"),
)


@dataclass
class WorkspaceSnapshot:
    workdir: Path
    global_enabled: bool
    project_enabled: bool
    settings: dict[str, dict[str, str]]
    project_config: dict[str, Any]
    session_state: dict[str, Any]
    bridge_alive: bool
    watcher_alive: bool
    pending_review: dict[str, Any] | None
    audit_report: dict[str, Any] | None
    audit_markdown: str
    requirement_markdown: str
    generated_test_files: list[str] = field(default_factory=list)
    backup_exists: bool = False
    active_pid: dict[str, Any] | None = None
    refreshed_at: float = field(default_factory=time.time)

    @property
    def effective_enabled(self) -> bool:
        return self.global_enabled and self.project_enabled

    @property
    def workflow_dir(self) -> Path:
        return self.workdir / ".workflow"

    @property
    def state_name(self) -> str:
        return str(self.session_state.get("state") or coordinator.STATE_IDLE)

    @property
    def iteration(self) -> int:
        return int(self.session_state.get("iteration") or 0)

    @property
    def max_iterations(self) -> int:
        return int(self.project_config.get("max_iterations") or 0)

    @property
    def verdict(self) -> str:
        if isinstance(self.audit_report, dict) and self.audit_report.get("verdict"):
            return str(self.audit_report["verdict"])
        return "none"

    @property
    def tests_summary(self) -> dict[str, Any]:
        if isinstance(self.audit_report, dict) and isinstance(
            self.audit_report.get("tests_run"), dict
        ):
            return self.audit_report["tests_run"]
        return {}

    @property
    def issues(self) -> list[dict[str, Any]]:
        if isinstance(self.audit_report, dict) and isinstance(
            self.audit_report.get("issues"), list
        ):
            return [i for i in self.audit_report["issues"] if isinstance(i, dict)]
        return []


def _read_json_optional(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _read_text_optional(path: Path, max_chars: int = 16000) -> str:
    if not path.exists():
        return ""
    try:
        text = path.read_text(encoding="utf-8-sig")
        if len(text) > max_chars:
            return text[:max_chars] + "\n\n... [truncated]"
        return text
    except OSError:
        return ""


def load_workspace_snapshot(workdir: Path) -> WorkspaceSnapshot:
    """Gather an honest, up-to-date snapshot of workspace + global A2A state."""
    root = workdir.resolve()
    wf = root / ".workflow"
    coordinator.clear_stale_review_pending(root, wf)

    global_enabled = not a2a_toggle.DISABLED_FLAG.exists()
    project_enabled = not (wf / ".a2a_disabled").exists()
    settings = coordinator.load_a2a_settings()
    project_config = coordinator.load_project_config(wf)
    session_state = coordinator.load_session_state(wf)
    bridge_alive = a2a_toggle.is_bridge_alive(root)

    watcher_alive = False
    hb_path = wf / ".watcher_heartbeat"
    if hb_path.exists():
        try:
            watcher_alive = (time.time() - hb_path.stat().st_mtime) <= 12.0
        except OSError:
            watcher_alive = False

    pending_review = _read_json_optional(wf / ".review_pending")
    audit_report = _read_json_optional(wf / "audit_report.json")
    audit_markdown = _read_text_optional(wf / "audit.md")
    if not audit_report and audit_markdown:
        md_parsed = coordinator.parse_audit_markdown_summary(wf / "audit.md")
        if md_parsed:
            audit_report = md_parsed
            if not session_state.get("state") or session_state.get("state") == coordinator.STATE_IDLE:
                if md_parsed.get("verdict") == "approved":
                    session_state = {
                        **session_state,
                        "state": coordinator.STATE_APPROVED,
                        "iteration": md_parsed.get("iteration", 1),
                        "active_role": "user",
                    }
    requirement_markdown = _read_text_optional(wf / "requirement.md")
    active_pid = _read_json_optional(wf / ".active_pid.json")

    gen_dir = wf / "generated_tests"
    generated_test_files: list[str] = []
    if gen_dir.exists() and gen_dir.is_dir():
        try:
            generated_test_files = sorted(
                p.relative_to(gen_dir).as_posix()
                for p in gen_dir.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts
            )
        except OSError:
            generated_test_files = []

    req_id = str(session_state.get("request_id") or "") or None
    ext_dir = coordinator._external_backup_dir(root, request_id=req_id)
    backup_exists = ext_dir.exists() and (ext_dir / "_snapshot.json").exists()

    return WorkspaceSnapshot(
        workdir=root,
        global_enabled=global_enabled,
        project_enabled=project_enabled,
        settings=settings,
        project_config=project_config,
        session_state=session_state,
        bridge_alive=bridge_alive,
        watcher_alive=watcher_alive,
        pending_review=pending_review,
        audit_report=audit_report,
        audit_markdown=audit_markdown,
        requirement_markdown=requirement_markdown,
        generated_test_files=generated_test_files,
        backup_exists=backup_exists,
        active_pid=active_pid,
    )


def discover_providers(
    settings: dict[str, dict[str, str]] | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Run provider discovery with cached or fresh probes via providers.discover_all_providers."""
    cfg = settings or coordinator.load_a2a_settings()
    exes: dict[str, str] = {}
    for role in ("developer", "reviewer"):
        rc = cfg.get(role) or {}
        if rc.get("cli") and rc.get("executable"):
            exes[rc["cli"]] = rc["executable"]
    return providers.discover_all_providers(executables=exes, refresh=refresh)


def save_role_selections(
    dev_selection: dict[str, str],
    rev_selection: dict[str, str],
    catalogs: list[dict[str, Any]] | None = None,
    enable_a2a: bool = True,
    workdir: Path | None = None,
) -> tuple[bool, str, dict[str, dict[str, str]]]:
    """Validate and persist Developer + Reviewer role configs without storing secrets."""
    by_id = {c["id"]: c for c in (catalogs or []) if isinstance(c, dict) and "id" in c}
    cleaned: dict[str, dict[str, str]] = {}

    for role, sel in (("developer", dev_selection), ("reviewer", rev_selection)):
        cli_id = str(sel.get("cli") or "").strip().lower()
        model = str(sel.get("model") or "").strip()
        effort = str(sel.get("reasoning_effort") or "").strip().lower()
        exe = str(sel.get("executable") or "").strip()
        allow_manual = bool(sel.get("allow_manual", False))
        status = by_id.get(cli_id)

        ok, msg, probed = providers.validate_role_selection(
            cli_id,
            model=model,
            reasoning_effort=effort,
            executable=exe or (status.get("executable", "") if status else ""),
            provider_status=status,
            allow_manual_when_discovered=allow_manual,
        )
        if not ok:
            return False, f"{role.title()}: {msg}", {}

        cleaned[role] = {
            "cli": cli_id,
            "executable": str(probed.get("executable") or exe or ""),
            "model": model,
            "reasoning_effort": effort,
        }

    prev_rev_cli = str(coordinator.load_a2a_settings()["reviewer"].get("cli") or "").lower()
    saved = coordinator.save_a2a_settings(cleaned)
    if saved["reviewer"]["cli"] != prev_rev_cli:
        if workdir is not None and (workdir / ".workflow" / ".review_pending").exists():
            coordinator.atomic_write_json(
                workdir / ".workflow" / ".reviewer_changed.json",
                {
                    "reviewer": dict(saved["reviewer"]),
                    "reason": f"Switched Reviewer to {saved['reviewer']['cli']} in A2A TUI.",
                    "timestamp": time.time(),
                },
            )
        coordinator.signal_reviewer_changed(
            saved["reviewer"],
            reason=f"Switched Reviewer to {saved['reviewer']['cli']} in A2A TUI.",
        )
    if enable_a2a:
        a2a_toggle._enable_a2a_flags(saved)
    else:
        a2a_toggle.sync_developer_hooks(saved, enabled=not a2a_toggle.DISABLED_FLAG.exists())
    coordinator.append_log(
        "tui",
        f"Saved roles: dev={saved['developer']['cli']} ({saved['developer']['model'] or 'default'}), "
        f"rev={saved['reviewer']['cli']} ({saved['reviewer']['model'] or 'default'}).",
    )
    return True, "Configuration validated and saved.", saved


def toggle_global_mode(
    turn_on: bool | None = None,
    catalogs: list[dict[str, Any]] | None = None,
) -> tuple[bool, str]:
    """Toggle or set global A2A mode using existing validation and hook sync."""
    currently_on = not a2a_toggle.DISABLED_FLAG.exists()
    target_on = (not currently_on) if turn_on is None else bool(turn_on)
    if target_on:
        current = coordinator.load_a2a_settings()
        selected = {current["developer"]["cli"], current["reviewer"]["cli"]}
        if catalogs is not None:
            cat_map = {str(c.get("id")): c for c in catalogs if isinstance(c, dict) and c.get("id")}
        else:
            overrides = {
                current["developer"]["cli"]: current["developer"].get("executable", ""),
                current["reviewer"]["cli"]: current["reviewer"].get("executable", ""),
            }
            cat_map = {
                s["id"]: s
                for s in providers.discover_all_providers(overrides, provider_ids=selected)
            }
        ok, err, saved = a2a_toggle._validate_and_save_settings(current, cat_map)
        if not ok:
            return False, err
        a2a_toggle._enable_a2a_flags(saved)
        return True, "Global A2A enabled."
    coordinator.atomic_write_text(a2a_toggle.DISABLED_FLAG, "off\n")
    a2a_toggle.sync_developer_hooks(coordinator.load_a2a_settings(), enabled=False)
    return True, "Global A2A disabled (standalone mode)."


def toggle_project_mode(workdir: Path) -> tuple[bool, str]:
    """Toggle per-project .workflow/.a2a_disabled marker."""
    wf = workdir / ".workflow"
    wf.mkdir(parents=True, exist_ok=True)
    flag = wf / ".a2a_disabled"
    if flag.exists():
        flag.unlink(missing_ok=True)
        return True, f"A2A enabled for {workdir.name}."
    coordinator.atomic_write_text(flag, "off\n")
    return True, f"A2A disabled for {workdir.name}."


def swap_roles(workdir: Path | None = None) -> tuple[bool, str]:
    """Swap Developer and Reviewer configurations atomically."""
    settings = coordinator.load_a2a_settings()
    swapped = {"developer": dict(settings["reviewer"]), "reviewer": dict(settings["developer"])}
    coordinator.save_a2a_settings(swapped)
    a2a_toggle.sync_developer_hooks(swapped, enabled=not a2a_toggle.DISABLED_FLAG.exists())
    if workdir is not None and (workdir / ".workflow" / ".review_pending").exists():
        coordinator.atomic_write_json(
            workdir / ".workflow" / ".reviewer_changed.json",
            {
                "reviewer": dict(swapped["reviewer"]),
                "reason": f"Swapped Reviewer to {swapped['reviewer']['cli']} in A2A TUI.",
                "timestamp": time.time(),
            },
        )
    coordinator.signal_reviewer_changed(
        swapped["reviewer"],
        reason=f"Swapped Reviewer to {swapped['reviewer']['cli']} in A2A TUI.",
    )
    return True, f"Swapped roles: {swapped['developer']['cli']} -> {swapped['reviewer']['cli']}"


def stop_active_workflow(workdir: Path) -> dict[str, Any]:
    """Stop active workflow/process tree cleanly and record resumable checkpoint."""
    return coordinator.interrupt_workflow(workdir, reason="Stopped by user from A2A TUI.")


def set_project_config_key(workdir: Path, key: str, raw_value: str) -> tuple[bool, str]:
    """Parse, validate, and save a single .workflow/config.json setting."""
    try:
        parsed = coordinator.parse_config_value(key, raw_value)
    except ValueError as exc:
        return False, str(exc)
    wf = workdir / ".workflow"
    wf.mkdir(parents=True, exist_ok=True)
    curr = coordinator.load_project_config(wf)
    curr[key] = parsed
    try:
        validated = coordinator.validate_config_dict(curr, strict=True)
    except ValueError as exc:
        return False, str(exc)
    coordinator.atomic_write_json(wf / "config.json", validated, indent=2)
    return True, f"Updated {key} = {validated[key]!r}"


def reset_project_config(workdir: Path) -> tuple[bool, str]:
    """Reset .workflow/config.json to coordinator defaults cleanly."""
    wf = workdir / ".workflow"
    wf.mkdir(parents=True, exist_ok=True)
    defaults = dict(coordinator.DEFAULT_PROJECT_CONFIG)
    coordinator.atomic_write_json(wf / "config.json", defaults, indent=2)
    return True, "Reset .workflow/config.json to defaults."


def clean_signals(workdir: Path, clean_all: bool = False) -> int:
    """Clean stale .workflow/ signal files cleanly via existing a2a_toggle logic."""
    return a2a_toggle.handle_clean(workdir, clean_all=clean_all)


def reset_workflow(workdir: Path) -> dict[str, Any]:
    """Stop active processes and clear .workflow/ state, audits, and external caches."""
    return coordinator.reset_workflow(workdir)


class LogTailer:
    """Incremental reader for ~/.gemini/config/logs/a2a.log without blocking."""

    def __init__(self, log_path: Path | None = None) -> None:
        self._explicit_path = log_path
        self._offset = 0
        self._inode: tuple[int, int] | None = None

    @property
    def path(self) -> Path:
        return self._explicit_path or a2a_toggle.LOG_PATH

    def read_initial(self, max_lines: int = 200) -> list[str]:
        p = self.path
        if not p.exists():
            return []
        try:
            st = p.stat()
            self._inode = (int(st.st_dev), int(st.st_ino))
            data = p.read_text(encoding="utf-8", errors="replace")
            self._offset = st.st_size
            lines = data.splitlines()
            return lines[-max_lines:]
        except OSError:
            return []

    def poll_new_lines(self) -> list[str]:
        p = self.path
        if not p.exists():
            self._offset = 0
            self._inode = None
            return []
        try:
            st = p.stat()
            inode = (int(st.st_dev), int(st.st_ino))
            if self._inode != inode or st.st_size < self._offset:
                self._offset = 0
                self._inode = inode
            if st.st_size == self._offset:
                return []
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self._offset)
                chunk = fh.read()
                self._offset = fh.tell()
            return chunk.splitlines()
        except OSError:
            return []


def classify_log_severity(line: str) -> str:
    """Classify log line into ERR, WARN, OK, or INFO."""
    low = line.lower()
    if any(tok in low for tok in ("[error]", "error:", "failed", "traceback", "violation", "rejected")):
        return "ERR"
    if any(tok in low for tok in ("[warn]", "warning", "stale", "interrupted", "timeout", "changes_requested")):
        return "WARN"
    if any(tok in low for tok in ("approved", "passed", "ok]", "synced")):
        return "OK"
    return "INFO"


def render_plain_summary(snapshot: WorkspaceSnapshot, catalogs: list[dict[str, Any]] | None = None) -> str:
    """Linear, accessible `--no-tui` / non-TTY summary meeting the plain-mode contract."""
    dev = snapshot.settings["developer"]
    rev = snapshot.settings["reviewer"]
    lines = [
        f"A2A Status (plain mode): project={snapshot.workdir}",
        f"Global: {'ON' if snapshot.global_enabled else 'OFF'} | Project: {'ON' if snapshot.project_enabled else 'OFF'} | Bridge: {'alive' if snapshot.bridge_alive else 'inactive'} | Watcher: {'alive' if snapshot.watcher_alive else 'inactive'}",
        f"Developer: cli={dev['cli']} model={dev.get('model') or 'default'} effort={dev.get('reasoning_effort') or 'default'}",
        f"Reviewer:  cli={rev['cli']} model={rev.get('model') or 'default'} effort={rev.get('reasoning_effort') or 'default'}",
        f"Workflow:  state={snapshot.state_name} iteration={snapshot.iteration} max_iterations={snapshot.max_iterations or 'unlimited'} verdict={snapshot.verdict}",
    ]
    if snapshot.tests_summary:
        ts = snapshot.tests_summary
        lines.append(
            f"Tests:     cmd={ts.get('command') or '-'} exit={ts.get('exit_code')} executed={ts.get('executed', 0)} passed={ts.get('passed', 0)} failed={ts.get('failed', 0)} skipped={ts.get('skipped', 0)}"
        )
    if snapshot.issues:
        lines.append(f"Issues ({len(snapshot.issues)}):")
        for idx, issue in enumerate(snapshot.issues[:20], start=1):
            loc = f"{issue.get('file', '?')}:{issue.get('line') or '-'}"
            lines.append(
                f"  {idx}. [{str(issue.get('severity', 'medium')).upper()}] {loc} - {issue.get('description', '')}"
            )
    if catalogs:
        lines.append("Providers:")
        for c in catalogs:
            state = "installed" if c.get("installed") else "not installed"
            auth = "auth=ok" if c.get("authenticated") is True else ("auth=error" if c.get("authenticated") is False else "auth=unknown")
            lines.append(
                f"  - {c.get('id')}: {state}, {auth}, models={len(c.get('models') or [])}"
            )
    lines.append(
        "Commands: 'a2a tui' (full UI in interactive terminal), 'a2a setup', 'a2a use <dev> [rev]', 'a2a dev', 'a2a stop', 'a2a resume', 'a2a status'."
    )
    return "\n".join(lines)
