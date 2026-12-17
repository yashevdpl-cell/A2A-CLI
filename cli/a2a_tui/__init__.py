"""Modular A2A Studio Textual/Rich TUI package with graceful plain fallback."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys


def textual_available() -> bool:
    """Return True when both Textual and Rich are importable."""
    return (
        importlib.util.find_spec("textual") is not None
        and importlib.util.find_spec("rich") is not None
    )


def launch_tui(
    workdir: Path,
    no_tui: bool = False,
    refresh_providers: bool = False,
) -> int:
    """Launch full-screen A2A Studio Textual app or graceful plain/Rich linear fallback."""
    from a2a_tui import backend

    root = Path(workdir).resolve()
    is_tty = getattr(sys.stdin, "isatty", lambda: False)() and getattr(
        sys.stdout, "isatty", lambda: False
    )()

    if no_tui or not is_tty or not textual_available():
        snap = backend.load_workspace_snapshot(root)
        catalogs = backend.discover_providers(settings=snap.settings, refresh=refresh_providers)
        if not no_tui and is_tty and not textual_available():
            print(
                "[A2A] Textual/Rich not installed; falling back to plain mode. "
                "Install with: pip install textual rich",
                file=sys.stderr,
            )
        print(backend.render_plain_summary(snap, catalogs=catalogs))
        return 0

    from a2a_tui.app import A2ATuiApp

    app = A2ATuiApp(workdir=root, refresh_providers_on_start=refresh_providers)
    app.run()
    return int(app.return_code or 0)
