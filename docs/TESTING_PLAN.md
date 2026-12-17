# Testing Plan

> **Quota Rule:** All automated unit tests (`tests/`) run with `CODEX_HOOK_MOCK=1` (**0 API usage**). Run anytime via `a2a test -v` (or `python -B a2a_toggle.py test -v`).

---

## Automated Zero-Quota Test Suite (`tests/` — 67 Python tests + 9 Vitest dashboard tests)

| Area | Test File | Coverage | Status |
| :--- | :--- | :--- | :--- |
| **Adapters & Cache** | `tests/test_providers.py` | Model catalog parsing (`agy`, `codex`, `gemini`, `kilo`, `minimax`), auth failures, uninstalled CLIs, effort validation, 24h/5m discovery cache, `resolve_model_query`, `CodexAdapter` `-s workspace-write` dev/resume flags, `STRICT_DEVELOPER_INSTRUCTIONS` role guard | **Automated & Passing** |
| **Core Coordinator** | `tests/test_coordinator.py` | Atomic UTF-8 (no BOM) writes, `ast.parse` + JSON preflight, SHA-256 snapshots (added/modified/deleted), external tamper-resistant backup/restore, `skipped` test math + `test_command` host verification, `run_cli` timeout/tree kill, zero-change loop guard, strict audit/config validation | **Automated & Passing** |
| **Hooks & IPC** | `tests/test_hooks_and_ipc.py` | T1–T4 handoff, scoped `.review_done_<id>.json` concurrent IPC, same-provider `codex->codex` isolation, `codex_turn_done.py` JSON capture, Copilot/Gemini/MiniMax/Kilo hook sync & pre-turn context injection, empty/unchanged workspace gate, fail-closed `.final_approved`, error non-fallback | **Automated & Passing** |
| **CLI (`a2a`)** | `tests/test_cli.py` | `help`, typo suggestion, `on`/`off`/`status --json`, fast `on`, `setup`, `use`, `swap`, `_fuzzy_score`, `dev`, `stop` PID tree termination, `resume` (`--headless` + interactive) checkpoints, `models`, `config`, `project`, `report`, `clean --all`, `logs`, `doctor`, removed-command rejection | **Automated & Passing** |
| **Studio TUI (`a2a tui`)** | `tests/test_tui.py` | `WorkspaceSnapshot`, `LogTailer`, `--no-tui` / missing Textual plain fallback, `NO_COLOR`/`A2A_ASCII`, responsive breakpoints, Role Picker, Setup Wizard, `ThemePickerModal`, headless subprocess log streaming | **Automated & Passing** |
| **Extension & Status Bar** | `tests/test_extension_bridge.py` | Dashboard/TUI theme independence, CSP/nonce/asset checks, Webview message contracts, Status Bar theme-sync/animations/tooltip checks, `sync_pairs` manifest validation | **Automated & Passing** |
| **Command Center UI** | `vscode_extension/dashboard/src/App.test.tsx` | React + Vite Command Center rendering, 8 Quiet Luxury themes + persistence, config edits (`max_iterations`, `reviewer_profile`), role saves, orchestration actions (`npm test`) | **Automated & Passing** |

Run locally:

```powershell
python -B a2a_toggle.py test -v
node --check vscode_extension/extension.js
npm --prefix vscode_extension/dashboard test
```

---

## Live Verification Scope & Manual Checks

- **Live Verified CLIs:** `agy`, `codex`, `copilot`, `minimax` (`mcode`), `gemini`, `kilocode` (`kilo`).
- **Mocked Only:** `claude` (binary not installed on this machine) and live VS Code Electron host window / `msvcrt` raw console keystrokes. (React dashboard DOM interactions are tested via Vitest/Testing Library + live Chromium checks, and extension Status Bar logic via mocked `vscode` Node harness.)
- **Manual VS Code Smoke Check:**
  1. Run **Developer: Reload Window** in VS Code after `a2a sync`.
  2. Pick any Dev + Reviewer (`a2a setup` or `a2a use minimax kilo`), then run `a2a dev` in a test workspace.
  3. Confirm Developer creates `.workflow/requirement.md` and code only (no tests/manual runs), Reviewer auto-splits in Right pane, loops on rejection, and notifies Developer on `approved`.
