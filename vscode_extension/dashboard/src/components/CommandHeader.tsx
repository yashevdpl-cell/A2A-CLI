import React, { useEffect, useRef, useState } from 'react';
import { Power, RefreshCw, Trash2 } from 'lucide-react';
import type { DashboardStatus, ThemeId } from '../types';
import { ThemePicker } from './ThemePicker';

interface CommandHeaderProps {
  status: DashboardStatus | null;
  activeThemeId: ThemeId;
  busyGlobal: boolean;
  busyRefresh: boolean;
  busyReset: boolean;
  busyStart: boolean;
  onSelectTheme: (id: ThemeId) => void;
  onToggleGlobal: () => void;
  onToggleProject: () => void;
  onRefreshModels: () => void;
  onResetWorkflow: () => void;
  onStartSession: () => void;
}

export const CommandHeader: React.FC<CommandHeaderProps> = ({
  status,
  activeThemeId,
  busyGlobal,
  busyRefresh,
  busyReset,
  busyStart,
  onSelectTheme,
  onToggleGlobal,
  onToggleProject,
  onRefreshModels,
  onResetWorkflow,
  onStartSession,
}) => {
  const [igniting, setIgniting] = useState(false);
  const igniteTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (igniteTimerRef.current !== null) {
        window.clearTimeout(igniteTimerRef.current);
      }
    };
  }, []);

  const rawState = status?.session_state?.state || (status?.review_in_progress ? 'REVIEWER_ACTIVE' : 'IDLE');
  const isRunning =
    rawState === 'DEVELOPER_ACTIVE' ||
    rawState === 'REVIEW_PENDING' ||
    rawState === 'REVIEWER_ACTIVE' ||
    Boolean(status?.review_in_progress);

  const handleMagneticMove = (e: React.MouseEvent<HTMLButtonElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const dx = ((e.clientX - rect.left) / Math.max(rect.width, 1) - 0.5) * 4;
    const dy = ((e.clientY - rect.top) / Math.max(rect.height, 1) - 0.5) * 3;
    e.currentTarget.style.setProperty('--mag-x', `${dx.toFixed(2)}px`);
    e.currentTarget.style.setProperty('--mag-y', `${dy.toFixed(2)}px`);
  };

  const handleMagneticLeave = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.currentTarget.style.setProperty('--mag-x', '0px');
    e.currentTarget.style.setProperty('--mag-y', '0px');
  };

  const handleStartClick = () => {
    setIgniting(true);
    if (igniteTimerRef.current !== null) window.clearTimeout(igniteTimerRef.current);
    igniteTimerRef.current = window.setTimeout(() => setIgniting(false), 560);
    onStartSession();
  };
  const isOn = status ? status.global_mode === 'on' : false;
  const projOn = status ? status.project_enabled : true;
  const bridgeAlive = status ? status.vscode_bridge === 'alive' : false;
  const watcherAlive = status ? status.codex_watcher === 'alive' : false;

  return (
    <header className="cmd-header glass-surface">
      <div className="cmd-brand">
        <div className={`cmd-logo ${isOn && projOn ? 'is-live' : 'is-paused'}`} aria-hidden="true">
          <svg className="cmd-logo-svg" width="24" height="24" viewBox="0 0 24 24" fill="none">
            <circle
              className="cmd-logo-orbit"
              cx="12"
              cy="12"
              r="10.6"
              stroke="var(--a2a-primary)"
              strokeOpacity="0.28"
              strokeWidth="0.9"
              strokeDasharray="3 3"
            />
            <rect
              className="cmd-logo-pane cmd-logo-pane-left"
              x="3.2"
              y="5"
              width="7.2"
              height="14"
              rx="2.1"
              stroke="var(--a2a-primary)"
              strokeWidth="1.75"
            />
            <rect
              className="cmd-logo-pane cmd-logo-pane-right"
              x="13.6"
              y="5"
              width="7.2"
              height="14"
              rx="2.1"
              stroke="var(--a2a-secondary)"
              strokeWidth="1.75"
            />
            <path
              d="M10.4 10.6H13.6M10.4 13.4H13.6"
              stroke="var(--a2a-success)"
              strokeWidth="1.35"
              strokeLinecap="round"
              strokeOpacity="0.65"
            />
            <circle className="cmd-logo-packet-top" cx="10.2" cy="10.6" r="1.15" fill="var(--a2a-success)" />
            <circle className="cmd-logo-packet-bot" cx="13.8" cy="13.4" r="1.15" fill="var(--a2a-primary)" />
          </svg>
        </div>

        <div className="cmd-title-group">
          <div className="cmd-title-line">
            <h1 className="cmd-title">A2A Command Center</h1>

            <button
              type="button"
              id="btnToggleGlobal"
              className={`pill pill-btn pill-switch ${status ? (isOn ? 'pill-ok' : 'pill-warn') : 'pill-neutral'}`}
              title={isOn ? 'Click to turn global A2A OFF' : 'Click to turn global A2A ON'}
              onClick={onToggleGlobal}
              disabled={!status || busyGlobal}
            >
              <Power size={11} aria-hidden="true" />
              <span>{busyGlobal ? 'Updating...' : status ? (isOn ? 'A2A ON' : 'A2A OFF') : 'Loading...'}</span>
            </button>

            <button
              type="button"
              id="projectPill"
              className={`pill pill-btn ${status ? (projOn ? 'pill-ok' : 'pill-neutral') : 'pill-neutral'}`}
              title="Toggle per-project A2A mode"
              onClick={onToggleProject}
              disabled={!status}
            >
              {status ? (projOn ? 'Project ON' : 'Project OFF') : 'Project'}
            </button>
          </div>

          <div className="cmd-workspace-line">
            <span className="mono">{status?.project || 'workspace'}</span>
            {status?.project_path && (
              <span className="mono cmd-workspace-path" title={status.project_path}>
                {status.project_path}
              </span>
            )}
            <span>
              <span className={`status-dot ${bridgeAlive ? 'alive' : 'idle'}`} /> Bridge{' '}
              {status?.vscode_bridge || 'connecting'}
            </span>
            {watcherAlive && (
              <span>
                <span className="status-dot active" /> Watcher live
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="cmd-controls">
        <button
          type="button"
          id="btnRefreshModels"
          className="btn btn-secondary btn-sm"
          title="Probe installed CLIs & refresh accessible models"
          onClick={onRefreshModels}
          disabled={busyRefresh}
        >
          <RefreshCw size={13} className={busyRefresh ? 'spin' : ''} aria-hidden="true" />
          <span>{busyRefresh ? 'Refreshing...' : 'Refresh Models'}</span>
        </button>

        <button
          type="button"
          id="btnResetWorkflow"
          className="btn btn-sm btn-secondary"
          title="Stop active runs and clear .workflow/ state, audits & tests to start fresh (keeps config.json)"
          onClick={onResetWorkflow}
          disabled={busyReset}
        >
          <Trash2 size={13} aria-hidden="true" />
          <span>{busyReset ? 'Clearing...' : 'Clear'}</span>
        </button>

        <button
          type="button"
          id="btnStartSession"
          className={`btn btn-primary btn-sm btn-stellar-ignition${busyStart ? ' is-starting' : ''}${isRunning && !busyStart ? ' is-running' : ''}${igniting ? ' is-igniting' : ''}`}
          title={
            busyStart
              ? 'Launching Developer CLI...'
              : isRunning
                ? 'Developer/Reviewer session is active'
                : 'Start interactive Developer CLI session (a2a dev)'
          }
          onClick={handleStartClick}
          onMouseMove={handleMagneticMove}
          onMouseLeave={handleMagneticLeave}
          disabled={busyStart}
        >
          {/* Ambient flare, diffraction spike & radial energy wave spilling onto cosmic background */}
          <span className="stellar-flare" aria-hidden="true" />
          <span className="stellar-spike" aria-hidden="true" />
          <span className="stellar-radial-wave" aria-hidden="true" />

          {/* Bright golden energy particle traveling smoothly along exact pill perimeter */}
          <span className="stellar-perimeter-comet" aria-hidden="true" />

          {/* Clipped internal hyperspace sweep */}
          <span className="stellar-clip" aria-hidden="true">
            <span className="stellar-sweep" />
          </span>

          {/* Elliptical Orbital Ignition Core */}
          <span className="stellar-icon-wrap" aria-hidden="true">
            <svg className="stellar-orbit-svg" width="22" height="22" viewBox="0 0 28 28" fill="none">
              <g transform="rotate(-26 14 14)">
                <ellipse
                  className="stellar-ellipse-outer"
                  cx="14"
                  cy="14"
                  rx="12.6"
                  ry="4.3"
                />
                <circle className="stellar-particle-outer" r="1.4" />
              </g>
              <g transform="rotate(30 14 14)">
                <ellipse
                  className="stellar-ellipse-inner"
                  cx="14"
                  cy="14"
                  rx="9.4"
                  ry="3.1"
                />
                <circle className="stellar-particle-inner" r="1.05" />
              </g>
              {isRunning && !busyStart ? (
                <circle className="stellar-core-star" cx="14" cy="14" r="3.2" />
              ) : (
                <polygon
                  className="stellar-play-core"
                  points="11.6,9.2 19.8,14 11.6,18.8"
                />
              )}
            </svg>
          </span>

          {isRunning && !busyStart && (
            <span className="stellar-wave" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
          )}

          <span className="start-label">
            {busyStart ? 'Starting...' : isRunning ? 'Running' : 'Start Dev'}
          </span>
        </button>

        <ThemePicker activeThemeId={activeThemeId} onSelectTheme={onSelectTheme} />
      </div>
    </header>
  );
};
