# A2A Command Center Frontend (React + TypeScript + Vite)

## Build & Verify
```bash
cd vscode_extension/dashboard
npm install
npm run build   # typechecks via tsc --noEmit and bundles to ../media/dashboard.js & dashboard.css
npm test        # runs Vitest unit & interaction suite
```

## Deploy to VS Code
From the repository root:
```bash
python -B a2a_toggle.py sync
```
Then run `Developer: Reload Window` inside VS Code.

> Note: `package.json` pins `@rollup/wasm-node` and `esbuild-wasm` so `vite build` and `vitest` run cleanly on Windows environments with strict native binary / Application Control policies.
