import React, { useRef } from 'react';

interface SpotlightCardProps {
  children: React.ReactNode;
  className?: string;
  as?: 'section' | 'div' | 'header';
  ariaLabel?: string;
}

/**
 * Dual-layer Liquid Glass card with cursor-tracked radial spotlight AND specular rim glow.
 * Mutates only CSS custom properties directly on DOM so hover motion stays 60 FPS.
 */
export const SpotlightCard: React.FC<SpotlightCardProps> = ({
  children,
  className = '',
  as = 'section',
  ariaLabel,
}) => {
  const ref = useRef<HTMLElement>(null);

  const handleMouseMove = (e: React.MouseEvent<HTMLElement>) => {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    el.style.setProperty('--mouse-x', `${e.clientX - rect.left}px`);
    el.style.setProperty('--mouse-y', `${e.clientY - rect.top}px`);
  };

  const Tag = as;

  return (
    <Tag
      ref={ref as React.RefObject<never>}
      className={`card glass-card spotlight-card ${className}`.trim()}
      aria-label={ariaLabel}
      onMouseMove={handleMouseMove}
    >
      <div className="spotlight-border-glow" aria-hidden="true" />
      <div className="spotlight-overlay" aria-hidden="true" />
      <div className="spotlight-inner">{children}</div>
    </Tag>
  );
};
