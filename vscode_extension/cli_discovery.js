'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile, execFileSync } = require('child_process');

const PROVIDER_CACHE_TTL_SEC = 86400; // 24 hours
const PROVIDER_NEGATIVE_CACHE_TTL_SEC = 300; // 5 minutes
const SHELL_PATH_TTL_MS = 60000;

const AUTH_ERROR_MARKERS = [
  'not logged in',
  'login required',
  'unauthorized',
  'unauthenticated',
  'authentication',
  'expired',
  'invalid token',
  'api key',
  'sign in',
  're-authenticate',
];

const DEV_PRIORITY = ['agy', 'claude', 'codex', 'gemini', 'copilot', 'minimax', 'kilocode'];
const REV_PRIORITY = ['codex', 'claude', 'agy', 'gemini', 'copilot', 'minimax', 'kilocode'];

let cachedEnvSnapshot = null;

function defaultConfigDir(homeDir = os.homedir()) {
  return path.join(homeDir, '.gemini', 'config');
}

function readJsonSafe(filePath) {
  try {
    if (!fs.existsSync(filePath)) return null;
    const raw = fs.readFileSync(filePath, 'utf8').replace(/^\uFEFF/, '');
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function atomicWriteFileSync(targetPath, content) {
  const dir = path.dirname(targetPath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = `${targetPath}.tmp.${process.pid}.${Date.now()}`;
  fs.writeFileSync(tmpPath, content, 'utf8');
  try {
    fs.renameSync(tmpPath, targetPath);
  } catch {
    fs.copyFileSync(tmpPath, targetPath);
    try {
      fs.unlinkSync(tmpPath);
    } catch {
      // Ignore temp cleanup failure.
    }
  }
}

function looksLikeAuthError(text) {
  const low = String(text || '').toLowerCase();
  return AUTH_ERROR_MARKERS.some((m) => low.includes(m));
}

function expandWinEnvVars(raw, baseEnv = process.env, homeDir = os.homedir()) {
  const fallbackMap = {
    USERPROFILE: homeDir,
    HOME: homeDir,
    LOCALAPPDATA: path.join(homeDir, 'AppData', 'Local'),
    APPDATA: path.join(homeDir, 'AppData', 'Roaming'),
    ProgramFiles: 'C:\\Program Files',
    SystemRoot: 'C:\\Windows',
  };
  return String(raw || '').replace(/%([^%]+)%/g, (_, name) => {
    const exact = baseEnv[name];
    if (exact !== undefined) return exact;
    const upperKey = Object.keys(baseEnv).find((k) => k.toUpperCase() === name.toUpperCase());
    if (upperKey && baseEnv[upperKey] !== undefined) return baseEnv[upperKey];
    const fbKey = Object.keys(fallbackMap).find((k) => k.toUpperCase() === name.toUpperCase());
    return fbKey ? fallbackMap[fbKey] : `%${name}%`;
  });
}

function getWindowsRegistryPathDirs(baseEnv = process.env, homeDir = os.homedir()) {
  const dirs = [];
  const regKeys = [
    'HKCU\\Environment',
    'HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment',
  ];
  for (const key of regKeys) {
    try {
      const out = execFileSync('reg', ['query', key, '/v', 'Path'], {
        timeout: 2500,
        windowsHide: true,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      });
      const match = /Path\s+REG_(?:EXPAND_)?SZ\s+(.+)/i.exec(out || '');
      if (match && match[1]) {
        for (const raw of match[1].split(path.delimiter)) {
          const cleaned = expandWinEnvVars(raw.trim().replace(/^"|"$/g, ''), baseEnv, homeDir);
          if (cleaned) dirs.push(cleaned);
        }
      }
    } catch {
      // Registry query optional; ignore errors.
    }
  }
  return dirs;
}

function getPosixLoginShellInfo(baseEnv = process.env) {
  const shells = [];
  const envShell = (baseEnv.SHELL || '').trim();
  if (envShell && fs.existsSync(envShell)) shells.push(envShell);
  for (const s of ['/bin/bash', '/bin/zsh', '/usr/bin/bash', '/usr/bin/zsh']) {
    if (!shells.includes(s) && fs.existsSync(s)) shells.push(s);
  }
  if (shells.length === 0) shells.push('bash');

  const mergedPaths = [];
  const commandMap = {};
  const names = ['agy', 'codex', 'claude', 'gemini', 'copilot', 'mcode', 'minimax', 'kilocode', 'kilo', 'python3', 'python'];
  const script = [
    'printf "__A2A_PATH__%s__A2A_END__\\n" "$PATH"',
    `for c in ${names.join(' ')}; do p=$(command -v "$c" 2>/dev/null || true); if [ -n "$p" ]; then printf "__A2A_CMD__%s=%s\\n" "$c" "$p"; fi; done`,
  ].join('; ');

  for (const sh of shells.slice(0, 2)) {
    for (const args of [['-lic', script], ['-lc', script]]) {
      try {
        const out = execFileSync(sh, args, {
          timeout: 3000,
          encoding: 'utf8',
          stdio: ['ignore', 'pipe', 'ignore'],
          env: baseEnv,
        });
        const pathMatch = /__A2A_PATH__(.*?)__A2A_END__/.exec(out || '');
        if (pathMatch && pathMatch[1]) {
          for (const entry of pathMatch[1].split(':')) {
            if (entry.trim()) mergedPaths.push(entry.trim());
          }
        }
        for (const line of String(out || '').split(/\r?\n/)) {
          const cmdMatch = /^__A2A_CMD__([a-z0-9_-]+)=(.+)$/.exec(line.trim());
          if (cmdMatch && cmdMatch[1] && cmdMatch[2] && !commandMap[cmdMatch[1]]) {
            commandMap[cmdMatch[1]] = cmdMatch[2].trim();
          }
        }
        break;
      } catch {
        // Try next flag or shell.
      }
    }
  }
  return { shellPaths: mergedPaths, commandMap };
}

function getCommonCliBinDirs({ platform = process.platform, homeDir = os.homedir(), env = process.env } = {}) {
  const candidates = [];
  if (platform === 'win32') {
    const localApp = env.LOCALAPPDATA || path.join(homeDir, 'AppData', 'Local');
    const roamingApp = env.APPDATA || path.join(homeDir, 'AppData', 'Roaming');
    const progFiles = env.ProgramFiles || 'C:\\Program Files';
    candidates.push(
      path.join(homeDir, '.local', 'bin'),
      path.join(roamingApp, 'npm'),
      path.join(localApp, 'npm'),
      path.join(progFiles, 'nodejs'),
      path.join(localApp, 'Programs', 'nodejs'),
      path.join(homeDir, 'scoop', 'shims'),
      path.join(homeDir, '.volta', 'bin'),
      path.join(localApp, 'pnpm'),
      path.join(localApp, 'Yarn', 'bin'),
      path.join(localApp, 'Microsoft', 'WinGet', 'Links'),
      path.join(localApp, 'Microsoft', 'WindowsApps'),
      path.join(localApp, 'agy', 'bin'),
      path.join(localApp, 'Programs', 'OpenAI', 'Codex', 'bin'),
      path.join(localApp, 'Programs', 'Microsoft VS Code', 'bin'),
      path.join(localApp, 'Programs', 'Microsoft VS Code', 'bin', 'copilot-shim'),
      path.join(progFiles, 'Microsoft VS Code', 'bin'),
      path.join(progFiles, 'Microsoft VS Code', 'bin', 'copilot-shim'),
      path.join(roamingApp, 'Code', 'User', 'globalStorage', 'github.copilot-chat', 'copilotCli'),
      path.join(homeDir, '.copilot', 'bin'),
      path.join(homeDir, '.claude', 'local'),
      path.join(homeDir, '.minimax-code'),
      path.join(homeDir, '.bun', 'bin')
    );
    for (const varName of ['NVM_SYMLINK', 'NVM_HOME', 'PNPM_HOME', 'VOLTA_HOME', 'BUN_INSTALL']) {
      const val = (env[varName] || '').trim();
      if (val) {
        candidates.push(varName === 'VOLTA_HOME' || varName === 'BUN_INSTALL' ? path.join(val, 'bin') : val);
      }
    }
    candidates.push(...getWindowsRegistryPathDirs(env, homeDir));
  } else {
    candidates.push(
      path.join(homeDir, '.local', 'bin'),
      path.join(homeDir, '.claude', 'local'),
      path.join(homeDir, '.copilot', 'bin'),
      path.join(homeDir, '.npm-global', 'bin'),
      path.join(homeDir, '.volta', 'bin'),
      path.join(homeDir, '.bun', 'bin'),
      path.join(homeDir, '.local', 'share', 'pnpm'),
      path.join(homeDir, '.cargo', 'bin'),
      path.join(homeDir, 'bin'),
      '/opt/homebrew/bin',
      '/opt/homebrew/sbin',
      '/usr/local/bin',
      '/Applications/Antigravity.app/Contents/Resources/app/bin'
    );
    for (const rootDir of [
      path.join(homeDir, '.nvm', 'versions', 'node'),
      path.join(homeDir, '.fnm', 'node-versions'),
    ]) {
      try {
        if (fs.existsSync(rootDir)) {
          const entries = fs.readdirSync(rootDir).sort().reverse();
          for (const entry of entries) {
            const binDir = rootDir.includes('.fnm')
              ? path.join(rootDir, entry, 'installation', 'bin')
              : path.join(rootDir, entry, 'bin');
            candidates.push(binDir);
          }
        }
      } catch {
        // Ignore version dir scan failure.
      }
    }
  }
  return candidates;
}

function getEnrichedEnv({ platform = process.platform, homeDir = os.homedir(), forceRefresh = false } = {}) {
  const now = Date.now();
  if (
    !forceRefresh &&
    cachedEnvSnapshot &&
    cachedEnvSnapshot.platform === platform &&
    cachedEnvSnapshot.homeDir === homeDir &&
    now - cachedEnvSnapshot.ts < SHELL_PATH_TTL_MS
  ) {
    return cachedEnvSnapshot;
  }

  const env = { ...process.env };
  const pathKey = Object.keys(env).find((k) => k.toUpperCase() === 'PATH') || 'PATH';
  const currentEntries = String(env[pathKey] || '')
    .split(path.delimiter)
    .map((s) => s.trim())
    .filter(Boolean);

  let shellPaths = [];
  let commandMap = {};
  if (platform !== 'win32') {
    const shellInfo = getPosixLoginShellInfo(env);
    shellPaths = shellInfo.shellPaths;
    commandMap = shellInfo.commandMap;
  }

  const extraDirs = getCommonCliBinDirs({ platform, homeDir, env });
  const merged = [];
  const seen = new Set();
  for (const rawDir of [...shellPaths, ...extraDirs, ...currentEntries]) {
    const cleaned = String(rawDir || '').trim();
    if (!cleaned) continue;
    const dedupeKey = platform === 'win32' ? cleaned.toLowerCase() : cleaned;
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    try {
      if (fs.existsSync(cleaned) && fs.statSync(cleaned).isDirectory()) {
        merged.push(cleaned);
      }
    } catch {
      // Ignore unreadable directory.
    }
  }

  env[pathKey] = merged.join(path.delimiter);
  cachedEnvSnapshot = {
    ts: now,
    platform,
    homeDir,
    env,
    pathEntries: merged,
    commandMap,
  };
  return cachedEnvSnapshot;
}

function isFile(filePath) {
  try {
    return Boolean(filePath) && fs.existsSync(filePath) && fs.statSync(filePath).isFile();
  } catch {
    return false;
  }
}

function getCodexExtensionBins(homeDir = os.homedir(), platform = process.platform) {
  const extRoot = path.join(homeDir, '.vscode', 'extensions');
  if (!fs.existsSync(extRoot)) return [];
  const targetName = platform === 'win32' ? 'codex.exe' : 'codex';
  const results = [];
  try {
    const extDirs = fs
      .readdirSync(extRoot)
      .filter((d) => d.startsWith('openai.chatgpt-'))
      .sort()
      .reverse();
    for (const dir of extDirs) {
      const binDir = path.join(extRoot, dir, 'bin');
      if (!fs.existsSync(binDir)) continue;
      const stack = [binDir];
      while (stack.length > 0) {
        const cur = stack.pop();
        for (const item of fs.readdirSync(cur, { withFileTypes: true })) {
          const full = path.join(cur, item.name);
          if (item.isDirectory()) stack.push(full);
          else if (item.isFile() && item.name.toLowerCase() === targetName) results.push(full);
        }
      }
    }
  } catch {
    // Ignore extension scan error.
  }
  return results;
}

function whichInDirs(name, dirs, platform = process.platform) {
  if (!name) return null;
  const hasExt = Boolean(path.extname(name));
  const candidates =
    platform === 'win32' && !hasExt ? [`${name}.exe`, `${name}.cmd`, `${name}.bat`, name] : [name];
  for (const dir of dirs) {
    for (const candidateName of candidates) {
      const full = path.join(dir, candidateName);
      if (isFile(full)) return full;
    }
  }
  return null;
}

function resolveExecutable(adapter, overridePath, envSnapshot, homeDir = os.homedir()) {
  const platform = envSnapshot.platform;
  if (overridePath && String(overridePath).trim()) {
    const expanded = String(overridePath).trim().replace(/^~/, homeDir);
    if (isFile(expanded)) return expanded;
    const fromDirs = whichInDirs(expanded, envSnapshot.pathEntries, platform);
    if (fromDirs) return fromDirs;
  }

  for (const binName of adapter.binaryNames) {
    const bare = binName.replace(/\.(cmd|exe|bat)$/i, '');
    const shellResolved = envSnapshot.commandMap[binName] || envSnapshot.commandMap[bare];
    if (shellResolved) {
      if (!shellResolved.includes('/') || isFile(shellResolved)) {
        return shellResolved;
      }
    }
    const found = whichInDirs(binName, envSnapshot.pathEntries, platform);
    if (found) return found;
  }

  for (const fallback of adapter.getFallbackPaths(homeDir, platform)) {
    if (isFile(fallback)) return fallback;
  }

  if (platform === 'win32') {
    for (const binName of adapter.binaryNames) {
      try {
        const out = execFileSync('where.exe', [binName], {
          env: envSnapshot.env,
          timeout: 2000,
          windowsHide: true,
          encoding: 'utf8',
          stdio: ['ignore', 'pipe', 'ignore'],
        });
        const first = String(out || '')
          .split(/\r?\n/)
          .map((l) => l.trim())
          .find((l) => l && isFile(l));
        if (first) return first;
      } catch {
        // Not found via where.exe.
      }
    }
  }
  return null;
}

function runCliProbe(executable, args, timeoutMs = 15000, envSnapshot = null) {
  const snap = envSnapshot || getEnrichedEnv();
  const isWin = snap.platform === 'win32';
  return new Promise((resolve) => {
    const opts = {
      env: snap.env,
      timeout: timeoutMs,
      windowsHide: true,
      maxBuffer: 4 * 1024 * 1024,
    };

    const onDone = (err, stdout, stderr) => {
      if (!err) {
        resolve({ rc: 0, stdout: String(stdout || ''), stderr: String(stderr || ''), runError: null });
        return;
      }
      if (err.killed && err.signal === 'SIGTERM') {
        resolve({
          rc: 124,
          stdout: String(stdout || ''),
          stderr: String(stderr || ''),
          runError: `Command timed out after ${Math.round(timeoutMs / 1000)}s.`,
        });
        return;
      }
      if (typeof err.code === 'number') {
        resolve({ rc: err.code, stdout: String(stdout || ''), stderr: String(stderr || ''), runError: null });
        return;
      }
      resolve({
        rc: 127,
        stdout: String(stdout || ''),
        stderr: String(stderr || ''),
        runError: err.message || String(err),
      });
    };

    if (isWin && /\.(cmd|bat)$/i.test(executable)) {
      const comspec = process.env.ComSpec || 'cmd.exe';
      execFile(comspec, ['/d', '/c', executable, ...args], opts, onDone);
      return;
    }

    if (!isWin && !executable.includes('/') && !isFile(executable)) {
      const bashBin = fs.existsSync('/bin/bash') ? '/bin/bash' : 'bash';
      execFile(bashBin, ['-lc', '"$@"', '_', executable, ...args], opts, onDone);
      return;
    }

    execFile(executable, args, opts, onDone);
  });
}

function parseAgyModelsOutput(stdout) {
  const models = [];
  const defaultEfforts = ['none', 'low', 'medium', 'high', 'xhigh', 'max'];
  for (const rawLine of String(stdout || '').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.toLowerCase().startsWith('fetching ')) continue;
    let slug = '';
    let label = '';
    if (line.includes('\t')) {
      const idx = line.indexOf('\t');
      slug = line.slice(0, idx).trim();
      label = line.slice(idx + 1).trim() || slug;
    } else {
      const m = /^(\S+)(?:\s+(.*))?$/.exec(line);
      if (m) {
        slug = (m[1] || '').trim();
        label = (m[2] || '').trim() || slug;
      }
    }
    if (!slug || slug.startsWith('-')) continue;
    models.push({
      id: slug,
      label,
      reasoning_efforts: [...defaultEfforts],
      default_effort: '',
    });
  }
  return models;
}

function parseCodexModelsJson(stdout) {
  const raw = String(stdout || '').trim();
  const idx = raw.indexOf('{');
  if (idx === -1) return [];
  const payload = JSON.parse(raw.slice(idx));
  const entries = payload && Array.isArray(payload.models) ? payload.models : null;
  if (!entries) return [];

  const defaultEfforts = ['low', 'medium', 'high', 'xhigh', 'max'];
  const visible = entries.filter((m) => m && typeof m === 'object' && (m.visibility || 'list') !== 'hide');
  const chosen = visible.length > 0 ? visible : entries.filter((m) => m && typeof m === 'object');

  const models = [];
  for (const item of chosen) {
    const slug = String(item.slug || '').trim();
    if (!slug) continue;
    const label = String(item.display_name || slug).trim();
    const levels = Array.isArray(item.supported_reasoning_levels) ? item.supported_reasoning_levels : [];
    const efforts = levels
      .filter((r) => r && typeof r === 'object' && r.effort)
      .map((r) => String(r.effort).trim());
    const defaultEffort = String(item.default_reasoning_level || '').trim();
    models.push({
      id: slug,
      label,
      reasoning_efforts: efforts.length > 0 ? efforts : [...defaultEfforts],
      default_effort: defaultEffort,
    });
  }
  return models;
}

function parseGeminiModelsOutput(stdout) {
  const models = [];
  for (const rawLine of String(stdout || '').split(/\r?\n/)) {
    if (!rawLine || /^\s/.test(rawLine)) continue;
    const line = rawLine.trim();
    if (line.toLowerCase().startsWith('available ')) continue;
    let slug = '';
    let label = '';
    const parenIdx = line.indexOf(' (');
    if (parenIdx !== -1 && line.endsWith(')')) {
      slug = line.slice(0, parenIdx).trim();
      label = line.slice(parenIdx + 2, -1).trim() || slug;
    } else {
      slug = line.split(/\s+/)[0].trim();
      label = slug;
    }
    if (!slug || slug.toLowerCase() === 'auto') continue;
    models.push({
      id: slug,
      label,
      reasoning_efforts: [],
      default_effort: '',
    });
  }
  return models;
}

function parseMiniMaxConfigYamlModels(configText) {
  const defaultEfforts = ['low', 'medium', 'high', 'xhigh', 'max'];
  const models = {};
  const order = [];
  let section = '';
  let currModel = '';
  let inEfforts = false;
  let inOrder = false;

  for (const raw of String(configText || '').split(/\r?\n/)) {
    const stripped = raw.trim();
    if (!stripped || stripped.startsWith('#')) continue;
    const indent = raw.length - raw.replace(/^ +/, '').length;
    if (stripped.endsWith(':')) {
      const key = stripped.slice(0, -1).trim();
      if (indent <= 4) {
        if (key === 'models' || key === 'model_order' || key === 'whitelist') {
          section = key;
          inOrder = key === 'model_order' || key === 'whitelist';
          inEfforts = false;
          currModel = '';
          continue;
        } else if (key !== 'provider' && key !== 'minimax') {
          section = '';
          inOrder = false;
          currModel = '';
        }
      }
      if (section === 'models' && indent === 6 && !key.includes(' ')) {
        currModel = key;
        const fullId = key.includes('/') ? key : `minimax/${key}`;
        if (!models[key]) {
          models[key] = {
            id: fullId,
            label: key,
            reasoning_efforts: [],
            default_effort: '',
          };
        }
        inEfforts = false;
        continue;
      }
    }
    if ((section === 'model_order' || section === 'whitelist') && inOrder && stripped.startsWith('- ')) {
      const item = stripped.slice(2).trim().replace(/^["']|["']$/g, '');
      if (item) order.push(item);
      continue;
    }
    if (section === 'models' && currModel) {
      if (stripped.startsWith('name:')) {
        const lbl = stripped.split(':', 2)[1].trim().replace(/^["']|["']$/g, '');
        if (lbl) models[currModel].label = lbl;
      } else if (stripped === 'effortOptions:') {
        inEfforts = true;
      } else if (inEfforts && stripped.startsWith('- ')) {
        const eff = stripped.slice(2).trim().replace(/^["']|["']$/g, '');
        if (eff && eff !== 'default' && !models[currModel].reasoning_efforts.includes(eff)) {
          models[currModel].reasoning_efforts.push(eff);
        }
      } else if (!stripped.startsWith('- ') && indent <= 8) {
        inEfforts = false;
      }
      if (stripped.startsWith('defaultEffort:')) {
        const de = stripped.split(':', 2)[1].trim().replace(/^["']|["']$/g, '');
        if (de && de !== 'default') models[currModel].default_effort = de;
      }
    }
  }

  const ordered = [];
  const seen = new Set();
  for (const key of [...order, ...Object.keys(models)]) {
    if (models[key] && !seen.has(key)) {
      seen.add(key);
      const entry = { ...models[key], reasoning_efforts: [...models[key].reasoning_efforts] };
      if (entry.reasoning_efforts.length === 0) entry.reasoning_efforts = [...defaultEfforts];
      ordered.push(entry);
    }
  }
  return ordered;
}

function parseKiloModelsOutput(stdout) {
  const models = [];
  const seen = new Set();
  for (const rawLine of String(stdout || '').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || !line.includes('/') || /^(INFO|WARN|ERROR|█|▀|▄|~)/.test(line)) continue;
    const slug = line.split(/\s+/)[0].trim();
    if (!slug || seen.has(slug)) continue;
    seen.add(slug);
    models.push({
      id: slug,
      label: slug,
      reasoning_efforts: [],
      default_effort: '',
    });
  }
  return models;
}

function parseClaudeAuthStatusSummary(out, err) {
  const raw = String(out || err || '').trim();
  if (raw.startsWith('{')) {
    try {
      const data = JSON.parse(raw);
      if (data && typeof data === 'object') {
        if (data.loggedIn === false) {
          return [false, "Not logged in (run 'claude auth login')."];
        }
        const sub = String(data.subscriptionType || data.billing || data.authMethod || '').trim();
        const email = String(data.email || '').trim();
        const parts = [sub, email].filter(Boolean);
        return [true, parts.length > 0 ? `Authenticated (${parts.join(', ')})` : 'Authenticated'];
      }
    } catch {
      // Fall back to line text.
    }
  }
  const firstLine = raw ? raw.split(/\r?\n/)[0] : 'Authenticated';
  return [true, firstLine];
}

function getClaudeAvailableModels(homeDir = os.homedir()) {
  const efforts = ['low', 'medium', 'high', 'max'];
  const presets = [
    ['best', 'Best (Account highest tier)'],
    ['opus', 'Claude Opus (Latest)'],
    ['sonnet', 'Claude Sonnet (Latest)'],
    ['haiku', 'Claude Haiku (Fast)'],
    ['opusplan', 'Opus Plan (Opus plan + Sonnet exec)'],
    ['sonnet[1m]', 'Claude Sonnet [1M context]'],
  ];
  const presetIds = new Set(presets.map(([id]) => id));
  const seen = new Set();
  const models = [];
  const settingsPath = path.join(homeDir, '.claude', 'settings.json');
  const cfg = readJsonSafe(settingsPath);
  if (cfg && typeof cfg === 'object') {
    const curModel = String(cfg.model || '').trim();
    if (curModel && !presetIds.has(curModel.toLowerCase())) {
      seen.add(curModel.toLowerCase());
      models.push({
        id: curModel,
        label: `${curModel} (Configured)`,
        reasoning_efforts: [...efforts],
        default_effort: '',
      });
    }
  }
  for (const [slug, label] of presets) {
    if (seen.has(slug.toLowerCase())) continue;
    seen.add(slug.toLowerCase());
    models.push({
      id: slug,
      label,
      reasoning_efforts: [...efforts],
      default_effort: '',
    });
  }
  return models;
}

function parseCopilotHelpModels(stdout, homeDir = os.homedir()) {
  const efforts = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
  const seen = new Set();
  const models = [];
  const cfg = readJsonSafe(path.join(homeDir, '.copilot', 'config.json'));
  if (cfg && typeof cfg === 'object') {
    const curModel = String(cfg.model || '').trim();
    if (curModel) {
      seen.add(curModel.toLowerCase());
      models.push({
        id: curModel,
        label: `${curModel} (Configured)`,
        reasoning_efforts: [...efforts],
        default_effort: '',
      });
    }
  }
  const m = /--model\b[\s\S]*?\(choices:\s*([^)]+)\)/i.exec(String(stdout || ''));
  if (m && m[1]) {
    const matches = m[1].match(/"([^"]+)"/g) || [];
    for (const raw of matches) {
      const slug = raw.slice(1, -1).trim();
      if (slug && !seen.has(slug.toLowerCase())) {
        seen.add(slug.toLowerCase());
        models.push({
          id: slug,
          label: slug,
          reasoning_efforts: [...efforts],
          default_effort: '',
        });
      }
    }
  }
  return models;
}

const ADAPTERS = [
  {
    id: 'agy',
    displayName: 'Agy',
    binaryNames: ['agy'],
    discoverySupported: true,
    supportsReasoningEffort: true,
    defaultEfforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
    hookProtocol: 'agy',
    hookTimeoutLimitSec: 900,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [path.join(home, 'AppData', 'Local', 'agy', 'bin', 'agy.exe')]
        : ['/Applications/Antigravity.app/Contents/Resources/app/bin/agy', path.join(home, '.local', 'bin', 'agy')],
    async checkAuthAndModels(exe, envSnap) {
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['models'], 15000, envSnap);
      if (runError) return [null, `Model probe failed: ${runError}`, [], runError];
      const combined = `${stdout}\n${stderr}`.trim();
      if (rc !== 0) {
        if (looksLikeAuthError(combined)) {
          return [false, "Authentication missing or expired (run 'agy' to sign in).", [], combined.slice(-300)];
        }
        return [null, `agy models exited with code ${rc}.`, [], (stderr || stdout).trim().slice(-300) || `Exit code ${rc}`];
      }
      const models = parseAgyModelsOutput(stdout);
      if (models.length === 0) {
        if (looksLikeAuthError(combined)) return [false, 'Authentication missing or expired.', [], combined.slice(-300)];
        return [null, "No models returned by 'agy models'.", [], 'Empty model catalog returned.'];
      }
      return [true, `Authenticated (${models.length} accessible model(s))`, models, null];
    },
  },
  {
    id: 'codex',
    displayName: 'Codex',
    binaryNames: ['codex'],
    discoverySupported: true,
    supportsReasoningEffort: true,
    defaultEfforts: ['low', 'medium', 'high', 'xhigh', 'max'],
    hookProtocol: 'codex',
    hookTimeoutLimitSec: 900,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [
            path.join(home, 'AppData', 'Local', 'Programs', 'OpenAI', 'Codex', 'bin', 'codex.exe'),
            path.join(home, 'AppData', 'Roaming', 'npm', 'codex.cmd'),
            ...getCodexExtensionBins(home, platform),
          ]
        : [path.join(home, '.local', 'bin', 'codex'), ...getCodexExtensionBins(home, platform)],
    async checkAuthAndModels(exe, envSnap) {
      const auth = await runCliProbe(exe, ['login', 'status'], 10000, envSnap);
      if (auth.runError) return [null, `Auth check failed: ${auth.runError}`, [], auth.runError];
      const authCombined = (auth.stdout || auth.stderr).trim();
      const authMsg = authCombined ? authCombined.split(/\r?\n/)[0] : '';
      if (auth.rc !== 0) {
        return [false, authMsg || "Not logged in (run 'codex login').", [], 'Authentication required before listing accessible models.'];
      }
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['debug', 'models'], 15000, envSnap);
      if (runError) return [true, authMsg || 'Authenticated', [], runError];
      if (rc !== 0) {
        const errMsg = (stderr || stdout).trim().slice(-300) || `codex debug models exited with code ${rc}`;
        if (looksLikeAuthError(errMsg)) return [false, errMsg, [], errMsg];
        return [true, authMsg || 'Authenticated', [], errMsg];
      }
      try {
        const models = parseCodexModelsJson(stdout);
        if (models.length === 0) {
          return [true, authMsg || 'Authenticated', [], "No accessible models found in 'codex debug models'."];
        }
        return [true, authMsg || `Authenticated (${models.length} model(s))`, models, null];
      } catch (exc) {
        return [true, authMsg || 'Authenticated', [], `Invalid JSON from 'codex debug models': ${exc.message || exc}`];
      }
    },
  },
  {
    id: 'gemini',
    displayName: 'Gemini CLI',
    binaryNames: ['gemini.cmd', 'gemini'],
    discoverySupported: true,
    supportsReasoningEffort: false,
    defaultEfforts: [],
    hookProtocol: 'gemini',
    hookTimeoutLimitSec: 900,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [path.join(home, 'AppData', 'Roaming', 'npm', 'gemini.cmd')]
        : [path.join(home, '.local', 'bin', 'gemini')],
    async checkAuthAndModels(exe, envSnap, homeDir) {
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['--list-models'], 15000, envSnap);
      if (!runError && rc === 0) {
        const models = parseGeminiModelsOutput(stdout);
        if (models.length > 0) {
          return [true, `Authenticated (${models.length} accessible model(s))`, models, null];
        }
      }
      const combined = `${stdout}\n${stderr}`.trim();
      if (!runError && rc !== 0 && looksLikeAuthError(combined)) {
        return [false, "Authentication missing or expired (run 'gemini' to sign in).", [], combined.slice(-300)];
      }
      const hasEnv = Boolean(envSnap.env.GEMINI_API_KEY || envSnap.env.GOOGLE_API_KEY);
      const credsFile = path.join(homeDir, '.gemini', 'oauth_creds.json');
      if (hasEnv || fs.existsSync(credsFile)) {
        return [true, 'Credentials detected (env or ~/.gemini/oauth_creds.json)', [], 'Use Default/Auto or manual model entry.'];
      }
      return [null, 'Installed (auth status unverified)', [], runError || 'Use Default/Auto or manual model entry.'];
    },
  },
  {
    id: 'claude',
    displayName: 'Claude Code',
    binaryNames: ['claude'],
    discoverySupported: true,
    supportsReasoningEffort: true,
    defaultEfforts: ['low', 'medium', 'high', 'max'],
    hookProtocol: 'claude',
    hookTimeoutLimitSec: 900,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [
            path.join(home, '.local', 'bin', 'claude.exe'),
            path.join(home, 'AppData', 'Roaming', 'npm', 'claude.cmd'),
          ]
        : [path.join(home, '.local', 'bin', 'claude'), path.join(home, '.claude', 'local', 'claude')],
    async checkAuthAndModels(exe, envSnap, homeDir) {
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['auth', 'status'], 10000, envSnap);
      const models = getClaudeAvailableModels(homeDir);
      if (!runError && rc === 0) {
        const [authed, msg] = parseClaudeAuthStatusSummary(stdout, stderr);
        if (authed === false) {
          return [false, msg, [], 'Authentication required.'];
        }
        return [true, msg, models, null];
      }
      const combined = (stdout || stderr).trim();
      if (!runError && rc !== 0 && looksLikeAuthError(`${stdout}\n${stderr}`)) {
        const msg = combined ? combined.split(/\r?\n/)[0] : 'Authentication required.';
        return [false, msg, [], 'Authentication required.'];
      }
      const hasEnv = Boolean(envSnap.env.ANTHROPIC_API_KEY);
      const credsFile = path.join(homeDir, '.claude', '.credentials.json');
      if (hasEnv || fs.existsSync(credsFile)) {
        return [
          true,
          'Credentials detected (env or ~/.claude/.credentials.json)',
          models,
          null,
        ];
      }
      return [
        null,
        'Installed (auth status unverified)',
        models,
        null,
      ];
    },
  },
  {
    id: 'copilot',
    displayName: 'Copilot CLI',
    binaryNames: ['copilot'],
    discoverySupported: false,
    supportsReasoningEffort: true,
    defaultEfforts: ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
    hookProtocol: 'copilot',
    hookTimeoutLimitSec: 900,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [
            path.join(home, 'AppData', 'Local', 'Programs', 'Microsoft VS Code', 'bin', 'copilot-shim', 'copilot.exe'),
            path.join(home, 'AppData', 'Roaming', 'npm', 'copilot.cmd'),
          ]
        : [path.join(home, '.local', 'bin', 'copilot'), path.join(home, '.copilot', 'bin', 'copilot')],
    async checkAuthAndModels(exe, envSnap, homeDir) {
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['version'], 10000, envSnap);
      if (runError || rc !== 0) {
        return [null, `CLI check failed: ${runError || stderr.trim()}`, [], 'Model discovery unsupported.'];
      }
      const hasEnv = Boolean(envSnap.env.COPILOT_GITHUB_TOKEN || envSnap.env.GH_TOKEN || envSnap.env.GITHUB_TOKEN);
      const copilotDir = path.join(homeDir, '.copilot');
      const verLine = stdout.trim() ? stdout.trim().split(/\r?\n/)[0] : 'Installed';
      const helpRes = await runCliProbe(exe, ['--help'], 10000, envSnap);
      const models = parseCopilotHelpModels(!helpRes.runError && helpRes.rc === 0 ? helpRes.stdout : '', homeDir);
      const note = models.length > 0 ? null : 'Copilot CLI does not expose a local model list command; use Default/Auto or manual entry.';
      if (hasEnv || fs.existsSync(path.join(copilotDir, 'config.json')) || fs.existsSync(copilotDir)) {
        return [true, `${verLine} (authenticated/configured)`, models, note];
      }
      return [null, `${verLine} (auth unverified; run 'copilot login' if needed)`, models, note];
    },
  },
  {
    id: 'minimax',
    displayName: 'MiniMax',
    binaryNames: ['mcode.cmd', 'mcode', 'minimax', 'minimax-cli', 'mm'],
    discoverySupported: true,
    supportsReasoningEffort: true,
    defaultEfforts: ['low', 'medium', 'high', 'xhigh', 'max'],
    hookProtocol: 'minimax',
    hookTimeoutLimitSec: 10,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [path.join(home, '.minimax-code', 'mcode.cmd')]
        : [path.join(home, '.local', 'bin', 'mcode'), path.join(home, '.minimax-code', 'mcode')],
    async checkAuthAndModels(exe, envSnap, homeDir) {
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['--version'], 10000, envSnap);
      if (runError || rc !== 0) {
        return [null, `CLI check failed: ${runError || stderr.trim()}`, [], 'Model discovery unsupported.'];
      }
      const hasEnv = Boolean(envSnap.env.MINIMAX_API_KEY || envSnap.env.MINIMAX_GROUP_ID);
      const mmDir = path.join(homeDir, '.minimax');
      const cfgYaml = path.join(mmDir, 'config.yaml');
      let models = [];
      if (fs.existsSync(cfgYaml)) {
        try {
          models = parseMiniMaxConfigYamlModels(fs.readFileSync(cfgYaml, 'utf8').replace(/^\uFEFF/, ''));
        } catch {
          models = [];
        }
      }
      const verLine = stdout.trim() ? stdout.trim().split(/\r?\n/)[0] : 'Installed';
      const note = models.length > 0 ? null : 'Use Default/Auto or manual model entry.';
      if (hasEnv || fs.existsSync(mmDir)) {
        return [true, `mcode ${verLine} (authenticated/configured)`, models, note];
      }
      return [null, `mcode ${verLine} (auth unverified; run 'mcode login' if needed)`, models, note];
    },
  },
  {
    id: 'kilocode',
    displayName: 'Kilo Code',
    binaryNames: ['kilocode.cmd', 'kilo.cmd', 'kilocode', 'kilo'],
    discoverySupported: true,
    supportsReasoningEffort: false,
    defaultEfforts: [],
    hookProtocol: 'kilocode',
    hookTimeoutLimitSec: 900,
    getFallbackPaths: (home, platform) =>
      platform === 'win32'
        ? [
            path.join(home, 'AppData', 'Roaming', 'npm', 'kilocode.cmd'),
            path.join(home, 'AppData', 'Roaming', 'npm', 'kilo.cmd'),
          ]
        : [path.join(home, '.local', 'bin', 'kilocode'), path.join(home, '.local', 'bin', 'kilo')],
    async checkAuthAndModels(exe, envSnap) {
      const { rc, stdout, stderr, runError } = await runCliProbe(exe, ['models'], 15000, envSnap);
      if (runError) return [null, `Model probe failed: ${runError}`, [], runError];
      const combined = `${stdout}\n${stderr}`.trim();
      if (rc !== 0) {
        if (looksLikeAuthError(combined)) {
          return [false, "Authentication missing or expired (run 'kilo auth').", [], combined.slice(-300)];
        }
        return [null, `kilo models exited with code ${rc}.`, [], (stderr || stdout).trim().slice(-300) || `Exit code ${rc}`];
      }
      const models = parseKiloModelsOutput(stdout);
      if (models.length === 0) {
        return [null, "No models returned by 'kilo models'.", [], 'Empty model catalog returned.'];
      }
      return [true, `Authenticated (${models.length} accessible model(s))`, models, null];
    },
  },
];

function buildNotInstalledStatus(adapter, errorDetail = 'CLI not installed.') {
  return {
    id: adapter.id,
    display_name: adapter.displayName,
    installed: false,
    executable: null,
    authenticated: false,
    auth_detail: `'${adapter.binaryNames[0]}' executable not found on PATH.`,
    discovery_supported: adapter.discoverySupported,
    discovery_error: errorDetail,
    models: [],
    supports_manual_model: true,
    supports_reasoning_effort: adapter.supportsReasoningEffort,
    supported_efforts: [...adapter.defaultEfforts],
    supports_native_stop_hook: true,
    hook_protocol: adapter.hookProtocol,
    hook_timeout_limit_sec: adapter.hookTimeoutLimitSec,
    supports_session_resume: true,
    supports_interactive_prompt: true,
  };
}

async function probeAdapter(adapter, overridePath, envSnap, homeDir) {
  const exe = resolveExecutable(adapter, overridePath, envSnap, homeDir);
  if (!exe) {
    return buildNotInstalledStatus(adapter);
  }
  const [authed, authDetail, models, discErr] = await adapter.checkAuthAndModels(exe, envSnap, homeDir);
  return {
    id: adapter.id,
    display_name: adapter.displayName,
    installed: true,
    executable: exe,
    authenticated: authed,
    auth_detail: authDetail,
    discovery_supported: adapter.discoverySupported,
    discovery_error: discErr,
    models,
    supports_manual_model: true,
    supports_reasoning_effort: adapter.supportsReasoningEffort,
    supported_efforts: [...adapter.defaultEfforts],
    supports_native_stop_hook: true,
    hook_protocol: adapter.hookProtocol,
    hook_timeout_limit_sec: adapter.hookTimeoutLimitSec,
    supports_session_resume: true,
    supports_interactive_prompt: true,
  };
}

function defaultSettingsObject() {
  return {
    version: 2,
    developer: { cli: 'agy', executable: '', model: '', reasoning_effort: '' },
    reviewer: { cli: 'codex', executable: '', model: '', reasoning_effort: '' },
  };
}

function loadSettingsSafe(configDir = defaultConfigDir()) {
  const settingsPath = path.join(configDir, 'a2a_config.json');
  const fb = defaultSettingsObject();
  const parsed = readJsonSafe(settingsPath);
  if (!parsed || typeof parsed !== 'object') return fb;
  return {
    version: 2,
    developer: { ...fb.developer, ...(parsed.developer || {}) },
    reviewer: { ...fb.reviewer, ...(parsed.reviewer || {}) },
  };
}

function reconcileSettingsFromProviders(results, { configDir = defaultConfigDir(), forceInit = false } = {}) {
  const settingsPath = path.join(configDir, 'a2a_config.json');
  const exists = fs.existsSync(settingsPath);
  if (!exists && !forceInit) {
    return loadSettingsSafe(configDir);
  }

  const installedMap = {};
  for (const item of results || []) {
    if (item && item.installed && item.id) {
      installedMap[String(item.id).toLowerCase()] = String(item.executable || '').trim();
    }
  }

  const current = loadSettingsSafe(configDir);
  const installedIds = Object.keys(installedMap);
  if (installedIds.length === 0) {
    if (exists) return current;
    atomicWriteFileSync(settingsPath, `${JSON.stringify(current, null, 2)}\n`);
    return current;
  }

  const devCur = { ...current.developer };
  const revCur = { ...current.reviewer };
  const origDevCli = String(devCur.cli || '').trim().toLowerCase();
  const origRevCli = String(revCur.cli || '').trim().toLowerCase();

  let newDevCli = installedMap[origDevCli] !== undefined ? origDevCli : '';
  if (!newDevCli) {
    newDevCli = DEV_PRIORITY.find((p) => installedMap[p] !== undefined) || installedIds[0];
  }

  let newRevCli = installedMap[origRevCli] !== undefined ? origRevCli : '';
  if (!newRevCli) {
    newRevCli =
      REV_PRIORITY.find((p) => installedMap[p] !== undefined && p !== newDevCli) ||
      installedIds.find((p) => p !== newDevCli) ||
      newDevCli;
  }

  let changed = !exists;
  for (const [roleCfg, origCli, targetCli] of [
    [devCur, origDevCli, newDevCli],
    [revCur, origRevCli, newRevCli],
  ]) {
    const detectedExe = installedMap[targetCli] || '';
    const curExe = String(roleCfg.executable || '').trim();
    const curExeOk = Boolean(curExe && fs.existsSync(curExe));
    if (targetCli !== origCli) {
      roleCfg.cli = targetCli;
      roleCfg.executable = detectedExe;
      roleCfg.model = '';
      roleCfg.reasoning_effort = '';
      changed = true;
    } else if (detectedExe && (!curExe || !curExeOk)) {
      roleCfg.executable = detectedExe;
      changed = true;
    }
  }

  if (!changed) return current;
  const updated = {
    version: 2,
    developer: devCur,
    reviewer: revCur,
  };
  atomicWriteFileSync(settingsPath, `${JSON.stringify(updated, null, 2)}\n`);
  return updated;
}

async function discoverProviders({
  configDir = null,
  homeDir = os.homedir(),
  platform = process.platform,
  forceRefresh = false,
  overrides = null,
} = {}) {
  const effectiveConfigDir = configDir || defaultConfigDir(homeDir);
  const cachePath = path.join(effectiveConfigDir, 'providers_cache.json');
  const currentSettings = loadSettingsSafe(effectiveConfigDir);
  const effectiveOverrides = overrides || {
    [currentSettings.developer.cli]: currentSettings.developer.executable || '',
    [currentSettings.reviewer.cli]: currentSettings.reviewer.executable || '',
  };

  let cache = {};
  if (!forceRefresh) {
    const loaded = readJsonSafe(cachePath);
    if (loaded && typeof loaded === 'object') {
      cache = loaded.providers && typeof loaded.providers === 'object' ? loaded.providers : loaded;
    }
  }

  const nowSec = Math.floor(Date.now() / 1000);
  const cachedResults = {};
  const toProbe = [];

  for (const adapter of ADAPTERS) {
    const overrideExe = String(effectiveOverrides[adapter.id] || '').trim();
    const entry = cache[adapter.id];
    const st = entry && typeof entry === 'object' ? entry.status : null;
    const overrideMatches =
      !overrideExe ||
      (st && String(st.executable || '').trim().toLowerCase() === overrideExe.toLowerCase());
    if (!forceRefresh && overrideMatches && entry && typeof entry === 'object' && st && typeof st === 'object') {
      const ts = Number(entry.ts || 0);
      const age = nowSec - ts;
      const healthy = st.installed === true && st.authenticated !== false;
      const ttl = healthy ? PROVIDER_CACHE_TTL_SEC : PROVIDER_NEGATIVE_CACHE_TTL_SEC;
      const exeOk = !st.installed || Boolean(st.executable && (!st.executable.includes(path.sep) || isFile(st.executable)));
      if (age >= 0 && age <= ttl && exeOk) {
        cachedResults[adapter.id] = st;
        continue;
      }
    }
    toProbe.push(adapter);
  }

  const probedResults = {};
  if (toProbe.length > 0) {
    const envSnap = getEnrichedEnv({ platform, homeDir, forceRefresh });
    await Promise.all(
      toProbe.map(async (adapter) => {
        try {
          const status = await probeAdapter(adapter, effectiveOverrides[adapter.id] || '', envSnap, homeDir);
          probedResults[adapter.id] = status;
          cache[adapter.id] = { ts: Math.floor(Date.now() / 1000), status };
        } catch (exc) {
          const status = buildNotInstalledStatus(adapter, `Probe failed: ${exc.message || exc}`);
          probedResults[adapter.id] = status;
          cache[adapter.id] = { ts: Math.floor(Date.now() / 1000), status };
        }
      })
    );
    try {
      atomicWriteFileSync(cachePath, `${JSON.stringify(cache)}\n`);
    } catch {
      // Non-fatal cache write error.
    }
  }

  const ordered = ADAPTERS.map((a) => cachedResults[a.id] || probedResults[a.id]);
  if (forceRefresh || !fs.existsSync(path.join(effectiveConfigDir, 'a2a_config.json'))) {
    try {
      reconcileSettingsFromProviders(ordered, { configDir: effectiveConfigDir, forceInit: true });
    } catch {
      // Non-fatal config reconciliation error.
    }
  }
  return ordered;
}

async function saveRoleConfig({
  role,
  cli,
  model = '',
  effort = '',
  manual = false,
  configDir = null,
  homeDir = os.homedir(),
  platform = process.platform,
} = {}) {
  const effectiveConfigDir = configDir || defaultConfigDir(homeDir);
  const normRole = String(role || '').trim().toLowerCase();
  const normCli = String(cli || '').trim().toLowerCase();
  if (normRole !== 'developer' && normRole !== 'reviewer') {
    return { ok: false, error: `Invalid role '${role}'. Expected 'developer' or 'reviewer'.` };
  }
  const adapter = ADAPTERS.find((a) => a.id === normCli);
  if (!adapter) {
    return { ok: false, error: `Unsupported CLI '${cli}'.` };
  }

  const current = loadSettingsSafe(effectiveConfigDir);
  const providers = await discoverProviders({ configDir: effectiveConfigDir, homeDir, platform, forceRefresh: false });
  let status = providers.find((p) => p.id === normCli);
  if (!status || !status.installed) {
    const fresh = await discoverProviders({ configDir: effectiveConfigDir, homeDir, platform, forceRefresh: true });
    status = fresh.find((p) => p.id === normCli);
  }
  if (!status || !status.installed) {
    return { ok: false, error: `${adapter.displayName} is not installed or not found on PATH.` };
  }
  if (status.authenticated === false) {
    return { ok: false, error: status.auth_detail || `${adapter.displayName} authentication required.` };
  }

  const rawModel = String(model || '').trim();
  const cleanModel = rawModel.toLowerCase() === 'auto' || rawModel.toLowerCase() === 'default' ? '' : rawModel;
  const rawEffort = String(effort || '').trim();
  const cleanEffort = rawEffort.toLowerCase() === 'default' ? '' : rawEffort;

  if (cleanModel && !manual && Array.isArray(status.models) && status.models.length > 0) {
    const matched = status.models.find(
      (m) => String(m.id || '').toLowerCase() === cleanModel.toLowerCase() || String(m.label || '').toLowerCase() === cleanModel.toLowerCase()
    );
    if (!matched) {
      return {
        ok: false,
        error: `Model '${cleanModel}' is not in ${adapter.displayName}'s accessible catalog (enable manual entry to force).`,
      };
    }
  }

  current[normRole] = {
    cli: normCli,
    executable: status.executable || current[normRole].executable || '',
    model: cleanModel,
    reasoning_effort: adapter.supportsReasoningEffort ? cleanEffort : '',
  };
  atomicWriteFileSync(path.join(effectiveConfigDir, 'a2a_config.json'), `${JSON.stringify(current, null, 2)}\n`);
  return { ok: true, settings: current };
}

module.exports = {
  ADAPTERS,
  discoverProviders,
  getClaudeAvailableModels,
  getCommonCliBinDirs,
  getEnrichedEnv,
  parseAgyModelsOutput,
  parseClaudeAuthStatusSummary,
  parseCodexModelsJson,
  parseCopilotHelpModels,
  parseGeminiModelsOutput,
  parseKiloModelsOutput,
  parseMiniMaxConfigYamlModels,
  reconcileSettingsFromProviders,
  resolveExecutable,
  saveRoleConfig,
};
