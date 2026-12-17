import React from 'react';

interface IconProps {
  size?: number;
  className?: string;
}

export const AnimatedCodeIcon: React.FC<IconProps> = ({ size = 15, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={`anim-svg anim-code ${className}`.trim()}
    aria-hidden="true"
  >
    <path className="anim-bracket-left" d="M8 6L2 12L8 18" />
    <path className="anim-bracket-right" d="M16 18L22 12L16 6" />
    <line className="anim-code-slash" x1="14" y1="4" x2="10" y2="20" />
  </svg>
);

export const AnimatedShieldScanIcon: React.FC<IconProps> = ({ size = 15, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={`anim-svg anim-shield-scan ${className}`.trim()}
    aria-hidden="true"
  >
    <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    <line className="anim-scan-beam" x1="7" y1="9" x2="17" y2="9" strokeWidth="1.6" />
    <circle className="anim-shield-core" cx="12" cy="12" r="1.4" fill="currentColor" stroke="none" />
  </svg>
);

export const AnimatedRadarIcon: React.FC<IconProps> = ({ size = 14, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={`anim-svg anim-radar ${className}`.trim()}
    aria-hidden="true"
  >
    <circle className="anim-radar-ring" cx="12" cy="12" r="9.5" strokeOpacity="0.45" />
    <circle cx="12" cy="12" r="5.5" strokeOpacity="0.4" />
    <g className="anim-radar-sweep">
      <path d="M12 12L12 2.5A9.5 9.5 0 0 1 21.5 12Z" fill="currentColor" fillOpacity="0.22" stroke="none" />
      <line x1="12" y1="12" x2="12" y2="2.5" />
    </g>
    <circle cx="12" cy="12" r="1.8" fill="currentColor" stroke="none" />
  </svg>
);

export const AnimatedFlaskIcon: React.FC<IconProps> = ({ size = 14, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={`anim-svg anim-flask ${className}`.trim()}
    aria-hidden="true"
  >
    <path d="M9 3h6M10 3v5l-5.2 9.2A2 2 0 0 0 6.5 20h11a2 2 0 0 0 1.7-2.8L14 8V3" />
    <path d="M6.8 14.5h10.4" strokeOpacity="0.45" />
    <circle className="anim-bubble anim-b1" cx="10.5" cy="17.2" r="1" fill="currentColor" stroke="none" />
    <circle className="anim-bubble anim-b2" cx="13.5" cy="17.8" r="0.85" fill="currentColor" stroke="none" />
    <circle className="anim-bubble anim-b3" cx="12" cy="16.2" r="0.7" fill="currentColor" stroke="none" />
  </svg>
);

export const AnimatedVerdictIcon: React.FC<IconProps> = ({ size = 14, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={`anim-svg anim-verdict ${className}`.trim()}
    aria-hidden="true"
  >
    <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
    <path className="anim-verdict-check" d="M9 12.2l2.1 2.1L15.4 10" />
  </svg>
);

export const AnimatedAuditIcon: React.FC<IconProps> = ({ size = 15, className = '' }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={`anim-svg anim-audit ${className}`.trim()}
    aria-hidden="true"
  >
    <rect x="8" y="2" width="8" height="4" rx="1" />
    <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" />
    <path className="anim-audit-check" d="M9 14.2l2 2 4-4" />
  </svg>
);
