<p align="center">
  <img src="https://raw.githubusercontent.com/yashevdpl-cell/A2A-CLI/main/vscode_extension/assets/banner.png" alt="A2A Multi-CLI Orchestrator" width="100%" />
</p>

<h1 align="center">A2A Multi-CLI Orchestrator</h1>

<p align="center">
  <strong>Autonomous Developer + Reviewer &amp; Tester Split-Terminal Workflow Inside VS Code</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/VS%20Code-%5E1.80.0-007ACC?style=for-the-badge&logo=visualstudiocode&logoColor=white" alt="VS Code ^1.80.0" />
  <img src="https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python >= 3.11" />
  <img src="https://img.shields.io/badge/CLIs-7%20Supported-10B981?style=for-the-badge" alt="7 Supported CLIs" />
  <img src="https://img.shields.io/badge/Themes-8%20Quiet%20Luxury-8B5CF6?style=for-the-badge" alt="8 Quiet Luxury Themes" />
  <img src="https://img.shields.io/badge/License-MIT-F59E0B?style=for-the-badge" alt="MIT License" />
</p>

---

Pair **any** AI coding CLI as **Developer** with **any** other CLI as **Reviewer & Tester** in live side-by-side VS Code terminals. When the Developer finishes a coding turn, A2A automatically splits a Reviewer pane, audits against `.workflow/requirement.md`, writes & executes real tests, guards your source files with SHA-256, and loops until approved.

```text
  ╭───────────────────────────────────────────────────────────────────────────────────╮
  │  ◆ A2A STUDIO  ·  MULTI-CLI SPLIT-TERMINAL ORCHESTRATOR  ·  v0.2.14               │
  ├───────────────────────────────────────────────────────────────────────────────────┤
  │                                                                                   │
  │   ┌─────────────────────────┐    Request IPC     ┌─────────────────────────┐      │
  │   │   LEFT: DEVELOPER PANE  │ ═════════════════▸ │  RIGHT: REVIEWER PANE   │      │
  │   │   Interactive Native    │   .review_request  │  Interactive Native     │      │
  │   │   AI Coding Session     │ ◂═════════════════ │  Auditor & Test Runner  │      │
  │   └─────────────────────────┘   Fixes / Verdict  └─────────────────────────┘      │
  │              │                                                │                   │
  │              ▼                                                ▼                   │
  │     Writes Code & Spec                              SHA-256 Source Guard +        │
  │   (.workflow/requirement.md)                     Real Tests (.workflow/audit.md)  │
  ╰───────────────────────────────────────────────────────────────────────────────────╯
```

---

## Zero-Setup Quick Start

1. **Install the extension** (`a2a-orchestrator.a2a-multi-cli` or `.vsix` via **Extensions → Install from VSIX...**).
2. **Have at least one supported AI CLI** (`agy`, `codex`, `claude`, `copilot`, `gemini`, `mcode`, `kilo`) installed. CLI/model discovery and Dashboard configuration work out-of-the-box without Python (`bash`/`zsh` on macOS/Linux, Registry/`where.exe` on Windows); **Python `>= 3.11`** powers the `a2a` CLI and hook orchestration loop.
3. **Reload VS Code** — on first activation, the extension **automatically**:
   - Deploys the bundled A2A runtime & hooks to `~/.gemini/config/hooks/`.
   - Detects your installed CLIs and configures your initial Developer + Reviewer pair.
   - Arms native CLI hooks and activates the bottom-right **A2A Status Bar**.
4. Click **A2A** in the Status Bar (or press `Ctrl+Alt+A D` / `Cmd+Alt+A D`) to open the **Control Dashboard**, or run **`A2A: Start Multi-CLI Dev Session`**.

---

## Supported AI CLIs (Mix & Match Freely)

Swap Developer and Reviewer roles or models in one click from the **Control Dashboard** or `a2a` CLI.

| Provider CLI | Developer | Reviewer | Turn Detection & Handoff | Native Launch Command |
| :--- | :---: | :---: | :--- | :--- |
| **Agy** | `✓` | `✓` | Native Stop hook (`hooks.json`) | `agy --mode auto` |
| **Codex** | `✓` | `✓` | Native `codex_turn_done.py` Stop hook | `codex` |
| **Claude Code** | `✓` | `✓` | Native `settings.json` Stop hook | `claude` |
| **Copilot CLI** | `✓` | `✓` | Hook + session transcript monitor | `copilot --allow-all-tools` |
| **Gemini CLI** | `✓` | `✓` | Async `AfterAgent` hook + Right pane status | `gemini --approval-mode yolo` |
| **MiniMax (`mcode`)** | `✓` | `✓` | Live PTY prompt + async hook handoff | `mcode` |
| **Kilo Code** | `✓` | `✓` | `session.idle` plugin (`a2a_review.js`) | `kilo --auto` |

> Also supports custom CLIs via `~/.gemini/config/custom_providers.json`.

---

## Control Dashboard & 8 Quiet Luxury Themes

Open **`A2A: Open Control Dashboard`** (`Ctrl+Alt+A D` / `Cmd+Alt+A D`) for a synchronized **React + TypeScript** Command Center inside VS Code:

- **Single-Screen Bento Layout** — Responsive across wide, split, and narrow editor panels with animated `Developer → Reviewer → Tests → Verdict` stage connectors.
- **Live Model & Effort Pickers** — Probe installed CLIs, switch models or reasoning effort on the fly, or enter a manual model ID override.
- **Live Audit & Config Editor** — Inspect expandable review issues, test evidence, and edit `.workflow/config.json` presets without leaving VS Code.
- **8 Synchronized Themes** — Switch live between **Obsidian Carbon**, **Abyssal Midnight**, **Velvet Bordeaux**, **Electric Violet**, **Terminal Cyan**, **Obsidian Titanium**, **Midnight Ice**, and **Eclipse Gold** — synced directly with your VS Code Status Bar.

---

## Autonomous Workflow Lifecycle

```text
  ╭────────╮     Starts CLI     ╭──────────────────╮   Hook / Event    ╭────────────────╮
  │  IDLE  │ ─────────────────▸ │ DEVELOPER_ACTIVE │ ────────────────▸ │ REVIEW_PENDING │
  ╰────────╯                    ╰──────────────────╯                   ╰────────────────╯
       ▲                                  ▲                                     │
       │                                  │ Fixes Sent                          │ Splits / Reuses
       │ Approved                         │ (with audit_report.json)            ▼
  ╭──────────╮                   ╭───────────────────╮   Issues Found  ╭─────────────────╮
  │ APPROVED │ ◂──────────────── │ CHANGES_REQUESTED │ ◂────────────── │ REVIEWER_ACTIVE │
  ╰──────────╯   All Tests Pass  ╰───────────────────╯                 ╰─────────────────╯
       │
       └─ Interrupt / Close Tab ──▸ [INTERRUPTED Checkpoint Saved] ──▸ `a2a resume`
```

- **Strict Role Separation:** Developer writes application code & `.workflow/requirement.md`; Reviewer audits & writes tests only under `.workflow/generated_tests/`.
- **SHA-256 Source Guard:** Coordinator snapshots workspace files before review and blocks approval if a Reviewer modifies application source files.
- **Verified Test Evidence:** Approvals require real test execution (`command`, `exit_code == 0`, `passed > 0`, `failed == 0`).
- **Checkpoint & Exact Resume:** Interrupt anytime or close a tab safely; resume from the exact Developer or Reviewer step with `A2A: Resume Workflow from Checkpoint`.

---

## Status Bar & Shortcuts

| Shortcut (Win/Linux) | Shortcut (macOS) | Command | Description |
| :--- | :--- | :--- | :--- |
| `Ctrl+Alt+A D` | `Cmd+Alt+A D` | **A2A: Open Control Dashboard** | Open the live Webview Control Dashboard |
| `Ctrl+Alt+A M` | `Cmd+Alt+A M` | **A2A: Quick Control Menu** | QuickPick palette for instant switching & toggles |
| `Ctrl+Alt+A T` | `Cmd+Alt+A T` | **A2A: Toggle Global Mode (ON/OFF)** | Toggle global A2A orchestration hooks |
| `Ctrl+Alt+A R` | `Cmd+Alt+A R` | **A2A: Resume Workflow from Checkpoint** | Resume from exact stopped Dev/Reviewer checkpoint |
| `Ctrl+Alt+A X` | `Cmd+Alt+A X` | **A2A: Stop Active Workflow** | Stop active workflow and save checkpoint |
| — | — | **A2A: Start Multi-CLI Dev Session** | Launch interactive Developer session in VS Code |
| — | — | **A2A: Refresh CLI & Model Catalog** | Re-probe installed CLIs, auth, and models |
| — | — | **A2A: Open Latest Audit Report** | Open `.workflow/audit.md` directly in editor |

### Status Bar Indicators (Bottom-Right)

| Badge | State | Action |
| :--- | :--- | :--- |
| **`$(layers) A2A · <dev> ⇄ <rev>`** | Armed & ready | Click opens Control Dashboard |
| **`$(loading~spin) A2A · <dev> › <rev> · Coding #N`** | Developer coding (`DEVELOPER_ACTIVE`) | Animated turn indicator |
| **`$(sync~spin) A2A · <dev> › <rev> · Review #N`** | Reviewer auditing (`REVIEWER_ACTIVE`) | Animated review indicator |
| **`$(git-pull-request) A2A · <dev> ⇄ <rev> · Fixes #N`** | Issues returned (`CHANGES_REQUESTED`) | Fix iteration highlighted |
| **`$(pass-filled) A2A · <dev> ⇄ <rev> · Approved`** | Approved (`APPROVED`) | All tests passed |
| **`$(debug-pause) A2A · <dev> ⇄ <rev> · Paused`** | Interrupted checkpoint | Ready to resume |
| **`$(circle-slash) A2A · OFF`** | Global A2A disabled | Click to re-enable |

---

## Companion `a2a` Terminal & Studio TUI

The extension also deploys the `a2a` CLI shim so you can control workflows from any terminal:

| Command | Purpose |
| :--- | :--- |
| `a2a tui` | Launch full-screen **A2A Studio** TUI (`Ctrl+T` opens 8-theme picker) |
| `a2a on` / `a2a off` | Enable or disable global A2A orchestration |
| `a2a use <dev> [rev]` | Switch Developer & Reviewer CLIs/models in one line |
| `a2a swap` | Swap Developer and Reviewer CLIs + models |
| `a2a dev` / `a2a resume` / `a2a reset` | Start coding, resume checkpoint, or reset `.workflow/` state |
| `a2a doctor` | Verify Python, CLI binaries, BOM hygiene, and hook health |

---

<details>
<summary><strong>Fail-Safe Architecture &amp; <code>.workflow/</code> Runtime Signals</strong></summary>

- `requirement.md` — Living specification maintained by the Developer CLI.
- `session_state.json` — Explicit workflow lifecycle state (`IDLE`, `DEVELOPER_ACTIVE`, `REVIEW_PENDING`, `CHANGES_REQUESTED`, `APPROVED`, `INTERRUPTED`).
- `.review_pending` & `.review_done_<id>.json` — UUID-correlated IPC markers preventing stale signals across iterations and concurrent VS Code windows.
- `audit.md` & `audit_report.json` — Human-readable report and validated JSON verdict with test evidence.
- **Orphan & Tab-Close Recovery:** Closing a Reviewer terminal mid-run writes an explicit error `.review_done_<id>.json` + `INTERRUPTED` checkpoint (`failPendingReview`), while stale `.claimed.<pid>` locks from dead processes are cleaned up automatically.

</details>
