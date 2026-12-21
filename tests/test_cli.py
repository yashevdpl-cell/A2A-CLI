import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import a2a_toggle
import coordinator
import providers


FAKE_CATALOGS = [
    {
        "id": "agy",
        "display_name": "Agy",
        "installed": True,
        "executable": "agy.exe",
        "authenticated": True,
        "auth_detail": "Authenticated (2 models)",
        "discovery_supported": True,
        "discovery_error": None,
        "models": [
            {
                "id": "gemini-4-hydrogen-high",
                "label": "Gemini 4 Hydrogen (High)",
                "reasoning_efforts": ["low", "medium", "high"],
                "default_effort": "",
            },
            {
                "id": "gemini-4-hydrogen-medium",
                "label": "Gemini 4 Hydrogen (Medium)",
                "reasoning_efforts": ["low", "medium", "high"],
                "default_effort": "",
            },
        ],
        "supports_manual_model": True,
        "supports_reasoning_effort": True,
        "supported_efforts": ["low", "medium", "high"],
    },
    {
        "id": "codex",
        "display_name": "Codex",
        "installed": True,
        "executable": "codex.exe",
        "authenticated": True,
        "auth_detail": "Logged in using ChatGPT",
        "discovery_supported": True,
        "discovery_error": None,
        "models": [
            {
                "id": "gpt-6-luna",
                "label": "GPT-6-Luna",
                "reasoning_efforts": ["low", "medium", "high", "xhigh"],
                "default_effort": "medium",
            }
        ],
        "supports_manual_model": True,
        "supports_reasoning_effort": True,
        "supported_efforts": ["low", "medium", "high", "xhigh"],
    },
    {
        "id": "gemini",
        "display_name": "Gemini CLI",
        "installed": False,
        "executable": None,
        "authenticated": False,
        "auth_detail": "Not installed",
        "discovery_supported": False,
        "discovery_error": "CLI not installed.",
        "models": [],
        "supports_manual_model": True,
        "supports_reasoning_effort": False,
        "supported_efforts": [],
    },
    {
        "id": "claude",
        "display_name": "Claude Code",
        "installed": False,
        "executable": None,
        "authenticated": False,
        "auth_detail": "Not installed",
        "discovery_supported": False,
        "discovery_error": "CLI not installed.",
        "models": [],
        "supports_manual_model": True,
        "supports_reasoning_effort": True,
        "supported_efforts": ["low", "medium", "high"],
    },
]


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj = self.root / "sample_proj"
        self.proj.mkdir(parents=True, exist_ok=True)
        self.cfg = self.root / "_cfg"
        self.hooks_dir = self.cfg / "hooks"
        self.rules_dir = self.cfg / "rules"
        self.hooks_dir.mkdir(parents=True, exist_ok=True)
        self.rules_dir.mkdir(parents=True, exist_ok=True)

        self.hooks_json = self.cfg / "hooks.json"
        self.hooks_json.write_text(
            json.dumps({"codex-auto-review": {"enabled": True}}, indent=2),
            encoding="utf-8",
        )
        (self.rules_dir / "codex_handoff.md").write_text("# Rule\n", encoding="utf-8")

        self._patches = [
            mock.patch.object(a2a_toggle, "CFG_DIR", self.cfg),
            mock.patch.object(a2a_toggle, "HOOKS_DIR", self.hooks_dir),
            mock.patch.object(a2a_toggle, "HOOKS_JSON", self.hooks_json),
            mock.patch.object(a2a_toggle, "DISABLED_FLAG", self.cfg / "a2a_disabled"),
            mock.patch.object(a2a_toggle, "RULE_ACTIVE", self.rules_dir / "codex_handoff.md"),
            mock.patch.object(a2a_toggle, "RULE_DISABLED", self.rules_dir / "codex_handoff.md.disabled"),
            mock.patch.object(a2a_toggle, "BRIDGE_ALIVE", self.cfg / "vscode_bridge_alive.json"),
            mock.patch.object(a2a_toggle, "BRIDGE_REQUESTS_DIR", self.cfg / "bridge_requests"),
            mock.patch.object(a2a_toggle, "STATS_PATH", self.cfg / "a2a_stats.jsonl"),
            mock.patch.object(a2a_toggle, "RECENT_MODELS_PATH", self.cfg / ".a2a_recent.json"),
            mock.patch.object(a2a_toggle, "LOG_PATH", self.cfg / "logs" / "a2a.log"),
            mock.patch.object(a2a_toggle, "CODEX_HOOKS_DIR", self.root / "_codex" / "hooks"),
            mock.patch.object(a2a_toggle, "CODEX_HOOKS_JSON", self.root / "_codex" / "hooks.json"),
            mock.patch.object(a2a_toggle, "CLAUDE_SETTINGS_JSON", self.root / "_claude" / "settings.json"),
            mock.patch.object(a2a_toggle, "COPILOT_HOOK_JSON", self.root / "_copilot" / "hooks" / "a2a_review.json"),
            mock.patch.object(a2a_toggle, "MINIMAX_HOOKS_JSON", self.root / "_minimax" / "hooks.json"),
            mock.patch.object(a2a_toggle, "GEMINI_SETTINGS_JSON", self.root / "_gemini" / "settings.json"),
            mock.patch.object(a2a_toggle, "KILO_PLUGIN_JS", self.root / "_kilo" / "plugins" / "a2a_review.js"),
            mock.patch.object(a2a_toggle, "LOCAL_BIN_DIR", self.root / "_bin"),
            mock.patch.object(a2a_toggle, "VSCODE_EXT_DIR", self.root / "_ext"),
            mock.patch.object(a2a_toggle, "_vscode_ext_dir", return_value=self.root / "_ext"),
            mock.patch.object(coordinator, "CONFIG_DIR", self.cfg),
            mock.patch.object(coordinator, "BRIDGE_REGISTRY_DIR", self.cfg / "bridges"),
            mock.patch.object(coordinator, "STATS_PATH", self.cfg / "a2a_stats.jsonl"),
            mock.patch.object(coordinator, "LOG_PATH", self.cfg / "logs" / "a2a.log"),
            mock.patch.object(coordinator, "A2A_SETTINGS_PATH", self.cfg / "a2a_config.json"),
            mock.patch.object(providers, "discover_all_providers", return_value=FAKE_CATALOGS),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _run_cli(self, *args: str) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            rc = a2a_toggle.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_help_and_typo_suggestion(self) -> None:
        rc, out, _ = self._run_cli("help")
        self.assertEqual(rc, 0)
        self.assertIn("Manage A2A", out)

        rc_sub, out_sub, _ = self._run_cli("help", "config")
        self.assertEqual(rc_sub, 0)
        self.assertIn("config", out_sub)

        rc_typo, _, err_typo = self._run_cli("statu")
        self.assertEqual(rc_typo, 2)
        self.assertIn("Did you mean 'status'?", err_typo)

    def test_on_off_status_json(self) -> None:
        rc, out, _ = self._run_cli("off", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["mode"], "off")

        rc, out, _ = self._run_cli("status", "--workdir", str(self.proj), "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["global_mode"], "off")

        rc, out, _ = self._run_cli("on", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["mode"], "on")

        rc, out, _ = self._run_cli("status", "--workdir", str(self.proj), "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["global_mode"], "on")
        self.assertTrue(data["project_enabled"])
        self.assertEqual(data["developer"]["cli"], "agy")
        self.assertEqual(data["reviewer"]["cli"], "codex")

    def test_interactive_on_wizard_and_configure_and_models(self) -> None:
        # Interactive wizard: select Agy (1), model #2 (2), effort high (4),
        # then Codex (2), model #2 (2 -> gpt-6-luna), effort high (4)
        inputs = iter(["1", "2", "4", "2", "2", "4"])
        with mock.patch("builtins.input", side_effect=lambda _: next(inputs)):
            rc, out, err = self._run_cli("on")
        self.assertEqual(rc, 0, msg=err)
        self.assertIn("A2A mode is now ON", out)

        saved = coordinator.load_a2a_settings()
        self.assertEqual(saved["developer"]["model"], "gemini-4-hydrogen-high")
        self.assertEqual(saved["developer"]["reasoning_effort"], "high")
        self.assertEqual(saved["reviewer"]["model"], "gpt-6-luna")
        self.assertEqual(saved["reviewer"]["reasoning_effort"], "high")

        # Partial reconfiguration without re-running full setup
        rc_cfg, out_cfg, _ = self._run_cli(
            "configure", "--role", "developer", "--cli", "agy", "--model", "gemini-4-hydrogen-medium", "--effort", "medium", "--json"
        )
        self.assertEqual(rc_cfg, 0)
        cfg_data = json.loads(out_cfg)
        self.assertTrue(cfg_data["ok"])
        self.assertEqual(cfg_data["settings"]["developer"]["model"], "gemini-4-hydrogen-medium")
        self.assertEqual(cfg_data["settings"]["reviewer"]["model"], "gpt-6-luna")

        # Reject enabling when auth fails
        broken_catalogs = [dict(c) for c in FAKE_CATALOGS]
        broken_catalogs[1] = {**broken_catalogs[1], "authenticated": False, "auth_detail": "Expired"}
        with mock.patch.object(providers, "discover_all_providers", return_value=broken_catalogs):
            rc_fail, out_fail, _ = self._run_cli("on", "--json")
        self.assertEqual(rc_fail, 1)
        self.assertIn("authentication", json.loads(out_fail)["error"].lower())

        # Models command
        rc_mod, out_mod, _ = self._run_cli("models", "--json")
        self.assertEqual(rc_mod, 0)
        self.assertEqual(len(json.loads(out_mod)["providers"]), len(FAKE_CATALOGS))

        # Claude Stop hook registration & cleanup preserves user settings
        claude_settings = self.root / "_claude" / "settings.json"
        claude_settings.parent.mkdir(parents=True, exist_ok=True)
        claude_settings.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        a2a_toggle.sync_developer_hooks({"developer": {"cli": "claude"}}, enabled=True)
        saved_claude = json.loads(claude_settings.read_text(encoding="utf-8"))
        self.assertEqual(saved_claude["theme"], "dark")
        self.assertTrue(saved_claude["hooks"]["Stop"])
        a2a_toggle.sync_developer_hooks({"developer": {"cli": "claude"}}, enabled=False)
        cleaned_claude = json.loads(claude_settings.read_text(encoding="utf-8"))
        self.assertNotIn("hooks", cleaned_claude)

        # Interactive 'a2a dev' launches configured Developer CLI TUI with model/effort
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (
                        providers.CodexAdapter(),
                        "codex.exe",
                        {"cli": "codex", "executable": "codex.exe", "model": "gpt-5.6-luna", "reasoning_effort": "low"},
                    ),
                    (
                        providers.AgyAdapter(),
                        "agy.exe",
                        {"cli": "agy", "executable": "agy.exe", "model": "gemini-4-hydrogen-low", "reasoning_effort": "low"},
                    ),
                ],
            ),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as mocked_run,
        ):
            rc_tui, _, _ = self._run_cli("dev", "--workdir", str(self.proj))
        self.assertEqual(rc_tui, 0)
        launched_cmd = mocked_run.call_args.args[0]
        self.assertEqual(launched_cmd[0], "codex.exe")
        self.assertIn("--dangerously-bypass-hook-trust", launched_cmd)
        self.assertIn("gpt-5.6-luna", launched_cmd)
        self.assertIn('model_reasoning_effort="low"', launched_cmd)

        # Prompted 'a2a dev "Build app"' delegates to coordinator.main
        with mock.patch.object(coordinator, "main", return_value=0) as mocked_coord:
            rc_dev, _, _ = self._run_cli("dev", "Build app", "--workdir", str(self.proj))
        self.assertEqual(rc_dev, 0)
        self.assertIn("Build app", mocked_coord.call_args.args[0])

        # Interactive 'a2a dev' with minimax launches real interactive TUI directly without input() interception
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (
                        providers.MiniMaxAdapter(),
                        "mcode.cmd",
                        {"cli": "minimax", "executable": "mcode.cmd", "model": "minimax/MiniMax-M4", "reasoning_effort": "high"},
                    ),
                    (
                        providers.CopilotAdapter(),
                        "copilot.exe",
                        {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""},
                    ),
                ],
            ),
            mock.patch("builtins.input", side_effect=AssertionError("Must not intercept with input()")),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as mocked_mm_run,
        ):
            rc_mm_tui, _, _ = self._run_cli("dev", "--workdir", str(self.proj))
        self.assertEqual(rc_mm_tui, 0)
        mm_cmd = mocked_mm_run.call_args.args[0]
        self.assertEqual(mm_cmd[0], "mcode.cmd")
        self.assertIn("minimax/MiniMax-M4", mm_cmd)

    def test_config_project_report_clean_logs(self) -> None:
        rc, _, _ = self._run_cli("config", "set", "reviewer_profile", "qa", "--workdir", str(self.proj))
        self.assertEqual(rc, 0)

        rc, out, _ = self._run_cli("config", "get", "reviewer_profile", "--workdir", str(self.proj))
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "qa")

        rc, _, _ = self._run_cli("config", "set", "max_iterations", "5", "--workdir", str(self.proj))
        self.assertEqual(rc, 0)
        rc, out, _ = self._run_cli("config", "get", "max_iterations", "--workdir", str(self.proj))
        self.assertEqual(out.strip(), "5")

        # Interactive `a2a config edit` changes max_iterations, toggles preflight_checks, then quits
        cfg_inputs = iter(["max_iterations", "3", "preflight_checks", "q"])
        with mock.patch("builtins.input", side_effect=lambda _: next(cfg_inputs)):
            rc_edit, out_edit, _ = self._run_cli("config", "edit", "--workdir", str(self.proj))
        self.assertEqual(rc_edit, 0)
        self.assertIn("Saved max_iterations = 3", out_edit)
        updated_cfg = coordinator.load_project_config(self.proj / ".workflow")
        self.assertEqual(updated_cfg["max_iterations"], 3)
        self.assertFalse(updated_cfg["preflight_checks"])
        self._run_cli("config", "reset", "--workdir", str(self.proj))

        rc, out, _ = self._run_cli("project", "off", "--workdir", str(self.proj), "--json")
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(out)["enabled"])
        rc, out, _ = self._run_cli("project", "on", "--workdir", str(self.proj), "--json")
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["enabled"])

        wf = self.proj / ".workflow"
        coordinator.finalize_audit_outputs(
            self.proj,
            wf,
            {
                "verdict": "approved",
                "summary": "All good.",
                "tests_run": {
                    "command": "pytest",
                    "exit_code": 0,
                    "executed": 2,
                    "passed": 2,
                    "failed": 0,
                    "notes": "",
                },
                "issues": [],
            },
            iteration=1,
            duration_sec=0.2,
            source="mock",
            mock=True,
        )
        rc, out, _ = self._run_cli("report", "--workdir", str(self.proj))
        self.assertEqual(rc, 0)
        self.assertIn("PASSED (APPROVED)", out)

        (wf / ".review_pending").write_text("{}", encoding="utf-8")
        rc, _, _ = self._run_cli("clean", "--workdir", str(self.proj), "--all")
        self.assertEqual(rc, 0)
        self.assertFalse((wf / ".review_pending").exists())
        self.assertFalse((wf / "history" / "audit_iter_1.json").exists())

        coordinator.append_log("cli", "Test log entry for logs command")
        rc, out, _ = self._run_cli("logs", "--tail", "10")
        self.assertEqual(rc, 0)
        self.assertIn("Test log entry", out)

    def test_doctor_exit_code_nonzero_when_unhealthy(self) -> None:
        rc_fail, out_fail, _ = self._run_cli("doctor", "--source", str(Path(__file__).resolve().parent.parent), "--json")
        self.assertEqual(rc_fail, 1)
        data = json.loads(out_fail)
        self.assertFalse(data["healthy"])
        self.assertGreater(data["issues"], 0)

    def test_fast_on_use_swap_setup_fuzzy_and_removed_commands(self) -> None:
        # Fuzzy scoring orders prefix < substring < subsequence
        s_pref = a2a_toggle._fuzzy_score("fl", "flash-pro")
        s_sub = a2a_toggle._fuzzy_score("fl", "my-flash")
        s_seq = a2a_toggle._fuzzy_score("fl", "fast_llm")
        self.assertIsNotNone(s_pref)
        self.assertIsNotNone(s_sub)
        self.assertIsNotNone(s_seq)
        self.assertLess(s_pref, s_sub)
        self.assertLess(s_sub, s_seq)
        self.assertIsNone(a2a_toggle._fuzzy_score("zzz", "flash"))

        # First save settings via quick 1-line `a2a use` with partial model + @effort
        rc_use, out_use, err_use = self._run_cli("use", "codex:luna@low", "agy:hydrogen-medium")
        self.assertEqual(rc_use, 0, msg=err_use)
        self.assertIn("codex", out_use)
        saved = coordinator.load_a2a_settings()
        self.assertEqual(saved["developer"]["cli"], "codex")
        self.assertEqual(saved["developer"]["model"], "gpt-6-luna")
        self.assertEqual(saved["developer"]["reasoning_effort"], "low")
        self.assertEqual(saved["reviewer"]["cli"], "agy")
        self.assertEqual(saved["reviewer"]["model"], "gemini-4-hydrogen-medium")

        # Subsequent `a2a on` with existing config runs instantaneously without calling input()
        with mock.patch("builtins.input", side_effect=AssertionError("a2a on must not prompt when config exists")):
            rc_fast, out_fast, err_fast = self._run_cli("on")
        self.assertEqual(rc_fast, 0, msg=err_fast)
        self.assertIn("A2A mode is now ON", out_fast)

        # `a2a swap` flips developer <-> reviewer cleanly
        rc_swap, _, err_swap = self._run_cli("swap", "--json")
        self.assertEqual(rc_swap, 0, msg=err_swap)
        swapped = coordinator.load_a2a_settings()
        self.assertEqual(swapped["developer"]["cli"], "agy")
        self.assertEqual(swapped["reviewer"]["cli"], "codex")

        # `a2a setup` still opens interactive picker even when config already exists
        setup_inputs = iter(["2", "2", "1", "1"])  # Change Dev only -> Codex (2) -> Default (1) -> Default (1)
        with mock.patch("builtins.input", side_effect=lambda _: next(setup_inputs)):
            rc_setup, out_setup, err_setup = self._run_cli("setup")
        self.assertEqual(rc_setup, 0, msg=err_setup)
        self.assertIn("A2A Multi-CLI Setup", out_setup)

        # Removed dumb/redundant commands fail cleanly with exit code 2
        for removed in ("run", "watch", "review", "init", "stats"):
            rc_rm, _, _ = self._run_cli(removed)
            self.assertEqual(rc_rm, 2, msg=f"Expected removed command '{removed}' to return 2")

    def test_stop_and_resume_checkpoints_across_clis(self) -> None:
        wf = self.proj / ".workflow"
        wf.mkdir(parents=True, exist_ok=True)
        (wf / "requirement.md").write_text("# Build calculator\n", encoding="utf-8")
        (self.proj / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")

        # 1. `a2a stop` clears .review_pending, writes error .review_done.json with matching request_id,
        # removes pending bridge request for proj, and records INTERRUPTED checkpoint.
        coordinator.transition_session_state(
            wf,
            coordinator.STATE_REVIEW_PENDING,
            iteration=2,
            request_id="req-stop-2",
            active_role="reviewer",
        )
        coordinator.atomic_write_json(
            wf / ".review_pending",
            {"request_id": "req-stop-2", "iteration": 2, "reviewer_cli": "copilot", "timestamp": 100.0},
        )
        bridge_dir = self.cfg / "bridge_requests"
        bridge_dir.mkdir(parents=True, exist_ok=True)
        proj_req = bridge_dir / "req-stop-2.json"
        coordinator.atomic_write_json(proj_req, {"id": "req-stop-2", "cwd": str(self.proj)})

        rc_stop, out_stop, err_stop = self._run_cli("stop", "--workdir", str(self.proj), "--json")
        self.assertEqual(rc_stop, 0, msg=err_stop)
        stop_data = json.loads(out_stop)
        self.assertTrue(stop_data["stopped"])
        self.assertEqual(stop_data["session_state"]["state"], coordinator.STATE_INTERRUPTED)
        self.assertEqual(stop_data["session_state"]["interrupted_from"], coordinator.STATE_REVIEW_PENDING)
        self.assertFalse((wf / ".review_pending").exists())
        self.assertFalse(proj_req.exists())
        done_err = json.loads((wf / ".review_done.json").read_text(encoding="utf-8"))
        self.assertEqual(done_err["request_id"], "req-stop-2")
        self.assertEqual(done_err["status"], "error")

        # 2. `a2a resume` from interrupted REVIEW_PENDING re-runs review directly at Iteration 2
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch.object(a2a_toggle, "_run_post_interactive_review_loop", return_value=0) as mock_loop,
        ):
            rc_res_rev, _, err_res_rev = self._run_cli("resume", "--workdir", str(self.proj))
        self.assertEqual(rc_res_rev, 0, msg=err_res_rev)
        self.assertEqual(mock_loop.call_args.kwargs["start_iteration"], 2)

        # 3. `a2a resume` from CHANGES_REQUESTED when fixes were NOT yet written resumes Developer CLI
        snap = coordinator.compute_file_snapshot(self.proj)
        coordinator.atomic_write_json(wf / ".last_reviewed_snapshot.json", snap)
        coordinator.transition_session_state(
            wf, coordinator.STATE_CHANGES_REQUESTED, iteration=1, active_role="developer"
        )
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch.object(a2a_toggle, "_launch_interactive_dev_loop", return_value=0) as mock_dev,
        ):
            rc_res_dev, _, err_res_dev = self._run_cli("resume", "--workdir", str(self.proj))
        self.assertEqual(rc_res_dev, 0, msg=err_res_dev)
        self.assertTrue(mock_dev.call_args.kwargs["resume_last"])

        # 4. If Developer ALREADY edited calc.py after rejection, `a2a resume` jumps straight to Review Iteration 2
        (self.proj / "calc.py").write_text("def add(a, b): return float(a) + float(b)\n", encoding="utf-8")
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch.object(a2a_toggle, "_run_post_interactive_review_loop", return_value=0) as mock_loop2,
        ):
            rc_res_fixed, _, err_res_fixed = self._run_cli("resume", "--workdir", str(self.proj))
        self.assertEqual(rc_res_fixed, 0, msg=err_res_fixed)
        self.assertEqual(mock_loop2.call_args.kwargs["start_iteration"], 2)

    def test_stop_kills_active_pid_and_resume_headless_passes_requirement(self) -> None:
        wf = self.proj / ".workflow"
        wf.mkdir(parents=True, exist_ok=True)
        req_path = wf / "requirement.md"
        req_path.write_text("# App\n", encoding="utf-8")

        # 1. `a2a stop` terminates tracked live process tree in .active_pid.json
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=str(self.proj),
        )
        try:
            coordinator.atomic_write_json(
                wf / ".active_pid.json",
                {"pid": child.pid, "label": "DummyReviewer", "started_at": time.time()},
            )
            rc_stop, _, err_stop = self._run_cli("stop", "--workdir", str(self.proj))
            self.assertEqual(rc_stop, 0, msg=err_stop)
            exit_rc = child.wait(timeout=6)
            self.assertIsNotNone(exit_rc)
            self.assertFalse((wf / ".active_pid.json").exists())
            self.assertTrue((wf / ".stop_requested").exists())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)

        # 2. `a2a resume --headless` passes --requirement .workflow/requirement.md and clears .stop_requested
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch.object(coordinator, "main", return_value=0) as mock_main,
        ):
            rc_hl, _, err_hl = self._run_cli("resume", "--workdir", str(self.proj), "--headless")
        self.assertEqual(rc_hl, 0, msg=err_hl)
        self.assertFalse((wf / ".stop_requested").exists())
        passed_args = mock_main.call_args[0][0]
        self.assertIn("--requirement", passed_args)
        req_idx = passed_args.index("--requirement")
        self.assertEqual(Path(passed_args[req_idx + 1]).resolve(), req_path.resolve())

        # 3. `a2a resume --headless` fails clearly if .workflow/requirement.md is missing
        req_path.unlink()
        with mock.patch.object(
            coordinator,
            "resolve_role_runtime",
            side_effect=[
                (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
            ],
        ):
            rc_no_req, _, err_no_req = self._run_cli("resume", "--workdir", str(self.proj), "--headless")
        self.assertEqual(rc_no_req, 1)
        self.assertIn("requirement.md", err_no_req)

    def test_os_root_blocked_home_allowed_and_interrupted_dev_skips_review(self) -> None:
        fs_root = Path(Path.home().anchor)
        self.assertIsNotNone(coordinator.is_unsafe_project_root(fs_root))
        self.assertIsNone(coordinator.is_unsafe_project_root(Path.home()))
        self.assertIsNone(coordinator.is_unsafe_project_root(self.proj))
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch.object(coordinator, "compute_file_snapshot", side_effect=AssertionError("should not snapshot root dir")),
        ):
            rc_dev, out_dev, err_dev = self._run_cli("dev", "--workdir", str(fs_root))
            rc_res, out_res, err_res = self._run_cli("resume", "--workdir", str(fs_root))
        self.assertEqual(rc_dev, 1)
        self.assertEqual(rc_res, 1)
        self.assertIn("filesystem root", out_dev + err_dev)
        self.assertIn("filesystem root", out_res + err_res)

        # If Developer CLI is interrupted / exits non-zero, post-exit review must NOT run
        (self.proj / "app.py").write_text("print('partial')\n", encoding="utf-8")
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=130)),
            mock.patch.object(
                a2a_toggle,
                "_run_post_interactive_review_loop",
                side_effect=AssertionError("interrupted dev must not launch reviewer"),
            ),
        ):
            rc_abort, out_abort, _ = self._run_cli("dev", "--workdir", str(self.proj))
        self.assertEqual(rc_abort, 130)
        self.assertIn("Skipping Reviewer", out_abort)
        self.assertEqual(
            coordinator.load_session_state(self.proj / ".workflow").get("state"),
            coordinator.STATE_INTERRUPTED,
        )

    def test_reset_command_clears_stuck_workflow_even_when_off(self) -> None:
        wf = self.proj / ".workflow"
        wf.mkdir(parents=True, exist_ok=True)
        (wf / "config.json").write_text('{"timeout": 120}\n', encoding="utf-8")
        (wf / "requirement.md").write_text("# Req\n", encoding="utf-8")
        (wf / "audit.md").write_text("# Audit\n", encoding="utf-8")
        (wf / "audit_report.json").write_text('{"verdict": "changes_requested"}\n', encoding="utf-8")
        coordinator.transition_session_state(wf, coordinator.STATE_CHANGES_REQUESTED, iteration=2)

        # Should still work even when global A2A is OFF
        self._run_cli("off", "--json")
        rc, out, err = self._run_cli("reset", "--workdir", str(self.proj), "--yes", "--json")
        self.assertEqual(rc, 0, msg=err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["preserved"], ["config.json"])
        self.assertTrue((wf / "config.json").exists())
        self.assertFalse((wf / "audit.md").exists())
        self.assertFalse((wf / "requirement.md").exists())
        self.assertFalse((wf / "session_state.json").exists())

    def test_dev_exit_skips_post_review_when_already_approved(self) -> None:
        (self.proj / "app.py").write_text("print('done')\n", encoding="utf-8")
        wf = self.proj / ".workflow"
        wf.mkdir(parents=True, exist_ok=True)
        (wf / "requirement.md").write_text("# App\n", encoding="utf-8")
        (wf / "audit.md").write_text(
            "# Copilot Audit Report (Iteration 1)\n\n- **Verdict:** PASSED (APPROVED)\n- **Summary:** Ok.\n",
            encoding="utf-8",
        )
        audit_mtime = (wf / "audit.md").stat().st_mtime
        os.utime(self.proj / "app.py", (audit_mtime - 5.0, audit_mtime - 5.0))

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.KiloCodeAdapter(), "kilo.cmd", {"cli": "kilocode", "executable": "kilo.cmd", "model": "", "reasoning_effort": ""}),
                    (providers.CopilotAdapter(), "copilot.exe", {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)),
            mock.patch.object(
                a2a_toggle,
                "_run_post_interactive_review_loop",
                side_effect=AssertionError("already-approved dev exit must not re-run reviewer"),
            ),
        ):
            rc = a2a_toggle.handle_dev(None, None, self.proj, 0, 300)
        self.assertEqual(rc, 0)

    def test_dev_exit_skips_post_review_for_hook_based_cli(self) -> None:
        (self.proj / "app.py").write_text("print('work in progress')\n", encoding="utf-8")
        wf = self.proj / ".workflow"
        wf.mkdir(parents=True, exist_ok=True)
        (wf / "requirement.md").write_text("# App\n", encoding="utf-8")

        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.KiloCodeAdapter(), "kilo.cmd", {"cli": "kilocode", "executable": "kilo.cmd", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)),
            mock.patch.object(
                a2a_toggle,
                "_run_post_interactive_review_loop",
                side_effect=AssertionError("hook-based dev CLI /exit must not launch post-exit reviewer"),
            ),
        ):
            rc = a2a_toggle.handle_dev(None, None, self.proj, 0, 300)
        self.assertEqual(rc, 0)

    def test_fresh_hooks_created_for_agy_codex_claude_and_models_allowed_when_off(self) -> None:
        self.hooks_json.unlink(missing_ok=True)
        a2a_toggle.sync_developer_hooks(
            {"developer": {"cli": "agy"}, "reviewer": {"cli": "codex"}},
            enabled=True,
        )
        self.assertTrue(self.hooks_json.exists())
        agy_data = json.loads(self.hooks_json.read_text(encoding="utf-8"))
        self.assertTrue(agy_data["codex-auto-review"]["enabled"])
        self.assertGreaterEqual(agy_data["codex-auto-review"]["Stop"][0]["timeout"], 900)

        self.assertTrue(a2a_toggle.CODEX_HOOKS_JSON.exists())
        codex_data = json.loads(a2a_toggle.CODEX_HOOKS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(codex_data["hooks"]["Stop"][0]["hooks"][0]["timeout"], 900)
        self.assertEqual(codex_data["hooks"]["UserPromptSubmit"][0]["hooks"][0]["timeout"], 15)
        if os.name == "nt":
            stop_cmd = codex_data["hooks"]["Stop"][0]["hooks"][0]["command"]
            pre_cmd = codex_data["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
            self.assertFalse(stop_cmd.startswith('"'), f"Quoted Windows Codex hook breaks PowerShell: {stop_cmd}")
            self.assertFalse(pre_cmd.startswith('"'), f"Quoted Windows Codex hook breaks PowerShell: {pre_cmd}")

        a2a_toggle.sync_developer_hooks(
            {"developer": {"cli": "claude"}, "reviewer": {"cli": "agy"}},
            enabled=True,
        )
        claude_data = json.loads(a2a_toggle.CLAUDE_SETTINGS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(claude_data["hooks"]["Stop"][0]["hooks"][0]["timeout"], 900)

        self._run_cli("off", "--json")
        rc_m, out_m, err_m = self._run_cli("models", "--json")
        self.assertEqual(rc_m, 0, msg=err_m)
        data_m = json.loads(out_m)
        self.assertTrue(any(p.get("id") == "agy" and p.get("installed") for p in data_m["providers"]))

        rc_txt, out_txt, err_txt = self._run_cli("models")
        self.assertEqual(rc_txt, 0, msg=err_txt)
        self.assertIn("Agy", out_txt)
        self.assertNotIn("Claude Code", out_txt)
        self.assertNotIn("Gemini CLI", out_txt)

    def test_models_refresh_reconciles_uninstalled_default_clis(self) -> None:
        coordinator.save_a2a_settings(
            {
                "version": 2,
                "developer": {"cli": "agy", "executable": "", "model": "old-m", "reasoning_effort": "high"},
                "reviewer": {"cli": "codex", "executable": "", "model": "old-r", "reasoning_effort": ""},
            }
        )
        fake_results = [
            {
                "id": "agy",
                "label": "Agy",
                "installed": False,
                "executable": None,
                "authenticated": False,
                "models": [],
                "reasoning_efforts": [],
            },
            {
                "id": "codex",
                "label": "Codex",
                "installed": False,
                "executable": None,
                "authenticated": False,
                "models": [],
                "reasoning_efforts": [],
            },
            {
                "id": "claude",
                "label": "Claude Code",
                "installed": True,
                "executable": "/usr/local/bin/claude",
                "authenticated": True,
                "models": [{"id": "claude-sonnet", "label": "claude-sonnet"}],
                "reasoning_efforts": ["low", "medium", "high"],
            },
            {
                "id": "gemini",
                "label": "Gemini CLI",
                "installed": True,
                "executable": "/usr/local/bin/gemini",
                "authenticated": True,
                "models": [{"id": "gemini-2.5-pro", "label": "gemini-2.5-pro"}],
                "reasoning_efforts": ["low", "medium", "high"],
            },
        ]
        with mock.patch.object(providers, "discover_all_providers", return_value=fake_results):
            rc, out, err = self._run_cli("models", "--refresh", "--json")
        self.assertEqual(rc, 0, msg=err)
        self.assertEqual(len(json.loads(out)["providers"]), len(fake_results))

        saved = coordinator.load_a2a_settings()
        self.assertEqual(saved["developer"]["cli"], "claude")
        self.assertEqual(saved["developer"]["executable"], "/usr/local/bin/claude")
        self.assertEqual(saved["developer"]["model"], "")
        self.assertEqual(saved["reviewer"]["cli"], "gemini")
        self.assertEqual(saved["reviewer"]["executable"], "/usr/local/bin/gemini")
        self.assertTrue(a2a_toggle.CLAUDE_SETTINGS_JSON.exists())

        # Preserves user model when roles are already installed
        saved["developer"]["model"] = "claude-sonnet"
        coordinator.save_a2a_settings(saved)
        with mock.patch.object(providers, "discover_all_providers", return_value=fake_results):
            rc2, _, err2 = self._run_cli("models", "--refresh", "--json")
        self.assertEqual(rc2, 0, msg=err2)
        preserved = coordinator.load_a2a_settings()
        self.assertEqual(preserved["developer"]["cli"], "claude")
        self.assertEqual(preserved["developer"]["model"], "claude-sonnet")

    def test_resume_reviewer_opens_dev_cli_while_reviewing_in_vscode(self) -> None:
        wf = self.proj / ".workflow"
        wf.mkdir(parents=True, exist_ok=True)
        (wf / "requirement.md").write_text("# App\n", encoding="utf-8")
        (self.proj / "app.py").write_text("print('hi')\n", encoding="utf-8")
        coordinator.atomic_write_json(
            wf / ".dev_session.json",
            {"active": False, "developer_session_id": "dev-sid-123"},
        )
        coordinator.transition_session_state(
            wf,
            coordinator.STATE_INTERRUPTED,
            iteration=1,
            interrupted_from=coordinator.STATE_REVIEW_PENDING,
            active_role="reviewer",
            developer={"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
            reviewer={"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
        )

        # User switched reviewer from codex -> gemini and clicks Resume Reviewer
        with (
            mock.patch.object(
                coordinator,
                "resolve_role_runtime",
                side_effect=[
                    (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                    (providers.GeminiCLIAdapter(), "gemini.cmd", {"cli": "gemini", "executable": "gemini.cmd", "model": "", "reasoning_effort": ""}),
                ],
            ),
            mock.patch.object(a2a_toggle, "is_bridge_alive", return_value=True),
            mock.patch(
                "codex_stop_review.delegate_to_vscode_bridge",
                autospec=True,
                return_value={"request_id": "r1", "async": True},
            ) as mock_bridge,
            mock.patch.object(a2a_toggle, "_launch_interactive_dev_loop", return_value=0) as mock_dev,
        ):
            rc, _, err = self._run_cli("resume", "--workdir", str(self.proj))

        self.assertEqual(rc, 0, msg=err)
        self.assertTrue(mock_bridge.called)
        b_kwargs = mock_bridge.call_args.kwargs
        self.assertTrue(b_kwargs["async_handoff"])
        self.assertFalse(b_kwargs["resume_session"])
        self.assertTrue(mock_dev.called)
        d_kwargs = mock_dev.call_args.kwargs
        self.assertTrue(d_kwargs["resume_last"])
        self.assertEqual(d_kwargs["initial_prompt"], "")
        self.assertTrue(d_kwargs["review_in_progress"])
        self.assertEqual(
            json.loads((wf / ".hook_state.json").read_text(encoding="utf-8")),
            {"iteration": 1},
        )

        # Verify _launch_interactive_dev_loop(review_in_progress=True) preserves review state & dev_session_id
        coordinator.transition_session_state(
            wf,
            coordinator.STATE_REVIEW_PENDING,
            iteration=1,
            request_id="req-keep-1",
            active_role="reviewer",
        )
        coordinator.atomic_write_json(
            wf / ".review_pending",
            {"request_id": "req-keep-1", "iteration": 1, "reviewer_cli": "gemini", "timestamp": 1.0},
        )
        with (
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as mock_run,
            mock.patch.object(a2a_toggle, "_enable_a2a_flags"),
        ):
            rc_dev = a2a_toggle._launch_interactive_dev_loop(
                self.proj,
                {"version": 2, "developer": {"cli": "codex"}, "reviewer": {"cli": "gemini"}},
                providers.CodexAdapter(),
                "codex.exe",
                {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""},
                providers.GeminiCLIAdapter(),
                {"cli": "gemini", "executable": "gemini.cmd", "model": "", "reasoning_effort": ""},
                max_iterations=0,
                timeout=300,
                initial_prompt="",
                resume_last=True,
                start_iteration=1,
                review_in_progress=True,
            )
        self.assertEqual(rc_dev, 0)
        launched_cmd = mock_run.call_args[0][0]
        self.assertEqual(launched_cmd[:3], ["codex.exe", "resume", "--last"])
        st_after = coordinator.load_session_state(wf)
        self.assertEqual(st_after["state"], coordinator.STATE_REVIEW_PENDING)
        self.assertEqual(st_after["active_role"], "reviewer")
        self.assertTrue((wf / ".review_pending").exists())


if __name__ == "__main__":
    unittest.main()
