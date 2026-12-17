import React from 'react';
import { AlertCircle, CheckCircle2, X } from 'lucide-react';

interface ToastBannerProps {
  kind: 'ok' | 'err';
  text: string;
  onDismiss: () => void;
}

export const ToastBanner: React.FC<ToastBannerProps> = ({ kind, text, onDismiss }) => {
  return (
    <div id="msgBanner" role="status" aria-live="polite" className={`toast-banner ${kind}`}>
      <div className="toast-content">
        {kind === 'ok' ? (
          <CheckCircle2 size={15} style={{ color: 'var(--a2a-success)', flexShrink: 0 }} />
        ) : (
          <AlertCircle size={15} style={{ color: 'var(--a2a-error)', flexShrink: 0 }} />
        )}
        <span>{text}</span>
      </div>
      <button
        type="button"
        className="toast-close"
        aria-label="Dismiss notification"
        onClick={onDismiss}
      >
        <X size={14} />
      </button>
    </div>
  );
};
