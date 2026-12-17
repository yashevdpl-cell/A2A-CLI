const fs = require('fs');
const path = require('path');

const extDir = path.resolve(__dirname, '..');
const repoCliDir = path.resolve(extDir, '..', 'cli');
const outDir = path.join(extDir, 'bundled_cli');

const topFiles = [
  'a2a_toggle.py',
  'codex_stop_review.py',
  'codex_turn_done.py',
  'codex_watcher.py',
  'coordinator.py',
  'providers.py',
];

const tuiFiles = [
  '__init__.py',
  'app.py',
  'backend.py',
  'cli_ui.py',
  'screens.py',
  'themes.py',
  'tui.tcss',
  'widgets.py',
];

fs.rmSync(outDir, { recursive: true, force: true });
fs.mkdirSync(path.join(outDir, 'a2a_tui'), { recursive: true });

for (const name of topFiles) {
  fs.copyFileSync(path.join(repoCliDir, name), path.join(outDir, name));
}
for (const name of tuiFiles) {
  fs.copyFileSync(path.join(repoCliDir, 'a2a_tui', name), path.join(outDir, 'a2a_tui', name));
}

console.log(`Bundled ${topFiles.length + tuiFiles.length} CLI files into ${outDir}`);
