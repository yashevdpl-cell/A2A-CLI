import React, { useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  FileText,
  FlaskConical,
  ShieldCheck,
} from 'lucide-react';
import { AnimatedAuditIcon } from './AnimatedIcons';
import type { AuditIssue, LatestAudit } from '../types';
import { SpotlightCard } from './SpotlightCard';

interface AuditCenterProps {
  audit: LatestAudit | null;
  hasStatus: boolean;
  onOpenAudit: () => void;
}

function getVerdictBadge(verdict: string | undefined): { cls: string; label: string } {
  if (!verdict) return { cls: 'pill-neutral', label: 'None' };
  const v = verdict.toLowerCase();
  if (v === 'approved') return { cls: 'pill-ok', label: 'Approved' };
  if (v === 'needs_user_input') return { cls: 'pill-warn', label: 'Needs User Input' };
  if (v === 'changes_requested') return { cls: 'pill-warn', label: 'Changes Requested' };
  return { cls: 'pill-err', label: verdict.replace(/_/g, ' ') };
}

function getSeverityPillClass(sev: string): string {
  const s = sev.toLowerCase();
  if (s === 'critical' || s === 'high') return 'pill-err';
  if (s === 'medium') return 'pill-warn';
  return 'pill-neutral';
}

export const AuditCenter: React.FC<AuditCenterProps> = ({
  audit,
  hasStatus,
  onOpenAudit,
}) => {
  const [sevFilter, setSevFilter] = useState<string>('all');
  const [expandedIdx, setExpandedIdx] = useState<number | null>(null);

  const badge = getVerdictBadge(audit?.verdict);
  const issues: AuditIssue[] = audit?.issues || [];
  const counts = issues.reduce(
    (acc, item) => {
      const s = String(item.severity || 'medium').toLowerCase();
      acc[s] = (acc[s] || 0) + 1;
      return acc;
    },
    {} as Record<string, number>
  );

  const visibleIssues =
    sevFilter === 'all'
      ? issues
      : issues.filter((i) => String(i.severity || 'medium').toLowerCase() === sevFilter);

  const tr = audit?.tests_run;
  const executed = Number(tr?.executed || 0);
  const passed = Number(tr?.passed || 0);
  const failed = Number(tr?.failed || 0);
  const skipped = Number(tr?.skipped || 0);
  const totalDenominator = Math.max(executed, passed + failed + skipped, 1);
  const passPct = executed > 0 ? Math.round((passed / totalDenominator) * 100) : 0;

  return (
    <SpotlightCard className="bento-scroll-card" ariaLabel="Review and audit center">
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon reviewer" aria-hidden="true">
            <AnimatedAuditIcon size={15} />
          </div>
          <div>
            <h2 className="card-title">Review & Audit Center</h2>
            <div className="card-subtitle">
              {audit
                ? `${audit.issue_count ?? issues.length} finding(s) recorded`
                : 'Awaiting first review cycle'}
            </div>
          </div>
        </div>

        <div className="card-badges">
          <span id="auditVerdictPill" className={`pill ${badge.cls}`}>
            {badge.label}
          </span>
          {audit && (
            <button type="button" id="btnOpenAudit" className="btn btn-secondary btn-sm" onClick={onOpenAudit}>
              <FileText size={12} aria-hidden="true" />
              <span>View audit.md</span>
            </button>
          )}
        </div>
      </div>

      <div className="bento-scroll-body">
        {!hasStatus ? (
          <div className="empty-state">
            <FlaskConical size={20} aria-hidden="true" />
            <div>Loading workspace telemetry from VS Code bridge...</div>
          </div>
        ) : !audit ? (
          <div className="empty-state" id="auditSummary">
            <ShieldCheck className="empty-shield-icon" size={24} aria-hidden="true" />
            <div>No audit report recorded in this workspace yet.</div>
            <div className="card-subtitle">
              Start coding with Start Dev above — the Reviewer runs automatically after each turn.
            </div>
          </div>
        ) : (
          <>
            <p id="auditSummary" className="audit-summary-text">
              {audit.summary || 'Audit completed.'}
            </p>

            {tr && (
              <div className="test-meter-box" id="auditTests">
                <div className="test-meter-top">
                  <span className="mono">
                    <FlaskConical size={12} style={{ verticalAlign: '-2px', marginRight: 5 }} />
                    {tr.command || 'Test Runner'}{' '}
                    <span className={`pill ${tr.exit_code === 0 ? 'pill-ok' : 'pill-err'}`}>
                      exit {tr.exit_code ?? '-'}
                    </span>
                  </span>
                  <span className="mono">
                    <strong>{passed}</strong>/{executed} passed
                    {failed > 0 ? ` · ${failed} failed` : ''}
                    {skipped > 0 ? ` · ${skipped} skipped` : ''} ({passPct}%)
                  </span>
                </div>
                <div className="progress-track" aria-label={`Tests passed ${passPct}%`}>
                  {passed > 0 && (
                    <div
                      className="progress-seg pass"
                      style={{ width: `${(passed / totalDenominator) * 100}%` }}
                    />
                  )}
                  {failed > 0 && (
                    <div
                      className="progress-seg fail"
                      style={{ width: `${(failed / totalDenominator) * 100}%` }}
                    />
                  )}
                  {skipped > 0 && (
                    <div
                      className="progress-seg skip"
                      style={{ width: `${(skipped / totalDenominator) * 100}%` }}
                    />
                  )}
                </div>
              </div>
            )}

            {issues.length > 0 && (
              <div className="severity-bar" role="group" aria-label="Filter findings by severity">
                <button
                  type="button"
                  className={`sev-chip${sevFilter === 'all' ? ' is-selected' : ''}`}
                  onClick={() => setSevFilter('all')}
                >
                  All ({issues.length})
                </button>
                {(['critical', 'high', 'medium', 'low'] as const).map((s) =>
                  counts[s] ? (
                    <button
                      key={s}
                      type="button"
                      className={`sev-chip${sevFilter === s ? ' is-selected' : ''}`}
                      onClick={() => setSevFilter(s)}
                    >
                      {s.toUpperCase()} ({counts[s]})
                    </button>
                  ) : null
                )}
              </div>
            )}

            <div id="auditIssues" className="issues-list">
              {visibleIssues.map((iss, idx) => {
                const sev = String(iss.severity || 'medium').toLowerCase();
                const loc = `${iss.file || 'unknown'}${iss.line != null ? `:${iss.line}` : ''}`;
                const isOpen = expandedIdx === idx;
                return (
                  <div key={`${loc}-${idx}`} className={`issue-card ${sev}`}>
                    <button
                      type="button"
                      className="issue-header"
                      aria-expanded={isOpen}
                      onClick={() => setExpandedIdx(isOpen ? null : idx)}
                    >
                      <div className="issue-main">
                        <span className={`pill ${getSeverityPillClass(sev)}`}>
                          {sev.toUpperCase()}
                        </span>
                        <span className="mono card-subtitle">{loc}</span>
                        <span className="issue-desc-preview">{iss.description || ''}</span>
                      </div>
                      {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </button>

                    {isOpen && (
                      <div className="issue-details">
                        <div style={{ marginTop: 8 }}>{iss.description || 'No description.'}</div>
                        {iss.suggested_fix && (
                          <div className="issue-fix-box">
                            <strong>Suggested Fix:</strong> {iss.suggested_fix}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </>
        )}
      </div>
    </SpotlightCard>
  );
};
