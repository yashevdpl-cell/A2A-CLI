import React, { useEffect, useRef, useState } from 'react';
import {
  Check,
  Loader2,
} from 'lucide-react';
import {
  AnimatedCodeIcon,
  AnimatedFlaskIcon,
  AnimatedRadarIcon,
  AnimatedVerdictIcon,
} from './AnimatedIcons';
import type { DashboardStatus } from '../types';
import { SpotlightCard } from './SpotlightCard';

interface OrchestrationPipelineProps {
  status: DashboardStatus | null;
  busyStop: boolean;
  onStopWorkflow: () => void;
  onResumeWorkflow: () => void;
}

type StageState = 'idle' | 'active' | 'done' | 'warn' | 'error';

interface PipelineStageDef {
  id: string;
  label: string;
  detail: string;
  state: StageState;
  icon: React.ReactNode;
}

export const OrchestrationPipeline: React.FC<OrchestrationPipelineProps> = ({
  status,
  busyStop,
  onStopWorkflow,
  onResumeWorkflow,
}) => {
  const [eclipsing, setEclipsing] = useState(false);
  const eclipseTimerRef = useRef<number | null>(null);
  const actionTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (eclipseTimerRef.current !== null) {
        window.clearTimeout(eclipseTimerRef.current);
      }
      if (actionTimerRef.current !== null) {
        window.clearTimeout(actionTimerRef.current);
      }
    };
  }, []);

  const handleStopOrResumeClick = () => {
    setEclipsing(true);
    if (eclipseTimerRef.current !== null) window.clearTimeout(eclipseTimerRef.current);
    eclipseTimerRef.current = window.setTimeout(() => setEclipsing(false), 540);
    if (isResumable) {
      onResumeWorkflow();
    } else {
      onStopWorkflow();
    }
  };
  const sess = status?.session_state;
  const rawState = sess?.state || (status?.review_in_progress ? 'REVIEWER_ACTIVE' : 'IDLE');
  const activeRole = sess?.active_role || (status?.review_in_progress ? 'reviewer' : 'user');
  const devCli = status?.developer?.cli || '-';
  const revCli = status?.reviewer?.cli || '-';
  const maxIter = Number(status?.project_config?.max_iterations ?? 0);
  const currIter = Number(status?.current_iteration ?? 0);
  const verdict = status?.latest_audit?.verdict || '';
  const testsRun = status?.latest_audit?.tests_run;

  const batonCli =
    activeRole === 'developer'
      ? `${devCli}${status?.developer?.model ? ` (${status.developer.model})` : ''}`
      : activeRole === 'reviewer'
        ? `${revCli}${status?.reviewer?.model ? ` (${status.reviewer.model})` : ''}`
        : 'User';

  const isFailed = rawState === 'ERROR' || rawState === 'INTERRUPTED' || rawState === 'CANCELLED';

  const stageOrder: Record<string, number> = {
    IDLE: 0,
    DEVELOPER_ACTIVE: 1,
    REVIEW_PENDING: 2,
    REVIEWER_ACTIVE: 2,
    CHANGES_REQUESTED: 4,
    NEEDS_USER_INPUT: 4,
    APPROVED: 4,
    PASSED: 4,
  };
  const progressIdx = stageOrder[rawState] ?? (status?.review_in_progress ? 2 : 0);

  const devState: StageState =
    rawState === 'DEVELOPER_ACTIVE'
      ? 'active'
      : progressIdx > 1
        ? 'done'
        : isFailed && activeRole === 'developer'
          ? 'error'
          : 'idle';

  const revState: StageState =
    rawState === 'REVIEW_PENDING' ||
    rawState === 'REVIEWER_ACTIVE' ||
    (status?.review_in_progress && rawState === 'IDLE')
      ? 'active'
      : progressIdx > 2
        ? 'done'
        : isFailed && activeRole === 'reviewer'
          ? 'error'
          : 'idle';

  const testsState: StageState = testsRun
    ? Number(testsRun.failed || 0) > 0 || Number(testsRun.exit_code ?? 0) !== 0
      ? 'warn'
      : 'done'
    : revState === 'active'
      ? 'active'
      : 'idle';

  const verdictState: StageState =
    verdict === 'approved' || rawState === 'APPROVED'
      ? 'done'
      : verdict === 'changes_requested' ||
          rawState === 'CHANGES_REQUESTED' ||
          verdict === 'needs_user_input'
        ? 'warn'
        : isFailed
          ? 'error'
          : 'idle';

  const stages: PipelineStageDef[] = [
    {
      id: 'developer',
      label: 'Developer',
      detail: devCli.toUpperCase(),
      state: devState,
      icon: <AnimatedCodeIcon size={14} />,
    },
    {
      id: 'reviewer',
      label: 'Reviewer',
      detail: rawState === 'REVIEW_PENDING' ? `${revCli.toUpperCase()} · handoff` : revCli.toUpperCase(),
      state: revState,
      icon: <AnimatedRadarIcon size={14} />,
    },
    {
      id: 'tests',
      label: 'Tests',
      detail: testsRun
        ? `${testsRun.passed ?? 0}/${testsRun.executed ?? 0} pass`
        : 'Awaiting run',
      state: testsState,
      icon: <AnimatedFlaskIcon size={14} />,
    },
    {
      id: 'verdict',
      label: 'Verdict',
      detail: isFailed ? rawState : verdict ? verdict.replace(/_/g, ' ') : 'Pending',
      state: verdictState,
      icon: <AnimatedVerdictIcon size={14} />,
    },
  ];

  const statePillClass =
    rawState === 'APPROVED' || rawState === 'PASSED'
      ? 'pill-ok'
      : rawState === 'CHANGES_REQUESTED' || rawState === 'NEEDS_USER_INPUT'
        ? 'pill-warn'
        : isFailed
          ? 'pill-err'
          : rawState !== 'IDLE' || status?.review_in_progress
            ? 'pill-primary'
            : 'pill-neutral';

  const isLiveRunning =
    rawState === 'DEVELOPER_ACTIVE' ||
    rawState === 'REVIEW_PENDING' ||
    rawState === 'REVIEWER_ACTIVE' ||
    Boolean(status?.review_in_progress);

  const isResumable =
    !isLiveRunning &&
    (rawState === 'INTERRUPTED' ||
      rawState === 'CANCELLED' ||
      rawState === 'ERROR' ||
      rawState === 'CHANGES_REQUESTED' ||
      rawState === 'NEEDS_USER_INPUT');

  const resumeTargetRole =
    activeRole === 'reviewer' ||
    sess?.interrupted_from === 'REVIEW_PENDING' ||
    sess?.interrupted_from === 'REVIEWER_ACTIVE'
      ? 'Reviewer'
      : 'Developer';

  const isActionVisible = isLiveRunning || isResumable;
  const [actionPhase, setActionPhase] = useState<'hidden' | 'entering' | 'visible' | 'leaving'>(() =>
    isActionVisible ? 'visible' : 'hidden'
  );

  useEffect(() => {
    if (actionTimerRef.current !== null) {
      window.clearTimeout(actionTimerRef.current);
      actionTimerRef.current = null;
    }
    if (isActionVisible) {
      setActionPhase((prev) => (prev === 'visible' ? 'visible' : 'entering'));
      actionTimerRef.current = window.setTimeout(() => {
        setActionPhase('visible');
      }, 480);
    } else {
      setActionPhase((prev) => {
        if (prev === 'hidden') return 'hidden';
        actionTimerRef.current = window.setTimeout(() => {
          setActionPhase('hidden');
        }, 320);
        return 'leaving';
      });
    }
  }, [isActionVisible]);

  const connectorActive = (idx: number): 'active' | 'done' | 'idle' => {
    const left = stages[idx].state;
    const right = stages[idx + 1].state;
    if (left === 'active' || right === 'active') return 'active';
    if (left === 'done' && (right === 'done' || right === 'warn')) return 'done';
    return 'idle';
  };

  return (
    <SpotlightCard
      className={`orch-card${isLiveRunning ? ' is-live' : ''}`}
      ariaLabel="Live orchestration pipeline"
    >
      <div className="orch-top">
        <div className="orch-telemetry">
          <span className={`pill ${statePillClass}`} id="stActivity">
            {isLiveRunning && <span className="status-dot active" />}
            {rawState}
          </span>
          <span className="telemetry-chip">
            Baton: <strong id="stBaton">{activeRole.toUpperCase()} · {batonCli}</strong>
          </span>
          <span className="telemetry-chip mono">
            Iter: <strong id="stIter">{currIter}</strong>/{maxIter === 0 ? '∞' : maxIter}
          </span>
          <span className="telemetry-chip" id="stTransport">
            Mode: <strong>{sess?.handoff_mode || 'sync'}</strong>
          </span>
        </div>

        {actionPhase !== 'hidden' && (
          <div className={`orch-actions is-${actionPhase}`}>
            <button
              type="button"
              id="btnStopWorkflow"
              className={`btn btn-sm btn-eclipse-shutdown${busyStop ? ' is-stopping' : ''}${eclipsing ? ' is-eclipsing' : ''}${isLiveRunning ? ' is-armed' : ''}${isResumable ? ' is-resumable' : ''}`}
              title={
                isResumable
                  ? `Resume ${resumeTargetRole} workflow from Iteration ${Math.max(1, currIter)} (a2a resume)`
                  : 'Stop active workflow & save resumable checkpoint (Shortcut: x / a2a stop)'
              }
              aria-keyshortcuts={isResumable ? undefined : 'x'}
              onClick={handleStopOrResumeClick}
              disabled={!status || busyStop}
            >
              {/* Gravitational wave & eclipse flash spilling onto cosmic background */}
              <span className="eclipse-grav-wave" aria-hidden="true" />
              <span className="eclipse-flash" aria-hidden="true" />

              {/* Thin red corona photon traveling smoothly along exact pill perimeter */}
              <span className="eclipse-perimeter-comet" aria-hidden="true" />

              {/* Clipped internal corona & sweep */}
              <span className="eclipse-clip" aria-hidden="true">
                <span className="eclipse-corona" />
                <span className="eclipse-sweep" />
              </span>

              {/* Miniature Black-Hole / Eclipse Collapse Core */}
              <span className="eclipse-icon-wrap" aria-hidden="true">
                <svg className="eclipse-collapse-svg" width="22" height="22" viewBox="0 0 28 28" fill="none">
                  <g className="eclipse-orbit-group eclipse-orbit-group-outer" transform="rotate(-24 14 14)">
                    <ellipse className="eclipse-ellipse-outer" cx="14" cy="14" rx="12.4" ry="4.2" />
                    <circle className="eclipse-particle-outer" r="1.25" />
                  </g>
                  <g className="eclipse-orbit-group eclipse-orbit-group-inner" transform="rotate(28 14 14)">
                    <ellipse className="eclipse-ellipse-inner" cx="14" cy="14" rx="9.2" ry="3.1" />
                    <circle className="eclipse-particle-inner" r="0.95" />
                  </g>
                  <circle className="eclipse-horizon-ring" cx="14" cy="14" r="6.8" />
                  {isResumable ? (
                    <g className="eclipse-resume-play">
                      <polygon points="11.6,9.8 18.4,14 11.6,18.2" fill="currentColor" />
                    </g>
                  ) : (
                    <g className="eclipse-stop-square">
                      <rect x="10.5" y="10.5" width="7" height="7" rx="1.4" fill="currentColor" />
                    </g>
                  )}
                </svg>
              </span>
              <span className="stop-label">
                {busyStop
                  ? isResumable
                    ? 'Resuming...'
                    : 'Stopping...'
                  : isResumable
                    ? `Resume ${resumeTargetRole}`
                    : 'Stop Workflow'}
              </span>
            </button>
          </div>
        )}
      </div>

      <div className="pipeline-4-rail">
        {stages.map((st, idx) => (
          <React.Fragment key={st.id}>
            <div className={`stage-node is-${st.state}`}>
              <div className="stage-marker" aria-hidden="true">
                {st.state === 'active' ? (
                  <Loader2 size={13} className="spin" />
                ) : st.state === 'done' ? (
                  <Check size={13} />
                ) : (
                  st.icon
                )}
              </div>
              <div className="stage-meta">
                <span className="stage-label">{st.label}</span>
                <span className="stage-detail mono">{st.detail}</span>
              </div>
            </div>

            {idx < stages.length - 1 && (
              <div
                className={`stage-connector is-${connectorActive(idx)}`}
                aria-hidden="true"
              >
                <span className="connector-track" />
                <span className="connector-pulse" />
                <span className="connector-spark" />
              </div>
            )}
          </React.Fragment>
        ))}
      </div>
    </SpotlightCard>
  );
};
