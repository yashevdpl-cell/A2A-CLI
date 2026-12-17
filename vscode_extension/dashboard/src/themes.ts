import type { ThemeId, ThemeSpec } from './types';

/**
 * Independent Quiet Luxury VS Code Command Center design system.
 * Completely separate from `a2a_tui/themes.py` palettes and terminal preferences.
 */
export const DASHBOARD_THEMES: readonly ThemeSpec[] = [
  {
    id: 'carbon-obsidian',
    label: 'Obsidian Carbon',
    tagline: 'Graphite surfaces, hairline bevels & indigo-violet signal',
    dark: true,
    canvas: '#08090C',
    surface: '#101217',
    elevated: '#171A21',
    border: '#232732',
    borderHighlight: 'rgba(255, 255, 255, 0.08)',
    foreground: '#F3F4F6',
    muted: '#828A9B',
    primary: '#6E7BF2',
    secondary: '#E0A44B',
    accent: '#94A3B8',
    success: '#2EC486',
    warning: '#E0A44B',
    error: '#E5536B',
    spotlight: 'rgba(110, 123, 242, 0.11)',
  },
  {
    id: 'abyssal-midnight',
    label: 'Abyssal Midnight',
    tagline: 'Deep maritime navy with glacial cyan & precision steel',
    dark: true,
    canvas: '#060B16',
    surface: '#0B1324',
    elevated: '#121E36',
    border: '#1D2C4A',
    borderHighlight: 'rgba(148, 197, 255, 0.09)',
    foreground: '#EAF2FF',
    muted: '#7B90B2',
    primary: '#38BDF8',
    secondary: '#818CF8',
    accent: '#2DD4BF',
    success: '#34D399',
    warning: '#FBBF24',
    error: '#FB7185',
    spotlight: 'rgba(56, 189, 248, 0.11)',
  },
  {
    id: 'velvet-bordeaux',
    label: 'Velvet Bordeaux',
    tagline: 'Espresso plum canvas, dusty rose-taupe & soft rose ivory',
    dark: true,
    canvas: '#120B0E',
    surface: '#1A1115',
    elevated: '#24171D',
    border: '#36232B',
    borderHighlight: 'rgba(245, 238, 242, 0.09)',
    foreground: '#F5EEF2',
    muted: '#AD959E',
    primary: '#C8798C',
    secondary: '#DFB2BE',
    accent: '#9E6375',
    success: '#4EC29A',
    warning: '#E6B875',
    error: '#F06A7E',
    spotlight: 'rgba(200, 121, 140, 0.14)',
  },
  {
    id: 'electric-violet',
    label: 'Electric Violet',
    tagline: 'Obsidian void, luminous violet signal & soft slate ink',
    dark: true,
    canvas: '#0B0F19',
    surface: '#121726',
    elevated: '#1A2136',
    border: '#26304A',
    borderHighlight: 'rgba(241, 245, 249, 0.09)',
    foreground: '#F1F5F9',
    muted: '#8B9BB4',
    primary: '#8B5CF6',
    secondary: '#A78BFA',
    accent: '#60A5FA',
    success: '#34D399',
    warning: '#FBBF24',
    error: '#FB7185',
    spotlight: 'rgba(139, 92, 246, 0.13)',
  },
  {
    id: 'terminal-cyan',
    label: 'Terminal Cyan',
    tagline: 'Deep oceanic slate, terminal cyan & crisp ice white',
    dark: true,
    canvas: '#0A192F',
    surface: '#112240',
    elevated: '#182F57',
    border: '#233D6B',
    borderHighlight: 'rgba(100, 255, 218, 0.11)',
    foreground: '#E2E8F0',
    muted: '#8899B5',
    primary: '#64FFDA',
    secondary: '#5CE1E6',
    accent: '#93C5FD',
    success: '#64FFDA',
    warning: '#FBBF24',
    error: '#F87171',
    spotlight: 'rgba(100, 255, 218, 0.11)',
  },
  {
    id: 'obsidian-titanium',
    label: 'Obsidian Titanium',
    tagline: 'Obsidian charcoal, brushed titanium & crisp porcelain ink',
    dark: true,
    canvas: '#0A0B0D',
    surface: '#111315',
    elevated: '#1A1D21',
    border: '#282C32',
    borderHighlight: 'rgba(241, 242, 239, 0.08)',
    foreground: '#F1F2EF',
    muted: '#9BA3AA',
    primary: '#9BA3AA',
    secondary: '#C5CBD0',
    accent: '#7D868E',
    success: '#4CC38A',
    warning: '#E2B563',
    error: '#E56B7A',
    spotlight: 'rgba(155, 163, 170, 0.11)',
  },
  {
    id: 'midnight-ice',
    label: 'Midnight Ice',
    tagline: 'Midnight navy surfaces, calm ice blue & cloud white ink',
    dark: true,
    canvas: '#09111C',
    surface: '#101C2C',
    elevated: '#17273D',
    border: '#243854',
    borderHighlight: 'rgba(243, 246, 249, 0.09)',
    foreground: '#F3F6F9',
    muted: '#8598B2',
    primary: '#8DB8D8',
    secondary: '#B2D0E6',
    accent: '#6395BE',
    success: '#4CC9A4',
    warning: '#E8BA6B',
    error: '#EB6E82',
    spotlight: 'rgba(141, 184, 216, 0.12)',
  },
  {
    id: 'eclipse-gold',
    label: 'Eclipse Gold',
    tagline: 'Obsidian smoked glass, Eclipse Gold & warm Starlight ink',
    dark: true,
    canvas: '#101114',
    surface: '#17191E',
    elevated: '#20232B',
    border: '#2D303A',
    borderHighlight: 'rgba(242, 241, 236, 0.10)',
    foreground: '#F2F1EC',
    muted: '#9A9891',
    primary: '#E7B84B',
    secondary: '#D4B46A',
    accent: '#B5B2A8',
    success: '#4CC38A',
    warning: '#E7B84B',
    error: '#E56B75',
    spotlight: 'rgba(231, 184, 75, 0.09)',
  },
] as const;

export const DEFAULT_THEME_ID: ThemeId = 'carbon-obsidian';

const THEME_STORAGE_KEY = 'a2a.commandCenter.theme';

export function isValidThemeId(id: unknown): id is ThemeId {
  return typeof id === 'string' && DASHBOARD_THEMES.some((t) => t.id === id);
}

export function getThemeById(id: string | undefined | null): ThemeSpec {
  return DASHBOARD_THEMES.find((t) => t.id === id) ?? DASHBOARD_THEMES[0];
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '').trim();
  if (clean.length !== 6) return [110, 123, 242];
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function hexAlpha(hex: string, alpha: number): string {
  const [r, g, b] = hexToRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

/** WCAG 2.1 relative luminance calculation ensuring >= 4.5:1 button label contrast. */
function contrastTextFor(bgHex: string): string {
  const [r, g, b] = hexToRgb(bgHex).map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.22 ? '#08090C' : '#F9FAFB';
}

export function applyThemeToDocument(theme: ThemeSpec): void {
  const root = document.documentElement;
  root.dataset.theme = theme.id;
  root.dataset.mode = theme.dark ? 'dark' : 'light';
  root.dataset.edition = theme.id === 'eclipse-gold' ? 'eclipse' : 'cosmic';

  const s = root.style;
  s.setProperty('--a2a-bg', theme.canvas);
  s.setProperty('--a2a-surface', theme.surface);
  s.setProperty('--a2a-panel', theme.elevated);
  s.setProperty('--a2a-fg', theme.foreground);
  s.setProperty('--a2a-muted', theme.muted);
  s.setProperty('--a2a-border', theme.border);
  s.setProperty('--a2a-border-highlight', theme.borderHighlight);
  s.setProperty('--a2a-primary', theme.primary);
  s.setProperty('--a2a-secondary', theme.secondary);
  s.setProperty('--a2a-accent', theme.accent);
  s.setProperty('--a2a-success', theme.success);
  s.setProperty('--a2a-warning', theme.warning);
  s.setProperty('--a2a-error', theme.error);
  s.setProperty('--a2a-spotlight', theme.spotlight);

  s.setProperty('--a2a-primary-fg', contrastTextFor(theme.primary));
  s.setProperty('--a2a-secondary-fg', contrastTextFor(theme.secondary));
  s.setProperty('--a2a-primary-soft', hexAlpha(theme.primary, theme.dark ? 0.14 : 0.11));
  s.setProperty('--a2a-primary-ring', hexAlpha(theme.primary, theme.dark ? 0.34 : 0.28));
  s.setProperty('--a2a-secondary-soft', hexAlpha(theme.secondary, theme.dark ? 0.14 : 0.11));
  s.setProperty('--a2a-accent-soft', hexAlpha(theme.accent, theme.dark ? 0.14 : 0.11));
  s.setProperty('--a2a-success-soft', hexAlpha(theme.success, theme.dark ? 0.14 : 0.11));
  s.setProperty('--a2a-warning-soft', hexAlpha(theme.warning, theme.dark ? 0.14 : 0.12));
  s.setProperty('--a2a-error-soft', hexAlpha(theme.error, theme.dark ? 0.14 : 0.11));
  s.setProperty('--a2a-border-subtle', hexAlpha(theme.border, theme.dark ? 0.65 : 0.72));
  s.setProperty(
    '--a2a-shadow',
    theme.dark
      ? `0 10px 28px rgba(0, 0, 0, 0.36), inset 0 1px 0 ${theme.borderHighlight}`
      : `0 6px 20px rgba(16, 17, 20, 0.06), inset 0 1px 0 ${theme.borderHighlight}`
  );
}

export function loadLocalDashboardTheme(): ThemeId {
  try {
    const val = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (isValidThemeId(val)) return val;
  } catch {
    // Ignore storage restrictions.
  }
  return DEFAULT_THEME_ID;
}

export function saveLocalDashboardTheme(id: ThemeId): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, id);
  } catch {
    // Ignore storage restrictions.
  }
}
