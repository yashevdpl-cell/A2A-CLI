import React, { useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Loader2,
  RotateCcw,
  Save,
  Trash2,
} from 'lucide-react';
import { SpotlightCard } from './SpotlightCard';

export interface ConfigDraft {
  max_iterations: string;
  timeout: string;
  reviewer_profile: string;
  block_on_severities: string;
  test_command: string;
  preflight_checks: boolean;
  diff_scoped: boolean;
}

interface WorkflowConfigPanelProps {
  draft: ConfigDraft;
  isDirty: boolean;
  isSaving: boolean;
  onDraftChange: (next: ConfigDraft) => void;
  onSave: () => void;
  onReset: () => void;
  onCleanSignals: () => void;
}

const ALL_SEVERITIES = ['critical', 'high', 'medium', 'low'] as const;

export const WorkflowConfigPanel: React.FC<WorkflowConfigPanelProps> = ({
  draft,
  isDirty,
  isSaving,
  onDraftChange,
  onSave,
  onReset,
  onCleanSignals,
}) => {
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [confirmClean, setConfirmClean] = useState(false);

  const maxIterNum = Number(draft.max_iterations || 0);
  const activeSevs = new Set(
    draft.block_on_severities
      .split(',')
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean)
  );

  const toggleSeverity = (sev: string) => {
    const next = new Set(activeSevs);
    if (next.has(sev)) {
      if (next.size > 1) {
        next.delete(sev);
      }
    } else {
      next.add(sev);
    }
    const ordered = ALL_SEVERITIES.filter((s) => next.has(s));
    const extras = Array.from(next).filter(
      (s) => !ALL_SEVERITIES.includes(s as (typeof ALL_SEVERITIES)[number])
    );
    onDraftChange({
      ...draft,
      block_on_severities: [...ordered, ...extras].join(','),
    });
  };

  return (
    <SpotlightCard className="bento-scroll-card" ariaLabel="Workflow configuration">
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon card-icon-sliders" aria-hidden="true">
            <svg width="15" height="15" viewBox="0 0 16 16" fill="none">
              <line x1="2" y1="4" x2="14" y2="4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" opacity="0.5" />
              <line x1="2" y1="8" x2="14" y2="8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" opacity="0.5" />
              <line x1="2" y1="12" x2="14" y2="12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" opacity="0.5" />
              <circle className="slider-knob slider-knob-1" cx="6" cy="4" r="1.7" fill="currentColor" />
              <circle className="slider-knob slider-knob-2" cx="10.5" cy="8" r="1.7" fill="currentColor" />
              <circle className="slider-knob slider-knob-3" cx="5" cy="12" r="1.7" fill="currentColor" />
            </svg>
          </div>
          <div>
            <h2 className="card-title">Workflow Configuration</h2>
            <div className="card-subtitle">.workflow/config.json</div>
          </div>
        </div>

        <div className="card-badges">
          {isDirty && <span className="pill pill-primary">Unsaved</span>}
          <span
            id="cfgIterPill"
            className={`pill ${maxIterNum === 0 ? 'pill-ok' : 'pill-warn'}`}
          >
            {maxIterNum === 0 ? '0 (Unlimited)' : `Max ${maxIterNum} iter`}
          </span>
        </div>
      </div>

      <div className="bento-scroll-body">
        <div className="field-grid">
          <div className="field">
            <label htmlFor="cfgMaxIter">Max Iterations (0 = Unlimited)</label>
            <input
              type="number"
              min={0}
              id="cfgMaxIter"
              className="input-control mono"
              value={draft.max_iterations}
              placeholder="0"
              onChange={(e) =>
                onDraftChange({ ...draft, max_iterations: e.target.value })
              }
            />
          </div>

          <div className="field">
            <label htmlFor="cfgTimeout">CLI Timeout (seconds)</label>
            <input
              type="number"
              min={1}
              max={3600}
              id="cfgTimeout"
              className="input-control mono"
              value={draft.timeout}
              placeholder="300"
              onChange={(e) =>
                onDraftChange({ ...draft, timeout: e.target.value })
              }
            />
          </div>

          <div className="field">
            <label htmlFor="cfgProfile">Reviewer Profile</label>
            <select
              id="cfgProfile"
              className="select-control"
              value={draft.reviewer_profile}
              onChange={(e) =>
                onDraftChange({ ...draft, reviewer_profile: e.target.value })
              }
            >
              <option value="default">default (Balanced practical)</option>
              <option value="qa">qa (Deep runtime & edge tests)</option>
              <option value="security">security (Auth & boundary hardening)</option>
              <option value="performance">performance (Latency & efficiency)</option>
            </select>
          </div>

          <div className="field">
            <label>Blocking Severities</label>
            <div
              className="sev-chips sev-chips-grid"
              role="group"
              aria-label="Toggle blocking severities"
            >
              {ALL_SEVERITIES.map((sev) => {
                const selected = activeSevs.has(sev);
                return (
                  <button
                    key={sev}
                    type="button"
                    className={`sev-chip${selected ? ' is-selected' : ''}`}
                    aria-pressed={selected}
                    onClick={() => toggleSeverity(sev)}
                  >
                    {sev}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div className="accordion-wrap">
          <button
            type="button"
            className="accordion-trigger"
            aria-expanded={advancedOpen}
            onClick={() => setAdvancedOpen((prev) => !prev)}
          >
            <span>
              Advanced & Maintenance (Preflight: {draft.preflight_checks ? 'ON' : 'OFF'},
              Diff-Scoped: {draft.diff_scoped ? 'ON' : 'OFF'})
            </span>
            {advancedOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          </button>

          {advancedOpen && (
            <div className="accordion-body">
              <div className="field">
                <label htmlFor="cfgTestCmd">Host Test Command</label>
                <input
                  type="text"
                  id="cfgTestCmd"
                  className="input-control mono"
                  value={draft.test_command}
                  placeholder="e.g. pytest or python -B -m unittest"
                  onChange={(e) =>
                    onDraftChange({ ...draft, test_command: e.target.value })
                  }
                />
              </div>

              <label className="toggle-row" htmlFor="cfgPreflight">
                <div>
                  <div className="toggle-row-title">Preflight Syntax Checks</div>
                  <div className="toggle-row-desc">
                    Run 0-quota Python/JSON validation before invoking Reviewer
                  </div>
                </div>
                <span className="switch-control">
                  <input
                    type="checkbox"
                    id="cfgPreflight"
                    className="switch-native"
                    checked={draft.preflight_checks}
                    onChange={(e) =>
                      onDraftChange({ ...draft, preflight_checks: e.target.checked })
                    }
                  />
                  <span className="switch-track" aria-hidden="true">
                    <span className="switch-thumb" />
                  </span>
                </span>
              </label>

              <label className="toggle-row" htmlFor="cfgDiffScoped">
                <div>
                  <div className="toggle-row-title">Diff-Scoped Re-Reviews</div>
                  <div className="toggle-row-desc">
                    Focus iteration 2+ review prompts on recent workspace changes
                  </div>
                </div>
                <span className="switch-control">
                  <input
                    type="checkbox"
                    id="cfgDiffScoped"
                    className="switch-native"
                    checked={draft.diff_scoped}
                    onChange={(e) =>
                      onDraftChange({ ...draft, diff_scoped: e.target.checked })
                    }
                  />
                  <span className="switch-track" aria-hidden="true">
                    <span className="switch-thumb" />
                  </span>
                </span>
              </label>

              <div className="orch-actions" style={{ justifyContent: 'flex-end', marginTop: 4 }}>
                {confirmClean ? (
                  <button
                    type="button"
                    id="btnCleanSignalsConfirm"
                    className="btn btn-danger btn-sm"
                    onClick={() => {
                      setConfirmClean(false);
                      onCleanSignals();
                    }}
                    onBlur={() => setConfirmClean(false)}
                  >
                    <AlertTriangle size={12} aria-hidden="true" />
                    <span>Confirm Clean</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    id="btnCleanSignals"
                    className="btn btn-secondary btn-sm"
                    title="Clean stale .workflow signal files"
                    onClick={() => setConfirmClean(true)}
                  >
                    <Trash2 size={12} aria-hidden="true" />
                    <span>Clean Signals</span>
                  </button>
                )}

                <button
                  type="button"
                  id="btnResetCfg"
                  className="btn btn-secondary btn-sm"
                  onClick={onReset}
                  disabled={isSaving}
                >
                  <RotateCcw size={12} aria-hidden="true" />
                  <span>Reset Defaults</span>
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="agent-meta-footer">
        <div className="card-subtitle">
          {maxIterNum === 0
            ? 'Dynamic loop until approved by Reviewer.'
            : `Stops after ${maxIterNum} iteration(s) if unresolved.`}
        </div>

        <button
          type="button"
          id="btnSaveCfg"
          className={`btn btn-sm ${isDirty ? 'btn-primary' : 'btn-ghost'}`}
          onClick={onSave}
          disabled={isSaving || !isDirty}
        >
          {isSaving ? (
            <Loader2 size={13} className="spin" aria-hidden="true" />
          ) : isDirty ? (
            <Save size={13} aria-hidden="true" />
          ) : (
            <Check size={13} aria-hidden="true" />
          )}
          <span>{isSaving ? 'Saving...' : isDirty ? 'Save Project Config' : 'Synced'}</span>
        </button>
      </div>
    </SpotlightCard>
  );
};
