# How This A2A Workflow Works (Easy Guide)

Think of this system like a **relay race** between two AI terminals inside **one VS Code window**:
- **Left Pane (Developer CLI):** Creates `.workflow/requirement.md` and writes application code only. Never creates or runs tests or manual script checks.
- **Right Pane (Reviewer CLI):** Reads the requirements, audits the code, creates tests in `.workflow/generated_tests/`, and runs them independently.

They coordinate using **atomic signal files** inside `.workflow/` tagged with a `request_id` so iterations stay clean and race-free.

---

## Step-by-Step Flow

1. **Setup once:** Run `a2a setup` (fuzzy arrow-key picker) or `a2a use <dev> <rev>` (e.g. `a2a use minimax kilo`), then `a2a on` (`~300ms`). Optionally customize colors with `a2a theme` or launch the visual orchestrator via `a2a tui` or the VS Code Command Center Dashboard (`Ctrl+Alt+A D`).
2. **Start coding:** Run `a2a dev` (or use your configured Developer CLI inside VS Code). The Developer writes/updates `.workflow/requirement.md` on new or follow-up feature requests before editing application code.
3. **Developer finishes a turn:**
   - The CLI's native Stop/AfterAgent/Idle hook calls `codex_stop_review.py`.
   - If `.workflow/requirement.md` exists (or code changed during `a2a dev`), 0-quota syntax preflight checks run first.
4. **Handing off to the Reviewer (VS Code split pane OR any external terminal):**
   - `codex_stop_review.py` snapshots workspace files (SHA-256) and hands off automatically:
     - **Inside VS Code:** Dispatches `~/.gemini/config/bridge_requests/<id>.json` so `extension.js` opens or reuses the Right split `<REVIEWER> Reviewer` pane.
     - **Outside VS Code (Windows Terminal, PowerShell, tmux, JetBrains, etc.):** Automatically pops up a right split pane (`wt` / `tmux`) or native Reviewer console running `codex_watcher.py --interactive-pane` with the real interactive Reviewer CLI (`A2A_NO_POPUP=1` disables popup).
5. **Reviewer audits & tests:**
   - The Reviewer inspects source files, generates tests in `.workflow/generated_tests/`, runs them, and writes `.workflow/audit_report.json`.
   - When the Reviewer finishes, its hook/watcher validates test counts (`passed + failed + skipped == executed`), runs host `test_command` verification if configured, restores any unauthorized source edits from protected backups under `~/.gemini/config/review_backups/`, renders `.workflow/audit.md`, and writes scoped `.review_done_<id>.json`.
6. **Looping or completing automatically (no `/exit` needed):**
   - **If `changes_requested`:** Feedback is returned to the Developer CLI (via Stop hook block/continue for sync CLIs, or serialized PTY injection for async CLIs like `minimax`). The loop continues dynamically (`max_iterations = 0` unlimited by default) and exits cleanly if the Developer makes zero edits.
   - **If `needs_user_input`:** Pauses and notifies Developer/user to clarify requirements.
   - **If `approved`:** Writes fail-closed SHA-256 `.final_approved` + `.dev_session.json` approval, pops a VS Code notification, and informs the Developer CLI so it tells you work is complete without looping again.
   - **If interrupted or stopped (`a2a stop` / Ctrl+C / terminal closed):** Terminates active process trees via `.active_pid.json`, sets `.stop_requested`, unblocks hooks cleanly, and saves an `INTERRUPTED` checkpoint in `session_state.json`; run `a2a resume` (or `a2a resume --headless` / `a2a dev --resume`) to continue cleanly.
