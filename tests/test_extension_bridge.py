import json
from pathlib import Path
import re
import subprocess
import unittest

import a2a_toggle
from a2a_tui.themes import THEME_CATALOG

REPO_ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = REPO_ROOT / "vscode_extension"
DASH_DIR = EXT_DIR / "dashboard"


class ExtensionBridgeAndThemesTests(unittest.TestCase):
    def test_dashboard_themes_are_independent_of_tui_catalog(self) -> None:
        ts_text = (DASH_DIR / "src" / "themes.ts").read_text(encoding="utf-8")
        tui_ids = {tid for tid, _, _, _ in THEME_CATALOG}
        dash_ids = {
            "carbon-obsidian",
            "abyssal-midnight",
            "velvet-bordeaux",
            "electric-violet",
            "terminal-cyan",
            "obsidian-titanium",
            "midnight-ice",
            "eclipse-gold",
        }
        self.assertTrue(dash_ids.isdisjoint(tui_ids))
        for did in dash_ids:
            self.assertIn(f"id: '{did}'", ts_text)
        for tui_id in tui_ids:
            self.assertNotIn(f"id: '{tui_id}'", ts_text)

    def test_extension_webview_csp_assets_and_message_contracts(self) -> None:
        ext_js = (EXT_DIR / "extension.js").read_text(encoding="utf-8")
        # Built assets exist and are non-empty
        dash_js = EXT_DIR / "media" / "dashboard.js"
        dash_css = EXT_DIR / "media" / "dashboard.css"
        self.assertTrue(dash_js.is_file() and dash_js.stat().st_size > 1000)
        self.assertTrue(dash_css.is_file() and dash_css.stat().st_size > 1000)

        # CSP & localResourceRoots checks
        self.assertIn("localResourceRoots", ext_js)
        self.assertIn("asWebviewUri", ext_js)
        self.assertIn("webview.cspSource", ext_js)
        self.assertIn("script-src 'nonce-${nonce}'", ext_js)
        self.assertNotIn("https://cdn", ext_js)

        # Independent dashboard theme file does not collide with TUI or CLI theme files
        self.assertIn(".a2a_dashboard_theme", ext_js)
        self.assertNotIn(".a2a_tui_theme", ext_js)
        self.assertNotIn(".a2a_cli_theme", ext_js)

        # Every existing Webview -> Extension message handler remains intact
        for msg_type in (
            "ready",
            "refreshModels",
            "toggleGlobal",
            "toggleProject",
            "saveRole",
            "saveProjectConfig",
            "resetProjectConfig",
            "startSession",
            "resumeWorkflow",
            "cancelReview",
            "cleanSignals",
            "openAudit",
            "saveDashboardTheme",
        ):
            self.assertRegex(ext_js, rf"msg\.type === '{re.escape(msg_type)}'")
        # CLI JSON errors (like A2A OFF) surface cleanly instead of raw Node execFile stderr
        self.assertIn("parsed && typeof parsed.error === 'string'", ext_js)
        self.assertIn("const errMsg = (res.data && res.data.error) || res.stderr || 'Reset failed.'", ext_js)

    def test_sync_pairs_includes_built_dashboard_bundle_and_manifest_valid(self) -> None:
        pkg = json.loads((EXT_DIR / "package.json").read_text(encoding="utf-8"))
        cmds = {c["command"] for c in pkg["contributes"]["commands"]}
        self.assertEqual(
            cmds,
            {
                "a2aBridge.dashboard",
                "a2aBridge.menu",
                "a2aBridge.toggleMode",
                "a2aBridge.refreshModels",
                "a2aBridge.openAudit",
                "a2aBridge.startSession",
                "a2aBridge.resumeWorkflow",
                "a2aBridge.stopWorkflow",
                "a2aBridge.cancelReview",
            },
        )
        pairs = a2a_toggle.sync_pairs(REPO_ROOT)
        pair_names = {src.name for src, _ in pairs}
        self.assertIn("dashboard.js", pair_names)
        self.assertIn("dashboard.css", pair_names)

    def test_status_bar_theme_sync_animations_and_tooltip(self) -> None:
        ext_js_path = (EXT_DIR / "extension.js").as_posix()
        ext_js = (EXT_DIR / "extension.js").read_text(encoding="utf-8")
        tui_ids = {tid for tid, _, _, _ in THEME_CATALOG}
        for tui_id in tui_ids:
            self.assertNotIn(f"'{tui_id}'", ext_js)

        self.assertIn("new vscode.MarkdownString", ext_js)
        self.assertIn("md.isTrusted = true", ext_js)
        self.assertIn("md.supportThemeIcons = true", ext_js)
        self.assertNotIn("statusBarItem.warningBackground", ext_js)
        self.assertIn("donePathFor(workflowDir, requestId)", ext_js)
        self.assertIn("folders.length === 0 && req.launch_host === 'vscode'", ext_js)

        node_script = (
            "const Module = require('module');"
            "const origLoad = Module._load;"
            "Module._load = function(req, parent, isMain) {"
            "  if (req === 'vscode') return {"
            "    ThemeColor: function(id){ this.id = id; },"
            "    MarkdownString: function(v){ this.value = v || ''; },"
            "    window: { activeColorTheme: { kind: 2 } },"
            "    StatusBarAlignment: { Right: 2 }"
            "  };"
            "  return origLoad.apply(this, arguments);"
            "};"
            f"const ext = require({json.dumps(ext_js_path)});"
            "const out = {"
            "  themes: Object.keys(ext.DASHBOARD_STATUS_THEMES),"
            "  readyObsidian: ext.buildStatusBarAppearance({ themeId: 'carbon-obsidian', hostDark: true, devCli: 'copilot', revCli: 'codex' }),"
            "  readyMidnight: ext.buildStatusBarAppearance({ themeId: 'abyssal-midnight', hostDark: true, devCli: 'copilot', revCli: 'codex' }),"
            "  readyBordeauxLight: ext.buildStatusBarAppearance({ themeId: 'velvet-bordeaux', hostDark: false, devCli: 'copilot', revCli: 'codex' }),"
            "  readyBordeauxDarkHost: ext.buildStatusBarAppearance({ themeId: 'velvet-bordeaux', hostDark: true, devCli: 'copilot', revCli: 'codex' }),"
            "  offState: ext.buildStatusBarAppearance({ themeId: 'carbon-obsidian', globalDisabled: true, sessionState: { state: 'REVIEW_PENDING', iteration: 2 }, activeEntry: { reviewerCli: 'codex' }, devCli: 'copilot', revCli: 'codex' }),"
            "  devF0: ext.buildStatusBarAppearance({ themeId: 'terminal-cyan', sessionState: { state: 'DEVELOPER_ACTIVE', iteration: 2 }, devCli: 'gemini', revCli: 'codex', pulseFrame: 0 }),"
            "  devF1: ext.buildStatusBarAppearance({ themeId: 'terminal-cyan', sessionState: { state: 'DEVELOPER_ACTIVE', iteration: 2 }, devCli: 'gemini', revCli: 'codex', pulseFrame: 1 }),"
            "  revActive: ext.buildStatusBarAppearance({ themeId: 'carbon-obsidian', activeEntry: { iteration: 3, reviewerCli: 'kilocode' }, devCli: 'minimax', revCli: 'codex', pulseFrame: 2 }),"
            "  approved: ext.buildStatusBarAppearance({ themeId: 'carbon-obsidian', sessionState: { state: 'APPROVED', iteration: 2 }, devCli: 'copilot', revCli: 'codex' })"
            "};"
            "console.log(JSON.stringify(out));"
        )
        proc = subprocess.run(
            ["node", "-e", node_script],
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(proc.stdout)
        self.assertEqual(
            set(res["themes"]),
            {
                "carbon-obsidian",
                "abyssal-midnight",
                "velvet-bordeaux",
                "electric-violet",
                "terminal-cyan",
                "obsidian-titanium",
                "midnight-ice",
                "eclipse-gold",
            },
        )
        self.assertEqual(res["readyObsidian"]["color"], "#6E7BF2")
        self.assertEqual(res["readyMidnight"]["color"], "#38BDF8")
        self.assertEqual(res["readyBordeauxLight"]["color"], "#9F465E")
        self.assertEqual(res["readyBordeauxDarkHost"]["color"], "#C8798C")
        self.assertNotEqual(res["readyObsidian"]["color"], res["readyMidnight"]["color"])
        self.assertIn("OFF", res["offState"]["text"])
        self.assertIsNone(res["offState"].get("backgroundColor"))
        self.assertTrue(res["devF0"]["animated"])
        self.assertIn("$(loading~spin)", res["devF0"]["text"])
        self.assertNotEqual(res["devF0"]["text"], res["devF1"]["text"])
        self.assertTrue(res["revActive"]["animated"])
        self.assertIn("$(sync~spin)", res["revActive"]["text"])
        self.assertIn("#3", res["revActive"]["text"])
        self.assertIn("$(pass-filled)", res["approved"]["text"])
        self.assertIn("--interactive-pane --persistent", ext_js)
        self.assertIn("function resumeWorkflow()", ext_js)
        self.assertIn("buildInteractiveReviewerLaunch(revCli, revCfg, shortPrompt, resumeLast)", ext_js)
        self.assertIn(".stop_requested", ext_js)

    def test_sync_pairs_supports_multi_ide_extension_dirs(self) -> None:
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp_home:
            home = Path(tmp_home)
            (home / ".antigravity-ide" / "extensions").mkdir(parents=True, exist_ok=True)
            (home / ".cursor" / "extensions").mkdir(parents=True, exist_ok=True)
            with mock.patch("pathlib.Path.home", return_value=home):
                dirs = a2a_toggle._ide_extension_dirs(REPO_ROOT)
                pairs = a2a_toggle.sync_pairs(REPO_ROOT)
            dir_strs = {str(d) for d in dirs}
            self.assertIn(str(home / ".vscode" / "extensions" / "a2a-orchestrator.a2a-multi-cli-0.2.13"), dir_strs)
            self.assertIn(str(home / ".antigravity-ide" / "extensions" / "a2a-orchestrator.a2a-multi-cli-0.2.13"), dir_strs)
            self.assertIn(str(home / ".cursor" / "extensions" / "a2a-orchestrator.a2a-multi-cli-0.2.13"), dir_strs)
            dst_strs = {str(dst) for _, dst in pairs}
            self.assertIn(str(home / ".antigravity-ide" / "extensions" / "a2a-orchestrator.a2a-multi-cli-0.2.13" / "extension.js"), dst_strs)
            self.assertIn(str(home / ".cursor" / "extensions" / "a2a-orchestrator.a2a-multi-cli-0.2.13" / "extension.js"), dst_strs)

    def test_extension_exposes_unified_stop_workflow(self) -> None:
        ext_js = (REPO_ROOT / "vscode_extension" / "extension.js").read_text(encoding="utf-8")
        self.assertIn("async function stopActiveWorkflow()", ext_js)
        self.assertIn("msg.type === 'stopWorkflow'", ext_js)
        self.assertIn("a2aBridge.stopWorkflow", ext_js)
        self.assertIn("['stop', '--workdir', targetCwd]", ext_js)

    def test_extension_never_injects_watcher_cmd_into_stale_tab(self) -> None:
        ext_js = (REPO_ROOT / "vscode_extension" / "extension.js").read_text(encoding="utf-8")
        self.assertIn("if (useWatcherPane) {", ext_js)
        # Reusing a stale tab when watcher heartbeat is dead must not sendText(watcherCmd) into it.
        stale_block = ext_js.split("if (hasLiveTab && !req.mock) {", 1)[1].split("if (prevEntry) {", 1)[0]
        self.assertNotIn("sendText(watcherCmd", stale_block)

    def test_cli_discovery_node_module_discovers_parses_and_reconciles_without_python(self) -> None:
        import tempfile

        disc_js_path = (EXT_DIR / "cli_discovery.js").as_posix()
        ext_js = (EXT_DIR / "extension.js").read_text(encoding="utf-8")
        self.assertIn("require('./cli_discovery')", ext_js)
        self.assertIn("discoverProviders({", ext_js)
        self.assertIn("cliDiscovery.saveRoleConfig", ext_js)
        self.assertIn("cli_discovery.js", {src.name for src, _ in a2a_toggle.sync_pairs(REPO_ROOT)})

        with tempfile.TemporaryDirectory() as tmp:
            node_script = (
                "const fs = require('fs');"
                "const path = require('path');"
                f"const disc = require({json.dumps(disc_js_path)});"
                f"const cfgDir = {json.dumps(Path(tmp).as_posix())};"
                "const agy = disc.parseAgyModelsOutput('gemini-4\\tGemini 4\\ngpt-6\\tGPT-6\\n');"
                "const codex = disc.parseCodexModelsJson('log\\n{\"models\":[{\"slug\":\"gpt-5.6\",\"display_name\":\"GPT 5.6\",\"supported_reasoning_levels\":[{\"effort\":\"high\"}]}]}');"
                "const gem = disc.parseGeminiModelsOutput('Available models:\\ngemini-2.5-pro (Pro)\\nauto (Auto)\\n');"
                "const kilo = disc.parseKiloModelsOutput('INFO init\\nopenai/gpt-5\\nanthropic/claude\\n');"
                "const claudeAuth = disc.parseClaudeAuthStatusSummary(JSON.stringify({ loggedIn: true, subscriptionType: 'max' }), '');"
                "const claudeModels = disc.getClaudeAvailableModels(cfgDir);"
                "const copilotModels = disc.parseCopilotHelpModels('--model <m> (choices: \"gpt-5.4\", \"claude-sonnet-4.6\")', cfgDir);"
                "const rec = disc.reconcileSettingsFromProviders(["
                "  { id: 'agy', installed: false, executable: null },"
                "  { id: 'codex', installed: false, executable: null },"
                "  { id: 'claude', installed: true, executable: '/opt/homebrew/bin/claude' },"
                "  { id: 'gemini', installed: true, executable: '/usr/local/bin/gemini' }"
                "], { configDir: cfgDir, forceInit: true });"
                "const nowSec = Math.floor(Date.now() / 1000);"
                "fs.writeFileSync(path.join(cfgDir, 'providers_cache.json'), JSON.stringify({"
                "  agy: { ts: nowSec, status: { id: 'agy', installed: false, executable: null, authenticated: false, models: [] } },"
                "  codex: { ts: nowSec, status: { id: 'codex', installed: false, executable: null, authenticated: false, models: [] } },"
                "  gemini: { ts: nowSec, status: { id: 'gemini', installed: true, executable: '/usr/local/bin/gemini', authenticated: true, models: gem } },"
                "  claude: { ts: nowSec, status: { id: 'claude', installed: true, executable: '/opt/homebrew/bin/claude', authenticated: true, models: [] } },"
                "  copilot: { ts: nowSec, status: { id: 'copilot', installed: false, executable: null, authenticated: false, models: [] } },"
                "  minimax: { ts: nowSec, status: { id: 'minimax', installed: false, executable: null, authenticated: false, models: [] } },"
                "  kilocode: { ts: nowSec, status: { id: 'kilocode', installed: false, executable: null, authenticated: false, models: [] } }"
                "}));"
                "(async () => {"
                "  const saved = await disc.saveRoleConfig({ role: 'reviewer', cli: 'gemini', model: 'gemini-2.5-pro', configDir: cfgDir });"
                "  const bad = await disc.saveRoleConfig({ role: 'reviewer', cli: 'gemini', model: 'nonexistent', configDir: cfgDir });"
                "  console.log(JSON.stringify({ agy, codex, gem, kilo, claudeAuth, claudeModels, copilotModels, rec, saved, bad }));"
                "})();"
            )
            proc = subprocess.run(
                ["node", "-e", node_script],
                capture_output=True,
                text=True,
                check=True,
            )
            out = json.loads(proc.stdout)
            self.assertEqual([m["id"] for m in out["agy"]], ["gemini-4", "gpt-6"])
            self.assertEqual(out["codex"][0]["id"], "gpt-5.6")
            self.assertEqual([m["id"] for m in out["gem"]], ["gemini-2.5-pro"])
            self.assertEqual([m["id"] for m in out["kilo"]], ["openai/gpt-5", "anthropic/claude"])
            self.assertTrue(out["claudeAuth"][0])
            self.assertIn("max", out["claudeAuth"][1])
            self.assertIn("opus", [m["id"] for m in out["claudeModels"]])
            self.assertIn("high", out["claudeModels"][0]["reasoning_efforts"])
            self.assertEqual([m["id"] for m in out["copilotModels"]], ["gpt-5.4", "claude-sonnet-4.6"])
            self.assertEqual(out["rec"]["developer"]["cli"], "claude")
            self.assertEqual(out["rec"]["reviewer"]["cli"], "gemini")
            self.assertTrue(out["saved"]["ok"])
            self.assertEqual(out["saved"]["settings"]["reviewer"]["model"], "gemini-2.5-pro")
            self.assertFalse(out["bad"]["ok"])


if __name__ == "__main__":
    unittest.main()
