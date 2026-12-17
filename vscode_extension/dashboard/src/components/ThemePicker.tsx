import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, Palette } from 'lucide-react';
import { DASHBOARD_THEMES, getThemeById } from '../themes';
import type { ThemeId, ThemeSpec } from '../types';

interface ThemePickerProps {
  activeThemeId: ThemeId;
  onSelectTheme: (id: ThemeId) => void;
}

interface PopoverCoords {
  top: number;
  right: number;
  maxHeight: number;
}

export const ThemePicker: React.FC<ThemePickerProps> = ({ activeThemeId, onSelectTheme }) => {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<PopoverCoords>({ top: 56, right: 16, maxHeight: 380 });
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const active = getThemeById(activeThemeId);

  const updatePosition = useCallback(() => {
    const btn = triggerRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const vw = window.innerWidth || 1024;
    const vh = window.innerHeight || 768;
    const top = Math.min(rect.bottom + 6, Math.max(8, vh - 160));
    const right = Math.max(8, vw - rect.right);
    const maxHeight = Math.max(150, vh - top - 12);
    setCoords({ top, right, maxHeight });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
  }, [open, updatePosition]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return;
      }
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    const onReposition = () => updatePosition();
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', onReposition);
    window.addEventListener('scroll', onReposition, true);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('resize', onReposition);
      window.removeEventListener('scroll', onReposition, true);
    };
  }, [open, updatePosition]);

  const darkThemes = DASHBOARD_THEMES.filter((t) => t.dark);
  const lightThemes = DASHBOARD_THEMES.filter((t) => !t.dark);

  const renderGroup = (title: string, items: ThemeSpec[]) => (
    <div key={title}>
      <div className="theme-group-label">{title}</div>
      {items.map((theme) => {
        const isActive = theme.id === active.id;
        return (
          <button
            key={theme.id}
            type="button"
            role="option"
            aria-selected={isActive}
            data-theme-option={theme.id}
            className={`theme-option${isActive ? ' is-active' : ''}`}
            onClick={() => {
              onSelectTheme(theme.id);
              setOpen(false);
            }}
          >
            <span
              className="theme-mini-preview"
              aria-hidden="true"
              style={{
                background: theme.canvas,
                borderColor: theme.border,
              }}
            >
              <span className="theme-mini-bar" style={{ background: theme.surface }}>
                <span className="theme-mini-dot" style={{ background: theme.primary }} />
                <span className="theme-mini-dot" style={{ background: theme.secondary }} />
                <span className="theme-mini-dot" style={{ background: theme.success }} />
              </span>
            </span>

            <span className="theme-opt-info">
              <span className="theme-opt-title">
                <span>{theme.label}</span>
                {isActive && <Check size={13} style={{ color: 'var(--a2a-primary)' }} aria-hidden="true" />}
              </span>
              <span className="theme-opt-desc">{theme.tagline}</span>
            </span>
          </button>
        );
      })}
    </div>
  );

  const popoverNode = open ? (
    <div
      ref={popoverRef}
      id="themePopover"
      className="theme-popover"
      role="listbox"
      aria-label="Select dashboard theme"
      style={{
        position: 'fixed',
        top: `${coords.top}px`,
        right: `${coords.right}px`,
        maxHeight: `${coords.maxHeight}px`,
      }}
    >
      {darkThemes.length > 0 && renderGroup('Dark Editions', darkThemes)}
      {lightThemes.length > 0 && renderGroup('Light Editions', lightThemes)}
    </div>
  ) : null;

  return (
    <div className="theme-picker-anchor">
      <button
        ref={triggerRef}
        type="button"
        id="btnThemePicker"
        className="btn btn-secondary btn-sm theme-trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Theme: ${active.label}`}
        onClick={() => setOpen((prev) => !prev)}
      >
        <Palette size={13} aria-hidden="true" />
        <span className="swatch-dots" aria-hidden="true">
          <span className="swatch-dot" style={{ background: active.primary }} />
          <span className="swatch-dot" style={{ background: active.secondary }} />
        </span>
        <span>{active.label}</span>
        <ChevronDown size={13} aria-hidden="true" />
      </button>

      {popoverNode && typeof document !== 'undefined'
        ? createPortal(popoverNode, document.body)
        : popoverNode}
    </div>
  );
};
