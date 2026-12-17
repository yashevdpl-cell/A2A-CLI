"""Curated color palettes, semantic tokens, persistence, and ASCII fallbacks for A2A TUI."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


THEME_CATALOG: tuple[tuple[str, str, str, dict[str, Any]], ...] = (
    (
        "a2a-obsidian",
        "Obsidian Minimal",
        "Matte obsidian slate, soft zinc ink & muted silver-indigo",
        {
            "primary": "#A1A8B8",
            "secondary": "#8E96A8",
            "accent": "#C4C9D4",
            "foreground": "#E5E7EB",
            "background": "#0B0C0F",
            "surface": "#121419",
            "panel": "#181B22",
            "success": "#5EAB8B",
            "warning": "#C59F61",
            "error": "#C76B78",
            "dark": True,
            "border": "#242832",
            "muted": "#7A8190",
        },
    ),
    (
        "a2a-midnight",
        "Slate Mist",
        "Quiet charcoal-navy with muted steel blue & mist gray",
        {
            "primary": "#7EA3C4",
            "secondary": "#95A5BE",
            "accent": "#6E9A9E",
            "foreground": "#E2E8F0",
            "background": "#0B1018",
            "surface": "#111824",
            "panel": "#182130",
            "success": "#5DA88E",
            "warning": "#C7A468",
            "error": "#C97180",
            "dark": True,
            "border": "#232E40",
            "muted": "#77859C",
        },
    ),
    (
        "a2a-bordeaux",
        "Warm Stone",
        "Muted espresso-stone canvas with soft taupe & warm ivory",
        {
            "primary": "#B3929B",
            "secondary": "#C4ADB3",
            "accent": "#967B83",
            "foreground": "#ECE7E9",
            "background": "#120F10",
            "surface": "#191517",
            "panel": "#211C1E",
            "success": "#63A68B",
            "warning": "#C4A372",
            "error": "#C97582",
            "dark": True,
            "border": "#2E272A",
            "muted": "#918388",
        },
    ),
    (
        "a2a-violet",
        "Dusk Graphite",
        "Soft graphite void with muted lavender-slate & pale mist",
        {
            "primary": "#9E95BD",
            "secondary": "#B2ABC9",
            "accent": "#8597B3",
            "foreground": "#E6E8EE",
            "background": "#0D0E14",
            "surface": "#14161F",
            "panel": "#1B1E29",
            "success": "#5EA88D",
            "warning": "#C4A269",
            "error": "#C77180",
            "dark": True,
            "border": "#282C3A",
            "muted": "#82889B",
        },
    ),
    (
        "a2a-cyan",
        "Sage Slate",
        "Calm deep slate with muted eucalyptus sage & soft alabaster",
        {
            "primary": "#7BB0A8",
            "secondary": "#93B8B2",
            "accent": "#8CA3B8",
            "foreground": "#E4E9EC",
            "background": "#0B1214",
            "surface": "#111B1E",
            "panel": "#172428",
            "success": "#64AD91",
            "warning": "#C4A268",
            "error": "#C7727D",
            "dark": True,
            "border": "#233338",
            "muted": "#7A8C91",
        },
    ),
    (
        "a2a-titanium",
        "Brushed Titanium",
        "Pure monochrome charcoal, brushed titanium & porcelain ink",
        {
            "primary": "#A6ACB3",
            "secondary": "#C4C9CE",
            "accent": "#8A9098",
            "foreground": "#ECEEED",
            "background": "#0B0C0E",
            "surface": "#131518",
            "panel": "#1B1E22",
            "success": "#60A88A",
            "warning": "#C4A266",
            "error": "#C7717B",
            "dark": True,
            "border": "#282B30",
            "muted": "#868C94",
        },
    ),
    (
        "a2a-ice",
        "Nordic Fog",
        "Cool Nordic slate with soft glacier gray-blue & cloud ink",
        {
            "primary": "#8DA7BE",
            "secondary": "#A8BDD0",
            "accent": "#768FA6",
            "foreground": "#E8EDF2",
            "background": "#0C1117",
            "surface": "#131A22",
            "panel": "#1A232E",
            "success": "#5FA992",
            "warning": "#C6A46A",
            "error": "#C87382",
            "dark": True,
            "border": "#25313F",
            "muted": "#7C8B9C",
        },
    ),
    (
        "a2a-eclipse",
        "Starlight Minimal (Light)",
        "Low-glare warm alabaster canvas, crisp charcoal ink & muted bronze",
        {
            "primary": "#7A5E28",
            "secondary": "#5C6370",
            "accent": "#4F6478",
            "foreground": "#1D1F24",
            "background": "#F4F3EF",
            "surface": "#FAF9F6",
            "panel": "#ECEAE4",
            "success": "#2E7D5B",
            "warning": "#9B6E23",
            "error": "#B24552",
            "dark": False,
            "border": "#DCD9D0",
            "muted": "#6B6F78",
        },
    ),
)

DARK_THEME_NAME = "a2a-obsidian"
LIGHT_THEME_NAME = "a2a-eclipse"
_THEME_PREF_PATH = Path.home() / ".gemini" / "config" / ".a2a_tui_theme"
_CLI_THEME_PREF_PATH = Path.home() / ".gemini" / "config" / ".a2a_cli_theme"


def get_theme_meta(theme_id: str) -> dict[str, Any]:
    for tid, label, desc, spec in THEME_CATALOG:
        if tid == theme_id:
            return {"id": tid, "label": label, "description": desc, **spec}
    _, label, desc, spec = THEME_CATALOG[0]
    return {"id": DARK_THEME_NAME, "label": label, "description": desc, **spec}


def _load_theme_from(path: Path) -> str:
    try:
        if path.exists():
            val = path.read_text(encoding="utf-8").strip()
            if any(tid == val for tid, _, _, _ in THEME_CATALOG):
                return val
    except OSError:
        pass
    return DARK_THEME_NAME


def _save_theme_to(path: Path, theme_id: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(theme_id.strip() + "\n", encoding="utf-8")
    except OSError:
        pass


def load_saved_theme_id() -> str:
    return _load_theme_from(_THEME_PREF_PATH)


def save_theme_id(theme_id: str) -> None:
    _save_theme_to(_THEME_PREF_PATH, theme_id)


def load_saved_cli_theme_id() -> str:
    return _load_theme_from(_CLI_THEME_PREF_PATH)


def save_cli_theme_id(theme_id: str) -> None:
    _save_theme_to(_CLI_THEME_PREF_PATH, theme_id)


def is_ascii_only() -> bool:
    """Return True when ASCII symbols should be preferred over Unicode glyphs."""
    if os.environ.get("A2A_ASCII", "").strip().lower() in ("1", "true", "yes"):
        return True
    return os.environ.get("TERM", "").strip().lower() == "dumb"


def is_no_color() -> bool:
    """Honor standard NO_COLOR env var when set to a non-empty string."""
    return bool(os.environ.get("NO_COLOR", ""))


def is_anim_enabled() -> bool:
    """Return True when subtle terminal-compatible animations should run."""
    if is_no_color() or is_ascii_only():
        return False
    if os.environ.get("A2A_NO_ANIM", "").strip().lower() in ("1", "true", "yes"):
        return False
    if os.environ.get("CI", "").strip():
        return False
    return True


def sym(unicode_char: str, ascii_fallback: str) -> str:
    """Return ASCII fallback if A2A_ASCII or TERM=dumb, else narrow Unicode symbol."""
    return ascii_fallback if is_ascii_only() else unicode_char


def register_themes(app: Any) -> None:
    """Register all curated A2A Studio themes on a Textual App."""
    from textual.theme import Theme

    for tid, _, _, spec in THEME_CATALOG:
        theme = Theme(
            name=tid,
            primary=spec["primary"],
            secondary=spec["secondary"],
            accent=spec["accent"],
            foreground=spec["foreground"],
            background=spec["background"],
            surface=spec["surface"],
            panel=spec["panel"],
            success=spec["success"],
            warning=spec["warning"],
            error=spec["error"],
            dark=bool(spec["dark"]),
            variables={
                "border": spec["border"],
                "border-blurred": spec["border"],
                "text-muted": spec["muted"],
                "footer-background": spec["background"],
                "footer-key-foreground": spec["primary"],
                "footer-description-foreground": spec["foreground"],
                "block-cursor-background": spec["primary"],
                "block-cursor-foreground": spec["background"],
                "input-cursor-foreground": spec["primary"],
                "scrollbar": spec["border"],
                "scrollbar-hover": spec["primary"],
                "scrollbar-active": spec["accent"],
            },
        )
        app.register_theme(theme)


def status_badge(kind: str, text: str, theme_id: str | None = None) -> str:
    """Return Rich-markup badge combining symbol + semantic color (or plain text if NO_COLOR)."""
    icons = {
        "ok": sym("✓", "+"),
        "info": sym("▸", ">"),
        "warn": sym("!", "!"),
        "err": sym("✗", "x"),
        "wait": sym("◌", "..."),
        "muted": sym("·", "."),
    }
    meta = get_theme_meta(theme_id or DARK_THEME_NAME)
    colors = {
        "ok": meta["success"],
        "info": meta["primary"],
        "warn": meta["warning"],
        "err": meta["error"],
        "wait": meta["accent"],
        "muted": meta["muted"],
    }
    prefix = icons.get(kind, sym("·", "."))
    if is_no_color():
        return f"[{prefix} {text}]"
    color = colors.get(kind, meta["foreground"])
    return f"[bold {color}]{prefix} {text}[/]"


def pill(text: str, fg: str = "#11111b", bg: str = "#cba6f7") -> str:
    """Return a sleek high-contrast terminal pill chip (falls back to [text] under NO_COLOR)."""
    if is_no_color():
        return f"[{text}]"
    return f"[bold {fg} on {bg}] {text} [/]"


def render_test_bar(
    passed: int,
    failed: int,
    skipped: int = 0,
    executed: int = 0,
    width: int = 16,
    theme_id: str | None = None,
) -> str:
    """Render a compact horizontal stacked bar for passed/failed/skipped counts."""
    total = max(executed, passed + failed + skipped, 1)
    p_cells = round((passed / total) * width) if passed > 0 else 0
    f_cells = round((failed / total) * width) if failed > 0 else 0
    s_cells = round((skipped / total) * width) if skipped > 0 else 0
    used = p_cells + f_cells + s_cells
    if used > width:
        overflow = used - width
        if p_cells > overflow:
            p_cells -= overflow
        else:
            f_cells = max(0, f_cells - overflow)
    rem = max(0, width - (p_cells + f_cells + s_cells))
    pct = int((passed / total) * 100) if executed > 0 else 0

    if is_ascii_only() or is_no_color():
        return f"[{'#' * p_cells}{'X' * f_cells}{'-' * s_cells}{'.' * rem}] {pct}%"

    meta = get_theme_meta(theme_id or DARK_THEME_NAME)
    return (
        f"[{meta['success']}]{'█' * p_cells}[/]"
        f"[{meta['error']}]{'█' * f_cells}[/]"
        f"[{meta['warning']}]{'█' * s_cells}[/]"
        f"[{meta['border']}]{'░' * rem}[/] [bold]{pct}%[/]"
    )


def truncate_middle(text: str, max_len: int) -> str:
    """Keep filename/head+tail visible when compacting paths."""
    if len(text) <= max_len or max_len < 6:
        return text
    ell = "..." if is_ascii_only() else "…"
    keep = max_len - len(ell)
    head = max(2, keep // 2)
    tail = keep - head
    return f"{text[:head]}{ell}{text[-tail:]}"
