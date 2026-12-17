# Requirements

## 1. Functional Requirements

### FR-1: Multi-CLI Split-Terminal Orchestration
- Users must be able to independently select any supported CLI (`agy`, `codex`, `copilot`, `minimax`, `gemini`, `kilocode`, `claude`, custom) and model/effort for both Developer and Reviewer roles.
- Both roles must run in real native interactive terminal UIs inside **one VS Code window** without requiring `/exit` or spawning external desktop console windows.

### FR-2: Automatic Requirement Capture
- For any coding request, the Developer CLI creates `.workflow/requirement.md` first (or `codex_stop_review.py` / `a2a dev` auto-captures it if files changed during an active session).

### FR-3: Strict Developer Role
- The Developer CLI writes/fixes **application source code only**.
- It **must not** create test files, run test suites, execute scripts/apps/servers, or perform manual CLI verification runs.

### FR-4: Strict Reviewer Role & Test Verification
- The Reviewer CLI audits changes against `.workflow/requirement.md`, generates tests **only** under `.workflow/generated_tests/`, and executes both existing and generated tests.
- Application source files remain protected via host-external SHA-256 backups (`~/.gemini/config/review_backups/`), tamper detection against local `.pre_review_snapshot.json`, and crash-safe rollback.
- Approval requires genuine test execution evidence (`command`, `exit_code == 0`, `passed + failed > 0`, `passed + failed + skipped == executed`, plus host `test_command` check when configured).

### FR-5: Dynamic Loop, Empty-Change Gate & Interrupt Recovery
- On `changes_requested`, actionable feedback returns to the Developer CLI and re-triggers review on completion (unlimited by default: `max_iterations = 0`, exiting cleanly if Developer makes zero fix edits).
- Reviewer invocation is skipped when zero application files exist outside `.workflow/` or no files changed since baseline / `.last_reviewed_snapshot.json`.
- `a2a stop` and `a2a resume` (including `--headless`) cleanly kill active process trees via `.active_pid.json`, abort waiting hooks, and resume interrupted checkpoints across any CLI pairing (including same-CLI pairs isolated by `A2A_ACTIVE_ROLE`).
- On `approved` or `needs_user_input`, both sync-hook and async-terminal Developers (`minimax`) receive serialized completion/clarification notifications, guarded fail-closed by `.final_approved` snapshot hashes.

### FR-6: Race-Free IPC & Safe Failure
- All IPC signal files use atomic writes (`os.replace()` / `fs.renameSync()`) under `workflow_lock()`, request-scoped `.review_done_<id>.json` matching `request_id`, stale `.claimed.<pid>` dead-process recovery, and non-fallback error handling.
- No dangerous permission bypass flags (`--dangerously-skip-permissions`, `--dangerously-bypass-approvals-and-sandbox`) are permitted.

### FR-7: Fast Management CLI (`a2a`), Studio TUI & VS Code Dashboard
- Provide `tui`, `on`/`off`/`status`, `setup` (fuzzy picker), `use`, `swap`, `dev`, `stop`, `resume`, `reset`, `models`, `project`, `config`, `theme`, `report`, `clean`, `logs`, `doctor --fix`, `sync`, `test`, and `help` commands (locking operational commands cleanly when global `a2a off` is active), kept synchronized with `a2a tui` and the React + Vite VS Code Command Center Dashboard (`extension.js`).

---

## 2. Non-Functional Requirements
- **NFR-1 (Zero-Bloat Dependencies):** Core orchestration uses Python `>= 3.11` stdlib only; `textual>=4.0` and `rich>=13.0` (`[tui]` extra) power the Studio TUI and rich CLI visuals with automatic plain fallback. Dashboard UI assets are pre-bundled in `vscode_extension/media/` (`React + TypeScript + Vite`, zero external runtime CDNs).
- **NFR-2 (Speed & Quota Conservation):** 24h healthy / 5m negative provider cache keeps `a2a on` under 500ms; 0-quota `ast.parse()`/`json.loads()` preflight catches syntax errors locally; `CODEX_HOOK_MOCK=1` runs all unit tests offline.
- **NFR-3 (Strict Hook I/O & Encoding):** `codex_stop_review.py` emits valid JSON only to `stdout` and logs to `stderr`/rotating log. All JSON files are UTF-8 without BOM.
