import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { DASHBOARD_THEMES } from './themes';
import type { DashboardStatus, ProviderCatalog } from './types';

const MOCK_PROVIDERS: ProviderCatalog[] = [
  {
    id: 'codex',
    display_name: 'Codex',
    installed: true,
    executable: 'C:\\tools\\codex.exe',
    authenticated: true,
    auth_detail: 'Connected (2 models)',
    supports_reasoning_effort: true,
    supported_efforts: ['low', 'medium', 'high'],
    models: [
      { id: 'gpt-6-luna', label: 'GPT-6 Luna', reasoning_efforts: ['low', 'high'] },
      { id: 'gpt-5.4', label: 'GPT-5.4', reasoning_efforts: ['medium', 'high'] },
    ],
  },
  {
    id: 'copilot',
    display_name: 'Copilot CLI',
    installed: true,
    executable: 'C:\\tools\\copilot.exe',
    authenticated: true,
    auth_detail: 'Authenticated',
    supports_reasoning_effort: false,
    models: [],
  },
  {
    id: 'minimax',
    display_name: 'MiniMax',
    installed: false,
    executable: null,
    authenticated: null,
    auth_detail: 'Not installed',
    supports_reasoning_effort: true,
    supported_efforts: ['low', 'high'],
    models: [],
  },
];

function makeStatus(overrides: Partial<DashboardStatus> = {}): DashboardStatus {
  return {
    version: '0.2.0',
    global_mode: 'on',
    hooks_enabled: true,
    handoff_rule: 'active',
    vscode_bridge: 'alive',
    codex_watcher: 'alive',
    project: 'a2a_cli',
    project_path: 'C:\\Users\\demo\\a2a_cli',
    project_enabled: true,
    review_in_progress: false,
    current_iteration: 2,
    session_state: {
      state: 'REVIEWER_ACTIVE',
      active_role: 'reviewer',
      iteration: 2,
      handoff_mode: 'vscode_bridge',
    },
    developer: { cli: 'codex', model: 'gpt-6-luna', reasoning_effort: 'low' },
    reviewer: { cli: 'copilot', model: '', reasoning_effort: '' },
    project_config: {
      max_iterations: 0,
      timeout: 300,
      block_on_severities: ['critical', 'high', 'medium'],
      preflight_checks: true,
      diff_scoped: true,
      reviewer_profile: 'default',
      test_command: 'python -B -m unittest',
    },
    latest_audit: {
      verdict: 'changes_requested',
      summary: 'Found 1 high severity bug and 1 low note.',
      tests_run: {
        command: 'python -B -m unittest',
        exit_code: 1,
        executed: 4,
        passed: 3,
        failed: 1,
        skipped: 0,
      },
      issue_count: 2,
      issues: [
        {
          severity: 'high',
          file: 'auth.py',
          line: 42,
          description: 'Missing token expiration check',
          suggested_fix: 'Validate exp claim against utcnow()',
        },
        {
          severity: 'low',
          file: 'cli.py',
          line: 10,
          description: 'Minor help typo',
        },
      ],
    },
    ...overrides,
  };
}

function setupVsCodeMock() {
  const postMessage = vi.fn();
  let stateStore: unknown = undefined;
  window.acquireVsCodeApi = () => ({
    postMessage,
    getState: <T,>() => stateStore as T | undefined,
    setState: <T,>(next: T) => {
      stateStore = next;
    },
  });
  return { postMessage };
}

function pushState(status: DashboardStatus | null, providers = MOCK_PROVIDERS, dashboardTheme?: string) {
  act(() => {
    window.dispatchEvent(
      new MessageEvent('message', {
        data: {
          type: 'state',
          status,
          providers,
          ...(dashboardTheme ? { dashboardTheme } : {}),
        },
      })
    );
  });
}

describe('A2A Command Center Dashboard', () => {
  it('supports independent Quiet Luxury themes with instant switching and persistence', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);
    expect(postMessage).toHaveBeenCalledWith({ type: 'ready' });
    expect(document.documentElement.dataset.theme).toBe('carbon-obsidian');
    expect(DASHBOARD_THEMES).toHaveLength(8);

    fireEvent.click(screen.getByRole('button', { name: /Theme:/i }));
    const listbox = screen.getByRole('listbox', { name: /Select dashboard theme/i });
    expect(within(listbox).getAllByRole('option')).toHaveLength(8);

    for (const theme of DASHBOARD_THEMES) {
      if (!screen.queryByRole('listbox')) {
        fireEvent.click(screen.getByRole('button', { name: /Theme:/i }));
      }
      fireEvent.click(screen.getByRole('option', { name: new RegExp(theme.label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) }));
      expect(document.documentElement.dataset.theme).toBe(theme.id);
      expect(document.documentElement.dataset.mode).toBe(theme.dark ? 'dark' : 'light');
      expect(document.documentElement.style.getPropertyValue('--a2a-bg')).toBe(theme.canvas);
      expect(window.localStorage.getItem('a2a.commandCenter.theme')).toBe(theme.id);
      expect(postMessage).toHaveBeenCalledWith({ type: 'saveDashboardTheme', themeId: theme.id });
    }
  });

  it('tracks cursor spotlight CSS vars without re-rendering and renders 4-stage pipeline', () => {
    setupVsCodeMock();
    render(<App />);
    pushState(makeStatus());

    const pipeline = screen.getByLabelText(/Live orchestration pipeline/i);
    expect(pipeline).toBeInTheDocument();
    expect(within(pipeline).getByText('Developer')).toBeInTheDocument();
    expect(within(pipeline).getByText('Reviewer')).toBeInTheDocument();
    expect(within(pipeline).getByText('Tests')).toBeInTheDocument();
    expect(within(pipeline).getByText('Verdict')).toBeInTheDocument();

    fireEvent.mouseMove(pipeline, { clientX: 120, clientY: 45 });
    expect(pipeline.style.getPropertyValue('--mouse-x')).toBe('120px');
    expect(pipeline.style.getPropertyValue('--mouse-y')).toBe('45px');
  });

  it('preserves unsaved form edits across live 3s backend state updates', () => {
    setupVsCodeMock();
    render(<App />);
    pushState(makeStatus());

    const maxIterInput = screen.getByLabelText(/Max Iterations/i) as HTMLInputElement;
    expect(maxIterInput.value).toBe('0');

    // User edits Max Iterations without saving yet.
    fireEvent.change(maxIterInput, { target: { value: '7' } });
    expect(maxIterInput.value).toBe('7');

    // Live polling pushes unchanged backend state; user edit MUST remain intact.
    pushState(makeStatus({ current_iteration: 3 }));
    expect((screen.getByLabelText(/Max Iterations/i) as HTMLInputElement).value).toBe('7');
    expect(screen.getByText('Unsaved')).toBeInTheDocument();
  });

  it('dispatches exact message contracts for roles, config, orchestration, and clean signals', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);
    pushState(makeStatus());

    // Header actions (merged global toggle pill, project pill, refresh models)
    fireEvent.click(screen.getByRole('button', { name: /A2A ON/i }));
    expect(postMessage).toHaveBeenCalledWith({ type: 'toggleGlobal' });

    fireEvent.click(screen.getByRole('button', { name: /Project ON/i }));
    expect(postMessage).toHaveBeenCalledWith({ type: 'toggleProject' });

    fireEvent.click(screen.getByRole('button', { name: /Refresh Models/i }));
    expect(postMessage).toHaveBeenCalledWith({ type: 'refreshModels' });

    // Developer save (catalog model + effort)
    fireEvent.change(screen.getByLabelText(/CLI Provider/i, { selector: '#devCli' }), {
      target: { value: 'codex' },
    });
    fireEvent.change(screen.getByLabelText(/^Model$/i, { selector: '#devModel' }), {
      target: { value: 'gpt-5.4' },
    });
    fireEvent.change(screen.getByLabelText(/Reasoning Effort/i, { selector: '#devEffort' }), {
      target: { value: 'high' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save Developer/i }));
    expect(postMessage).toHaveBeenCalledWith({
      type: 'saveRole',
      role: 'developer',
      cli: 'codex',
      model: 'gpt-5.4',
      effort: 'high',
      manual: false,
    });

    // Reviewer save (manual model entry when catalog is empty)
    fireEvent.change(screen.getByLabelText(/^Model$/i, { selector: '#revModel' }), {
      target: { value: '__manual__' },
    });
    fireEvent.change(screen.getByLabelText(/Manual Model ID/i), {
      target: { value: 'claude-sonnet-4.5' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save Reviewer/i }));
    expect(postMessage).toHaveBeenCalledWith({
      type: 'saveRole',
      role: 'reviewer',
      cli: 'copilot',
      model: 'claude-sonnet-4.5',
      effort: '',
      manual: true,
    });

    // Config save (expand advanced & maintenance drawer + toggle severity chip)
    fireEvent.click(screen.getByRole('button', { name: /Advanced & Maintenance/i }));
    fireEvent.click(screen.getByLabelText(/Preflight Syntax Checks/i));
    fireEvent.click(screen.getByRole('button', { name: /^low$/i }));
    fireEvent.click(screen.getByRole('button', { name: /Save Project Config/i }));
    expect(postMessage).toHaveBeenCalledWith({
      type: 'saveProjectConfig',
      config: {
        max_iterations: '0',
        timeout: '300',
        reviewer_profile: 'default',
        block_on_severities: 'critical,high,medium,low',
        test_command: 'python -B -m unittest',
        preflight_checks: 'false',
        diff_scoped: 'true',
      },
    });

    // Two-step clean signals guard inside Advanced & Maintenance
    fireEvent.click(screen.getByRole('button', { name: /Clean Signals/i }));
    fireEvent.click(screen.getByRole('button', { name: /Confirm Clean/i }));
    expect(postMessage).toHaveBeenCalledWith({ type: 'cleanSignals' });
  });

  it('renders audit empty state, pipeline action, severity filter, expandable fixes, and feedback toast', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);

    // Empty audit state (no Run Review / Run Reviewer Now / Stop Workflow button when IDLE)
    pushState(makeStatus({ latest_audit: null, review_in_progress: false, session_state: { state: 'IDLE', active_role: 'user' } }));
    expect(screen.getByText(/No audit report recorded/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Run Review/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Run Reviewer Now/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Stop Workflow/i })).not.toBeInTheDocument();

    // Audit populated with issues -> View audit.md, filter & expand fix
    pushState(makeStatus());
    expect(screen.getByText('Changes Requested', { selector: '#auditVerdictPill' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /View audit\.md/i }));
    expect(postMessage).toHaveBeenCalledWith({ type: 'openAudit' });
    fireEvent.click(screen.getByRole('button', { name: /HIGH \(1\)/i }));
    expect(screen.queryByText(/Minor help typo/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Missing token expiration check/i }));
    expect(screen.getByText(/Validate exp claim against utcnow\(\)/i)).toBeInTheDocument();

    // Feedback toast error state & dismiss
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'feedback', ok: false, text: 'CLI executable not found.' },
        })
      );
    });
    expect(screen.getByRole('status')).toHaveTextContent('CLI executable not found.');
    fireEvent.click(screen.getByRole('button', { name: /Dismiss notification/i }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('activates Eclipse Gold smoked-glass edition styling via single ThemePicker toggle', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);
    pushState(makeStatus());

    expect(document.documentElement.dataset.edition).toBe('cosmic');
    fireEvent.click(screen.getByRole('button', { name: /Theme:/i }));
    fireEvent.click(screen.getByRole('option', { name: /Eclipse Gold/i }));

    expect(document.documentElement.dataset.theme).toBe('eclipse-gold');
    expect(document.documentElement.dataset.edition).toBe('eclipse');
    expect(document.documentElement.style.getPropertyValue('--a2a-bg')).toBe('#101114');
    expect(document.documentElement.style.getPropertyValue('--a2a-primary')).toBe('#E7B84B');
    expect(document.documentElement.style.getPropertyValue('--a2a-fg')).toBe('#F2F1EC');
    expect(postMessage).toHaveBeenCalledWith({ type: 'saveDashboardTheme', themeId: 'eclipse-gold' });
  });

  it('renders Stop Workflow when active, switches to Resume Developer/Reviewer when stopped, and preserves x shortcut', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);
    pushState(makeStatus({ session_state: { state: 'REVIEWER_ACTIVE', active_role: 'reviewer', iteration: 1 } }));

    const stopBtn = screen.getByRole('button', { name: /Stop Workflow/i });
    expect(stopBtn).toBeInTheDocument();
    expect(stopBtn).toHaveAttribute('aria-keyshortcuts', 'x');
    expect(stopBtn.querySelector('.eclipse-stop-square rect')).toBeInTheDocument();
    fireEvent.click(stopBtn);
    expect(postMessage).toHaveBeenCalledWith({ type: 'stopWorkflow' });
    expect(screen.getByRole('button', { name: /Stopping\.\.\./i })).toBeDisabled();

    postMessage.mockClear();
    pushState(
      makeStatus({
        review_in_progress: false,
        session_state: {
          state: 'INTERRUPTED',
          active_role: 'user',
          interrupted_from: 'REVIEWER_ACTIVE',
          iteration: 1,
        },
      })
    );
    const resumeRevBtn = screen.getByRole('button', { name: /Resume Reviewer/i });
    expect(resumeRevBtn).toBeEnabled();
    expect(resumeRevBtn.querySelector('.eclipse-resume-play polygon')).toBeInTheDocument();
    fireEvent.click(resumeRevBtn);
    expect(postMessage).toHaveBeenCalledWith({ type: 'resumeWorkflow' });

    postMessage.mockClear();
    pushState(
      makeStatus({
        review_in_progress: false,
        session_state: {
          state: 'INTERRUPTED',
          active_role: 'developer',
          interrupted_from: 'DEVELOPER_ACTIVE',
          iteration: 1,
        },
      })
    );
    const resumeDevBtn = screen.getByRole('button', { name: /Resume Developer/i });
    expect(resumeDevBtn).toBeEnabled();
    fireEvent.click(resumeDevBtn);
    expect(postMessage).toHaveBeenCalledWith({ type: 'resumeWorkflow' });

    postMessage.mockClear();
    fireEvent.keyDown(document.body, { key: 'x' });
    expect(postMessage).toHaveBeenCalledWith({ type: 'stopWorkflow' });

    postMessage.mockClear();
    const maxIterInput = screen.getByLabelText(/Max Iterations/i);
    fireEvent.keyDown(maxIterInput, { key: 'x' });
    expect(postMessage).not.toHaveBeenCalledWith({ type: 'stopWorkflow' });
  });

  it('transitions Start Dev through Starting... and Running states', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);
    pushState(
      makeStatus({
        review_in_progress: false,
        session_state: { state: 'IDLE', active_role: 'user', iteration: 0 },
      })
    );

    const startBtn = screen.getByRole('button', { name: /Start Dev/i });
    fireEvent.click(startBtn);
    expect(postMessage).toHaveBeenCalledWith({ type: 'startSession' });
    expect(screen.getByRole('button', { name: /Starting\.\.\./i })).toBeDisabled();

    pushState(makeStatus({ session_state: { state: 'DEVELOPER_ACTIVE', active_role: 'developer', iteration: 1 } }));
    const runningBtn = screen.getByRole('button', { name: /Running/i });
    expect(runningBtn).toHaveClass('is-running');
  });

  it('header Clear button triggers resetWorkflow immediately and shows Clearing... state', () => {
    const { postMessage } = setupVsCodeMock();
    render(<App />);
    pushState(makeStatus());

    const clearBtn = screen.getByRole('button', { name: /^Clear$/i });
    fireEvent.click(clearBtn);
    expect(postMessage).toHaveBeenCalledWith({ type: 'resetWorkflow' });
    expect(screen.getByRole('button', { name: /Clearing\.\.\./i })).toBeDisabled();
  });
});
