export interface RoleConfig {
  cli: string;
  executable?: string;
  model?: string;
  reasoning_effort?: string;
}

export interface ProjectConfig {
  max_iterations: number;
  timeout: number;
  block_on_severities: string[];
  preflight_checks: boolean;
  diff_scoped: boolean;
  reviewer_profile: 'default' | 'security' | 'qa' | 'performance' | string;
  test_command: string;
}

export interface SessionState {
  state: string;
  active_role?: string;
  iteration?: number;
  handoff_mode?: string;
  reason?: string;
  interrupted_from?: string;
  updated_at?: number;
}

export interface TestRunSummary {
  command?: string;
  exit_code?: number | null;
  executed?: number;
  passed?: number;
  failed?: number;
  skipped?: number;
  notes?: string;
}

export interface AuditIssue {
  severity?: 'critical' | 'high' | 'medium' | 'low' | string;
  file?: string;
  line?: number | null;
  description?: string;
  suggested_fix?: string;
}

export interface LatestAudit {
  verdict?: 'approved' | 'changes_requested' | 'needs_user_input' | string;
  summary?: string;
  tests_run?: TestRunSummary;
  issues?: AuditIssue[];
  issue_count?: number;
}

export interface DashboardStatus {
  version: string;
  global_mode: 'on' | 'off';
  hooks_enabled: boolean;
  handoff_rule: 'active' | 'disabled' | string;
  vscode_bridge: 'alive' | 'inactive' | string;
  codex_watcher: 'alive' | 'inactive' | string;
  project: string;
  project_path: string;
  project_enabled: boolean;
  review_in_progress: boolean;
  current_iteration: number;
  session_state: SessionState;
  developer: RoleConfig;
  reviewer: RoleConfig;
  project_config: ProjectConfig;
  latest_audit: LatestAudit | null;
}

export interface ProviderModel {
  id: string;
  label?: string;
  reasoning_efforts?: string[];
}

export interface ProviderCatalog {
  id: string;
  display_name: string;
  installed: boolean;
  executable?: string | null;
  authenticated?: boolean | null;
  auth_detail?: string;
  discovery_supported?: boolean;
  discovery_error?: string | null;
  models?: ProviderModel[];
  supports_reasoning_effort?: boolean;
  supported_efforts?: string[];
}

export type IncomingMessage =
  | {
      type: 'state';
      status: DashboardStatus;
      providers?: ProviderCatalog[];
      dashboardTheme?: string;
    }
  | {
      type: 'feedback';
      ok: boolean;
      text: string;
      savedRole?: 'developer' | 'reviewer' | null;
      savedConfig?: boolean;
    }
  | {
      type: 'doneOp';
    };

export type OutgoingMessage =
  | { type: 'ready' }
  | { type: 'toggleGlobal' }
  | { type: 'toggleProject' }
  | { type: 'refreshModels' }
  | { type: 'startSession' }
  | { type: 'resumeWorkflow' }
  | { type: 'stopWorkflow' }
  | { type: 'cancelReview' }
  | { type: 'cleanSignals' }
  | { type: 'resetWorkflow' }
  | { type: 'openAudit' }
  | { type: 'saveDashboardTheme'; themeId: string }
  | {
      type: 'saveRole';
      role: 'developer' | 'reviewer';
      cli: string;
      model: string;
      effort: string;
      manual: boolean;
    }
  | {
      type: 'saveProjectConfig';
      config: {
        max_iterations: string;
        timeout: string;
        reviewer_profile: string;
        block_on_severities: string;
        test_command: string;
        preflight_checks: 'true' | 'false';
        diff_scoped: 'true' | 'false';
      };
    }
  | { type: 'resetProjectConfig' };

export type ThemeId =
  | 'carbon-obsidian'
  | 'abyssal-midnight'
  | 'velvet-bordeaux'
  | 'electric-violet'
  | 'terminal-cyan'
  | 'obsidian-titanium'
  | 'midnight-ice'
  | 'eclipse-gold';

export interface ThemeSpec {
  id: ThemeId;
  label: string;
  tagline: string;
  dark: boolean;
  canvas: string;
  surface: string;
  elevated: string;
  border: string;
  borderHighlight: string;
  foreground: string;
  muted: string;
  primary: string;
  secondary: string;
  accent: string;
  success: string;
  warning: string;
  error: string;
  spotlight: string;
}
