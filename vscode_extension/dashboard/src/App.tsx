import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AgentCard, type RoleDraft } from './components/AgentCard';
import { AmbientParticles } from './components/AmbientParticles';
import { AuditCenter } from './components/AuditCenter';
import { CommandHeader } from './components/CommandHeader';
import { OrchestrationPipeline } from './components/OrchestrationPipeline';
import { ToastBanner } from './components/ToastBanner';
import { WorkflowConfigPanel, type ConfigDraft } from './components/WorkflowConfigPanel';
import {
  applyThemeToDocument,
  DEFAULT_THEME_ID,
  getThemeById,
  isValidThemeId,
  loadLocalDashboardTheme,
  saveLocalDashboardTheme,
} from './themes';
import type {
  DashboardStatus,
  IncomingMessage,
  ProjectConfig,
  ProviderCatalog,
  RoleConfig,
  ThemeId,
} from './types';
import { getWebviewState, postToExtension, setWebviewState } from './vscode';

function resolveEffectiveCli(rawCli: string, providers: ProviderCatalog[], fallbackCli: string): string {
  const installed = providers.filter((p) => p.installed);
  if (installed.length > 0 && !installed.some((p) => p.id === rawCli)) {
    return installed[0].id;
  }
  return rawCli || fallbackCli;
}

function buildRoleDraft(roleCfg: RoleConfig | undefined, providers: ProviderCatalog[], fallbackCli: string): RoleDraft {
  const rawCli = roleCfg?.cli || fallbackCli;
  const cli = resolveEffectiveCli(rawCli, providers, fallbackCli);
  const prov = providers.find((p) => p.id === cli);
  const models = prov?.models || [];
  const rawModel = cli === rawCli ? (roleCfg?.model || '') : '';
  const effort = cli === rawCli ? (roleCfg?.reasoning_effort || '') : '';

  if (models.length > 0) {
    return {
      cli,
      model: rawModel,
      manualModel: '',
      effort,
    };
  }
  return {
    cli,
    model: rawModel ? '__manual__' : '',
    manualModel: rawModel,
    effort,
  };
}

function buildConfigDraft(pc: ProjectConfig | undefined): ConfigDraft {
  return {
    max_iterations: String(pc?.max_iterations ?? 0),
    timeout: String(pc?.timeout ?? 300),
    reviewer_profile: String(pc?.reviewer_profile || 'default'),
    block_on_severities: Array.isArray(pc?.block_on_severities)
      ? pc.block_on_severities.join(',')
      : 'critical,high,medium',
    test_command: String(pc?.test_command || ''),
    preflight_checks: pc?.preflight_checks !== false,
    diff_scoped: pc?.diff_scoped !== false,
  };
}

function resolveInitialTheme(): ThemeId {
  const ws = getWebviewState<{ themeId?: string }>();
  if (ws && isValidThemeId(ws.themeId)) return ws.themeId;
  return loadLocalDashboardTheme();
}

export const App: React.FC = () => {
  const [themeId, setThemeId] = useState<ThemeId>(resolveInitialTheme);
  const [status, setStatus] = useState<DashboardStatus | null>(null);
  const [providers, setProviders] = useState<ProviderCatalog[]>([]);
  const [toast, setToast] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [devDraft, setDevDraft] = useState<RoleDraft>({ cli: 'agy', model: '', manualModel: '', effort: '' });
  const [revDraft, setRevDraft] = useState<RoleDraft>({ cli: 'codex', model: '', manualModel: '', effort: '' });
  const [cfgDraft, setCfgDraft] = useState<ConfigDraft>(() => buildConfigDraft(undefined));

  const [dirty, setDirty] = useState({ dev: false, rev: false, cfg: false });
  const [busy, setBusy] = useState({
    global: false,
    refresh: false,
    reset: false,
    start: false,
    stop: false,
    saveDev: false,
    saveRev: false,
    saveCfg: false,
  });

  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const providersRef = useRef(providers);
  providersRef.current = providers;
  const lastSyncedRef = useRef({ dev: '', rev: '', cfg: '' });
  const themeInitializedFromExtRef = useRef(false);

  useEffect(() => {
    const spec = getThemeById(themeId);
    applyThemeToDocument(spec);
  }, [themeId]);

  const handleSelectTheme = useCallback((nextId: ThemeId) => {
    setThemeId(nextId);
    saveLocalDashboardTheme(nextId);
    setWebviewState({ ...(getWebviewState<Record<string, unknown>>() || {}), themeId: nextId });
    postToExtension({ type: 'saveDashboardTheme', themeId: nextId });
  }, []);

  useEffect(() => {
    const onMessage = (event: MessageEvent<IncomingMessage>) => {
      const msg = event.data;
      if (!msg || typeof msg !== 'object') return;

      if (msg.type === 'state') {
        const nextProviders =
          msg.providers && msg.providers.length > 0 ? msg.providers : providersRef.current;
        if (msg.providers && msg.providers.length > 0) {
          setProviders(msg.providers);
          providersRef.current = msg.providers;
        }
        setStatus(msg.status);
        const nextRawState = msg.status?.session_state?.state;
        if (
          nextRawState === 'DEVELOPER_ACTIVE' ||
          nextRawState === 'REVIEW_PENDING' ||
          nextRawState === 'REVIEWER_ACTIVE'
        ) {
          setBusy((b) => (b.start ? { ...b, start: false } : b));
        }
        if (
          nextRawState === 'INTERRUPTED' ||
          nextRawState === 'IDLE' ||
          nextRawState === 'APPROVED' ||
          nextRawState === 'ERROR'
        ) {
          setBusy((b) => (b.stop ? { ...b, stop: false } : b));
        }

        if (
          !themeInitializedFromExtRef.current &&
          msg.dashboardTheme &&
          isValidThemeId(msg.dashboardTheme)
        ) {
          themeInitializedFromExtRef.current = true;
          const localChosen = getWebviewState<{ themeId?: string }>()?.themeId;
          if (!localChosen) {
            setThemeId(msg.dashboardTheme);
            saveLocalDashboardTheme(msg.dashboardTheme);
          }
        }

        if (msg.status) {
          const newDevSig = JSON.stringify(msg.status.developer || {});
          const newRevSig = JSON.stringify(msg.status.reviewer || {});
          const newCfgSig = JSON.stringify(msg.status.project_config || {});

          if (!dirtyRef.current.dev || newDevSig !== lastSyncedRef.current.dev) {
            setDevDraft(buildRoleDraft(msg.status.developer, nextProviders, 'agy'));
            lastSyncedRef.current.dev = newDevSig;
            if (dirtyRef.current.dev) {
              setDirty((d) => ({ ...d, dev: false }));
            }
          }
          if (!dirtyRef.current.rev || newRevSig !== lastSyncedRef.current.rev) {
            setRevDraft(buildRoleDraft(msg.status.reviewer, nextProviders, 'codex'));
            lastSyncedRef.current.rev = newRevSig;
            if (dirtyRef.current.rev) {
              setDirty((d) => ({ ...d, rev: false }));
            }
          }
          if (!dirtyRef.current.cfg || newCfgSig !== lastSyncedRef.current.cfg) {
            setCfgDraft(buildConfigDraft(msg.status.project_config));
            lastSyncedRef.current.cfg = newCfgSig;
            if (dirtyRef.current.cfg) {
              setDirty((d) => ({ ...d, cfg: false }));
            }
          }
        }
      } else if (msg.type === 'feedback') {
        setBusy({
          global: false,
          refresh: false,
          reset: false,
          start: false,
          stop: false,
          saveDev: false,
          saveRev: false,
          saveCfg: false,
        });
        setToast({ kind: msg.ok ? 'ok' : 'err', text: msg.text });
        if (msg.ok && msg.savedRole === 'developer') setDirty((d) => ({ ...d, dev: false }));
        if (msg.ok && msg.savedRole === 'reviewer') setDirty((d) => ({ ...d, rev: false }));
        if (msg.ok && msg.savedConfig) setDirty((d) => ({ ...d, cfg: false }));
      } else if (msg.type === 'doneOp') {
        setBusy({
          global: false,
          refresh: false,
          reset: false,
          start: false,
          stop: false,
          saveDev: false,
          saveRev: false,
          saveCfg: false,
        });
      }
    };

    window.addEventListener('message', onMessage);
    postToExtension({ type: 'ready' });
    return () => window.removeEventListener('message', onMessage);
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key.toLowerCase() !== 'x') return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      event.preventDefault();
      setBusy((b) => ({ ...b, stop: true }));
      postToExtension({ type: 'stopWorkflow' });
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  useEffect(() => {
    if (!busy.start && !busy.stop) return;
    const timer = window.setTimeout(() => {
      setBusy((b) => ({ ...b, start: false, stop: false }));
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [busy.start, busy.stop]);

  const handleSaveRole = (role: 'developer' | 'reviewer') => {
    const draft = role === 'developer' ? devDraft : revDraft;
    const effectiveCli = resolveEffectiveCli(draft.cli, providers, role === 'developer' ? 'agy' : 'codex');
    const prov = providers.find((p) => p.id === effectiveCli);
    const hasCatalog = Boolean(prov?.models && prov.models.length > 0);
    const model = draft.model === '__manual__' ? draft.manualModel.trim() : draft.model;

    setToast(null);
    setBusy((b) => ({ ...b, [role === 'developer' ? 'saveDev' : 'saveRev']: true }));
    postToExtension({
      type: 'saveRole',
      role,
      cli: effectiveCli,
      model,
      effort: draft.effort || '',
      manual: !hasCatalog,
    });
  };

  const handleSaveConfig = () => {
    setToast(null);
    setBusy((b) => ({ ...b, saveCfg: true }));
    postToExtension({
      type: 'saveProjectConfig',
      config: {
        max_iterations: String(cfgDraft.max_iterations || '0').trim(),
        timeout: String(cfgDraft.timeout || '300').trim(),
        reviewer_profile: String(cfgDraft.reviewer_profile || 'default').trim(),
        block_on_severities: String(cfgDraft.block_on_severities || 'critical,high,medium').trim(),
        test_command: String(cfgDraft.test_command || '').trim(),
        preflight_checks: cfgDraft.preflight_checks ? 'true' : 'false',
        diff_scoped: cfgDraft.diff_scoped ? 'true' : 'false',
      },
    });
  };

  const handleResetConfig = () => {
    setToast(null);
    setDirty((d) => ({ ...d, cfg: false }));
    setBusy((b) => ({ ...b, saveCfg: true }));
    postToExtension({ type: 'resetProjectConfig' });
  };

  return (
    <main className="a2a-shell" data-testid="a2a-dashboard" data-active-theme={themeId || DEFAULT_THEME_ID}>
      <AmbientParticles themeId={themeId} />

      <CommandHeader
        status={status}
        activeThemeId={themeId}
        busyGlobal={busy.global}
        busyRefresh={busy.refresh}
        busyReset={busy.reset}
        busyStart={busy.start}
        onSelectTheme={handleSelectTheme}
        onToggleGlobal={() => {
          setToast(null);
          setBusy((b) => ({ ...b, global: true }));
          postToExtension({ type: 'toggleGlobal' });
        }}
        onToggleProject={() => {
          setToast(null);
          postToExtension({ type: 'toggleProject' });
        }}
        onRefreshModels={() => {
          setBusy((b) => ({ ...b, refresh: true }));
          setToast({ kind: 'ok', text: 'Refreshing CLI discovery and accessible models...' });
          postToExtension({ type: 'refreshModels' });
        }}
        onResetWorkflow={() => {
          setBusy((b) => ({ ...b, reset: true, start: false, stop: false }));
          setDirty({ dev: false, rev: false, cfg: false });
          setToast(null);
          postToExtension({ type: 'resetWorkflow' });
        }}
        onStartSession={() => {
          setBusy((b) => ({ ...b, start: true }));
          postToExtension({ type: 'startSession' });
        }}
      />

      {toast && (
        <ToastBanner
          kind={toast.kind}
          text={toast.text}
          onDismiss={() => setToast(null)}
        />
      )}

      <OrchestrationPipeline
        status={status}
        busyStop={busy.stop}
        onStopWorkflow={() => {
          setBusy((b) => ({ ...b, stop: true }));
          postToExtension({ type: 'stopWorkflow' });
        }}
        onResumeWorkflow={() => {
          setBusy((b) => ({ ...b, stop: true }));
          postToExtension({ type: 'resumeWorkflow' });
        }}
      />

      <div className="bento-workspace">
        <AgentCard
          role="developer"
          draft={devDraft}
          providers={providers}
          isDirty={dirty.dev}
          isSaving={busy.saveDev}
          onDraftChange={(next) => {
            setDirty((d) => ({ ...d, dev: true }));
            setDevDraft(next);
          }}
          onSave={() => handleSaveRole('developer')}
        />

        <AgentCard
          role="reviewer"
          draft={revDraft}
          providers={providers}
          isDirty={dirty.rev}
          isSaving={busy.saveRev}
          onDraftChange={(next) => {
            setDirty((d) => ({ ...d, rev: true }));
            setRevDraft(next);
          }}
          onSave={() => handleSaveRole('reviewer')}
        />

        <WorkflowConfigPanel
          draft={cfgDraft}
          isDirty={dirty.cfg}
          isSaving={busy.saveCfg}
          onDraftChange={(next) => {
            setDirty((d) => ({ ...d, cfg: true }));
            setCfgDraft(next);
          }}
          onSave={handleSaveConfig}
          onReset={handleResetConfig}
          onCleanSignals={() => {
            setToast(null);
            postToExtension({ type: 'cleanSignals' });
          }}
        />

        <AuditCenter
          audit={status?.latest_audit ?? null}
          hasStatus={Boolean(status)}
          onOpenAudit={() => postToExtension({ type: 'openAudit' })}
        />
      </div>
    </main>
  );
};
