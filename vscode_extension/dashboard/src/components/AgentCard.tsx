import React from 'react';
import { Check, Loader2, Save } from 'lucide-react';
import { AnimatedCodeIcon, AnimatedShieldScanIcon } from './AnimatedIcons';
import type { ProviderCatalog } from '../types';
import { SpotlightCard } from './SpotlightCard';

export interface RoleDraft {
  cli: string;
  model: string;
  manualModel: string;
  effort: string;
}

interface AgentCardProps {
  role: 'developer' | 'reviewer';
  draft: RoleDraft;
  providers: ProviderCatalog[];
  isDirty: boolean;
  isSaving: boolean;
  onDraftChange: (next: RoleDraft) => void;
  onSave: () => void;
}

function getAuthBadge(prov: ProviderCatalog | null): { cls: string; text: string } {
  if (!prov) return { cls: 'pill-neutral', text: 'Unknown' };
  if (!prov.installed) return { cls: 'pill-err', text: 'Not Installed' };
  if (prov.authenticated === false) return { cls: 'pill-err', text: 'Auth Required' };
  if (prov.authenticated === true) return { cls: 'pill-ok', text: 'Connected' };
  return { cls: 'pill-warn', text: 'Unverified' };
}

export const AgentCard: React.FC<AgentCardProps> = ({
  role,
  draft,
  providers,
  isDirty,
  isSaving,
  onDraftChange,
  onSave,
}) => {
  const isDev = role === 'developer';
  const prefix = isDev ? 'dev' : 'rev';
  const installedProviders = providers.filter((p) => p.installed);
  const effectiveCli =
    installedProviders.length > 0 && !installedProviders.some((p) => p.id === draft.cli)
      ? installedProviders[0].id
      : draft.cli;
  const selectedProv = providers.find((p) => p.id === effectiveCli) || null;
  const auth = getAuthBadge(selectedProv);
  const models = selectedProv?.models || [];
  const hasCatalog = models.length > 0;
  const activeModelId = draft.model === '__manual__' ? draft.manualModel : draft.model;
  const matchedModel = models.find((m) => m.id === activeModelId);
  const efforts =
    matchedModel?.reasoning_efforts || selectedProv?.supported_efforts || [];
  const showEfforts = Boolean(selectedProv?.supports_reasoning_effort && efforts.length > 0);
  const showManual = !hasCatalog && draft.model === '__manual__';

  const shortStatus = selectedProv
    ? selectedProv.auth_detail || (selectedProv.installed ? 'Ready' : 'Not installed')
    : 'Probing provider...';
  const fullTooltip = selectedProv
    ? `${selectedProv.executable || 'Not installed'} — ${selectedProv.auth_detail || 'Ready'}`
    : '';

  return (
    <SpotlightCard ariaLabel={`${isDev ? 'Developer' : 'Reviewer'} configuration`}>
      <div className="card-header">
        <div className="card-title-group">
          <div className={`card-icon${isDev ? '' : ' reviewer'}`} aria-hidden="true">
            {isDev ? <AnimatedCodeIcon size={15} /> : <AnimatedShieldScanIcon size={15} />}
          </div>
          <div>
            <h2 className="card-title">
              {isDev ? 'Developer CLI' : 'Reviewer & Tester CLI'}
            </h2>
            <div className="card-subtitle">
              {isDev ? 'Writes code & updates requirements' : 'Audits diff & runs real tests'}
            </div>
          </div>
        </div>

        <div className="card-badges">
          {isDirty && <span className="pill pill-primary">Unsaved</span>}
          <span id={`${prefix}AuthPill`} className={`pill ${auth.cls}`}>
            {auth.text}
          </span>
        </div>
      </div>

      <div className="agent-fields-grid">
        <div className="field">
          <label htmlFor={`${prefix}Cli`}>CLI Provider</label>
          <select
            id={`${prefix}Cli`}
            className="select-control"
            value={effectiveCli}
            onChange={(e) => {
              onDraftChange({
                cli: e.target.value,
                model: '',
                manualModel: '',
                effort: '',
              });
            }}
          >
            {providers.length === 0 && (
              <option value={draft.cli || (isDev ? 'agy' : 'codex')}>
                {draft.cli || (isDev ? 'agy' : 'codex')}
              </option>
            )}
            {providers.length > 0 && installedProviders.length === 0 && (
              <option value="" disabled>
                No supported CLIs found on PATH
              </option>
            )}
            {installedProviders.map((p) => {
              const suffix = p.authenticated === false ? ' (Auth required)' : '';
              return (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                  {suffix}
                </option>
              );
            })}
          </select>
        </div>

        <div className="field">
          <div className="field-label-row">
            <label htmlFor={`${prefix}Model`}>Model</label>
            {hasCatalog && (
              <span className="card-subtitle mono">{models.length} models</span>
            )}
          </div>
          <select
            id={`${prefix}Model`}
            className="select-control"
            value={draft.model}
            onChange={(e) => {
              const nextModel = e.target.value;
              onDraftChange({
                ...draft,
                model: nextModel,
                manualModel: nextModel === '__manual__' ? draft.manualModel : '',
              });
            }}
          >
            <option value="">Default / Auto</option>
            {hasCatalog ? (
              models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id}
                </option>
              ))
            ) : (
              <option value="__manual__">Manual Model Entry...</option>
            )}
          </select>
        </div>

        {showManual && (
          <div className="field field-span-2" id={`${prefix}ManualWrap`}>
            <label htmlFor={`${prefix}ManualModel`}>
              Manual Model ID (Discovery Unavailable)
            </label>
            <input
              type="text"
              id={`${prefix}ManualModel`}
              className="input-control mono"
              value={draft.manualModel}
              placeholder="Leave empty for Default / Auto"
              onChange={(e) =>
                onDraftChange({
                  ...draft,
                  manualModel: e.target.value,
                })
              }
            />
          </div>
        )}

        {showEfforts && (
          <div className="field field-span-2" id={`${prefix}EffortWrap`}>
            <label htmlFor={`${prefix}Effort`}>Reasoning Effort</label>
            <select
              id={`${prefix}Effort`}
              className="select-control"
              value={draft.effort}
              onChange={(e) =>
                onDraftChange({
                  ...draft,
                  effort: e.target.value,
                })
              }
            >
              <option value="">Default</option>
              {efforts.map((eff) => (
                <option key={eff} value={eff}>
                  {eff}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      <div className="agent-meta-footer">
        <div className="agent-exec-info" id={`${prefix}Meta`} title={fullTooltip}>
          {shortStatus}
        </div>

        <button
          type="button"
          id={isDev ? 'btnSaveDev' : 'btnSaveRev'}
          className={`btn btn-sm ${isDirty ? 'btn-primary' : 'btn-ghost'}`}
          disabled={isSaving || !isDirty}
          onClick={onSave}
        >
          {isSaving ? (
            <Loader2 size={13} className="spin" aria-hidden="true" />
          ) : isDirty ? (
            <Save size={13} aria-hidden="true" />
          ) : (
            <Check size={13} aria-hidden="true" />
          )}
          <span>
            {isSaving
              ? 'Saving...'
              : isDirty
                ? isDev
                  ? 'Save Developer'
                  : 'Save Reviewer'
                : 'Synced'}
          </span>
        </button>
      </div>
    </SpotlightCard>
  );
};
