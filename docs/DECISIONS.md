# Technical Decisions & Trade-Offs

## D-1: Split VS Code Panes Instead of External PowerShell Popups
- **Decision:** Keep all terminals inside the active VS Code window using `A2A Multi-CLI Studio`'s auto-split native Reviewer terminal tabs (or standalone `codex-watch`), reusing the Reviewer pane across iterations.

## D-2: Multi-Terminal Reviewer Auto-Popup Outside VS Code
- **Decision:** In VS Code, `A2A Multi-CLI Studio` splits/reuses an integrated Reviewer tab; if a manual `codex-watch` pane is running, hooks delegate to it. When running in **any external terminal** (Windows Terminal, plain PowerShell, Cursor, Windsurf, JetBrains, `tmux`, macOS/Linux) with VS Code Bridge offline, `codex_stop_review.py` automatically launches `codex_watcher.py --interactive-pane` (`wt -w 0 split-pane -V`, `tmux split-window -h`, or native console window) running the real interactive Reviewer CLI (bypassable via `A2A_NO_POPUP=1`).

## D-3: Strict Developer vs. Reviewer Split
- **Decision:** Developer CLIs receive `STRICT_DEVELOPER_INSTRUCTIONS` (via native rules, `--append-system-prompt`, `BeforeAgent`/`userPromptSubmitted` hooks, or Kilo's `experimental.chat.system.transform` plugin, disabled whenever `.review_pending` exists) restricting them to `.workflow/requirement.md` and application code only—never test files and never manual/unit execution.
- **Decision:** Reviewers write generated tests **only** under `.workflow/generated_tests/` and run tests themselves. Pre/post backups and snapshots live outside the repo under `~/.gemini/config/review_backups/`, validate against local `.workflow/.pre_review_snapshot.json` tampering, and automatically restore any unauthorized application source edits even on crashes/timeouts.

## D-4: Sync Hook vs. Async Handoff
- **Decision:** CLIs supporting long-running Stop hooks (`agy`, `codex`, `copilot`, `gemini`, `kilocode`, `claude`) wait synchronously (`sync_hook`). CLIs with short hook caps (`minimax` 10s limit) dispatch `--async-handoff` in `<1s`, and VS Code injects `changes_requested`, `needs_user_input`, or `approved` back into the live Developer terminal (protected by `.final_approved` snapshot checks against infinite post-approval loops).

## D-5: Scoped IPC, File Locking, Fail-Closed Approvals & Strict Validation
- **Decision:** All IPC writes swap atomically via `os.replace()` (`fs.renameSync()` in JS) under `workflow_lock()`. Completion writes request-scoped `.review_done_<request_id>.json` (plus `.review_done.json`) so concurrent runs never steal signals, failed reviews never fall back to stale approved reports, `.final_approved` fails closed unless its SHA-256 `snapshot` matches, dead-PID `.claimed.<pid>` requests recover after 15s, and every approval enforces `passed + failed + skipped == executed`, `exit_code == 0`, and optional host `test_command` verification.

## D-6: 24h Provider Cache, Zero-Dep Fuzzy Picker & `ast.parse()` Preflight
- **Decision:** Keep zero third-party Python dependencies. Cache healthy/unverified provider probes for 24h (5m negative cache) so `a2a on` completes in ~300ms, provide an interactive Windows `msvcrt` + ANSI fuzzy picker in `a2a setup`, and run `ast.parse()`/`json.loads()` locally before calling Reviewers.

## D-7: Non-Blocking Process Supervision, Loop Termination & Role Isolation
- **Decision:** `run_cli()` drains `stdout` on a background thread queue, writes `.active_pid.json`, honors `.stop_requested` within `0.4s`, and kills child trees cleanly on timeout or `a2a stop`. Same-CLI pairings (e.g., `codex -> codex`) isolate roles via `A2A_ACTIVE_ROLE` and `developer_session_id`, and zero-change fix loops exit with `STATE_NEEDS_USER_INPUT` instead of looping endlessly.

## D-8: Decoupled Terminal vs. VS Code Theme Systems
- **Decision:** Keep the 8-theme terminal palette catalog (`a2a_tui/themes.py`, shared independently by `a2a theme` via `.a2a_cli_theme` and `a2a tui` via `.a2a_tui_theme`) completely separate from the VS Code Command Center's 8 Quiet Luxury themes (`vscode_extension/dashboard/src/themes.ts` + Status Bar sync via `.a2a_dashboard_theme`).
