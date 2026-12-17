"""Clean, rounded, theme-aware widgets for A2A Studio."""

from __future__ import annotations

from typing import Any

from rich.markup import escape as rich_escape
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import HorizontalGroup, Vertical
from textual.widgets import Button, DataTable, Input, RichLog, Select, Static

from a2a_tui.backend import PIPELINE_STAGES, WorkspaceSnapshot, classify_log_severity
from a2a_tui.themes import (
    DARK_THEME_NAME,
    get_theme_meta,
    is_anim_enabled,
    is_no_color,
    pill,
    render_test_bar,
    status_badge,
    sym,
    truncate_middle,
)


_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_PULSE_FRAMES = ("●", "◉", "○", "◉")
_BRAND_FRAMES = ("◆", "◈", "◇", "◈")
_CONDUIT_ACTIVE = ("━━●▸", "━●━▸", "●━━▸", "━━▸●")
_CONDUIT_IDLE = ("──•─", "─•──", "•───", "───•")
_ACTIVE_STATES = ("DEVELOPER_ACTIVE", "REVIEW_PENDING", "REVIEWER_ACTIVE")


class HeaderBanner(Static):
    """Top studio deck: brand badge, project, pills, active theme, and iteration telemetry."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._pulse_step = 0

    def render_snapshot(self, snap: WorkspaceSnapshot, theme_id: str = DARK_THEME_NAME) -> None:
        meta = get_theme_meta(theme_id)
        p = meta["primary"]
        sec = meta["secondary"]
        acc = meta["accent"]
        suc = meta["success"]
        err = meta["error"]
        bg = meta["background"]
        mut = meta["muted"]

        global_lbl = pill("⏻ A2A ON", bg, suc) if snap.global_enabled else pill("⏻ A2A OFF", bg, meta["warning"])
        proj_lbl = pill("PROJ ON", bg, sec) if snap.project_enabled else pill("PROJ OFF", bg, meta["warning"])
        bridge_lbl = status_badge("ok", "Bridge Live", theme_id) if snap.bridge_alive else status_badge("muted", "Bridge Idle", theme_id)
        watch_txt = f" {sym('·', '|')} {status_badge('info', 'Watcher', theme_id)}" if snap.watcher_alive else ""
        iter_cap = str(snap.max_iterations) if snap.max_iterations > 0 else sym("∞", "inf")
        iter_str = f"Iter {snap.iteration}/{iter_cap}"
        state_lbl = status_badge(_state_badge_kind(snap.state_name), snap.state_name, theme_id)
        proj_name = truncate_middle(snap.workdir.name or str(snap.workdir), 22)
        theme_label = meta["label"]

        dev = snap.settings["developer"]
        rev = snap.settings["reviewer"]
        dev_m = dev.get("model") or "default"
        rev_m = rev.get("model") or "default"

        if is_anim_enabled():
            self._pulse_step = (self._pulse_step + 1) % 12
            brand_sym = sym(_BRAND_FRAMES[self._pulse_step % len(_BRAND_FRAMES)], "*")
            route_arrow = ("━━▸", "━▸ ", "▸  ", " ━━")[(self._pulse_step // 2) % 4]
            brand_hue = (p, sec, acc, p)[(self._pulse_step // 3) % 4]
        else:
            brand_sym = sym("◆", "*")
            route_arrow = sym("━━▸", "->")
            brand_hue = p

        if is_no_color():
            line1 = f"* A2A STUDIO | {proj_name} | {global_lbl} {proj_lbl} | {bridge_lbl} | Theme: {theme_label}"
            line2 = f"{dev['cli']} ({dev_m}) -> {rev['cli']} ({rev_m}) | {snap.state_name} | {iter_str} | {snap.workdir}"
        else:
            dot = sym("·", "|")
            line1 = (
                f"[bold {brand_hue}]{brand_sym} A2A STUDIO[/] [{mut}]{dot}[/] "
                f"[bold]{rich_escape(proj_name)}[/]   "
                f"{global_lbl} {proj_lbl}  {bridge_lbl}{watch_txt}   "
                f"[{mut}]Theme:[/] [{acc}]{rich_escape(theme_label)}[/] [{mut}][ctrl+t][/]"
            )
            line2 = (
                f"{state_lbl}  [{mut}]{dot}[/]  "
                f"[bold {p}]{rich_escape(dev['cli'])}[/][{mut}]({rich_escape(truncate_middle(dev_m, 14))})[/] "
                f"[{sec}]{route_arrow}[/] "
                f"[bold {sec}]{rich_escape(rev['cli'])}[/][{mut}]({rich_escape(truncate_middle(rev_m, 14))})[/]  "
                f"[{mut}]{dot}[/]  [bold]{iter_str}[/]  "
                f"[{mut}]{dot} {rich_escape(truncate_middle(str(snap.workdir), 44))}[/]"
            )
        self.update(f"{line1}\n{line2}")


class CompactRolesBar(Static):
    """Collapsed 2-line role bar displayed on narrow (<80 col) terminals."""

    def render_snapshot(self, snap: WorkspaceSnapshot) -> None:
        dev = snap.settings["developer"]
        rev = snap.settings["reviewer"]
        dev_m = dev.get("model") or "default"
        rev_m = rev.get("model") or "default"
        text = (
            f"DEV [bold]{rich_escape(dev['cli'])}[/] ({rich_escape(truncate_middle(dev_m, 18))}) "
            f"{sym('→', '->')} "
            f"REV [bold]{rich_escape(rev['cli'])}[/] ({rich_escape(truncate_middle(rev_m, 18))}) "
            f"| {status_badge(_state_badge_kind(snap.verdict.upper()), snap.verdict.upper())}"
        )
        if is_no_color():
            text = f"DEV {dev['cli']} ({dev_m}) -> REV {rev['cli']} ({rev_m}) | {snap.verdict.upper()}"
        self.update(text)


class RoleCard(Vertical):
    """Developer or Reviewer role card with aligned Rich grid telemetry."""

    can_focus = True

    def __init__(self, role: str, **kwargs: Any) -> None:
        super().__init__(classes="card", **kwargs)
        self.role = role

    def compose(self) -> ComposeResult:
        is_dev = self.role == "developer"
        title = (
            f"{sym('▸', '>')} DEVELOPER"
            if is_dev
            else f"{sym('◈', '#')} REVIEWER & TESTER"
        )
        yield Static(title, classes="card-title")
        yield Static("Loading...", id=f"role-body-{self.role}")
        with HorizontalGroup(classes="card-actions"):
            if is_dev:
                yield Button("Configure [c]", id="btn-pick-dev", variant="primary")
            else:
                yield Button("Configure [v]", id="btn-pick-rev", variant="primary")
                yield Button("Swap [s]", id="btn-swap-roles")

    def render_role(
        self,
        cfg: dict[str, str],
        provider_status: dict[str, Any] | None,
        theme_id: str = DARK_THEME_NAME,
        is_baton: bool = False,
    ) -> None:
        meta = get_theme_meta(theme_id)
        cli_id = cfg.get("cli") or "-"
        model = cfg.get("model") or "Default / Auto"
        effort = cfg.get("reasoning_effort") or "default"
        if provider_status is None:
            health = status_badge("wait", "Probing", theme_id)
        elif not provider_status.get("installed"):
            health = status_badge("err", "Missing", theme_id)
        elif provider_status.get("authenticated") is False:
            health = status_badge("err", "Auth Err", theme_id)
        else:
            count = len(provider_status.get("models") or [])
            health = status_badge("ok", f"{count} models" if count else "Ready", theme_id)

        self.set_class(is_baton, "is-baton")
        grid = Table.grid(padding=(0, 1), expand=True)
        grid.add_column(style="bold" if is_no_color() else f"bold {meta['muted']}", width=6)
        grid.add_column()
        accent = meta["primary"] if self.role == "developer" else meta["secondary"]
        baton_tag = f" {status_badge('info', 'BATON', theme_id)}" if is_baton else ""
        cli_val = f"{cli_id.upper()} {health}{baton_tag}" if is_no_color() else f"[bold {accent}]{rich_escape(cli_id.upper())}[/] {health}{baton_tag}"
        grid.add_row("CLI", cli_val)
        grid.add_row("Model", rich_escape(truncate_middle(model, 21)))
        grid.add_row("Effort", rich_escape(effort))
        self.query_one(f"#role-body-{self.role}", Static).update(grid)


class IntegrityCard(Vertical):
    """Left-rail summary of latest review verdict, stacked test meter, backups & generated tests."""

    can_focus = True

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(classes="card", **kwargs)

    def compose(self) -> ComposeResult:
        yield Static(f"{sym('◇', '*')} QUALITY & INTEGRITY", classes="card-title")
        yield Static("Loading...", id="integrity-body")

    def render_snapshot(self, snap: WorkspaceSnapshot, theme_id: str = DARK_THEME_NAME) -> None:
        meta = get_theme_meta(theme_id)
        bg = meta["background"]
        verdict = snap.verdict
        self.remove_class("verdict-approved", "verdict-warn", "verdict-err")
        if verdict == "approved":
            self.add_class("verdict-approved")
            v_badge = pill("APPROVED", bg, meta["success"])
        elif verdict == "changes_requested":
            self.add_class("verdict-warn")
            v_badge = pill("CHANGES REQ", bg, meta["warning"])
        elif verdict == "needs_user_input":
            self.add_class("verdict-warn")
            v_badge = pill("NEEDS INPUT", bg, meta["secondary"])
        elif snap.state_name in ("ERROR", "INTERRUPTED"):
            self.add_class("verdict-err")
            v_badge = pill(snap.state_name, "#ffffff", meta["error"])
        else:
            v_badge = status_badge("muted", "NO REPORT", theme_id)

        ts = snap.tests_summary
        grid = Table.grid(padding=(0, 1), expand=True)
        grid.add_column(style="bold" if is_no_color() else f"bold {meta['muted']}", width=7)
        grid.add_column()
        grid.add_row("Verdict", v_badge)
        if ts:
            ex = int(ts.get("executed") or 0)
            pa = int(ts.get("passed") or 0)
            fa = int(ts.get("failed") or 0)
            sk = int(ts.get("skipped") or 0)
            grid.add_row("Tests", render_test_bar(pa, fa, sk, ex, width=10, theme_id=theme_id) + f" {pa}/{ex}")
        else:
            grid.add_row("Tests", "Not run" if is_no_color() else f"[{meta['muted']}]Not yet run[/]")

        bak_lbl = status_badge("ok", "Guard", theme_id) if snap.backup_exists else status_badge("muted", "Standby", theme_id)
        pid_txt = f" · {snap.active_pid['pid']}" if snap.active_pid and snap.active_pid.get("pid") else ""
        sev_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for issue in snap.issues:
            s = str(issue.get("severity") or "medium").lower()
            sev_counts[s] = sev_counts.get(s, 0) + 1
        sev_txt = (
            f"[{meta['error']}]C:{sev_counts['critical']}[/] "
            f"[{meta['warning']}]H:{sev_counts['high']}[/] "
            f"[{meta['secondary']}]M:{sev_counts['medium']}[/] "
            f"[{meta['muted']}]L:{sev_counts['low']}[/]"
            if not is_no_color()
            else f"C:{sev_counts['critical']} H:{sev_counts['high']} M:{sev_counts['medium']} L:{sev_counts['low']}"
        )
        grid.add_row("Issues", sev_txt if snap.issues else (f"[{meta['muted']}]0 issues[/]" if not is_no_color() else "0 issues"))
        grid.add_row("Audit", f"{len(snap.generated_test_files)}t · {bak_lbl}{pid_txt}")
        self.query_one("#integrity-body", Static).update(grid)


class PipelineBar(Static):
    """Connected horizontal relay pipeline with animated conduit flow and live telemetry header."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._pulse_step = 0

    def render_snapshot(self, snap: WorkspaceSnapshot, theme_id: str = DARK_THEME_NAME) -> None:
        meta = get_theme_meta(theme_id)
        state = snap.state_name
        is_live = state in _ACTIVE_STATES
        if is_anim_enabled():
            self._pulse_step = (self._pulse_step + 1) % 24
            spinner = sym(_SPINNER_FRAMES[self._pulse_step % len(_SPINNER_FRAMES)], "*")
            active_conduit = sym(_CONDUIT_ACTIVE[self._pulse_step % len(_CONDUIT_ACTIVE)], "-->")
            idle_conduit = sym(_CONDUIT_IDLE[(self._pulse_step // 3) % len(_CONDUIT_IDLE)], "---")
        else:
            spinner = sym("▸", ">")
            active_conduit = sym("━━━▸", "-->")
            idle_conduit = sym("───▸", "->")

        stage_codes = [code for code, _ in PIPELINE_STAGES]
        active_idx = stage_codes.index(state) if state in stage_codes else -1

        segs: list[str] = []
        for idx, (code, label) in enumerate(PIPELINE_STAGES):
            if code == state:
                prefix = f"{spinner} " if is_live else f"{sym('▸', '>')} "
                badge_bg = meta["success"] if code == "APPROVED" else (meta["warning"] if code == "CHANGES_REQUESTED" else meta["primary"])
                segs.append(pill(f"{prefix}{label}", meta["background"], badge_bg))
            elif active_idx > idx and state != "IDLE":
                if is_no_color():
                    segs.append(f"+ {label}")
                else:
                    segs.append(f"[{meta['success']}]{sym('✓', '+')}[/] [{meta['muted']}]{label}[/]")
            else:
                if is_no_color():
                    segs.append(f"  {label} ")
                else:
                    segs.append(f"[{meta['muted']}]{sym('○', 'o')} {label}[/]")

        baton_role = str(snap.session_state.get("active_role") or "user").upper()
        handoff_mode = str(snap.session_state.get("handoff_mode") or "sync_hook")
        iter_cap = str(snap.max_iterations) if snap.max_iterations > 0 else sym("∞", "inf")
        telem = (
            f"[{meta['muted']}]Baton:[/] [bold]{baton_role}[/]   "
            f"[{meta['muted']}]Iter:[/] [bold]{snap.iteration}/{iter_cap}[/]   "
            f"[{meta['muted']}]Mode:[/] [bold]{rich_escape(handoff_mode)}[/]"
            if not is_no_color()
            else f"Baton: {baton_role} | Iter: {snap.iteration}/{iter_cap} | Mode: {handoff_mode}"
        )

        extra = ""
        if state in ("INTERRUPTED", "CANCELLED", "ERROR"):
            extra = f"   {status_badge('err', state, theme_id)}"
        if is_no_color():
            sep = " -> "
        elif is_live:
            sep = f" [{meta['primary']}]{active_conduit}[/] "
        else:
            sep = f" [{meta['muted']}]{idle_conduit}[/] "
        self.update(f"{telem}\n{sep.join(segs)}{extra}")


class LogStreamPane(Vertical):
    """Filterable, pause/follow-capable streaming log viewer."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._all_lines: list[str] = []
        self._follow = True
        self._level_filter = "ALL"
        self._query_filter = ""
        self._wrap_enabled = True

    def compose(self) -> ComposeResult:
        with HorizontalGroup(id="logs-toolbar"):
            yield Input(placeholder="Filter logs (/)...", id="log-filter-input")
            yield Select(
                [("ALL", "ALL"), ("ERR", "ERR"), ("WARN", "WARN"), ("OK", "OK"), ("INFO", "INFO")],
                value="ALL",
                allow_blank=False,
                id="log-severity-select",
            )
            yield Button("Follow: ON [f]", id="btn-log-follow", variant="primary")
            yield Button("Wrap [g]", id="btn-log-wrap")
            yield Button("Clear", id="btn-log-clear")
        yield RichLog(id="logs-stream", highlight=False, markup=True, max_lines=4000, wrap=True)

    @property
    def follow_enabled(self) -> bool:
        return self._follow

    def toggle_follow(self) -> bool:
        self._follow = not self._follow
        btn = self.query_one("#btn-log-follow", Button)
        btn.label = "Follow: ON [f]" if self._follow else "Follow: PAUSED [f]"
        btn.variant = "primary" if self._follow else "default"
        if self._follow:
            self.query_one("#logs-stream", RichLog).scroll_end(animate=False)
        return self._follow

    def toggle_wrap(self) -> bool:
        self._wrap_enabled = not self._wrap_enabled
        log_widget = self.query_one("#logs-stream", RichLog)
        log_widget.wrap = self._wrap_enabled
        self._rebuild_visible()
        return self._wrap_enabled

    def append_lines(self, lines: list[str]) -> None:
        if not lines:
            return
        self._all_lines.extend(lines)
        if len(self._all_lines) > 5000:
            self._all_lines = self._all_lines[-4000:]
        log_widget = self.query_one("#logs-stream", RichLog)
        for line in lines:
            if self._matches_filter(line):
                log_widget.write(self._format_line(line), scroll_end=self._follow)

    def clear_display(self) -> None:
        self._all_lines.clear()
        self.query_one("#logs-stream", RichLog).clear()

    def set_filter(self, query: str | None = None, level: str | None = None) -> None:
        if query is not None:
            self._query_filter = query.strip()
        if level is not None:
            self._level_filter = level
        self._rebuild_visible()

    def _matches_filter(self, line: str) -> bool:
        if self._level_filter != "ALL" and classify_log_severity(line) != self._level_filter:
            return False
        if self._query_filter:
            if any(ch.isupper() for ch in self._query_filter):
                return self._query_filter in line
            return self._query_filter.lower() in line.lower()
        return True

    def _format_line(self, line: str) -> str:
        sev = classify_log_severity(line)
        escaped = rich_escape(line)
        if is_no_color():
            return f"[{sev}] {escaped}"
        theme_id = str(getattr(self.app, "theme", "") or DARK_THEME_NAME)
        meta = get_theme_meta(theme_id)
        palette = {
            "ERR": meta["error"],
            "WARN": meta["warning"],
            "OK": meta["success"],
            "INFO": meta["foreground"],
        }
        return f"[{palette.get(sev, meta['foreground'])}]{escaped}[/]"

    def _rebuild_visible(self) -> None:
        log_widget = self.query_one("#logs-stream", RichLog)
        log_widget.clear()
        for line in self._all_lines:
            if self._matches_filter(line):
                log_widget.write(self._format_line(line), scroll_end=False)
        if self._follow:
            log_widget.scroll_end(animate=False)


class _NavigableTable(DataTable):
    """DataTable that forwards 1-4 top-level tab hotkeys cleanly."""

    def on_key(self, event: Any) -> None:
        tab_map = {
            "1": "tab-monitor",
            "2": "tab-logs",
            "3": "tab-audit",
            "4": "tab-providers",
        }
        if event.key in tab_map and len(self.app.screen_stack) == 1:
            self.app.action_tab(tab_map[event.key])
            event.stop()


class IssueTable(_NavigableTable):
    """Virtualized DataTable listing structured issues from .workflow/audit_report.json."""

    def on_mount(self) -> None:
        self.cursor_type = "row"
        self.zebra_stripes = True
        self.add_columns("Severity", "Location", "Summary")

    def populate_issues(self, issues: list[dict[str, Any]], theme_id: str | None = None) -> None:
        self.clear()
        meta = get_theme_meta(theme_id or DARK_THEME_NAME)
        for idx, issue in enumerate(issues):
            sev = str(issue.get("severity") or "medium").upper()
            loc = f"{issue.get('file') or '?'}:{issue.get('line') or '-'}"
            desc = str(issue.get("description") or "").replace("\n", " ")
            sev_cell: Any = sev
            if not is_no_color():
                sev_color = {
                    "CRITICAL": f"bold {meta['error']}",
                    "HIGH": meta["error"],
                    "MEDIUM": meta["warning"],
                    "LOW": meta["muted"],
                }.get(sev, meta["foreground"])
                sev_cell = Text(sev, style=sev_color)
            self.add_row(sev_cell, truncate_middle(loc, 30), truncate_middle(desc, 68), key=str(idx))


class ProviderTable(_NavigableTable):
    """Virtualized DataTable showing all discovered CLI adapters and catalog status."""

    def on_mount(self) -> None:
        self.cursor_type = "row"
        self.zebra_stripes = True
        self.add_columns("CLI", "Status", "Auth", "Models", "Executable")

    def populate_catalogs(self, catalogs: list[dict[str, Any]], theme_id: str | None = None) -> None:
        self.clear()
        meta = get_theme_meta(theme_id or DARK_THEME_NAME)
        installed_catalogs = [c for c in catalogs if c.get("installed")]
        for c in installed_catalogs:
            pid = str(c.get("id") or "")
            is_inst = True
            installed = f"{sym('✓', '+')} READY"
            auth_val = c.get("authenticated")
            auth_txt = (
                f"{sym('✓', '+')} OK"
                if auth_val is True
                else (f"{sym('✗', 'x')} FAILED" if auth_val is False else "? UNKNOWN")
            )
            models_n = str(len(c.get("models") or []))
            exe = truncate_middle(str(c.get("executable") or "-"), 36)
            if not is_no_color():
                inst_cell: Any = Text(installed, style=meta["success"] if is_inst else meta["muted"])
                auth_cell: Any = Text(
                    auth_txt,
                    style=meta["success"] if auth_val is True else (meta["error"] if auth_val is False else meta["warning"]),
                )
            else:
                inst_cell = installed
                auth_cell = auth_txt
            self.add_row(pid, inst_cell, auth_cell, models_n, exe, key=pid)


class ConfigTable(_NavigableTable):
    """Virtualized DataTable listing validated .workflow/config.json settings."""

    def on_mount(self) -> None:
        self.cursor_type = "row"
        self.zebra_stripes = True
        self.add_columns("Key", "Value", "Description")

    def populate_config(self, cfg: dict[str, Any]) -> None:
        descriptions = {
            "max_iterations": "0 = dynamic unlimited until approved",
            "timeout": "CLI execution timeout in seconds (1..3600)",
            "block_on_severities": "Severities requiring Developer fix loop",
            "preflight_checks": "0-quota Python/JSON syntax preflight",
            "diff_scoped": "Scope re-review prompts to recent diff",
            "reviewer_profile": "default | qa | security | performance",
            "test_command": "Host test command verified before approval",
        }
        self.clear()
        for key in sorted(cfg):
            val = cfg[key]
            val_str = "unlimited (0)" if key == "max_iterations" and val == 0 else str(val)
            self.add_row(key, truncate_middle(val_str, 34), descriptions.get(key, ""), key=key)


def _state_badge_kind(state_name: str) -> str:
    if state_name in ("APPROVED", "PASSED"):
        return "ok"
    if state_name in ("CHANGES_REQUESTED", "NEEDS_USER_INPUT"):
        return "warn"
    if state_name in ("REVIEW_PENDING", "REVIEWER_ACTIVE", "DEVELOPER_ACTIVE"):
        return "info"
    if state_name in ("ERROR", "INTERRUPTED", "CANCELLED"):
        return "err"
    return "muted"
