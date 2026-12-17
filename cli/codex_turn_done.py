"""Codex CLI Stop hook that captures Codex's interactive review & writes audit files.

Installed to ~/.codex/hooks/codex_turn_done.py and configured in ~/.codex/hooks.json.
Only activates when <cwd>/.workflow/.review_pending exists (set by the VS Code
bridge when agy hands off a review), so manual Codex chats are unaffected.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import time

HOOK_DIR = Path(__file__).resolve().parent
GEMINI_HOOKS_DIR = Path.home() / ".gemini" / "config" / "hooks"
if str(GEMINI_HOOKS_DIR) not in sys.path:
    sys.path.append(str(GEMINI_HOOKS_DIR))
if str(HOOK_DIR) in sys.path:
    sys.path.remove(str(HOOK_DIR))
sys.path.insert(0, str(HOOK_DIR))

import coordinator  # noqa: E402
import codex_stop_review  # noqa: E402


def extract_audit_json(text: str) -> dict | None:
    """Extract and strictly validate structured audit JSON via coordinator.validate_audit_report."""
    if not text:
        return None
    stripped = text.strip()

    candidates: list[str] = [stripped]
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL)
    candidates.extend(reversed(fenced))

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])

    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        try:
            return coordinator.validate_audit_report(data)
        except RuntimeError:
            continue
    return None


def _configure_utf8_streams() -> None:
    """Force UTF-8 on stdio so Windows cp1252 pipes never crash hook JSON parsing."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main() -> int:
    _configure_utf8_streams()
    try:
        raw_bytes = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8", errors="replace")
        raw = raw_bytes.decode("utf-8", errors="replace").strip()
    except OSError:
        raw = ""
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return 0

    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd.strip():
        return 0

    project_root = Path(cwd).resolve()
    workflow_dir = project_root / ".workflow"
    pending_file = workflow_dir / ".review_pending"
    active_role_env = os.environ.get("A2A_ACTIVE_ROLE", "").strip().lower()
    hook_sid = str(payload.get("session_id") or payload.get("sessionId") or "").strip()
    dev_sid = ""
    dev_sess_file = workflow_dir / ".dev_session.json"
    if dev_sess_file.exists():
        try:
            ds = json.loads(dev_sess_file.read_text(encoding="utf-8-sig"))
            if isinstance(ds, dict):
                dev_sid = str(ds.get("developer_session_id") or "").strip()
        except (OSError, json.JSONDecodeError):
            pass

    if not pending_file.exists() or active_role_env == "developer" or (dev_sid and hook_sid and dev_sid == hook_sid):
        # If Codex is configured as Developer CLI and A2A is ON, auto-trigger configured Reviewer
        # (and never treat the Developer session as an interactive Reviewer).
        if pending_file.exists():
            coordinator.append_log("turn-done", "Same-CLI Developer turn stopped while Reviewer pending; skipping reviewer capture.")
            return 0
        settings = coordinator.load_a2a_settings()
        has_req = (workflow_dir / "requirement.md").exists()
        has_dev_session = (workflow_dir / ".dev_session.json").exists()
        coordinator.append_log(
            "turn-done",
            f"Stop hook invoked (cwd={project_root}, dev_cli={settings['developer']['cli']}, "
            f"has_req={has_req}, dev_session={has_dev_session}).",
        )
        if settings["developer"]["cli"] == "codex" and (has_req or has_dev_session):
            rc, resp = codex_stop_review.run_stop_review(
                payload, protocol="codex", caller_cli="codex"
            )
            if resp is not None:
                print(json.dumps(resp), flush=True)
            return rc
        return 0

    rc, resp = codex_stop_review._handle_interactive_reviewer_turn(
        payload,
        project_root,
        workflow_dir,
        pending_file,
        protocol="codex",
        reviewer_cli="codex",
    )
    if resp is not None:
        print(json.dumps(resp), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
