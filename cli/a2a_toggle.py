"""A2A Multi-CLI Developer + Reviewer management CLI.

Usage:
  a2a tui [--no-tui]                 Open interactive Textual TUI studio dashboard
  a2a on | off | status              Enable/disable global A2A or inspect state
  a2a dev [prompt]                   Launch configured Developer CLI session
  a2a stop                           Stop active review/loop and save resume checkpoint
  a2a resume                         Resume from exact stopped Developer or Reviewer side
  a2a reset [--yes]                  Clear workflow state/artifacts and start fresh
  a2a setup                          Interactive arrow/fuzzy picker for CLI & model
  a2a use <dev> [rev]                Quick-switch CLIs/models (e.g. a2a use minimax kilo)
  a2a swap                           Swap Developer and Reviewer roles
  a2a models [--refresh]             Show installed CLIs, auth, and models
  a2a project <on | off | status>    Toggle or inspect per-project A2A opt-out
  a2a config [show | get | set | reset]  Inspect or update .workflow/config.json
  a2a theme [name] [--tui]           Pick or list CLI (or --tui) color themes
  a2a report [--iter N]              Print the latest or archived audit report
  a2a clean [--all]                  Remove stale .workflow/ signal files
  a2a logs [--tail N]                Show recent A2A hook & bridge logs
  a2a doctor [--fix]                 Check binaries, hooks, BOM, bridge, and sync drift
  a2a sync                           Sync repo scripts, .cmd shims & VS Code extension
  a2a test                           Run 0-quota mocked self-tests
  a2a help [command]                 Show help for a2a or a specific command
"""

from __future__ import annotations

import argparse
from collections import Counter
import difflib
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any
import uuid

HERE = Path(__file__).resolve().parent
HOOKS_FALLBACK = Path.home() / ".gemini" / "config" / "hooks"
if str(HOOKS_FALLBACK) not in sys.path:
    sys.path.append(str(HOOKS_FALLBACK))
if str(HERE) in sys.path:
    sys.path.remove(str(HERE))
sys.path.insert(0, str(HERE))

import coordinator  # noqa: E402
import providers  # noqa: E402

CFG_DIR = Path.home() / ".gemini" / "config"
HOOKS_DIR = CFG_DIR / "hooks"
HOOKS_JSON = CFG_DIR / "hooks.json"
DISABLED_FLAG = CFG_DIR / "a2a_disabled"
RULE_ACTIVE = CFG_DIR / "rules" / "codex_handoff.md"
RULE_DISABLED = CFG_DIR / "rules" / "codex_handoff.md.disabled"
CODEX_HANDOFF_RULE_TEXT = (
    "---\n"
    "trigger: always_on\n"
    "description: Enforce strict Developer role and automatically hand off to configured Reviewer CLI for coding tasks\n"
    "---\n\n"
    "When the user asks you to build, create, or fix a project, app, script, or feature (coding tasks—not pure Q&A):\n"
    "1. First create `.workflow/requirement.md` summarizing the user's requirements clearly if missing, "
    "and whenever the user asks for a new or updated feature on an existing project, automatically update/append it to `.workflow/requirement.md` before coding.\n"
    "2. Implement or fix application source code plus required project config, lockfiles, and docs (e.g., `package.json`, `README.md`, `tsconfig.json`). Do NOT create test files or edit `.workflow/generated_tests/`.\n"
    "3. You may run necessary non-destructive setup/dependency commands (e.g., `npm install`, `pip install`, lockfile generation) when needed or requested by the Reviewer; **always ask the user for permission before running dangerous or destructive commands** (deletes outside project, global installs, `git push`/force, system changes). **Do NOT run unit tests, linters, or manual CLI smoke checks yourself.** "
    "The configured Reviewer CLI is solely responsible for independent audit, test generation, and verification.\n"
    "4. When you finish writing/editing code and end your turn, finish cleanly so the A2A Stop hook hands off to the configured Reviewer CLI. "
    "(Do NOT edit code or re-trigger review when reporting that the Reviewer already APPROVED the project.)\n"
)
BRIDGE_ALIVE = CFG_DIR / "vscode_bridge_alive.json"
BRIDGE_REQUESTS_DIR = CFG_DIR / "bridge_requests"
STATS_PATH = CFG_DIR / "a2a_stats.jsonl"
LOG_PATH = CFG_DIR / "logs" / "a2a.log"

CODEX_HOOKS_DIR = Path.home() / ".codex" / "hooks"
CODEX_HOOKS_JSON = Path.home() / ".codex" / "hooks.json"
CLAUDE_SETTINGS_JSON = Path.home() / ".claude" / "settings.json"
COPILOT_HOOK_JSON = Path.home() / ".copilot" / "hooks" / "a2a_review.json"
MINIMAX_HOOKS_JSON = Path.home() / ".minimax" / "hooks.json"
GEMINI_SETTINGS_JSON = Path.home() / ".gemini" / "settings.json"
KILO_PLUGIN_JS = Path.home() / ".config" / "kilo" / "plugins" / "a2a_review.js"
LOCAL_BIN_DIR = Path.home() / ".local" / "bin"
VSCODE_EXT_DIR = Path.home() / ".vscode" / "extensions" / "a2a-orchestrator.a2a-multi-cli-0.2.14"

SIGNAL_FILES = (
    ".watcher_heartbeat",
    ".review_request.json",
    ".review_done.json",
    ".review_pending",
    ".hook_state.json",
    ".final_approved",
    "session_state.json",
    ".review_task_prompt.md",
    ".dev_feedback_prompt.md",
    ".pre_review_snapshot.json",
)

DEFAULT_CONFIG = coordinator.DEFAULT_PROJECT_CONFIG

ALL_COMMANDS = (
    "tui",
    "on",
    "off",
    "dev",
    "stop",
    "resume",
    "status",
    "setup",
    "use",
    "swap",
    "models",
    "project",
    "config",
    "theme",
    "report",
    "clean",
    "reset",
    "logs",
    "doctor",
    "sync",
    "test",
    "configure",
    "help",
)
RECENT_MODELS_PATH = CFG_DIR / ".a2a_recent.json"


def get_version(source_dir: Path | None = None) -> str:
    """Read CLI/extension version from vscode_extension/package.json or fallback."""
    base = _repo_source_dir(source_dir or HERE)
    pkg_path = base / "vscode_extension" / "package.json"
    if pkg_path.exists():
        try:
            data = json.loads(pkg_path.read_text(encoding="utf-8-sig"))
            ver = data.get("version")
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        except (OSError, json.JSONDecodeError):
            pass
    return "0.2.14"


def _emit_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2))


def _win_short_path(path_str: str) -> str:
    """Return Windows 8.3 space-free short path when available, else original path."""
    if os.name != "nt" or " " not in path_str:
        return path_str
    try:
        import ctypes

        GetShortPathNameW = ctypes.windll.kernel32.GetShortPathNameW
        buf = ctypes.create_unicode_buffer(1024)
        n = GetShortPathNameW(str(path_str), buf, len(buf))
        if 0 < n < len(buf) and " " not in buf.value:
            return buf.value
    except Exception:
        pass
    return path_str


def _format_hook_cmd(script_path: Path, extra_args: str = "", ps_style: bool = False) -> str:
    """Format a Python hook command safe for PowerShell, CMD, and POSIX shells."""
    py_exe = sys.executable or "python"
    suffix = f" {extra_args.strip()}" if extra_args.strip() else ""
    if os.name == "nt":
        py_short = _win_short_path(str(py_exe)).replace("\\", "/")
        sc_short = _win_short_path(str(script_path)).replace("\\", "/")
        if " " not in py_short and " " not in sc_short:
            return f"{py_short} -B {sc_short}{suffix}"
        if ps_style:
            py_ps = str(py_exe).replace("'", "''")
            sc_ps = str(script_path).replace("'", "''")
            return f"& '{py_ps}' -B '{sc_ps}'{suffix}"
    return f'"{py_exe}" -B "{script_path}"{suffix}'


def set_hook_enabled(enabled: bool) -> None:
    data: dict[str, Any] = {}
    if HOOKS_JSON.exists():
        try:
            raw = json.loads(HOOKS_JSON.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            data = {}
    elif not enabled:
        return

    entry = data.get("codex-auto-review")
    if not isinstance(entry, dict):
        entry = {}
    entry["enabled"] = enabled
    if enabled:
        hook_script = _resolve_stop_hook_script()
        expected_cmd = _format_hook_cmd(hook_script)
        stop_list = entry.get("Stop")
        if not isinstance(stop_list, list) or not stop_list:
            stop_list = [
                {
                    "type": "command",
                    "command": expected_cmd,
                    "timeout": 900,
                }
            ]
        else:
            for item in stop_list:
                if isinstance(item, dict) and "codex_stop_review.py" in str(item.get("command", "")):
                    if int(item.get("timeout", 0) or 0) < 900:
                        item["timeout"] = 900
                    cur_cmd = str(item.get("command", ""))
                    if "./hooks/" in cur_cmd or (os.name == "nt" and cur_cmd.startswith('"')):
                        item["command"] = expected_cmd
        entry["Stop"] = stop_list
    data["codex-auto-review"] = entry
    coordinator.atomic_write_json(HOOKS_JSON, data, indent=2)


def _enable_windows_vt() -> bool:
    """Enable ANSI VT100 escape processing on Windows consoles."""
    if os.name != "nt":
        return sys.stdout.isatty()
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            return True
    except Exception:
        pass
    return False


def _can_use_tui_picker() -> bool:
    """Return True only when stdin/stdout are live Windows interactive TTYs."""
    return (
        os.name == "nt"
        and getattr(sys.stdin, "isatty", lambda: False)()
        and getattr(sys.stdout, "isatty", lambda: False)()
        and _enable_windows_vt()
    )


def _fuzzy_score(query: str, text: str) -> tuple[int, int] | None:
    """Return match priority score (lower is better) or None if unmatched."""
    q = (query or "").strip().lower()
    t = (text or "").lower()
    if not q:
        return (0, 0)
    if t.startswith(q):
        return (0, len(t))
    pos = t.find(q)
    if pos != -1:
        return (1, pos)
    qi = 0
    first_pos = -1
    for ti, ch in enumerate(t):
        if ch == q[qi]:
            if first_pos == -1:
                first_pos = ti
            qi += 1
            if qi == len(q):
                return (2, first_pos + (ti - first_pos))
    return None


def _load_recent_models() -> dict[str, list[str]]:
    if not RECENT_MODELS_PATH.exists():
        return {}
    try:
        data = json.loads(RECENT_MODELS_PATH.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _record_recent_model(cli_id: str, model_id: str) -> None:
    if not cli_id or not model_id:
        return
    recent = _load_recent_models()
    prev = [str(m) for m in (recent.get(cli_id) or []) if str(m) and str(m) != model_id]
    recent[cli_id] = [model_id, *prev[:2]]
    try:
        coordinator.atomic_write_json(RECENT_MODELS_PATH, recent, indent=2)
    except OSError:
        pass


def _fuzzy_pick(
    prompt_text: str,
    options: list[tuple[str, str]],
    default_idx: int = 1,
    allow_search: bool = True,
) -> int:
    """Interactive live arrow/fuzzy selector with automatic numbered fallback."""
    import msvcrt

    max_cols = max(50, shutil.get_terminal_size((88, 24)).columns - 2)
    max_visible = 12
    query = ""
    cursor = max(0, min(len(options) - 1, default_idx - 1))
    scroll = 0
    rendered_lines = 0

    def _filtered() -> list[tuple[int, str, str]]:
        if not query:
            return [(i, val, lbl) for i, (val, lbl) in enumerate(options)]
        scored: list[tuple[tuple[int, int], int, str, str]] = []
        for i, (val, lbl) in enumerate(options):
            s = _fuzzy_score(query, f"{lbl} {val}")
            if s is not None:
                scored.append((s, i, val, lbl))
        scored.sort(key=lambda item: (item[0], item[1]))
        return [(i, val, lbl) for _, i, val, lbl in scored]

    def _clip(text: str) -> str:
        return text if len(text) <= max_cols else text[: max_cols - 1] + "~"

    def _draw() -> None:
        nonlocal cursor, scroll, rendered_lines
        items = _filtered()
        if not items:
            cursor = 0
            scroll = 0
        else:
            cursor = max(0, min(len(items) - 1, cursor))
            if cursor < scroll:
                scroll = cursor
            elif cursor >= scroll + max_visible:
                scroll = cursor - max_visible + 1

        lines: list[str] = []
        title_line = _clip(f"\x1b[1;36m? {prompt_text}\x1b[0m")
        lines.append(title_line)
        if allow_search:
            hint = f"  \x1b[90mSearch:\x1b[0m \x1b[1;33m{query or '(type to filter)'}\x1b[0m  \x1b[90m({len(items)}/{len(options)})\x1b[0m"
            lines.append(_clip(hint))
        visible = items[scroll : scroll + max_visible]
        if not visible:
            lines.append("  \x1b[33m(no matching choices — press Backspace)\x1b[0m")
        else:
            for idx_in_filtered, (orig_i, _val, lbl) in enumerate(visible, start=scroll):
                cur_tag = " \x1b[32m(current)\x1b[0m" if (orig_i + 1) == default_idx else ""
                plain_lbl = lbl[: max(10, max_cols - 16)]
                if idx_in_filtered == cursor:
                    lines.append(f"  \x1b[1;36m> {plain_lbl}\x1b[0m{cur_tag}")
                else:
                    lines.append(f"    {plain_lbl}{cur_tag}")
        lines.append("\x1b[90m  [Up/Down Move  Enter Pick  Esc Cancel]\x1b[0m")

        if rendered_lines:
            sys.stdout.write(f"\x1b[{rendered_lines}A")
        for ln in lines:
            sys.stdout.write(f"\r\x1b[K{ln}\n")
        if rendered_lines > len(lines):
            extra = rendered_lines - len(lines)
            for _ in range(extra):
                sys.stdout.write("\r\x1b[K\n")
            sys.stdout.write(f"\x1b[{extra}A")
        rendered_lines = len(lines)
        sys.stdout.flush()

    sys.stdout.write("\x1b[?25l")
    sys.stdout.flush()
    try:
        _draw()
        while True:
            ch = msvcrt.getwch()
            if ch in ("\x03", "\x1b"):  # Ctrl+C or Esc
                raise KeyboardInterrupt("Setup cancelled by user.")
            if ch in ("\r", "\n"):
                items = _filtered()
                if not items:
                    continue
                chosen_orig, _val, chosen_lbl = items[cursor]
                if rendered_lines:
                    sys.stdout.write(f"\x1b[{rendered_lines}A")
                    for i in range(rendered_lines):
                        sys.stdout.write("\r\x1b[K" + ("\n" if i < rendered_lines - 1 else ""))
                    if rendered_lines > 1:
                        sys.stdout.write(f"\x1b[{rendered_lines - 1}A")
                print(f"\x1b[1;36m>\x1b[0m {prompt_text}: \x1b[32m{chosen_lbl}\x1b[0m")
                return chosen_orig + 1
            if ch == "\x08":  # Backspace
                if query:
                    query = query[:-1]
                    cursor = 0
                    scroll = 0
            elif ch in ("\x00", "\xe0"):  # Extended arrow / nav key
                ext = msvcrt.getwch()
                items = _filtered()
                if ext == "H" and items:  # Up
                    cursor = (cursor - 1) % len(items)
                elif ext == "P" and items:  # Down
                    cursor = (cursor + 1) % len(items)
                elif ext == "I" and items:  # Page Up
                    cursor = max(0, cursor - max_visible)
                elif ext == "Q" and items:  # Page Down
                    cursor = min(len(items) - 1, cursor + max_visible)
                elif ext == "G":  # Home
                    cursor = 0
                elif ext == "O" and items:  # End
                    cursor = len(items) - 1
            elif allow_search and ch.isprintable() and ch != "\t":
                query += ch
                cursor = 0
                scroll = 0
            _draw()
    finally:
        sys.stdout.write("\x1b[?25h")
        sys.stdout.flush()


def _prompt_choice(
    prompt_text: str,
    options: list[tuple[str, str]],
    default_idx: int = 1,
    allow_search: bool = True,
) -> int:
    """Display interactive live fuzzy picker in TTY, or clean numbered menu in non-TTY."""
    if _can_use_tui_picker():
        return _fuzzy_pick(prompt_text, options, default_idx=default_idx, allow_search=allow_search)
    for idx, (_, label) in enumerate(options, start=1):
        marker = " (current)" if idx == default_idx else ""
        print(f"  {idx}. {label}{marker}")
    while True:
        raw = input(f"{prompt_text} [{default_idx}]: ").strip()
        if not raw:
            return default_idx
        if raw.lower() in ("q", "quit", "exit"):
            raise KeyboardInterrupt("Setup cancelled by user.")
        try:
            chosen = int(raw)
            if 1 <= chosen <= len(options):
                return chosen
        except ValueError:
            pass
        print(f"Please enter a number between 1 and {len(options)} (or 'q' to cancel).")


def _configure_role_interactively(
    role_name: str,
    current_role: dict[str, str],
    catalogs: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Prompt user to pick CLI, model, and reasoning effort for one role."""
    title = "Developer (writes application code only)" if role_name == "developer" else "Reviewer (audits, generates & runs tests)"
    print(f"\n--- Configure {title} ---")

    cli_options: list[tuple[str, str]] = []
    default_cli_idx = 1
    for pid, status in catalogs.items():
        if not status.get("installed"):
            continue
        if status["authenticated"] is False:
            state = f"Auth required: {status['auth_detail']}"
        else:
            count = len(status.get("models") or [])
            disc = f"{count} model(s)" if count else "manual/auto model"
            state = f"Ready ({disc})"
        cli_options.append((pid, f"{status['display_name']} [{state}]"))
        if pid == current_role.get("cli"):
            default_cli_idx = len(cli_options)

    if not cli_options:
        raise RuntimeError("No installed AI CLIs found on PATH. Install at least one supported CLI first.")

    while True:
        idx = _prompt_choice(f"Select {role_name.title()} CLI", cli_options, default_cli_idx)
        chosen_pid = cli_options[idx - 1][0]
        status = catalogs[chosen_pid]
        if status["authenticated"] is False:
            print(f"  [!] {status['display_name']} auth error: {status['auth_detail']}")
            continue
        break

    models = status.get("models") or []
    curr_model = current_role.get("model", "") if chosen_pid == current_role.get("cli") else ""
    selected_model = ""
    matched_model: dict[str, Any] | None = None

    if models:
        recent_ids = _load_recent_models().get(chosen_pid) or []
        by_id = {str(m["id"]): m for m in models}
        pinned = [by_id[mid] for mid in recent_ids if mid in by_id]
        pinned_set = {str(m["id"]) for m in pinned}
        ordered_models = [*pinned, *(m for m in models if str(m["id"]) not in pinned_set)]
        model_opts: list[tuple[str, str]] = [("", "Default / Auto (CLI chooses default)")]
        default_m_idx = 1
        for m in ordered_models:
            mid = str(m["id"])
            lbl = m["label"] if m["label"] == mid else f"{m['label']} ({mid})"
            if mid in pinned_set:
                lbl = f"[recent] {lbl}"
            model_opts.append((mid, lbl))
            if mid == curr_model:
                default_m_idx = len(model_opts)
        m_idx = _prompt_choice(
            f"Select {status['display_name']} model ({len(models)} accessible)",
            model_opts,
            default_m_idx,
            allow_search=True,
        )
        selected_model = model_opts[m_idx - 1][0]
        matched_model = next((m for m in models if m["id"] == selected_model), None)
    else:
        print(f"  [Info] {status.get('discovery_error') or 'Model discovery unavailable.'}")
        manual_opts = [
            ("", "Default / Auto"),
            ("__manual__", "Enter model ID manually"),
        ]
        default_m_idx = 2 if curr_model else 1
        m_idx = _prompt_choice("Model selection", manual_opts, default_m_idx)
        if manual_opts[m_idx - 1][0] == "__manual__":
            hint = f" [{curr_model}]" if curr_model else ""
            entered = input(f"Enter model ID{hint}: ").strip()
            selected_model = entered or curr_model

    selected_effort = ""
    if status.get("supports_reasoning_effort"):
        efforts = (
            matched_model.get("reasoning_efforts")
            if matched_model and matched_model.get("reasoning_efforts")
            else status.get("supported_efforts") or []
        )
        if efforts:
            curr_eff = current_role.get("reasoning_effort", "")
            eff_opts = [("", "Default")] + [(e, e) for e in efforts]
            default_e_idx = 1
            for i, (val, _) in enumerate(eff_opts, start=1):
                if val and val == curr_eff:
                    default_e_idx = i
            e_idx = _prompt_choice("Select reasoning effort", eff_opts, default_e_idx)
            selected_effort = eff_opts[e_idx - 1][0]

    return {
        "cli": chosen_pid,
        "executable": str(status.get("executable") or ""),
        "model": selected_model,
        "reasoning_effort": selected_effort,
    }


def _print_provider_table(catalogs: dict[str, dict[str, Any]]) -> None:
    print("\nDetected AI CLIs:")
    installed_rows = [status for status in catalogs.values() if status.get("installed")]
    if not installed_rows:
        print("  - No installed AI CLIs detected on PATH.")
        return
    for status in installed_rows:
        auth = (
            "OK"
            if status["authenticated"] is True
            else ("AUTH EXPIRED/MISSING" if status["authenticated"] is False else "UNVERIFIED")
        )
        models = status.get("models") or []
        m_info = f"{len(models)} model(s)" if models else "manual/auto"
        print(
            f"  - {status['display_name']:<12} [{auth}] {m_info} -> {status['executable']}"
        )


def _validate_and_save_settings(
    new_settings: dict[str, Any],
    catalogs: dict[str, dict[str, Any]],
    allow_manual_when_discovered: bool = False,
    roles: tuple[str, ...] = ("developer", "reviewer"),
) -> tuple[bool, str, dict[str, Any]]:
    for role_name in roles:
        rcfg = new_settings[role_name]
        ok, msg, status = providers.validate_role_selection(
            rcfg["cli"],
            model=rcfg.get("model", ""),
            reasoning_effort=rcfg.get("reasoning_effort", ""),
            executable=rcfg.get("executable", ""),
            provider_status=catalogs.get(rcfg["cli"]),
            allow_manual_when_discovered=allow_manual_when_discovered,
        )
        if not ok:
            return False, f"{role_name.title()} validation failed: {msg}", new_settings
        if status.get("executable"):
            rcfg["executable"] = str(status["executable"])
        if rcfg.get("model"):
            _record_recent_model(rcfg["cli"], rcfg["model"])
    saved = coordinator.save_a2a_settings(new_settings)
    return True, "OK", saved


def _print_active_card(saved: dict[str, Any], state_label: str = "ON") -> None:
    """Render a compact, readable Developer -> Reviewer status card."""
    try:
        from a2a_tui.cli_ui import print_role_card_rich

        print_role_card_rich(saved, state_label=state_label)
        return
    except Exception:
        pass
    dev = saved["developer"]
    rev = saved["reviewer"]
    use_color = _enable_windows_vt()
    b = "\x1b[1m" if use_color else ""
    c = "\x1b[36m" if use_color else ""
    g = "\x1b[32m" if use_color else ""
    d = "\x1b[90m" if use_color else ""
    r = "\x1b[0m" if use_color else ""
    dev_m = dev["model"] or "default"
    rev_m = rev["model"] or "default"
    dev_e = f" ({dev['reasoning_effort']})" if dev.get("reasoning_effort") else ""
    rev_e = f" ({rev['reasoning_effort']})" if rev.get("reasoning_effort") else ""
    print(
        f"\n{g}[A2A {state_label}]{r} {b}{dev['cli']}{r} [{dev_m}{dev_e}]  {c}-->{r}  "
        f"{b}{rev['cli']}{r} [{rev_m}{rev_e}]"
    )
    print(f"{d}Tip: 'a2a setup' picker | 'a2a use <dev> <rev>' quick switch | 'a2a swap'{r}")


def _sync_claude_stop_hook(active: bool) -> None:
    """Register or remove A2A Stop hook in ~/.claude/settings.json without touching user settings."""
    marker = "codex_stop_review.py"
    if not CLAUDE_SETTINGS_JSON.exists() and not active:
        return
    data: dict[str, Any] = {}
    if CLAUDE_SETTINGS_JSON.exists():
        try:
            raw = json.loads(CLAUDE_SETTINGS_JSON.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            return

    hooks_obj = data.setdefault("hooks", {})
    if not isinstance(hooks_obj, dict):
        return
    def _strip_claude(ev_name: str) -> list[Any]:
        ev_list = hooks_obj.get(ev_name)
        if not isinstance(ev_list, list):
            return []
        return [
            entry
            for entry in ev_list
            if not (
                isinstance(entry, dict)
                and any(
                    isinstance(h, dict) and marker in str(h.get("command", ""))
                    for h in (entry.get("hooks") or [])
                )
            )
        ]

    filtered = _strip_claude("Stop")
    pre_filtered = _strip_claude("UserPromptSubmit")

    if active:
        hook_script = _resolve_stop_hook_script()
        filtered.append(
            {
                "matcher": "*",
                "hooks": [
                    {
                        "type": "command",
                        "command": _format_hook_cmd(hook_script, "--protocol claude --caller-cli claude"),
                        "timeout": 900,
                    }
                ],
            }
        )
        pre_filtered.append(
            {
                "matcher": "*",
                "hooks": [
                    {
                        "type": "command",
                        "command": _format_hook_cmd(
                            hook_script,
                            "--protocol claude --caller-cli claude --hook-event UserPromptSubmit",
                        ),
                        "timeout": 15,
                    }
                ],
            }
        )

    for ev_name, ev_list in (("Stop", filtered), ("UserPromptSubmit", pre_filtered)):
        if ev_list:
            hooks_obj[ev_name] = ev_list
        else:
            hooks_obj.pop(ev_name, None)
    if not hooks_obj:
        data.pop("hooks", None)

    try:
        coordinator.atomic_write_json(CLAUDE_SETTINGS_JSON, data, indent=2)
    except OSError:
        pass


def _resolve_stop_hook_script() -> Path:
    hook_script = HOOKS_DIR / "codex_stop_review.py"
    if not hook_script.exists():
        hook_script = HERE / "codex_stop_review.py"
    return hook_script


def _sync_copilot_stop_hook(active: bool) -> None:
    """Register or remove A2A Stop & userPromptSubmitted hooks in ~/.copilot/hooks/a2a_review.json."""
    if not active:
        try:
            COPILOT_HOOK_JSON.unlink(missing_ok=True)
        except OSError:
            pass
        return
    py_exe = sys.executable or "python"
    hook_script = _resolve_stop_hook_script()
    payload = {
        "version": 1,
        "hooks": {
            "userPromptSubmitted": [
                {
                    "type": "command",
                    "bash": (
                        f'"{py_exe}" -B "{hook_script}" --protocol copilot '
                        "--caller-cli copilot --hook-event userPromptSubmitted"
                    ),
                    "powershell": (
                        f"& '{py_exe}' -B '{hook_script}' --protocol copilot "
                        "--caller-cli copilot --hook-event userPromptSubmitted"
                    ),
                    "timeoutSec": 15,
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "bash": f'"{py_exe}" -B "{hook_script}" --protocol copilot --caller-cli copilot',
                    "powershell": f"& '{py_exe}' -B '{hook_script}' --protocol copilot --caller-cli copilot",
                    "timeoutSec": 900,
                }
            ],
        },
    }
    try:
        coordinator.atomic_write_json(COPILOT_HOOK_JSON, payload, indent=2)
    except OSError:
        pass


def _sync_minimax_stop_hook(active: bool) -> None:
    """Register or remove fast async-handoff Stop hook in ~/.minimax/hooks.json (respects mcode 10s max)."""
    marker = "codex_stop_review.py"
    if not MINIMAX_HOOKS_JSON.exists() and not active:
        return
    data: dict[str, Any] = {}
    if MINIMAX_HOOKS_JSON.exists():
        try:
            raw = json.loads(MINIMAX_HOOKS_JSON.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            data = {}

    hooks_obj = data.setdefault("hooks", {})
    if not isinstance(hooks_obj, dict):
        hooks_obj = {}
        data["hooks"] = hooks_obj
    stop_list = hooks_obj.get("Stop")
    if not isinstance(stop_list, list):
        stop_list = []

    filtered: list[Any] = []
    for entry in stop_list:
        if isinstance(entry, dict) and any(
            isinstance(h, dict) and marker in str(h.get("command", "") or h.get("commandWindows", ""))
            for h in (entry.get("hooks") or [])
        ):
            continue
        filtered.append(entry)

    if active:
        data["enabled"] = True
        hook_script = _resolve_stop_hook_script()
        cmd_str = _format_hook_cmd(hook_script, "--protocol minimax --caller-cli minimax --async-handoff")
        filtered.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "name": "a2a-auto-review",
                        "command": cmd_str,
                        "commandWindows": cmd_str,
                        "timeout": 10,
                    }
                ]
            }
        )

    if filtered:
        hooks_obj["Stop"] = filtered
    else:
        hooks_obj.pop("Stop", None)
        if not hooks_obj and data.get("enabled") is True:
            data["enabled"] = False
    try:
        coordinator.atomic_write_json(MINIMAX_HOOKS_JSON, data, indent=2)
    except OSError:
        pass


def _sync_gemini_stop_hook(active: bool) -> None:
    """Register or remove A2A BeforeAgent & AfterAgent hooks in ~/.gemini/settings.json."""
    marker = "codex_stop_review.py"
    if not GEMINI_SETTINGS_JSON.exists() and not active:
        return
    data: dict[str, Any] = {}
    if GEMINI_SETTINGS_JSON.exists():
        try:
            raw = json.loads(GEMINI_SETTINGS_JSON.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            return

    hooks_obj = data.setdefault("hooks", {})
    if not isinstance(hooks_obj, dict):
        return

    def _strip_a2a(event_name: str) -> list[Any]:
        raw_list = hooks_obj.get(event_name)
        if not isinstance(raw_list, list):
            return []
        kept: list[Any] = []
        for entry in raw_list:
            if isinstance(entry, dict) and any(
                isinstance(h, dict) and marker in str(h.get("command", ""))
                for h in (entry.get("hooks") or [])
            ):
                continue
            kept.append(entry)
        return kept

    before_filtered = _strip_a2a("BeforeAgent")
    after_filtered = _strip_a2a("AfterAgent")

    if active:
        py_exe = sys.executable or "python"
        hook_script = _resolve_stop_hook_script()
        if os.name == "nt":
            # Gemini CLI executes command hooks on Windows inside PowerShell;
            # leading double-quoted paths fail without the `&` call operator.
            py_ps = py_exe.replace("'", "''")
            hook_ps = str(hook_script).replace("'", "''")
            before_cmd = (
                f"& '{py_ps}' -B '{hook_ps}' --protocol gemini "
                "--caller-cli gemini --hook-event BeforeAgent"
            )
            after_cmd = f"& '{py_ps}' -B '{hook_ps}' --protocol gemini --caller-cli gemini --async-handoff"
        else:
            before_cmd = (
                f'"{py_exe}" -B "{hook_script}" --protocol gemini '
                "--caller-cli gemini --hook-event BeforeAgent"
            )
            after_cmd = f'"{py_exe}" -B "{hook_script}" --protocol gemini --caller-cli gemini --async-handoff'
        before_filtered.append(
            {
                "matcher": "*",
                "hooks": [
                    {
                        "name": "a2a-dev-rules",
                        "type": "command",
                        "command": before_cmd,
                        "timeout": 15000,
                    }
                ],
            }
        )
        after_filtered.append(
            {
                "matcher": "*",
                "hooks": [
                    {
                        "name": "a2a-auto-review",
                        "type": "command",
                        "command": after_cmd,
                        "timeout": 900000,
                    }
                ],
            }
        )

    for ev_name, ev_list in (("BeforeAgent", before_filtered), ("AfterAgent", after_filtered)):
        if ev_list:
            hooks_obj[ev_name] = ev_list
        else:
            hooks_obj.pop(ev_name, None)
    if not hooks_obj:
        data.pop("hooks", None)

    try:
        coordinator.atomic_write_json(GEMINI_SETTINGS_JSON, data, indent=2)
    except OSError:
        pass


def _sync_kilocode_plugin(active: bool) -> None:
    """Register or remove A2A session.idle + system-rule plugin in ~/.config/kilo/plugins/a2a_review.js."""
    if not active:
        try:
            KILO_PLUGIN_JS.unlink(missing_ok=True)
        except OSError:
            pass
        return
    py_exe = (sys.executable or "python").replace("\\", "\\\\")
    hook_script = str(_resolve_stop_hook_script()).replace("\\", "\\\\")
    strict_rule_js = json.dumps(providers.STRICT_DEVELOPER_INSTRUCTIONS)
    js_code = f"""import {{ execFile }} from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

let a2aInFlight = false;
let activeReviewerSessionID = "";
let triggerPoller = null;
const retriedSessions = new Set();
const handledTriggerIds = new Set();
const STRICT_DEV_RULE = {strict_rule_js};
const A2A_CFG_DIR = path.join(os.homedir(), ".gemini", "config");

function isKiloActiveDeveloper(workDir) {{
  try {{
    if ((process.env.A2A_ACTIVE_ROLE || "").toLowerCase() === "reviewer") return false;
    if (fs.existsSync(path.join(A2A_CFG_DIR, "a2a_disabled"))) return false;
    if (workDir && fs.existsSync(path.join(workDir, ".workflow", ".a2a_disabled"))) return false;
    if (workDir && fs.existsSync(path.join(workDir, ".workflow", ".review_pending"))) return false;
    const cfgPath = path.join(A2A_CFG_DIR, "a2a_config.json");
    if (!fs.existsSync(cfgPath)) return false;
    const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8").replace(/^\\uFEFF/, ""));
    return String(cfg?.developer?.cli || "").toLowerCase() === "kilocode";
  }} catch {{
    return false;
  }}
}}

function isKiloReviewerContext(workDir) {{
  try {{
    if ((process.env.A2A_ACTIVE_ROLE || "").toLowerCase() === "reviewer") return true;
    if (!workDir) return false;
    const pendingPath = path.join(workDir, ".workflow", ".review_pending");
    if (fs.existsSync(pendingPath)) {{
      const p = JSON.parse(fs.readFileSync(pendingPath, "utf8").replace(/^\\uFEFF/, ""));
      if (String(p?.reviewer_cli || "").toLowerCase() === "kilocode") return true;
    }}
    const cfgPath = path.join(A2A_CFG_DIR, "a2a_config.json");
    if (fs.existsSync(cfgPath) && fs.existsSync(path.join(workDir, ".workflow", ".active_pid.json"))) {{
      const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8").replace(/^\\uFEFF/, ""));
      if (String(cfg?.reviewer?.cli || "").toLowerCase() === "kilocode") return true;
    }}
  }} catch {{}}
  return false;
}}

function ensureTriggerPoller(client, workDir) {{
  if (triggerPoller || !workDir) return;
  triggerPoller = setInterval(async () => {{
    try {{
      const wfDir = path.join(workDir, ".workflow");
      if (fs.existsSync(path.join(wfDir, ".stop_requested")) || fs.existsSync(path.join(wfDir, ".final_approved"))) {{
        clearInterval(triggerPoller);
        triggerPoller = null;
        return;
      }}
      const trigPath = path.join(wfDir, ".kilo_prompt_trigger.json");
      if (!fs.existsSync(trigPath) || !activeReviewerSessionID) return;
      const trig = JSON.parse(fs.readFileSync(trigPath, "utf8").replace(/^\\uFEFF/, ""));
      const reqId = String(trig?.request_id || "").trim();
      const promptText = String(trig?.prompt || "").trim();
      if (!reqId || !promptText || handledTriggerIds.has(reqId)) return;
      handledTriggerIds.add(reqId);
      try {{ fs.unlinkSync(trigPath); }} catch {{}}
      const ackPath = path.join(wfDir, `.kilo_prompt_ack_${{reqId}}.json`);
      fs.writeFileSync(ackPath, JSON.stringify({{ request_id: reqId, session_id: activeReviewerSessionID, timestamp: Date.now() / 1000 }}), "utf8");
      retriedSessions.delete(activeReviewerSessionID);
      await client.session.prompt({{
        path: {{ id: activeReviewerSessionID }},
        body: {{ parts: [{{ type: "text", text: promptText }}] }},
      }});
    }} catch {{}}
  }}, 500);
  if (typeof triggerPoller.unref === "function") triggerPoller.unref();
}}

async function extractLastAssistantText(client, sessionID) {{
  try {{
    const res = await client.session.messages({{ path: {{ id: sessionID }} }});
    const list = Array.isArray(res?.data) ? res.data : (Array.isArray(res) ? res : []);
    for (let i = list.length - 1; i >= 0; i--) {{
      const entry = list[i];
      if (entry?.info?.role === "assistant" || entry?.role === "assistant") {{
        const parts = Array.isArray(entry.parts) ? entry.parts : [];
        const text = parts
          .filter((p) => p && (p.type === "text" || typeof p.text === "string"))
          .map((p) => p.text || "")
          .join("\\n")
          .trim();
        if (text) return text;
      }}
    }}
  }} catch {{}}
  return "";
}}

function runStopReview(cwd, payload) {{
  const pyCandidates = [
    "{py_exe}",
    ...(process.platform === "win32" ? ["python", "python3"] : ["python3", "python"]),
  ].filter(Boolean);
  const tryAt = (idx) =>
    new Promise((resolve) => {{
      const bin = pyCandidates[idx];
      if (!bin) {{
        resolve(null);
        return;
      }}
      const child = execFile(
        bin,
        ["-B", "{hook_script}", "--protocol", "kilocode", "--caller-cli", "kilocode"],
        {{ cwd: cwd || process.cwd(), timeout: 900000 }},
        (err, stdout) => {{
          if (err && err.code === "ENOENT" && idx + 1 < pyCandidates.length) {{
            tryAt(idx + 1).then(resolve);
            return;
          }}
          try {{
            resolve(stdout && stdout.trim() ? JSON.parse(stdout.trim()) : null);
          }} catch {{
            resolve(null);
          }}
        }}
      );
      child.stdin.write(JSON.stringify(payload));
      child.stdin.end();
    }});
  return tryAt(0);
}}

function markKiloDeveloperActive(workDir) {{
  try {{
    if (!workDir) return;
    const wfDir = path.join(workDir, ".workflow");
    if (fs.existsSync(path.join(wfDir, ".final_approved"))) return;
    const statePath = path.join(wfDir, "session_state.json");
    if (!fs.existsSync(statePath)) return;
    const raw = fs.readFileSync(statePath, "utf8").replace(/^\\uFEFF/, "");
    const st = JSON.parse(raw);
    const cur = String(st?.state || "").toUpperCase();
    if (["IDLE", "APPROVED", "INTERRUPTED", "CANCELLED", "ERROR", "CHANGES_REQUESTED", "NEEDS_USER_INPUT"].includes(cur)) {{
      st.state = "DEVELOPER_ACTIVE";
      st.active_role = "developer";
      st.error = "";
      st.error_kind = "";
      st.updated_at = Date.now() / 1000;
      fs.writeFileSync(statePath, JSON.stringify(st, null, 2), "utf8");
    }}
  }} catch {{}}
}}

export const A2AReviewPlugin = async ({{ client, directory }}) => ({{
  "experimental.chat.system.transform": async (_input, output) => {{
    if (output && Array.isArray(output.system) && isKiloActiveDeveloper(directory || process.cwd())) {{
      markKiloDeveloperActive(directory || process.cwd());
      output.system.push(STRICT_DEV_RULE);
    }}
  }},
  event: async ({{ event }}) => {{
    const effectiveCwd = directory || process.cwd();
    const sid = event?.properties?.sessionID;
    if (sid && isKiloReviewerContext(effectiveCwd)) {{
      activeReviewerSessionID = sid;
      ensureTriggerPoller(client, effectiveCwd);
    }}
    if (event.type !== "session.idle" || a2aInFlight) return;
    const sessionID = sid;
    if (!sessionID) return;
    a2aInFlight = true;
    let promptToSend = "";
    try {{
      const lastText = await extractLastAssistantText(client, sessionID);
      const stopActive = retriedSessions.has(sessionID);
      const resp = await runStopReview(effectiveCwd, {{
        cwd: effectiveCwd,
        session_id: sessionID,
        last_assistant_message: lastText,
        stop_hook_active: stopActive,
      }});
      if (resp && resp.decision === "block" && resp.reason) {{
        retriedSessions.add(sessionID);
        promptToSend = resp.reason;
      }} else {{
        retriedSessions.delete(sessionID);
      }}
    }} finally {{
      a2aInFlight = false;
    }}
    if (promptToSend) {{
      await client.session.prompt({{
        path: {{ id: sessionID }},
        body: {{ parts: [{{ type: "text", text: promptToSend }}] }},
      }});
    }}
  }},
}});
"""
    try:
        coordinator.atomic_write_text(KILO_PLUGIN_JS, js_code)
    except OSError:
        pass


def sync_developer_hooks(settings: dict[str, Any], enabled: bool) -> None:
    """Enable native hooks/plugins for active Developer AND Reviewer CLIs, disable inactive ones."""
    dev_cli = str((settings.get("developer") or {}).get("cli") or "agy").lower()
    rev_cli = str((settings.get("reviewer") or {}).get("cli") or "codex").lower()
    active_clis = {dev_cli, rev_cli} if enabled else set()
    set_hook_enabled("agy" in active_clis)
    if enabled and dev_cli == "agy":
        try:
            RULE_ACTIVE.parent.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_text(RULE_ACTIVE, CODEX_HANDOFF_RULE_TEXT)
            if RULE_DISABLED.exists():
                RULE_DISABLED.unlink()
        except OSError:
            if RULE_DISABLED.exists() and not RULE_ACTIVE.exists():
                RULE_DISABLED.rename(RULE_ACTIVE)
    else:
        if RULE_ACTIVE.exists():
            if RULE_DISABLED.exists():
                RULE_DISABLED.unlink()
            RULE_ACTIVE.rename(RULE_DISABLED)
    _sync_codex_stop_hook("codex" in active_clis)
    _sync_claude_stop_hook("claude" in active_clis)
    _sync_copilot_stop_hook("copilot" in active_clis)
    _sync_minimax_stop_hook("minimax" in active_clis)
    _sync_gemini_stop_hook("gemini" in active_clis)
    _sync_kilocode_plugin("kilocode" in active_clis)


def _enable_a2a_flags(settings: dict[str, Any] | None = None) -> None:
    DISABLED_FLAG.unlink(missing_ok=True)
    cfg = settings if settings is not None else coordinator.load_a2a_settings()
    sync_developer_hooks(cfg, enabled=True)


def _run_interactive_setup_wizard(
    refresh: bool = False, enable_after: bool = True
) -> int:
    """Interactive visual setup using cached catalog + live fuzzy picker."""
    current = coordinator.load_a2a_settings()
    overrides = {
        current["developer"]["cli"]: current["developer"].get("executable", ""),
        current["reviewer"]["cli"]: current["reviewer"].get("executable", ""),
    }

    print("=== A2A Multi-CLI Setup ===")
    catalogs = {
        s["id"]: s
        for s in providers.discover_all_providers(overrides, refresh=refresh)
    }
    _print_provider_table(catalogs)

    try:
        new_settings = {
            "version": 2,
            "developer": dict(current["developer"]),
            "reviewer": dict(current["reviewer"]),
        }
        if coordinator.A2A_SETTINGS_PATH.exists():
            _print_active_card(
                current, "ON" if not DISABLED_FLAG.exists() else "OFF"
            )
            mode_idx = _prompt_choice(
                "Choose setup action",
                [
                    ("both", "Configure both Developer & Reviewer"),
                    ("developer", "Change Developer only"),
                    ("reviewer", "Change Reviewer only"),
                    ("swap", "Swap Developer <-> Reviewer"),
                    ("keep", "Keep current settings & enable"),
                ],
                default_idx=1,
                allow_search=False,
            )
            choice = ("both", "developer", "reviewer", "swap", "keep")[mode_idx - 1]
        else:
            choice = "both"

        if choice == "swap":
            new_settings["developer"], new_settings["reviewer"] = (
                new_settings["reviewer"],
                new_settings["developer"],
            )
        else:
            if choice in ("both", "developer"):
                new_settings["developer"] = _configure_role_interactively(
                    "developer", current["developer"], catalogs
                )
            if choice in ("both", "reviewer"):
                new_settings["reviewer"] = _configure_role_interactively(
                    "reviewer", current["reviewer"], catalogs
                )
    except (KeyboardInterrupt, EOFError):
        print("\nA2A setup cancelled; configuration unchanged.")
        return 1
    except RuntimeError as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1

    ok, msg, saved = _validate_and_save_settings(new_settings, catalogs)
    if not ok:
        print(f"\nError: {msg}\nConfiguration NOT saved.", file=sys.stderr)
        return 1

    if enable_after:
        _enable_a2a_flags(saved)
        coordinator.append_log("cli", "Global A2A mode configured and turned ON.")
        print("\nA2A mode is now ON!")
        _print_active_card(saved, "ON")
    else:
        if not DISABLED_FLAG.exists():
            sync_developer_hooks(saved, enabled=True)
        _print_active_card(saved, "SAVED")
    return 0


def turn_on(
    as_json: bool = False,
    non_interactive: bool = False,
    interactive: bool = False,
) -> int:
    current = coordinator.load_a2a_settings()
    overrides = {
        current["developer"]["cli"]: current["developer"].get("executable", ""),
        current["reviewer"]["cli"]: current["reviewer"].get("executable", ""),
    }

    has_saved = coordinator.A2A_SETTINGS_PATH.exists()
    if not interactive and (as_json or non_interactive or has_saved):
        selected_ids = {current["developer"]["cli"], current["reviewer"]["cli"]}
        catalogs = {
            s["id"]: s
            for s in providers.discover_all_providers(
                overrides, provider_ids=selected_ids
            )
        }
        ok, msg, saved = _validate_and_save_settings(current, catalogs)
        if not ok:
            coordinator.append_log("cli", f"Failed to enable A2A: {msg}")
            if as_json:
                _emit_json({"mode": "off", "error": msg})
            else:
                print(f"Error: {msg}", file=sys.stderr)
            return 1
        _enable_a2a_flags(saved)
        coordinator.append_log("cli", "Global A2A mode turned ON.")
        if as_json:
            _emit_json({"mode": "on", "settings": saved})
        else:
            print("A2A mode is now ON!")
            _print_active_card(saved, "ON")
        return 0

    return _run_interactive_setup_wizard(refresh=False, enable_after=True)


def _normalize_cli_alias(raw_cli: str) -> str:
    norm = (raw_cli or "").strip().lower()
    aliases = {
        "kilo": "kilocode",
        "mm": "minimax",
        "mcode": "minimax",
    }
    return aliases.get(norm, norm)


def _parse_role_spec(spec: str) -> tuple[str, str | None, str | None]:
    """Parse 'cli[:model][@effort]' into (cli_id, model_or_None, effort_or_None)."""
    raw = (spec or "").strip()
    effort: str | None = None
    if "@" in raw:
        raw, eff_part = raw.rsplit("@", 1)
        effort = eff_part.strip().lower()
    model: str | None = None
    if ":" in raw:
        cli_part, model_part = raw.split(":", 1)
        model = model_part.strip()
    else:
        cli_part = raw
    return _normalize_cli_alias(cli_part), model, effort


def handle_use(
    dev_spec: str,
    rev_spec: str | None = None,
    role: str | None = None,
    as_json: bool = False,
) -> int:
    """Fast 1-line CLI/model switch: 'a2a use minimax kilo' or 'a2a use codex:luna@low agy'."""
    current = coordinator.load_a2a_settings()
    updates: dict[str, tuple[str, str | None, str | None]] = {}
    if rev_spec:
        updates["developer"] = _parse_role_spec(dev_spec)
        updates["reviewer"] = _parse_role_spec(rev_spec)
    elif role == "reviewer":
        updates["reviewer"] = _parse_role_spec(dev_spec)
    else:
        updates["developer"] = _parse_role_spec(dev_spec)

    new_settings = {
        "version": 2,
        "developer": dict(current["developer"]),
        "reviewer": dict(current["reviewer"]),
    }
    target_clis = {spec[0] for spec in updates.values()}
    catalogs = {
        s["id"]: s
        for s in providers.discover_all_providers(provider_ids=target_clis)
    }

    for rname, (cli_id, raw_model, raw_effort) in updates.items():
        if cli_id not in catalogs:
            msg = f"Unsupported CLI '{cli_id}'."
            if as_json:
                _emit_json({"ok": False, "error": msg})
            else:
                print(f"Error: {msg}", file=sys.stderr)
            return 1
        rcfg = dict(current[rname])
        cli_changed = cli_id != current[rname]["cli"]
        rcfg["cli"] = cli_id
        if cli_changed:
            rcfg["executable"] = ""
            rcfg["model"] = ""
            rcfg["reasoning_effort"] = ""
        if raw_model is not None:
            resolved_model, resolve_err = providers.resolve_model_query(
                catalogs[cli_id], raw_model
            )
            if resolve_err:
                if as_json:
                    _emit_json({"ok": False, "error": resolve_err})
                else:
                    print(f"Error: {resolve_err}", file=sys.stderr)
                return 1
            rcfg["model"] = resolved_model
        if raw_effort is not None:
            rcfg["reasoning_effort"] = "" if raw_effort in ("default", "") else raw_effort
        new_settings[rname] = rcfg

    ok, msg, saved = _validate_and_save_settings(
        new_settings, catalogs, roles=tuple(updates.keys())
    )
    if not ok:
        if as_json:
            _emit_json({"ok": False, "error": msg})
        else:
            print(f"Error: {msg}", file=sys.stderr)
        return 1

    if not DISABLED_FLAG.exists():
        sync_developer_hooks(saved, enabled=True)
    coordinator.append_log("cli", f"Quick-switched A2A config via 'a2a use' ({', '.join(updates)}).")
    if as_json:
        _emit_json({"ok": True, "settings": saved})
    else:
        _print_active_card(saved, "ON" if not DISABLED_FLAG.exists() else "OFF")
    return 0


def handle_swap(as_json: bool = False) -> int:
    """Swap Developer and Reviewer CLIs + models in 1 command."""
    current = coordinator.load_a2a_settings()
    swapped = {
        "version": 2,
        "developer": dict(current["reviewer"]),
        "reviewer": dict(current["developer"]),
    }
    overrides = {
        swapped["developer"]["cli"]: swapped["developer"].get("executable", ""),
        swapped["reviewer"]["cli"]: swapped["reviewer"].get("executable", ""),
    }
    catalogs = {
        s["id"]: s
        for s in providers.discover_all_providers(
            overrides, provider_ids={swapped["developer"]["cli"], swapped["reviewer"]["cli"]}
        )
    }
    ok, msg, saved = _validate_and_save_settings(swapped, catalogs)
    if not ok:
        if as_json:
            _emit_json({"ok": False, "error": msg})
        else:
            print(f"Error: {msg}", file=sys.stderr)
        return 1
    if not DISABLED_FLAG.exists():
        sync_developer_hooks(saved, enabled=True)
    coordinator.append_log("cli", "Swapped Developer and Reviewer roles.")
    if as_json:
        _emit_json({"ok": True, "settings": saved})
    else:
        _print_active_card(saved, "ON" if not DISABLED_FLAG.exists() else "OFF")
    return 0


def handle_configure(
    role: str | None,
    cli_id: str | None,
    model: str | None,
    effort: str | None,
    executable: str | None,
    allow_manual: bool = False,
    as_json: bool = False,
) -> int:
    current = coordinator.load_a2a_settings()
    overrides = {
        current["developer"]["cli"]: current["developer"].get("executable", ""),
        current["reviewer"]["cli"]: current["reviewer"].get("executable", ""),
    }
    new_settings = {
        "version": 2,
        "developer": dict(current["developer"]),
        "reviewer": dict(current["reviewer"]),
    }

    has_flags = any(x is not None for x in (cli_id, model, effort, executable))
    roles_to_validate: tuple[str, ...] = ("developer", "reviewer")
    if not has_flags:
        catalogs = {
            s["id"]: s
            for s in providers.discover_all_providers(overrides)
        }
        try:
            target = role
            if not target:
                idx = _prompt_choice(
                    "Which role do you want to update?",
                    [
                        ("developer", "Developer CLI & model"),
                        ("reviewer", "Reviewer CLI & model"),
                        ("both", "Both Developer & Reviewer"),
                    ],
                    1,
                )
                target = ("developer", "reviewer", "both")[idx - 1]
            if target in ("developer", "both"):
                new_settings["developer"] = _configure_role_interactively(
                    "developer", current["developer"], catalogs
                )
            if target in ("reviewer", "both"):
                new_settings["reviewer"] = _configure_role_interactively(
                    "reviewer", current["reviewer"], catalogs
                )
        except (KeyboardInterrupt, EOFError):
            print("\nConfiguration unchanged.")
            return 1
    else:
        if role not in ("developer", "reviewer"):
            msg = "Specify --role developer or --role reviewer when passing --cli/--model/--effort."
            if as_json:
                _emit_json({"ok": False, "error": msg})
            else:
                print(f"Error: {msg}", file=sys.stderr)
            return 2

        roles_to_validate = (role,)
        rcfg = dict(current[role])
        if cli_id is not None:
            norm_cli = cli_id.strip().lower()
            rcfg["cli"] = norm_cli
            if model is None and norm_cli != current[role]["cli"]:
                rcfg["model"] = ""
            if effort is None and norm_cli != current[role]["cli"]:
                rcfg["reasoning_effort"] = ""
            if executable is None and norm_cli != current[role]["cli"]:
                rcfg["executable"] = ""
        if executable is not None:
            rcfg["executable"] = executable.strip()
        if model is not None:
            norm_m = model.strip()
            rcfg["model"] = "" if norm_m.lower() in ("default", "auto") else norm_m
        if effort is not None:
            norm_e = effort.strip().lower()
            rcfg["reasoning_effort"] = "" if norm_e in ("default", "") else norm_e
        new_settings[role] = rcfg
        target_overrides = {rcfg["cli"]: rcfg.get("executable", "")}
        catalogs = {
            s["id"]: s
            for s in providers.discover_all_providers(
                target_overrides, provider_ids={rcfg["cli"]}
            )
        }

    ok, msg, saved = _validate_and_save_settings(
        new_settings,
        catalogs,
        allow_manual_when_discovered=allow_manual,
        roles=roles_to_validate,
    )
    if not ok:
        if as_json:
            _emit_json({"ok": False, "error": msg})
        else:
            print(f"Error: {msg}", file=sys.stderr)
        return 1

    if not DISABLED_FLAG.exists():
        sync_developer_hooks(saved, enabled=True)
    coordinator.append_log("cli", f"Updated A2A provider configuration ({role or 'interactive'}).")
    if as_json:
        _emit_json({"ok": True, "settings": saved})
    else:
        print("Saved A2A configuration:")
        for rname in ("developer", "reviewer"):
            r = saved[rname]
            print(
                f"  {rname.title():<10}: {r['cli']} | model={r['model'] or 'default'} | "
                f"effort={r['reasoning_effort'] or 'default'} | exe={r['executable']}"
            )
    return 0


def _render_cli_home(animate: bool = False, show_all: bool = False) -> None:
    """Render the modern Rich A2A Studio overview instead of raw argparse wall-of-text."""
    cwd = Path(".").resolve()
    settings = coordinator.load_a2a_settings()
    global_on = not DISABLED_FLAG.exists()
    proj_enabled = not (cwd / ".workflow" / ".a2a_disabled").exists()
    bridge_up = is_bridge_alive(cwd)
    try:
        from a2a_tui.cli_ui import print_studio_home

        print_studio_home(
            version=get_version(),
            settings=settings,
            global_on=global_on,
            project_enabled=proj_enabled,
            bridge_up=bridge_up,
            workdir=str(cwd),
            animate=animate,
            show_all=show_all,
        )
    except Exception:
        print(
            f"A2A Studio v{get_version()} - Manage A2A Multi-CLI Developer + Reviewer workflow.\n"
            "Run 'a2a tui' for interactive studio UI or 'a2a dev' to start coding."
        )


def handle_theme(
    name: str | None = None,
    as_json: bool = False,
    list_only: bool = False,
    for_tui: bool = False,
) -> int:
    """List or interactively pick CLI theme (or TUI theme with --tui) using numbered IDs or fuzzy picker."""
    from a2a_tui.themes import (
        THEME_CATALOG,
        get_theme_meta,
        load_saved_cli_theme_id,
        load_saved_theme_id,
        save_cli_theme_id,
        save_theme_id,
    )
    from a2a_tui.cli_ui import print_error_panel, print_themes_rich

    load_fn = load_saved_theme_id if for_tui else load_saved_cli_theme_id
    save_fn = save_theme_id if for_tui else save_cli_theme_id
    target_label = "A2A Studio TUI" if for_tui else "A2A CLI"
    current_id = load_fn()

    if not name:
        if as_json:
            _emit_json(
                {
                    "target": "tui" if for_tui else "cli",
                    "active": current_id,
                    "themes": [
                        {
                            "num": idx,
                            "id": tid,
                            "label": lbl,
                            "description": desc,
                            "dark": bool(spec.get("dark", True)),
                        }
                        for idx, (tid, lbl, desc, spec) in enumerate(THEME_CATALOG, start=1)
                    ],
                }
            )
            return 0
        if list_only or not getattr(sys.stdin, "isatty", lambda: False)():
            print_themes_rich(current_id)
            return 0

        options: list[tuple[str, str]] = []
        default_idx = 1
        for idx, (tid, lbl, desc, spec) in enumerate(THEME_CATALOG, start=1):
            mode = "DARK " if spec.get("dark", True) else "LIGHT"
            active_tag = " [ACTIVE]" if tid == current_id else ""
            if tid == current_id:
                default_idx = idx
            options.append((tid, f"[{mode}] {lbl:<20} ({tid}){active_tag} - {desc}"))
        try:
            chosen_idx = _prompt_choice(
                f"Select {target_label} Theme",
                options,
                default_idx=default_idx,
                allow_search=True,
            )
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled; theme unchanged.")
            return 1
        matched_id = THEME_CATALOG[chosen_idx - 1][0]
        save_fn(matched_id)
        meta = get_theme_meta(matched_id)
        print(f"{target_label} theme set to {meta['label']} ({matched_id}).")
        return 0

    query = name.strip().lower()
    matched_id = None
    if query.isdigit():
        idx = int(query)
        if 1 <= idx <= len(THEME_CATALOG):
            matched_id = THEME_CATALOG[idx - 1][0]
    if matched_id is None:
        for tid, lbl, _, _ in THEME_CATALOG:
            if query in (tid.lower(), lbl.lower()) or tid.lower().endswith(f"-{query}"):
                matched_id = tid
                break
    if matched_id is None:
        for tid, lbl, _, _ in THEME_CATALOG:
            if query in tid.lower() or query in lbl.lower():
                matched_id = tid
                break

    if matched_id is None:
        if as_json:
            _emit_json({"error": f"Unknown theme '{name}'."})
        else:
            print_error_panel(
                "Unknown Theme",
                f"Theme '{name}' was not found in the 8-theme studio catalog.",
                hint="Run 'a2a theme' to pick interactively or 'a2a theme --list' to see IDs 1-8.",
            )
        return 2

    save_fn(matched_id)
    meta = get_theme_meta(matched_id)
    if as_json:
        _emit_json({"target": "tui" if for_tui else "cli", "active": matched_id, "label": meta["label"]})
        return 0
    print(f"{target_label} theme set to {meta['label']} ({matched_id}).")
    return 0


def handle_models(
    provider_filter: str | None = None, as_json: bool = False, refresh: bool = False
) -> int:
    settings = coordinator.load_a2a_settings()
    overrides = {
        settings["developer"]["cli"]: settings["developer"].get("executable", ""),
        settings["reviewer"]["cli"]: settings["reviewer"].get("executable", ""),
    }
    target_ids: set[str] | None = None
    if provider_filter:
        try:
            adapter = providers.get_adapter(provider_filter)
            target_ids = {adapter.id}
        except ValueError as exc:
            if as_json:
                _emit_json({"error": str(exc), "providers": []})
            else:
                print(f"Error: {exc}", file=sys.stderr)
            return 1

    if as_json:
        results = providers.discover_all_providers(
            overrides, provider_ids=target_ids, refresh=refresh
        )
        if refresh and target_ids is None:
            _reconcile_settings_from_results(results, force_init=True, quiet=True)
        _emit_json({"providers": results})
        return 0

    try:
        from a2a_tui.cli_ui import print_models_rich, rich_spinner

        with rich_spinner("Probing installed CLIs & model catalogs..."):
            results = providers.discover_all_providers(
                overrides, provider_ids=target_ids, refresh=refresh
            )
        if refresh and target_ids is None:
            _reconcile_settings_from_results(results, force_init=True)
        if target_ids is None:
            results = [r for r in results if r.get("installed")]
        print_models_rich(results)
        return 0
    except Exception:
        results = providers.discover_all_providers(
            overrides, provider_ids=target_ids, refresh=refresh
        )
        if refresh and target_ids is None:
            _reconcile_settings_from_results(results, force_init=True)
        if target_ids is None:
            results = [r for r in results if r.get("installed")]

    if not results:
        print("\nNo installed AI CLIs detected on PATH.")
        return 0

    for status in results:
        print(f"\n[{status['display_name']}] ({status['id']})")
        print(f"  Installed:  {status['installed']} ({status['executable'] or 'not found'})")
        print(f"  Auth:       {status['auth_detail']}")
        models = status.get("models") or []
        if models:
            print(f"  Accessible models ({len(models)}):")
            for m in models:
                eff = f" [efforts: {', '.join(m['reasoning_efforts'])}]" if m.get("reasoning_efforts") else ""
                print(f"    - {m['id']} ({m['label']}){eff}")
        else:
            print(f"  Models:     {status.get('discovery_error') or 'Default/Auto or manual entry'}")
    return 0


def turn_off(as_json: bool = False) -> int:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    coordinator.atomic_write_text(DISABLED_FLAG, "off\n")
    sync_developer_hooks(coordinator.load_a2a_settings(), enabled=False)
    try:
        cwd = Path.cwd().resolve()
        wf_dir = cwd / ".workflow"
        if wf_dir.is_dir():
            curr_state = str(coordinator.load_session_state(wf_dir).get("state") or "").upper()
            if curr_state in (
                coordinator.STATE_DEVELOPER_ACTIVE,
                coordinator.STATE_REVIEW_PENDING,
                coordinator.STATE_REVIEWER_ACTIVE,
            ):
                coordinator.interrupt_workflow(cwd, reason="A2A mode turned OFF by user.")
            coordinator.clear_stale_review_pending(cwd, wf_dir)
    except OSError:
        pass
    coordinator.append_log("cli", "Global A2A mode turned OFF.")
    if as_json:
        _emit_json({"mode": "off"})
    else:
        print("A2A mode is now OFF (standalone mode; automatic review disabled).")
    return 0


def _read_review_result_fallback(
    workflow_dir: Path,
    expected_iteration: int | None = None,
    expected_request_id: str | None = None,
) -> dict[str, Any]:
    candidates: list[Path] = []
    if expected_request_id:
        candidates.append(coordinator.done_path_for(workflow_dir, expected_request_id))
    candidates.append(workflow_dir / ".review_done.json")

    for done_path in candidates:
        if not done_path.exists():
            continue
        try:
            data = json.loads(done_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        sig_req = str(data.get("request_id") or "")
        if expected_request_id and sig_req and sig_req != expected_request_id:
            continue
        if data.get("status") == "error":
            return {
                "status": "error",
                "verdict": "error",
                "error": data.get("error") or "Reviewer failed.",
                "issue_count": 1,
            }
        if data.get("verdict"):
            return data

    audit_path = workflow_dir / "audit_report.json"
    if audit_path.exists():
        try:
            data = json.loads(audit_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("verdict"):
                rep_req = str(data.get("request_id") or "")
                rep_iter = data.get("iteration")
                req_ok = not (expected_request_id and rep_req and rep_req != expected_request_id)
                iter_ok = True
                if expected_iteration is not None and rep_iter is not None:
                    try:
                        iter_ok = int(rep_iter) == int(expected_iteration)
                    except (TypeError, ValueError):
                        iter_ok = False
                if req_ok and iter_ok:
                    return {
                        "verdict": data.get("verdict"),
                        "issue_count": len(data.get("issues") or []),
                    }
        except (OSError, json.JSONDecodeError):
            pass
    return {"verdict": "changes_requested", "issue_count": 1}


def _run_post_interactive_review_loop(
    workdir: Path,
    dev_adapter: providers.CLIAdapter,
    dev_bin: str,
    dev_cfg: dict[str, str],
    rev_adapter: providers.CLIAdapter,
    rev_cfg: dict[str, str],
    max_iterations: int,
    timeout: int,
    start_iteration: int = 1,
    resume_reviewer: bool = False,
    open_dev_while_reviewing: bool = False,
) -> int:
    """Run split-pane (or local) review & Developer fix loop if interactive session exited unreviewed."""
    import codex_stop_review
    import codex_watcher

    workflow_dir = workdir / ".workflow"
    config = coordinator.load_project_config(workflow_dir)
    if timeout > 0:
        config["timeout"] = timeout
    eff_timeout = float(config.get("timeout", timeout) or 300)

    iteration = max(1, int(start_iteration))
    if (
        open_dev_while_reviewing
        and is_bridge_alive(workdir)
        and dev_adapter.supports_native_stop_hook
    ):
        coordinator.atomic_write_json(
            workflow_dir / ".hook_state.json",
            {"iteration": iteration},
        )
        bridge_kwargs: dict[str, Any] = {
            "timeout_sec": eff_timeout,
            "reviewer_settings": rev_cfg,
            "developer_settings": dev_cfg,
            "async_handoff": True,
        }
        if "resume_session" in inspect.signature(codex_stop_review.delegate_to_vscode_bridge).parameters:
            bridge_kwargs["resume_session"] = bool(resume_reviewer)
        try:
            codex_stop_review.delegate_to_vscode_bridge(
                workdir,
                iteration,
                config,
                **bridge_kwargs,
            )
        except KeyboardInterrupt:
            coordinator.interrupt_workflow(workdir, reason="Review loop interrupted by user (Ctrl+C).")
            print("\n[A2A] Interrupted during review. Run 'a2a resume' to continue.")
            return 130
        except Exception as exc:  # noqa: BLE001
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_INTERRUPTED,
                iteration=iteration,
                interrupted_from=coordinator.STATE_REVIEW_PENDING,
                active_role="user",
                error=str(exc),
            )
            print(f"\n[A2A] Failed to start review: {exc}\nRun 'a2a resume' to retry from Iteration {iteration}.")
            return 1
        return _launch_interactive_dev_loop(
            workdir,
            coordinator.load_a2a_settings(),
            dev_adapter,
            dev_bin,
            dev_cfg,
            rev_adapter,
            rev_cfg,
            max_iterations,
            timeout,
            initial_prompt="",
            resume_last=True,
            start_iteration=iteration,
            review_in_progress=True,
        )

    while max_iterations == 0 or iteration <= max_iterations:
        req_id = uuid.uuid4().hex
        print(
            f"\n[A2A] Running {rev_adapter.display_name} review & tests (Iteration {iteration})..."
        )
        try:
            run_standalone = (
                not is_bridge_alive(workdir)
                and codex_stop_review._can_launch_standalone_reviewer()
                and not hasattr(codex_watcher.execute_review_cycle, "assert_called")
            )
            use_rev_resume = bool(resume_reviewer and iteration == start_iteration)
            if is_bridge_alive(workdir):
                bridge_kwargs: dict[str, Any] = {
                    "timeout_sec": eff_timeout,
                    "reviewer_settings": rev_cfg,
                    "developer_settings": dev_cfg,
                }
                if "resume_session" in inspect.signature(codex_stop_review.delegate_to_vscode_bridge).parameters:
                    bridge_kwargs["resume_session"] = use_rev_resume
                result = codex_stop_review.delegate_to_vscode_bridge(
                    workdir,
                    iteration,
                    config,
                    **bridge_kwargs,
                )
            elif run_standalone:
                standalone_kwargs: dict[str, Any] = {
                    "timeout_sec": eff_timeout,
                    "reviewer_settings": rev_cfg,
                    "developer_settings": dev_cfg,
                }
                if "resume_session" in inspect.signature(codex_stop_review.delegate_to_standalone_terminal).parameters:
                    standalone_kwargs["resume_session"] = use_rev_resume
                result = codex_stop_review.delegate_to_standalone_terminal(
                    workdir,
                    iteration,
                    config,
                    **standalone_kwargs,
                )
            else:
                exec_params = inspect.signature(codex_watcher.execute_review_cycle).parameters
                if "request_id" in exec_params:
                    raw_res = codex_watcher.execute_review_cycle(
                        workdir, iteration, int(eff_timeout), request_id=req_id
                    )
                else:
                    raw_res = codex_watcher.execute_review_cycle(
                        workdir, iteration, int(eff_timeout)
                    )
                if isinstance(raw_res, dict):
                    result = raw_res
                else:
                    result = _read_review_result_fallback(
                        workflow_dir,
                        expected_iteration=iteration,
                        expected_request_id=req_id,
                    )
                    if (
                        (isinstance(raw_res, int) and raw_res != 0)
                        or result.get("status") == "error"
                        or result.get("verdict") == "error"
                    ):
                        err_msg = result.get("error") or (
                            f"{rev_adapter.display_name} review exited with status {raw_res}."
                        )
                        raise RuntimeError(err_msg)
        except KeyboardInterrupt:
            coordinator.interrupt_workflow(workdir, reason="Review loop interrupted by user (Ctrl+C).")
            print("\n[A2A] Interrupted during review. Run 'a2a resume' to continue.")
            return 130
        except Exception as exc:  # noqa: BLE001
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
            print(f"\n[A2A] Review stopped/failed: {exc}\nRun 'a2a resume' to retry from Iteration {iteration}.")
            return 1

        verdict = result.get("verdict")
        if result.get("status") == "error" or verdict == "error":
            err_msg = result.get("error") or f"{rev_adapter.display_name} review failed."
            err_kind = str(result.get("error_kind") or "")
            resumable_kinds = {
                "quota_exceeded",
                "rate_limit",
                "auth_error",
                "model_unavailable",
                "token_limit",
                "network_error",
                "api_error",
                "cli_error",
                "stalled",
                "interrupted",
            }
            next_st = (
                coordinator.STATE_INTERRUPTED
                if (err_kind in resumable_kinds or "interrupt" in err_msg.lower() or "cancel" in err_msg.lower())
                else coordinator.STATE_ERROR
            )
            coordinator.transition_session_state(
                workflow_dir,
                next_st,
                iteration=iteration,
                interrupted_from=coordinator.STATE_REVIEWER_ACTIVE,
                active_role="user",
                error=str(err_msg),
                error_kind=err_kind,
            )
            print(f"\n[A2A] Review failed: {err_msg}\nRun 'a2a resume' to retry from Iteration {iteration}.")
            return 1
        if verdict == "approved":
            coordinator.cleanup_approved_workflow(workdir, keep_final_approved=False)
            print(
                f"\n[A2A] {rev_adapter.display_name} APPROVED on iteration {iteration}! "
                f"(See .workflow/audit.md)"
            )
            return 0
        if verdict == "needs_user_input":
            print(
                f"\n[A2A] {rev_adapter.display_name} requested user clarification "
                f"(see .workflow/audit.md)."
            )
            return 2

        issue_count = int(result.get("issue_count", 0))
        print(
            f"\n[A2A] {rev_adapter.display_name} requested changes ({issue_count} issue(s)). "
            f"Sending fixes to {dev_adapter.display_name}..."
        )
        if max_iterations > 0 and iteration >= max_iterations:
            print(
                f"[A2A] Reached max_iterations ({max_iterations}) without approval.",
                file=sys.stderr,
            )
            return 1

        snap_before_fix = coordinator.compute_file_snapshot(workdir)
        if dev_cfg["cli"] == "minimax":
            fix_prompt = (
                "Read '.workflow/requirement.md' and the reviewer's audit report in '.workflow/audit.md'. "
                "Fix every reported issue in application code and required project config/docs/lockfiles while keeping all requirements intact. "
                "You may run necessary non-destructive setup/dependency commands (ask user permission before dangerous commands). "
                "Do NOT create test files or run tests/linters/manual smoke checks yourself."
            )
            fix_cmd = [dev_bin, "exec", "--continue", "--permission", "full", "--cwd", str(workdir)]
            if dev_cfg["model"]:
                fix_cmd.extend(["--model", dev_cfg["model"]])
                if dev_cfg["reasoning_effort"] and not dev_cfg["model"].endswith("#"):
                    fix_cmd.extend(["--effort", dev_cfg["reasoning_effort"]])
            fix_cmd.append(fix_prompt)
            fix_env = dict(os.environ)
            fix_env["A2A_DEV_SESSION"] = "1"
            fix_env["A2A_ACTIVE_ROLE"] = "developer"
            try:
                fix_proc = subprocess.run(
                    fix_cmd,
                    cwd=str(workdir),
                    env=fix_env,
                    timeout=int(eff_timeout) if eff_timeout > 0 else None,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                coordinator.interrupt_workflow(
                    workdir, reason=f"Developer fix step timed out after {int(eff_timeout)}s."
                )
                print(
                    f"\n[A2A] {dev_adapter.display_name} timed out during fix step. Run 'a2a resume' to continue.",
                    file=sys.stderr,
                )
                return 1
            if (workflow_dir / ".stop_requested").exists():
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    iteration=iteration,
                    interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                    active_role="user",
                    error="Stopped by user during Developer fix step.",
                )
                return 130
            if isinstance(fix_proc.returncode, int) and fix_proc.returncode != 0:
                err_msg = f"{dev_adapter.display_name} fix step exited with code {fix_proc.returncode}."
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    iteration=iteration,
                    interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                    active_role="user",
                    error=err_msg,
                    error_kind="cli_error",
                )
                print(f"\n[A2A] {err_msg} Run 'a2a resume' to retry.", file=sys.stderr)
                return 1
        else:
            try:
                fix_rc = coordinator.run_developer_step(
                    dev_bin,
                    ".workflow/requirement.md",
                    ".workflow/audit.md",
                    workdir,
                    iteration + 1,
                    int(eff_timeout),
                    adapter=dev_adapter,
                    model=dev_cfg["model"],
                    reasoning_effort=dev_cfg["reasoning_effort"],
                )
                if isinstance(fix_rc, int) and fix_rc != 0:
                    err_msg = f"{dev_adapter.display_name} fix step exited with code {fix_rc}."
                    coordinator.transition_session_state(
                        workflow_dir,
                        coordinator.STATE_INTERRUPTED,
                        iteration=iteration,
                        interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                        active_role="user",
                        error=err_msg,
                        error_kind="cli_error",
                    )
                    return fix_rc
            except KeyboardInterrupt:
                coordinator.interrupt_workflow(
                    workdir,
                    reason=f"Developer fix step interrupted by user (Iteration {iteration}).",
                )
                print("\n[A2A] Interrupted during Developer fix step. Run 'a2a resume' to continue.")
                return 130
            except Exception as exc:  # noqa: BLE001
                fix_classified = coordinator.classify_cli_failure(str(exc))
                err_kind = fix_classified["kind"] if fix_classified else "cli_error"
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    iteration=iteration,
                    interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                    active_role="user",
                    error=str(exc),
                    error_kind=err_kind,
                )
                print(
                    f"\n[A2A] {dev_adapter.display_name} fix failed: {exc}\nRun 'a2a resume' to continue from Iteration {iteration}.",
                    file=sys.stderr,
                )
                return 1

        snap_after_fix = coordinator.compute_file_snapshot(workdir)
        if not snap_after_fix or snap_after_fix == snap_before_fix:
            msg = (
                f"{dev_adapter.display_name} made zero application changes while resolving "
                f"Iteration {iteration} issues; stopping loop to prevent infinite cycling."
            )
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_NEEDS_USER_INPUT,
                iteration=iteration,
                active_role="user",
                error=msg,
            )
            print(f"\n[A2A] {msg}")
            return 2
        iteration += 1

    return 1


def _load_last_reviewed_snapshot(workflow_dir: Path) -> dict[str, str] | None:
    snap_path = workflow_dir / ".last_reviewed_snapshot.json"
    if not snap_path.exists():
        return None
    try:
        data = json.loads(snap_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _check_safe_workdir(workdir: Path) -> bool:
    """Return True if workdir is safe to scan/orchestrate; print clean error if not."""
    unsafe_msg = coordinator.is_unsafe_project_root(workdir)
    if not unsafe_msg:
        return True
    try:
        from a2a_tui.cli_ui import print_error_panel

        print_error_panel(
            "Invalid Project Directory",
            unsafe_msg,
            hint="Example: cd C:\\path\\to\\my_project ; a2a dev",
        )
    except Exception:  # noqa: BLE001
        print(f"Error: {unsafe_msg}", file=sys.stderr)
    return False


def _launch_interactive_dev_loop(
    workdir: Path,
    settings: dict[str, Any],
    dev_adapter: providers.CLIAdapter,
    dev_bin: str,
    dev_cfg: dict[str, str],
    rev_adapter: providers.CLIAdapter,
    rev_cfg: dict[str, str],
    max_iterations: int,
    timeout: int,
    initial_prompt: str = "",
    resume_last: bool = False,
    start_iteration: int = 1,
    review_in_progress: bool = False,
) -> int:
    """Run interactive Developer CLI and automatically continue into Reviewer loop on exit."""
    if not _check_safe_workdir(workdir):
        return 1
    _enable_a2a_flags(settings)
    workflow_dir = workdir / ".workflow"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    if not review_in_progress:
        coordinator.clear_stale_review_pending(workdir, workflow_dir)
    session_path = workflow_dir / ".dev_session.json"
    baseline_snapshot = coordinator.compute_file_snapshot(workdir)
    prev_dev_session_id = ""
    if session_path.exists():
        try:
            old_sess = json.loads(session_path.read_text(encoding="utf-8-sig"))
            if isinstance(old_sess, dict):
                if isinstance(old_sess.get("baseline_snapshot"), dict) and old_sess["baseline_snapshot"]:
                    baseline_snapshot = old_sess["baseline_snapshot"]
                prev_dev_session_id = str(old_sess.get("developer_session_id") or "").strip()
        except (OSError, json.JSONDecodeError):
            pass

    if not review_in_progress:
        (workflow_dir / ".stop_requested").unlink(missing_ok=True)
    term_prog = os.environ.get("TERM_PROGRAM", "").strip().lower()
    is_vscode_host = bool(
        term_prog in ("vscode", "antigravity", "antigravity-ide", "cursor", "windsurf", "kiro", "trae", "codium")
        or os.environ.get("VSCODE_PID")
        or os.environ.get("VSCODE_IPC_HOOK_CLI")
        or os.environ.get("ANTIGRAVITY_PID")
        or os.environ.get("CURSOR_TRACE_ID")
    )
    launch_host = (
        "vscode"
        if is_vscode_host
        else ("wt" if os.environ.get("WT_SESSION") else "console")
    )
    dev_session_payload: dict[str, Any] = {
        "active": True,
        "developer_cli": dev_cfg["cli"],
        "reviewer_cli": rev_cfg["cli"],
        "launch_host": launch_host,
        "started_at": time.time(),
        "review_approved": False,
        "baseline_snapshot": baseline_snapshot,
    }
    if review_in_progress and prev_dev_session_id:
        dev_session_payload["developer_session_id"] = prev_dev_session_id
    coordinator.atomic_write_json(session_path, dev_session_payload)
    if not review_in_progress:
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_DEVELOPER_ACTIVE,
            iteration=max(0, start_iteration - 1),
            active_role="developer",
            developer=dev_cfg,
            reviewer=rev_cfg,
        )

    use_resume = bool(resume_last and dev_adapter.supports_session_resume)
    cmd = dev_adapter.build_interactive_cmd(
        dev_bin,
        model=dev_cfg["model"],
        reasoning_effort=dev_cfg["reasoning_effort"],
        initial_prompt=initial_prompt,
        resume_last=use_resume,
        role="developer",
    )
    if review_in_progress:
        mode_note = (
            f"{rev_adapter.display_name} is reviewing in the right pane; "
            f"{dev_adapter.display_name} will receive results automatically."
        )
    elif dev_adapter.supports_native_stop_hook:
        mode_note = (
            f"When {dev_adapter.display_name} finishes a coding turn, "
            f"{rev_adapter.display_name} will automatically open in a split pane and loop until approved (no /exit needed)."
        )
    else:
        mode_note = (
            f"Exit the session when finished to trigger {rev_adapter.display_name} in a split pane."
        )
    print(f"Launching {dev_adapter.display_name} interactive session...\n  ({mode_note})\n")

    dev_env = dict(os.environ)
    dev_env["A2A_DEV_SESSION"] = "1"
    dev_env["A2A_ACTIVE_ROLE"] = "developer"
    dev_env["A2A_LAUNCH_HOST"] = launch_host
    rc = 0
    interrupted_by_signal: dict[str, Any] = {"hit": False, "reason": ""}

    import signal

    prev_handlers: dict[int, Any] = {}

    def _on_abort_signal(signum: int, _frame: Any) -> None:
        interrupted_by_signal["hit"] = True
        interrupted_by_signal["reason"] = f"Developer terminal closed/interrupted (signal {signum})."
        coordinator.interrupt_workflow(workdir, reason=interrupted_by_signal["reason"])
        raise KeyboardInterrupt

    for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _on_abort_signal)
            except (OSError, ValueError):
                pass

    try:
        started_t = time.time()
        try:
            rc = subprocess.run(cmd, cwd=str(workdir), env=dev_env, check=False).returncode
            # If CLI resume failed immediately (no prior session saved), fall back cleanly to fresh launch
            if (
                use_resume
                and rc != 0
                and not interrupted_by_signal["hit"]
                and not (workflow_dir / ".stop_requested").exists()
                and (time.time() - started_t) < 4.0
            ):
                fallback_cmd = dev_adapter.build_interactive_cmd(
                    dev_bin,
                    model=dev_cfg["model"],
                    reasoning_effort=dev_cfg["reasoning_effort"],
                    initial_prompt=initial_prompt,
                    resume_last=False,
                    role="developer",
                )
                rc = subprocess.run(fallback_cmd, cwd=str(workdir), env=dev_env, check=False).returncode
        except KeyboardInterrupt:
            reason = interrupted_by_signal["reason"] or "Developer session interrupted by user (Ctrl+C)."
            coordinator.interrupt_workflow(workdir, reason=reason)
            print("\n[A2A] Session interrupted. Run 'a2a resume' to continue from checkpoint.")
            return 130
        finally:
            for sig, prev_h in prev_handlers.items():
                try:
                    signal.signal(sig, prev_h)
                except (OSError, ValueError):
                    pass

        dev_classified: dict[str, str] | None = None
        try:
            import codex_watcher

            dev_classified = coordinator.classify_cli_failure(
                codex_watcher._read_console_tail_text(28), rc
            )
        except Exception:  # noqa: BLE001
            dev_classified = None

        if interrupted_by_signal["hit"] or (workflow_dir / ".stop_requested").exists() or rc != 0:
            reason = (
                interrupted_by_signal["reason"]
                or (
                    "Stopped by user (a2a stop)."
                    if (workflow_dir / ".stop_requested").exists()
                    else (
                        f"{dev_adapter.display_name}: {dev_classified['summary']}"
                        if dev_classified
                        else f"{dev_adapter.display_name} exited abnormally (code {rc})."
                    )
                )
            )
            coordinator.interrupt_workflow(workdir, reason=reason)
            if dev_classified and dev_classified.get("kind"):
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                    active_role="user",
                    error=reason,
                    error_kind=dev_classified["kind"],
                )
            print(
                f"\n[A2A] {reason} Skipping Reviewer and saving checkpoint. "
                "Run 'a2a resume' when ready."
            )
            return rc if rc != 0 else 130

        already_approved = (
            coordinator.load_session_state(workflow_dir).get("state") == coordinator.STATE_APPROVED
            or coordinator.is_approved_audit_current(workdir, workflow_dir)
        )
        if not already_approved and session_path.exists():
            try:
                sess = json.loads(session_path.read_text(encoding="utf-8-sig"))
                already_approved = bool(sess.get("review_approved", False))
            except (OSError, json.JSONDecodeError):
                already_approved = False
        if (
            not already_approved
            and dev_classified
            and dev_classified.get("kind") in ("model_unavailable", "quota_exceeded", "token_limit", "auth_error")
        ):
            err_msg = f"{dev_adapter.display_name}: {dev_classified['summary']}"
            coordinator.transition_session_state(
                workflow_dir,
                coordinator.STATE_INTERRUPTED,
                interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                active_role="user",
                error=err_msg,
                error_kind=dev_classified["kind"],
            )
            print(
                f"\n[A2A] {err_msg} Skipping Reviewer and saving checkpoint. "
                "Run 'a2a resume' when ready."
            )
            return 1
        if not already_approved and not dev_adapter.supports_native_stop_hook:
            curr_snap = coordinator.compute_file_snapshot(workdir)
            if not curr_snap:
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    active_role="user",
                    error="No application files created outside .workflow/.",
                )
                print("\n[A2A] No application files exist outside .workflow/; skipping Reviewer.")
                return rc
            has_changes, changed_files, _ = coordinator.has_dev_session_changes(
                workdir, workflow_dir
            )
            has_req = (workflow_dir / "requirement.md").exists()
            last_snap = _load_last_reviewed_snapshot(workflow_dir)
            if has_changes or (has_req and last_snap != curr_snap and baseline_snapshot != curr_snap):
                if not has_req:
                    coordinator.ensure_requirement_for_dev_session(
                        workdir, workflow_dir, changed_files=changed_files
                    )
                return _run_post_interactive_review_loop(
                    workdir,
                    dev_adapter,
                    dev_bin,
                    dev_cfg,
                    rev_adapter,
                    rev_cfg,
                    max_iterations,
                    timeout,
                    start_iteration=start_iteration,
                )
        cur_state = coordinator.load_session_state(workflow_dir).get("state")
        if cur_state == coordinator.STATE_DEVELOPER_ACTIVE:
            if already_approved:
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_APPROVED,
                    active_role="user",
                )
            elif coordinator.has_dev_session_changes(workdir, workflow_dir)[0]:
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_INTERRUPTED,
                    interrupted_from=coordinator.STATE_DEVELOPER_ACTIVE,
                    active_role="user",
                    error="Developer session exited before review completed.",
                )
            else:
                coordinator.transition_session_state(
                    workflow_dir,
                    coordinator.STATE_IDLE,
                    active_role="user",
                )
        return rc
    finally:
        if session_path.exists():
            try:
                sess_end = json.loads(session_path.read_text(encoding="utf-8-sig"))
                if isinstance(sess_end, dict) and sess_end.get("review_approved"):
                    session_path.unlink(missing_ok=True)
                    coordinator.cleanup_approved_workflow(workdir, keep_final_approved=False)
                elif coordinator.load_session_state(workflow_dir).get("state") == coordinator.STATE_APPROVED:
                    session_path.unlink(missing_ok=True)
                    coordinator.cleanup_approved_workflow(workdir, keep_final_approved=False)
                elif coordinator.load_session_state(workflow_dir).get("state") == coordinator.STATE_INTERRUPTED:
                    sess_end["active"] = False
                    coordinator.atomic_write_json(session_path, sess_end)
                else:
                    session_path.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                session_path.unlink(missing_ok=True)


def handle_stop(
    workdir: Path, turn_off_global: bool = False, as_json: bool = False
) -> int:
    """Stop active A2A review/session in workdir and preserve a resumable checkpoint."""
    state = coordinator.interrupt_workflow(workdir, reason="Stopped by user (a2a stop).")
    if turn_off_global:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        coordinator.atomic_write_text(DISABLED_FLAG, "off\n")
        sync_developer_hooks(coordinator.load_a2a_settings(), enabled=False)
    if as_json:
        _emit_json({"stopped": True, "workdir": str(workdir), "session_state": state})
        return 0
    iter_num = int(state.get("iteration") or 0)
    prev = state.get("interrupted_from") or "IDLE"
    print(
        f"[A2A STOPPED] {workdir.name}: paused from {prev} (Iteration {iter_num}).\n"
        "Run 'a2a resume' when ready to continue from this checkpoint."
    )
    return 0


def _should_spawn_detached_session() -> bool:
    """Return True when interactive CLI should spawn in a split pane/window instead of blocking the shell."""
    if os.environ.get("A2A_IN_SPLIT_PANE") == "1":
        return False
    if os.environ.get("A2A_DEV_SESSION") == "1":
        return False
    if os.environ.get("CODEX_HOOK_MOCK"):
        return False
    if not getattr(sys.stdin, "isatty", lambda: False)():
        return False
    if os.name == "nt":
        return True
    if os.environ.get("TMUX") and shutil.which("tmux"):
        return True
    if sys.platform == "darwin" and shutil.which("osascript"):
        return True
    return False


def _dispatch_dev_to_vscode_bridge(cli_args: list[str], workdir: Path) -> bool:
    """When VS Code bridge is alive for workdir, open Developer/Resume in a dedicated VS Code terminal tab."""
    if not is_bridge_alive(workdir):
        return False
    req_id = f"dev-{int(time.time() * 1000)}-{os.getpid()}"
    action = "resume_dev" if cli_args and cli_args[0] == "resume" else "start_dev"
    BRIDGE_REQUESTS_DIR.mkdir(parents=True, exist_ok=True)
    req_path = BRIDGE_REQUESTS_DIR / f"{req_id}.json"
    coordinator.atomic_write_json(
        req_path,
        {
            "id": req_id,
            "action": action,
            "cwd": str(workdir),
            "cli_args": cli_args,
            "timestamp": time.time(),
        },
        indent=2,
    )
    return True


def _spawn_detached_terminal_session(cli_args: list[str], workdir: Path) -> bool:
    """Launch `a2a_toggle.py <cli_args>` in VS Code tab (if bridge alive), WT/tmux split pane, or standalone window."""
    if _dispatch_dev_to_vscode_bridge(cli_args, workdir):
        return True
    runner_cmd = [sys.executable, "-B", str(HERE / "a2a_toggle.py"), *cli_args]
    child_env = {**os.environ, "A2A_IN_SPLIT_PANE": "1"}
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
                str(workdir),
                *runner_cmd,
            ]
            try:
                wt_proc = subprocess.Popen(wt_cmd, cwd=str(workdir), env=child_env)
                if wt_proc.wait(timeout=3.0) == 0:
                    return True
            except (OSError, subprocess.SubprocessError):
                pass
        create_new = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
        try:
            subprocess.Popen(
                runner_cmd,
                cwd=str(workdir),
                creationflags=create_new,
                env=child_env,
            )
            return True
        except OSError:
            return False

    if os.environ.get("TMUX") and shutil.which("tmux"):
        try:
            subprocess.Popen(
                ["tmux", "split-window", "-h", "-c", str(workdir), shlex.join(runner_cmd)],
                cwd=str(workdir),
                env=child_env,
            )
            return True
        except OSError:
            return False

    if sys.platform == "darwin" and shutil.which("osascript"):
        try:
            script_cmd = f"cd {shlex.quote(str(workdir))} && {shlex.join(runner_cmd)}"
            escaped = script_cmd.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(
                ["osascript", "-e", f'tell application "Terminal" to do script "{escaped}"'],
                cwd=str(workdir),
                env=child_env,
            )
            return True
        except OSError:
            return False
    return False


def handle_resume(
    workdir: Path,
    max_iterations: int = 0,
    timeout: int = 300,
    headless: bool = False,
) -> int:
    """Resume an interrupted, errored, or incomplete A2A workflow from disk checkpoint."""
    if not _check_safe_workdir(workdir):
        return 1
    settings = coordinator.load_a2a_settings()
    try:
        dev_adapter, dev_bin, dev_cfg = coordinator.resolve_role_runtime("developer", settings)
        rev_adapter, _, rev_cfg = coordinator.resolve_role_runtime("reviewer", settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    workflow_dir = workdir / ".workflow"
    (workflow_dir / ".stop_requested").unlink(missing_ok=True)
    coordinator.clear_stale_review_pending(workdir, workflow_dir)
    sess = coordinator.load_session_state(workflow_dir)
    state = str(sess.get("state") or coordinator.STATE_IDLE)
    interrupted_from = str(sess.get("interrupted_from") or "")
    iter_num = int(sess.get("iteration") or 0)
    curr_snap = coordinator.compute_file_snapshot(workdir)
    last_snap = _load_last_reviewed_snapshot(workflow_dir)

    if state == coordinator.STATE_APPROVED and last_snap is not None and curr_snap == last_snap:
        print(f"[A2A] Work in {workdir.name} is already APPROVED (Iteration {iter_num}).")
        return 0

    if headless:
        req_path = workflow_dir / "requirement.md"
        if not req_path.exists():
            print(
                f"Error: Cannot resume headless without '{req_path}'. "
                "Run 'a2a resume' interactively or start with 'a2a dev \"<prompt>\"'.",
                file=sys.stderr,
            )
            return 1
        args_list = [
            "--workdir",
            str(workdir),
            "--requirement",
            str(req_path),
            "--max-iterations",
            str(max_iterations),
            "--timeout",
            str(timeout),
            "--start-iteration",
            str(max(1, iter_num if state != coordinator.STATE_CHANGES_REQUESTED else iter_num + 1)),
        ]
        return coordinator.main(args_list)

    review_interrupted = (
        state in (coordinator.STATE_REVIEW_PENDING, coordinator.STATE_REVIEWER_ACTIVE)
        or (
            state in (coordinator.STATE_INTERRUPTED, coordinator.STATE_CANCELLED, coordinator.STATE_ERROR)
            and interrupted_from in (coordinator.STATE_REVIEW_PENDING, coordinator.STATE_REVIEWER_ACTIVE)
        )
    )
    if review_interrupted and curr_snap:
        resume_iter = max(1, iter_num)
        prev_rev_cli = str((sess.get("reviewer") or {}).get("cli") or "").strip().lower()
        same_rev = bool(not prev_rev_cli or prev_rev_cli == rev_cfg["cli"])
        print(
            f"[A2A RESUME] Resuming interrupted {rev_adapter.display_name} review "
            f"at Iteration {resume_iter}{' (same session)' if same_rev else ''}..."
        )
        _enable_a2a_flags(settings)
        return _run_post_interactive_review_loop(
            workdir,
            dev_adapter,
            dev_bin,
            dev_cfg,
            rev_adapter,
            rev_cfg,
            max_iterations,
            timeout,
            start_iteration=resume_iter,
            resume_reviewer=same_rev,
            open_dev_while_reviewing=True,
        )

    changes_pending = (
        state == coordinator.STATE_CHANGES_REQUESTED
        or (
            state in (coordinator.STATE_INTERRUPTED, coordinator.STATE_CANCELLED, coordinator.STATE_ERROR)
            and (
                interrupted_from == coordinator.STATE_CHANGES_REQUESTED
                or (
                    interrupted_from == coordinator.STATE_DEVELOPER_ACTIVE
                    and iter_num >= 1
                    and (workflow_dir / "audit.md").exists()
                )
            )
        )
    )
    if changes_pending:
        if last_snap is not None and curr_snap and curr_snap != last_snap:
            next_iter = max(1, iter_num + 1)
            print(
                f"[A2A RESUME] Found unreviewed fixes on disk; starting {rev_adapter.display_name} "
                f"review (Iteration {next_iter})..."
            )
            _enable_a2a_flags(settings)
            return _run_post_interactive_review_loop(
                workdir,
                dev_adapter,
                dev_bin,
                dev_cfg,
                rev_adapter,
                rev_cfg,
                max_iterations,
                timeout,
                start_iteration=next_iter,
            )
        resume_prompt = (
            f"Resume interrupted A2A session (Iteration {iter_num}). "
            "Read .workflow/requirement.md, .workflow/audit.md, and .workflow/.dev_feedback_prompt.md, "
            "then finish fixing every reported issue in application code only. "
            "Do NOT create tests or execute scripts/CLI checks."
        )
        print(
            f"[A2A RESUME] Continuing {dev_adapter.display_name} to finish fixes "
            f"from Iteration {iter_num}..."
        )
        return _launch_interactive_dev_loop(
            workdir,
            settings,
            dev_adapter,
            dev_bin,
            dev_cfg,
            rev_adapter,
            rev_cfg,
            max_iterations,
            timeout,
            initial_prompt=resume_prompt,
            resume_last=True,
            start_iteration=max(1, iter_num + 1),
        )

    has_changes, _, _ = coordinator.has_dev_session_changes(workdir, workflow_dir)
    if (
        curr_snap
        and has_changes
        and (workflow_dir / "requirement.md").exists()
        and not (
            interrupted_from == coordinator.STATE_DEVELOPER_ACTIVE
            and iter_num == 0
            and dev_adapter.supports_native_stop_hook
        )
    ):
        next_iter = max(1, iter_num if iter_num > 0 else 1)
        print(
            f"[A2A RESUME] Detected unreviewed Developer changes; resuming {rev_adapter.display_name} "
            f"review (Iteration {next_iter})..."
        )
        _enable_a2a_flags(settings)
        return _run_post_interactive_review_loop(
            workdir,
            dev_adapter,
            dev_bin,
            dev_cfg,
            rev_adapter,
            rev_cfg,
            max_iterations,
            timeout,
            start_iteration=next_iter,
        )

    req_hint = (
        "Read .workflow/requirement.md and continue implementing the remaining application code. "
        if (workflow_dir / "requirement.md").exists()
        else ""
    )
    print(f"[A2A RESUME] Continuing {dev_adapter.display_name} interactive session...")
    return _launch_interactive_dev_loop(
        workdir,
        settings,
        dev_adapter,
        dev_bin,
        dev_cfg,
        rev_adapter,
        rev_cfg,
        max_iterations,
        timeout,
        initial_prompt=req_hint,
        resume_last=True,
        start_iteration=max(1, iter_num),
    )


def handle_dev(
    prompt: str | None,
    req_file: Path | None,
    workdir: Path,
    max_iterations: int,
    timeout: int,
    headless: bool = False,
    resume: bool = False,
) -> int:
    """Launch the interactive Developer CLI with selected model/effort, or run headless coordinator."""
    if resume:
        return handle_resume(workdir, max_iterations=max_iterations, timeout=timeout, headless=headless)
    if not _check_safe_workdir(workdir):
        return 1

    settings = coordinator.load_a2a_settings()
    try:
        dev_adapter, dev_bin, dev_cfg = coordinator.resolve_role_runtime("developer", settings)
        rev_adapter, _, rev_cfg = coordinator.resolve_role_runtime("reviewer", settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Starting A2A session:\n"
        f"  Developer: {dev_adapter.display_name} (model={dev_cfg['model'] or 'default'}, effort={dev_cfg['reasoning_effort'] or 'default'})\n"
        f"  Reviewer:  {rev_adapter.display_name} (model={rev_cfg['model'] or 'default'}, effort={rev_cfg['reasoning_effort'] or 'default'})"
    )

    if headless or req_file or prompt:
        args_list: list[str] = [
            "--workdir",
            str(workdir),
            "--max-iterations",
            str(max_iterations),
            "--timeout",
            str(timeout),
        ]
        if req_file:
            args_list.extend(["--requirement", str(req_file)])
        elif prompt:
            args_list.append(prompt)
        return coordinator.main(args_list)

    workflow_dir = workdir / ".workflow"
    (workflow_dir / ".stop_requested").unlink(missing_ok=True)
    coordinator.clear_stale_review_pending(workdir, workflow_dir)
    prev_state = coordinator.load_session_state(workflow_dir)
    resumable_states = (
        coordinator.STATE_INTERRUPTED,
        coordinator.STATE_CANCELLED,
        coordinator.STATE_ERROR,
        coordinator.STATE_CHANGES_REQUESTED,
    )
    if (
        prev_state.get("state") in resumable_states
        and getattr(sys.stdin, "isatty", lambda: False)()
        and getattr(sys.stdout, "isatty", lambda: False)()
    ):
        ans = input(
            f"[A2A] Interrupted session found ({prev_state['state']}, Iteration {prev_state.get('iteration', 0)}). "
            "Resume from checkpoint? [Y/n]: "
        ).strip().lower()
        if ans in ("", "y", "yes"):
            return handle_resume(workdir, max_iterations=max_iterations, timeout=timeout)
        (workflow_dir / ".dev_feedback_prompt.md").unlink(missing_ok=True)
        coordinator.transition_session_state(
            workflow_dir,
            coordinator.STATE_IDLE,
            interrupted_from="",
            active_role="developer",
            error="",
            error_kind="",
        )

    return _launch_interactive_dev_loop(
        workdir,
        settings,
        dev_adapter,
        dev_bin,
        dev_cfg,
        rev_adapter,
        rev_cfg,
        max_iterations,
        timeout,
    )


def is_bridge_alive(workdir: Path | None = None) -> bool:
    return coordinator.is_bridge_alive_for_cwd(
        workdir,
        max_age_sec=15.0,
        legacy_alive_path=BRIDGE_ALIVE,
    )


def is_watcher_alive(workdir: Path) -> bool:
    hb_path = workdir / ".workflow" / ".watcher_heartbeat"
    if not hb_path.exists():
        return False
    try:
        ts_val = float(hb_path.read_text(encoding="utf-8").strip())
        return (time.time() - ts_val) <= 10.0
    except (OSError, ValueError):
        return False


def show_status(workdir: Path, as_json: bool = False) -> int:
    hook_enabled = False
    if HOOKS_JSON.exists():
        try:
            data = json.loads(HOOKS_JSON.read_text(encoding="utf-8-sig"))
            hook_enabled = bool(data.get("codex-auto-review", {}).get("enabled", False))
        except (OSError, json.JSONDecodeError):
            hook_enabled = False
    a2a_settings = coordinator.load_a2a_settings()
    dev_cli = str((a2a_settings.get("developer") or {}).get("cli") or "agy").lower()
    if dev_cli == "agy":
        active = hook_enabled and not DISABLED_FLAG.exists() and RULE_ACTIVE.exists()
    else:
        active = not DISABLED_FLAG.exists()
    proj_disabled = (workdir / ".workflow" / ".a2a_disabled").exists()
    bridge_up = is_bridge_alive(workdir)
    watcher_up = is_watcher_alive(workdir)
    req_present = (workdir / ".workflow" / ".review_request.json").exists()
    pending_present = (workdir / ".workflow" / ".review_pending").exists()
    sess_state = coordinator.load_session_state(workdir / ".workflow")

    current_iter = 0
    state_path = workdir / ".workflow" / ".hook_state.json"
    if state_path.exists():
        try:
            current_iter = int(
                json.loads(state_path.read_text(encoding="utf-8-sig")).get("iteration", 0)
            )
        except (OSError, ValueError, json.JSONDecodeError):
            current_iter = 0

    latest_audit = None
    audit_path = workdir / ".workflow" / "audit_report.json"
    if audit_path.exists():
        try:
            raw_audit = json.loads(audit_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw_audit, dict):
                latest_audit = {
                    "verdict": raw_audit.get("verdict"),
                    "summary": raw_audit.get("summary"),
                    "tests_run": raw_audit.get("tests_run"),
                    "issue_count": len(raw_audit.get("issues") or []),
                }
        except (OSError, json.JSONDecodeError):
            latest_audit = None

    payload = {
        "version": get_version(),
        "global_mode": "on" if active else "off",
        "hooks_enabled": hook_enabled,
        "handoff_rule": "active" if RULE_ACTIVE.exists() else "disabled",
        "vscode_bridge": "alive" if bridge_up else "inactive",
        "codex_watcher": "alive" if watcher_up else "inactive",
        "project": workdir.name,
        "project_path": str(workdir),
        "project_enabled": not proj_disabled,
        "review_in_progress": req_present or pending_present,
        "current_iteration": current_iter or int(sess_state.get("iteration", 0) or 0),
        "session_state": sess_state,
        "developer": a2a_settings["developer"],
        "reviewer": a2a_settings["reviewer"],
        "latest_audit": latest_audit,
    }
    if as_json:
        _emit_json(payload)
        return 0

    from a2a_tui.cli_ui import print_status_rich

    print_status_rich(payload)
    return 0


def handle_project(action: str, workdir: Path, as_json: bool = False) -> int:
    workflow_dir = workdir / ".workflow"
    flag = workflow_dir / ".a2a_disabled"
    if action == "on":
        flag.unlink(missing_ok=True)
        enabled = True
        msg = f"A2A enabled for project: {workdir}"
    elif action == "off":
        workflow_dir.mkdir(parents=True, exist_ok=True)
        coordinator.atomic_write_text(flag, "off\n")
        enabled = False
        msg = f"A2A disabled for project: {workdir}"
    else:
        enabled = not flag.exists()
        msg = f"Project ({workdir}): {'ON' if enabled else 'OFF'}"

    if as_json:
        _emit_json({"project": str(workdir), "enabled": enabled})
    else:
        print(msg)
    return 0


def _interactive_config_editor(workdir: Path, workflow_dir: Path, cfg_path: Path) -> int:
    """Interactive menu for inspecting and updating `.workflow/config.json` settings.

    Uses the unified arrow-key/fuzzy `_fuzzy_pick` selector on interactive TTYs
    (matching CLI/model/theme pickers) with line-input fallback in non-TTY scripts/tests.
    """
    if not _can_use_tui_picker():
        cfg = coordinator.load_project_config(workflow_dir)
        keys = list(cfg.keys())
        while True:
            cfg = coordinator.load_project_config(workflow_dir)
            keys = list(cfg.keys())
            print()
            try:
                from a2a_tui.cli_ui import print_project_config_rich

                print_project_config_rich(cfg, cfg_path)
            except Exception:
                print(f"Config ({cfg_path}):")
                for idx, k in enumerate(keys, start=1):
                    print(f"  {idx}. {k}: {json.dumps(cfg[k])}")

            print(f"\nEnter number (1-{len(keys)}) or key name to edit, 'r' to reset defaults, 'q' to finish:")
            try:
                choice = input("config> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if not choice or choice.lower() in ("q", "quit", "exit", "done"):
                return 0
            if choice.lower() in ("r", "reset"):
                workflow_dir.mkdir(parents=True, exist_ok=True)
                coordinator.atomic_write_json(cfg_path, dict(DEFAULT_CONFIG), indent=2)
                print(f"Reset {cfg_path} to defaults.")
                continue

            selected_key = ""
            if choice.isdigit():
                idx = int(choice) - 1
                if 0 <= idx < len(keys):
                    selected_key = keys[idx]
            elif choice in cfg:
                selected_key = choice

            if not selected_key:
                print(f"Invalid selection '{choice}'. Choose 1-{len(keys)}, key name, 'r', or 'q'.")
                continue

            curr_val = cfg[selected_key]
            if isinstance(curr_val, bool):
                new_bool = not curr_val
                cfg[selected_key] = new_bool
                workflow_dir.mkdir(parents=True, exist_ok=True)
                coordinator.atomic_write_json(cfg_path, cfg, indent=2)
                print(f"Toggled {selected_key} -> {json.dumps(new_bool)}")
                continue

            hints = {
                "max_iterations": "Enter integer >= 0 (0 = dynamic unlimited, or fixed e.g. 5)",
                "timeout": "Enter seconds (1..3600)",
                "reviewer_profile": "Enter profile: default | qa | security | performance",
                "block_on_severities": "Enter comma-separated severities (critical,high,medium,low)",
                "test_command": "Enter host test command (or leave blank to clear)",
            }
            print(f"Editing '{selected_key}' (current: {json.dumps(curr_val)}) — {hints.get(selected_key, '')}")
            try:
                raw_val = input(f"{selected_key}> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                continue

            if selected_key != "test_command" and raw_val == "":
                print("No change.")
                continue
            try:
                parsed = coordinator.parse_config_value(selected_key, raw_val)
            except ValueError as exc:
                print(f"Error: {exc}")
                continue
            cfg[selected_key] = parsed
            workflow_dir.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_json(cfg_path, cfg, indent=2)
            print(f"Saved {selected_key} = {json.dumps(parsed)}")

    # Unified arrow-key / fuzzy selector loop on interactive Windows TTY
    default_cursor = 1
    while True:
        cfg = coordinator.load_project_config(workflow_dir)
        keys = list(cfg.keys())
        options: list[tuple[str, str]] = []
        for k in keys:
            v = cfg[k]
            if k == "max_iterations" and v == 0:
                disp = "0 (unlimited)"
            elif isinstance(v, list):
                disp = ",".join(str(x) for x in v)
            elif v == "":
                disp = "(none)"
            else:
                disp = str(v)
            hint = " [toggle]" if isinstance(v, bool) else ""
            options.append((k, f"{k:<21} = {disp}{hint}"))
        options.append(("__reset__", "Reset all settings to defaults"))
        options.append(("__done__", "Done / Exit config"))

        try:
            picked_idx = _fuzzy_pick(
                f"Project Config ({workdir.name})",
                options,
                default_idx=default_cursor,
                allow_search=True,
            )
        except (KeyboardInterrupt, EOFError):
            print()
            return 0

        default_cursor = picked_idx
        action_key = options[picked_idx - 1][0]
        if action_key == "__done__":
            return 0
        if action_key == "__reset__":
            workflow_dir.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_json(cfg_path, dict(DEFAULT_CONFIG), indent=2)
            print(f"Reset {cfg_path} to defaults.")
            continue

        curr_val = cfg[action_key]
        if isinstance(curr_val, bool):
            new_bool = not curr_val
            cfg[action_key] = new_bool
            workflow_dir.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_json(cfg_path, cfg, indent=2)
            print(f"Toggled {action_key} -> {json.dumps(new_bool)}")
            continue

        preset_map: dict[str, list[tuple[str, str]]] = {
            "reviewer_profile": [
                ("default", "default (Balanced practical review)"),
                ("qa", "qa (Deep runtime & edge-case tests)"),
                ("security", "security (Auth, injection & boundary hardening)"),
                ("performance", "performance (Latency, memory & query bottlenecks)"),
            ],
            "max_iterations": [
                ("0", "0 — Dynamic unlimited until approved"),
                ("3", "3 — Up to 3 iterations"),
                ("5", "5 — Up to 5 iterations"),
                ("10", "10 — Up to 10 iterations"),
                ("__custom__", "Enter custom integer..."),
            ],
            "timeout": [
                ("120", "120s — Fast 2 minute timeout"),
                ("300", "300s — Standard 5 minute timeout"),
                ("600", "600s — Extended 10 minute timeout"),
                ("900", "900s — Long 15 minute timeout"),
                ("__custom__", "Enter custom seconds (1..3600)..."),
            ],
            "block_on_severities": [
                ("critical,high,medium", "critical, high, medium (Standard)"),
                ("critical,high", "critical, high (Critical/High only)"),
                ("critical,high,medium,low", "critical, high, medium, low (All issues)"),
                ("critical", "critical (Blockers only)"),
                ("__custom__", "Enter custom comma-separated list..."),
            ],
        }

        raw_val: str | None = None
        if action_key in preset_map:
            presets = preset_map[action_key]
            curr_str = ",".join(curr_val) if isinstance(curr_val, list) else str(curr_val)
            def_p = next((i + 1 for i, (val, _) in enumerate(presets) if val == curr_str), 1)
            try:
                sub_idx = _fuzzy_pick(
                    f"Select {action_key}",
                    presets,
                    default_idx=def_p,
                    allow_search=True,
                )
            except (KeyboardInterrupt, EOFError):
                print()
                continue
            chosen_preset = presets[sub_idx - 1][0]
            if chosen_preset != "__custom__":
                raw_val = chosen_preset

        if raw_val is None:
            print(f"Editing '{action_key}' (current: {json.dumps(curr_val)})")
            try:
                raw_val = input(f"{action_key}> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                continue
            if action_key != "test_command" and raw_val == "":
                continue

        try:
            parsed = coordinator.parse_config_value(action_key, raw_val)
        except ValueError as exc:
            print(f"Error: {exc}")
            continue
        cfg[action_key] = parsed
        workflow_dir.mkdir(parents=True, exist_ok=True)
        coordinator.atomic_write_json(cfg_path, cfg, indent=2)
        print(f"Saved {action_key} = {json.dumps(parsed)}")


def handle_config(
    action: str | None,
    workdir: Path,
    key: str | None = None,
    value: str | None = None,
    as_json: bool = False,
) -> int:
    workflow_dir = workdir / ".workflow"
    cfg_path = workflow_dir / "config.json"

    if action is None:
        is_tty = getattr(sys.stdin, "isatty", lambda: False)() and getattr(
            sys.stdout, "isatty", lambda: False
        )()
        action = "edit" if (is_tty and not as_json) else "show"

    if action == "edit":
        return _interactive_config_editor(workdir, workflow_dir, cfg_path)

    if action == "reset":
        workflow_dir.mkdir(parents=True, exist_ok=True)
        coordinator.atomic_write_json(cfg_path, dict(DEFAULT_CONFIG), indent=2)
        if as_json:
            _emit_json(DEFAULT_CONFIG)
        else:
            print(f"Reset {cfg_path} to defaults.")
        return 0

    cfg = coordinator.load_project_config(workflow_dir)
    if action == "show":
        if as_json:
            _emit_json(cfg)
        else:
            try:
                from a2a_tui.cli_ui import print_project_config_rich

                print_project_config_rich(cfg, cfg_path)
            except Exception:
                print(f"Config ({cfg_path}):")
                for k, v in cfg.items():
                    print(f"  {k}: {json.dumps(v)}")
        return 0

    if action == "get":
        if not key or key not in cfg:
            print(
                f"Unknown config key '{key}'. Valid keys: {', '.join(sorted(cfg))}",
                file=sys.stderr,
            )
            return 1
        if as_json:
            _emit_json({key: cfg[key]})
        else:
            print(json.dumps(cfg[key]) if isinstance(cfg[key], (list, bool)) else cfg[key])
        return 0

    if action == "set":
        if not key or value is None:
            print("Usage: a2a config set <key> <value>", file=sys.stderr)
            return 2
        try:
            parsed = coordinator.parse_config_value(key, value)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        cfg[key] = parsed
        workflow_dir.mkdir(parents=True, exist_ok=True)
        coordinator.atomic_write_json(cfg_path, cfg, indent=2)
        if as_json:
            _emit_json({key: parsed, "path": str(cfg_path)})
        else:
            print(f"Updated {key} = {json.dumps(parsed)} in {cfg_path}")
        return 0

    return 1


def handle_reset(
    workdir: Path,
    *,
    yes: bool = False,
    keep_requirement: bool = False,
    drop_config: bool = False,
    as_json: bool = False,
) -> int:
    """Stop active processes and clear .workflow/ state, audits, and external caches."""
    if not yes and not as_json:
        if not sys.stdin.isatty():
            print(
                "Error: Refusing to reset non-interactively without '--yes'.",
                file=sys.stderr,
            )
            return 1
        try:
            ans = input(
                f"Clear .workflow/ runtime state, audits, and generated tests in '{workdir.name}'? [y/N]: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return 1
        if ans not in ("y", "yes"):
            print("Cancelled.")
            return 0

    summary = coordinator.reset_workflow(
        workdir,
        keep_config=not drop_config,
        keep_requirement=keep_requirement,
    )
    if as_json:
        _emit_json(summary)
        return 0
    preserved = ", ".join(summary["preserved"]) if summary["preserved"] else "none"
    print(
        f"[A2A RESET] Cleared {summary['removed']} item(s) in {workdir / '.workflow'} "
        f"(preserved: {preserved})."
    )
    return 0


def handle_clean(workdir: Path, clean_all: bool = False) -> int:
    workflow_dir = workdir / ".workflow"
    removed = 0
    extra_signals = (
        ".reviewer_changed.json",
        ".active_pid.json",
        ".stop_requested",
        ".host_test_evidence.json",
        ".a2a.lock",
    )
    for name in (*SIGNAL_FILES, *extra_signals):
        target = workflow_dir / name
        if target.exists():
            target.unlink(missing_ok=True)
            removed += 1
    if workflow_dir.is_dir():
        for pattern in (".review_done_*.json", ".abort_review_*"):
            for target in workflow_dir.glob(pattern):
                if target.is_file():
                    target.unlink(missing_ok=True)
                    removed += 1

    if clean_all:
        for extra in (".last_reviewed_snapshot.json", ".dev_session.json"):
            ep = workflow_dir / extra
            if ep.exists():
                ep.unlink(missing_ok=True)
                removed += 1
        bak_dir = workflow_dir / ".pre_review_backup"
        if bak_dir.exists():
            shutil.rmtree(bak_dir, ignore_errors=True)
            removed += 1
        hist_dir = workflow_dir / "history"
        if hist_dir.exists():
            for child in hist_dir.iterdir():
                if child.is_file():
                    child.unlink(missing_ok=True)
                    removed += 1
        if BRIDGE_REQUESTS_DIR.exists():
            cutoff = time.time() - 600.0
            for req in BRIDGE_REQUESTS_DIR.glob("*.json"):
                try:
                    if req.stat().st_mtime < cutoff:
                        req.unlink(missing_ok=True)
                        removed += 1
                except OSError:
                    pass

    print(f"Cleaned {removed} runtime signal/cache file(s) in {workflow_dir}.")
    return 0


def _resolve_script(filename: str) -> Path:
    local = HERE / filename
    if local.exists():
        return local
    return HOOKS_DIR / filename


def handle_report(
    workdir: Path, iteration: int | None = None, as_json: bool = False
) -> int:
    workflow_dir = workdir / ".workflow"
    if iteration is not None:
        json_path = workflow_dir / "history" / f"audit_iter_{iteration}.json"
        md_path = workflow_dir / "history" / f"audit_iter_{iteration}.md"
    else:
        json_path = workflow_dir / "audit_report.json"
        md_path = workflow_dir / "audit.md"

    if as_json:
        if json_path.exists():
            print(json_path.read_text(encoding="utf-8-sig").rstrip())
            return 0
        md_parsed = coordinator.parse_audit_markdown_summary(md_path)
        if md_parsed is not None:
            print(json.dumps(md_parsed, indent=2))
            return 0
        print(f"No audit JSON found at {json_path}", file=sys.stderr)
        return 1

    if not md_path.exists():
        print(f"No audit report found at {md_path}", file=sys.stderr)
        return 1
    print(md_path.read_text(encoding="utf-8-sig").rstrip())
    return 0


def handle_logs(tail: int, clear: bool) -> int:
    if clear:
        if LOG_PATH.exists():
            LOG_PATH.unlink(missing_ok=True)
        backup = LOG_PATH.with_suffix(LOG_PATH.suffix + ".1")
        if backup.exists():
            backup.unlink(missing_ok=True)
        print(f"Cleared A2A log files in {LOG_PATH.parent}.")
        return 0

    if not LOG_PATH.exists():
        print(f"No A2A logs recorded yet at {LOG_PATH}.")
        return 0
    lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines[-max(1, tail) :]:
        print(line)
    return 0


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _vscode_ext_dir(source_dir: Path) -> Path:
    pkg_path = source_dir / "vscode_extension" / "package.json"
    if pkg_path.exists():
        try:
            pkg = json.loads(pkg_path.read_text(encoding="utf-8-sig"))
            publisher = pkg.get("publisher", "local")
            name = pkg.get("name", "a2a-multi-cli")
            version = pkg.get("version", "0.2.14")
            return Path.home() / ".vscode" / "extensions" / f"{publisher}.{name}-{version}"
        except (OSError, json.JSONDecodeError):
            pass
    return VSCODE_EXT_DIR


_IDE_EXT_DOTDIRS = (
    ".vscode",
    ".antigravity-ide",
    ".cursor",
    ".windsurf",
    ".kiro",
    ".trae",
    ".vscode-oss",
    ".vscode-insiders",
)


def _cli_source_dir(source_dir: Path) -> Path:
    """Return directory containing CLI/TUI Python modules for both flat deployed hooks and repo `cli/` layout."""
    cli_sub = source_dir / "cli"
    if (cli_sub / "a2a_toggle.py").is_file() and (cli_sub / "providers.py").is_file():
        return cli_sub
    return source_dir


def _repo_source_dir(source_dir: Path) -> Path:
    """Return repository root when given either repo root or `cli/` subdirectory."""
    if source_dir.name == "cli" and (source_dir.parent / "vscode_extension").is_dir():
        return source_dir.parent
    return source_dir


def _ide_extension_dirs(source_dir: Path) -> list[Path]:
    """Return extension install folders for VS Code and any installed VS Code-family IDEs."""
    repo_dir = _repo_source_dir(source_dir)
    ext_folder_name = _vscode_ext_dir(repo_dir).name
    dirs: list[Path] = []
    seen: set[Path] = set()
    home = Path.home()
    for dotdir in _IDE_EXT_DOTDIRS:
        parent = home / dotdir / "extensions"
        # Always sync ~/.vscode/extensions; sync other IDE forks whenever their extensions folder exists.
        if dotdir == ".vscode" or parent.is_dir():
            target = parent / ext_folder_name
            if target not in seen:
                seen.add(target)
                dirs.append(target)
    return dirs or [_vscode_ext_dir(repo_dir)]


def sync_pairs(source_dir: Path) -> list[tuple[Path, Path]]:
    repo_dir = _repo_source_dir(source_dir)
    cli_dir = _cli_source_dir(repo_dir)
    ext_dirs = _ide_extension_dirs(repo_dir)
    tui_files = (
        "__init__.py",
        "themes.py",
        "backend.py",
        "cli_ui.py",
        "widgets.py",
        "screens.py",
        "app.py",
        "tui.tcss",
    )
    pairs = [
        (cli_dir / "providers.py", HOOKS_DIR / "providers.py"),
        (cli_dir / "coordinator.py", HOOKS_DIR / "coordinator.py"),
        (cli_dir / "codex_stop_review.py", HOOKS_DIR / "codex_stop_review.py"),
        (cli_dir / "codex_watcher.py", HOOKS_DIR / "codex_watcher.py"),
        (cli_dir / "a2a_toggle.py", HOOKS_DIR / "a2a_toggle.py"),
        (cli_dir / "codex_turn_done.py", CODEX_HOOKS_DIR / "codex_turn_done.py"),
    ]
    for ext_dir in ext_dirs:
        pairs.extend(
            [
                (
                    repo_dir / "vscode_extension" / "package.json",
                    ext_dir / "package.json",
                ),
                (
                    repo_dir / "vscode_extension" / "extension.js",
                    ext_dir / "extension.js",
                ),
                (
                    repo_dir / "vscode_extension" / "cli_discovery.js",
                    ext_dir / "cli_discovery.js",
                ),
                (
                    repo_dir / "vscode_extension" / "README.md",
                    ext_dir / "README.md",
                ),
                (
                    repo_dir / "vscode_extension" / "assets" / "icon.png",
                    ext_dir / "assets" / "icon.png",
                ),
                (
                    repo_dir / "vscode_extension" / "assets" / "banner.png",
                    ext_dir / "assets" / "banner.png",
                ),
                (
                    repo_dir / "vscode_extension" / "assets" / "eclipse-reactor.woff",
                    ext_dir / "assets" / "eclipse-reactor.woff",
                ),
                (
                    repo_dir / "vscode_extension" / "media" / "dashboard.js",
                    ext_dir / "media" / "dashboard.js",
                ),
                (
                    repo_dir / "vscode_extension" / "media" / "dashboard.css",
                    ext_dir / "media" / "dashboard.css",
                ),
            ]
        )
    for fname in tui_files:
        pairs.append((cli_dir / "a2a_tui" / fname, HOOKS_DIR / "a2a_tui" / fname))
    media_assets_dir = repo_dir / "vscode_extension" / "media" / "assets"
    if media_assets_dir.is_dir():
        for asset_path in sorted(media_assets_dir.iterdir()):
            if asset_path.is_file():
                for ext_dir in ext_dirs:
                    pairs.append((asset_path, ext_dir / "media" / "assets" / asset_path.name))
    return pairs


def _shim_contents(script_path: Path) -> str:
    py_exe = sys.executable or "python"
    return f'@echo off\r\n"{py_exe}" "{script_path}" %*\r\n'


def write_cmd_shims() -> list[Path]:
    """Ensure ~/.local/bin/a2a and codex-watch shims point to synced hooks on Windows and POSIX."""
    written: list[Path] = []
    LOCAL_BIN_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        shims = (
            (LOCAL_BIN_DIR / "a2a.cmd", HOOKS_DIR / "a2a_toggle.py"),
            (LOCAL_BIN_DIR / "codex-watch.cmd", HOOKS_DIR / "codex_watcher.py"),
        )
        for shim_path, target_script in shims:
            coordinator.atomic_write_text(shim_path, _shim_contents(target_script))
            written.append(shim_path)
        return written

    py_exe = sys.executable or "python3"
    posix_shims = (
        (LOCAL_BIN_DIR / "a2a", HOOKS_DIR / "a2a_toggle.py"),
        (LOCAL_BIN_DIR / "codex-watch", HOOKS_DIR / "codex_watcher.py"),
    )
    for shim_path, target_script in posix_shims:
        body = f'#!/usr/bin/env sh\nexec "{py_exe}" -B "{target_script}" "$@"\n'
        coordinator.atomic_write_text(shim_path, body)
        try:
            shim_path.chmod(0o755)
        except OSError:
            pass
        written.append(shim_path)
    return written


def _sync_codex_stop_hook(active: bool) -> None:
    """Register or remove A2A Stop & UserPromptSubmit hooks in ~/.codex/hooks.json."""
    if not CODEX_HOOKS_JSON.exists() and not active:
        return
    data: dict[str, Any] = {}
    if CODEX_HOOKS_JSON.exists():
        try:
            raw = json.loads(CODEX_HOOKS_JSON.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            if not active:
                return
            data = {}

    hooks_obj = data.setdefault("hooks", {})
    if not isinstance(hooks_obj, dict):
        if not active:
            return
        hooks_obj = {}
        data["hooks"] = hooks_obj

    def _strip_codex(ev_name: str) -> list[Any]:
        raw_list = hooks_obj.get(ev_name)
        if not isinstance(raw_list, list):
            return []
        kept: list[Any] = []
        for entry in raw_list:
            if isinstance(entry, dict) and any(
                isinstance(h, dict)
                and (
                    "codex_turn_done.py" in str(h.get("command", ""))
                    or "codex_stop_review.py" in str(h.get("command", ""))
                )
                for h in (entry.get("hooks") or [])
            ):
                continue
            kept.append(entry)
        return kept

    stop_list = _strip_codex("Stop")
    pre_list = _strip_codex("UserPromptSubmit")

    if active:
        turn_done_script = CODEX_HOOKS_DIR / "codex_turn_done.py"
        hook_script = _resolve_stop_hook_script()
        stop_list.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": _format_hook_cmd(turn_done_script, ps_style=True),
                        "timeout": 900,
                    }
                ]
            }
        )
        pre_list.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": _format_hook_cmd(
                            hook_script,
                            "--protocol codex --caller-cli codex --hook-event UserPromptSubmit",
                            ps_style=True,
                        ),
                        "timeout": 15,
                    }
                ]
            }
        )

    for ev_name, ev_list in (("Stop", stop_list), ("UserPromptSubmit", pre_list)):
        if ev_list:
            hooks_obj[ev_name] = ev_list
        else:
            hooks_obj.pop(ev_name, None)
    if not hooks_obj:
        data.pop("hooks", None)
    try:
        coordinator.atomic_write_json(CODEX_HOOKS_JSON, data, indent=2)
    except OSError:
        pass


def _ensure_codex_hook_timeout() -> None:
    """Ensure ~/.codex/hooks.json Stop timeout >= 900s and register UserPromptSubmit for live state sync."""
    cfg = coordinator.load_a2a_settings()
    active_clis = {
        str((cfg.get("developer") or {}).get("cli") or "").lower(),
        str((cfg.get("reviewer") or {}).get("cli") or "").lower(),
    }
    _sync_codex_stop_hook(not DISABLED_FLAG.exists() and "codex" in active_clis)


def _default_source_dir() -> Path:
    """Resolve repo source directory: prefer repo checkout at HERE/HERE.parent or cwd over deployed hooks dir."""
    if (HERE.parent / "tests").is_dir() and (HERE.parent / "vscode_extension").is_dir():
        return HERE.parent
    if (HERE / "tests").is_dir() and (HERE / "vscode_extension").is_dir():
        return HERE
    cwd = Path.cwd().resolve()
    if (cwd / "cli" / "a2a_toggle.py").is_file() and (cwd / "cli" / "providers.py").is_file():
        return cwd
    if (cwd / "a2a_toggle.py").is_file() and (cwd / "providers.py").is_file():
        return cwd
    return HERE


def _reconcile_settings_from_results(
    results: list[dict[str, Any]], force_init: bool = False, quiet: bool = False
) -> dict[str, Any]:
    """Reconcile missing or uninstalled CLI roles against discovered installed CLIs."""
    exists = coordinator.A2A_SETTINGS_PATH.exists()
    if not exists and not force_init:
        return coordinator.load_a2a_settings()

    installed_map = {
        str(item.get("id") or "").strip().lower(): str(item.get("executable") or "").strip()
        for item in results
        if item.get("installed") and str(item.get("id") or "").strip()
    }
    current = coordinator.load_a2a_settings()
    if not installed_map:
        if exists:
            return current
        saved = coordinator.save_a2a_settings(current)
        coordinator.append_log("cli", "Auto-configured initial CLIs (fallback defaults; none detected yet).")
        return saved

    dev_priority = ("agy", "claude", "codex", "gemini", "copilot", "minimax", "kilocode")
    rev_priority = ("codex", "claude", "agy", "gemini", "copilot", "minimax", "kilocode")

    dev_cur = dict(current.get("developer") or {})
    rev_cur = dict(current.get("reviewer") or {})
    orig_dev_cli = str(dev_cur.get("cli") or "").strip().lower()
    orig_rev_cli = str(rev_cur.get("cli") or "").strip().lower()

    new_dev_cli = orig_dev_cli if orig_dev_cli in installed_map else ""
    if not new_dev_cli:
        new_dev_cli = next((p for p in dev_priority if p in installed_map), "") or next(
            iter(installed_map)
        )

    new_rev_cli = orig_rev_cli if orig_rev_cli in installed_map else ""
    if not new_rev_cli:
        new_rev_cli = (
            next((p for p in rev_priority if p in installed_map and p != new_dev_cli), "")
            or next((p for p in installed_map if p != new_dev_cli), "")
            or new_dev_cli
        )

    changed = not exists
    for role_cfg, orig_cli, target_cli in (
        (dev_cur, orig_dev_cli, new_dev_cli),
        (rev_cur, orig_rev_cli, new_rev_cli),
    ):
        detected_exe = installed_map.get(target_cli, "")
        cur_exe = str(role_cfg.get("executable") or "").strip()
        cur_exe_ok = bool(cur_exe and Path(cur_exe).exists())
        if target_cli != orig_cli:
            role_cfg["cli"] = target_cli
            role_cfg["executable"] = detected_exe
            role_cfg["model"] = ""
            role_cfg["reasoning_effort"] = ""
            changed = True
        elif detected_exe and (not cur_exe or not cur_exe_ok):
            role_cfg["executable"] = detected_exe
            changed = True

    if not changed:
        return current

    updated = dict(current)
    updated["version"] = 2
    updated["developer"] = dev_cur
    updated["reviewer"] = rev_cur
    saved = coordinator.save_a2a_settings(updated)
    sync_developer_hooks(saved, enabled=not DISABLED_FLAG.exists())
    action = "Reconciled" if exists else "Initialized"
    if not quiet:
        print(f"[AUTO] {action} a2a_config.json: developer={new_dev_cli}, reviewer={new_rev_cli}")
    coordinator.append_log(
        "cli", f"{action} CLIs from installed providers: developer={new_dev_cli}, reviewer={new_rev_cli}"
    )
    return saved


def _auto_configure_initial_settings() -> dict[str, Any]:
    """Auto-detect installed CLIs and persist/reconcile a2a_config.json."""
    current = coordinator.load_a2a_settings()
    quick_results: list[dict[str, Any]] = []
    for pid, adapter in providers.ADAPTERS.items():
        override = ""
        for role in ("developer", "reviewer"):
            if str((current.get(role) or {}).get("cli") or "").strip().lower() == pid:
                override = str((current.get(role) or {}).get("executable") or "").strip()
                break
        try:
            exe = adapter.resolve_executable(override)
        except Exception:
            exe = None
        quick_results.append({"id": pid, "installed": bool(exe), "executable": exe or ""})
    return _reconcile_settings_from_results(quick_results, force_init=True)


def handle_sync(source_dir: Path) -> int:
    copied = 0
    skipped_same = 0
    for src, dst in sync_pairs(source_dir):
        if not src.exists():
            print(f"[SKIP] Missing source: {src}")
            continue
        try:
            if dst.exists() and src.resolve() == dst.resolve():
                skipped_same += 1
                continue
        except OSError:
            pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"[SYNC] {src.name} -> {dst}")
        copied += 1
    if copied == 0 and skipped_same > 0:
        active_settings = _auto_configure_initial_settings()
        sync_developer_hooks(active_settings, enabled=not DISABLED_FLAG.exists())
        print(
            "[SYNC] Source matches deployed hooks directory; refreshed active CLI hooks. "
            "Run 'a2a sync' inside your a2a_cli repo (or pass --source <repo>) to deploy repo edits."
        )
        return 0
    try:
        for shim in write_cmd_shims():
            print(f"[SYNC] {shim.name} -> {shim}")
            copied += 1
    except OSError as exc:
        print(f"[WARN] Could not write PATH shims: {exc}", file=sys.stderr)
        coordinator.append_log("cli", f"Skipped PATH shim install due to OSError: {exc}")
    active_settings = _auto_configure_initial_settings()
    sync_developer_hooks(active_settings, enabled=not DISABLED_FLAG.exists())
    coordinator.append_log("cli", f"Synced {copied} file(s) from {source_dir}.")
    print(f"Synced {copied} file(s). Reload VS Code window if extension changed.")
    return 0


def check_json_no_bom(path: Path, label: str, auto_fix: bool = False) -> tuple[bool, str]:
    if not path.exists():
        return False, f"[WARN] {label} not found at {path}"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return False, f"[FAIL] {label} unreadable: {exc}"
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        parsed = json.loads(raw.decode("utf-8-sig" if has_bom else "utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"[FAIL] {label} invalid JSON: {exc}"
    if has_bom:
        if auto_fix:
            try:
                coordinator.atomic_write_json(path, parsed, indent=2)
                return True, f"[FIX]  {label}: stripped UTF-8 BOM"
            except OSError as exc:
                return False, f"[FAIL] {label} failed to strip BOM: {exc}"
        return False, f"[FAIL] {label} has UTF-8 BOM: {path}"
    return True, f"[OK]   {label}: valid UTF-8 (no BOM)"


def handle_doctor(
    source_dir: Path, fix: bool = False, as_json: bool = False
) -> int:
    issues = 0
    checks: list[dict[str, Any]] = []
    if not as_json:
        try:
            from a2a_tui.cli_ui import rich_spinner
            spinner_ctx = rich_spinner("Checking CLIs, hooks & extension sync...")
        except Exception:
            from contextlib import nullcontext
            spinner_ctx = nullcontext()
    else:
        from contextlib import nullcontext
        spinner_ctx = nullcontext()

    with spinner_ctx:
        if fix:
            check_json_no_bom(HOOKS_JSON, "Gemini hooks.json", auto_fix=True)
            check_json_no_bom(CODEX_HOOKS_JSON, "Codex hooks.json", auto_fix=True)
            if MINIMAX_HOOKS_JSON.exists():
                check_json_no_bom(MINIMAX_HOOKS_JSON, "MiniMax hooks.json", auto_fix=True)
            if any(
                src.exists()
                and (not dst.exists() or file_sha256(src) != file_sha256(dst))
                for src, dst in sync_pairs(source_dir)
            ):
                handle_sync(source_dir)

        settings = coordinator.load_a2a_settings()
        active_clis = {
            str(settings["developer"].get("cli") or "agy"),
            str(settings["reviewer"].get("cli") or "codex"),
        }
        for cli_id in sorted(active_clis):
            try:
                adapter = providers.get_adapter(cli_id)
                exe = adapter.resolve_executable(settings["developer"].get("executable", "") if cli_id == settings["developer"].get("cli") else settings["reviewer"].get("executable", ""))
                ok = bool(exe)
                detail = exe or f"Configured CLI '{adapter.display_name}' not found"
            except ValueError as exc:
                ok = False
                detail = str(exc)
            if not ok:
                issues += 1
            checks.append({"name": f"cli:{cli_id}", "ok": ok, "detail": detail})

        for name in ("a2a", "codex-watch"):
            found = shutil.which(name)
            ok = bool(found)
            if not ok:
                issues += 1
            checks.append(
                {
                    "name": f"cli:{name}",
                    "ok": ok,
                    "detail": found or f"CLI '{name}' not on PATH",
                }
            )

    for path, label in (
        (HOOKS_JSON, "Gemini hooks.json"),
        (CODEX_HOOKS_JSON, "Codex hooks.json"),
    ):
        ok, msg = check_json_no_bom(path, label, auto_fix=False)
        if not ok:
            issues += 1
        checks.append({"name": label, "ok": ok, "detail": msg})

    bridge_up = is_bridge_alive()
    checks.append(
        {
            "name": "VS Code bridge",
            "ok": bridge_up,
            "detail": "alive" if bridge_up else "inactive (standalone popup ready)",
        }
    )

    for src, dst in sync_pairs(source_dir):
        if not src.exists():
            continue
        if not dst.exists():
            issues += 1
            checks.append(
                {"name": f"sync:{src.name}", "ok": False, "detail": f"Missing: {dst}"}
            )
            continue
        try:
            synced = file_sha256(src) == file_sha256(dst)
        except OSError as exc:
            issues += 1
            checks.append(
                {
                    "name": f"sync:{src.name}",
                    "ok": False,
                    "detail": f"Unreadable deployed file {dst}: {exc}",
                }
            )
            continue
        if not synced:
            issues += 1
            checks.append(
                {
                    "name": f"sync:{src.name}",
                    "ok": False,
                    "detail": f"Out of sync: {src.name} != {dst}",
                }
            )
        else:
            checks.append(
                {"name": f"sync:{src.name}", "ok": True, "detail": f"Synced: {dst}"}
            )

    if as_json:
        _emit_json({"healthy": issues == 0, "issues": issues, "checks": checks})
        return 0 if issues == 0 else 1

    from a2a_tui.cli_ui import print_doctor_rich

    print_doctor_rich(checks, issues)
    return 1 if issues else 0


def handle_test(source_dir: Path, verbose: bool = False) -> int:
    repo_dir = _repo_source_dir(source_dir)
    cli_dir = _cli_source_dir(repo_dir)
    tests_dir = repo_dir / "tests"
    if not tests_dir.exists():
        print(f"No tests directory found at {tests_dir}", file=sys.stderr)
        return 1
    env = os.environ.copy()
    env["CODEX_HOOK_MOCK"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    prev_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{cli_dir}{os.pathsep}{prev_pp}" if prev_pp else str(cli_dir)
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "unittest",
        "discover",
        "-s",
        str(tests_dir),
        "-p",
        "test_*.py",
    ]
    if verbose:
        cmd.append("-v")
    return subprocess.run(cmd, cwd=str(repo_dir), env=env, check=False).returncode


def build_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    parser = argparse.ArgumentParser(
        prog="a2a",
        description="Manage A2A Multi-CLI Developer + Reviewer workflow.",
    )
    parser.add_argument(
        "-V", "--version", action="version", version=f"a2a {get_version()}"
    )
    sub = parser.add_subparsers(dest="cmd", metavar="<command>")
    subparsers: dict[str, argparse.ArgumentParser] = {}

    p_tui = sub.add_parser("tui", help="Launch interactive A2A Studio Textual TUI")
    p_tui.add_argument("--workdir", type=Path, default=Path("."))
    p_tui.add_argument("--no-tui", action="store_true", help="Print linear plain summary instead of full-screen TUI")
    p_tui.add_argument("--refresh", action="store_true", help="Probe live CLI/model catalogs without cache")
    subparsers["tui"] = p_tui

    subparsers["on"] = sub.add_parser("on", help="Enable global A2A immediately using saved config")
    subparsers["on"].add_argument("--json", action="store_true")
    subparsers["on"].add_argument(
        "-y",
        "--non-interactive",
        "--skip-wizard",
        action="store_true",
        dest="non_interactive",
        help="Enable without interactive prompts even on first run",
    )
    subparsers["on"].add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Open interactive CLI/model setup wizard before enabling",
    )

    subparsers["off"] = sub.add_parser("off", help="Disable global A2A mode")
    subparsers["off"].add_argument("--json", action="store_true")

    p_setup = sub.add_parser(
        "setup", help="Interactive fuzzy picker for Developer & Reviewer CLI/model"
    )
    p_setup.add_argument("--refresh", action="store_true", help="Refresh live CLI/model cache")
    p_setup.add_argument("--no-enable", action="store_true", help="Save only without toggling A2A ON")
    subparsers["setup"] = p_setup

    p_use = sub.add_parser(
        "use", help="Quick-switch CLIs/models (e.g. a2a use minimax kilo)"
    )
    p_use.add_argument("dev_spec", help="Developer spec: cli[:model][@effort]")
    p_use.add_argument("rev_spec", nargs="?", default=None, help="Optional Reviewer spec: cli[:model][@effort]")
    p_use.add_argument("--role", choices=("developer", "reviewer"), default=None)
    p_use.add_argument("--json", action="store_true")
    subparsers["use"] = p_use

    p_swap = sub.add_parser("swap", help="Swap Developer and Reviewer CLIs/models")
    p_swap.add_argument("--json", action="store_true")
    subparsers["swap"] = p_swap

    p_conf = sub.add_parser("configure")
    p_conf.add_argument("--role", choices=("developer", "reviewer", "both"), default=None)
    p_conf.add_argument("--cli", default=None)
    p_conf.add_argument("--model", default=None)
    p_conf.add_argument("--effort", default=None)
    p_conf.add_argument("--executable", default=None)
    p_conf.add_argument("--manual", action="store_true")
    p_conf.add_argument("--json", action="store_true")
    subparsers["configure"] = p_conf

    p_models = sub.add_parser(
        "models", help="Show installed CLIs, auth status, and accessible models"
    )
    p_models.add_argument("--provider", default=None)
    p_models.add_argument("--refresh", action="store_true")
    p_models.add_argument("--json", action="store_true")
    subparsers["models"] = p_models

    p_status = sub.add_parser("status", help="Show global & project A2A status")
    p_status.add_argument("--workdir", type=Path, default=Path("."))
    p_status.add_argument("--json", action="store_true")
    subparsers["status"] = p_status

    p_proj = sub.add_parser("project", help="Toggle or inspect per-project A2A mode")
    p_proj.add_argument("action", choices=("on", "off", "status"))
    p_proj.add_argument("--workdir", type=Path, default=Path("."))
    p_proj.add_argument("--json", action="store_true")
    subparsers["project"] = p_proj

    p_cfg = sub.add_parser("config", help="View or interactively edit .workflow/config.json")
    p_cfg.add_argument(
        "action",
        nargs="?",
        choices=("show", "edit", "get", "set", "reset"),
        default=None,
    )
    p_cfg.add_argument("key", nargs="?")
    p_cfg.add_argument("value", nargs="?")
    p_cfg.add_argument("--workdir", type=Path, default=Path("."))
    p_cfg.add_argument("--json", action="store_true")
    subparsers["config"] = p_cfg

    p_dev = sub.add_parser(
        "dev",
        help="Launch interactive Developer CLI with selected model (or --headless loop)",
    )
    p_dev.add_argument("prompt", nargs="?", default=None)
    p_dev.add_argument("--requirement", type=Path, default=None)
    p_dev.add_argument("--workdir", type=Path, default=Path("."))
    p_dev.add_argument("--max-iterations", type=int, default=0)
    p_dev.add_argument("--timeout", type=int, default=300)
    p_dev.add_argument("--headless", action="store_true")
    p_dev.add_argument("--resume", action="store_true", help="Resume interrupted checkpoint directly")
    p_dev.add_argument("--in-pane", action="store_true", help=argparse.SUPPRESS)
    subparsers["dev"] = p_dev

    p_stop = sub.add_parser("stop", help="Stop active review/loop cleanly & save resume checkpoint")
    p_stop.add_argument("--workdir", type=Path, default=Path("."))
    p_stop.add_argument("--off", action="store_true", help="Also turn global A2A OFF")
    p_stop.add_argument("--json", action="store_true")
    subparsers["stop"] = p_stop

    p_res = sub.add_parser("resume", help="Resume an interrupted A2A session from checkpoint")
    p_res.add_argument("--workdir", type=Path, default=Path("."))
    p_res.add_argument("--max-iterations", type=int, default=0)
    p_res.add_argument("--timeout", type=int, default=300)
    p_res.add_argument("--headless", action="store_true")
    p_res.add_argument("--in-pane", action="store_true", help=argparse.SUPPRESS)
    subparsers["resume"] = p_res

    p_rep = sub.add_parser("report", help="Print the latest or archived audit report")
    p_rep.add_argument("--workdir", type=Path, default=Path("."))
    p_rep.add_argument("--iter", type=int, default=None, dest="iteration")
    p_rep.add_argument("--json", action="store_true")
    subparsers["report"] = p_rep

    p_clean = sub.add_parser("clean", help="Clean stale .workflow/ signal files")
    p_clean.add_argument("--workdir", type=Path, default=Path("."))
    p_clean.add_argument("--all", action="store_true", help="Also clear history & snapshot cache")
    subparsers["clean"] = p_clean

    p_reset = sub.add_parser(
        "reset",
        help="Stop active work and clear .workflow/ state, audits & tests to start fresh",
    )
    p_reset.add_argument("--workdir", type=Path, default=Path("."))
    p_reset.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    p_reset.add_argument(
        "--keep-requirement",
        action="store_true",
        help="Preserve .workflow/requirement.md",
    )
    p_reset.add_argument(
        "--drop-config",
        action="store_true",
        help="Also remove .workflow/config.json",
    )
    p_reset.add_argument("--json", action="store_true")
    subparsers["reset"] = p_reset

    p_logs = sub.add_parser("logs", help="View or clear A2A runtime logs")
    p_logs.add_argument("--tail", type=int, default=50)
    p_logs.add_argument("--clear", action="store_true")
    subparsers["logs"] = p_logs

    p_doc = sub.add_parser("doctor", help="Diagnose A2A installation and sync drift")
    p_doc.add_argument("--source", type=Path, default=_default_source_dir())
    p_doc.add_argument("--fix", action="store_true", help="Auto-fix BOM & sync drift")
    p_doc.add_argument("--json", action="store_true")
    subparsers["doctor"] = p_doc

    p_sync = sub.add_parser("sync", help="Deploy repo scripts, .cmd shims & extension globally")
    p_sync.add_argument("--source", type=Path, default=_default_source_dir())
    subparsers["sync"] = p_sync

    p_test = sub.add_parser("test", help="Run 0-quota mocked self-tests")
    p_test.add_argument("--source", type=Path, default=_default_source_dir())
    p_test.add_argument("-v", "--verbose", action="store_true")
    subparsers["test"] = p_test

    p_theme = sub.add_parser("theme", help="Pick or list CLI color themes (independent of TUI)")
    p_theme.add_argument("name", nargs="?", default=None, help="Theme number (1-8), ID, or name")
    p_theme.add_argument("--list", action="store_true", help="Print theme table without interactive picker")
    p_theme.add_argument("--tui", action="store_true", help="Set A2A Studio TUI theme instead of CLI theme")
    p_theme.add_argument("--json", action="store_true")
    subparsers["theme"] = p_theme

    p_help = sub.add_parser("help", help="Show help for a2a or a specific command")
    p_help.add_argument("topic", nargs="?")
    subparsers["help"] = p_help

    return parser, subparsers


def _check_unknown_command(argv: list[str]) -> str | None:
    if not argv:
        return None
    first = argv[0]
    if first.startswith("-") or first in ALL_COMMANDS:
        return None
    matches = difflib.get_close_matches(first, ALL_COMMANDS, n=1, cutoff=0.55)
    if matches:
        return f"Unknown command '{first}'. Did you mean '{matches[0]}'? (Run 'a2a help' for all commands.)"
    return f"Unknown command '{first}'. Run 'a2a help' for all commands."


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or raw_argv in (["-h"], ["--help"]):
        _render_cli_home(animate=(len(raw_argv) == 0), show_all=bool(raw_argv))
        return 0

    suggestion = _check_unknown_command(raw_argv)
    if suggestion:
        from a2a_tui.cli_ui import print_error_panel

        print_error_panel("Unknown Command", suggestion, hint="Run 'a2a help' to see all commands.")
        return 2

    parser, subparsers = build_parser()
    args = parser.parse_args(raw_argv)
    if not args.cmd:
        _render_cli_home(animate=False, show_all=True)
        return 0

    if args.cmd == "help":
        topic = args.topic
        if topic and topic in subparsers:
            from a2a_tui.cli_ui import print_command_help

            print_command_help(subparsers[topic], topic)
            return 0
        if topic:
            matches = difflib.get_close_matches(topic, ALL_COMMANDS, n=1, cutoff=0.55)
            hint = f" Did you mean '{matches[0]}'?" if matches else ""
            from a2a_tui.cli_ui import print_error_panel

            print_error_panel("Unknown Help Topic", f"Unknown help topic '{topic}'.{hint}", hint="Run 'a2a help' for all commands.")
            return 2
        _render_cli_home(animate=False, show_all=True)
        return 0

    _off_allowed = frozenset(
        {"on", "off", "status", "models", "configure", "help", "doctor", "sync", "test", "theme", "clean", "reset"}
    )
    if DISABLED_FLAG.exists() and args.cmd not in _off_allowed:
        if getattr(args, "json", False):
            _emit_json(
                {
                    "error": "A2A is currently OFF. Run 'a2a on' to enable it.",
                    "global_mode": "off",
                }
            )
        else:
            from a2a_tui.cli_ui import print_error_panel

            print_error_panel(
                "A2A Mode is OFF",
                f"A2A is currently disabled, so 'a2a {args.cmd}' cannot run.",
                hint="Run 'a2a on' to enable A2A mode.",
            )
        return 1

    if args.cmd == "tui":
        from a2a_tui import launch_tui

        return launch_tui(
            args.workdir.resolve(),
            no_tui=bool(args.no_tui),
            refresh_providers=bool(args.refresh),
        )
    if args.cmd == "on":
        return turn_on(
            as_json=args.json,
            non_interactive=args.non_interactive,
            interactive=args.interactive,
        )
    if args.cmd == "off":
        return turn_off(as_json=args.json)
    if args.cmd == "setup":
        return _run_interactive_setup_wizard(
            refresh=args.refresh, enable_after=not args.no_enable
        )
    if args.cmd == "use":
        return handle_use(
            args.dev_spec,
            rev_spec=args.rev_spec,
            role=args.role,
            as_json=args.json,
        )
    if args.cmd == "swap":
        return handle_swap(as_json=args.json)
    if args.cmd == "configure":
        return handle_configure(
            args.role,
            args.cli,
            args.model,
            args.effort,
            args.executable,
            allow_manual=args.manual,
            as_json=args.json,
        )
    if args.cmd == "models":
        return handle_models(
            provider_filter=args.provider, as_json=args.json, refresh=args.refresh
        )
    if args.cmd == "status":
        return show_status(args.workdir.resolve(), as_json=args.json)
    if args.cmd == "project":
        return handle_project(args.action, args.workdir.resolve(), as_json=args.json)
    if args.cmd == "config":
        return handle_config(
            args.action,
            args.workdir.resolve(),
            key=args.key,
            value=args.value,
            as_json=args.json,
        )
    if args.cmd == "dev":
        wd = args.workdir.resolve()
        if not args.headless and not args.in_pane and _should_spawn_detached_session():
            if not _check_safe_workdir(wd):
                return 1
            spawn_args = [
                "dev",
                "--in-pane",
                "--workdir",
                str(wd),
                "--max-iterations",
                str(args.max_iterations),
                "--timeout",
                str(args.timeout),
            ]
            if args.requirement:
                spawn_args.extend(["--requirement", str(args.requirement)])
            if args.resume:
                spawn_args.append("--resume")
            if args.prompt:
                spawn_args.append(args.prompt)
            if _spawn_detached_terminal_session(spawn_args, wd):
                print(
                    "[A2A] Launched Developer session in split pane/window. "
                    "Control anytime with 'a2a stop', 'a2a resume', or 'a2a reset'."
                )
                return 0
        return handle_dev(
            args.prompt,
            args.requirement,
            wd,
            args.max_iterations,
            args.timeout,
            headless=args.headless,
            resume=args.resume,
        )
    if args.cmd == "stop":
        return handle_stop(
            args.workdir.resolve(),
            turn_off_global=args.off,
            as_json=args.json,
        )
    if args.cmd == "resume":
        wd = args.workdir.resolve()
        if not args.headless and not args.in_pane and _should_spawn_detached_session():
            if not _check_safe_workdir(wd):
                return 1
            spawn_args = [
                "resume",
                "--in-pane",
                "--workdir",
                str(wd),
                "--max-iterations",
                str(args.max_iterations),
                "--timeout",
                str(args.timeout),
            ]
            if _spawn_detached_terminal_session(spawn_args, wd):
                print(
                    "[A2A] Resumed workflow in split pane/window. "
                    "Control anytime with 'a2a stop', 'a2a resume', or 'a2a reset'."
                )
                return 0
        return handle_resume(
            wd,
            max_iterations=args.max_iterations,
            timeout=args.timeout,
            headless=args.headless,
        )
    if args.cmd == "report":
        return handle_report(
            args.workdir.resolve(), iteration=args.iteration, as_json=args.json
        )
    if args.cmd == "clean":
        return handle_clean(args.workdir.resolve(), clean_all=args.all)
    if args.cmd == "reset":
        return handle_reset(
            args.workdir.resolve(),
            yes=bool(args.yes),
            keep_requirement=bool(args.keep_requirement),
            drop_config=bool(args.drop_config),
            as_json=bool(args.json),
        )
    if args.cmd == "logs":
        return handle_logs(args.tail, args.clear)
    if args.cmd == "doctor":
        return handle_doctor(args.source.resolve(), fix=args.fix, as_json=args.json)
    if args.cmd == "sync":
        return handle_sync(args.source.resolve())
    if args.cmd == "test":
        return handle_test(args.source.resolve(), verbose=args.verbose)
    if args.cmd == "theme":
        return handle_theme(
            name=args.name,
            as_json=args.json,
            list_only=bool(args.list),
            for_tui=bool(args.tui),
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
