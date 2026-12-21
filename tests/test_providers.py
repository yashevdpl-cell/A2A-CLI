import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import coordinator
import providers


class ProvidersAndMultiCliTests(unittest.TestCase):
    def test_parse_agy_and_codex_model_catalogs(self) -> None:
        agy_out = (
            "Fetching available models...\n"
            "gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\n"
            "gemini-4-hydrogen-medium\tGemini 4 Hydrogen (Medium)\n"
        )
        agy_models = providers.AgyAdapter.parse_models_output(agy_out)
        self.assertEqual(
            [m["id"] for m in agy_models],
            ["gemini-4-hydrogen-high", "gemini-4-hydrogen-medium"],
        )

        codex_json = json.dumps(
            {
                "models": [
                    {
                        "slug": "gpt-hidden",
                        "display_name": "Hidden",
                        "visibility": "hide",
                        "supported_reasoning_levels": [{"effort": "low"}],
                    },
                    {
                        "slug": "gpt-6-luna",
                        "display_name": "GPT-6-Luna",
                        "visibility": "list",
                        "default_reasoning_level": "medium",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                        ],
                    },
                ]
            }
        )
        codex_models = providers.CodexAdapter.parse_models_json(codex_json)
        self.assertEqual(len(codex_models), 1)
        self.assertEqual(codex_models[0]["id"], "gpt-6-luna")
        self.assertEqual(codex_models[0]["reasoning_efforts"], ["low", "medium", "high"])

        gemini_out = (
            "Available Gemini Models:\n\n"
            "auto (Auto)\n"
            "  Description: Let Gemini decide\n\n"
            "gemini-2.5-pro (gemini-2.5-pro)\n"
            "  Context limit: 1M\n"
        )
        gemini_models = providers.GeminiCLIAdapter.parse_models_output(gemini_out)
        self.assertEqual([m["id"] for m in gemini_models], ["gemini-2.5-pro"])

        kilo_out = (
            "INFO service=default\n"
            "kilo/~anthropic/claude-sonnet-latest\n"
            "kilo/~openai/gpt-luna-latest\n"
        )
        kilo_models = providers.KiloCodeAdapter.parse_models_output(kilo_out)
        self.assertEqual(
            [m["id"] for m in kilo_models],
            ["kilo/~anthropic/claude-sonnet-latest", "kilo/~openai/gpt-luna-latest"],
        )

    def test_discovery_auth_failure_and_uninstalled_cli_rejected(self) -> None:
        codex = providers.CodexAdapter()
        with mock.patch.object(
            providers, "_run_probe", return_value=(1, "", "Not logged in", None)
        ):
            authed, detail, models, err = codex.check_auth_and_models("codex.exe")
        self.assertFalse(authed)
        self.assertEqual(models, [])
        self.assertIn("Not logged in", detail)
        self.assertIsNotNone(err)

        ok, msg, _ = providers.validate_role_selection(
            "codex",
            provider_status={
                "id": "codex",
                "display_name": "Codex",
                "installed": True,
                "executable": "codex.exe",
                "authenticated": False,
                "auth_detail": "Token expired",
                "models": [],
                "supports_reasoning_effort": True,
                "supported_efforts": ["medium"],
            },
        )
        self.assertFalse(ok)
        self.assertIn("authentication", msg.lower())

        ok_missing, msg_missing, _ = providers.validate_role_selection(
            "claude",
            provider_status={
                "id": "claude",
                "display_name": "Claude Code",
                "installed": False,
                "executable": None,
                "authenticated": False,
                "auth_detail": "Not installed",
                "models": [],
                "supports_reasoning_effort": True,
                "supported_efforts": ["medium"],
            },
        )
        self.assertFalse(ok_missing)
        self.assertIn("not installed", msg_missing.lower())

    def test_model_and_effort_validation_and_manual_fallback(self) -> None:
        agy_status = {
            "id": "agy",
            "display_name": "Agy",
            "installed": True,
            "executable": "agy.exe",
            "authenticated": True,
            "auth_detail": "Authenticated",
            "models": [
                {
                    "id": "gemini-4-hydrogen-high",
                    "label": "Gemini 4 Hydrogen (High)",
                    "reasoning_efforts": ["low", "medium", "high"],
                }
            ],
            "supports_reasoning_effort": True,
            "supported_efforts": ["low", "medium", "high"],
        }
        ok, _, _ = providers.validate_role_selection(
            "agy",
            model="gemini-4-hydrogen-high",
            reasoning_effort="high",
            provider_status=agy_status,
        )
        self.assertTrue(ok)

        ok_bad_m, msg_bad_m, _ = providers.validate_role_selection(
            "agy", model="nonexistent-model", provider_status=agy_status
        )
        self.assertFalse(ok_bad_m)
        self.assertIn("accessible catalog", msg_bad_m)

        ok_bad_e, msg_bad_e, _ = providers.validate_role_selection(
            "agy",
            model="gemini-4-hydrogen-high",
            reasoning_effort="ultra",
            provider_status=agy_status,
        )
        self.assertFalse(ok_bad_e)
        self.assertIn("Reasoning effort", msg_bad_e)

        # Unsupported discovery (Gemini CLI): allows Default/Auto and manual model
        gemini_status = {
            "id": "gemini",
            "display_name": "Gemini CLI",
            "installed": True,
            "executable": "gemini",
            "authenticated": None,
            "auth_detail": "Unverified",
            "models": [],
            "supports_reasoning_effort": False,
            "supported_efforts": [],
        }
        ok_man, _, _ = providers.validate_role_selection(
            "gemini", model="gemini-2.5-pro", provider_status=gemini_status
        )
        self.assertTrue(ok_man)

        ok_ge, msg_ge, _ = providers.validate_role_selection(
            "gemini", reasoning_effort="high", provider_status=gemini_status
        )
        self.assertFalse(ok_ge)
        self.assertIn("does not support reasoning effort", msg_ge)

    def test_adapter_commands_and_no_secret_storage(self) -> None:
        agy_cmd = providers.AgyAdapter().build_developer_cmd(
            "agy.exe", "Build app", model="gemini-4-hydrogen-high", reasoning_effort="high"
        )
        self.assertIn("--model", agy_cmd)
        self.assertIn("gemini-4-hydrogen-high", agy_cmd)
        self.assertIn("--effort", agy_cmd)
        self.assertIn("high", agy_cmd)
        self.assertNotIn("--dangerously-skip-permissions", agy_cmd)

        codex_cmd = providers.CodexAdapter().build_reviewer_cmd(
            "codex.exe",
            "Review app",
            model="gpt-6-luna",
            reasoning_effort="high",
            schema_rel=".workflow/audit_schema.json",
            audit_json_rel=".workflow/audit_report.json",
        )
        self.assertIn("-m", codex_cmd)
        self.assertIn("gpt-6-luna", codex_cmd)
        self.assertIn("-c", codex_cmd)
        self.assertIn('model_reasoning_effort="high"', codex_cmd)

        expected_sandbox = "danger-full-access" if os.name == "nt" else "workspace-write"
        self.assertIn(expected_sandbox, codex_cmd)
        self.assertIn('approval_policy="never"', codex_cmd)
        codex_dev_exec = providers.CodexAdapter().build_developer_cmd("codex.exe", "Fix bug")
        self.assertIn(expected_sandbox, codex_dev_exec)
        self.assertIn('approval_policy="never"', codex_dev_exec)
        codex_interactive = providers.CodexAdapter().build_interactive_cmd(
            "codex.exe", model="gpt-5.6-luna", reasoning_effort="low"
        )
        self.assertEqual(codex_interactive[0], "codex.exe")
        self.assertIn("--dangerously-bypass-hook-trust", codex_interactive)
        self.assertIn("-s", codex_interactive)
        self.assertIn(expected_sandbox, codex_interactive)
        self.assertIn("-a", codex_interactive)
        self.assertIn("on-request", codex_interactive)
        self.assertIn("-m", codex_interactive)
        self.assertIn("gpt-5.6-luna", codex_interactive)
        self.assertIn('model_reasoning_effort="low"', codex_interactive)

        codex_resume = providers.CodexAdapter().build_interactive_cmd(
            "codex.exe", resume_last=True, role="developer"
        )
        self.assertEqual(codex_resume[:2], ["codex.exe", "resume"])
        self.assertIn(expected_sandbox, codex_resume)
        agy_interactive = providers.AgyAdapter().build_interactive_cmd(
            "agy.exe", model="gemini-4-hydrogen-low", reasoning_effort="low"
        )
        self.assertEqual(
            agy_interactive,
            ["agy.exe", "--model", "gemini-4-hydrogen-low", "--effort", "low"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "a2a_config.json"
            with self.assertRaises(ValueError):
                coordinator.save_a2a_settings(
                    {
                        "developer": {"cli": "agy", "token": "secret123"},
                        "reviewer": {"cli": "codex"},
                    },
                    settings_path=cfg_path,
                )

            saved = coordinator.save_a2a_settings(
                {
                    "developer": {
                        "cli": "claude",
                        "executable": "/usr/bin/claude",
                        "model": "claude-sonnet",
                        "reasoning_effort": "medium",
                    },
                    "reviewer": {
                        "cli": "codex",
                        "executable": "codex.exe",
                        "model": "gpt-6-luna",
                        "reasoning_effort": "high",
                    },
                },
                settings_path=cfg_path,
            )
            loaded = coordinator.load_a2a_settings(settings_path=cfg_path)
            self.assertEqual(loaded, saved)

    def test_copilot_and_custom_provider_adapters(self) -> None:
        copilot_interactive = providers.CopilotAdapter().build_interactive_cmd(
            "copilot.exe", model="gpt-5", reasoning_effort="medium"
        )
        self.assertEqual(
            copilot_interactive,
            ["copilot.exe", "--model", "gpt-5", "--reasoning-effort", "medium"],
        )
        copilot_dev = providers.CopilotAdapter().build_developer_cmd(
            "copilot.exe", "Build login page", model="gpt-5", reasoning_effort="low"
        )
        self.assertEqual(
            copilot_dev,
            [
                "copilot.exe",
                "-p",
                "Build login page",
                "--allow-all-tools",
                "--model",
                "gpt-5",
                "--reasoning-effort",
                "low",
            ],
        )

        mm_interactive = providers.MiniMaxAdapter().build_interactive_cmd(
            "mcode.cmd", model="MiniMax-M2.5"
        )
        self.assertEqual(mm_interactive[0], "mcode.cmd")
        self.assertIn("--append-system-prompt", mm_interactive)
        self.assertIn("-m", mm_interactive)
        self.assertIn("MiniMax-M2.5", mm_interactive)
        mm_rev = providers.MiniMaxAdapter().build_reviewer_cmd(
            "mcode.cmd",
            "Review code",
            model="MiniMax-M2.5",
            reasoning_effort="high",
            schema_rel=".workflow/audit_schema.json",
            audit_json_rel=".workflow/audit_report.json",
        )
        self.assertEqual(mm_rev[:4], ["mcode.cmd", "exec", "--permission", "full"])
        self.assertNotIn("--output-schema", mm_rev)
        self.assertIn("--model", mm_rev)
        self.assertIn("MiniMax-M2.5", mm_rev)
        self.assertIn("--effort", mm_rev)
        self.assertIn("high", mm_rev)
        mm_rev_default = providers.MiniMaxAdapter().build_reviewer_cmd(
            "mcode.cmd", "Review code", model="", reasoning_effort="low"
        )
        self.assertNotIn("--effort", mm_rev_default)
        cop_rev_default = providers.CopilotAdapter().build_reviewer_cmd(
            "copilot", "Review code", model="", reasoning_effort="low"
        )
        self.assertNotIn("--reasoning-effort", cop_rev_default)

        kilo_interactive = providers.KiloCodeAdapter().build_interactive_cmd(
            "kilo.cmd", model="kilo/~anthropic/claude-sonnet-latest"
        )
        self.assertEqual(
            kilo_interactive,
            ["kilo.cmd", "-m", "kilo/~anthropic/claude-sonnet-latest"],
        )
        kilo_dev = providers.KiloCodeAdapter().build_developer_cmd(
            "kilo.cmd", "Build app", model="kilo/~openai/gpt-luna-latest"
        )
        self.assertEqual(
            kilo_dev,
            ["kilo.cmd", "run", "--auto", "--format", "json", "-m", "kilo/~openai/gpt-luna-latest", "Build app"],
        )
        kilo_rev_tui = providers.KiloCodeAdapter().build_interactive_cmd(
            "kilo.cmd", model="kilo/m", initial_prompt="Review", resume_last=True, role="reviewer"
        )
        self.assertIn("--auto", kilo_rev_tui)
        self.assertIn("--continue", kilo_rev_tui)
        self.assertIn("--prompt", kilo_rev_tui)

        # MiniMax config.yaml discovery & capabilities
        yaml_sample = """
provider:
  minimax:
    models:
      MiniMax-M4:
        name: M4
        thinking:
          effortOptions:
            - low
            - high
          defaultEffort: high
      MiniMax-M3:
        name: M3
    model_order:
      - MiniMax-M4
      - MiniMax-M3
    options:
      apiKey: secret-should-not-leak
"""
        mm_models = providers.MiniMaxAdapter.parse_config_yaml_models(yaml_sample)
        self.assertEqual([m["id"] for m in mm_models], ["minimax/MiniMax-M4", "minimax/MiniMax-M3"])
        self.assertEqual(mm_models[0]["reasoning_efforts"], ["low", "high"])
        mm_adapter = providers.MiniMaxAdapter()
        self.assertTrue(mm_adapter.supports_native_stop_hook)
        self.assertEqual(mm_adapter.hook_protocol, "minimax")
        self.assertEqual(mm_adapter.hook_timeout_limit_sec, 10)

        # Gemini & Copilot interactive Reviewer flags & hook protocols
        gem = providers.GeminiCLIAdapter()
        self.assertEqual(gem.hook_protocol, "gemini")
        self.assertTrue(gem.supports_native_stop_hook)
        gem_rev = gem.build_interactive_cmd("gemini.cmd", model="gemini-2.5-pro", initial_prompt="Audit", resume_last=True, role="reviewer")
        self.assertIn("--skip-trust", gem_rev)
        self.assertIn("yolo", gem_rev)
        self.assertIn("latest", gem_rev)
        cop = providers.CopilotAdapter()
        self.assertEqual(cop.hook_protocol, "copilot")
        cop_rev = cop.build_interactive_cmd("copilot.exe", model="gpt-5", reasoning_effort="medium", initial_prompt="Audit", role="reviewer")
        self.assertIn("--allow-all-tools", cop_rev)
        self.assertIn("-i", cop_rev)

        with tempfile.TemporaryDirectory() as tmp:
            custom_path = Path(tmp) / "custom_providers.json"
            custom_path.write_text(
                json.dumps(
                    [
                        {
                            "id": "mycli",
                            "display_name": "My Custom CLI",
                            "binary_names": ["mycli"],
                            "prompt_flag": "--task",
                            "model_flag": "--model",
                            "effort_flag": "--effort",
                            "supported_efforts": ["low", "high"],
                        }
                    ]
                ),
                encoding="utf-8",
            )
            try:
                providers.load_custom_providers(custom_path)
                adapter = providers.get_adapter("mycli")
                self.assertEqual(adapter.display_name, "My Custom CLI")
                cmd = adapter.build_developer_cmd(
                    "mycli.exe", "Build feature", model="custom-1", reasoning_effort="high"
                )
                self.assertEqual(
                    cmd,
                    ["mycli.exe", "--task", "Build feature", "--model", "custom-1", "--effort", "high"],
                )
            finally:
                providers.load_custom_providers(Path(tmp) / "nonexistent.json")

    def test_strict_developer_instructions_across_adapters(self) -> None:
        self.assertIn("non-destructive setup/dependency commands", providers.STRICT_DEVELOPER_INSTRUCTIONS)
        self.assertIn("ask the user for permission before running dangerous/destructive commands", providers.STRICT_DEVELOPER_INSTRUCTIONS)
        self.assertIn("NEVER create test files", providers.STRICT_DEVELOPER_INSTRUCTIONS)
        for cls, exe in (
            (providers.CodexAdapter, "codex.exe"),
            (providers.MiniMaxAdapter, "mcode.cmd"),
            (providers.ClaudeCodeAdapter, "claude"),
        ):
            adapter = cls()
            dev_cmd = adapter.build_interactive_cmd(exe, role="developer")
            rev_cmd = adapter.build_interactive_cmd(exe, role="reviewer")
            self.assertTrue(
                any(providers.STRICT_DEVELOPER_INSTRUCTIONS in str(arg) for arg in dev_cmd),
                f"{cls.__name__} missing strict developer rule in developer mode",
            )
            self.assertFalse(
                any(providers.STRICT_DEVELOPER_INSTRUCTIONS in str(arg) for arg in rev_cmd),
                f"{cls.__name__} leaked developer rule into reviewer mode",
            )

    def test_provider_discovery_cache_and_resolve_model_query(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_file = tmp_path / ".provider_cache.json"
            fake_exe = tmp_path / "codex.exe"
            fake_exe.write_text("stub", encoding="utf-8")

            status_codex = {
                "id": "codex",
                "display_name": "Codex",
                "installed": True,
                "executable": str(fake_exe),
                "authenticated": True,
                "auth_detail": "OK",
                "models": [{"id": "gpt-5.6-luna", "label": "GPT 5.6 Luna"}],
            }
            status_missing = {
                "id": "claude",
                "display_name": "Claude Code",
                "installed": False,
                "executable": None,
                "authenticated": False,
                "auth_detail": "Not installed",
                "models": [],
            }
            with (
                mock.patch.object(providers, "PROVIDER_CACHE_PATH", cache_file),
                mock.patch.object(
                    providers.ADAPTERS["codex"], "probe", return_value=status_codex
                ) as probe_codex,
                mock.patch.object(
                    providers.ADAPTERS["claude"], "probe", return_value=status_missing
                ) as probe_claude,
            ):
                # 1st call (even with executable override) probes both and saves cache
                r1 = providers.discover_all_providers(
                    executables={"codex": str(fake_exe)},
                    provider_ids={"codex", "claude"},
                )
                self.assertEqual(len(r1), 2)
                self.assertEqual(probe_codex.call_count, 1)
                self.assertEqual(probe_claude.call_count, 1)

                # 2nd call hits 24h / 5m cache without spawning subprocesses (even with matching executable override)
                r2 = providers.discover_all_providers(
                    executables={"codex": str(fake_exe)},
                    provider_ids={"codex", "claude"},
                )
                self.assertEqual(len(r2), 2)
                self.assertEqual(probe_codex.call_count, 1)
                self.assertEqual(probe_claude.call_count, 1)

                # refresh=True bypasses cache
                providers.discover_all_providers(provider_ids={"codex"}, refresh=True)
                self.assertEqual(probe_codex.call_count, 2)

            resolved, err = providers.resolve_model_query(status_codex, "luna")
            self.assertEqual(resolved, "gpt-5.6-luna")
            self.assertIsNone(err)

    def test_no_hardcoded_username_paths_and_common_bin_dirs_resolved(self) -> None:
        src = (Path(__file__).resolve().parent.parent / "cli" / "providers.py").read_text(encoding="utf-8")
        self.assertNotIn("Yash-Nanda", src)

        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            local_bin = fake_home / ".local" / "bin"
            local_bin.mkdir(parents=True, exist_ok=True)
            fake_claude = local_bin / ("claude.exe" if os.name == "nt" else "claude")
            fake_claude.write_text("stub", encoding="utf-8")
            with (
                mock.patch("pathlib.Path.home", return_value=fake_home),
                mock.patch.object(providers.shutil, "which", return_value=None),
            ):
                adapter = providers.ClaudeCodeAdapter()
                adapter.fallback_paths = (fake_claude,)
                self.assertEqual(adapter.resolve_executable(), str(fake_claude))

    def test_discover_all_providers_isolates_failing_adapter_and_probe_env_merges_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "providers_cache.json"
            bin_dir = Path(tmp) / "custom-cli-bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(providers, "PROVIDER_CACHE_PATH", cache_path):
                codex = providers.ADAPTERS["codex"]
                claude = providers.ADAPTERS["claude"]
                healthy_claude = {
                    "id": "claude",
                    "label": "Claude Code",
                    "installed": True,
                    "executable": "/usr/bin/claude",
                    "version": "1.0.0",
                    "authenticated": True,
                    "auth_detail": "OK",
                    "models": [{"id": "claude-sonnet", "label": "claude-sonnet"}],
                    "reasoning_efforts": ["low", "medium", "high"],
                    "supports_reasoning_effort": True,
                    "supports_model_selection": True,
                }
                with (
                    mock.patch.object(codex, "probe", side_effect=RuntimeError("boom")),
                    mock.patch.object(claude, "probe", return_value=healthy_claude),
                ):
                    results = providers.discover_all_providers(
                        provider_ids={"codex", "claude"}, refresh=True
                    )
                by_id = {r["id"]: r for r in results}
                self.assertFalse(by_id["codex"]["installed"])
                self.assertIn("boom", by_id["codex"].get("discovery_error", ""))
                self.assertTrue(by_id["claude"]["installed"])
                self.assertEqual(by_id["claude"]["models"][0]["id"], "claude-sonnet")

            with mock.patch.object(providers, "_common_cli_bin_dirs", return_value=[bin_dir]):
                env = providers._probe_env()
                path_val = env.get("PATH") or env.get("Path") or ""
                self.assertTrue(path_val.startswith(str(bin_dir)))

    def test_posix_login_shell_path_dirs_extracts_shell_path_markers(self) -> None:
        fake_proc = mock.Mock(
            returncode=0,
            stdout="Welcome banner\n__A2A_PATH__/opt/homebrew/bin:/Users/dev/.local/bin__A2A_END__\n",
            stderr="",
        )
        with (
            mock.patch.object(providers.os, "name", "posix"),
            mock.patch.object(providers, "_POSIX_SHELL_PATH_CACHE", None),
            mock.patch.object(providers.Path, "exists", return_value=True),
            mock.patch.object(providers.subprocess, "run", return_value=fake_proc) as mocked_run,
        ):
            dirs = providers._posix_login_shell_path_dirs()
        posix_dirs = [d.as_posix() for d in dirs]
        self.assertIn("/opt/homebrew/bin", posix_dirs)
        self.assertIn("/Users/dev/.local/bin", posix_dirs)
        self.assertGreaterEqual(mocked_run.call_count, 1)

    def test_claude_and_copilot_discover_models_and_efforts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            (fake_home / ".claude").mkdir(parents=True, exist_ok=True)
            (fake_home / ".claude" / "settings.json").write_text(
                json.dumps({"model": "claude-opus-4-6"}), encoding="utf-8"
            )
            (fake_home / ".copilot").mkdir(parents=True, exist_ok=True)
            (fake_home / ".copilot" / "config.json").write_text(
                json.dumps({"model": "gpt-5.4"}), encoding="utf-8"
            )
            claude = providers.ClaudeCodeAdapter()
            copilot = providers.CopilotAdapter()
            with (
                mock.patch("pathlib.Path.home", return_value=fake_home),
                mock.patch.object(
                    providers,
                    "_run_probe",
                    side_effect=[
                        (0, json.dumps({"loggedIn": True, "subscriptionType": "max"}), "", None),
                        (0, "1.0.128", "", None),
                        (0, '--model <m>  Model (choices: "gpt-5.4", "claude-sonnet-4.6")', "", None),
                    ],
                ),
            ):
                authed_c, msg_c, models_c, err_c = claude.check_auth_and_models("claude")
                authed_p, msg_p, models_p, err_p = copilot.check_auth_and_models("copilot")

            self.assertTrue(authed_c)
            self.assertIn("max", msg_c)
            self.assertIsNone(err_c)
            claude_ids = [m["id"] for m in models_c]
            self.assertIn("claude-opus-4-6", claude_ids)
            self.assertIn("opus", claude_ids)
            self.assertIn("sonnet", claude_ids)
            self.assertIn("high", models_c[0]["reasoning_efforts"])

            self.assertTrue(authed_p)
            self.assertIn("1.0.128", msg_p)
            self.assertIsNone(err_p)
            self.assertEqual([m["id"] for m in models_p], ["gpt-5.4", "claude-sonnet-4.6"])
            self.assertIn("xhigh", models_p[0]["reasoning_efforts"])


if __name__ == "__main__":
    unittest.main()
