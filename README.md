<p align="center">
  <img src="vscode_extension/assets/banner.png" alt="A2A Multi-CLI Orchestrator" width="100%" />
</p>

<h1 align="center">A2A Multi-CLI Orchestrator</h1>

<p align="center">
  <strong>Autonomous Multi-CLI Developer + Reviewer &amp; Tester Orchestration Inside VS Code &amp; Terminal</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/VS%20Code-a2a--orchestrator.a2a--multi--cli-007ACC?style=for-the-badge&logo=visualstudiocode&logoColor=white" alt="VS Code Extension" />
  <img src="https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python >= 3.11" />
  <img src="https://img.shields.io/badge/CLIs-7%20Supported-10B981?style=for-the-badge" alt="7 Supported CLIs" />
  <img src="https://img.shields.io/badge/Themes-8%20Quiet%20Luxury-8B5CF6?style=for-the-badge" alt="8 Quiet Luxury Themes" />
  <img src="https://img.shields.io/badge/License-MIT-F59E0B?style=for-the-badge" alt="MIT License" />
</p>

---

Pair **any** supported AI coding CLI as **Developer** with **any** other CLI as **Reviewer & Tester** in live side-by-side VS Code terminals or standalone terminals (`a2a tui`). When the Developer finishes a coding turn, A2A automatically splits a Reviewer pane, audits against `.workflow/requirement.md`, writes & executes real tests, protects source files with SHA-256, and loops until approved.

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

## Quick Start

### Option 1: Zero-Setup VS Code Extension (Recommended)
1. Install **`A2A Multi-CLI Studio`** (`a2a-orchestrator.a2a-multi-cli`) from VS Code Marketplace, or install `vscode_extension/a2a-multi-cli-0.2.11.vsix` (**Extensions → `...` → Install from VSIX...**).
2. Install at least one supported AI CLI (`agy`, `codex`, `claude`, `copilot`, `gemini`, `mcode`, `kilo`). CLI/model discovery and Dashboard configuration run natively in Node.js (using login-shell `bash`/`zsh` on macOS/Linux and Registry/`where.exe` on Windows); **Python `>= 3.11`** is used for the `a2a` CLI and hook orchestration loop.
3. Reload VS Code — the extension **automatically** deploys the bundled Python runtime to `~/.gemini/config/hooks/`, detects your installed CLIs, and arms native hooks.
4. Click **A2A** in the bottom-right status bar (`Ctrl+Alt+A D` / `Cmd+Alt+A D`) to open the **Control Dashboard**.

### Option 2: From Source (Contributors / CLI-First)
```powershell
# 1. Deploy scripts, shims, active hooks, and VS Code extension globally
python -B cli/a2a_toggle.py sync

# 2. Verify installation health
a2a doctor

# 3. Interactive fuzzy CLI & model setup (or quick-switch in 1 line)
a2a setup
a2a use claude codex
a2a use codex:luna@low agy:hydrogen-medium

# 4. Start coding in any project folder
a2a dev
```

Optional editable package install (adds `textual` + `rich` for full-screen `a2a tui`):
```powershell
pip install -e ".[tui]" --no-build-isolation
```

---

## Supported AI CLIs

Supports **7 built-in CLIs** plus custom CLIs via `~/.gemini/config/custom_providers.json`, with cached auth/model discovery, interactive fuzzy pickers, 1-line role switching, an interactive Textual TUI (`a2a tui`), and a React/TypeScript VS Code Control Dashboard (`8` Quiet Luxury themes).

| Provider CLI | Developer | Reviewer | Turn Detection & Handoff | Native Launch Command |
| :--- | :---: | :---: | :--- | :--- |
| **Agy** | `✓` | `✓` | Native Stop hook (`hooks.json`) | `agy --mode auto` |
| **Codex** | `✓` | `✓` | Native `codex_turn_done.py` Stop hook | `codex` |
| **Claude Code** | `✓` | `✓` | Native `settings.json` Stop hook | `claude` |
| **Copilot CLI** | `✓` | `✓` | Hook + session transcript monitor | `copilot --allow-all-tools` |
| **Gemini CLI** | `✓` | `✓` | Async `AfterAgent` hook + Right pane status | `gemini --approval-mode yolo` |
| **MiniMax (`mcode`)** | `✓` | `✓` | Live PTY prompt + async hook handoff | `mcode` |
| **Kilo Code** | `✓` | `✓` | `session.idle` plugin (`a2a_review.js`) | `kilo --auto` |

---

## Core Principles

1. **Everything Inside VS Code:** Automatically opens and reuses split Reviewer panes inside your active VS Code window—never external popup windows.
2. **Strict Role Separation:**
   - **Developer CLI:** Creates `.workflow/requirement.md`, writes/fixes application source code only, and **never** generates test files, runs tests, or performs manual CLI verification runs.
   - **Reviewer CLI:** Independently audits code against `.workflow/requirement.md`, creates tests **only** under `.workflow/generated_tests/`, executes tests with validated evidence (`command`, `exit_code`, `passed + failed + skipped == executed`, plus optional host `test_command`), and cannot alter source files (protected via external backups under `~/.gemini/config/review_backups/` and crash-safe SHA-256 restore).
3. **Any Developer → Any Reviewer Loop:** Sync hooks (`agy`, `codex`, `copilot`, `gemini`, `kilocode`, `claude`) and fast async handoff (`minimax`, respecting its 10s Stop hook cap) loop automatically without `/exit` until `approved`.
4. **Unlimited Dynamic Iterations:** `max_iterations = 0` by default (unlimited until approved or user clarification is needed).
5. **Fast & Quota-Safe:** 24h healthy / 5m negative provider cache makes `a2a on` instant (`~300 ms`), 0-quota `ast.parse` / JSON preflight checks catch syntax errors before calling Reviewers, and `CODEX_HOOK_MOCK=1` runs tests with zero API usage.

---

## CLI Command Reference (`a2a` v0.2.11)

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
A2A-CLI/
├── README.md                  # Project overview, quick start & CLI reference
├── pyproject.toml             # Python >= 3.11 packaging & script entry points
├── .gitignore                 # Ignores __pycache__, .workflow/, bundled_cli/, *.vsix
├── .vscode/
│   └── tasks.json             # `Start A2A Split Terminals` compound VS Code task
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
│   ├── README.md              # VS Code Marketplace page & extension guide
│   ├── LICENSE                # MIT License
│   ├── package.json           # `a2a-orchestrator.a2a-multi-cli` v0.2.11 manifest
│   ├── cli_discovery.js       # Native Node.js CLI/model discovery & role config (zero Python dependency)
│   ├── extension.js           # Auto-sync, cross-platform bridge, theme-synced status bar & split-pane launcher
│   ├── scripts/bundle_cli.js  # Packages `cli/` into `bundled_cli/` for self-contained VSIX builds
│   ├── assets/                # Extension icon (`icon.png`) & hero banner (`banner.png`)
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
- **VS Code Extension:** `a2a-orchestrator.a2a-multi-cli` (`0.2.11`) with bundled Python CLI, native Node.js CLI/model discovery (`cli_discovery.js`), & pre-built assets in `vscode_extension/media/` (`Node.js` required only if rebuilding `vscode_extension/dashboard/` or packaging `.vsix`)
- **Supported CLIs:** `agy`, `codex`, `copilot`, `mcode` (MiniMax), `gemini`, `kilo`/`kilocode`, `claude`, plus custom CLIs
