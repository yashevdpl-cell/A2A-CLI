import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import codex_stop_review
import codex_turn_done
import codex_watcher
import coordinator


class HooksAndIpcTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.wf = self.root / ".workflow"
        self.wf.mkdir(parents=True, exist_ok=True)
        (self.wf / "requirement.md").write_text("# Req\nBuild app.\n", encoding="utf-8")

        self._orig_cfg_dir = codex_stop_review.CONFIG_DIR
        self._orig_disabled = codex_stop_review.DISABLED_FLAG_PATH
        self._orig_bridge_alive = codex_stop_review.BRIDGE_ALIVE_PATH
        self._orig_bridge_reqs = codex_stop_review.BRIDGE_REQUESTS_DIR
        self._orig_coord_cfg = coordinator.CONFIG_DIR
        self._orig_coord_bridges = coordinator.BRIDGE_REGISTRY_DIR
        self._orig_stats = coordinator.STATS_PATH
        self._orig_log = coordinator.LOG_PATH
        self._orig_a2a_settings = coordinator.A2A_SETTINGS_PATH

        fake_cfg = Path(self._cfg_tmp.name)
        codex_stop_review.CONFIG_DIR = fake_cfg
        codex_stop_review.DISABLED_FLAG_PATH = fake_cfg / "a2a_disabled"
        codex_stop_review.BRIDGE_ALIVE_PATH = fake_cfg / "vscode_bridge_alive.json"
        codex_stop_review.BRIDGE_REQUESTS_DIR = fake_cfg / "bridge_requests"
        coordinator.CONFIG_DIR = fake_cfg
        coordinator.BRIDGE_REGISTRY_DIR = fake_cfg / "bridges"
        coordinator.STATS_PATH = fake_cfg / "a2a_stats.jsonl"
        coordinator.LOG_PATH = fake_cfg / "logs" / "a2a.log"
        coordinator.A2A_SETTINGS_PATH = fake_cfg / "a2a_config.json"

    def tearDown(self) -> None:
        codex_stop_review.CONFIG_DIR = self._orig_cfg_dir
        codex_stop_review.DISABLED_FLAG_PATH = self._orig_disabled
        codex_stop_review.BRIDGE_ALIVE_PATH = self._orig_bridge_alive
        codex_stop_review.BRIDGE_REQUESTS_DIR = self._orig_bridge_reqs
        coordinator.CONFIG_DIR = self._orig_coord_cfg
        coordinator.BRIDGE_REGISTRY_DIR = self._orig_coord_bridges
        coordinator.STATS_PATH = self._orig_stats
        coordinator.LOG_PATH = self._orig_log
        coordinator.A2A_SETTINGS_PATH = self._orig_a2a_settings
        self._tmp.cleanup()
        self._cfg_tmp.cleanup()

    def _run_stop_hook(self, env_overrides: dict[str, str] | None = None) -> tuple[dict, str]:
        stdin_payload = json.dumps(
            {"cwd": str(self.root), "terminationReason": "NO_TOOL_CALL"}
        )
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        env = {"CODEX_HOOK_MOCK": "1"}
        if env_overrides:
            env.update(env_overrides)
        with (
            mock.patch.dict(os.environ, env, clear=False),
            mock.patch("sys.stdin", io.StringIO(stdin_payload)),
            mock.patch("sys.stdout", stdout_buf),
            mock.patch("sys.stderr", stderr_buf),
        ):
            codex_stop_review.main()
        return json.loads(stdout_buf.getvalue().strip()), stderr_buf.getvalue()

    def test_t1_allows_stop_when_no_watcher_or_bridge(self) -> None:
        decision, stderr_text = self._run_stop_hook()
        self.assertEqual(decision, {"decision": "allow"})
        self.assertIn("skipping review", stderr_text)

    def test_t2_and_t3_watcher_handoff_changes_then_approved(self) -> None:
        repo_dir = Path(__file__).resolve().parent.parent
        watcher_script = repo_dir / "cli" / "codex_watcher.py"

        def spawn_watcher(verdict: str) -> subprocess.Popen[str]:
            env = os.environ.copy()
            env["CODEX_HOOK_MOCK"] = "1"
            env["CODEX_HOOK_MOCK_VERDICT"] = verdict
            return subprocess.Popen(
                [sys.executable, "-B", str(watcher_script), "--workdir", str(self.root), "--once"],
                cwd=str(repo_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

        proc1 = spawn_watcher("changes_requested")
        try:
            deadline = time.time() + 5.0
            while not (self.wf / ".watcher_heartbeat").exists() and time.time() < deadline:
                time.sleep(0.05)
            res1, _ = self._run_stop_hook()
        finally:
            proc1.communicate(timeout=10)
        self.assertEqual(proc1.returncode, 0)
        self.assertEqual(res1["decision"], "continue")
        self.assertIn("1 blocking issue", res1["reason"])
        self.assertTrue((self.wf / "audit.md").exists())

        proc2 = spawn_watcher("approved")
        try:
            deadline = time.time() + 5.0
            while not (self.wf / ".watcher_heartbeat").exists() and time.time() < deadline:
                time.sleep(0.05)
            res2, _ = self._run_stop_hook()
        finally:
            proc2.communicate(timeout=10)
        self.assertEqual(proc2.returncode, 0)
        self.assertEqual(res2["decision"], "continue")
        self.assertIn("APPROVED", res2["reason"])
        self.assertTrue((self.wf / ".final_approved").exists())

        res3, _ = self._run_stop_hook()
        self.assertEqual(res3, {"decision": "allow"})
        self.assertFalse((self.wf / ".final_approved").exists())

    def test_t4_max_iteration_guard_and_dynamic_default(self) -> None:
        # 1. Explicit cap in .workflow/config.json stops at max_iterations=3
        (self.wf / "config.json").write_text(json.dumps({"max_iterations": 3}), encoding="utf-8")
        (self.wf / ".hook_state.json").write_text(json.dumps({"iteration": 3}), encoding="utf-8")
        codex_watcher.write_heartbeat(self.wf)
        res, stderr_text = self._run_stop_hook()
        self.assertEqual(res, {"decision": "allow"})
        self.assertIn("max_iterations", stderr_text)
        self.assertFalse((self.wf / ".hook_state.json").exists())

        # 2. Default dynamic mode (max_iterations=0) continues past iteration 3
        (self.wf / "config.json").unlink()
        (self.wf / ".hook_state.json").write_text(json.dumps({"iteration": 3}), encoding="utf-8")
        repo_dir = Path(__file__).resolve().parent.parent
        watcher_script = repo_dir / "cli" / "codex_watcher.py"
        env = os.environ.copy()
        env["CODEX_HOOK_MOCK"] = "1"
        env["CODEX_HOOK_MOCK_VERDICT"] = "changes_requested"
        proc = subprocess.Popen(
            [sys.executable, "-B", str(watcher_script), "--workdir", str(self.root), "--once"],
            cwd=str(repo_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.time() + 5.0
            while not (self.wf / ".watcher_heartbeat").exists() and time.time() < deadline:
                time.sleep(0.05)
            res_dyn, _ = self._run_stop_hook()
        finally:
            proc.communicate(timeout=10)
        self.assertEqual(res_dyn["decision"], "continue")

    def test_request_id_correlation_rejects_missing_and_stale_done(self) -> None:
        with self.assertRaises(ValueError):
            codex_stop_review.wait_for_review_done(self.wf, timeout_sec=0.2)

        # Missing request_id must be rejected
        coordinator.atomic_write_json(
            self.wf / ".review_done.json",
            {
                "status": "ok",
                "verdict": "approved",
                "issue_count": 0,
                "warning_count": 0,
                "repeated_count": 0,
            },
        )

        def write_stale_then_fresh() -> None:
            time.sleep(0.25)
            coordinator.atomic_write_json(
                self.wf / ".review_done.json",
                {
                    "status": "ok",
                    "verdict": "approved",
                    "issue_count": 0,
                    "warning_count": 0,
                    "repeated_count": 0,
                    "request_id": "stale-id-999",
                },
            )
            time.sleep(0.25)
            coordinator.atomic_write_json(
                self.wf / ".review_done.json",
                {
                    "status": "ok",
                    "verdict": "changes_requested",
                    "issue_count": 1,
                    "warning_count": 0,
                    "repeated_count": 0,
                    "request_id": "expected-123",
                },
            )

        t = threading.Thread(target=write_stale_then_fresh, daemon=True)
        t.start()
        result = codex_stop_review.wait_for_review_done(
            self.wf, timeout_sec=5.0, expected_request_id="expected-123"
        )
        t.join(timeout=3)
        self.assertEqual(result["request_id"], "expected-123")
        self.assertEqual(result["verdict"], "changes_requested")

    def test_codex_turn_done_captures_json_and_echoes_request_id(self) -> None:
        self.assertIsNone(
            codex_turn_done.extract_audit_json(
                '```json\n{"verdict":"approved","summary":"ok","issues":[]}\n```'
            )
        )
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {"request_id": "bridge-req-42", "iteration": 1, "timestamp": time.time()},
        )
        payload = {
            "cwd": str(self.root),
            "last_assistant_message": (
                "All tests passed.\n```json\n"
                '{"verdict": "approved", "summary": "Looks good.", '
                '"tests_run": {"command": "python -B -m unittest", "exit_code": 0, "executed": 4, "passed": 4, "failed": 0, "notes": ""}, '
                '"issues": []}\n```'
            ),
        }
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
            rc = codex_turn_done.main()
        self.assertEqual(rc, 0)
        self.assertFalse((self.wf / ".review_pending").exists())
        done = json.loads((self.wf / ".review_done.json").read_text(encoding="utf-8"))
        self.assertEqual(done["request_id"], "bridge-req-42")
        self.assertEqual(done["verdict"], "approved")

    def test_codex_as_developer_and_claude_hook_protocol_and_caller_isolation(self) -> None:
        # 1. Configure Codex as Developer and Agy as Reviewer
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "codex", "executable": "codex.exe", "model": "gpt-6-luna", "reasoning_effort": "high"},
                "reviewer": {"cli": "agy", "executable": "agy.exe", "model": "gemini-4-hydrogen-high", "reasoning_effort": ""},
            }
        )
        repo_dir = Path(__file__).resolve().parent.parent
        watcher_script = repo_dir / "cli" / "codex_watcher.py"

        # Mismatched caller (--caller-cli agy when developer is codex) must allow without running review
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with (
            mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": str(self.root)}))),
            mock.patch("sys.stdout", stdout_buf),
            mock.patch("sys.stderr", stderr_buf),
        ):
            codex_stop_review.main(["--protocol", "agy", "--caller-cli", "agy"])
        self.assertEqual(json.loads(stdout_buf.getvalue().strip()), {"decision": "allow"})

        # Codex as Developer (no .review_pending) triggers watcher & emits 'block' on issues
        env = os.environ.copy()
        env["CODEX_HOOK_MOCK"] = "1"
        env["CODEX_HOOK_MOCK_VERDICT"] = "changes_requested"
        proc = subprocess.Popen(
            [sys.executable, "-B", str(watcher_script), "--workdir", str(self.root), "--once"],
            cwd=str(repo_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out_codex = io.StringIO()
        try:
            deadline = time.time() + 5.0
            while not (self.wf / ".watcher_heartbeat").exists() and time.time() < deadline:
                time.sleep(0.05)
            with (
                mock.patch.dict(os.environ, {"CODEX_HOOK_MOCK": "1"}, clear=False),
                mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": str(self.root)}))),
                mock.patch("sys.stdout", out_codex),
            ):
                rc = codex_turn_done.main()
        finally:
            proc.communicate(timeout=10)
        self.assertEqual(rc, 0)
        resp = json.loads(out_codex.getvalue().strip())
        self.assertEqual(resp["decision"], "block")
        self.assertIn("Agy", resp["reason"])

        # Claude Code protocol emits 'block' too when configured as Developer
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "claude", "executable": "claude", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
            }
        )
        (self.wf / ".hook_state.json").unlink(missing_ok=True)
        proc2 = subprocess.Popen(
            [sys.executable, "-B", str(watcher_script), "--workdir", str(self.root), "--once"],
            cwd=str(repo_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out_claude = io.StringIO()
        try:
            deadline = time.time() + 5.0
            while not (self.wf / ".watcher_heartbeat").exists() and time.time() < deadline:
                time.sleep(0.05)
            with (
                mock.patch.dict(os.environ, {"CODEX_HOOK_MOCK": "1"}, clear=False),
                mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": str(self.root)}))),
                mock.patch("sys.stdout", out_claude),
            ):
                rc2 = codex_stop_review.main(["--protocol", "claude", "--caller-cli", "claude"])
        finally:
            proc2.communicate(timeout=10)
        self.assertEqual(rc2, 0)
        resp_claude = json.loads(out_claude.getvalue().strip())
        self.assertEqual(resp_claude["decision"], "block")

    def test_agy_interactive_reviewer_captures_audit_and_writes_done(self) -> None:
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {
                "request_id": "agy-rev-99",
                "iteration": 1,
                "reviewer_cli": "agy",
                "timestamp": time.time(),
            },
        )
        hook_input = {
            "cwd": str(self.root),
            "last_assistant_message": (
                "Reviewed all files.\n```json\n"
                '{"verdict":"approved","summary":"All checks passed.",'
                '"tests_run":{"command":"python -B -m unittest","exit_code":0,"executed":2,"passed":2,"failed":0,"notes":""},'
                '"issues":[]}\n```'
            ),
        }
        rc, resp = codex_stop_review.run_stop_review(hook_input, protocol="agy")
        self.assertEqual(rc, 0)
        self.assertEqual(resp, {"decision": "allow"})
        self.assertFalse((self.wf / ".review_pending").exists())
        done = json.loads((self.wf / ".review_done.json").read_text(encoding="utf-8"))
        self.assertEqual(done["request_id"], "agy-rev-99")
        self.assertEqual(done["verdict"], "approved")

    def test_copilot_and_gemini_hook_sync(self) -> None:
        import a2a_toggle

        copilot_hook = self.root / "copilot_hooks" / "a2a_review.json"
        minimax_hooks = self.root / "minimax" / "hooks.json"
        gemini_settings = self.root / "gemini" / "settings.json"
        kilo_plugin = self.root / "kilo" / "plugins" / "a2a_review.js"
        coordinator.atomic_write_json(
            gemini_settings, {"ide": {"enabled": True}}, indent=2
        )

        with (
            mock.patch.object(a2a_toggle, "COPILOT_HOOK_JSON", copilot_hook),
            mock.patch.object(a2a_toggle, "MINIMAX_HOOKS_JSON", minimax_hooks),
            mock.patch.object(a2a_toggle, "GEMINI_SETTINGS_JSON", gemini_settings),
            mock.patch.object(a2a_toggle, "KILO_PLUGIN_JS", kilo_plugin),
        ):
            a2a_toggle._sync_copilot_stop_hook(True)
            self.assertTrue(copilot_hook.exists())
            c_data = json.loads(copilot_hook.read_text(encoding="utf-8"))
            self.assertIn("--protocol copilot --caller-cli copilot", c_data["hooks"]["Stop"][0]["powershell"])
            self.assertTrue(c_data["hooks"]["Stop"][0]["powershell"].startswith("& "))
            self.assertIn("userPromptSubmitted", c_data["hooks"])
            self.assertIn(
                "--hook-event userPromptSubmitted",
                c_data["hooks"]["userPromptSubmitted"][0]["powershell"],
            )

            a2a_toggle._sync_copilot_stop_hook(False)
            self.assertFalse(copilot_hook.exists())

            a2a_toggle._sync_minimax_stop_hook(True)
            self.assertTrue(minimax_hooks.exists())
            m_data = json.loads(minimax_hooks.read_text(encoding="utf-8"))
            self.assertTrue(m_data["enabled"])
            self.assertEqual(m_data["hooks"]["Stop"][0]["hooks"][0]["timeout"], 10)
            self.assertIn("--async-handoff", m_data["hooks"]["Stop"][0]["hooks"][0]["command"])

            a2a_toggle._sync_minimax_stop_hook(False)
            m_after = json.loads(minimax_hooks.read_text(encoding="utf-8"))
            self.assertFalse(m_after["enabled"])

            a2a_toggle._sync_gemini_stop_hook(True)
            g_data = json.loads(gemini_settings.read_text(encoding="utf-8"))
            self.assertTrue(g_data["ide"]["enabled"])
            self.assertIn("BeforeAgent", g_data["hooks"])
            self.assertIn(
                "--hook-event BeforeAgent",
                g_data["hooks"]["BeforeAgent"][0]["hooks"][0]["command"],
            )
            self.assertIn(
                "--protocol gemini --caller-cli gemini --async-handoff",
                g_data["hooks"]["AfterAgent"][0]["hooks"][0]["command"],
            )

            a2a_toggle._sync_gemini_stop_hook(False)
            g_after = json.loads(gemini_settings.read_text(encoding="utf-8"))
            self.assertTrue(g_after["ide"]["enabled"])
            self.assertNotIn("hooks", g_after)

            a2a_toggle._sync_kilocode_plugin(True)
            self.assertTrue(kilo_plugin.exists())
            k_txt = kilo_plugin.read_text(encoding="utf-8")
            self.assertIn("session.idle", k_txt)
            self.assertIn("client.session.messages", k_txt)
            self.assertIn("experimental.chat.system.transform", k_txt)
            self.assertIn("isKiloActiveDeveloper", k_txt)
            self.assertIn(".kilo_prompt_trigger.json", k_txt)
            self.assertIn("ensureTriggerPoller", k_txt)
            # a2aInFlight must reset before client.session.prompt so Iter 2+ session.idle is not dropped.
            self.assertLess(k_txt.index("a2aInFlight = false;"), k_txt.index("client.session.prompt("))

            a2a_toggle._sync_kilocode_plugin(False)
            self.assertFalse(kilo_plugin.exists())

    def test_dev_session_auto_creates_requirement_and_triggers_review(self) -> None:
        (self.wf / "requirement.md").unlink(missing_ok=True)
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "copilot", "executable": "copilot", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "minimax", "executable": "mcode", "model": "", "reasoning_effort": ""},
            }
        )
        baseline = coordinator.compute_file_snapshot(self.root)
        coordinator.atomic_write_json(
            self.wf / ".dev_session.json",
            {
                "active": True,
                "developer_cli": "copilot",
                "reviewer_cli": "minimax",
                "started_at": time.time(),
                "review_approved": False,
                "baseline_snapshot": baseline,
            },
        )
        # No file changes yet -> allow cleanly without creating requirement.md
        rc_idle, resp_idle = codex_stop_review.run_stop_review(
            {"cwd": str(self.root)}, protocol="claude", caller_cli="copilot"
        )
        self.assertEqual(rc_idle, 0)
        self.assertIsNone(resp_idle)
        self.assertFalse((self.wf / "requirement.md").exists())

        # Developer creates index.html -> auto-creates requirement.md and triggers watcher
        (self.root / "index.html").write_text("<h1>Login</h1>", encoding="utf-8")
        repo_dir = Path(__file__).resolve().parent.parent
        watcher_script = repo_dir / "cli" / "codex_watcher.py"
        env = os.environ.copy()
        env["CODEX_HOOK_MOCK"] = "1"
        env["CODEX_HOOK_MOCK_VERDICT"] = "changes_requested"
        proc = subprocess.Popen(
            [sys.executable, "-B", str(watcher_script), "--workdir", str(self.root), "--once"],
            cwd=str(repo_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out_buf = io.StringIO()
        try:
            deadline = time.time() + 5.0
            while not (self.wf / ".watcher_heartbeat").exists() and time.time() < deadline:
                time.sleep(0.05)
            with (
                mock.patch.dict(os.environ, {"CODEX_HOOK_MOCK": "1"}, clear=False),
                mock.patch(
                    "sys.stdin",
                    io.StringIO(json.dumps({"cwd": str(self.root), "prompt": "create login page"})),
                ),
                mock.patch("sys.stdout", out_buf),
            ):
                rc = codex_stop_review.main(["--protocol", "claude", "--caller-cli", "copilot"])
        finally:
            proc.communicate(timeout=10)
        self.assertEqual(rc, 0)
        self.assertTrue((self.wf / "requirement.md").exists())
        resp = json.loads(out_buf.getvalue().strip())
        self.assertEqual(resp["decision"], "block")
        self.assertIn("MiniMax", resp["reason"])

    def test_post_interactive_review_loop_for_non_hook_cli(self) -> None:
        import a2a_toggle
        import codex_watcher
        import providers

        dev_adapter = providers.get_adapter("minimax")
        rev_adapter = providers.get_adapter("copilot")
        verdicts = [
            {"verdict": "changes_requested", "issue_count": 1},
            {"verdict": "approved", "issue_count": 0},
        ]
        (self.root / "app.py").write_text("v = 1\n", encoding="utf-8")

        def _fake_minimax_fix(*args, **kwargs):
            (self.root / "app.py").write_text("v = 2\n", encoding="utf-8")
            m = mock.MagicMock()
            m.returncode = 0
            return m

        with (
            mock.patch.object(a2a_toggle, "is_bridge_alive", return_value=False),
            mock.patch.object(
                codex_watcher, "execute_review_cycle", side_effect=verdicts
            ) as mock_rev,
            mock.patch("subprocess.run", side_effect=_fake_minimax_fix) as mock_sub_run,
        ):
            rc = a2a_toggle._run_post_interactive_review_loop(
                self.root,
                dev_adapter,
                "mcode",
                {"cli": "minimax", "model": "", "reasoning_effort": ""},
                rev_adapter,
                {"cli": "copilot", "model": "", "reasoning_effort": ""},
                max_iterations=0,
                timeout=60,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(mock_rev.call_count, 2)
        self.assertEqual(mock_sub_run.call_count, 1)
        self.assertIn("--continue", mock_sub_run.call_args[0][0])

    def test_gemini_protocol_copilot_transcript_and_minimax_async_handoff(self) -> None:
        # 1. Gemini protocol returns 'block' (not 'continue') when changes_requested
        gem_block = codex_stop_review.format_hook_response(
            "continue", "Fix bug", protocol="gemini"
        )
        self.assertEqual(gem_block, {"decision": "block", "reason": "Fix bug"})

        # 2. Copilot interactive Reviewer captures audit JSON from transcriptPath events.jsonl
        events_path = self.root / "events.jsonl"
        audit_obj = {
            "verdict": "approved",
            "summary": "Copilot interactive review passed.",
            "tests_run": {
                "command": "python -B -m unittest",
                "exit_code": 0,
                "executed": 2,
                "passed": 2,
                "failed": 0,
                "notes": "",
            },
            "issues": [],
        }
        events_path.write_text(
            json.dumps({"type": "assistant.message", "data": {"content": f"```json\n{json.dumps(audit_obj)}\n```"}}) + "\n",
            encoding="utf-8",
        )
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {"request_id": "cop-rev-1", "iteration": 1, "reviewer_cli": "copilot", "timestamp": time.time()},
        )
        rc_cop, resp_cop = codex_stop_review.run_stop_review(
            {"cwd": str(self.root), "transcriptPath": str(events_path)},
            protocol="copilot",
            caller_cli="copilot",
        )
        self.assertEqual(rc_cop, 0)
        self.assertIsNone(resp_cop)
        done = json.loads((self.wf / ".review_done.json").read_text(encoding="utf-8"))
        self.assertEqual(done["request_id"], "cop-rev-1")
        self.assertEqual(done["verdict"], "approved")

        # 3. MiniMax fast async handoff writes bridge request & prompt file in <1s without blocking
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "minimax", "executable": "mcode.cmd", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""},
            }
        )
        coordinator.atomic_write_json(
            codex_stop_review.BRIDGE_ALIVE_PATH,
            {"timestamp": time.time(), "pid": 9999},
        )
        (self.wf / ".review_done.json").unlink(missing_ok=True)
        (self.wf / ".hook_state.json").unlink(missing_ok=True)
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        rc_mm, resp_mm = codex_stop_review.run_stop_review(
            {"cwd": str(self.root), "last_assistant_message": "Built app.py"},
            protocol="minimax",
            caller_cli="minimax",
            async_handoff=True,
        )
        self.assertEqual(rc_mm, 0)
        self.assertIsNotNone(resp_mm)
        self.assertIn("systemMessage", resp_mm)
        req_files = list(codex_stop_review.BRIDGE_REQUESTS_DIR.glob("*.json"))
        self.assertEqual(len(req_files), 1)
        req_payload = json.loads(req_files[0].read_text(encoding="utf-8"))
        self.assertEqual(req_payload["handoff_mode"], "async_terminal")
        self.assertTrue((self.wf / ".review_task_prompt.md").exists())
        self.assertEqual(
            coordinator.load_session_state(self.wf)["state"],
            coordinator.STATE_REVIEW_PENDING,
        )

        # 4. Gemini async handoff returns allow + systemMessage for Right pane visibility
        for p in codex_stop_review.BRIDGE_REQUESTS_DIR.glob("*.json"):
            p.unlink(missing_ok=True)
        (self.wf / ".review_pending").unlink(missing_ok=True)
        (self.wf / ".hook_state.json").unlink(missing_ok=True)
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "gemini", "executable": "gemini", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "codex", "executable": "codex", "model": "", "reasoning_effort": ""},
            }
        )
        rc_gem, resp_gem = codex_stop_review.run_stop_review(
            {"cwd": str(self.root), "last_assistant_message": "Built app.py"},
            protocol="gemini",
            caller_cli="gemini",
            async_handoff=True,
        )
        self.assertEqual(rc_gem, 0)
        self.assertIsNotNone(resp_gem)
        self.assertEqual(resp_gem.get("decision"), "allow")
        self.assertIn("Right pane", resp_gem.get("systemMessage", ""))

        # 5. codex_turn_done.py handles UTF-8 stdin even when PYTHONIOENCODING=cp1252
        env_cp1252 = os.environ.copy()
        env_cp1252["PYTHONIOENCODING"] = "cp1252"
        env_cp1252.pop("PYTHONUTF8", None)
        utf8_payload = json.dumps(
            {"cwd": str(self.root), "last_assistant_message": "Review \u201d \u2014 \u2022"},
            ensure_ascii=False,
        ).encode("utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve().parent.parent / "cli" / "codex_turn_done.py")],
            input=utf8_payload,
            capture_output=True,
            env=env_cp1252,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))

    def test_pre_turn_context_and_final_approved_ack_guard(self) -> None:
        import providers

        # 1. Pre-turn Developer rule injection for Gemini and Copilot (and skipped during review mode)
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "gemini", "executable": "gemini", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "kilocode", "executable": "kilo", "model": "", "reasoning_effort": ""},
            }
        )
        gem_ctx = codex_stop_review.run_pre_turn_context(
            {"cwd": str(self.root)}, protocol="gemini", caller_cli="gemini", hook_event="BeforeAgent"
        )
        self.assertEqual(
            gem_ctx["hookSpecificOutput"]["additionalContext"],
            providers.STRICT_DEVELOPER_INSTRUCTIONS,
        )
        # Other CLI should not get Developer context while Gemini is active Developer
        cop_skip = codex_stop_review.run_pre_turn_context(
            {"cwd": str(self.root)},
            protocol="copilot",
            caller_cli="copilot",
            hook_event="userPromptSubmitted",
        )
        self.assertIsNone(cop_skip)

        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "copilot", "executable": "copilot", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "gemini", "executable": "gemini", "model": "", "reasoning_effort": ""},
            }
        )
        cop_ctx = codex_stop_review.run_pre_turn_context(
            {"cwd": str(self.root)},
            protocol="copilot",
            caller_cli="copilot",
            hook_event="userPromptSubmitted",
        )
        self.assertEqual(cop_ctx["additionalContext"], providers.STRICT_DEVELOPER_INSTRUCTIONS)

        # When .review_pending exists (acting as Reviewer), do not inject Developer restriction
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {"request_id": "rev-ctx-1", "iteration": 1, "reviewer_cli": "copilot", "timestamp": time.time()},
        )
        cop_rev_ctx = codex_stop_review.run_pre_turn_context(
            {"cwd": str(self.root)},
            protocol="copilot",
            caller_cli="copilot",
            hook_event="userPromptSubmitted",
        )
        self.assertIsNone(cop_rev_ctx)
        (self.wf / ".review_pending").unlink(missing_ok=True)

        # 2. Interactive Reviewer approval sets .final_approved + review_approved=True,
        # and async Developer ack turn stops cleanly without re-triggering review.
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "minimax", "executable": "mcode", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "kilocode", "executable": "kilo", "model": "", "reasoning_effort": ""},
            }
        )
        coordinator.atomic_write_json(
            self.wf / ".dev_session.json",
            {"active": True, "developer_cli": "minimax", "reviewer_cli": "kilocode", "review_approved": False},
        )
        (self.root / "app.py").write_text("print(1)\n", encoding="utf-8")
        audit_ok = {
            "verdict": "approved",
            "summary": "All tests pass.",
            "tests_run": {"command": "python -B -m unittest", "exit_code": 0, "executed": 2, "passed": 2, "failed": 0, "notes": ""},
            "issues": [],
        }
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {"request_id": "kilo-app-1", "iteration": 1, "reviewer_cli": "kilocode", "timestamp": time.time()},
        )
        rc_kilo, resp_kilo = codex_stop_review.run_stop_review(
            {"cwd": str(self.root), "last_assistant_message": f"```json\n{json.dumps(audit_ok)}\n```"},
            protocol="kilocode",
            caller_cli="kilocode",
        )
        self.assertEqual(rc_kilo, 0)
        self.assertIsNone(resp_kilo)
        self.assertTrue((self.wf / ".final_approved").exists())
        sess_after = json.loads((self.wf / ".dev_session.json").read_text(encoding="utf-8"))
        self.assertTrue(sess_after["review_approved"])

        # Async MiniMax acknowledgment turn finishes with unchanged code EVEN with bridge alive -> allowed cleanly
        coordinator.atomic_write_json(
            codex_stop_review.BRIDGE_ALIVE_PATH,
            {"timestamp": time.time(), "pid": 9999},
        )
        rc_mm_ack, resp_mm_ack = codex_stop_review.run_stop_review(
            {"cwd": str(self.root), "last_assistant_message": "Kilo Code approved!"},
            protocol="minimax",
            caller_cli="minimax",
            async_handoff=True,
        )
        self.assertEqual(rc_mm_ack, 0)
        self.assertIsNone(resp_mm_ack)
        self.assertFalse((self.wf / ".final_approved").exists())
        self.assertEqual(list(codex_stop_review.BRIDGE_REQUESTS_DIR.glob("*.json")), [])

        # If user later edits app.py for a brand-new task -> triggers fresh review
        (self.root / "app.py").write_text("print(2)\n", encoding="utf-8")
        rc_new, resp_new = codex_stop_review.run_stop_review(
            {"cwd": str(self.root), "last_assistant_message": "Updated app.py"},
            protocol="minimax",
            caller_cli="minimax",
            async_handoff=True,
        )
        self.assertEqual(rc_new, 0)
        self.assertIsNotNone(resp_new)
        self.assertIn("systemMessage", resp_new)
        self.assertEqual(len(list(codex_stop_review.BRIDGE_REQUESTS_DIR.glob("*.json"))), 1)

    def test_empty_workspace_and_unchanged_code_skips_reviewer_dynamically(self) -> None:
        # Configure Codex -> Copilot cleanly (real live path: CODEX_HOOK_MOCK unset)
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""},
            }
        )
        coordinator.atomic_write_json(
            codex_stop_review.BRIDGE_ALIVE_PATH,
            {"timestamp": time.time(), "pid": 9999},
        )
        with (
            mock.patch.dict(os.environ, {"CODEX_HOOK_MOCK": "0"}, clear=False),
            mock.patch.object(codex_stop_review, "delegate_to_vscode_bridge") as mock_bridge,
        ):
            # 1. Empty workspace (.workflow/requirement.md only, 0 app files) -> must NOT invoke Reviewer
            rc_empty, resp_empty = codex_stop_review.run_stop_review(
                {"cwd": str(self.root)}, protocol="codex", caller_cli="codex"
            )
            self.assertEqual(rc_empty, 0)
            self.assertIsNone(resp_empty)
            mock_bridge.assert_not_called()

            # 2. Same if baseline_snapshot equals current app files (Developer made no changes)
            (self.root / "existing.py").write_text("x = 1\n", encoding="utf-8")
            base_snap = coordinator.compute_file_snapshot(self.root)
            coordinator.atomic_write_json(
                self.wf / ".dev_session.json",
                {"active": True, "baseline_snapshot": base_snap},
            )
            rc_base, resp_base = codex_stop_review.run_stop_review(
                {"cwd": str(self.root)}, protocol="codex", caller_cli="codex"
            )
            self.assertEqual(rc_base, 0)
            self.assertIsNone(resp_base)
            mock_bridge.assert_not_called()

            # 3. Once Developer writes new code -> Reviewer IS invoked cleanly
            mock_bridge.return_value = {
                "verdict": "changes_requested",
                "issue_count": 1,
                "warning_count": 0,
                "repeated_count": 0,
            }
            (self.root / "new_app.py").write_text("print('hi')\n", encoding="utf-8")
            rc_code, resp_code = codex_stop_review.run_stop_review(
                {"cwd": str(self.root)}, protocol="codex", caller_cli="codex"
            )
            self.assertEqual(rc_code, 0)
            self.assertIsNotNone(resp_code)
            self.assertEqual(resp_code["decision"], "block")
            mock_bridge.assert_called_once()

    def test_p1_concurrent_ipc_same_provider_fail_closed_ack_and_no_stale_approved(self) -> None:
        import a2a_toggle
        import codex_turn_done
        import codex_watcher
        import providers

        (self.root / "app.py").write_text("def ok(): return True\n", encoding="utf-8")
        (self.wf / "requirement.md").write_text("# App\n", encoding="utf-8")

        # 1. Scoped .review_done_<id>.json isolates concurrent requests even if legacy .review_done.json is overwritten
        coordinator.write_done_signal(
            self.wf,
            {"request_id": "req-A", "verdict": "approved", "issue_count": 0, "status": "ok"},
            request_id="req-A",
        )
        coordinator.write_done_signal(
            self.wf,
            {"request_id": "req-B", "verdict": "changes_requested", "issue_count": 2, "status": "ok"},
            request_id="req-B",
        )
        res_a = codex_stop_review.wait_for_review_done(
            self.wf, timeout_sec=2, expected_request_id="req-A"
        )
        self.assertEqual(res_a["request_id"], "req-A")
        self.assertEqual(res_a["verdict"], "approved")
        self.assertTrue(coordinator.done_path_for(self.wf, "req-B").exists())

        # 2. Same-provider codex->codex isolation: A2A_ACTIVE_ROLE=developer must NOT run interactive reviewer capture
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
            }
        )
        coordinator.atomic_write_json(
            self.wf / ".dev_session.json",
            {"active": True, "developer_cli": "codex", "reviewer_cli": "codex", "developer_session_id": "dev-sess-1"},
        )
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {"request_id": "same-cli-req", "iteration": 1, "reviewer_cli": "codex", "timestamp": time.time()},
        )
        with (
            mock.patch.dict(os.environ, {"A2A_ACTIVE_ROLE": "developer", "CODEX_HOOK_MOCK": "1"}, clear=False),
            mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": str(self.root), "session_id": "dev-sess-1"}))),
            mock.patch.object(codex_stop_review, "_handle_interactive_reviewer_turn") as mock_rev_cap,
            mock.patch.object(codex_stop_review, "run_stop_review", return_value=(0, None)) as mock_stop,
        ):
            rc_td = codex_turn_done.main()
        self.assertEqual(rc_td, 0)
        mock_rev_cap.assert_not_called()
        mock_stop.assert_not_called()

        (self.wf / ".review_pending").unlink(missing_ok=True)
        with (
            mock.patch.dict(os.environ, {"A2A_ACTIVE_ROLE": "developer", "CODEX_HOOK_MOCK": "1"}, clear=False),
            mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": str(self.root), "session_id": "dev-sess-1"}))),
            mock.patch.object(codex_stop_review, "_handle_interactive_reviewer_turn") as mock_rev_cap2,
            mock.patch.object(codex_stop_review, "run_stop_review", return_value=(0, None)) as mock_stop2,
        ):
            rc_td2 = codex_turn_done.main()
        self.assertEqual(rc_td2, 0)
        mock_rev_cap2.assert_not_called()
        mock_stop2.assert_called_once()

        # 3. Fail-closed .final_approved: corrupt or missing-snapshot marker must still trigger fresh review
        (self.wf / ".final_approved").write_text("{corrupt-json", encoding="utf-8")
        coordinator.atomic_write_json(
            codex_stop_review.BRIDGE_ALIVE_PATH,
            {"timestamp": time.time(), "pid": 9999},
        )
        with (
            mock.patch.dict(os.environ, {"CODEX_HOOK_MOCK": "0"}, clear=False),
            mock.patch.object(
                codex_stop_review,
                "delegate_to_vscode_bridge",
                return_value={"verdict": "changes_requested", "issue_count": 1, "warning_count": 0, "repeated_count": 0},
            ) as mock_bridge,
        ):
            rc_fc, resp_fc = codex_stop_review.run_stop_review({"cwd": str(self.root)}, protocol="codex")
        self.assertEqual(rc_fc, 0)
        self.assertIsNotNone(resp_fc)
        mock_bridge.assert_called_once()

        # 4. Failed reviewer must NEVER fall back to stale approved audit_report.json
        coordinator.atomic_write_json(
            self.wf / "audit_report.json",
            {"verdict": "approved", "iteration": 1, "request_id": "stale-ok", "issues": []},
        )

        def fail_exec(workdir, iteration, timeout, request_id=None):
            coordinator.write_done_signal(
                workdir / ".workflow",
                {"request_id": request_id or "", "iteration": iteration, "status": "error", "error": "Binary crashed"},
                request_id=request_id,
            )
            return 1

        with (
            mock.patch.object(a2a_toggle, "is_bridge_alive", return_value=False),
            mock.patch.object(codex_watcher, "execute_review_cycle", side_effect=fail_exec),
        ):
            rc_fail = a2a_toggle._run_post_interactive_review_loop(
                self.root,
                providers.get_adapter("minimax"),
                "mcode",
                {"cli": "minimax", "model": "", "reasoning_effort": ""},
                providers.get_adapter("copilot"),
                {"cli": "copilot", "model": "", "reasoning_effort": ""},
                max_iterations=0,
                timeout=60,
                start_iteration=2,
            )
        self.assertEqual(rc_fail, 1)

        # 5. Zero-change Developer fix inside _run_post_interactive_review_loop stops cleanly with exit code 2
        with (
            mock.patch.object(a2a_toggle, "is_bridge_alive", return_value=False),
            mock.patch.object(
                codex_watcher,
                "execute_review_cycle",
                return_value={"verdict": "changes_requested", "issue_count": 1},
            ),
            mock.patch("subprocess.run", return_value=mock.MagicMock(returncode=0)),
        ):
            rc_zero = a2a_toggle._run_post_interactive_review_loop(
                self.root,
                providers.get_adapter("minimax"),
                "mcode",
                {"cli": "minimax", "model": "", "reasoning_effort": ""},
                providers.get_adapter("copilot"),
                {"cli": "copilot", "model": "", "reasoning_effort": ""},
                max_iterations=0,
                timeout=60,
            )
        self.assertEqual(rc_zero, 2)

    def test_standalone_terminal_popup_routing_and_interactive_pane(self) -> None:
        import codex_watcher
        import providers

        spawned_cmds: list[list[str]] = []

        wt_exit_code = 0

        def _fake_popen(cmd, **kwargs):
            spawned_cmds.append(list(cmd))
            req_id = None
            if "--request-id" in cmd:
                req_id = cmd[cmd.index("--request-id") + 1]
            if not cmd or cmd[0] != "wt" or wt_exit_code == 0:
                coordinator.finalize_audit_outputs(
                    project_root=self.root,
                    workflow_dir=self.wf,
                    audit={
                        "verdict": "changes_requested",
                        "summary": "Standalone popup review found 1 issue.",
                        "tests_run": {
                            "command": "pytest",
                            "exit_code": 1,
                            "executed": 2,
                            "passed": 1,
                            "failed": 1,
                            "notes": "",
                        },
                        "issues": [
                            {
                                "severity": "high",
                                "file": "app.py",
                                "line": 2,
                                "description": "Standalone catch",
                                "suggested_fix": "Fix app.py line 2",
                            }
                        ],
                    },
                    iteration=1,
                    duration_sec=0.2,
                    source="codex-interactive",
                    mock=False,
                    request_id=req_id,
                )
                coordinator.write_done_signal(
                    self.wf,
                    {
                        "status": "ok",
                        "verdict": "changes_requested",
                        "issue_count": 1,
                        "warning_count": 0,
                        "repeated_count": 0,
                        "request_id": req_id,
                    },
                    request_id=req_id,
                )
            proc = mock.MagicMock(pid=99999)
            proc.returncode = wt_exit_code
            proc.wait.return_value = wt_exit_code
            return proc

        with (
            mock.patch.dict(
                os.environ,
                {"WT_SESSION": "wt-sess-1", "A2A_STANDALONE_POPUP": "1"},
                clear=False,
            ),
            mock.patch.object(codex_stop_review.shutil, "which", return_value="wt.exe"),
            mock.patch.object(codex_stop_review.subprocess, "Popen", side_effect=_fake_popen),
        ):
            decision, stderr_txt = self._run_stop_hook(
                {"A2A_STANDALONE_POPUP": "1", "WT_SESSION": "wt-sess-1"}
            )
        self.assertEqual(decision["decision"], "continue")
        self.assertIn("1 blocking issue", decision["reason"])
        self.assertIn("Launching standalone interactive", stderr_txt)
        self.assertTrue(spawned_cmds)
        if os.name == "nt":
            self.assertEqual(spawned_cmds[0][:7], ["wt", "-w", "0", "split-pane", "-V", "-s", "0.5"])
            self.assertEqual(len(spawned_cmds), 1)
            # Test wt non-zero fallback to CREATE_NEW_CONSOLE popup window
            spawned_cmds.clear()
            wt_exit_code = 1
            with (
                mock.patch.dict(os.environ, {"WT_SESSION": "wt-sess-1"}, clear=False),
                mock.patch.object(codex_stop_review.shutil, "which", return_value="wt.exe"),
                mock.patch.object(codex_stop_review.subprocess, "Popen", side_effect=_fake_popen),
            ):
                codex_stop_review._spawn_standalone_reviewer(["python", "-B", "codex_watcher.py"], self.root)
            self.assertEqual(len(spawned_cmds), 2)
            self.assertEqual(spawned_cmds[1], ["python", "-B", "codex_watcher.py"])
        else:
            self.assertIn("--interactive-pane", spawned_cmds[0])

        # Also verify codex_watcher.run_interactive_pane launches Reviewer interactive cmd & completes cleanly
        (self.wf / ".review_done_pane-req-1.json").unlink(missing_ok=True)
        (self.wf / ".review_done.json").unlink(missing_ok=True)
        pane_proc = mock.MagicMock()
        pane_proc.pid = 43210
        pane_proc.poll.return_value = None

        def _fake_pane_popen(cmd, **kwargs):
            coordinator.write_done_signal(
                self.wf,
                {"status": "ok", "verdict": "approved", "issue_count": 0, "request_id": "pane-req-1"},
                request_id="pane-req-1",
            )
            return pane_proc

        fake_rev = (providers.get_adapter("codex"), "codex.exe", {"cli": "codex", "model": "", "reasoning_effort": ""})
        with (
            mock.patch.object(coordinator, "resolve_role_runtime", return_value=fake_rev),
            mock.patch.object(coordinator, "kill_process_tree") as mock_kill,
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_pane_popen) as mock_pane_popen,
            mock.patch.object(codex_watcher.time, "sleep", return_value=None),
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root,
                iteration=1,
                timeout=60,
                request_id="pane-req-1",
                handoff_mode="sync_hook",
            )
        self.assertEqual(rc, 0)
        self.assertEqual(mock_pane_popen.call_count, 1)
        launch_env = mock_pane_popen.call_args.kwargs["env"]
        self.assertEqual(launch_env["A2A_ACTIVE_ROLE"], "reviewer")
        self.assertEqual(launch_env["A2A_REQUEST_ID"], "pane-req-1")
        mock_kill.assert_not_called()
        self.assertFalse((self.wf / ".active_pid.json").exists())

    def test_external_host_isolation_and_interrupted_reviewer_recovery(self) -> None:
        # 1. Per-window VS Code bridge registry never claims unrelated workspaces via global alive fallback
        other_ws = self.root.parent / "other_vscode_project"
        other_ws.mkdir(exist_ok=True)
        try:
            coordinator.BRIDGE_REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_json(
                coordinator.BRIDGE_REGISTRY_DIR / "window_999.json",
                {"pid": 999, "timestamp": time.time(), "focused": True, "workspaces": [str(other_ws)]},
            )
            coordinator.atomic_write_json(
                codex_stop_review.BRIDGE_ALIVE_PATH,
                {"timestamp": time.time(), "pid": 999},
            )
            self.assertFalse(coordinator.is_bridge_alive_for_cwd(self.root))
            self.assertTrue(coordinator.is_bridge_alive_for_cwd(other_ws))

            # 2. A2A_LAUNCH_HOST=wt prevents unrelated VS Code bridge from hijacking standalone terminal
            with (
                mock.patch.object(
                    codex_stop_review,
                    "delegate_to_vscode_bridge",
                    side_effect=AssertionError("external WT session must not call vscode bridge"),
                ),
                mock.patch.object(
                    codex_stop_review,
                    "delegate_to_standalone_terminal",
                    return_value={"verdict": "approved", "issue_count": 0, "warning_count": 0, "request_id": "wt-1"},
                ) as mock_standalone,
            ):
                (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
                dec, _ = self._run_stop_hook({"A2A_LAUNCH_HOST": "wt", "A2A_STANDALONE_POPUP": "1"})
            self.assertEqual(mock_standalone.call_count, 1)
            self.assertEqual(dec["decision"], "continue")
        finally:
            shutil.rmtree(other_ws, ignore_errors=True)

        # 3. Interrupted Codex Reviewer turn writes scoped error done signal & INTERRUPTED state cleanly
        pending = self.wf / ".review_pending"
        coordinator.atomic_write_json(
            pending,
            {"request_id": "rev-abort-77", "iteration": 1, "reviewer_cli": "codex", "timestamp": time.time()},
        )
        rc_rev, resp_rev = codex_stop_review._handle_interactive_reviewer_turn(
            {"cwd": str(self.root), "last_assistant_message": "■ Conversation interrupted - use /feedback"},
            self.root,
            self.wf,
            pending,
            protocol="codex",
            reviewer_cli="codex",
        )
        self.assertEqual(rc_rev, 0)
        self.assertIsNone(resp_rev)
        self.assertFalse(pending.exists())
        self.assertEqual(
            coordinator.load_session_state(self.wf).get("state"),
            coordinator.STATE_INTERRUPTED,
        )
        scoped_done = coordinator.done_path_for(self.wf, "rev-abort-77")
        self.assertTrue(scoped_done.exists())
        self.assertEqual(json.loads(scoped_done.read_text(encoding="utf-8"))["status"], "error")

    def test_home_dotdirs_excluded_and_copilot_cancel_and_bridge_strict_match(self) -> None:
        # 1. Home dotfiles (.antigravity-ide/argv.json JSONC) never flagged by snapshot/preflight
        dot_cfg = self.root / ".antigravity-ide"
        dot_cfg.mkdir(exist_ok=True)
        (dot_cfg / "argv.json").write_text("// IDE JSONC comment\n{ \"enable\": true }\n", encoding="utf-8")
        (self.root / "add_numbers.py").write_text("print(1 + 2)\n", encoding="utf-8")
        with mock.patch("coordinator.Path.home", return_value=self.root):
            issues = coordinator.run_preflight_checks(self.root)
        self.assertEqual(issues, [])

        # 2. Multi-window registry prevents global alive fallback from falsely matching unowned folder
        import a2a_toggle

        other_ws = self.root.parent / "owned_ws"
        other_ws.mkdir(exist_ok=True)
        try:
            coordinator.BRIDGE_REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_json(
                coordinator.BRIDGE_REGISTRY_DIR / "window_555.json",
                {"pid": 555, "timestamp": time.time(), "focused": True, "workspaces": [str(other_ws)]},
            )
            coordinator.atomic_write_json(
                codex_stop_review.BRIDGE_ALIVE_PATH,
                {"timestamp": time.time(), "pid": 555},
            )
            self.assertFalse(codex_stop_review.is_vscode_bridge_alive(self.root))
            self.assertFalse(a2a_toggle.is_bridge_alive(self.root))
            self.assertTrue(codex_stop_review.is_vscode_bridge_alive(other_ws))
        finally:
            shutil.rmtree(other_ws, ignore_errors=True)

        # 3. Copilot "Operation cancelled by user" saves INTERRUPTED & skips Reviewer
        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""},
                "reviewer": {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
            }
        )
        with mock.patch.object(
            codex_stop_review,
            "delegate_to_vscode_bridge",
            side_effect=AssertionError("cancelled dev turn must not invoke reviewer"),
        ):
            rc_c, resp_c = codex_stop_review.run_stop_review(
                {
                    "cwd": str(self.root),
                    "last_assistant_message": "Edited add_numbers.py\n\nOperation cancelled by user",
                },
                protocol="copilot",
                caller_cli="copilot",
            )
        self.assertEqual(rc_c, 0)
        self.assertIsNone(resp_c)
        self.assertEqual(
            coordinator.load_session_state(self.wf).get("state"),
            coordinator.STATE_INTERRUPTED,
        )

    def test_quota_classifier_stale_error_clear_and_reviewer_hotswap(self) -> None:
        # 1. Quota / rate limit / auth classification
        q = coordinator.classify_cli_failure(
            "[API Error: You exceeded your current quota... Quota exceeded ... Please retry in 53.6s]"
        )
        self.assertIsNotNone(q)
        self.assertEqual(q["kind"], "quota_exceeded")
        self.assertEqual(q["retry_after"], "53.6s")

        # 2. transition_session_state clears stale error when moving to active/review state
        coordinator.transition_session_state(
            self.wf,
            coordinator.STATE_INTERRUPTED,
            error="Gemini CLI timed out",
            error_kind="quota_exceeded",
        )
        restarted = coordinator.transition_session_state(
            self.wf,
            coordinator.STATE_REVIEW_PENDING,
            iteration=1,
            request_id="req-clean-1",
        )
        self.assertNotIn("error", restarted)
        self.assertNotIn("error_kind", restarted)

        # 3. Gemini Reviewer hook stops immediately on 429 quota error instead of blocking to retry
        pending = self.wf / ".review_pending"
        coordinator.atomic_write_json(
            pending,
            {"request_id": "gem-q-1", "iteration": 1, "reviewer_cli": "gemini", "timestamp": time.time()},
        )
        rc_q, resp_q = codex_stop_review._handle_interactive_reviewer_turn(
            {
                "cwd": str(self.root),
                "last_assistant_message": "API Error: You exceeded your current quota. Retry in 53s.",
            },
            self.root,
            self.wf,
            pending,
            protocol="gemini",
            reviewer_cli="gemini",
        )
        self.assertEqual(rc_q, 0)
        self.assertEqual(resp_q, {"decision": "allow"})
        self.assertEqual(
            coordinator.load_session_state(self.wf).get("error_kind"),
            "quota_exceeded",
        )
        done_q = json.loads(coordinator.done_path_for(self.wf, "gem-q-1").read_text(encoding="utf-8"))
        self.assertEqual(done_q["status"], "error")
        self.assertEqual(done_q["error_kind"], "quota_exceeded")

        # 4. Mid-review Reviewer switch writes .reviewer_changed.json -> wait_for_review_done raises ReviewerSwapError
        coordinator.atomic_write_json(
            pending,
            {"request_id": "swap-req-1", "iteration": 1, "reviewer_cli": "gemini", "timestamp": time.time()},
        )
        coordinator.atomic_write_json(
            self.wf / ".reviewer_changed.json",
            {"reviewer": {"cli": "codex"}, "reason": "Switched to codex"},
        )
        with self.assertRaises(codex_stop_review.ReviewerSwapError):
            codex_stop_review.wait_for_review_done(
                self.wf, timeout_sec=5.0, expected_request_id="swap-req-1"
            )
        abort_file = self.wf / ".abort_review_swap-req-1"
        self.assertTrue(abort_file.exists())
        abort_file.unlink(missing_ok=True)

    def test_persistent_interactive_pane_reuses_session_across_iterations(self) -> None:
        import codex_watcher
        import providers

        seen_resume_flags: list[bool] = []
        fake_adapter = mock.MagicMock()
        fake_adapter.display_name = "Codex"
        fake_adapter.supports_session_resume = True

        def _fake_build_cmd(*args, **kwargs):
            seen_resume_flags.append(bool(kwargs.get("resume_last", False)))
            return ["codex", "fake"]

        fake_adapter.build_interactive_cmd.side_effect = _fake_build_cmd

        def _fake_popen(cmd, **kwargs):
            req_id = kwargs.get("env", {}).get("A2A_REQUEST_ID", "")
            iter_idx = len(seen_resume_flags)
            verdict = "changes_requested" if iter_idx == 1 else "approved"
            coordinator.write_done_signal(
                self.wf,
                {
                    "status": "ok",
                    "verdict": verdict,
                    "issue_count": 1 if iter_idx == 1 else 0,
                    "warning_count": 0,
                    "repeated_count": 0,
                    "request_id": req_id,
                },
                request_id=req_id,
            )
            if iter_idx == 1:
                coordinator.atomic_write_json(
                    self.wf / ".review_request.json",
                    {
                        "request_id": "iter-2-req",
                        "iteration": 2,
                        "handoff_mode": "sync_hook",
                        "timestamp": time.time(),
                    },
                )
            proc = mock.MagicMock(pid=77700 + iter_idx)
            proc.poll.return_value = None
            return proc

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_adapter, "codex.exe", {"cli": "codex", "model": "", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "codex"}, "developer": {"cli": "copilot"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(coordinator, "kill_process_tree"),
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root,
                iteration=1,
                timeout=30,
                request_id="iter-1-req",
                handoff_mode="sync_hook",
                persistent=True,
            )

        self.assertEqual(rc, 0)
        self.assertEqual(seen_resume_flags, [False, True])

    def test_model_unavailable_token_limit_and_gemini_session_error_detection(self) -> None:
        import codex_watcher

        c_model = coordinator.classify_cli_failure(
            "API Error: Requested entity was not found for model gemini-3-flash-preview."
        )
        self.assertIsNotNone(c_model)
        self.assertEqual(c_model["kind"], "model_unavailable")

        c_tok = coordinator.classify_cli_failure(
            "Error: This model's maximum context length is 128000 tokens (token limit exceeded)."
        )
        self.assertIsNotNone(c_tok)
        self.assertEqual(c_tok["kind"], "token_limit")

        # Verify _read_gemini_session_error catches fresh error events and ignores older ones
        with tempfile.TemporaryDirectory() as fake_home:
            proj_slug_dir = Path(fake_home) / ".gemini" / "tmp" / self.root.name.lower()
            chats_dir = proj_slug_dir / "chats"
            chats_dir.mkdir(parents=True, exist_ok=True)
            coordinator.atomic_write_text(proj_slug_dir / ".project_root", str(self.root))
            sess_file = chats_dir / "session-test.jsonl"
            now_epoch = time.time()
            old_ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_epoch - 300))
            new_ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_epoch))
            sess_file.write_text(
                "\n".join(
                    [
                        json.dumps({"id": "1", "timestamp": old_ts, "type": "error", "content": "Old quota error"}),
                        json.dumps(
                            {
                                "id": "2",
                                "timestamp": new_ts,
                                "type": "error",
                                "content": "Model is not available for your account",
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch("pathlib.Path.home", return_value=Path(fake_home)):
                err_txt = codex_watcher._read_gemini_session_error(self.root, now_epoch - 5.0)
                self.assertIn("Model is not available", err_txt)
                # Old timestamp filter ignores the older error when since_ts is in the future
                future_txt = codex_watcher._read_gemini_session_error(self.root, now_epoch + 60.0)
                self.assertEqual(future_txt, "")

        # Verify --resume is forwarded into run_interactive_pane first iteration
        seen_resume: list[bool] = []
        fake_adapter = mock.MagicMock()
        fake_adapter.display_name = "Gemini CLI"
        fake_adapter.supports_session_resume = True
        fake_adapter.build_interactive_cmd.side_effect = lambda *a, **kw: (
            seen_resume.append(bool(kw.get("resume_last", False))) or ["gemini", "--resume"]
        )

        def _fake_popen_once(cmd, **kwargs):
            req_id = kwargs.get("env", {}).get("A2A_REQUEST_ID", "")
            coordinator.write_done_signal(
                self.wf,
                {"status": "ok", "verdict": "approved", "issue_count": 0, "warning_count": 0, "repeated_count": 0, "request_id": req_id},
                request_id=req_id,
            )
            p = mock.MagicMock(pid=88100)
            p.poll.return_value = None
            return p

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_adapter, "gemini.cmd", {"cli": "gemini", "model": "", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "gemini"}, "developer": {"cli": "codex"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_popen_once),
            mock.patch.object(coordinator, "kill_process_tree"),
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root, iteration=2, timeout=30, request_id="res-2", persistent=True, resume_last=True
            )
        self.assertEqual(rc, 0)
        self.assertEqual(seen_resume, [True])

    def test_generic_failure_classification_stall_watchdog_and_fix_checkpoint(self) -> None:
        import a2a_toggle
        import codex_watcher

        # 1. Generic provider/network/exit_code classification for any CLI & model
        self.assertEqual(
            coordinator.classify_cli_failure("Error: ECONNRESET socket hang up")["kind"],
            "network_error",
        )
        self.assertEqual(
            coordinator.classify_cli_failure("[API Error: 503 Service Unavailable]")["kind"],
            "api_error",
        )
        self.assertEqual(
            coordinator.classify_cli_failure("Some completely unknown vendor failure text", exit_code=2)["kind"],
            "cli_error",
        )

        # 2. Generic screen-stall watchdog catches any interactive CLI sitting idle without completing audit
        fake_clock = {"t": 1000.0}

        def _fake_time():
            return fake_clock["t"]

        def _fake_sleep(sec):
            fake_clock["t"] += 5.0

        fake_rev = mock.MagicMock()
        fake_rev.display_name = "CustomCLI"
        fake_rev.supports_session_resume = True
        fake_rev.build_interactive_cmd.return_value = ["customcli"]
        fake_proc = mock.MagicMock(pid=99201)
        fake_proc.poll.return_value = None

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_rev, "customcli.exe", {"cli": "codex", "model": "x", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "codex"}, "developer": {"cli": "copilot"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", return_value=fake_proc),
            mock.patch.object(codex_watcher, "_read_console_tail_text", return_value="* Type your message"),
            mock.patch.object(codex_watcher.time, "time", side_effect=_fake_time),
            mock.patch.object(codex_watcher.time, "sleep", side_effect=_fake_sleep),
            mock.patch.object(coordinator, "kill_process_tree") as kill_mock,
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root, iteration=2, timeout=300, request_id="stall-2", persistent=True
            )
        self.assertEqual(rc, 1)
        kill_mock.assert_called()
        st = coordinator.load_session_state(self.wf)
        self.assertEqual(st["state"], coordinator.STATE_INTERRUPTED)
        self.assertEqual(st["error_kind"], "stalled")
        self.assertEqual(st["iteration"], 2)

        # 3. Developer fix step failure mid-loop preserves STATE_INTERRUPTED at exact step
        fake_dev = mock.MagicMock()
        fake_dev.display_name = "Copilot"
        with (
            mock.patch.object(
                a2a_toggle,
                "is_bridge_alive",
                return_value=False,
            ),
            mock.patch("codex_stop_review._can_launch_standalone_reviewer", return_value=False),
            mock.patch(
                "codex_watcher.execute_review_cycle",
                return_value={"status": "ok", "verdict": "changes_requested", "issue_count": 1},
            ),
            mock.patch.object(
                coordinator,
                "run_developer_step",
                side_effect=RuntimeError("Copilot (model_unavailable): Model not found"),
            ),
        ):
            rc_fix = a2a_toggle._run_post_interactive_review_loop(
                self.root,
                fake_dev,
                "copilot.exe",
                {"cli": "copilot", "model": "bad-model", "reasoning_effort": ""},
                fake_rev,
                {"cli": "codex", "model": "", "reasoning_effort": ""},
                max_iterations=0,
                timeout=60,
                start_iteration=3,
            )
        self.assertEqual(rc_fix, 1)
        st_fix = coordinator.load_session_state(self.wf)
        self.assertEqual(st_fix["state"], coordinator.STATE_INTERRUPTED)
        self.assertEqual(st_fix["interrupted_from"], coordinator.STATE_DEVELOPER_ACTIVE)
        self.assertEqual(st_fix["iteration"], 3)
        self.assertEqual(st_fix["error_kind"], "model_unavailable")

    def test_persistent_pane_advances_when_done_signal_already_unlinked(self) -> None:
        import codex_watcher

        seen_resume: list[bool] = []
        fake_adapter = mock.MagicMock()
        fake_adapter.display_name = "Kilo Code"
        fake_adapter.supports_session_resume = True
        fake_adapter.build_interactive_cmd.side_effect = lambda *a, **kw: (
            seen_resume.append(bool(kw.get("resume_last", False))) or ["kilo"]
        )

        def _fake_popen(cmd, **kwargs):
            req_id = kwargs.get("env", {}).get("A2A_REQUEST_ID", "")
            idx = len(seen_resume)
            if idx == 1:
                # Simulate wait_for_review_done consuming .review_done before watcher polls:
                # only session_state.json = CHANGES_REQUESTED + .review_request.json remain.
                coordinator.transition_session_state(
                    self.wf,
                    coordinator.STATE_CHANGES_REQUESTED,
                    iteration=1,
                    request_id=req_id,
                    active_role="developer",
                )
                coordinator.atomic_write_json(
                    self.wf / ".review_request.json",
                    {"request_id": "kilo-iter-2", "iteration": 2, "handoff_mode": "sync_hook", "timestamp": time.time()},
                )
            else:
                coordinator.write_done_signal(
                    self.wf,
                    {"status": "ok", "verdict": "approved", "issue_count": 0, "warning_count": 0, "repeated_count": 0, "request_id": req_id},
                    request_id=req_id,
                )
            p = mock.MagicMock(pid=88200 + idx)
            p.poll.return_value = None
            return p

        def _fake_trigger_in_open_kilo(project_root, wf_dir, req_id, iteration, timeout_wait=None):
            coordinator.write_done_signal(
                wf_dir,
                {"status": "ok", "verdict": "approved", "issue_count": 0, "warning_count": 0, "repeated_count": 0, "request_id": req_id},
                request_id=req_id,
            )
            return True

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_adapter, "kilo.cmd", {"cli": "kilocode", "model": "", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "kilocode"}, "developer": {"cli": "codex"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(codex_watcher, "_trigger_open_kilo_iteration", side_effect=_fake_trigger_in_open_kilo) as trig_mock,
            mock.patch.object(coordinator, "kill_process_tree"),
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root, iteration=1, timeout=30, request_id="kilo-iter-1", persistent=True
            )
        self.assertEqual(rc, 0)
        self.assertEqual(seen_resume, [False])
        trig_mock.assert_called_once()

        # Fallback if open-session trigger times out: relaunches fresh (resume=False), never broken --continue --prompt.
        seen_resume.clear()
        with (
            mock.patch.dict(os.environ, {"A2A_KILO_TRIGGER_TIMEOUT": "0.05"}, clear=False),
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_adapter, "kilo.cmd", {"cli": "kilocode", "model": "", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "kilocode"}, "developer": {"cli": "codex"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(coordinator, "kill_process_tree"),
        ):
            rc_fb = codex_watcher.run_interactive_pane(
                self.root, iteration=1, timeout=30, request_id="kilo-iter-1", persistent=True
            )
        self.assertEqual(rc_fb, 0)
        self.assertEqual(seen_resume, [False, False])

    def test_delegate_to_watcher_writes_review_pending_for_iter2_hooks(self) -> None:
        (self.root / "app.py").write_text("print('v2')\n", encoding="utf-8")
        seen_pending: dict[str, object] = {}

        def _fake_wait(wf_dir: Path, timeout_sec: float = 300.0, expected_request_id: str | None = None):
            pfile = wf_dir / ".review_pending"
            self.assertTrue(pfile.exists(), "delegate_to_watcher must write .review_pending for Reviewer Stop hooks")
            seen_pending.update(json.loads(pfile.read_text(encoding="utf-8")))
            return {"status": "ok", "verdict": "approved", "request_id": expected_request_id}

        with (
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"developer": {"cli": "copilot"}, "reviewer": {"cli": "codex"}},
            ),
            mock.patch.object(codex_stop_review, "wait_for_review_done", side_effect=_fake_wait),
        ):
            res = codex_stop_review.delegate_to_watcher(self.wf, iteration=2)

        self.assertIsNotNone(res)
        self.assertEqual(seen_pending.get("iteration"), 2)
        self.assertEqual(seen_pending.get("reviewer_cli"), "codex")
        self.assertEqual(seen_pending.get("request_id"), res["request_id"])
        self.assertFalse((self.wf / ".review_pending").exists())

    def test_read_only_question_skips_review_when_already_approved(self) -> None:
        (self.root / "app.py").write_text("print('ok')\n", encoding="utf-8")
        (self.wf / "requirement.md").write_text("# App\n", encoding="utf-8")
        (self.wf / "audit.md").write_text(
            "# Codex Audit Report (Iteration 1)\n\n- **Verdict:** PASSED (APPROVED)\n- **Summary:** Clean.\n",
            encoding="utf-8",
        )
        # Ensure app.py mtime is strictly <= audit.md mtime
        audit_mtime = (self.wf / "audit.md").stat().st_mtime
        os.utime(self.root / "app.py", (audit_mtime - 5.0, audit_mtime - 5.0))

        reason = codex_stop_review._skip_reason_for_unchanged_code(
            self.root, self.wf, is_iter_1=True
        )
        self.assertIsNotNone(reason)
        self.assertIn("APPROVED", reason)

        # File deletion after approval must trigger a fresh review even if remaining mtimes are older.
        (self.wf / ".last_reviewed_snapshot.json").write_text(
            json.dumps({"app.py": "abc", "deleted.py": "def"}),
            encoding="utf-8",
        )
        reason_after_delete = codex_stop_review._skip_reason_for_unchanged_code(
            self.root, self.wf, is_iter_1=True
        )
        self.assertIsNone(reason_after_delete)

    def test_watcher_kills_proc_and_exits_cleanly_on_approved(self) -> None:
        import codex_watcher

        fake_adapter = mock.MagicMock()
        fake_adapter.display_name = "Codex"
        fake_adapter.supports_session_resume = True
        fake_adapter.build_interactive_cmd.return_value = ["codex", "fake"]
        fake_proc = mock.MagicMock(pid=91234)
        fake_proc.poll.return_value = None

        def _fake_popen(cmd, **kwargs):
            req_id = kwargs.get("env", {}).get("A2A_REQUEST_ID", "")
            coordinator.write_done_signal(
                self.wf,
                {"status": "ok", "verdict": "approved", "issue_count": 0, "request_id": req_id},
                request_id=req_id,
            )
            return fake_proc

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_adapter, "codex.exe", {"cli": "codex", "model": "", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "codex"}, "developer": {"cli": "agy"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(coordinator, "kill_process_tree") as kill_mock,
            mock.patch.object(codex_watcher.time, "sleep"),
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root, iteration=2, timeout=30, request_id="app-clean-exit", persistent=True
            )
        self.assertEqual(rc, 0)
        kill_mock.assert_called_with(91234)
        self.assertFalse((self.wf / ".watcher_heartbeat").exists())

    def test_watcher_tokens_and_complete_audit_state_sync(self) -> None:
        import codex_watcher

        self.assertNotIn("kilo", codex_watcher._BUSY_CONSOLE_TOKENS)
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        coordinator.atomic_write_json(
            self.wf / ".review_pending",
            {"request_id": "req-exit-1", "iteration": 1, "reviewer_cli": "kilocode", "timestamp": time.time()},
        )
        audit = {
            "verdict": "changes_requested",
            "summary": "Fix bug.",
            "tests_run": {"command": "pytest", "exit_code": 1, "executed": 1, "passed": 0, "failed": 1, "notes": ""},
            "issues": [{"severity": "high", "file": "app.py", "line": 1, "description": "Bug", "suggested_fix": "Fix"}],
        }
        summary = codex_watcher._complete_watcher_audit(
            self.root,
            self.wf,
            audit,
            iteration=1,
            started=time.time() - 1.0,
            source="kilocode-interactive",
            pre_snapshot=coordinator.compute_file_snapshot(self.root),
            req_id="req-exit-1",
            rev_label="Kilo Code",
        )
        self.assertEqual(summary["verdict"], "changes_requested")
        self.assertFalse((self.wf / ".review_pending").exists())
        self.assertTrue((self.wf / ".dev_feedback_prompt.md").exists())
        sess = coordinator.load_session_state(self.wf)
        self.assertEqual(sess["state"], coordinator.STATE_CHANGES_REQUESTED)
        self.assertEqual(sess["request_id"], "req-exit-1")

    def test_watcher_reuses_open_bridge_reviewer_without_relaunch(self) -> None:
        import codex_watcher

        seen_resume: list[bool] = []
        fake_adapter = mock.MagicMock()
        fake_adapter.display_name = "Agy"
        fake_adapter.supports_session_resume = True
        fake_adapter.build_interactive_cmd.side_effect = lambda *a, **kw: (
            seen_resume.append(bool(kw.get("resume_last", False))) or ["agy"]
        )
        fake_proc = mock.MagicMock(pid=77112)
        fake_proc.poll.return_value = None

        def _fake_popen(cmd, **kwargs):
            req_id = kwargs.get("env", {}).get("A2A_REQUEST_ID", "")
            coordinator.write_done_signal(
                self.wf,
                {"status": "ok", "verdict": "changes_requested", "issue_count": 1, "request_id": req_id},
                request_id=req_id,
            )
            coordinator.atomic_write_json(
                self.wf / ".review_request.json",
                {"request_id": "agy-iter-2", "iteration": 2, "handoff_mode": "sync_hook", "timestamp": time.time()},
            )
            return fake_proc

        def _fake_bridge_inject(project_root, wf_dir, req_id, iteration, reviewer_cli, timeout_wait=None):
            coordinator.write_done_signal(
                wf_dir,
                {"status": "ok", "verdict": "approved", "issue_count": 0, "request_id": req_id},
                request_id=req_id,
            )
            return True

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                return_value=(fake_adapter, "agy.exe", {"cli": "agy", "model": "", "reasoning_effort": ""}),
            ),
            mock.patch.object(
                coordinator,
                "load_a2a_settings",
                return_value={"reviewer": {"cli": "agy"}, "developer": {"cli": "codex"}},
            ),
            mock.patch.object(codex_watcher.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(
                codex_watcher, "_trigger_open_bridge_reviewer_iteration", side_effect=_fake_bridge_inject
            ) as inj_mock,
            mock.patch.object(coordinator, "kill_process_tree"),
        ):
            rc = codex_watcher.run_interactive_pane(
                self.root, iteration=1, timeout=30, request_id="agy-iter-1", persistent=True
            )
        self.assertEqual(rc, 0)
        self.assertEqual(seen_resume, [False])
        inj_mock.assert_called_once()

    def test_interactive_reviewer_approved_with_failing_tests_bounces_once(self) -> None:
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        (self.wf / "requirement.md").write_text("# Req\n", encoding="utf-8")
        pending = self.wf / ".review_pending"
        coordinator.atomic_write_json(
            pending,
            {"request_id": "bounce-1", "iteration": 8, "reviewer_cli": "codex", "timestamp": time.time()},
        )
        coordinator.atomic_write_json(
            self.wf / ".pre_review_snapshot.json",
            coordinator.compute_file_snapshot(self.root),
        )

        bad_msg = json.dumps(
            {
                "verdict": "approved",
                "summary": "App passes; 5 stale assertions failed.",
                "tests_run": {
                    "command": "node --test",
                    "exit_code": 1,
                    "executed": 33,
                    "passed": 28,
                    "failed": 5,
                    "notes": "Obsolete tests failed.",
                },
                "issues": [],
            }
        )
        rc1, resp1 = codex_stop_review._handle_interactive_reviewer_turn(
            {"last_assistant_message": bad_msg, "stop_hook_active": False},
            self.root,
            self.wf,
            pending,
            protocol="codex",
            reviewer_cli="codex",
        )
        self.assertEqual(rc1, 0)
        self.assertEqual((resp1 or {}).get("decision"), "block")
        self.assertIn(".workflow/generated_tests/", (resp1 or {}).get("reason", ""))
        self.assertTrue(pending.exists())
        self.assertFalse((self.wf / ".review_done_bounce-1.json").exists())

        # On retry after Reviewer cleans stale tests and passes, approval succeeds cleanly
        good_msg = json.dumps(
            {
                "verdict": "approved",
                "summary": "All tests pass.",
                "tests_run": {
                    "command": "node --test",
                    "exit_code": 0,
                    "executed": 28,
                    "passed": 28,
                    "failed": 0,
                    "notes": "Clean.",
                },
                "issues": [],
            }
        )
        rc2, resp2 = codex_stop_review._handle_interactive_reviewer_turn(
            {"last_assistant_message": good_msg, "stop_hook_active": True},
            self.root,
            self.wf,
            pending,
            protocol="codex",
            reviewer_cli="codex",
        )
        self.assertEqual(rc2, 0)
        self.assertIsNone(resp2)
        self.assertFalse(pending.exists())
        done_data = json.loads((self.wf / ".review_done_bounce-1.json").read_text(encoding="utf-8"))
        self.assertEqual(done_data["verdict"], "approved")

    def test_interactive_reviewer_approved_with_low_note_and_failed_tests_bounces_once(self) -> None:
        import codex_watcher

        self.assertIn("playwright", codex_watcher._BUSY_CONSOLE_TOKENS)
        self.assertIn("chromium", codex_watcher._BUSY_CONSOLE_TOKENS)
        self.assertNotIn("kilo", codex_watcher._BUSY_CONSOLE_TOKENS)

        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        (self.wf / "requirement.md").write_text("# Browser App\n", encoding="utf-8")
        pending = self.wf / ".review_pending"
        coordinator.atomic_write_json(
            pending,
            {"request_id": "bounce-low-1", "iteration": 2, "reviewer_cli": "codex", "timestamp": time.time()},
        )
        coordinator.atomic_write_json(
            self.wf / ".pre_review_snapshot.json",
            coordinator.compute_file_snapshot(self.root),
        )
        low_note_msg = json.dumps(
            {
                "verdict": "approved",
                "summary": "Core passes; browser E2E failed without Chromium.",
                "tests_run": {
                    "command": "npx playwright test",
                    "exit_code": 1,
                    "executed": 6,
                    "passed": 2,
                    "failed": 4,
                    "notes": "Browser runtime missing.",
                },
                "issues": [
                    {
                        "severity": "low",
                        "file": "app.py",
                        "line": 1,
                        "description": "Minor spacing note.",
                        "suggested_fix": "Optional.",
                    }
                ],
            }
        )
        rc, resp = codex_stop_review._handle_interactive_reviewer_turn(
            {"last_assistant_message": low_note_msg, "stop_hook_active": False},
            self.root,
            self.wf,
            pending,
            protocol="codex",
            reviewer_cli="codex",
        )
        self.assertEqual(rc, 0)
        self.assertEqual((resp or {}).get("decision"), "block")
        self.assertIn("needs_user_input", (resp or {}).get("reason", ""))
        self.assertTrue(pending.exists())


if __name__ == "__main__":
    unittest.main()
