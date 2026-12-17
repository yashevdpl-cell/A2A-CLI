# A2A CLI (Multi-CLI Developer + Reviewer & Tester)

A dynamic, multi-CLI, multi-model **Developer–Reviewer–Tester orchestration system** that works **inside VS Code split terminals OR any standalone terminal** (Windows Terminal split-panes, PowerShell, tmux, JetBrains, Cursor, Windsurf, and `a2a tui`), across any project folder on your machine.

Supports **7 built-in CLIs** (**Agy**, **Codex**, **Copilot CLI**, **MiniMax (`mcode`)**, **Gemini CLI**, **Kilo Code (`kilo`)**, **Claude Code**) plus custom CLIs via `~/.gemini/config/custom_providers.json`, with cached auth/model discovery, an interactive fuzzy picker, 1-line role switching, an interactive Textual TUI (`a2a tui`), themeable Rich CLI output (`a2a theme`), and a React/Vite VS Code Command Center Dashboard.

```text
+-------------------------------------------------------------------+
|                     VS Code Integrated Terminal                   |
+---------------------------------+---------------------------------+
|   LEFT PANE: Developer CLI      |  RIGHT PANE: Reviewer CLI       |
|   (any configured CLI + model)  |  (native TUI or codex-watch)    |
|                                 |                                 |
| - Receives your coding prompt   | - Splits automatically on stop  |
| - Writes .workflow/requirement.md| - Audits vs requirement.md     |
| - Writes ONLY app source code   | - Writes tests in               |
| - NEVER writes or runs tests    |   .workflow/generated_tests/    |
|   or manual CLI smoke checks    | - Runs tests & writes audit.md  |
| - Loops fixes until APPROVED    | - Source protected by SHA-256   |
+---------------------------------+---------------------------------+
```

---

## Core Principles

1. **Everything Inside VS Code:** Automatically opens and reuses split Reviewer panes inside your active VS Code window—never external popup windows.
2. **Strict Role Separation:**
   - **Developer CLI:** Creates `.workflow/requirement.md`, writes/fixes application source code only, and **never** generates test files, runs tests, or performs manual CLI verification runs.
   - **Reviewer CLI:** Independently audits code against `.workflow/requirement.md`, creates tests **only** under `.workflow/generated_tests/`, executes tests with validated evidence (`command`, `exit_code`, `passed + failed + skipped == executed`, plus optional host `test_command`), and cannot alter source files (protected via external backups under `~/.gemini/config/review_backups/` and crash-safe SHA-256 restore).
3. **Any Developer -> Any Reviewer Loop:** Sync hooks (`agy`, `codex`, `copilot`, `gemini`, `kilocode`, `claude`) and fast async handoff (`minimax`, respecting its 10s Stop hook cap) loop automatically without `/exit` until `approved`.
4. **Unlimited Dynamic Iterations:** `max_iterations = 0` by default (unlimited until approved or user clarification is needed).
5. **Fast & Quota-Safe:** 24h healthy / 5m negative provider cache makes `a2a on` instant (`~300 ms`), 0-quota `ast.parse` / JSON preflight checks catch syntax errors before calling Reviewers, and `CODEX_HOOK_MOCK=1` runs tests with zero API usage.

---

## Quick Start

```powershell
# 1. Deploy scripts, .cmd shims, active hooks, and VS Code extension globally
python -B a2a_toggle.py sync

# 2. Verify installation health
a2a doctor --source C:\Users\Yash-Nanda\Downloads\a2a_cli

# 3. Interactive fuzzy CLI & model setup (or first-time `a2a on`)
a2a setup

# 4. Enable A2A immediately anytime (<0.3s using saved config)
a2a on

# 5. Quick-switch CLIs/models in 1 line or swap roles
a2a use minimax kilo
a2a use codex:luna@low agy:hydrogen-medium
a2a swap

# 6. Start coding in any project folder
a2a dev
```

Optional editable package install:

```powershell
pip install -e . --no-build-isolation
```

---

## CLI Command Reference (`a2a` v0.2.0)

| Command | Description |
| :--- | :--- |
| `a2a tui [--no-tui]` | Launch full-screen **A2A Studio** Textual TUI (`--no-tui` prints plain summary) |
| `a2a on` / `a2a off` | Enable immediately using saved config (`-i` opens wizard; `--json` for scripts) or disable globally |
| `a2a setup [--refresh]` | Interactive live arrow/fuzzy picker for Developer & Reviewer CLIs, models, and reasoning effort |
| `a2a use <dev> [rev]` | Quick 1-line switch using `cli[:model][@effort]` (aliases: `kilo`, `mcode`, `mm`; supports unique substring model match) |
| `a2a swap` | Swap Developer and Reviewer CLIs + models |
| `a2a dev [prompt]` | Launch interactive Developer CLI TUI (`--resume` or auto-resume prompt when interrupted) with strict Developer rules enforced |
| `a2a stop [--off] [--json]` | Kill active CLI process trees, unblock waiting hooks, and save a resumable checkpoint |
| `a2a resume [--headless]` | Resume from the exact stopped Developer or Reviewer side (`session_state.json` + file diffs) |
| `a2a reset [--yes] [--json]` | Clear `.workflow/` runtime state/artifacts (preserving `config.json`) to start fresh |
| `a2a models [--provider <id>] [--refresh]` | Show installed CLIs, auth status, and accessible models |
| `a2a status` | Show global mode, active Developer/Reviewer CLIs & models, bridge, watcher, and project status |
| `a2a project <on \| off \| status>` | Toggle or inspect per-project opt-out (`.workflow/.a2a_disabled`) |
| `a2a config [show \| edit \| get \| set \| reset]` | View or interactively edit `.workflow/config.json` (arrow-key fuzzy presets & toggles) |
| `a2a theme [name] [--list] [--tui]` | Interactive theme picker (8 dark/light themes) for standard CLI (`--tui` sets Studio TUI theme) |
| `a2a report [--iter N] [--json]` | Print latest `.workflow/audit.md` or archived iteration report |
| `a2a clean [--all]` | Remove stale `.workflow/` signal files (`--all` also clears history/cache) |
| `a2a logs [--tail N] [--clear]` | View or clear rotating runtime logs (`~/.gemini/config/logs/a2a.log`) |
| `a2a doctor [--fix] [--json]` | Check binaries, BOM-free hook configs, bridge health, and sync drift |
| `a2a sync` | Deploy scripts, TUI modules, VS Code extension, `.cmd` shims, and refresh active CLI hooks/plugins |
| `a2a test [-v]` | Run the 0-quota mocked `unittest` suite (`tests/`) |
| `a2a help [command]` / `a2a --version` | Show command help or CLI version |

> **Global OFF Guard:** When global A2A is disabled (`a2a off`), operational commands (`tui`, `dev`, `setup`, `use`, `swap`, `models`, `project`, `config`, `stop`, `resume`, `report`, `clean`, `logs`, `configure`) are blocked until you run `a2a on`; only `on`, `off`, `status`, `reset`, `help`, `doctor`, `sync`, `test`, and `theme` remain unlocked.

---

## Project Layout

```text
a2a_cli/
├── README.md                  # Quick start, CLI reference & repo layout
├── pyproject.toml             # Python >= 3.11 packaging & script entry points
├── .gitignore                 # Ignores __pycache__, .workflow/, build artifacts
├── .vscode/
│   └── tasks.json             # `Start A2A Split Terminals` compound VS Code task (`a2a dev` + `codex-watch`)
├── cli/                       # Terminal CLI, hooks, coordinator & Studio TUI
│   ├── providers.py           # Extensible CLI adapters (Agy, Codex, Copilot, MiniMax, Gemini, Kilo, Claude, custom)
│   ├── a2a_toggle.py          # `a2a` management CLI, fuzzy picker, hook sync & interactive dev launcher
│   ├── coordinator.py         # Shared schema, preflight, SHA-256 integrity, audit/config validation & headless loop
│   ├── codex_stop_review.py   # Universal Stop & pre-turn hook handler across all supported CLI protocols
│   ├── codex_watcher.py       # Standalone Right-pane `codex-watch` runner
│   ├── codex_turn_done.py     # Global Codex Stop hook wrapper for interactive bridge mode
│   └── a2a_tui/
│       ├── __init__.py        # `launch_tui()` entry point with plain fallback when Textual is absent
│       ├── app.py             # Main Textual `A2ATuiApp` Studio workspace
│       ├── backend.py         # Workspace/provider snapshot facade & incremental log tailer
│       ├── cli_ui.py          # Rich/themed CLI landing banner, help, tables, and prompts
│       ├── screens.py         # Interactive modals (role picker, wizard, config editor, 8-theme switcher)
│       ├── themes.py          # 8 independent CLI + Studio TUI color palettes & Rich helpers
│       ├── tui.tcss           # Responsive single-screen Textual stylesheet
│       └── widgets.py         # Header banner, pipeline bar, agent/integrity cards & audit tables
├── vscode_extension/
│   ├── README.md              # VS Code extension guide
│   ├── package.json           # `a2a-codex-bridge` v0.2.0 manifest
│   ├── extension.js           # Theme-synced animated status bar, Webview host, split-pane launcher & async delivery
│   ├── assets/                # Extension icon & README banner images
│   ├── media/                 # Pre-built production dashboard bundle (`dashboard.js`, `dashboard.css`)
│   └── dashboard/             # React + TypeScript + Vite Command Center source + Vitest (`8` Quiet Luxury themes)
├── tests/
│   ├── test_providers.py      # Adapter parsing, caching, auth/model/effort validation & Developer-rule tests
│   ├── test_coordinator.py    # Unit tests for atomic IPC, preflight, SHA-256 snapshots, validation & gating
│   ├── test_hooks_and_ipc.py  # Mocked T1–T4 handoff, request_id, empty-workspace gate, pre-turn context & ack guard tests
│   ├── test_cli.py            # CLI tests (fast `on`, `setup`, `use`, `swap`, `dev`, `stop`, `resume`, `models`, `doctor`)
│   ├── test_tui.py            # Backend snapshot, plain fallback & Textual pilot modal/navigation tests
│   └── test_extension_bridge.py # Extension CSP, message contracts, theme isolation & status-bar sync tests
└── docs/
    ├── ARCHITECTURE.md        # System diagram & global vs. per-project layout
    ├── HOW_IT_WORKS.md        # Walkthrough & signal file reference
    ├── REQUIREMENTS.md        # Functional & non-functional requirements
    ├── DECISIONS.md           # Key design decisions & rationale
    └── TESTING_PLAN.md        # Mocked test coverage & live smoke-test checklist
```

---

## Runtime Requirements
- **Python:** `>= 3.11` (core orchestration uses stdlib only; optional `textual>=4.0` and `rich>=13.0` via `pip install -e ".[tui]"` enable the full-screen `a2a tui` Studio and rich CLI visuals, with automatic plain fallback)
- **VS Code Extension:** `local.a2a-codex-bridge` (`0.2.0`) with pre-built assets in `vscode_extension/media/` (`Node.js` required only if rebuilding `vscode_extension/dashboard/`)
- **Supported CLIs:** `agy`, `codex`, `copilot`, `mcode` (MiniMax), `gemini`, `kilo`/`kilocode`, `claude`, plus custom CLIs
