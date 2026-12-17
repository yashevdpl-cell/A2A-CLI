"""Unified theme-aware Rich terminal chrome for the `a2a` CLI.

Shares all 8 curated dark palettes from `a2a_tui.themes` with the full-screen TUI.
Falls back cleanly to plain linear text when stdout is piped, NO_COLOR is set,
or Rich is unavailable. Never prints chrome during `--json` machine invocations.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import sys
import time
from typing import Any, Iterator

from a2a_tui.themes import (
    THEME_CATALOG,
    get_theme_meta,
    is_anim_enabled,
    is_ascii_only,
    is_no_color,
    load_saved_cli_theme_id,
    pill,
    render_test_bar,
    status_badge,
    sym,
    truncate_middle,
)


ESSENTIAL_COMMANDS: tuple[tuple[str, str], ...] = (
    ("tui", "Launch full-screen A2A Studio TUI"),
    ("dev [prompt]", "Start interactive Developer CLI (or --headless loop)"),
    ("use <dev> [rev]", "Quick-switch CLIs/models (e.g. a2a use minimax kilo)"),
    ("on / off", "Enable or disable global A2A review hooks"),
    ("status", "Show active Developer -> Reviewer & health summary"),
    ("stop / resume", "Stop loop & resume from exact stopped Dev/Reviewer side"),
    ("reset", "Clear workflow state/artifacts & start fresh"),
    ("theme [id]", "Interactive CLI theme picker (independent of TUI)"),
)


COMMAND_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "CORE WORKFLOW",
        (
            ("tui", "Launch full-screen A2A Studio TUI"),
            ("dev [prompt]", "Start interactive Developer CLI (or --headless loop)"),
            ("stop", "Kill active review/loop & save resume checkpoint"),
            ("resume", "Resume from exact stopped Developer or Reviewer side"),
            ("reset", "Clear workflow state/artifacts & start fresh"),
        ),
    ),
    (
        "CLIs & CONFIG",
        (
            ("on / off", "Enable or disable global A2A review hooks"),
            ("project [act]", "Toggle or inspect per-project A2A hooks"),
            ("setup", "Interactive picker for Developer & Reviewer"),
            ("use <dev> [rev]", "Quick-switch CLIs/models (e.g. a2a use minimax kilo)"),
            ("swap", "Flip Developer and Reviewer roles atomically"),
            ("models", "Inspect installed CLIs, auth & accessible models"),
            ("status", "Show active Developer -> Reviewer & health summary"),
            ("config [act]", "View or interactively edit .workflow/config.json"),
            ("theme [id]", "Interactive CLI theme picker (independent of TUI)"),
        ),
    ),
    (
        "SYSTEM",
        (
            ("report", "Print latest or archived .workflow/audit.md report"),
            ("clean", "Remove stale .workflow/ signal files"),
            ("logs", "View or clear A2A runtime logs"),
            ("doctor", "Diagnose binaries, hooks, BOM & sync drift"),
            ("sync", "Deploy scripts, .cmd shims & VS Code extension"),
            ("test", "Run 0-quota mocked self-test suite"),
        ),
    ),
)


def _active_theme() -> tuple[str, dict[str, Any]]:
    tid = load_saved_cli_theme_id()
    return tid, get_theme_meta(tid)


def _anim_enabled() -> bool:
    return is_anim_enabled() and bool(getattr(sys.stdout, "isatty", lambda: False)())


def _rich_available() -> bool:
    try:
        import rich  # noqa: F401
        return True
    except ImportError:
        return False


def _console(stderr: bool = False) -> Any:
    from rich.console import Console

    stream = sys.stderr if stderr else sys.stdout
    is_tty = bool(getattr(stream, "isatty", lambda: False)())
    return Console(
        file=stream,
        force_terminal=is_tty,
        no_color=is_no_color() or not is_tty,
        highlight=False,
    )


def _box_style() -> Any:
    from rich import box
    return box.ASCII if is_ascii_only() else box.ROUNDED


@contextmanager
def rich_spinner(message: str) -> Iterator[None]:
    """Show a sleek Braille spinner on stderr only on interactive TTYs."""
    is_tty = bool(getattr(sys.stderr, "isatty", lambda: False)())
    if not is_tty or not _rich_available() or not is_anim_enabled():
        yield
        return
    _, meta = _active_theme()
    con = _console(stderr=True)
    with con.status(f"[bold {meta['primary']}]{message}[/]", spinner="dots"):
        yield


def print_studio_home(
    version: str,
    settings: dict[str, dict[str, str]],
    global_on: bool,
    project_enabled: bool,
    bridge_up: bool,
    workdir: str,
    animate: bool = True,
    show_all: bool = False,
) -> None:
    """Render bare `a2a` (concise essentials) or `a2a help` / `--help` (full command directory)."""
    dev = settings["developer"]
    rev = settings["reviewer"]
    dev_m = dev.get("model") or "default"
    rev_m = rev.get("model") or "default"
    tid, meta = _active_theme()

    if not _rich_available():
        print(f"A2A Studio v{version} - Manage A2A Multi-CLI Developer + Reviewer workflow.\n")
        print(
            f"State: {'ON' if global_on else 'OFF'} | Theme: {meta['label']} | "
            f"Dev: {dev['cli']} ({dev_m}) -> Rev: {rev['cli']} ({rev_m})\n"
        )
        if show_all:
            for group, items in COMMAND_GROUPS:
                print(f"{group}:")
                for name, desc in items:
                    print(f"  {name:<18} {desc}")
                print()
        else:
            print("ESSENTIAL COMMANDS:")
            for name, desc in ESSENTIAL_COMMANDS:
                print(f"  {name:<18} {desc}")
            print()
        print("Run 'a2a help' for all commands | 'a2a <command> --help' for options.")
        return

    from rich.live import Live
    from rich.markup import escape as esc
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    con = _console(stderr=False)
    p = meta["primary"]
    sec = meta["secondary"]
    acc = meta["accent"]
    suc = meta["success"]
    err = meta["error"]
    warn = meta["warning"]
    bg = meta["background"]
    mut = meta["muted"]
    bdr = meta["border"]

    def _build_hero(phase: int) -> Panel:
        frames = (p, sec, acc, p, sec, acc)
        arrows = ("━━▸", "━▸ ", "▸  ", " ━━", "━━▸", "━━▸")
        dias = ("◆", "◈", "◇", "◈", "◆", "◆")
        c1 = frames[phase % len(frames)] if not is_no_color() else ""
        mode_chip = pill("⏻ A2A ON", bg, suc) if global_on else pill("⏻ A2A OFF", bg, warn)
        proj_chip = pill("PROJ ON", bg, sec) if project_enabled else pill("PROJ OFF", bg, warn)
        br_chip = status_badge("ok", "Bridge Live", tid) if bridge_up else status_badge("muted", "Bridge Idle", tid)
        arrow = sym(arrows[phase % len(arrows)], "->")
        dia = sym(dias[phase % len(dias)], "*")
        dot = sym("·", "|")

        hdr = Text.from_markup(
            f"[bold {c1}]{dia} A2A STUDIO[/] [{mut}]v{esc(version)}[/]  "
            f"[{mut}]{dot}[/]  Manage A2A Multi-CLI Developer + Reviewer workflow.\n"
            f"{mode_chip} {proj_chip}  "
            f"[bold {p}]{esc(dev['cli'])}[/] [{mut}]({esc(truncate_middle(dev_m, 20))})[/] "
            f"[{sec}]{arrow}[/] "
            f"[bold {sec}]{esc(rev['cli'])}[/] [{mut}]({esc(truncate_middle(rev_m, 20))})[/]  "
            f"[{mut}]{dot}[/]  {br_chip}  "
            f"[{mut}]{dot} Theme:[/] [{acc}]{esc(meta['label'])}[/]\n"
            f"[{mut}]Workspace:[/] {esc(truncate_middle(workdir, 66))}"
        )
        return Panel(
            hdr,
            box=_box_style(),
            border_style=c1 if not is_no_color() else "none",
            padding=(0, 2),
        )

    if animate and _anim_enabled():
        with Live(_build_hero(0), console=con, transient=False, refresh_per_second=30) as live:
            for idx in range(1, 6):
                time.sleep(0.038)
                live.update(_build_hero(idx))
    else:
        con.print(_build_hero(5))

    if not show_all:
        tbl = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2))
        tbl.add_column(style=f"bold {p}" if not is_no_color() else "bold", min_width=18, no_wrap=True)
        tbl.add_column()
        for name, desc in ESSENTIAL_COMMANDS:
            tbl.add_row(f"  {name}", desc)
        con.print(Panel(
            tbl,
            title=f"[bold {sec}]COMMANDS[/]" if not is_no_color() else "COMMANDS",
            title_align="left",
            box=_box_style(),
            border_style=bdr if not is_no_color() else "none",
            padding=(0, 1),
        ))
        con.print(
            f"[{mut}]Run [bold {meta['foreground']}]a2a help[/] for all commands  "
            f"{sym('·', '|')}  [bold {meta['foreground']}]a2a <command> --help[/] for options  "
            f"{sym('·', '|')}  [bold {meta['foreground']}]a2a -V[/] for version[/]"
            if not is_no_color()
            else "Run 'a2a help' for all commands | 'a2a <command> --help' for options | 'a2a -V' for version."
        )
        return

    tbl = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2))
    tbl.add_column(style=f"bold {p}" if not is_no_color() else "bold", min_width=18, no_wrap=True)
    tbl.add_column()
    for group_name, items in COMMAND_GROUPS:
        tbl.add_row(f"[bold {sec}]{group_name}[/]" if not is_no_color() else group_name, "")
        for name, desc in items:
            tbl.add_row(f"  {name}", desc)
        tbl.add_row("", "")
    con.print(tbl)
    con.print(
        f"[{mut}]Run [bold {meta['foreground']}]a2a <command> --help[/] for options  "
        f"{sym('·', '|')}  [bold {meta['foreground']}]a2a -V[/] for version[/]"
        if not is_no_color()
        else "Run 'a2a <command> --help' for options | 'a2a -V' for version."
    )


def print_command_help(subparser: Any, cmd_name: str) -> None:
    """Render themed Rich command help while preserving full argparse option details."""
    if not _rich_available() or is_no_color():
        subparser.print_help()
        return

    from rich.markup import escape as esc
    from rich.panel import Panel
    from rich.table import Table

    _, meta = _active_theme()
    con = _console(stderr=False)
    p = meta["primary"]
    sec = meta["secondary"]
    mut = meta["muted"]
    bdr = meta["border"]

    usage = subparser.format_usage().replace("usage:", "").strip()
    desc = getattr(subparser, "description", None) or ""
    rows: list[tuple[str, str]] = []
    for action in getattr(subparser, "_actions", []):
        opts = ", ".join(action.option_strings) if action.option_strings else (action.metavar or action.dest)
        help_txt = str(action.help or "")
        if help_txt == "==SUPPRESS==":
            continue
        rows.append((opts, help_txt))

    grid = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2))
    grid.add_column(style=f"bold {sec}", min_width=20, no_wrap=True)
    grid.add_column()
    grid.add_row("Usage", f"[bold {p}]{esc(usage)}[/]")
    if desc:
        grid.add_row("Summary", esc(desc))
    if rows:
        grid.add_row("", "")
        grid.add_row(f"[bold {p}]OPTIONS & ARGS[/]", "")
        for opt, htxt in rows:
            grid.add_row(f"  {esc(opt)}", esc(htxt))

    con.print(
        Panel(
            grid,
            title=f"[bold {p}]{sym('◆', '*')} a2a {esc(cmd_name)}[/]",
            title_align="left",
            box=_box_style(),
            border_style=bdr,
            padding=(0, 2),
        )
    )


def print_role_card_rich(
    settings: dict[str, dict[str, str]],
    state_label: str = "ON",
    project_name: str = "",
    bridge_up: bool | None = None,
) -> None:
    """Render a sleek Dev -> Rev routing card cleanly on stdout."""
    dev = settings["developer"]
    rev = settings["reviewer"]
    if not _rich_available():
        for role in ("developer", "reviewer"):
            r = settings[role]
            print(
                f"  {role.title():<9}: {r['cli']} | model={r.get('model') or 'default'} | "
                f"effort={r.get('reasoning_effort') or 'default'}"
            )
        return

    from rich.markup import escape as esc
    from rich.panel import Panel
    from rich.table import Table

    _, meta = _active_theme()
    con = _console(stderr=False)
    bg = meta["background"]
    mut = meta["muted"]
    grid = Table.grid(padding=(0, 2))
    grid.add_column(width=10)
    grid.add_column(style="bold", width=14)
    grid.add_column()
    grid.add_row(
        pill("DEV", bg, meta["primary"]),
        esc(dev["cli"]),
        f"model={esc(dev.get('model') or 'default')}  [{mut}]effort={esc(dev.get('reasoning_effort') or 'default')}[/]",
    )
    grid.add_row(
        pill("REV", bg, meta["secondary"]),
        esc(rev["cli"]),
        f"model={esc(rev.get('model') or 'default')}  [{mut}]effort={esc(rev.get('reasoning_effort') or 'default')}[/]",
    )
    title = f"A2A [{state_label}]" + (f" · {project_name}" if project_name else "")
    if bridge_up is not None:
        title += " · Bridge Live" if bridge_up else " · Bridge Idle"
    con.print(
        Panel(
            grid,
            title=f"[bold {meta['primary']}]{esc(title)}[/]",
            title_align="left",
            box=_box_style(),
            border_style=meta["success"] if state_label == "ON" else meta["border"],
            padding=(0, 1),
        )
    )


def print_status_rich(payload: dict[str, Any]) -> None:
    """Render themed status dashboard panel for `a2a status`."""
    if not _rich_available():
        dev = payload["developer"]
        rev = payload["reviewer"]
        print(f"A2A CLI v{payload['version']}")
        print(f"A2A global mode:  {payload['global_mode'].upper()}")
        print(f"  hooks.json:     {payload['hooks_enabled']}")
        print(f"  handoff rule:   {payload['handoff_rule']}")
        print(f"  VS Code bridge: {payload['vscode_bridge']}")
        print(f"  codex-watch:    {payload['codex_watcher']}")
        print(f"  Developer CLI:  {dev['cli']} (model: {dev.get('model') or 'default'}, effort: {dev.get('reasoning_effort') or 'default'})")
        print(f"  Reviewer CLI:   {rev['cli']} (model: {rev.get('model') or 'default'}, effort: {rev.get('reasoning_effort') or 'default'})")
        print(f"Project ({payload['project']}): {'ENABLED' if payload['project_enabled'] else 'DISABLED'}")
        print(f"  lifecycle state:{payload['session_state'].get('state', 'IDLE')}")
        if payload["review_in_progress"]:
            print(f"  active review:  in progress (iteration {payload['current_iteration'] or 1})")
        return

    from rich.markup import escape as esc
    from rich.panel import Panel
    from rich.table import Table

    tid, meta = _active_theme()
    con = _console(stderr=False)
    p = meta["primary"]
    sec = meta["secondary"]
    mut = meta["muted"]
    bg = meta["background"]

    dev = payload["developer"]
    rev = payload["reviewer"]
    sess = payload.get("session_state") or {}
    state_name = str(sess.get("state") or "IDLE")
    global_on = payload["global_mode"] == "on"
    proj_on = bool(payload["project_enabled"])

    hdr_grid = Table.grid(padding=(0, 2))
    hdr_grid.add_column(style=f"bold {mut}", width=17)
    hdr_grid.add_column()

    g_badge = pill("⏻ ON", bg, meta["success"]) if global_on else pill("⏻ OFF", bg, meta["warning"])
    p_badge = pill("ENABLED", bg, sec) if proj_on else pill("DISABLED", bg, meta["warning"])
    br_badge = status_badge("ok", "alive", tid) if payload["vscode_bridge"] == "alive" else status_badge("muted", "inactive", tid)
    wt_badge = status_badge("info", "alive", tid) if payload["codex_watcher"] == "alive" else status_badge("muted", "inactive", tid)

    stages = [
        ("Developer", state_name == "DEVELOPER_ACTIVE", state_name in ("REVIEW_PENDING", "REVIEWER_ACTIVE", "CHANGES_REQUESTED", "APPROVED")),
        ("Reviewer", state_name in ("REVIEW_PENDING", "REVIEWER_ACTIVE"), state_name in ("CHANGES_REQUESTED", "APPROVED")),
        ("Tests", state_name == "REVIEWER_ACTIVE", bool(payload.get("latest_audit") and payload["latest_audit"].get("tests_run"))),
        ("Verdict", state_name in ("CHANGES_REQUESTED", "NEEDS_USER_INPUT"), state_name == "APPROVED"),
    ]
    pipe_parts: list[str] = []
    for lbl, is_act, is_done in stages:
        if is_act:
            pipe_parts.append(pill(lbl, bg, p if lbl != "Verdict" else meta["warning"]))
        elif is_done:
            pipe_parts.append(f"[{meta['success']}]{sym('✓', '+')} {lbl}[/]" if not is_no_color() else f"+ {lbl}")
        else:
            pipe_parts.append(f"[{mut}]{sym('○', 'o')} {lbl}[/]" if not is_no_color() else f"o {lbl}")
    pipe_sep = f" [{meta['border']}]{sym('━━▸', '->')}[/] " if not is_no_color() else " -> "

    hdr_grid.add_row("Global Mode", f"{g_badge}   [{mut}]hooks.json=[/]{payload['hooks_enabled']}  [{mut}]handoff=[/]{esc(payload['handoff_rule'])}")
    hdr_grid.add_row("Project", f"{p_badge}   [bold]{esc(payload['project'])}[/]  [{mut}]({esc(truncate_middle(payload['project_path'], 44))})[/]")
    hdr_grid.add_row("Live Daemons", f"VS Code Bridge: {br_badge}   {sym('·', '|')}   Watcher: {wt_badge}")
    hdr_grid.add_row("Pipeline", pipe_sep.join(pipe_parts))
    hdr_grid.add_row("Lifecycle", f"[bold {p}]{esc(state_name)}[/]   [{mut}]{sym('·', '|')}[/]   Iter {payload['current_iteration'] or 0}")
    hdr_grid.add_row(
        "Developer",
        f"[bold {p}]{esc(dev['cli'])}[/]  [{mut}]model=[/]{esc(dev.get('model') or 'default')}  [{mut}]effort=[/]{esc(dev.get('reasoning_effort') or 'default')}",
    )
    hdr_grid.add_row(
        "Reviewer",
        f"[bold {sec}]{esc(rev['cli'])}[/]  [{mut}]model=[/]{esc(rev.get('model') or 'default')}  [{mut}]effort=[/]{esc(rev.get('reasoning_effort') or 'default')}",
    )

    audit = payload.get("latest_audit")
    if isinstance(audit, dict):
        verdict = str(audit.get("verdict") or "none").upper()
        ts = audit.get("tests_run") or {}
        if ts:
            bar = render_test_bar(
                int(ts.get("passed") or 0),
                int(ts.get("failed") or 0),
                int(ts.get("skipped") or 0),
                int(ts.get("executed") or 0),
                width=12,
                theme_id=tid,
            )
            hdr_grid.add_row("Latest Audit", f"[bold]{esc(verdict)}[/]  {bar}  [{mut}]{audit.get('issue_count', 0)} issues[/]")
        else:
            hdr_grid.add_row("Latest Audit", f"[bold]{esc(verdict)}[/]  [{mut}]{audit.get('issue_count', 0)} issues[/]")

    con.print(
        Panel(
            hdr_grid,
            title=f"[bold {p}]{sym('◆', '*')} A2A Studio Status[/] [{mut}]v{esc(payload['version'])} · {esc(meta['label'])}[/]",
            title_align="left",
            box=_box_style(),
            border_style=meta["border"],
            padding=(0, 2),
        )
    )


def print_doctor_rich(checks: list[dict[str, Any]], issues: int) -> None:
    """Render themed diagnostics table for `a2a doctor`."""
    if not _rich_available():
        for item in checks:
            tag = "OK" if item["ok"] else ("WARN" if item["name"] == "VS Code bridge" else "DRIFT")
            print(f"[{tag}] {item['name']}: {item['detail']}")
        if issues:
            print(f"\nDoctor finished with {issues} issue(s). Run 'a2a doctor --fix' or 'a2a sync' to repair.")
        else:
            print("\nDoctor passed: all checks OK.")
        return

    from rich.markup import escape as esc
    from rich.panel import Panel
    from rich.table import Table

    tid, meta = _active_theme()
    con = _console(stderr=False)
    tbl = Table(box=None, header_style=f"bold {meta['primary']}", pad_edge=False, padding=(0, 2))
    tbl.add_column("Check", style="bold", min_width=20)
    tbl.add_column("Status", min_width=10)
    tbl.add_column("Details", style=meta["muted"])

    for item in checks:
        ok = bool(item["ok"])
        if ok:
            st = status_badge("ok", "OK", tid)
        elif item["name"] == "VS Code bridge":
            st = status_badge("warn", "IDLE", tid)
        else:
            st = status_badge("err", "ISSUE", tid)
        tbl.add_row(esc(str(item["name"])), st, esc(truncate_middle(str(item["detail"]), 60)))

    con.print(
        Panel(
            tbl,
            title=f"[bold {meta['primary']}]{sym('◆', '*')} A2A Doctor Diagnostics[/]",
            title_align="left",
            box=_box_style(),
            border_style=meta["success"] if issues == 0 else meta["error"],
            padding=(0, 1),
        )
    )
    if issues:
        con.print(
            f"[bold {meta['error']}]Doctor finished with {issues} issue(s).[/] "
            f"[{meta['muted']}]Run [bold]a2a doctor --fix[/] or [bold]a2a sync[/] to repair.[/]"
        )
    else:
        con.print(f"[bold {meta['success']}]Doctor passed: all checks OK.[/]")


def print_themes_rich(current_id: str) -> None:
    """Render all 8 curated CLI themes with numeric IDs, swatches, and active marker."""
    if not _rich_available():
        for idx, (tid, label, desc, spec) in enumerate(THEME_CATALOG, start=1):
            mark = "*" if tid == current_id else " "
            mode = "DARK" if spec.get("dark", True) else "LIGHT"
            print(f"{mark} {idx:>2}. {tid:<14} [{mode}] {label} - {desc}")
        return

    from rich.markup import escape as esc
    from rich.table import Table

    _, meta = _active_theme()
    con = _console(stderr=False)
    tbl = Table(box=None, header_style=f"bold {meta['primary']}", pad_edge=False, padding=(0, 1))
    tbl.add_column("#", width=2, justify="right", style=meta["muted"])
    tbl.add_column("On", width=2, justify="center")
    tbl.add_column("ID", style="bold", no_wrap=True)
    tbl.add_column("Mode", width=5, no_wrap=True)
    tbl.add_column("Name", no_wrap=True)
    tbl.add_column("Colors", no_wrap=True)
    tbl.add_column("Description", style=meta["muted"], overflow="ellipsis", no_wrap=True)

    for idx, (tid, label, desc, spec) in enumerate(THEME_CATALOG, start=1):
        active = f"[bold {meta['success']}]{sym('✓', '*')}[/]" if tid == current_id else ""
        mode = "DARK" if spec.get("dark", True) else "LIGHT"
        swatches = (
            f"[{spec['primary']}]■[/][{spec['secondary']}]■[/][{spec['accent']}]■[/]"
            f"[{spec['success']}]■[/][{spec['warning']}]■[/][{spec['error']}]■[/]"
            if not is_no_color()
            else "---"
        )
        tbl.add_row(str(idx), active, esc(tid), mode, esc(label), swatches, esc(desc))

    con.print(tbl)
    con.print(f"[{meta['muted']}]Switch with: [bold]a2a theme <1-8 | id>[/] or run [bold]a2a theme[/] interactively.[/]")


def print_error_panel(title: str, message: str, hint: str = "", stderr: bool = True) -> None:
    """Render a structured error panel with actionable recovery guidance."""
    if not _rich_available() or is_no_color():
        stream = sys.stderr if stderr else sys.stdout
        print(f"[ERROR] {title}: {message}", file=stream)
        if hint:
            print(f"  Hint: {hint}", file=stream)
        return

    from rich.markup import escape as esc
    from rich.panel import Panel

    _, meta = _active_theme()
    con = _console(stderr=stderr)
    body = esc(message)
    if hint:
        body += f"\n[{meta['muted']}]Recovery:[/] [bold]{esc(hint)}[/]"
    con.print(
        Panel(
            body,
            title=f"[bold {meta['error']}]{sym('✗', 'x')} {esc(title)}[/]",
            title_align="left",
            box=_box_style(),
            border_style=meta["error"],
            padding=(0, 2),
        )
    )


def print_models_rich(results: list[dict[str, Any]]) -> None:
    """Render borderless aligned provider & accessible model catalog."""
    if not results:
        print("\nNo installed AI CLIs detected on PATH.")
        return

    if not _rich_available():
        for status in results:
            print(f"\n[{status['display_name']}] ({status['id']})")
            print(f"  Installed: {status['installed']} ({status['executable'] or 'not found'})")
            print(f"  Auth:      {status['auth_detail']}")
        return

    from rich.markup import escape as esc
    from rich.table import Table

    tid, meta = _active_theme()
    con = _console(stderr=False)
    tbl = Table(box=None, header_style=f"bold {meta['primary']}", pad_edge=False, padding=(0, 2))
    tbl.add_column("CLI", style="bold")
    tbl.add_column("Status")
    tbl.add_column("Auth")
    tbl.add_column("Models", justify="right")
    tbl.add_column("Executable")

    for s in results:
        inst = status_badge("ok", "Ready", tid) if s.get("installed") else status_badge("muted", "Missing", tid)
        auth_val = s.get("authenticated")
        auth_txt = (
            status_badge("ok", "OK", tid)
            if auth_val is True
            else (status_badge("err", "Failed", tid) if auth_val is False else status_badge("warn", "Unknown", tid))
        )
        models = s.get("models") or []
        exe = truncate_middle(str(s.get("executable") or "-"), 40)
        tbl.add_row(f"{s['display_name']} ({s['id']})", inst, auth_txt, str(len(models)), esc(exe))

    con.print(tbl)
    for s in results:
        models = s.get("models") or []
        if not models:
            continue
        con.print(f"\n[bold {meta['secondary']}]{esc(s['display_name'])} models ({len(models)}):[/]")
        for m in models:
            effs = m.get("reasoning_efforts") or []
            eff_str = f" [{meta['muted']}][efforts: {', '.join(effs)}][/]" if effs else ""
            con.print(f"  {sym('·', '-')} [bold]{esc(m['id'])}[/] [{meta['muted']}]({esc(m.get('label') or m['id'])})[/]{eff_str}")


def print_project_config_rich(cfg: dict[str, Any], cfg_path: Any) -> None:
    """Render `.workflow/config.json` as an aligned, scannable Rich table."""
    descriptions = {
        "max_iterations": "0 = dynamic unlimited until approved, or N >= 1",
        "timeout": "Per-CLI execution timeout in seconds (1..3600)",
        "block_on_severities": "Issue severities requiring Developer fixes",
        "preflight_checks": "Run 0-quota Python/JSON syntax preflight checks",
        "diff_scoped": "Scope re-review prompts to recent file diff",
        "reviewer_profile": "Audit focus: default | qa | security | performance",
        "test_command": "Host test command re-run before approval",
    }
    if not _rich_available():
        print(f"Config ({cfg_path}):")
        for idx, (k, v) in enumerate(cfg.items(), start=1):
            print(f"  {idx}. {k}: {v!r}")
        return

    from rich.markup import escape as esc
    from rich.table import Table

    _, meta = _active_theme()
    con = _console(stderr=False)
    con.print(
        f"[bold {meta['primary']}]PROJECT CONFIG[/] [{meta['muted']}]({esc(str(cfg_path))})[/]"
        if not is_no_color()
        else f"PROJECT CONFIG ({cfg_path})"
    )
    tbl = Table(box=None, header_style=f"bold {meta['secondary']}", pad_edge=False, padding=(0, 2))
    tbl.add_column("#", style=meta["muted"], width=3, justify="right")
    tbl.add_column("Key", style=f"bold {meta['primary']}", min_width=20, no_wrap=True)
    tbl.add_column("Value", style="bold")
    tbl.add_column("Description", style=meta["muted"])

    for idx, k in enumerate(cfg.keys(), start=1):
        v = cfg[k]
        if k == "max_iterations" and v == 0:
            val_str = "0 (unlimited)"
        elif isinstance(v, list):
            val_str = ", ".join(str(x) for x in v)
        elif v == "":
            val_str = "(none)"
        else:
            val_str = str(v)
        tbl.add_row(str(idx), k, esc(val_str), descriptions.get(k, ""))
    con.print(tbl)
