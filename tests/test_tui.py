import asyncio
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import a2a_toggle
import coordinator
import providers
from a2a_tui import backend, launch_tui, textual_available, themes


MOCK_CATALOGS = [
    {
        "id": "codex",
        "display_name": "Codex",
        "installed": True,
        "executable": "codex.exe",
        "authenticated": True,
        "auth_detail": "OK (2 models)",
        "discovery_supported": True,
        "discovery_error": None,
        "models": [
            {"id": "gpt-6-luna", "label": "GPT-6 Luna", "reasoning_efforts": ["low", "medium", "high"]},
            {"id": "gpt-5.4", "label": "GPT-5.4", "reasoning_efforts": ["low", "high"]},
        ],
        "supported_efforts": ["low", "medium", "high"],
    },
    {
        "id": "copilot",
        "display_name": "Copilot CLI",
        "installed": True,
        "executable": "copilot.exe",
        "authenticated": True,
        "auth_detail": "Authenticated",
        "discovery_supported": False,
        "discovery_error": None,
        "models": [],
        "supported_efforts": [],
    },
    {
        "id": "minimax",
        "display_name": "MiniMax",
        "installed": True,
        "executable": "mcode.cmd",
        "authenticated": True,
        "auth_detail": "Ready",
        "discovery_supported": False,
        "discovery_error": None,
        "models": [],
        "supported_efforts": ["low", "high"],
    },
]


class _TuiEnvMixin:
    def _setup_temp_env(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.cfg = root / "cfg"
        self.proj = root / "proj"
        self.cfg.mkdir(parents=True, exist_ok=True)
        (self.proj / ".workflow").mkdir(parents=True, exist_ok=True)

        self._orig = {
            "coord_cfg": coordinator.CONFIG_DIR,
            "coord_settings": coordinator.A2A_SETTINGS_PATH,
            "coord_stats": coordinator.STATS_PATH,
            "prov_cache": providers.PROVIDER_CACHE_PATH,
            "tog_cfg": a2a_toggle.CFG_DIR,
            "tog_hooks": a2a_toggle.HOOKS_DIR,
            "tog_hjson": a2a_toggle.HOOKS_JSON,
            "tog_dis": a2a_toggle.DISABLED_FLAG,
            "tog_ra": a2a_toggle.RULE_ACTIVE,
            "tog_rd": a2a_toggle.RULE_DISABLED,
            "tog_ba": a2a_toggle.BRIDGE_ALIVE,
            "tog_br": a2a_toggle.BRIDGE_REQUESTS_DIR,
            "tog_log": a2a_toggle.LOG_PATH,
            "tog_cdh": a2a_toggle.CODEX_HOOKS_DIR,
            "tog_chj": a2a_toggle.CODEX_HOOKS_JSON,
            "tog_csj": a2a_toggle.CLAUDE_SETTINGS_JSON,
            "tog_cop": a2a_toggle.COPILOT_HOOK_JSON,
            "tog_mm": a2a_toggle.MINIMAX_HOOKS_JSON,
            "tog_gem": a2a_toggle.GEMINI_SETTINGS_JSON,
            "tog_kilo": a2a_toggle.KILO_PLUGIN_JS,
            "tui_theme": themes._THEME_PREF_PATH,
        }

        coordinator.CONFIG_DIR = self.cfg
        coordinator.A2A_SETTINGS_PATH = self.cfg / "a2a_config.json"
        coordinator.STATS_PATH = self.cfg / "stats.jsonl"
        providers.PROVIDER_CACHE_PATH = self.cfg / ".provider_cache.json"
        themes._THEME_PREF_PATH = self.cfg / ".a2a_tui_theme"
        a2a_toggle.CFG_DIR = self.cfg
        a2a_toggle.HOOKS_DIR = self.cfg / "hooks"
        a2a_toggle.HOOKS_JSON = self.cfg / "hooks.json"
        a2a_toggle.DISABLED_FLAG = self.cfg / "a2a_disabled"
        a2a_toggle.RULE_ACTIVE = self.cfg / "rules" / "codex_handoff.md"
        a2a_toggle.RULE_DISABLED = self.cfg / "rules" / "codex_handoff.md.disabled"
        a2a_toggle.BRIDGE_ALIVE = self.cfg / "vscode_bridge_alive.json"
        a2a_toggle.BRIDGE_REQUESTS_DIR = self.cfg / "bridge_requests"
        a2a_toggle.LOG_PATH = self.cfg / "logs" / "a2a.log"
        a2a_toggle.CODEX_HOOKS_DIR = root / "codex" / "hooks"
        a2a_toggle.CODEX_HOOKS_JSON = root / "codex" / "hooks.json"
        a2a_toggle.CLAUDE_SETTINGS_JSON = root / "claude" / "settings.json"
        a2a_toggle.COPILOT_HOOK_JSON = root / "copilot" / "hooks" / "a2a_review.json"
        a2a_toggle.MINIMAX_HOOKS_JSON = root / "minimax" / "hooks.json"
        a2a_toggle.GEMINI_SETTINGS_JSON = root / "gemini" / "settings.json"
        a2a_toggle.KILO_PLUGIN_JS = root / "kilo" / "plugins" / "a2a_review.js"

        coordinator.save_a2a_settings(
            {
                "developer": {"cli": "codex", "executable": "codex.exe", "model": "gpt-6-luna", "reasoning_effort": "low"},
                "reviewer": {"cli": "copilot", "executable": "copilot.exe", "model": "", "reasoning_effort": ""},
            }
        )
        (self.proj / ".workflow" / "requirement.md").write_text("# Build App\nCreate CLI.\n", encoding="utf-8")
        coordinator.atomic_write_json(
            self.proj / ".workflow" / "audit_report.json",
            {
                "verdict": "changes_requested",
                "summary": "Found 1 bug in handler.",
                "tests_run": {
                    "command": "pytest",
                    "exit_code": 1,
                    "executed": 3,
                    "passed": 2,
                    "failed": 1,
                    "notes": "",
                },
                "issues": [
                    {
                        "severity": "high",
                        "file": "app.py",
                        "line": 14,
                        "description": "Division by zero on empty divisor",
                        "suggested_fix": "Guard against zero divisor",
                    }
                ],
            },
        )
        (self.proj / ".workflow" / "audit.md").write_text("# Audit\nHigh issue at app.py:14.\n", encoding="utf-8")
        self.cfg.joinpath("logs").mkdir(parents=True, exist_ok=True)
        a2a_toggle.LOG_PATH.write_text("[2026-12-11] [coordinator] Started review iteration 1\n", encoding="utf-8")

    def _teardown_temp_env(self) -> None:
        coordinator.CONFIG_DIR = self._orig["coord_cfg"]
        coordinator.A2A_SETTINGS_PATH = self._orig["coord_settings"]
        coordinator.STATS_PATH = self._orig["coord_stats"]
        providers.PROVIDER_CACHE_PATH = self._orig["prov_cache"]
        a2a_toggle.CFG_DIR = self._orig["tog_cfg"]
        a2a_toggle.HOOKS_DIR = self._orig["tog_hooks"]
        a2a_toggle.HOOKS_JSON = self._orig["tog_hjson"]
        a2a_toggle.DISABLED_FLAG = self._orig["tog_dis"]
        a2a_toggle.RULE_ACTIVE = self._orig["tog_ra"]
        a2a_toggle.RULE_DISABLED = self._orig["tog_rd"]
        a2a_toggle.BRIDGE_ALIVE = self._orig["tog_ba"]
        a2a_toggle.BRIDGE_REQUESTS_DIR = self._orig["tog_br"]
        a2a_toggle.LOG_PATH = self._orig["tog_log"]
        a2a_toggle.CODEX_HOOKS_DIR = self._orig["tog_cdh"]
        a2a_toggle.CODEX_HOOKS_JSON = self._orig["tog_chj"]
        a2a_toggle.CLAUDE_SETTINGS_JSON = self._orig["tog_csj"]
        a2a_toggle.COPILOT_HOOK_JSON = self._orig["tog_cop"]
        a2a_toggle.MINIMAX_HOOKS_JSON = self._orig["tog_mm"]
        a2a_toggle.GEMINI_SETTINGS_JSON = self._orig["tog_gem"]
        a2a_toggle.KILO_PLUGIN_JS = self._orig["tog_kilo"]
        themes._THEME_PREF_PATH = self._orig["tui_theme"]
        self._tmp.cleanup()


class TuiBackendAndFallbackTests(_TuiEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._setup_temp_env()

    def tearDown(self) -> None:
        self._teardown_temp_env()

    def test_backend_snapshot_plain_fallback_log_tailer_and_no_color(self) -> None:
        snap = backend.load_workspace_snapshot(self.proj)
        self.assertEqual(snap.settings["developer"]["cli"], "codex")
        self.assertEqual(snap.settings["reviewer"]["cli"], "copilot")
        self.assertEqual(snap.verdict, "changes_requested")
        self.assertEqual(len(snap.issues), 1)
        self.assertTrue(snap.global_enabled)

        # LogTailer incremental poll
        tailer = backend.LogTailer(a2a_toggle.LOG_PATH)
        init = tailer.read_initial(max_lines=50)
        self.assertEqual(len(init), 1)
        with a2a_toggle.LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write("[2026-12-11] [ERROR] Test suite failed\n")
        added = tailer.poll_new_lines()
        self.assertEqual(len(added), 1)
        self.assertEqual(backend.classify_log_severity(added[0]), "ERR")

        # Validated config mutation & reset & role swap & global/project toggle
        ok_cfg, _ = backend.set_project_config_key(self.proj, "timeout", "180")
        self.assertTrue(ok_cfg)
        self.assertEqual(coordinator.load_project_config(self.proj / ".workflow")["timeout"], 180)
        ok_rst, _ = backend.reset_project_config(self.proj)
        self.assertTrue(ok_rst)
        self.assertEqual(coordinator.load_project_config(self.proj / ".workflow")["timeout"], 600)
        bad_cfg, _ = backend.set_project_config_key(self.proj, "timeout", "99999")
        self.assertFalse(bad_cfg)

        ok_swap, _ = backend.swap_roles()
        self.assertTrue(ok_swap)
        self.assertEqual(coordinator.load_a2a_settings()["developer"]["cli"], "copilot")

        ok_proj, _ = backend.toggle_project_mode(self.proj)
        self.assertTrue(ok_proj)
        self.assertFalse(backend.load_workspace_snapshot(self.proj).project_enabled)

        # NO_COLOR + A2A_ASCII render safely without Rich color tags
        with mock.patch.dict(os.environ, {"NO_COLOR": "1", "A2A_ASCII": "1"}, clear=False):
            badge = themes.status_badge("ok", "PASS")
            self.assertEqual(badge, "[+ PASS]")
            self.assertEqual(themes.sym("✓", "+"), "+")

        # `a2a tui --no-tui` CLI fallback emits plain summary
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with (
            mock.patch.object(backend, "discover_providers", return_value=MOCK_CATALOGS),
            mock.patch("sys.stdout", out_buf),
            mock.patch("sys.stderr", err_buf),
        ):
            rc = a2a_toggle.main(["tui", "--workdir", str(self.proj), "--no-tui"])
        self.assertEqual(rc, 0)
        out_txt = out_buf.getvalue()
        self.assertIn("A2A Status (plain mode):", out_txt)
        self.assertIn("Division by zero", out_txt)

        # Simulated missing textual dependency gracefully degrades without crashing
        out_fb = io.StringIO()
        err_fb = io.StringIO()
        with (
            mock.patch("a2a_tui.textual_available", return_value=False),
            mock.patch.object(backend, "discover_providers", return_value=MOCK_CATALOGS),
            mock.patch("sys.stdout", out_fb),
            mock.patch("sys.stderr", err_fb),
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
        ):
            rc_fb = launch_tui(self.proj, no_tui=False)
        self.assertEqual(rc_fb, 0)
        self.assertIn("falling back to plain mode", err_fb.getvalue())
        self.assertIn("A2A Status (plain mode):", out_fb.getvalue())


@unittest.skipUnless(textual_available(), "Textual/Rich not installed")
class TuiInteractivePilotTests(_TuiEnvMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._setup_temp_env()

    def tearDown(self) -> None:
        self._teardown_temp_env()

    async def test_pilot_navigation_breakpoints_picker_wizard_and_headless_stream(self) -> None:
        await asyncio.wait_for(self._run_pilot_flow(), timeout=45.0)

    async def _run_pilot_flow(self) -> None:
        from a2a_tui.app import A2ATuiApp
        from a2a_tui.screens import IssueDetailModal, RolePickerModal, SetupWizardScreen, ThemePickerModal

        with mock.patch.object(backend, "discover_providers", return_value=MOCK_CATALOGS):
            app = A2ATuiApp(workdir=self.proj)
            async with app.run_test(size=(130, 38), notifications=True) as pilot:
                await pilot.pause()
                self.assertTrue(app.screen.has_class("is-wide"))
                self.assertEqual(app._snapshot.settings["developer"]["cli"], "codex")

                # 1. Switch tabs 2 -> 3 -> 4 -> 1
                await pilot.press("2")
                await pilot.pause()
                self.assertEqual(app.query_one("#main-tabs").active, "tab-logs")
                await pilot.press("f")
                self.assertFalse(app.query_one("#logs-pane").follow_enabled)

                await pilot.press("3")
                await pilot.pause()
                self.assertEqual(app.query_one("#main-tabs").active, "tab-audit")
                issues_table = app.query_one("#audit-issues-table")
                self.assertEqual(issues_table.row_count, 1)
                issues_table.focus()
                await pilot.press("enter")
                await pilot.pause()
                self.assertIsInstance(app.screen, IssueDetailModal)
                await pilot.press("escape")
                await pilot.pause()
                self.assertEqual(len(app.screen_stack), 1)

                await pilot.press("4")
                await pilot.pause(0.1)
                self.assertEqual(app.query_one("#main-tabs").active, "tab-providers")
                self.assertEqual(app.query_one("#providers-table").row_count, 3)
                self.assertGreater(app.query_one("#project-config-table").row_count, 4)
                for bid in (
                    "#btn-probe-refresh",
                    "#btn-edit-config",
                    "#btn-reset-config",
                    "#btn-clean-signals",
                    "#btn-toggle-global",
                    "#btn-toggle-proj",
                    "#btn-run-doctor",
                ):
                    btn = app.query_one(bid)
                    self.assertLessEqual(btn.region.right, app.screen.size.width, msg=f"{bid}: {btn.region}")
                    self.assertGreater(
                        btn.region.width,
                        4,
                        msg=f"{bid}: {btn.region} active={app.query_one('#main-tabs').active}",
                    )
                await pilot.resize_terminal(100, 28)
                await pilot.pause(0.05)
                for bid in ("#btn-probe-refresh", "#btn-run-doctor", "#btn-pick-dev", "#btn-swap-roles"):
                    self.assertLessEqual(app.query_one(bid).region.right, app.screen.size.width)

                # 2. Responsive layout breakpoints (Standard -> Narrow -> TooSmall -> Wide)
                await pilot.resize_terminal(90, 26)
                await pilot.pause()
                self.assertTrue(app.screen.has_class("is-standard"))

                await pilot.resize_terminal(64, 24)
                await pilot.pause()
                self.assertTrue(app.screen.has_class("is-narrow"))

                await pilot.resize_terminal(48, 12)
                await pilot.pause()
                self.assertTrue(app.screen.has_class("is-too-small"))

                await pilot.resize_terminal(130, 38)
                await pilot.pause()
                self.assertTrue(app.screen.has_class("is-wide"))

                # 3. Role Picker modal validates and saves MiniMax as Reviewer
                await pilot.press("1")
                await pilot.press("v")
                await pilot.pause()
                self.assertIsInstance(app.screen, RolePickerModal)
                app.screen.query_one("#picker-cli").value = "minimax"
                await pilot.pause()
                app.screen.query_one("#picker-save").scroll_visible(animate=False)
                await pilot.pause()
                await pilot.click("#picker-save")
                await pilot.pause()
                self.assertEqual(len(app.screen_stack), 1)
                self.assertEqual(coordinator.load_a2a_settings()["reviewer"]["cli"], "minimax")

                # 4. Setup Wizard configures Developer=minimax -> Next -> Reviewer=copilot -> Save
                await pilot.press("w")
                await pilot.pause()
                self.assertIsInstance(app.screen, SetupWizardScreen)
                app.screen.query_one("#wiz-cli").value = "minimax"
                await pilot.pause()
                app.screen.query_one("#wiz-next").scroll_visible(animate=False)
                await pilot.pause()
                await pilot.click("#wiz-next")  # Step 1 -> Step 2
                await pilot.pause()
                app.screen.query_one("#wiz-cli").value = "copilot"
                await pilot.pause()
                app.screen.query_one("#wiz-next").scroll_visible(animate=False)
                await pilot.pause()
                await pilot.click("#wiz-next")  # Save & Apply
                await pilot.pause()
                saved = coordinator.load_a2a_settings()
                self.assertEqual(saved["developer"]["cli"], "minimax")
                self.assertEqual(saved["reviewer"]["cli"], "copilot")

                # 5. Global toggle + Swap + Help + Theme + Headless workflow streaming
                await pilot.press("s")
                await pilot.pause()
                self.assertEqual(coordinator.load_a2a_settings()["developer"]["cli"], "copilot")

                await pilot.press("a")
                await pilot.pause()
                self.assertTrue(a2a_toggle.DISABLED_FLAG.exists())
                await pilot.press("a")
                await pilot.pause()
                self.assertFalse(a2a_toggle.DISABLED_FLAG.exists())

                await pilot.press("question_mark")
                await pilot.pause()
                self.assertGreater(len(app.screen_stack), 1)
                await pilot.press("escape")
                await pilot.pause()

                await pilot.press("ctrl+t")
                await pilot.pause()
                self.assertIsInstance(app.screen, ThemePickerModal)
                theme_list = app.screen.query_one("#theme-option-list")
                light_idx = next(
                    i for i, (tid, _, _, _) in enumerate(themes.THEME_CATALOG) if tid == themes.LIGHT_THEME_NAME
                )
                theme_list.highlighted = light_idx
                await pilot.pause()
                app.clear_notifications()
                app.screen.query_one("#theme-apply").scroll_visible(animate=False)
                await pilot.pause()
                await pilot.click("#theme-apply")
                await pilot.pause(0.1)
                self.assertEqual(len(app.screen_stack), 1)
                self.assertEqual(app.theme, themes.LIGHT_THEME_NAME)

                # Launch Headless workflow via modal with mocked Popen streaming
                fake_proc = mock.MagicMock()
                fake_proc.stdout = iter(["[MockCoordinator] Iteration 1 running...\n", "[MockCoordinator] Passed!\n"])
                fake_proc.wait.return_value = 0
                fake_proc.poll.return_value = 0
                with mock.patch("a2a_tui.app.subprocess.Popen", return_value=fake_proc) as mock_popen:
                    await pilot.press("r")
                    await pilot.pause(0.05)
                    app.screen.query_one("#launch-prompt").value = "Build CLI calculator"
                    app.screen.query_one("#launch-go").scroll_visible(animate=False)
                    await pilot.pause()
                    await pilot.click("#launch-go")
                    for _ in range(10):
                        await pilot.pause(0.05)
                        if len(app.screen_stack) == 1 and mock_popen.call_count > 0:
                            break
                    self.assertEqual(
                        len(app.screen_stack),
                        1,
                        msg=f"Modal did not close: {getattr(app.screen.query_one('#launch-error', None), 'content', '') if len(app.screen_stack) > 1 else ''}",
                    )
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                mock_popen.assert_called_once()
                log_lines = app.query_one("#logs-pane")._all_lines
                self.assertTrue(any("MockCoordinator" in ln for ln in log_lines))

                # Open Stop confirmation modal (`x`) and cancel safely (`Esc`)
                await pilot.press("x")
                await pilot.pause()
                self.assertGreater(len(app.screen_stack), 1)
                await pilot.press("escape")
                await pilot.pause()
                self.assertEqual(len(app.screen_stack), 1)

                # Clean quit via Ctrl+C when idle
                await pilot.press("ctrl+c")
                await pilot.pause()


if __name__ == "__main__":
    unittest.main()
