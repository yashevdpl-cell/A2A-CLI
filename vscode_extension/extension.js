const vscode = require('vscode');
const { execFile, execFileSync } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const cliDiscovery = require('./cli_discovery');

const CONFIG_DIR = path.join(os.homedir(), '.gemini', 'config');
const ALIVE_PATH = path.join(CONFIG_DIR, 'vscode_bridge_alive.json');
const BRIDGES_DIR = path.join(CONFIG_DIR, 'bridges');
const BRIDGE_REG_PATH = path.join(BRIDGES_DIR, `window_${process.pid}.json`);
const LEGACY_REQUEST_PATH = path.join(CONFIG_DIR, 'vscode_bridge_request.json');
const REQUESTS_DIR = path.join(CONFIG_DIR, 'bridge_requests');
const WATCHER_SCRIPT = path.join(CONFIG_DIR, 'hooks', 'codex_watcher.py');
const TOGGLE_SCRIPT = path.join(CONFIG_DIR, 'hooks', 'a2a_toggle.py');
const A2A_CONFIG_PATH = path.join(CONFIG_DIR, 'a2a_config.json');
const LOG_PATH = path.join(CONFIG_DIR, 'logs', 'a2a.log');
const DISABLED_FLAG = path.join(CONFIG_DIR, 'a2a_disabled');
const HOOKS_JSON = path.join(CONFIG_DIR, 'hooks.json');
const RULE_ACTIVE = path.join(CONFIG_DIR, 'rules', 'codex_handoff.md');
const RULE_DISABLED = path.join(CONFIG_DIR, 'rules', 'codex_handoff.md.disabled');
const DASHBOARD_THEME_PATH = path.join(CONFIG_DIR, '.a2a_dashboard_theme');
const EXT_SYNC_STAMP = path.join(CONFIG_DIR, '.ext_sync_version');
const EXT_INSTALL_STAMP = path.join(CONFIG_DIR, '.ext_install_path');

// Map normalized project cwd -> { cwd, terminal, iteration, requestId, reviewerCli, handoffMode, activeReview, lastAuditMtime }
const terminalsByCwd = new Map();
const devTerminalsByCwd = new Map();
const handledIds = new Set();
const terminalSendQueues = new WeakMap();
const deliveredAsyncRequestIds = new Set();
let statusBarItem = null;
let statusBarDotItem = null;
let statusPulseTimer = null;
let statusPulseFrame = 0;
let outputChannel = null;
let dashboardPanel = null;
let cachedProviders = null;
let providersInFlight = null;
let lastProvidersError = '';
let cachedPythonExe = null;
let extensionRootPath = __dirname;

function readJsonSafe(filePath) {
  try {
    if (!fs.existsSync(filePath)) return null;
    const raw = fs.readFileSync(filePath, 'utf8').replace(/^\uFEFF/, '');
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function isWatcherHeartbeatFresh(cwd) {
  if (!cwd) return false;
  try {
    const hb = path.join(cwd, '.workflow', '.watcher_heartbeat');
    if (!fs.existsSync(hb)) return false;
    const tsVal = parseFloat(fs.readFileSync(hb, 'utf8').trim());
    return Number.isFinite(tsVal) && Date.now() / 1000 - tsVal <= 10.0;
  } catch {
    return false;
  }
}

function psQuote(value) {
  return "'" + String(value).replace(/'/g, "''") + "'";
}

function posixQuote(value) {
  return "'" + String(value).replace(/'/g, "'\\''") + "'";
}

function shQuote(value) {
  return os.platform() === 'win32' ? psQuote(value) : posixQuote(value);
}

function buildPythonCmd(scriptPath, argsPart) {
  const pyExe = resolvePythonExecutable();
  const base = os.platform() === 'win32'
    ? `& ${psQuote(pyExe)} -B ${psQuote(scriptPath)}`
    : `${posixQuote(pyExe)} -B ${posixQuote(scriptPath)}`;
  return argsPart ? `${base} ${argsPart}` : base;
}

function buildEnvCommand(envMap, cmd) {
  const entries = Object.entries(envMap || {});
  if (entries.length === 0) return cmd;
  if (os.platform() === 'win32') {
    const assigns = entries.map(([k, v]) => `$env:${k} = ${psQuote(v)}`);
    return `${assigns.join('; ')}; ${cmd}`;
  }
  const assigns = entries.map(([k, v]) => `${k}=${posixQuote(v)}`);
  return `${assigns.join(' ')} ${cmd}`;
}

function normPath(p) {
  return path.resolve(p).toLowerCase();
}

function atomicWriteFileSync(targetPath, content) {
  const dir = path.dirname(targetPath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = path.join(
    dir,
    `.${path.basename(targetPath)}.${process.pid}.${Math.random().toString(16).slice(2, 10)}.tmp`
  );
  try {
    fs.writeFileSync(tmpPath, content, 'utf8');
    fs.renameSync(tmpPath, targetPath);
  } finally {
    if (fs.existsSync(tmpPath)) {
      try {
        fs.unlinkSync(tmpPath);
      } catch {
        // Ignore temp cleanup failure.
      }
    }
  }
}

function sanitizeRequestId(requestId) {
  return String(requestId || '').replace(/[^a-zA-Z0-9._-]/g, '_') || 'default';
}

function donePathFor(wfDir, requestId) {
  if (!requestId) {
    return path.join(wfDir, '.review_done.json');
  }
  return path.join(wfDir, `.review_done_${sanitizeRequestId(requestId)}.json`);
}

function isPidAlive(pid) {
  const num = Number(pid);
  if (!Number.isInteger(num) || num <= 0) {
    return false;
  }
  try {
    process.kill(num, 0);
    return true;
  } catch (err) {
    return err && err.code === 'EPERM';
  }
}

function logLine(msg) {
  if (outputChannel) {
    const stamp = new Date().toLocaleTimeString();
    outputChannel.appendLine(`[${stamp}] ${msg}`);
  }
  try {
    fs.mkdirSync(path.dirname(LOG_PATH), { recursive: true });
    const iso = new Date().toISOString().replace('T', ' ').slice(0, 19);
    fs.appendFileSync(LOG_PATH, `[${iso}] [vscode-bridge] ${msg}\n`, 'utf8');
  } catch {
    // Ignore file log failures.
  }
}

function getPrimaryWorkspacePath() {
  const folders = vscode.workspace.workspaceFolders || [];
  return folders.length > 0 ? folders[0].uri.fsPath : null;
}

function windowMatchesCwd(targetCwd) {
  const folders = vscode.workspace.workspaceFolders || [];
  const normTarget = normPath(targetCwd);
  return folders.some((f) => {
    const normFolder = normPath(f.uri.fsPath);
    return normTarget === normFolder || normTarget.startsWith(normFolder + path.sep);
  });
}

function otherBridgeMatchesCwd(targetCwd) {
  if (!fs.existsSync(BRIDGES_DIR)) {
    return false;
  }
  const normTarget = normPath(targetCwd);
  const nowSec = Date.now() / 1000;
  try {
    const files = fs.readdirSync(BRIDGES_DIR).filter((f) => f.endsWith('.json'));
    for (const file of files) {
      const reg = readJsonSafe(path.join(BRIDGES_DIR, file));
      if (!reg || Number(reg.pid) === process.pid) {
        continue;
      }
      if (nowSec - Number(reg.timestamp || 0) > 15.0) {
        continue;
      }
      const workspaces = Array.isArray(reg.workspaces) ? reg.workspaces : [];
      const matches = workspaces.some((ws) => {
        const normWs = normPath(ws);
        return normTarget === normWs || normTarget.startsWith(normWs + path.sep);
      });
      if (matches) {
        return true;
      }
    }
  } catch {
    return false;
  }
  return false;
}

function shouldHandleRequest(req) {
  if (!req || !req.id || !req.cwd || handledIds.has(req.id)) {
    return false;
  }
  if (windowMatchesCwd(req.cwd)) {
    return true;
  }
  const folders = vscode.workspace.workspaceFolders || [];
  if (folders.length === 0 && req.launch_host === 'vscode' && !otherBridgeMatchesCwd(req.cwd) && normPath(req.cwd) !== normPath(os.homedir())) {
    const ageSec = Date.now() / 1000 - Number(req.timestamp || 0);
    return ageSec > 2.0 && vscode.window.state.focused;
  }
  return false;
}

function rememberHandled(id) {
  handledIds.add(id);
  if (handledIds.size > 100) {
    const first = handledIds.values().next().value;
    handledIds.delete(first);
  }
}

function writeHeartbeat() {
  const nowSec = Date.now() / 1000;
  const workspaces = (vscode.workspace.workspaceFolders || []).map((f) => f.uri.fsPath);
  try {
    atomicWriteFileSync(
      ALIVE_PATH,
      JSON.stringify({ timestamp: nowSec, pid: process.pid })
    );
    atomicWriteFileSync(
      BRIDGE_REG_PATH,
      JSON.stringify({
        pid: process.pid,
        timestamp: nowSec,
        focused: Boolean(vscode.window.state.focused),
        workspaces,
      })
    );
  } catch {
    // Ignore transient heartbeat write failures.
  }
}

function loadA2AConfig() {
  const fallback = {
    version: 2,
    developer: { cli: 'agy', executable: '', model: '', reasoning_effort: '' },
    reviewer: { cli: 'codex', executable: '', model: '', reasoning_effort: '' },
  };
  try {
    if (!fs.existsSync(A2A_CONFIG_PATH)) {
      return fallback;
    }
    const raw = fs.readFileSync(A2A_CONFIG_PATH, 'utf8').replace(/^\uFEFF/, '');
    const parsed = JSON.parse(raw);
    return {
      version: 2,
      developer: { ...fallback.developer, ...(parsed.developer || {}) },
      reviewer: { ...fallback.reviewer, ...(parsed.reviewer || {}) },
    };
  } catch {
    return fallback;
  }
}

function isUsablePython(binPath, envObj) {
  if (!binPath) return false;
  try {
    execFileSync(
      binPath,
      ['-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'],
      { timeout: 2500, windowsHide: true, stdio: 'ignore', env: envObj || process.env }
    );
    return true;
  } catch {
    return false;
  }
}

function findUsablePython() {
  const envSnap = cliDiscovery.getEnrichedEnv();
  try {
    const configured = vscode.workspace.getConfiguration('a2a').get('pythonPath');
    if (typeof configured === 'string' && configured.trim() && isUsablePython(configured.trim(), envSnap.env)) {
      return configured.trim();
    }
  } catch {
    // Ignore workspace config lookup errors.
  }
  if (process.env.A2A_PYTHON && isUsablePython(process.env.A2A_PYTHON, envSnap.env)) {
    return process.env.A2A_PYTHON;
  }
  if (cachedPythonExe && isUsablePython(cachedPythonExe, envSnap.env)) {
    return cachedPythonExe;
  }
  cachedPythonExe = null;

  try {
    const shimPath = path.join(os.homedir(), '.local', 'bin', 'a2a.cmd');
    if (fs.existsSync(shimPath)) {
      const raw = fs.readFileSync(shimPath, 'utf8');
      const m = /"([^"\r\n]*python[^"\r\n]*)"/i.exec(raw);
      if (m && m[1] && fs.existsSync(m[1]) && isUsablePython(m[1], envSnap.env)) {
        cachedPythonExe = m[1];
        return cachedPythonExe;
      }
    }
  } catch {
    // Fallback to PATH lookup.
  }

  const candidates = [];
  if (os.platform() === 'win32') {
    candidates.push('python', 'python3');
  } else {
    if (envSnap.commandMap && envSnap.commandMap.python3) candidates.push(envSnap.commandMap.python3);
    if (envSnap.commandMap && envSnap.commandMap.python) candidates.push(envSnap.commandMap.python);
    candidates.push(
      '/opt/homebrew/bin/python3',
      '/usr/local/bin/python3',
      path.join(os.homedir(), '.pyenv', 'shims', 'python3'),
      'python3',
      'python'
    );
  }
  for (const bin of candidates) {
    if (isUsablePython(bin, envSnap.env)) {
      cachedPythonExe = bin;
      return cachedPythonExe;
    }
  }
  if (os.platform() === 'win32') {
    try {
      const resolvedPy = execFileSync(
        'py',
        ['-3', '-c', 'import sys; print(sys.executable)'],
        { timeout: 3000, windowsHide: true, encoding: 'utf8', env: envSnap.env }
      ).trim();
      if (resolvedPy && fs.existsSync(resolvedPy) && isUsablePython(resolvedPy, envSnap.env)) {
        cachedPythonExe = resolvedPy;
        return cachedPythonExe;
      }
    } catch {
      // Try common Windows Python install directories next.
    }
    const winRoots = [
      path.join(os.homedir(), 'AppData', 'Local', 'Programs', 'Python'),
      path.join(process.env.ProgramFiles || 'C:\\Program Files'),
    ];
    for (const rootDir of winRoots) {
      try {
        if (fs.existsSync(rootDir)) {
          const dirs = fs.readdirSync(rootDir).filter((d) => /^Python3\d+$/i.test(d)).sort().reverse();
          for (const d of dirs) {
            const exe = path.join(rootDir, d, 'python.exe');
            if (fs.existsSync(exe) && isUsablePython(exe, envSnap.env)) {
              cachedPythonExe = exe;
              return cachedPythonExe;
            }
          }
        }
      } catch {
        // Ignore directory scan failure.
      }
    }
  }
  return null;
}

function resolvePythonExecutable() {
  return findUsablePython() || (os.platform() === 'win32' ? 'python' : 'python3');
}

function resolveToggleScriptPath() {
  if (fs.existsSync(TOGGLE_SCRIPT)) {
    return TOGGLE_SCRIPT;
  }
  const bundled = path.join(extensionRootPath || __dirname, 'bundled_cli', 'a2a_toggle.py');
  return fs.existsSync(bundled) ? bundled : TOGGLE_SCRIPT;
}

function ensureBundledCliSynced(context) {
  if (!context || !context.extensionPath) return false;
  try {
    atomicWriteFileSync(EXT_INSTALL_STAMP, `${context.extensionPath}\n`);
  } catch {
    // Non-fatal install path stamp error.
  }
  const bundledDir = path.join(context.extensionPath, 'bundled_cli');
  const bundledToggle = path.join(bundledDir, 'a2a_toggle.py');
  if (!fs.existsSync(bundledToggle)) return false;

  const pkg = readJsonSafe(path.join(context.extensionPath, 'package.json')) || {};
  const extVersion = String(pkg.version || '0.2.0');
  let stampedVersion = '';
  try {
    if (fs.existsSync(EXT_SYNC_STAMP)) {
      stampedVersion = fs.readFileSync(EXT_SYNC_STAMP, 'utf8').trim();
    }
  } catch {
    stampedVersion = '';
  }

  const needsSync =
    !fs.existsSync(TOGGLE_SCRIPT) ||
    !fs.existsSync(WATCHER_SCRIPT) ||
    stampedVersion !== extVersion;
  if (!needsSync) return false;

  const pyBin = findUsablePython();
  if (!pyBin) {
    logLine('Python 3.10+ not detected; skipping bundled Python hook sync (Node CLI discovery remains active).');
    fetchProvidersPayload(true)
      .then(() => {
        updateStatusBar();
        if (dashboardPanel && dashboardPanel.visible) {
          pushDashboardState(false);
        }
      })
      .catch(() => {});
    return true;
  }

  logLine(`Auto-syncing bundled A2A CLI (${extVersion}) to ${CONFIG_DIR}...`);
  execFile(
    pyBin,
    ['-B', bundledToggle, 'sync', '--source', bundledDir],
    { timeout: 30000, windowsHide: true, env: cliDiscovery.getEnrichedEnv().env },
    (err) => {
      if (err) {
        logLine(`Bundled CLI auto-sync failed: ${err.message || err}`);
        fetchProvidersPayload(true).catch(() => {});
        return;
      }
      try {
        atomicWriteFileSync(EXT_SYNC_STAMP, `${extVersion}\n`);
      } catch {
        // Non-fatal stamp write error.
      }
      logLine(`Bundled CLI auto-sync complete (${extVersion}).`);
      fetchProvidersPayload(true)
        .then(() => {
          updateStatusBar();
          if (dashboardPanel && dashboardPanel.visible) {
            pushDashboardState(false);
          }
        })
        .catch(() => {});
    }
  );
  return true;
}

function runA2ACli(args, timeoutMs = 20000) {
  return new Promise((resolve) => {
    const pyBin = resolvePythonExecutable();
    const toggleScript = resolveToggleScriptPath();
    execFile(
      pyBin,
      ['-B', toggleScript, ...args],
      { timeout: timeoutMs, windowsHide: true, env: cliDiscovery.getEnrichedEnv().env },
      (err, stdout, stderr) => {
        const outStr = (stdout || '').trim();
        const errStr = (stderr || '').trim();
        let parsed = null;
        if (outStr) {
          try {
            parsed = JSON.parse(outStr);
          } catch {
            parsed = null;
          }
        }
        resolve({
          ok: !err,
          code: err && typeof err.code === 'number' ? err.code : 0,
          data: parsed,
          stdout: outStr,
          stderr: errStr || (parsed && typeof parsed.error === 'string' ? parsed.error : '') || (err ? err.message : ''),
        });
      }
    );
  });
}

function buildReviewPrompt(iteration) {
  const prefix =
    iteration > 1 ? `Iteration ${iteration} re-review after developer fixes: ` : '';
  return (
    `${prefix}Read .workflow/requirement.md, independently review all application code ` +
    `for functional errors, broken buttons/handlers, security issues, and real bugs ` +
    `(do NOT reject for subjective cosmetic nitpicks like colors or contrast—keep cosmetic notes as 'low'), ` +
    `generate tests ONLY under .workflow/generated_tests/ ` +
    `(do NOT modify application source files), and run both existing and generated tests (use python -B). ` +
    `End with a JSON block: ` +
    `{"verdict":"approved"|"changes_requested"|"needs_user_input","summary":"...",` +
    `"tests_run":{"command":"...","exit_code":0,"executed":0,"passed":0,"failed":0,"notes":"..."},` +
    `"issues":[{"severity":"critical"|"high"|"medium"|"low","file":"...","line":1,"description":"...","suggested_fix":"..."}]}`
  );
}

function isGlobalDisabled() {
  return fs.existsSync(DISABLED_FLAG);
}

function isProjectDisabled(cwd) {
  return cwd ? fs.existsSync(path.join(cwd, '.workflow', '.a2a_disabled')) : false;
}

const DASHBOARD_STATUS_THEMES = {
  'carbon-obsidian': {
    label: 'Obsidian Carbon',
    icon: '$(layers)',
    dark: {
      primary: '#6E7BF2',
      secondary: '#E0A44B',
      muted: '#828A9B',
      success: '#2EC486',
      warning: '#E0A44B',
      error: '#E5536B',
    },
    light: {
      primary: '#4F46E5',
      secondary: '#B45309',
      muted: '#525866',
      success: '#15803D',
      warning: '#B45309',
      error: '#BE123C',
    },
  },
  'abyssal-midnight': {
    label: 'Abyssal Midnight',
    icon: '$(compass)',
    dark: {
      primary: '#38BDF8',
      secondary: '#818CF8',
      muted: '#7B90B2',
      success: '#34D399',
      warning: '#FBBF24',
      error: '#FB7185',
    },
    light: {
      primary: '#0284C7',
      secondary: '#4F46E5',
      muted: '#475569',
      success: '#059669',
      warning: '#B45309',
      error: '#E11D48',
    },
  },
  'velvet-bordeaux': {
    label: 'Velvet Bordeaux',
    icon: '$(sparkle)',
    dark: {
      primary: '#C8798C',
      secondary: '#DFB2BE',
      muted: '#AD959E',
      success: '#4EC29A',
      warning: '#E6B875',
      error: '#F06A7E',
    },
    light: {
      primary: '#9F465E',
      secondary: '#7E394C',
      muted: '#6D5860',
      success: '#15803D',
      warning: '#B45309',
      error: '#BE123C',
    },
  },
  'electric-violet': {
    label: 'Electric Violet',
    icon: '$(zap)',
    dark: {
      primary: '#8B5CF6',
      secondary: '#A78BFA',
      muted: '#8B9BB4',
      success: '#34D399',
      warning: '#FBBF24',
      error: '#FB7185',
    },
    light: {
      primary: '#6D28D9',
      secondary: '#4F46E5',
      muted: '#475569',
      success: '#059669',
      warning: '#B45309',
      error: '#DC2626',
    },
  },
  'terminal-cyan': {
    label: 'Terminal Cyan',
    icon: '$(terminal)',
    dark: {
      primary: '#64FFDA',
      secondary: '#5CE1E6',
      muted: '#8899B5',
      success: '#64FFDA',
      warning: '#FBBF24',
      error: '#F87171',
    },
    light: {
      primary: '#0F766E',
      secondary: '#0284C7',
      muted: '#475569',
      success: '#059669',
      warning: '#D97706',
      error: '#DC2626',
    },
  },
  'obsidian-titanium': {
    label: 'Obsidian Titanium',
    icon: '$(circle-large-outline)',
    dark: {
      primary: '#9BA3AA',
      secondary: '#C5CBD0',
      muted: '#9BA3AA',
      success: '#4CC38A',
      warning: '#E2B563',
      error: '#E56B7A',
    },
    light: {
      primary: '#4B5563',
      secondary: '#6B7280',
      muted: '#525866',
      success: '#15803D',
      warning: '#B45309',
      error: '#BE123C',
    },
  },
  'midnight-ice': {
    label: 'Midnight Ice',
    icon: '$(cloud)',
    dark: {
      primary: '#8DB8D8',
      secondary: '#B2D0E6',
      muted: '#8598B2',
      success: '#4CC9A4',
      warning: '#E8BA6B',
      error: '#EB6E82',
    },
    light: {
      primary: '#2563EB',
      secondary: '#0284C7',
      muted: '#475569',
      success: '#059669',
      warning: '#D97706',
      error: '#DC2626',
    },
  },
  'eclipse-gold': {
    label: 'Eclipse Gold',
    icon: '$(eclipse-reactor)',
    dark: {
      primary: '#E7B84B',
      secondary: '#D4B46A',
      muted: '#9A9891',
      success: '#4CC38A',
      warning: '#E7B84B',
      error: '#E56B75',
    },
    light: {
      primary: '#B8861B',
      secondary: '#E7B84B',
      muted: '#62636A',
      success: '#177E4D',
      warning: '#A66F0E',
      error: '#C53B4B',
    },
  },
};

function getHostIdeName() {
  return (vscode && vscode.env && vscode.env.appName) || 'IDE';
}

function isHostDarkTheme() {
  const kind = vscode && vscode.window && vscode.window.activeColorTheme
    ? vscode.window.activeColorTheme.kind
    : 2;
  // ColorThemeKind: Light = 1, Dark = 2, HighContrast = 3, HighContrastLight = 4
  return kind !== 1 && kind !== 4;
}

const REACTOR_CLI_LABELS = {
  kilocode: 'Kilo',
  codex: 'Codex',
  copilot: 'Copilot',
  claude: 'Claude',
  gemini: 'Gemini',
  minimax: 'Minimax',
  agy: 'Agy',
};

function formatReactorCliName(cli) {
  const raw = String(cli || '').trim();
  if (!raw) return 'Auto';
  const lower = raw.toLowerCase();
  if (REACTOR_CLI_LABELS[lower]) return REACTOR_CLI_LABELS[lower];
  return raw.charAt(0).toUpperCase() + raw.slice(1);
}

function buildStatusBarAppearance({
  themeId,
  hostDark = true,
  devCli = 'agy',
  revCli = 'codex',
  devModel = '',
  revModel = '',
  globalDisabled = false,
  projectDisabled = false,
  bridgeAlive = true,
  activeEntry = null,
  sessionState = null,
  projectConfig = null,
  latestAudit = null,
  pulseFrame = 0,
}) {
  const theme = DASHBOARD_STATUS_THEMES[themeId] || DASHBOARD_STATUS_THEMES['carbon-obsidian'];
  const palette = hostDark ? theme.dark : theme.light;
  const flowFrames = ['›', '»', '››'];
  const flow = flowFrames[Math.abs(Number(pulseFrame) || 0) % flowFrames.length];

  const devLabel = formatReactorCliName(devCli);
  const revLabel = formatReactorCliName(revCli);

  const sessName = sessionState && typeof sessionState.state === 'string'
    ? sessionState.state.toUpperCase()
    : 'IDLE';
  const rawIter = (activeEntry && activeEntry.iteration)
    || (sessionState && Number(sessionState.iteration))
    || 0;
  const maxIter = projectConfig && Number(projectConfig.max_iterations) > 0
    ? String(Number(projectConfig.max_iterations))
    : '∞';
  const iterBadge = rawIter > 0 ? `#${rawIter}/${maxIter}` : `0/${maxIter}`;

  let text = `$(eclipse-reactor) A2A · ${devLabel} ⇄ ${revLabel}`;
  let color = palette.primary;
  let statusLabel = bridgeAlive ? 'Eclipse Reactor · Bridge Live' : 'Eclipse Reactor · Standby';
  let animated = false;

  if (globalDisabled) {
    text = '$(circle-slash) A2A · OFF';
    color = palette.muted;
    statusLabel = 'Globally OFF';
  } else if (projectDisabled) {
    text = `$(eye-closed) A2A · Project OFF`;
    color = palette.muted;
    statusLabel = 'Project Disabled';
  } else if (activeEntry || sessName === 'REVIEWER_ACTIVE' || sessName === 'REVIEW_PENDING') {
    const revTarget = (activeEntry && activeEntry.reviewerCli) || revCli;
    const revTargetLabel = formatReactorCliName(revTarget);
    text = `$(sync~spin) A2A · ${devLabel} ${flow} ${revTargetLabel} · Review ${rawIter > 0 ? `#${rawIter}` : ''}`.trim();
    color = palette.secondary;
    statusLabel = 'Reviewing & Testing';
    animated = true;
  } else if (sessName === 'DEVELOPER_ACTIVE') {
    text = `$(loading~spin) A2A · ${devLabel} ${flow} ${revLabel} · Coding ${rawIter > 0 ? `#${rawIter}` : ''}`.trim();
    color = palette.primary;
    statusLabel = 'Developer Coding';
    animated = true;
  } else if (sessName === 'CHANGES_REQUESTED') {
    text = `$(git-pull-request) A2A · ${devLabel} ⇄ ${revLabel} · Fixes #${rawIter || 1}`;
    color = palette.warning;
    statusLabel = 'Fixes Requested';
  } else if (sessName === 'APPROVED') {
    text = `$(pass-filled) A2A · ${devLabel} ⇄ ${revLabel} · Approved`;
    color = palette.success;
    statusLabel = 'Approved';
  } else if (sessName === 'INTERRUPTED') {
    text = `$(debug-pause) A2A · ${devLabel} ⇄ ${revLabel} · Paused`;
    color = palette.error;
    statusLabel = 'Interrupted (Resumable)';
  }

  let dotText = bridgeAlive ? '●' : '○';
  let dotColor = bridgeAlive ? palette.success : palette.muted;
  if (globalDisabled || projectDisabled) {
    dotText = '○';
    dotColor = palette.muted;
  } else if (animated) {
    dotText = Math.abs(Number(pulseFrame) || 0) % 2 === 0 ? '●' : '◉';
    dotColor = palette.warning;
  }

  return {
    text,
    color,
    backgroundColor: undefined,
    dotText,
    dotColor,
    statusLabel,
    themeLabel: theme.label,
    themeIcon: '$(eclipse-reactor)',
    iterBadge,
    animated,
    bridgeAlive,
    devCli,
    revCli,
    devLabel,
    revLabel,
    devModel: devModel || 'default',
    revModel: revModel || 'default',
    globalDisabled,
    latestAudit,
  };
}

function buildStatusTooltip(model) {
  const bridgeBadge = model.bridgeAlive
    ? '$(pass-filled) Connected'
    : '$(circle-outline) Standby';
  const lines = [
    `**$(eclipse-reactor) A2A Eclipse Reactor** — \`${model.statusLabel}\``,
    '',
    `Bridge: ${bridgeBadge} · Theme: \`${model.themeLabel}\` · Iter: \`${model.iterBadge}\``,
    '',
    '---',
    '',
    `$(code) **Developer:** \`${model.devCli}\` (\`${model.devModel}\`)`,
    '',
    `$(shield) **Reviewer:** \`${model.revCli}\` (\`${model.revModel}\`)`,
  ];

  if (model.latestAudit && typeof model.latestAudit === 'object') {
    const verdict = model.latestAudit.verdict || 'pending';
    const tr = model.latestAudit.tests_run || {};
    const passed = Number.isFinite(Number(tr.passed)) ? Number(tr.passed) : 0;
    const executed = Number.isFinite(Number(tr.executed)) ? Number(tr.executed) : 0;
    const issues = Array.isArray(model.latestAudit.issues) ? model.latestAudit.issues.length : 0;
    lines.push(
      '',
      `$(beaker) **Audit:** \`${verdict}\` · Tests \`${passed}/${executed}\` · Issues \`${issues}\``
    );
  }

  const quickLinks = [
    `[$(layout) Dashboard](command:a2aBridge.dashboard)`,
    `[$(play) Start Dev](command:a2aBridge.startSession)`,
    model.animated
      ? `[$(debug-stop) Cancel Review](command:a2aBridge.cancelReview)`
      : `[$(checklist) Quick Menu](command:a2aBridge.menu)`,
    `[$(power) ${model.globalDisabled ? 'Turn ON' : 'Turn OFF'}](command:a2aBridge.toggleMode)`,
  ];

  lines.push(
    '',
    '---',
    '',
    quickLinks.join(' · ')
  );

  const md = new vscode.MarkdownString(lines.join('\n'), true);
  md.isTrusted = true;
  md.supportThemeIcons = true;
  return md;
}

function syncStatusPulseTimer(animated) {
  if (animated && !statusPulseTimer) {
    statusPulseTimer = setInterval(() => {
      statusPulseFrame = (statusPulseFrame + 1) % 3;
      updateStatusBar();
    }, 900);
  } else if (!animated && statusPulseTimer) {
    clearInterval(statusPulseTimer);
    statusPulseTimer = null;
    statusPulseFrame = 0;
  }
}

function updateStatusBar() {
  if (!statusBarItem) {
    return;
  }
  const wsPath = getPrimaryWorkspacePath();
  const wfDir = wsPath ? path.join(wsPath, '.workflow') : '';
  const cfg = loadA2AConfig();
  const devCli = (cfg.developer && cfg.developer.cli) || 'agy';
  const revCli = (cfg.reviewer && cfg.reviewer.cli) || 'codex';
  const devModel = (cfg.developer && cfg.developer.model) || '';
  const revModel = (cfg.reviewer && cfg.reviewer.model) || '';

  let activeEntry = null;
  const normWs = wsPath ? normPath(wsPath) : '';
  for (const entry of terminalsByCwd.values()) {
    if (!entry.activeReview) {
      continue;
    }
    if (!normWs || normPath(entry.cwd) === normWs) {
      activeEntry = entry;
      break;
    }
  }

  let sessionState = wfDir ? readJsonSafe(path.join(wfDir, 'session_state.json')) : null;
  const projectConfig = wfDir ? readJsonSafe(path.join(wfDir, 'config.json')) : null;
  const latestAudit = wfDir ? readJsonSafe(path.join(wfDir, 'audit_report.json')) : null;

  if (
    !activeEntry &&
    sessionState &&
    ['REVIEW_PENDING', 'REVIEWER_ACTIVE'].includes(String(sessionState.state || '').toUpperCase())
  ) {
    const pendingPath = wfDir ? path.join(wfDir, '.review_pending') : '';
    const pendingExists = pendingPath && fs.existsSync(pendingPath);
    const timeoutSec = Number(projectConfig && projectConfig.timeout) || 300;
    const updatedAt = Number(sessionState.updated_at || 0);
    const ageSec = updatedAt > 0 ? Date.now() / 1000 - updatedAt : 9999;
    const pidData = wfDir ? readJsonSafe(path.join(wfDir, '.active_pid.json')) : null;
    const pidAlive = Boolean(pidData && isPidAlive(Number(pidData.pid)));
    const watcherAlive = wsPath ? isWatcherHeartbeatFresh(wsPath) : false;
    if (!watcherAlive && !pidAlive && (!pendingExists || ageSec > timeoutSec + 30)) {
      if (pendingExists) {
        try { fs.unlinkSync(pendingPath); } catch {}
      }
      sessionState = { ...sessionState, state: 'INTERRUPTED' };
    }
  }

  const appearance = buildStatusBarAppearance({
    themeId: loadDashboardTheme(),
    hostDark: isHostDarkTheme(),
    devCli,
    revCli,
    devModel,
    revModel,
    globalDisabled: isGlobalDisabled(),
    projectDisabled: isProjectDisabled(wsPath),
    bridgeAlive: fs.existsSync(ALIVE_PATH),
    activeEntry,
    sessionState,
    projectConfig,
    latestAudit,
    pulseFrame: statusPulseFrame,
  });

  const tooltip = buildStatusTooltip(appearance);
  statusBarItem.text = appearance.text;
  statusBarItem.color = appearance.color;
  statusBarItem.backgroundColor = appearance.backgroundColor;
  statusBarItem.tooltip = tooltip;
  if (statusBarDotItem) {
    statusBarDotItem.text = appearance.dotText;
    statusBarDotItem.color = appearance.dotColor;
    statusBarDotItem.tooltip = tooltip;
    statusBarDotItem.show();
  }
  syncStatusPulseTimer(appearance.animated);
  statusBarItem.show();
}

function failPendingReview(cwd, reason, requestId, iteration = null) {
  const workflowDir = path.join(cwd, '.workflow');
  const pendingPath = path.join(workflowDir, '.review_pending');
  const scopedDonePath = donePathFor(workflowDir, requestId);
  const legacyDonePath = path.join(workflowDir, '.review_done.json');
  const statePath = path.join(workflowDir, 'session_state.json');
  try {
    if (fs.existsSync(pendingPath)) {
      fs.unlinkSync(pendingPath);
    }
    const payload = { status: 'error', error: reason };
    if (requestId) {
      payload.request_id = requestId;
    }
    if (scopedDonePath && scopedDonePath !== legacyDonePath) {
      atomicWriteFileSync(scopedDonePath, JSON.stringify(payload));
    }
    atomicWriteFileSync(legacyDonePath, JSON.stringify(payload));
    const prev = readJsonSafe(statePath) || {};
    atomicWriteFileSync(
      statePath,
      JSON.stringify(
        {
          ...prev,
          state: 'INTERRUPTED',
          interrupted_from: 'REVIEW_PENDING',
          iteration: iteration ?? prev.iteration ?? 1,
          request_id: requestId || prev.request_id || '',
          active_role: 'user',
          error: reason,
          updated_at: Date.now() / 1000,
        },
        null,
        2
      )
    );
  } catch {
    // Ignore cleanup errors.
  }
}

function resolveTerminalLocation(existingTerminals) {
  const active = vscode.window.activeTerminal;
  if (active && !existingTerminals.has(active)) {
    return { parentTerminal: active };
  }
  return vscode.TerminalLocation.Panel;
}

function getAuditMtime(cwd) {
  try {
    const p = path.join(cwd, '.workflow', 'audit_report.json');
    return fs.existsSync(p) ? fs.statSync(p).mtimeMs : 0;
  } catch {
    return 0;
  }
}

function sendPromptToTerminal(terminal, text, onComplete = null) {
  if (!terminal || terminal.exitStatus !== undefined || !vscode.window.terminals.includes(terminal)) {
    logLine('Failed to deliver prompt: target terminal is closed or missing.');
    vscode.window.showWarningMessage('A2A: Could not deliver prompt — target terminal is closed.');
    if (typeof onComplete === 'function') onComplete(false);
    return false;
  }
  const payload = String(text || '').replace(/[\r\n]+/g, ' ').trim();
  const prev = terminalSendQueues.get(terminal) || Promise.resolve();
  const enterDelayMs = Math.min(1200, 650 + Math.floor(payload.length / 2));
  const next = prev
    .catch(() => undefined)
    .then(
      () =>
        new Promise((resolve) => {
          const finish = (ok) => {
            if (typeof onComplete === 'function') {
              try {
                onComplete(ok);
              } catch {
                // Ignore completion callback error.
              }
            }
            resolve(ok);
          };
          try {
            if (terminal.exitStatus !== undefined || !vscode.window.terminals.includes(terminal)) {
              logLine('Aborted queued prompt delivery: target terminal closed.');
              vscode.window.showWarningMessage('A2A: Failed to deliver prompt — terminal closed before send.');
              finish(false);
              return;
            }
            terminal.show(true);
            setTimeout(() => {
              try {
                if (terminal.exitStatus !== undefined || !vscode.window.terminals.includes(terminal)) {
                  logLine('Aborted queued prompt delivery: target terminal closed before text write.');
                  finish(false);
                  return;
                }
                terminal.sendText(payload, false);
                setTimeout(() => {
                  try {
                    if (terminal.exitStatus === undefined && vscode.window.terminals.includes(terminal)) {
                      terminal.sendText('\r', false);
                      setTimeout(() => {
                        try {
                          if (terminal.exitStatus === undefined && vscode.window.terminals.includes(terminal)) {
                            terminal.sendText('\r', false);
                          }
                        } catch {
                          // Ignore secondary Enter failure.
                        }
                        finish(true);
                      }, 250);
                      return;
                    }
                    logLine('Aborted Enter keystroke: target terminal closed mid-send.');
                    finish(false);
                  } catch (err) {
                    logLine(`Error completing terminal prompt send: ${err && err.message ? err.message : err}`);
                    finish(false);
                  }
                }, enterDelayMs);
              } catch (err) {
                logLine(`Error writing prompt to terminal: ${err && err.message ? err.message : err}`);
                finish(false);
              }
            }, 150);
          } catch (err) {
            logLine(`Error sending prompt to terminal: ${err && err.message ? err.message : err}`);
            vscode.window.showWarningMessage('A2A: Failed to deliver prompt to active terminal.');
            finish(false);
          }
        })
    );
  terminalSendQueues.set(terminal, next);
  return true;
}

function injectPromptIntoOpenReviewer(req) {
  const cwd = req && req.cwd ? String(req.cwd) : getPrimaryWorkspacePath();
  if (!cwd) return;
  const key = normPath(cwd);
  const entry = terminalsByCwd.get(key);
  const hasLiveTab = Boolean(
    entry &&
    entry.terminal &&
    entry.terminal.exitStatus === undefined &&
    vscode.window.terminals.includes(entry.terminal)
  );
  if (!hasLiveTab) {
    logLine(`Cannot inject prompt in ${cwd}: Reviewer terminal is not open.`);
    return;
  }
  const reqId = String(req.request_id || '');
  const wfDir = path.join(cwd, '.workflow');
  const writeAck = (ok) => {
    if (!ok || !reqId) return;
    try {
      atomicWriteFileSync(
        path.join(wfDir, `.watcher_inject_ack_${reqId}.json`),
        JSON.stringify({ request_id: reqId, timestamp: Date.now() / 1000 })
      );
    } catch {
      // Ignore ack write error.
    }
  };
  if (req.enter_only) {
    try {
      entry.terminal.show(true);
      entry.terminal.sendText('\r', false);
      writeAck(true);
    } catch {
      // Ignore enter nudge error.
    }
    return;
  }
  logLine(`Injecting Iteration ${req.iteration || '?'} prompt into open ${entry.reviewerCli || 'Reviewer'} pane (${cwd}).`);
  sendPromptToTerminal(entry.terminal, String(req.prompt || ''), writeAck);
}

function resolveDevTerminal(cwd, knownRevTerminals) {
  const key = normPath(cwd);
  const existing = devTerminalsByCwd.get(key);
  if (existing && vscode.window.terminals.includes(existing)) {
    return existing;
  }
  const isRevTerm = (t) =>
    (knownRevTerminals && knownRevTerminals.has(t)) ||
    /\bReviewer\s*\(/.test(String(t?.name || ''));
  const active = vscode.window.activeTerminal;
  if (active && !isRevTerm(active)) {
    devTerminalsByCwd.set(key, active);
    return active;
  }
  const namedDev = vscode.window.terminals.find(
    (t) => !isRevTerm(t) && /^A2A Developer\s*\(/i.test(String(t?.name || ''))
  );
  if (namedDev) {
    devTerminalsByCwd.set(key, namedDev);
    return namedDev;
  }
  const cfg = loadA2AConfig();
  const devCli = String((cfg.developer && cfg.developer.cli) || '').toLowerCase();
  if (devCli) {
    const cliTerm = vscode.window.terminals.find(
      (t) => !isRevTerm(t) && String(t?.name || '').toLowerCase().includes(devCli)
    );
    if (cliTerm) {
      devTerminalsByCwd.set(key, cliTerm);
      return cliTerm;
    }
  }
  return null;
}

function buildInteractiveReviewerLaunch(revCli, revCfg, shortPrompt, resumeLast = false) {
  const exe = revCfg.executable ? `& ${psQuote(revCfg.executable)}` : revCli;
  const parts = [exe];
  const model = revCfg.model || '';
  const effort = revCfg.reasoning_effort || '';

  if (revCli === 'agy') {
    if (resumeLast) parts.push('--continue');
    parts.push('--mode', 'auto');
    if (model) parts.push('--model', psQuote(model));
    if (effort) parts.push('--effort', psQuote(effort));
    parts.push('-i', psQuote(shortPrompt));
    return parts.join(' ');
  }
  if (revCli === 'codex') {
    const sandboxMode = os.platform() === 'win32' ? 'danger-full-access' : 'workspace-write';
    if (resumeLast) parts.push('resume', '--last');
    parts.push('-s', sandboxMode, '-a', 'never', '--dangerously-bypass-hook-trust');
    if (model) parts.push('-m', psQuote(model));
    if (effort) parts.push('-c', psQuote(`model_reasoning_effort="${effort}"`));
    parts.push(psQuote(shortPrompt));
    return parts.join(' ');
  }
  if (revCli === 'copilot') {
    parts.push('--allow-all-tools');
    if (model) parts.push('--model', psQuote(model));
    if (effort && model && !['auto', 'default'].includes(model.toLowerCase())) {
      parts.push('--reasoning-effort', psQuote(effort));
    }
    if (resumeLast) parts.push('--continue');
    parts.push('-i', psQuote(shortPrompt));
    return parts.join(' ');
  }
  if (revCli === 'gemini') {
    parts.push('--skip-trust', '--approval-mode', 'yolo');
    if (model) parts.push('-m', psQuote(model));
    if (resumeLast) parts.push('--resume', 'latest');
    parts.push('-i', psQuote(shortPrompt));
    return parts.join(' ');
  }
  if (revCli === 'minimax') {
    const mmExe = revCfg.executable ? `& ${psQuote(revCfg.executable)}` : 'mcode';
    const mmParts = [mmExe];
    if (resumeLast) mmParts.push('--continue');
    if (model) mmParts.push('-m', psQuote(model));
    mmParts.push(psQuote(shortPrompt));
    return mmParts.join(' ');
  }
  if (revCli === 'kilocode') {
    const kExe = revCfg.executable ? `& ${psQuote(revCfg.executable)}` : 'kilo';
    const kParts = [kExe, '--auto'];
    if (model) kParts.push('-m', psQuote(model));
    if (resumeLast) kParts.push('--continue');
    kParts.push('--prompt', psQuote(shortPrompt));
    return kParts.join(' ');
  }
  if (revCli === 'claude') {
    parts.push('--dangerously-skip-permissions');
    if (model) parts.push('--model', psQuote(model));
    if (effort) parts.push('--effort', psQuote(effort));
    if (resumeLast) parts.push('--continue');
    parts.push(psQuote(shortPrompt));
    return parts.join(' ');
  }
  return null;
}

function buildWatcherPaneCommand(cwd, iteration, requestId, handoffMode, resumeLast = false) {
  const args = `--interactive-pane --persistent --workdir ${shQuote(cwd)} --iteration ${iteration} --request-id ${shQuote(requestId)} --handoff-mode ${shQuote(handoffMode)}${resumeLast ? ' --resume' : ''}`;
  return buildEnvCommand(
    { A2A_ACTIVE_ROLE: 'reviewer', A2A_REQUEST_ID: requestId },
    buildPythonCmd(WATCHER_SCRIPT, args)
  );
}

function runCodexInTab(req) {
  const cwd = req.cwd;
  const key = normPath(cwd);
  const folderName = path.basename(cwd) || 'project';
  const iteration = Number(req.iteration) || 1;
  const workflowDir = path.join(cwd, '.workflow');
  const requestId = req.id || `req-${Date.now()}`;
  const handoffMode = req.handoff_mode || 'sync_hook';

  const a2aCfg = loadA2AConfig();
  const revCfg = { ...a2aCfg.reviewer, ...(req.reviewer || {}) };
  const revCli = String(revCfg.cli || 'codex').toLowerCase();

  try {
    fs.mkdirSync(workflowDir, { recursive: true });
    const stopFlagPath = path.join(workflowDir, '.stop_requested');
    if (fs.existsSync(stopFlagPath)) {
      fs.unlinkSync(stopFlagPath);
    }
    atomicWriteFileSync(
      path.join(workflowDir, '.review_pending'),
      JSON.stringify({
        request_id: requestId,
        iteration,
        reviewer_cli: revCli,
        handoff_mode: handoffMode,
        timestamp: Date.now() / 1000,
      })
    );
  } catch {
    // Continue even if marker write fails.
  }

  const promptFile = path.join(workflowDir, '.review_task_prompt.md');
  if (!fs.existsSync(promptFile)) {
    const fullPrompt = req.prompt || buildReviewPrompt(iteration);
    try {
      atomicWriteFileSync(
        promptFile,
        `# A2A Review Task (Iteration ${iteration})\n\n${fullPrompt}\n`
      );
    } catch {
      // Ignore fallback prompt file write failure.
    }
  }

  const knownRevTerminals = new Set(
    Array.from(terminalsByCwd.values()).map((e) => e.terminal)
  );
  const devTerm = resolveDevTerminal(cwd, knownRevTerminals);

  const shortPrompt =
    `Read .workflow/.review_task_prompt.md for Iteration ${iteration} — ` +
    `audit code against .workflow/requirement.md, generate and run tests ONLY in .workflow/generated_tests/, ` +
    `write the validated JSON report to .workflow/audit_report.json, and end with the JSON summary block.`;

  const prevEntry = terminalsByCwd.get(key);
  const hasLiveTab = Boolean(
    prevEntry &&
    prevEntry.terminal &&
    prevEntry.terminal.exitStatus === undefined &&
    vscode.window.terminals.includes(prevEntry.terminal)
  );
  const useWatcherPane = !req.mock && fs.existsSync(WATCHER_SCRIPT);
  const useDirectRepl = !req.mock && !useWatcherPane;
  const resumeLast = Boolean(req.resume);
  const watcherAliveNow = useWatcherPane && isWatcherHeartbeatFresh(cwd);

  if (watcherAliveNow) {
    const wfCfg = readJsonSafe(path.join(workflowDir, 'config.json')) || {};
    const cfgTimeoutSec = Number(wfCfg.timeout) || 600;
    try {
      atomicWriteFileSync(
        path.join(workflowDir, '.review_request.json'),
        JSON.stringify({
          request_id: requestId,
          iteration,
          handoff_mode: handoffMode,
          ...(req.resume !== undefined ? { resume: resumeLast } : {}),
          timestamp: Date.now() / 1000,
        })
      );
    } catch {
      // Fall through cleanly if signaling fails.
    }
    if (prevEntry && hasLiveTab) {
      prevEntry.iteration = iteration;
      prevEntry.requestId = requestId;
      prevEntry.reviewerCli = revCli;
      prevEntry.handoffMode = handoffMode;
      prevEntry.activeReview = true;
      prevEntry.startedAt = Date.now();
      prevEntry.timeoutMs = cfgTimeoutSec * 1000;
      prevEntry.lastAuditMtime = getAuditMtime(cwd);
      prevEntry.terminal.show(true);
    }
    updateStatusBar();
    pushDashboardState();
    logLine(
      `Reusing live ${revCli} Reviewer session in ${cwd} (Iteration ${iteration}, resume=${resumeLast}, request_id=${requestId}).`
    );
    return;
  }

  if (hasLiveTab && !req.mock) {
    const prevStartedAt = prevEntry.startedAt || 0;
    if (useWatcherPane) {
      // Only guard against duplicate bridge requests while the initial watcher is still booting.
      if (prevEntry.activeReview && prevStartedAt && Date.now() - prevStartedAt < 15000) {
        logLine(
          `Watcher pane already starting in ${cwd}; skipping duplicate launch (Iteration ${iteration}, request_id=${requestId}).`
        );
        return;
      }
      // Do not send shell commands into an existing tab whose watcher heartbeat is stale/dead;
      // fall through to dispose it cleanly and spawn a fresh split pane at a clean shell prompt.
    } else if (prevEntry.reviewerCli === revCli) {
      const wfCfg = readJsonSafe(path.join(workflowDir, 'config.json')) || {};
      const cfgTimeoutSec = Number(wfCfg.timeout) || 600;
      prevEntry.iteration = iteration;
      prevEntry.requestId = requestId;
      prevEntry.reviewerCli = revCli;
      prevEntry.handoffMode = handoffMode;
      prevEntry.activeReview = true;
      prevEntry.startedAt = Date.now();
      prevEntry.timeoutMs = cfgTimeoutSec * 1000;
      prevEntry.lastAuditMtime = getAuditMtime(cwd);
      prevEntry.terminal.show(true);
      updateStatusBar();
      pushDashboardState();
      logLine(
        `Reusing ${revCli} Reviewer terminal in ${cwd} (Iteration ${iteration}, request_id=${requestId}).`
      );
      setTimeout(() => {
        sendPromptToTerminal(prevEntry.terminal, shortPrompt);
      }, 350);
      return;
    }
  }

  if (prevEntry) {
    prevEntry.disposingForNextIter = true;
    try {
      prevEntry.terminal.dispose();
    } catch {
      // Ignore disposal errors if already closed.
    }
    terminalsByCwd.delete(key);
  }

  const splitLocation = devTerm ? { parentTerminal: devTerm } : resolveTerminalLocation(knownRevTerminals);
  const terminal = vscode.window.createTerminal({
    name: `${revCli.toUpperCase()} Reviewer (${folderName})`,
    cwd,
    location: splitLocation,
    env: {
      A2A_ACTIVE_ROLE: 'reviewer',
      A2A_REQUEST_ID: requestId,
    },
  });

  const wfCfg = readJsonSafe(path.join(workflowDir, 'config.json')) || {};
  const cfgTimeoutSec = Number(wfCfg.timeout) || 600;
  const entry = {
    cwd,
    terminal,
    iteration,
    requestId,
    reviewerCli: revCli,
    handoffMode,
    activeReview: true,
    startedAt: Date.now(),
    timeoutMs: cfgTimeoutSec * 1000,
    disposingForNextIter: false,
    lastAuditMtime: getAuditMtime(cwd),
  };
  terminalsByCwd.set(key, entry);
  terminal.show(true);
  updateStatusBar();
  pushDashboardState();

  logLine(
    `Started ${revCli} review in ${cwd} (Iteration ${iteration}, model=${revCfg.model || 'default'}, handoff=${handoffMode}, resume=${resumeLast}, request_id=${requestId}).`
  );
  vscode.window.setStatusBarMessage(
    `$(sync~spin) A2A: ${revCli.toUpperCase()} is reviewing & testing ${folderName} (Iter ${iteration})...`,
    15000
  );
  vscode.window.showInformationMessage(
    `A2A: ${revCli.toUpperCase()} is reviewing & testing ${folderName} (Iteration ${iteration})...`
  );

  if (useWatcherPane) {
    const watcherCmd = buildWatcherPaneCommand(cwd, iteration, requestId, handoffMode, resumeLast);
    terminal.sendText(watcherCmd, true);
    return;
  }

  const interactiveCmd = req.mock
    ? null
    : buildInteractiveReviewerLaunch(revCli, revCfg, shortPrompt, resumeLast);

  if (req.mock || !interactiveCmd) {
    const envMap = { A2A_ACTIVE_ROLE: 'reviewer', A2A_REQUEST_ID: requestId };
    if (req.mock) {
      envMap.CODEX_HOOK_MOCK = '1';
      envMap.CODEX_HOOK_MOCK_VERDICT = req.mockVerdict || 'approved';
    }
    const args = `--workdir ${shQuote(cwd)} --iteration ${iteration} --request-id ${shQuote(requestId)}`;
    terminal.sendText(buildEnvCommand(envMap, buildPythonCmd(WATCHER_SCRIPT, args)), true);
    return;
  }

  terminal.sendText(
    buildEnvCommand({ A2A_ACTIVE_ROLE: 'reviewer', A2A_REQUEST_ID: requestId }, interactiveCmd),
    true
  );
}

function deliverAsyncDeveloperFeedback(entry, verdict, issueCount, syncTimedOut = false) {
  const knownRevTerminals = new Set(
    Array.from(terminalsByCwd.values()).map((e) => e.terminal)
  );
  const devTerm = resolveDevTerminal(entry.cwd, knownRevTerminals);
  if (entry.handoffMode !== 'async_terminal' && !syncTimedOut) {
    if (verdict === 'approved' && devTerm && vscode.window.terminals.includes(devTerm)) {
      devTerm.show(true);
    }
    return;
  }
  if (!devTerm || !vscode.window.terminals.includes(devTerm)) {
    logLine(`No tracked live Developer terminal in ${entry.cwd} for async handoff (${verdict}).`);
    return;
  }
  devTerm.show(true);
  const revLabel = (entry.reviewerCli || 'Reviewer').toUpperCase();
  const folder = path.basename(entry.cwd) || entry.cwd;
  if (verdict === 'approved') {
    const approvalMsg =
      `[A2A] ${revLabel} APPROVED ${folder} (Iteration ${entry.iteration}). ` +
      `All review checks and tests passed (see .workflow/audit.md). ` +
      `Inform the user clearly that the task is complete and approved; do NOT edit code or run tests.`;
    logLine(`Delivering async approval notification into live Developer terminal for ${entry.cwd}.`);
    sendPromptToTerminal(devTerm, approvalMsg);
  } else if (verdict === 'needs_user_input') {
    const clarifyMsg =
      `[A2A] ${revLabel} needs user clarification (Iteration ${entry.iteration}). ` +
      `Read .workflow/audit.md and ask the user to clarify before making more code edits.`;
    logLine(`Delivering async clarification notice into live Developer terminal for ${entry.cwd}.`);
    sendPromptToTerminal(devTerm, clarifyMsg);
  } else {
    const feedbackPrompt =
      `Reviewer found ${issueCount || 'blocking'} issue(s) (Iteration ${entry.iteration}). ` +
      `Read .workflow/.dev_feedback_prompt.md and .workflow/audit.md and fix every reported issue (code and required project config/docs/lockfiles). ` +
      `You may run necessary non-destructive setup/dependency commands (ask user permission before dangerous commands). ` +
      `Do NOT create test files or run tests/linters/manual smoke checks yourself.`;
    logLine(`Delivering async review feedback into live Developer terminal for ${entry.cwd}.`);
    sendPromptToTerminal(devTerm, feedbackPrompt);
  }
}

function _handleCompletionUi(entry, verdict, issues, sessState) {
  if (entry.requestId) {
    deliveredAsyncRequestIds.add(entry.requestId);
    if (deliveredAsyncRequestIds.size > 200) {
      const oldest = deliveredAsyncRequestIds.values().next().value;
      deliveredAsyncRequestIds.delete(oldest);
    }
  }
  const syncTimedOut = Boolean(sessState && sessState.state === 'ERROR');
  deliverAsyncDeveloperFeedback(entry, verdict, issues, syncTimedOut);
  const openBtn = 'Open audit.md';
  const handleChoice = (choice) => {
    if (choice === openBtn) {
      openAuditForCwd(entry.cwd);
    }
  };
  const label = (entry.reviewerCli || 'Reviewer').toUpperCase();
  if (verdict === 'approved') {
    vscode.window
      .showInformationMessage(
        `A2A: ${label} APPROVED ${path.basename(entry.cwd)} (Iteration ${entry.iteration}).`,
        openBtn
      )
      .then(handleChoice);
  } else if (verdict === 'needs_user_input') {
    vscode.window
      .showWarningMessage(
        `A2A: ${label} needs user clarification for ${path.basename(entry.cwd)}.`,
        openBtn
      )
      .then(handleChoice);
  } else {
    vscode.window
      .showWarningMessage(
        `A2A: ${label} requested changes (${issues} issue(s)) in ${path.basename(entry.cwd)}.`,
        openBtn
      )
      .then(handleChoice);
  }
}

function checkReviewCompletions() {
  let changed = false;
  for (const entry of terminalsByCwd.values()) {
    if (!entry.activeReview) {
      continue;
    }
    const wfDir = path.join(entry.cwd, '.workflow');
    const pendingPath = path.join(wfDir, '.review_pending');
    const scopedDonePath = donePathFor(wfDir, entry.requestId);
    const legacyDonePath = path.join(wfDir, '.review_done.json');
    const statePath = path.join(wfDir, 'session_state.json');
    const reportPath = path.join(wfDir, 'audit_report.json');

    let activeDonePath = legacyDonePath;
    let doneData = readJsonSafe(scopedDonePath);
    if (doneData) {
      activeDonePath = scopedDonePath;
    } else {
      doneData = readJsonSafe(legacyDonePath);
    }
    const doneMatchesId = Boolean(
      doneData && (!entry.requestId || doneData.request_id === entry.requestId)
    );
    const sessState = readJsonSafe(statePath);
    const stateFinished = Boolean(
      sessState &&
      !['REVIEW_PENDING', 'REVIEWER_ACTIVE'].includes(sessState.state) &&
      (entry.requestId ? sessState.request_id === entry.requestId : !fs.existsSync(pendingPath))
    );
    const currMtime = getAuditMtime(entry.cwd);
    const reportFallback = !fs.existsSync(pendingPath) && currMtime > entry.lastAuditMtime;
    const elapsedMs = entry.startedAt ? Date.now() - entry.startedAt : 0;
    const termAlive = Boolean(
      entry.terminal &&
      entry.terminal.exitStatus === undefined &&
      vscode.window.terminals.includes(entry.terminal)
    );
    const effectiveTimeoutMs = termAlive
      ? Math.max(entry.timeoutMs || 600000, 900000) + 15000
      : (entry.timeoutMs || 600000) + 15000;
    const timedOut =
      !doneMatchesId &&
      !stateFinished &&
      !reportFallback &&
      elapsedMs > effectiveTimeoutMs;

    if (timedOut) {
      entry.activeReview = false;
      changed = true;
      const timeoutMsg = 'Reviewer timed out or was interrupted without completing.';
      failPendingReview(entry.cwd, timeoutMsg, entry.requestId, entry.iteration);
      logLine(`Review watchdog cleared stalled review in ${entry.cwd} (Iter ${entry.iteration}).`);
      vscode.window.showWarningMessage(`A2A: ${timeoutMsg} Run 'a2a resume' to retry.`);
      continue;
    }

    if (doneMatchesId || stateFinished || reportFallback) {
      entry.activeReview = false;
      entry.lastAuditMtime = currMtime;
      changed = true;

      if (doneMatchesId && entry.handoffMode === 'async_terminal') {
        try {
          if (fs.existsSync(activeDonePath)) fs.unlinkSync(activeDonePath);
          if (activeDonePath !== legacyDonePath && fs.existsSync(legacyDonePath)) {
            const legacyObj = readJsonSafe(legacyDonePath);
            if (!legacyObj || !entry.requestId || legacyObj.request_id === entry.requestId) {
              fs.unlinkSync(legacyDonePath);
            }
          }
        } catch {
          // Ignore unlink failure.
        }
      }

      if (doneMatchesId && doneData && doneData.status === 'error') {
        if (entry.requestId) {
          deliveredAsyncRequestIds.add(entry.requestId);
        }
        const errMsg = doneData.error || 'Reviewer reported an error.';
        logLine(`Review error for ${entry.cwd} (Iter ${entry.iteration}): ${errMsg}`);
        vscode.window.showErrorMessage(`A2A: Review failed — ${errMsg}`);
        continue;
      }

      try {
        const audit = readJsonSafe(reportPath) || {};
        const matchDone = doneMatchesId ? doneData : null;
        const verdict =
          sessState && String(sessState.state || '').toUpperCase() === 'APPROVED'
            ? 'approved'
            : (matchDone && matchDone.verdict) || audit.verdict || 'changes_requested';
        const issues =
          matchDone && typeof matchDone.issue_count === 'number'
            ? matchDone.issue_count
            : Array.isArray(audit.issues)
              ? audit.issues.length
              : 0;
        logLine(
          `Finished Iteration ${entry.iteration} in ${entry.cwd}: ${verdict} (${issues} issue(s)).`
        );
        _handleCompletionUi(entry, verdict, issues, sessState);
      } catch {
        // Ignore unreadable audit report.
      }
    }
  }

  // Fallback monitor for watcher-based async_terminal completions without a bridge terminal entry.
  const folders = vscode.workspace.workspaceFolders || [];
  for (const folder of folders) {
    const cwd = folder.uri.fsPath;
    const key = normPath(cwd);
    const existing = terminalsByCwd.get(key);
    if (existing && existing.activeReview) {
      continue;
    }
    const wfDir = path.join(cwd, '.workflow');
    const statePath = path.join(wfDir, 'session_state.json');
    const sessState = readJsonSafe(statePath);
    if (!sessState || sessState.handoff_mode !== 'async_terminal') {
      continue;
    }
    const reqId = String(sessState.request_id || '');
    if (!reqId || deliveredAsyncRequestIds.has(reqId)) {
      continue;
    }
    if (!['APPROVED', 'CHANGES_REQUESTED', 'NEEDS_USER_INPUT'].includes(sessState.state)) {
      continue;
    }
    const pendingPath = path.join(wfDir, '.review_pending');
    if (fs.existsSync(pendingPath)) {
      continue;
    }
    const scopedDonePath = donePathFor(wfDir, reqId);
    const doneData = readJsonSafe(scopedDonePath) || readJsonSafe(path.join(wfDir, '.review_done.json'));
    const doneMatches = Boolean(doneData && doneData.request_id === reqId);
    if (!doneMatches && Number(sessState.updated_at || 0) <= 0) {
      continue;
    }
    const verdict =
      (doneMatches && doneData.verdict) ||
      (sessState.state === 'APPROVED'
        ? 'approved'
        : sessState.state === 'NEEDS_USER_INPUT'
          ? 'needs_user_input'
          : 'changes_requested');
    const issues =
      doneMatches && typeof doneData.issue_count === 'number'
        ? doneData.issue_count
        : Number(sessState.issue_count || 0);
    const fallbackEntry = {
      cwd,
      iteration: Number(sessState.iteration || 1),
      requestId: reqId,
      reviewerCli: String((sessState.reviewer && sessState.reviewer.cli) || 'codex'),
      handoffMode: 'async_terminal',
    };
    _handleCompletionUi(fallbackEntry, verdict, issues, sessState);
    changed = true;
  }

  if (changed) {
    updateStatusBar();
    pushDashboardState();
  }
}

function pollRequestFile(reqPath) {
  if (!fs.existsSync(reqPath)) {
    return;
  }
  const claimedPath = `${reqPath}.claimed.${process.pid}`;
  try {
    fs.renameSync(reqPath, claimedPath);
  } catch {
    return;
  }
  let req;
  try {
    req = JSON.parse(fs.readFileSync(claimedPath, 'utf8').replace(/^\uFEFF/, ''));
  } catch {
    try { fs.unlinkSync(claimedPath); } catch {}
    return;
  }
  if (!shouldHandleRequest(req)) {
    // Put request back cleanly if another VS Code window owns this workspace
    try {
      fs.renameSync(claimedPath, reqPath);
    } catch {
      try { fs.unlinkSync(claimedPath); } catch {}
    }
    return;
  }
  rememberHandled(req.id);
  try {
    fs.unlinkSync(claimedPath);
  } catch {
    // Ignore unlink failure.
  }
  if (req.action === 'start_dev' || req.action === 'resume_dev') {
    launchDevFromBridge(req);
  } else if (req.action === 'inject_reviewer_prompt') {
    injectPromptIntoOpenReviewer(req);
  } else {
    runCodexInTab(req);
  }
}

function recoverStaleClaimedInDir(dirPath) {
  if (!dirPath || !fs.existsSync(dirPath)) {
    return;
  }
  const nowMs = Date.now();
  try {
    const entries = fs.readdirSync(dirPath);
    for (const name of entries) {
      const match = /^(.+\.json)\.claimed\.(\d+)$/.exec(name);
      if (!match) {
        continue;
      }
      const ownerPid = Number(match[2]);
      if (ownerPid === process.pid || isPidAlive(ownerPid)) {
        continue;
      }
      const claimedPath = path.join(dirPath, name);
      let stat;
      try {
        stat = fs.statSync(claimedPath);
      } catch {
        continue;
      }
      if (nowMs - stat.mtimeMs < 15000) {
        continue;
      }
      const req = readJsonSafe(claimedPath);
      if (req && req.id && handledIds.has(req.id)) {
        try { fs.unlinkSync(claimedPath); } catch {}
        continue;
      }
      const basePath = path.join(dirPath, match[1]);
      if (!fs.existsSync(basePath)) {
        try {
          fs.renameSync(claimedPath, basePath);
          logLine(`Recovered stale claimed bridge request ${name} from dead PID ${ownerPid}.`);
        } catch {
          // Another live bridge recovered or cleaned it first.
        }
      }
    }
  } catch {
    // Ignore transient directory read errors.
  }
}

function pollRequests() {
  recoverStaleClaimedInDir(CONFIG_DIR);
  pollRequestFile(LEGACY_REQUEST_PATH);
  if (fs.existsSync(REQUESTS_DIR)) {
    recoverStaleClaimedInDir(REQUESTS_DIR);
    try {
      const files = fs.readdirSync(REQUESTS_DIR).filter((f) => f.endsWith('.json'));
      for (const file of files) {
        pollRequestFile(path.join(REQUESTS_DIR, file));
      }
    } catch {
      // Ignore transient directory read errors.
    }
  }
  checkReviewCompletions();
}

async function openAuditForCwd(targetCwd) {
  const cwd = targetCwd || getPrimaryWorkspacePath();
  if (!cwd) {
    vscode.window.showInformationMessage('A2A: Open a workspace folder first.');
    return;
  }
  const auditPath = path.join(cwd, '.workflow', 'audit.md');
  if (!fs.existsSync(auditPath)) {
    vscode.window.showInformationMessage(`A2A: No audit report found at ${auditPath}`);
    return;
  }
  const doc = await vscode.workspace.openTextDocument(auditPath);
  await vscode.window.showTextDocument(doc, { preview: false });
}

async function toggleGlobalMode() {
  const turningOn = isGlobalDisabled();
  const res = turningOn
    ? await runA2ACli(['on', '--non-interactive', '--json'])
    : await runA2ACli(['off', '--json']);

  if (!res.ok) {
    const errMsg = (res.data && res.data.error) || res.stderr || 'Validation failed.';
    vscode.window.showErrorMessage(`A2A: Cannot enable A2A — ${errMsg}`);
    return { ok: false, error: errMsg };
  }
  if (!turningOn) {
    for (const entry of terminalsByCwd.values()) {
      if (entry.activeReview) {
        entry.activeReview = false;
        failPendingReview(
          entry.cwd,
          'A2A mode turned OFF by user.',
          entry.requestId,
          entry.iteration
        );
      }
    }
  }
  logLine(turningOn ? 'Global A2A mode toggled ON.' : 'Global A2A mode toggled OFF.');
  vscode.window.showInformationMessage(
    turningOn ? 'A2A mode is now ON.' : 'A2A mode is now OFF (standalone mode).'
  );
  updateStatusBar();
  pushDashboardState();
  return { ok: true };
}

function launchDevFromBridge(req) {
  const cwd = req && req.cwd ? String(req.cwd) : getPrimaryWorkspacePath();
  if (!cwd) {
    return;
  }
  const key = normPath(cwd);
  const prevRev = terminalsByCwd.get(key);
  if (prevRev && req.action === 'resume_dev') {
    prevRev.activeReview = false;
    prevRev.disposingForNextIter = true;
    try {
      prevRev.terminal.dispose();
    } catch {
      // Ignore terminal disposal error.
    }
    terminalsByCwd.delete(key);
  }
  const existingDev = devTerminalsByCwd.get(key);
  if (existingDev) {
    try {
      existingDev.dispose();
    } catch {
      // Ignore terminal disposal error.
    }
    devTerminalsByCwd.delete(key);
  }
  const cfg = loadA2AConfig();
  const devCli = (cfg.developer && cfg.developer.cli) || 'agy';
  const terminal = vscode.window.createTerminal({
    name: `A2A Developer (${devCli})`,
    cwd,
    env: {
      A2A_ACTIVE_ROLE: 'developer',
      A2A_DEV_SESSION: '1',
    },
  });
  devTerminalsByCwd.set(key, terminal);
  terminal.show(true);
  const args = Array.isArray(req.cli_args) && req.cli_args.length
    ? req.cli_args.map((a) => shQuote(String(a))).join(' ')
    : `${req.action === 'resume_dev' ? 'resume' : 'dev'} --in-pane --workdir ${shQuote(cwd)}`;
  terminal.sendText(buildPythonCmd(TOGGLE_SCRIPT, args), true);
  logLine(`Started ${req.action === 'resume_dev' ? 'resume' : 'dev'} session in VS Code terminal for ${cwd}.`);
}

async function startDevSession() {
  const cwd = getPrimaryWorkspacePath();
  if (!cwd) {
    vscode.window.showInformationMessage('A2A: Open a workspace folder first.');
    return;
  }
  const key = normPath(cwd);
  const existingDev = devTerminalsByCwd.get(key);
  if (
    existingDev &&
    existingDev.exitStatus === undefined &&
    vscode.window.terminals.includes(existingDev)
  ) {
    existingDev.show(true);
    return;
  }
  const cfg = loadA2AConfig();
  const devCli = (cfg.developer && cfg.developer.cli) || 'agy';
  const terminal = vscode.window.createTerminal({
    name: `A2A Developer (${devCli})`,
    cwd,
    env: {
      A2A_ACTIVE_ROLE: 'developer',
      A2A_DEV_SESSION: '1',
    },
  });
  devTerminalsByCwd.set(key, terminal);
  terminal.show(true);
  terminal.sendText(
    buildPythonCmd(TOGGLE_SCRIPT, `dev --workdir ${shQuote(cwd)}`),
    true
  );
}

function resumeWorkflow() {
  const cwd = getPrimaryWorkspacePath();
  if (!cwd) {
    vscode.window.showInformationMessage('A2A: Open a workspace folder first.');
    return;
  }
  const key = normPath(cwd);
  const prevRev = terminalsByCwd.get(key);
  if (prevRev) {
    prevRev.activeReview = false;
    prevRev.disposingForNextIter = true;
    try {
      prevRev.terminal.dispose();
    } catch {
      // Ignore terminal disposal error.
    }
    terminalsByCwd.delete(key);
  }
  const cfg = loadA2AConfig();
  const devCli = (cfg.developer && cfg.developer.cli) || 'agy';
  const existingDev = devTerminalsByCwd.get(key);
  if (existingDev) {
    try {
      existingDev.dispose();
    } catch {
      // Ignore terminal disposal error.
    }
    devTerminalsByCwd.delete(key);
  }
  const terminal = vscode.window.createTerminal({
    name: `A2A Developer (${devCli})`,
    cwd,
    env: {
      A2A_ACTIVE_ROLE: 'developer',
      A2A_DEV_SESSION: '1',
    },
  });
  devTerminalsByCwd.set(key, terminal);
  terminal.show(true);
  terminal.sendText(
    buildPythonCmd(TOGGLE_SCRIPT, `resume --workdir ${shQuote(cwd)}`),
    true
  );
  logLine(`Resuming workflow from saved checkpoint in ${cwd}...`);
  pushDashboardState(false);
}

async function stopActiveWorkflow() {
  const stoppedCwds = new Set();
  for (const [, entry] of terminalsByCwd.entries()) {
    if (entry.activeReview) {
      entry.activeReview = false;
      const wfDir = path.join(entry.cwd, '.workflow');
      try {
        atomicWriteFileSync(
          path.join(wfDir, '.stop_requested'),
          JSON.stringify({ timestamp: Date.now() / 1000, source: 'vscode' })
        );
      } catch {
        // Ignore stop signal write failure.
      }
      failPendingReview(
        entry.cwd,
        `Workflow stopped by user from ${getHostIdeName()}.`,
        entry.requestId,
        entry.iteration
      );
      stoppedCwds.add(entry.cwd);
    }
  }
  const cwd = getPrimaryWorkspacePath();
  if (cwd) {
    const wfDir = path.join(cwd, '.workflow');
    const pendingPath = path.join(wfDir, '.review_pending');
    const pidPath = path.join(wfDir, '.active_pid.json');
    const sess = readJsonSafe(path.join(wfDir, 'session_state.json'));
    const activeState = sess && ['REVIEW_PENDING', 'REVIEWER_ACTIVE', 'DEVELOPER_ACTIVE'].includes(String(sess.state || ''));
    if (fs.existsSync(pendingPath) || fs.existsSync(pidPath) || activeState) {
      if (!stoppedCwds.has(cwd)) {
        failPendingReview(
          cwd,
          `Workflow stopped by user from ${getHostIdeName()}.`,
          sess && sess.request_id ? String(sess.request_id) : '',
          sess && sess.iteration ? Number(sess.iteration) : 1
        );
        stoppedCwds.add(cwd);
      }
    }
  }
  for (const targetCwd of stoppedCwds) {
    await runA2ACli(['stop', '--workdir', targetCwd], 10000).catch(() => {});
  }
  updateStatusBar();
  pushDashboardState();
  if (stoppedCwds.size > 0) {
    logLine(`Stopped active workflow in ${stoppedCwds.size} workspace(s).`);
    vscode.window.showInformationMessage('A2A: Workflow stopped & checkpoint saved.');
  } else {
    vscode.window.showInformationMessage('A2A: No active workflow to stop.');
  }
}

function cancelActiveReview() {
  return stopActiveWorkflow();
}

function parseAuditMarkdownFallback(auditMdPath) {
  try {
    if (!fs.existsSync(auditMdPath)) return null;
    const raw = fs.readFileSync(auditMdPath, 'utf8').replace(/^\uFEFF/, '');
    if (!raw.trim()) return null;
    const iterMatch = /\(Iteration\s+(\d+)\)/i.exec(raw);
    const verdictMatch = /^-\s+\*\*Verdict:\*\*\s*(.+)$/im.exec(raw);
    const summaryMatch = /^-\s+\*\*Summary:\*\*\s*(.+)$/im.exec(raw);
    const testsMatch =
      /^-\s+\*\*Tests Run:\*\*\s*`([^`]*)`\s*\(exit_code:\s*([^,]+),\s*executed:\s*(\d+),\s*passed:\s*(\d+),\s*failed:\s*(\d+)\)/im.exec(
        raw
      );
    const verdictRaw = (verdictMatch ? verdictMatch[1] : '').toUpperCase();
    const verdict = verdictRaw.includes('APPROVED')
      ? 'approved'
      : verdictRaw.includes('NEEDS USER INPUT')
        ? 'needs_user_input'
        : 'changes_requested';
    return {
      iteration: iterMatch ? Number(iterMatch[1]) || 1 : 1,
      verdict,
      summary: summaryMatch ? summaryMatch[1].trim() : '',
      tests_run: testsMatch
        ? {
            command: testsMatch[1],
            exit_code: Number.isFinite(Number(testsMatch[2])) ? Number(testsMatch[2]) : null,
            executed: Number(testsMatch[3]) || 0,
            passed: Number(testsMatch[4]) || 0,
            failed: Number(testsMatch[5]) || 0,
          }
        : undefined,
    };
  } catch {
    return null;
  }
}

function fetchStatusPayload() {
  const cwd = getPrimaryWorkspacePath() || os.homedir();
  const wfDir = path.join(cwd, '.workflow');
  const cfg = loadA2AConfig();
  const hooksData = readJsonSafe(HOOKS_JSON);
  const hookEnabled = Boolean(
    hooksData && hooksData['codex-auto-review'] && hooksData['codex-auto-review'].enabled
  );
  const globalOff = isGlobalDisabled();
  const devCli = (cfg.developer && cfg.developer.cli) || 'agy';
  const active =
    !globalOff && (devCli !== 'agy' || (hookEnabled && fs.existsSync(RULE_ACTIVE)));

  const sessData = readJsonSafe(path.join(wfDir, 'session_state.json'));
  const stateData = readJsonSafe(path.join(wfDir, '.hook_state.json'));
  const rawAudit = readJsonSafe(path.join(wfDir, 'audit_report.json'));
  const mdAudit = !rawAudit ? parseAuditMarkdownFallback(path.join(wfDir, 'audit.md')) : null;
  const currentIter =
    (stateData && Number.isFinite(Number(stateData.iteration)) ? Number(stateData.iteration) : 0) ||
    (sessData && Number.isFinite(Number(sessData.iteration)) ? Number(sessData.iteration) : 0) ||
    (mdAudit ? mdAudit.iteration : 0);

  const latestAudit = rawAudit && typeof rawAudit === 'object'
    ? {
        verdict: rawAudit.verdict,
        summary: rawAudit.summary,
        tests_run: rawAudit.tests_run,
        issues: Array.isArray(rawAudit.issues) ? rawAudit.issues.slice(0, 10) : [],
        issue_count: Array.isArray(rawAudit.issues) ? rawAudit.issues.length : 0,
      }
    : mdAudit
      ? {
          verdict: mdAudit.verdict,
          summary: mdAudit.summary,
          tests_run: mdAudit.tests_run,
          issues: [],
          issue_count: 0,
        }
      : null;

  const reqPresent = fs.existsSync(path.join(wfDir, '.review_request.json'));
  const pendingPresent = fs.existsSync(path.join(wfDir, '.review_pending'));

  const rawProjCfg = readJsonSafe(path.join(wfDir, 'config.json'));
  const projectConfig = {
    max_iterations: 0,
    timeout: 300,
    block_on_severities: ['critical', 'high', 'medium'],
    preflight_checks: true,
    diff_scoped: true,
    reviewer_profile: 'default',
    test_command: '',
    ...(rawProjCfg && typeof rawProjCfg === 'object' ? rawProjCfg : {}),
  };

  const extPkg = readJsonSafe(path.join(__dirname, 'package.json'));
  const extVersion = (extPkg && typeof extPkg.version === 'string' && extPkg.version.trim()) || '0.2.0';

  return {
    version: extVersion,
    global_mode: active ? 'on' : 'off',
    hooks_enabled: hookEnabled,
    handoff_rule: fs.existsSync(RULE_ACTIVE) ? 'active' : 'disabled',
    vscode_bridge: 'alive',
    codex_watcher: isWatcherHeartbeatFresh(cwd) ? 'alive' : 'inactive',
    project: path.basename(cwd),
    project_path: cwd,
    project_enabled: !isProjectDisabled(cwd),
    review_in_progress: reqPresent || pendingPresent,
    current_iteration: currentIter,
    session_state:
      sessData ||
      (mdAudit && mdAudit.verdict === 'approved'
        ? { state: 'APPROVED', active_role: 'user', iteration: currentIter }
        : { state: 'IDLE', active_role: 'user', iteration: currentIter }),
    developer: cfg.developer,
    reviewer: cfg.reviewer,
    project_config: projectConfig,
    latest_audit: latestAudit,
  };
}

async function fetchProvidersPayload(force = false) {
  if (!force && Array.isArray(cachedProviders) && cachedProviders.length > 0) {
    return cachedProviders;
  }
  if (!force && providersInFlight) {
    return providersInFlight;
  }
  providersInFlight = cliDiscovery
    .discoverProviders({
      forceRefresh: force,
      configDir: CONFIG_DIR,
    })
    .then((providersList) => {
      if (Array.isArray(providersList) && providersList.length > 0) {
        cachedProviders = providersList;
        lastProvidersError = '';
      } else {
        lastProvidersError = 'No providers returned by native CLI discovery.';
        logLine(`Provider discovery returned empty list (force=${force}).`);
      }
      return cachedProviders || [];
    })
    .catch((err) => {
      const detail = (err && (err.message || String(err))) || 'Native CLI discovery failed.';
      lastProvidersError = detail;
      logLine(`Provider discovery failed (force=${force}): ${detail}`);
      return cachedProviders || [];
    })
    .finally(() => {
      providersInFlight = null;
    });
  return providersInFlight;
}

function loadDashboardTheme() {
  try {
    if (fs.existsSync(DASHBOARD_THEME_PATH)) {
      const val = fs.readFileSync(DASHBOARD_THEME_PATH, 'utf8').trim();
      if (val) return val;
    }
  } catch {
    // Ignore read error and fall back to webview default.
  }
  return 'carbon-obsidian';
}

async function pushDashboardState(forceProviders = false) {
  if (!dashboardPanel) {
    return;
  }
  const status = fetchStatusPayload();
  const dashboardTheme = loadDashboardTheme();
  updateStatusBar();
  const hasProviders = Array.isArray(cachedProviders) && cachedProviders.length > 0;
  dashboardPanel.webview.postMessage({
    type: 'state',
    status,
    providers: hasProviders ? cachedProviders : [],
    dashboardTheme,
  });
  if (forceProviders || !hasProviders) {
    const providersList = await fetchProvidersPayload(forceProviders);
    if (dashboardPanel) {
      dashboardPanel.webview.postMessage({
        type: 'state',
        status: fetchStatusPayload(),
        providers: providersList,
        dashboardTheme,
      });
      if (!forceProviders && providersList.length === 0 && lastProvidersError) {
        dashboardPanel.webview.postMessage({
          type: 'feedback',
          ok: false,
          text: `CLI/model discovery failed: ${lastProvidersError}.`,
        });
      }
    }
  }
}

function getDashboardHtml(webview) {
  const nonce = crypto.randomBytes(16).toString('hex');
  const scriptUri = webview.asWebviewUri(
    vscode.Uri.file(path.join(__dirname, 'media', 'dashboard.js'))
  );
  const styleUri = webview.asWebviewUri(
    vscode.Uri.file(path.join(__dirname, 'media', 'dashboard.css'))
  );
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${webview.cspSource} data:; style-src ${webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}'; font-src ${webview.cspSource};" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>A2A Command Center</title>
<link rel="stylesheet" href="${styleUri}" />
</head>
<body>
  <div id="root"></div>
  <script nonce="${nonce}" src="${scriptUri}"></script>
</body>
</html>`;
}

function openDashboard() {
  if (dashboardPanel) {
    dashboardPanel.reveal(vscode.ViewColumn.One);
    pushDashboardState(false);
    return;
  }

  dashboardPanel = vscode.window.createWebviewPanel(
    'a2aDashboard',
    'A2A Control Dashboard',
    vscode.ViewColumn.One,
    {
      enableScripts: true,
      retainContextWhenHidden: true,
      localResourceRoots: [vscode.Uri.file(path.join(__dirname, 'media'))],
    }
  );
  dashboardPanel.webview.html = getDashboardHtml(dashboardPanel.webview);

  dashboardPanel.webview.onDidReceiveMessage(async (msg) => {
    const cwd = getPrimaryWorkspacePath() || os.homedir();
    if (msg.type === 'ready') {
      await pushDashboardState(false);
    } else if (msg.type === 'refreshModels') {
      await pushDashboardState(true);
      if (dashboardPanel) {
        const list = Array.isArray(cachedProviders) ? cachedProviders : [];
        const installedCount = list.filter((p) => p && p.installed).length;
        if (lastProvidersError) {
          dashboardPanel.webview.postMessage({
            type: 'feedback',
            ok: false,
            text: `Refresh failed: ${lastProvidersError}`,
          });
        } else if (installedCount === 0) {
          dashboardPanel.webview.postMessage({
            type: 'feedback',
            ok: false,
            text: 'No supported AI CLIs found in shell PATH or default folders. Install one and click Refresh Models.',
          });
        } else {
          dashboardPanel.webview.postMessage({
            type: 'feedback',
            ok: true,
            text: `Model catalog and authentication status refreshed (${installedCount} installed CLI(s) found).`,
          });
        }
      }
    } else if (msg.type === 'toggleGlobal') {
      const res = await toggleGlobalMode();
      if (dashboardPanel) {
        if (!res.ok) {
          dashboardPanel.webview.postMessage({
            type: 'feedback',
            ok: false,
            text: res.error,
          });
        } else {
          dashboardPanel.webview.postMessage({ type: 'doneOp' });
        }
      }
      await pushDashboardState(false);
    } else if (msg.type === 'toggleProject') {
      const flagPath = path.join(cwd, '.workflow', '.a2a_disabled');
      try {
        if (fs.existsSync(flagPath)) {
          fs.unlinkSync(flagPath);
        } else {
          atomicWriteFileSync(flagPath, 'off\n');
        }
      } catch (err) {
        vscode.window.showErrorMessage(`A2A: Failed to toggle project: ${err.message}`);
      }
      await pushDashboardState(false);
    } else if (msg.type === 'saveRole') {
      let savedOk = false;
      let errText = 'Failed to save configuration.';
      if (findUsablePython()) {
        const args = [
          'configure',
          '--role',
          msg.role,
          '--cli',
          msg.cli,
          '--model',
          msg.model || 'auto',
          '--effort',
          msg.effort || 'default',
          '--json',
        ];
        if (msg.manual) {
          args.push('--manual');
        }
        const res = await runA2ACli(args, 25000);
        savedOk = res.ok && (!res.data || res.data.ok !== false);
        errText = (res.data && res.data.error) || res.stderr || errText;
      } else {
        const nodeRes = await cliDiscovery.saveRoleConfig({
          role: msg.role,
          cli: msg.cli,
          model: msg.model || 'auto',
          effort: msg.effort || 'default',
          manual: Boolean(msg.manual),
          configDir: CONFIG_DIR,
        });
        savedOk = nodeRes.ok;
        errText = nodeRes.error || errText;
      }
      if (dashboardPanel) {
        dashboardPanel.webview.postMessage({
          type: 'feedback',
          ok: savedOk,
          savedRole: savedOk ? msg.role : null,
          text: savedOk
            ? `Saved ${msg.role} configuration (${msg.cli}: ${msg.model || 'default'}).`
            : errText,
        });
      }
      await pushDashboardState(false);
    } else if (msg.type === 'saveProjectConfig') {
      const updates = msg.config || {};
      let firstErr = '';
      for (const [k, rawVal] of Object.entries(updates)) {
        const res = await runA2ACli(
          ['config', 'set', k, String(rawVal), '--workdir', cwd, '--json'],
          10000
        );
        if (!res.ok) {
          firstErr = (res.data && res.data.error) || res.stderr || `Invalid value for ${k}.`;
          break;
        }
      }
      if (dashboardPanel) {
        dashboardPanel.webview.postMessage({
          type: 'feedback',
          ok: !firstErr,
          savedConfig: !firstErr,
          text: firstErr || 'Saved project workflow config (.workflow/config.json).',
        });
      }
      await pushDashboardState(false);
    } else if (msg.type === 'resetProjectConfig') {
      const res = await runA2ACli(['config', 'reset', '--workdir', cwd, '--json'], 10000);
      if (dashboardPanel) {
        const errMsg = (res.data && res.data.error) || res.stderr || 'Reset failed.';
        dashboardPanel.webview.postMessage({
          type: 'feedback',
          ok: res.ok,
          savedConfig: res.ok,
          text: res.ok ? 'Reset .workflow/config.json to defaults.' : errMsg,
        });
      }
      await pushDashboardState(false);
    } else if (msg.type === 'startSession') {
      await startDevSession();
    } else if (msg.type === 'resumeWorkflow') {
      resumeWorkflow();
    } else if (msg.type === 'stopWorkflow' || msg.type === 'cancelReview') {
      await stopActiveWorkflow();
    } else if (msg.type === 'cleanSignals') {
      const res = await runA2ACli(['clean', '--workdir', cwd], 10000);
      const wfDir = path.join(cwd, '.workflow');
      try {
        for (const f of fs.readdirSync(wfDir)) {
          if (f.startsWith('.review_done') || f === '.active_pid.json' || f === '.stop_requested') {
            fs.unlinkSync(path.join(wfDir, f));
          }
        }
      } catch {
        // Ignore directory read/unlink errors.
      }
      if (dashboardPanel) {
        dashboardPanel.webview.postMessage({
          type: 'feedback',
          ok: res.ok,
          text: res.ok ? (res.stdout || 'Cleaned runtime signal files.') : (res.stderr || 'Clean signals failed.'),
        });
      }
      await pushDashboardState(false);
    } else if (msg.type === 'resetWorkflow') {
      const key = normPath(cwd);
      const wfDir = path.join(cwd, '.workflow');
      try {
        atomicWriteFileSync(
          path.join(wfDir, '.stop_requested'),
          JSON.stringify({ timestamp: Date.now() / 1000, source: 'vscode_reset' })
        );
      } catch {
        // Ignore stop signal write failure if .workflow does not exist yet.
      }
      const prevEntry = terminalsByCwd.get(key);
      if (prevEntry) {
        prevEntry.activeReview = false;
        prevEntry.disposingForNextIter = true;
        try {
          prevEntry.terminal.dispose();
        } catch {
          // Ignore terminal disposal error.
        }
        terminalsByCwd.delete(key);
      }
      const prevDev = devTerminalsByCwd.get(key);
      if (prevDev) {
        try {
          prevDev.dispose();
        } catch {
          // Ignore developer terminal disposal error.
        }
        devTerminalsByCwd.delete(key);
      }
      const res = await runA2ACli(['reset', '--workdir', cwd, '--yes', '--json'], 15000);
      const ok = res.ok && (!res.data || res.data.ok !== false);
      const removed = res.data && typeof res.data.removed === 'number' ? res.data.removed : 0;
      if (ok) {
        deliveredAsyncRequestIds.clear();
        handledIds.clear();
      }
      updateStatusBar();
      if (dashboardPanel) {
        const errMsg = (res.data && res.data.error) || res.stderr || 'Failed to clear workflow state.';
        dashboardPanel.webview.postMessage({
          type: 'feedback',
          ok,
          text: ok
            ? `Cleared ${removed} workflow item(s); ready to start fresh.`
            : errMsg,
        });
      }
      await pushDashboardState(false);
    } else if (msg.type === 'openAudit') {
      await openAuditForCwd(null);
    } else if (msg.type === 'saveDashboardTheme' && typeof msg.themeId === 'string') {
      try {
        atomicWriteFileSync(DASHBOARD_THEME_PATH, msg.themeId.trim() + '\n');
      } catch {
        // Non-fatal: webview state/localStorage also persist theme choice.
      }
      updateStatusBar();
    }
  });

  dashboardPanel.onDidDispose(() => {
    dashboardPanel = null;
  });
}

async function showControlMenu() {
  const globalOff = isGlobalDisabled();
  const items = [
    {
      label: '$(dashboard) Open A2A Control Dashboard',
      description: 'Configure Developer/Reviewer CLIs, models & view live status',
      action: openDashboard,
    },
    {
      label: globalOff ? '$(play) Turn A2A ON' : '$(circle-slash) Turn A2A OFF',
      description: globalOff ? 'Validate & enable A2A review loop' : 'Switch to standalone mode',
      action: toggleGlobalMode,
    },
    {
      label: '$(refresh) Refresh CLI & Model Catalog',
      description: 'Re-probe installed CLIs, auth status & accessible models',
      action: () => pushDashboardState(true),
    },
    {
      label: '$(file-text) Open Latest Audit Report',
      description: '.workflow/audit.md',
      action: () => openAuditForCwd(null),
    },
    {
      label: '$(rocket) Start Multi-CLI Dev Session',
      description: 'Run configured Developer -> Reviewer loop (works with any CLI)',
      action: startDevSession,
    },
    {
      label: '$(debug-continue) Resume Workflow',
      description: 'Resume from exact stopped Developer or Reviewer checkpoint',
      action: resumeWorkflow,
    },
    {
      label: '$(stop-circle) Stop Workflow',
      description: 'Stop active Developer/Reviewer workflow & save checkpoint',
      action: stopActiveWorkflow,
    },
  ];
  const picked = await vscode.window.showQuickPick(items, {
    placeHolder: 'A2A Multi-CLI Developer + Reviewer',
  });
  if (picked) {
    await picked.action();
  }
}

function activate(context) {
  extensionRootPath = (context && context.extensionPath) || __dirname;
  outputChannel = vscode.window.createOutputChannel('A2A Multi-CLI Studio');
  statusBarItem = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Right,
    100
  );
  statusBarItem.command = 'a2aBridge.dashboard';

  statusBarDotItem = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Right,
    99
  );
  statusBarDotItem.command = 'a2aBridge.dashboard';

  writeHeartbeat();
  updateStatusBar();
  const syncTriggered = ensureBundledCliSynced(context);
  if (!syncTriggered) {
    setTimeout(() => {
      fetchProvidersPayload(true).catch(() => {});
    }, 1500);
  }

  const hbTimer = setInterval(() => {
    writeHeartbeat();
    updateStatusBar();
    if (dashboardPanel && dashboardPanel.visible) {
      pushDashboardState(false);
    }
  }, 3000);
  const pollTimer = setInterval(pollRequests, 400);

  const closeSub = vscode.window.onDidCloseTerminal((closed) => {
    let closedChanged = false;
    for (const [key, term] of devTerminalsByCwd.entries()) {
      if (term === closed) {
        devTerminalsByCwd.delete(key);
        const revEntry = terminalsByCwd.get(key);
        if (revEntry && revEntry.activeReview) {
          revEntry.activeReview = false;
          failPendingReview(
            revEntry.cwd,
            'Developer terminal closed mid-session.',
            revEntry.requestId,
            revEntry.iteration
          );
          closedChanged = true;
        }
      }
    }
    for (const [key, entry] of terminalsByCwd.entries()) {
      if (entry.terminal === closed) {
        if (entry.activeReview && !entry.disposingForNextIter) {
          logLine(`Reviewer terminal closed mid-review in ${entry.cwd}; unblocking developer.`);
          failPendingReview(
            entry.cwd,
            'Reviewer terminal closed before review completed.',
            entry.requestId,
            entry.iteration
          );
        }
        terminalsByCwd.delete(key);
        closedChanged = true;
      }
    }
    if (closedChanged) {
      updateStatusBar();
      pushDashboardState(false);
    }
  });

  const shellExecSub =
    typeof vscode.window.onDidEndTerminalShellExecution === 'function'
      ? vscode.window.onDidEndTerminalShellExecution((ev) => {
          const term = ev && ev.terminal;
          if (!term) {
            return;
          }
          for (const entry of terminalsByCwd.values()) {
            if (entry.terminal === term && entry.activeReview) {
              const firedReqId = entry.requestId;
              const firedStartedAt = entry.startedAt || 0;
              setTimeout(() => {
                checkReviewCompletions();
                const ageMs = Date.now() - (entry.startedAt || 0);
                // Ignore stale shell-end events emitted while reusing an existing tab or while live watcher is still active.
                if (
                  entry.activeReview &&
                  entry.requestId === firedReqId &&
                  entry.startedAt === firedStartedAt &&
                  ageMs >= 3000 &&
                  !isWatcherHeartbeatFresh(entry.cwd)
                ) {
                  entry.activeReview = false;
                  logLine(`Reviewer command exited mid-review in ${entry.cwd}; clearing active spinner.`);
                  failPendingReview(
                    entry.cwd,
                    'Reviewer CLI exited or was interrupted.',
                    entry.requestId,
                    entry.iteration
                  );
                  updateStatusBar();
                  pushDashboardState(false);
                }
              }, 500);
            }
          }
        })
      : { dispose() {} };

  const themeSub = vscode.window.onDidChangeActiveColorTheme(() => {
    updateStatusBar();
  });

  context.subscriptions.push(
    outputChannel,
    statusBarItem,
    statusBarDotItem,
    closeSub,
    shellExecSub,
    themeSub,
    vscode.commands.registerCommand('a2aBridge.dashboard', openDashboard),
    vscode.commands.registerCommand('a2aBridge.menu', showControlMenu),
    vscode.commands.registerCommand('a2aBridge.toggleMode', toggleGlobalMode),
    vscode.commands.registerCommand('a2aBridge.refreshModels', () => pushDashboardState(true)),
    vscode.commands.registerCommand('a2aBridge.openAudit', () => openAuditForCwd(null)),
    vscode.commands.registerCommand('a2aBridge.startSession', startDevSession),
    vscode.commands.registerCommand('a2aBridge.resumeWorkflow', resumeWorkflow),
    vscode.commands.registerCommand('a2aBridge.stopWorkflow', stopActiveWorkflow),
    vscode.commands.registerCommand('a2aBridge.cancelReview', stopActiveWorkflow),
    { dispose: () => clearInterval(hbTimer) },
    { dispose: () => clearInterval(pollTimer) },
    { dispose: () => syncStatusPulseTimer(false) }
  );
}

function deactivate() {
  syncStatusPulseTimer(false);
  try {
    if (fs.existsSync(BRIDGE_REG_PATH)) {
      fs.unlinkSync(BRIDGE_REG_PATH);
    }
    const alive = readJsonSafe(ALIVE_PATH);
    if (alive && Number(alive.pid) === process.pid && fs.existsSync(ALIVE_PATH)) {
      fs.unlinkSync(ALIVE_PATH);
    }
  } catch {
    // Ignore cleanup errors on shutdown.
  }
}

module.exports = {
  activate,
  deactivate,
  DASHBOARD_STATUS_THEMES,
  buildStatusBarAppearance,
};
