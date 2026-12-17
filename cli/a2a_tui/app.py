"""Main Textual Application (`A2ATuiApp`) implementing the A2A Studio terminal interface."""

from __future__ import annotations

from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any

from rich.markup import escape as rich_escape
from textual import on, work
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, HorizontalGroup, ItemGrid, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.events import Resize
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    Markdown,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)
from textual.worker import Worker, WorkerState, get_current_worker

import a2a_toggle
from a2a_tui import backend
from a2a_tui.screens import (
    A2ACommandProvider,
    ConfigEditModal,
    ConfirmActionModal,
    HelpModal,
    IssueDetailModal,
    PromptLaunchModal,
    RolePickerModal,
    SetupWizardScreen,
    ThemePickerModal,
)
from a2a_tui.themes import (
    DARK_THEME_NAME,
    get_theme_meta,
    is_anim_enabled,
    is_no_color,
    load_saved_theme_id,
    pill,
    register_themes,
    render_test_bar,
    save_theme_id,
    status_badge,
    sym,
)
from a2a_tui.widgets import (
    CompactRolesBar,
    ConfigTable,
    HeaderBanner,
    IntegrityCard,
    IssueTable,
    LogStreamPane,
    PipelineBar,
    ProviderTable,
    RoleCard,
)


class A2ATuiApp(App[int]):
    """Full-screen A2A Studio orchestrator built on Textual & Rich."""

    CSS_PATH = "tui.tcss"
    TITLE = "A2A Studio"
    COMMANDS = App.COMMANDS | {A2ACommandProvider}

    BINDINGS = [
        Binding("1", "tab('tab-monitor')", "Monitor", priority=True),
        Binding("2", "tab('tab-logs')", "Logs", priority=True),
        Binding("3", "tab('tab-audit')", "Audit", priority=True),
        Binding("4", "tab('tab-providers')", "Providers", priority=True),
        Binding("d", "start_interactive", "Dev"),
        Binding("r", "launch_prompt", "Run"),
        Binding("x", "stop_workflow", "Stop"),
        Binding("ctrl+x", "reset_workflow", "Clear"),
        Binding("u", "resume_workflow", "Resume"),
        Binding("w", "open_wizard", "Wizard"),
        Binding("c", "pick_developer", "Dev CLI", show=False),
        Binding("v", "pick_reviewer", "Rev CLI", show=False),
        Binding("s", "swap_roles", "Swap", show=False),
        Binding("a", "toggle_global", "Toggle A2A"),
        Binding("p", "toggle_project", "Proj A2A", show=False),
        Binding("e", "edit_project_config", "Config", show=False),
        Binding("t", "refresh_snapshot", "Refresh", show=False),
        Binding("ctrl+r", "refresh_providers", "Probe CLIs", show=False),
        Binding("f", "toggle_log_follow", "Follow", show=False),
        Binding("g", "toggle_log_wrap", "Wrap", show=False),
        Binding("/", "focus_log_filter", "Filter", show=False),
        Binding("colon", "command_palette", "Commands", show=False),
        Binding("ctrl+t", "toggle_theme", "Theme", show=False),
        Binding("question_mark", "show_help", "Help"),
        Binding("q", "quit_clean", "Quit"),
        Binding("ctrl+c", "cancel_or_quit", "Quit", show=False, priority=True),
    ]

    def __init__(self, workdir: Path, refresh_providers_on_start: bool = False) -> None:
        super().__init__()
        self._workdir = Path(workdir).resolve()
        self._refresh_on_start = refresh_providers_on_start
        self._snapshot: backend.WorkspaceSnapshot | None = None
        self._catalogs: list[dict[str, Any]] = []
        self._tailer = backend.LogTailer()
        self._headless_proc: subprocess.Popen[str] | None = None
        self._headless_active = False
        self._status_clear_at = 0.0
        self._last_req_md: str | None = None
        self._last_audit_md: str | None = None
        self._last_issues_json: str | None = None
        self._last_cfg_json: str | None = None

    def compose(self) -> ComposeResult:
        yield HeaderBanner(id="header-banner")
        yield CompactRolesBar(id="compact-roles-bar")
        yield Static(
            "Terminal too small: need at least 56x14.\nResize window or press q to quit.",
            id="too-small",
        )

        with Horizontal(id="body"):
            with Vertical(id="roles-pane"):
                yield RoleCard("developer", id="card-developer")
                yield RoleCard("reviewer", id="card-reviewer")
                yield IntegrityCard(id="card-integrity")

            with Vertical(id="workspace-pane"):
                with TabbedContent(initial="tab-monitor", id="main-tabs"):
                    with TabPane("1 Monitor", id="tab-monitor"):
                        yield PipelineBar(id="pipeline-bar")
                        with ItemGrid(id="monitor-actions", min_column_width=16, stretch_height=False):
                            yield Button("Start Dev [d]", id="act-dev", variant="primary")
                            yield Button("Run Prompt [r]", id="act-run")
                            yield Button("Stop [x]", id="act-stop", variant="error")
                            yield Button("Clear State [^x]", id="act-clear", variant="error")
                            yield Button("Resume [u]", id="act-resume")
                            yield Button("Themes [ctrl+t]", id="act-theme")
                        with Horizontal(id="monitor-split"):
                            with VerticalScroll(id="req-panel"):
                                yield Static(f"{sym('▸', '>')} REQUIREMENTS (.workflow/requirement.md)", classes="panel-heading")
                                yield Markdown("Loading...", id="req-markdown")
                            with Vertical(id="activity-tail-panel"):
                                yield Static(f"{sym('▸', '>')} LIVE ACTIVITY", classes="panel-heading")
                                yield RichLog(
                                    id="activity-tail",
                                    highlight=False,
                                    markup=True,
                                    max_lines=400,
                                    wrap=True,
                                )

                    with TabPane("2 Logs", id="tab-logs"):
                        yield LogStreamPane(id="logs-pane")

                    with TabPane("3 Audit & Tests", id="tab-audit"):
                        yield Static("Loading audit report...", id="audit-summary-box")
                        yield IssueTable(id="audit-issues-table")
                        with VerticalScroll(id="audit-md-scroll"):
                            yield Markdown("No `.workflow/audit.md` yet.", id="audit-markdown")

                    with TabPane("4 Providers & Config", id="tab-providers"):
                        with ItemGrid(id="providers-toolbar", min_column_width=18, stretch_height=False):
                            yield Button("Probes [ctrl+r]", id="btn-probe-refresh", variant="primary")
                            yield Button("Edit Config [e]", id="btn-edit-config")
                            yield Button("Reset Defaults", id="btn-reset-config")
                            yield Button("Clean Signals", id="btn-clean-signals")
                            yield Button("A2A ON/OFF [a]", id="btn-toggle-global")
                            yield Button("Project [p]", id="btn-toggle-proj")
                            yield Button("Doctor", id="btn-run-doctor")
                        yield ProviderTable(id="providers-table")
                        yield ConfigTable(id="project-config-table")

        yield Static("Ready. Press ? for shortcuts or Ctrl+P for commands.", id="status-line")
        yield Footer()

    def on_mount(self) -> None:
        register_themes(self)
        self.theme = load_saved_theme_id()
        self._apply_responsive_classes(self.size.width, self.size.height)

        initial_logs = self._tailer.read_initial(max_lines=160)
        if initial_logs:
            root = self._root_screen()
            if root is not None:
                root.query_one("#logs-pane", LogStreamPane).append_lines(initial_logs)
                tail = root.query_one("#activity-tail", RichLog)
                for line in initial_logs[-10:]:
                    tail.write(rich_escape(line), scroll_end=False)
                tail.scroll_end(animate=False)

        self._reload_snapshot_ui()
        self.load_catalogs_worker(refresh=self._refresh_on_start)
        self.set_interval(1.5, self._periodic_tick)
        self.set_interval(0.14, self._anim_tick)

    def on_unmount(self) -> None:
        self._closing = True
        try:
            self.workers.cancel_all()
        except Exception:
            pass

    def on_resize(self, event: Resize) -> None:
        self._apply_responsive_classes(event.size.width, event.size.height)

    def _apply_responsive_classes(self, width: int, height: int) -> None:
        scr = self.screen
        scr.remove_class("is-wide", "is-standard", "is-narrow", "is-too-small")
        if width < 56 or height < 14:
            scr.add_class("is-too-small")
            self.query_one("#too-small", Static).update(
                f"Terminal too small: need at least 56x14 (current {width}x{height}).\n"
                "Resize window or press q / Ctrl+C to quit."
            )
            return
        if width < 80:
            scr.add_class("is-narrow")
        elif width < 120:
            scr.add_class("is-standard")
        else:
            scr.add_class("is-wide")

    def _root_screen(self) -> Any:
        if self.screen_stack and not getattr(self, "_closing", False):
            return self.screen_stack[0]
        return None

    def _anim_tick(self) -> None:
        if not is_anim_enabled() or not self._snapshot or len(self.screen_stack) > 1:
            return
        root = self._root_screen()
        if root is None:
            return
        try:
            root.query_one("#header-banner", HeaderBanner).render_snapshot(self._snapshot, theme_id=self.theme)
            root.query_one("#pipeline-bar", PipelineBar).render_snapshot(self._snapshot, theme_id=self.theme)
        except NoMatches:
            pass

    def _set_status(self, message: str, kind: str = "info", ttl: float = 5.0) -> None:
        root = self._root_screen()
        if root is None:
            return
        try:
            root.query_one("#status-line", Static).update(status_badge(kind, message, theme_id=self.theme))
            self._status_clear_at = (time.time() + ttl) if ttl > 0 else 0.0
        except NoMatches:
            pass

    def _periodic_tick(self) -> None:
        root = self._root_screen()
        if root is None:
            return
        new_lines = self._tailer.poll_new_lines()
        if new_lines:
            try:
                root.query_one("#logs-pane", LogStreamPane).append_lines(new_lines)
                tail = root.query_one("#activity-tail", RichLog)
                for line in new_lines[-10:]:
                    tail.write(rich_escape(line), scroll_end=False)
                tail.scroll_end(animate=False)
            except NoMatches:
                pass

        if self._status_clear_at and time.time() > self._status_clear_at:
            self._status_clear_at = 0.0
            try:
                root.query_one("#status-line", Static).update(
                    "Ready. Press ? for shortcuts, : or Ctrl+P for Command Palette."
                )
            except NoMatches:
                pass

        self._reload_snapshot_ui()

    def _reload_snapshot_ui(self) -> None:
        root = self._root_screen()
        if root is None:
            return
        snap = backend.load_workspace_snapshot(self._workdir)
        self._snapshot = snap
        by_id = {str(c.get("id")): c for c in self._catalogs}

        try:
            root.query_one("#header-banner", HeaderBanner).render_snapshot(snap, theme_id=self.theme)
            root.query_one("#compact-roles-bar", CompactRolesBar).render_snapshot(snap)
            root.query_one("#pipeline-bar", PipelineBar).render_snapshot(snap, theme_id=self.theme)
            active_role = str(snap.session_state.get("active_role") or "").lower()
            dev_baton = active_role == "developer" or snap.state_name in ("DEVELOPER_ACTIVE", "CHANGES_REQUESTED")
            rev_baton = active_role == "reviewer" or snap.state_name in ("REVIEW_PENDING", "REVIEWER_ACTIVE")
            root.query_one("#card-developer", RoleCard).render_role(
                snap.settings["developer"],
                by_id.get(snap.settings["developer"]["cli"]),
                theme_id=self.theme,
                is_baton=dev_baton,
            )
            root.query_one("#card-reviewer", RoleCard).render_role(
                snap.settings["reviewer"],
                by_id.get(snap.settings["reviewer"]["cli"]),
                theme_id=self.theme,
                is_baton=rev_baton,
            )
            interrupted_from = str(snap.session_state.get("interrupted_from") or "").upper()
            resumable = snap.state_name in (
                "INTERRUPTED",
                "CANCELLED",
                "ERROR",
                "CHANGES_REQUESTED",
                "NEEDS_USER_INPUT",
            )
            if resumable:
                rev_side = active_role == "reviewer" or interrupted_from in (
                    "REVIEW_PENDING",
                    "REVIEWER_ACTIVE",
                )
                resume_lbl = "Resume Rev [u]" if rev_side else "Resume Dev [u]"
            else:
                resume_lbl = "Resume [u]"
            root.query_one("#act-resume", Button).label = resume_lbl
            root.query_one("#card-integrity", IntegrityCard).render_snapshot(snap, theme_id=self.theme)

            req_md = snap.requirement_markdown.strip() or (
                "_No `.workflow/requirement.md` yet. Press `r` to launch a task or `d` to start interactive coding._"
            )
            if req_md != self._last_req_md:
                self._last_req_md = req_md
                root.query_one("#req-markdown", Markdown).update(req_md)

            self._render_audit_tab(root, snap)
            import json as _json
            cfg_sig = _json.dumps(snap.project_config, sort_keys=True)
            if cfg_sig != self._last_cfg_json:
                self._last_cfg_json = cfg_sig
                root.query_one("#project-config-table", ConfigTable).populate_config(snap.project_config)
        except NoMatches:
            pass

    def _render_audit_tab(self, root: Any, snap: backend.WorkspaceSnapshot) -> None:
        import json as _json
        meta = get_theme_meta(self.theme)
        ts = snap.tests_summary
        verdict = snap.verdict.upper()
        summary = (snap.audit_report or {}).get("summary") or "No audit summary recorded yet."
        if verdict == "APPROVED":
            v_disp = pill("APPROVED", meta["background"], meta["success"])
        elif verdict == "CHANGES_REQUESTED":
            v_disp = pill("CHANGES REQUESTED", meta["background"], meta["warning"])
        elif verdict == "NEEDS_USER_INPUT":
            v_disp = pill("NEEDS INPUT", meta["background"], meta["secondary"])
        else:
            v_disp = status_badge("muted", verdict, self.theme)

        if ts:
            ex = int(ts.get("executed") or 0)
            pa = int(ts.get("passed") or 0)
            fa = int(ts.get("failed") or 0)
            sk = int(ts.get("skipped") or 0)
            bar = render_test_bar(pa, fa, sk, ex, width=14, theme_id=self.theme)
            test_line = (
                f"{bar}  ({pa}/{ex} passed, {fa} failed, exit={ts.get('exit_code')})  "
                f"[dim]{rich_escape(str(ts.get('command') or '-'))}[/]"
                if not is_no_color()
                else f"{bar} ({pa}/{ex} passed, {fa} failed, exit={ts.get('exit_code')}) cmd={ts.get('command') or '-'}"
            )
        else:
            test_line = "No test execution evidence yet."
        root.query_one("#audit-summary-box", Static).update(
            f"[bold]Verdict:[/] {v_disp}   {sym('·', '|')}   [bold]Generated Tests:[/] {len(snap.generated_test_files)}\n"
            f"[bold]Tests:[/]   {test_line}\n"
            f"[bold]Summary:[/] {rich_escape(summary)}"
        )
        issues_sig = _json.dumps(snap.issues, sort_keys=True)
        if issues_sig != self._last_issues_json:
            self._last_issues_json = issues_sig
            root.query_one("#audit-issues-table", IssueTable).populate_issues(snap.issues, theme_id=self.theme)
        md_text = snap.audit_markdown.strip() or "_No `.workflow/audit.md` generated yet._"
        if md_text != self._last_audit_md:
            self._last_audit_md = md_text
            root.query_one("#audit-markdown", Markdown).update(md_text)

    @work(thread=True, exclusive=True, group="providers", exit_on_error=False)
    def load_catalogs_worker(self, refresh: bool = False) -> None:
        settings = self._snapshot.settings if self._snapshot else None
        catalogs = backend.discover_providers(settings=settings, refresh=refresh)
        self.call_from_thread(self._apply_catalogs, catalogs, refresh)

    def _apply_catalogs(self, catalogs: list[dict[str, Any]], was_refresh: bool) -> None:
        self._catalogs = catalogs
        root = self._root_screen()
        if root is not None:
            try:
                root.query_one("#providers-table", ProviderTable).populate_catalogs(catalogs, theme_id=self.theme)
            except NoMatches:
                pass
        self._reload_snapshot_ui()
        if was_refresh:
            self._set_status(f"Probed {len(catalogs)} CLI providers.", "ok")
            self.notify(f"Provider catalog refreshed ({len(catalogs)} CLIs).", severity="information")

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        if event.state is WorkerState.ERROR and event.worker.error:
            msg = str(event.worker.error)
            self._set_status(f"Worker error: {msg}", "err", ttl=0)
            self.notify(msg, severity="error")

    # ---- Navigation & UI actions ----

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "tab" and (len(self.screen_stack) > 1 or isinstance(self.focused, Input)):
            return False
        return True

    def action_tab(self, tab_id: str) -> None:
        tc = self.query_one("#main-tabs", TabbedContent)
        if tc.active != tab_id:
            self.set_focus(None)
            tc.active = tab_id

    def action_toggle_theme(self) -> None:
        curr_theme = str(self.theme or DARK_THEME_NAME)

        def _after_theme(chosen: str | None) -> None:
            if not chosen:
                self._reload_snapshot_ui()
                return
            self.theme = chosen
            save_theme_id(chosen)
            self._last_issues_json = None
            root = self._root_screen()
            if root is not None and self._catalogs:
                try:
                    root.query_one("#providers-table", ProviderTable).populate_catalogs(self._catalogs, theme_id=chosen)
                except NoMatches:
                    pass
            self._reload_snapshot_ui()
            label = get_theme_meta(chosen)["label"]
            self._set_status(f"Applied palette: {label}", "ok")
            self.notify(f"Theme set to {label}.")

        self.push_screen(ThemePickerModal(curr_theme), _after_theme)

    def action_show_help(self) -> None:
        self.push_screen(HelpModal())

    def action_toggle_log_follow(self) -> None:
        pane = self.query_one("#logs-pane", LogStreamPane)
        following = pane.toggle_follow()
        self._set_status("Log follow enabled." if following else "Log follow paused.", "info")

    def action_toggle_log_wrap(self) -> None:
        pane = self.query_one("#logs-pane", LogStreamPane)
        wrapped = pane.toggle_wrap()
        self._set_status("Log wrapping ON." if wrapped else "Log wrapping OFF.", "info")

    def action_focus_log_filter(self) -> None:
        self.query_one("#main-tabs", TabbedContent).active = "tab-logs"
        self.query_one("#log-filter-input", Input).focus()

    def action_refresh_snapshot(self) -> None:
        self._reload_snapshot_ui()
        self._set_status("Workspace snapshot refreshed.", "ok")

    def action_refresh_providers(self) -> None:
        self._set_status("Probing installed CLIs & models...", "wait", ttl=0)
        self.load_catalogs_worker(refresh=True)

    # ---- Configuration actions ----

    def action_pick_developer(self) -> None:
        self._open_role_picker("developer")

    def action_pick_reviewer(self) -> None:
        self._open_role_picker("reviewer")

    def _open_role_picker(self, role: str) -> None:
        if not self._catalogs:
            self._catalogs = backend.discover_providers(refresh=False)
        snap = self._snapshot or backend.load_workspace_snapshot(self._workdir)
        curr = snap.settings[role]

        def _after_pick(sel: dict[str, str] | None) -> None:
            if not sel:
                return
            other = "reviewer" if role == "developer" else "developer"
            dev_sel = sel if role == "developer" else snap.settings["developer"]
            rev_sel = sel if role == "reviewer" else snap.settings["reviewer"]
            ok, msg, _ = backend.save_role_selections(
                dev_sel, rev_sel, self._catalogs, enable_a2a=False, workdir=self._workdir
            )
            if ok:
                self._reload_snapshot_ui()
                self._set_status(msg, "ok")
                self.notify(msg)
            else:
                self._set_status(msg, "err", ttl=0)
                self.notify(msg, severity="error")

        self.push_screen(RolePickerModal(role, curr, self._catalogs), _after_pick)

    def action_open_wizard(self) -> None:
        if not self._catalogs:
            self._catalogs = backend.discover_providers(refresh=False)
        snap = self._snapshot or backend.load_workspace_snapshot(self._workdir)

        def _after_wiz(res: dict[str, Any] | None) -> None:
            if not res:
                return
            ok, msg, _ = backend.save_role_selections(
                res["developer"],
                res["reviewer"],
                self._catalogs,
                enable_a2a=bool(res.get("enable", True)),
                workdir=self._workdir,
            )
            if ok:
                self._reload_snapshot_ui()
                self._set_status(msg, "ok")
                self.notify(msg)
            else:
                self._set_status(msg, "err", ttl=0)
                self.notify(msg, severity="error")

        self.push_screen(SetupWizardScreen(snap.settings, self._catalogs), _after_wiz)

    def action_swap_roles(self) -> None:
        ok, msg = backend.swap_roles(workdir=self._workdir)
        self._reload_snapshot_ui()
        self._set_status(msg, "ok" if ok else "err")
        self.notify(msg)

    def action_toggle_global(self) -> None:
        ok, msg = backend.toggle_global_mode(catalogs=self._catalogs or None)
        self._reload_snapshot_ui()
        self._set_status(msg, "ok" if ok else "err")
        self.notify(msg, severity="information" if ok else "error")

    def action_toggle_project(self) -> None:
        ok, msg = backend.toggle_project_mode(self._workdir)
        self._reload_snapshot_ui()
        self._set_status(msg, "ok" if ok else "err")
        self.notify(msg)

    # ---- Workflow Execution actions ----

    def action_start_interactive(self) -> None:
        unsafe_err = a2a_toggle.coordinator.is_unsafe_project_root(self._workdir)
        if unsafe_err:
            self._set_status(unsafe_err, "err", ttl=8.0)
            self.notify(unsafe_err, severity="error")
            return
        spawn_args = ["dev", "--in-pane", "--workdir", str(self._workdir)]
        if a2a_toggle._spawn_detached_terminal_session(spawn_args, self._workdir):
            msg = "Launched Developer session in split pane/window (TUI stays live for Stop [x] / Resume [u])."
            self._set_status(msg, "ok", ttl=6.0)
            self.notify(msg)
            return
        self._suspend_and_run_cli(
            [sys.executable, "-B", str(a2a_toggle.HERE / "a2a_toggle.py"), "dev", "--workdir", str(self._workdir)],
            label="Interactive Developer Session",
        )

    def action_resume_workflow(self) -> None:
        unsafe_err = a2a_toggle.coordinator.is_unsafe_project_root(self._workdir)
        if unsafe_err:
            self._set_status(unsafe_err, "err", ttl=8.0)
            self.notify(unsafe_err, severity="error")
            return
        spawn_args = ["resume", "--in-pane", "--workdir", str(self._workdir)]
        if a2a_toggle._spawn_detached_terminal_session(spawn_args, self._workdir):
            msg = "Resumed workflow in split pane/window (TUI stays live for Stop [x] / Resume [u])."
            self._set_status(msg, "ok", ttl=6.0)
            self.notify(msg)
            return
        self._suspend_and_run_cli(
            [sys.executable, "-B", str(a2a_toggle.HERE / "a2a_toggle.py"), "resume", "--workdir", str(self._workdir)],
            label="Resume A2A Workflow",
        )

    def action_launch_prompt(self) -> None:
        snap = self._snapshot or backend.load_workspace_snapshot(self._workdir)
        has_req = (snap.workflow_dir / "requirement.md").exists()

        def _after_launch(res: dict[str, Any] | None) -> None:
            if not res:
                return
            if res["mode"] == "interactive":
                spawn_args = ["dev", "--in-pane", "--workdir", str(self._workdir), res["prompt"]]
                if a2a_toggle._spawn_detached_terminal_session(spawn_args, self._workdir):
                    msg = "Launched Developer prompt in split pane/window (TUI stays live)."
                    self._set_status(msg, "ok", ttl=6.0)
                    self.notify(msg)
                    return
                cmd = [
                    sys.executable,
                    "-B",
                    str(a2a_toggle.HERE / "a2a_toggle.py"),
                    "dev",
                    "--workdir",
                    str(self._workdir),
                    "--max-iterations",
                    str(res["max_iterations"]),
                    "--timeout",
                    str(res["timeout"]),
                ]
                if res["prompt"]:
                    cmd.append(res["prompt"])
                self._suspend_and_run_cli(cmd, label="Interactive Workflow")
            else:
                self._run_headless_worker(
                    res["prompt"],
                    max_iterations=res["max_iterations"],
                    timeout=res["timeout"],
                )

        self.push_screen(
            PromptLaunchModal(
                has_existing_req=has_req,
                default_max_iter=snap.max_iterations,
                default_timeout=int(snap.project_config.get("timeout") or 300),
            ),
            _after_launch,
        )

    def _suspend_and_run_cli(self, cmd: list[str], label: str) -> None:
        try:
            with self.suspend():
                rc = subprocess.run(cmd, cwd=str(self._workdir), check=False).returncode
            self._reload_snapshot_ui()
            self._set_status(f"{label} exited (code {rc}).", "ok" if rc == 0 else "warn")
        except SuspendNotSupported:
            if self._spawn_detached_terminal(cmd):
                msg = f"Opened {label} in a split/popup terminal."
                self._set_status(msg, "ok")
                self.notify(msg)
                return
            msg = "Native terminal handoff is unavailable in this host; use 'Run Prompt' Headless mode."
            self._set_status(msg, "warn")
            self.notify(msg, severity="warning")

    def _spawn_detached_terminal(self, cmd: list[str]) -> bool:
        try:
            if sys.platform == "win32":
                import os

                if os.environ.get("WT_SESSION") and shutil.which("wt"):
                    proc = subprocess.Popen(
                        ["wt", "-w", "0", "split-pane", "-V", "-s", "0.5", "-d", str(self._workdir), *cmd],
                        cwd=str(self._workdir),
                    )
                    try:
                        if proc.wait(timeout=3.0) == 0:
                            return True
                    except subprocess.SubprocessError:
                        pass
                create_new = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
                subprocess.Popen(cmd, cwd=str(self._workdir), creationflags=create_new)
                return True
            if shutil.which("tmux") and __import__("os").environ.get("TMUX"):
                subprocess.Popen(
                    ["tmux", "split-window", "-h", "-c", str(self._workdir), shlex.join(cmd)],
                    cwd=str(self._workdir),
                )
                return True
        except OSError:
            return False
        return False

    @work(thread=True, exclusive=True, group="workflow", exit_on_error=False)
    def _run_headless_worker(self, prompt: str, max_iterations: int, timeout: int) -> None:
        worker = get_current_worker()
        cmd = [
            sys.executable,
            "-B",
            str(a2a_toggle.HERE / "a2a_toggle.py"),
            "dev",
            "--workdir",
            str(self._workdir),
            "--max-iterations",
            str(max_iterations),
            "--timeout",
            str(timeout),
            "--headless",
        ]
        if prompt:
            cmd.append(prompt)

        self.call_from_thread(self._set_status, "Running headless workflow worker...", "wait", 0.0)
        self.call_from_thread(self._append_stream_line, f"[TUI] Starting headless run: {prompt or '.workflow/requirement.md'}")
        self._headless_active = True
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self._workdir),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self._headless_proc = proc
            assert proc.stdout is not None
            for raw in proc.stdout:
                if worker.is_cancelled:
                    break
                line = raw.rstrip("\r\n")
                if line:
                    self.call_from_thread(self._append_stream_line, line)
            rc = proc.wait()
            self.call_from_thread(
                self._set_status,
                f"Headless workflow finished (exit={rc}).",
                "ok" if rc == 0 else "warn",
            )
        finally:
            self._headless_proc = None
            self._headless_active = False
            self.call_from_thread(self._reload_snapshot_ui)

    def _append_stream_line(self, line: str) -> None:
        root = self._root_screen()
        if root is None:
            return
        try:
            root.query_one("#logs-pane", LogStreamPane).append_lines([line])
            root.query_one("#activity-tail", RichLog).write(rich_escape(line), scroll_end=True)
        except NoMatches:
            pass

    def action_stop_workflow(self) -> None:
        def _after_confirm(confirmed: bool | None) -> None:
            if not confirmed:
                return
            state = backend.stop_active_workflow(self._workdir)
            if self._headless_proc and self._headless_proc.poll() is None:
                try:
                    self._headless_proc.terminate()
                except OSError:
                    pass
            self._reload_snapshot_ui()
            self._set_status(
                f"Workflow stopped (checkpoint: {state.get('interrupted_from') or state.get('state')}).",
                "warn",
            )
            self.notify("Workflow stopped and checkpoint saved.", severity="warning")

        self.push_screen(
            ConfirmActionModal(
                "Stop Active Workflow?",
                f"Interrupt active CLI/review in {self._workdir.name} and save a resumable checkpoint?",
                confirm_label="Stop Workflow",
            ),
            _after_confirm,
        )

    def action_run_doctor(self) -> None:
        self._run_utility_cmd(["doctor"], label="Doctor")

    def action_run_sync(self) -> None:
        self._run_utility_cmd(["sync"], label="Sync")

    def action_clean_signals(self) -> None:
        def _do_clean(confirmed: bool | None) -> None:
            if not confirmed:
                return
            rc = backend.clean_signals(self._workdir, clean_all=False)
            self._reload_snapshot_ui()
            self._set_status("Cleaned stale .workflow signals." if rc == 0 else "Clean failed.", "ok" if rc == 0 else "err")

        self.push_screen(
            ConfirmActionModal(
                "Clean Stale Signals?",
                "Remove transient .workflow/ signal files while keeping history and requirement.md?",
                confirm_label="Clean Signals",
            ),
            _do_clean,
        )

    def action_reset_workflow(self) -> None:
        def _do_reset(confirmed: bool | None) -> None:
            if not confirmed:
                return
            summary = backend.reset_workflow(self._workdir)
            self._reload_snapshot_ui()
            self._set_status(
                f"Cleared {summary.get('removed', 0)} workflow item(s); ready to start fresh.",
                "ok",
            )

        self.push_screen(
            ConfirmActionModal(
                "Clear Workflow State?",
                "Stop any active run and delete .workflow/ state, audits, requirement.md, and generated tests? (config.json is kept.)",
                confirm_label="Clear State",
            ),
            _do_reset,
        )

    @work(thread=True, exclusive=True, group="utility", exit_on_error=False)
    def _run_utility_cmd(self, subargs: list[str], label: str) -> None:
        cmd = [sys.executable, "-B", str(a2a_toggle.HERE / "a2a_toggle.py"), *subargs]
        self.call_from_thread(self._set_status, f"Running {label}...", "wait", 0.0)
        res = subprocess.run(
            cmd,
            cwd=str(self._workdir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        out = (res.stdout or "") + (res.stderr or "")
        for line in out.splitlines():
            if line.strip():
                self.call_from_thread(self._append_stream_line, f"[{label}] {line}")
        self.call_from_thread(
            self._set_status,
            f"{label} finished (code {res.returncode}).",
            "ok" if res.returncode == 0 else "warn",
        )
        self.call_from_thread(self._reload_snapshot_ui)

    # ---- Quit Ladder ----

    def action_quit_clean(self) -> None:
        if len(self.screen_stack) > 1:
            self.pop_screen()
            return
        if self._headless_active:
            def _confirm_exit(confirmed: bool | None) -> None:
                if confirmed:
                    backend.stop_active_workflow(self._workdir)
                    self.exit(0)
            self.push_screen(
                ConfirmActionModal(
                    "Quit While Workflow Running?",
                    "A headless workflow worker is active. Stop it and exit A2A Studio?",
                    confirm_label="Stop & Quit",
                ),
                _confirm_exit,
            )
            return
        self.exit(0)

    def action_cancel_or_quit(self) -> None:
        if len(self.screen_stack) > 1:
            self.pop_screen()
            return
        if self._headless_active:
            backend.stop_active_workflow(self._workdir)
            if self._headless_proc and self._headless_proc.poll() is None:
                try:
                    self._headless_proc.terminate()
                except OSError:
                    pass
            self._set_status("Cancelled running workflow. Press Ctrl+C again to quit.", "warn")
            return
        self.exit(0)

    # ---- Widget Event Routing ----

    @on(Button.Pressed, "#btn-pick-dev")
    def _btn_dev(self) -> None:
        self.action_pick_developer()

    @on(Button.Pressed, "#btn-pick-rev")
    def _btn_rev(self) -> None:
        self.action_pick_reviewer()

    @on(Button.Pressed, "#btn-swap-roles")
    def _btn_swap(self) -> None:
        self.action_swap_roles()

    @on(Button.Pressed, "#act-dev")
    def _btn_act_dev(self) -> None:
        self.action_start_interactive()

    @on(Button.Pressed, "#act-run")
    def _btn_act_run(self) -> None:
        self.action_launch_prompt()

    @on(Button.Pressed, "#act-stop")
    def _btn_act_stop(self) -> None:
        self.action_stop_workflow()

    @on(Button.Pressed, "#act-clear")
    def _btn_act_clear(self) -> None:
        self.action_reset_workflow()

    @on(Button.Pressed, "#act-resume")
    def _btn_act_resume(self) -> None:
        self.action_resume_workflow()

    @on(Button.Pressed, "#act-theme")
    def _btn_act_theme(self) -> None:
        self.action_toggle_theme()

    @on(Button.Pressed, "#btn-probe-refresh")
    def _btn_probe_refresh(self) -> None:
        self.action_refresh_providers()

    @on(Button.Pressed, "#btn-edit-config")
    def _btn_edit_cfg(self) -> None:
        self.action_edit_project_config()

    @on(Button.Pressed, "#btn-reset-config")
    def _btn_reset_cfg(self) -> None:
        self.action_reset_project_config()

    @on(Button.Pressed, "#btn-clean-signals")
    def _btn_clean_signals(self) -> None:
        self.action_clean_signals()

    @on(Button.Pressed, "#btn-toggle-global")
    def _btn_toggle_global(self) -> None:
        self.action_toggle_global()

    @on(Button.Pressed, "#btn-toggle-proj")
    def _btn_toggle_proj(self) -> None:
        self.action_toggle_project()

    @on(Button.Pressed, "#btn-run-doctor")
    def _btn_doctor(self) -> None:
        self.action_run_doctor()

    @on(Button.Pressed, "#btn-log-follow")
    def _btn_follow(self) -> None:
        self.action_toggle_log_follow()

    @on(Button.Pressed, "#btn-log-wrap")
    def _btn_wrap(self) -> None:
        self.action_toggle_log_wrap()

    @on(Button.Pressed, "#btn-log-clear")
    def _btn_log_clear(self) -> None:
        self.query_one("#logs-pane", LogStreamPane).clear_display()
        self._set_status("Log view cleared.", "info")

    @on(Input.Changed, "#log-filter-input")
    def _on_log_filter_text(self, event: Input.Changed) -> None:
        self.query_one("#logs-pane", LogStreamPane).set_filter(query=event.value)

    @on(Select.Changed, "#log-severity-select")
    def _on_log_filter_sev(self, event: Select.Changed) -> None:
        if isinstance(event.value, str):
            self.query_one("#logs-pane", LogStreamPane).set_filter(level=event.value)

    @on(DataTable.RowSelected, "#audit-issues-table")
    def _on_issue_selected(self, event: DataTable.RowSelected) -> None:
        if not self._snapshot:
            return
        try:
            idx = int(str(event.row_key.value))
            issue = self._snapshot.issues[idx]
        except (ValueError, IndexError, AttributeError):
            return
        self.push_screen(IssueDetailModal(issue))

    def action_reset_project_config(self) -> None:
        def _after_confirm(confirmed: bool | None) -> None:
            if not confirmed:
                return
            ok, msg = backend.reset_project_config(self._workdir)
            self._last_cfg_json = None
            self._reload_snapshot_ui()
            self._set_status(msg, "ok" if ok else "err")
            self.notify(msg, severity="information" if ok else "error")

        self.push_screen(
            ConfirmActionModal(
                "Reset Project Config?",
                f"Restore {self._workdir.name}/.workflow/config.json to default workflow settings?",
                confirm_label="Reset Defaults",
            ),
            _after_confirm,
        )

    def action_edit_project_config(self) -> None:
        snap = self._snapshot or backend.load_workspace_snapshot(self._workdir)
        self.query_one("#main-tabs", TabbedContent).active = "tab-providers"
        tbl = self.query_one("#project-config-table", ConfigTable)
        key = "max_iterations"
        try:
            row_idx = tbl.cursor_row
            keys = sorted(snap.project_config)
            if 0 <= row_idx < len(keys):
                key = keys[row_idx]
        except Exception:
            key = "max_iterations"

        def _after_edit(res: tuple[str, str] | None) -> None:
            if not res:
                return
            ok, msg = backend.set_project_config_key(self._workdir, res[0], res[1])
            self._reload_snapshot_ui()
            self._set_status(msg, "ok" if ok else "err")
            self.notify(msg, severity="information" if ok else "error")

        self.push_screen(ConfigEditModal(key, snap.project_config.get(key, 0)), _after_edit)

    @on(DataTable.RowSelected, "#project-config-table")
    def _on_cfg_row_selected(self, event: DataTable.RowSelected) -> None:
        if not self._snapshot or not event.row_key:
            return
        key = str(event.row_key.value)
        if key not in self._snapshot.project_config:
            return

        def _after_edit(res: tuple[str, str] | None) -> None:
            if not res:
                return
            ok, msg = backend.set_project_config_key(self._workdir, res[0], res[1])
            self._reload_snapshot_ui()
            self._set_status(msg, "ok" if ok else "err")
            self.notify(msg, severity="information" if ok else "error")

        self.push_screen(ConfigEditModal(key, self._snapshot.project_config[key]), _after_edit)
