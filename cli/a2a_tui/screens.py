"""Interactive modal screens and Command Palette provider for A2A TUI."""

from __future__ import annotations

from typing import Any

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.command import Hit, Hits, Provider
from textual.containers import HorizontalGroup, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, OptionList, Select, Static
from textual.widgets.option_list import Option

import coordinator
import providers
from a2a_tui.themes import THEME_CATALOG, truncate_middle


def _cli_select_options(catalogs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    opts: list[tuple[str, str]] = []
    for c in catalogs:
        if not c.get("installed"):
            continue
        pid = str(c.get("id") or "")
        name = str(c.get("display_name") or pid)
        if c.get("authenticated") is False:
            tag = "AUTH ERR"
        else:
            cnt = len(c.get("models") or [])
            tag = f"OK, {cnt} models" if cnt else "OK"
        opts.append((f"{name} ({pid}) [{tag}]", pid))
    if not opts:
        opts.append(("No supported CLIs found on PATH", ""))
    return opts


def _effort_options_for(status: dict[str, Any] | None, cli_id: str) -> tuple[bool, list[tuple[str, str]]]:
    try:
        adapter = providers.get_adapter(cli_id)
        supports = bool(adapter.supports_reasoning_effort)
        defaults = list(adapter.default_efforts)
    except ValueError:
        supports = False
        defaults = []
    efforts = list((status or {}).get("supported_efforts") or defaults)
    if not supports:
        return False, [("Not supported (default)", "")]
    opts: list[tuple[str, str]] = [("Default (CLI choice)", "")]
    for e in efforts:
        opts.append((str(e), str(e)))
    return True, opts


class ConfirmActionModal(ModalScreen[bool]):
    """Safety confirmation dialog defaulting to Cancel (No) to prevent accidental destructive actions."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", priority=True),
        Binding("n", "cancel", "No"),
        Binding("y", "confirm", "Yes"),
    ]

    def __init__(self, title: str, message: str, confirm_label: str = "Confirm") -> None:
        super().__init__()
        self._title = title
        self._message = message
        self._confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-dialog"):
            yield Static(self._title, classes="modal-title")
            yield Static(self._message, classes="modal-subtitle")
            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Cancel [Esc]", id="confirm-no")
                yield Button(f"{self._confirm_label} [y]", id="confirm-yes", variant="error")

    def on_mount(self) -> None:
        self.query_one("#confirm-no", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_confirm(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#confirm-yes")
    def _yes(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#confirm-no")
    def _no(self) -> None:
        self.dismiss(False)


class RolePickerModal(ModalScreen[dict[str, str] | None]):
    """Configure Developer or Reviewer CLI, dynamic model catalog, manual override, and effort."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(
        self,
        role: str,
        current_cfg: dict[str, str],
        catalogs: list[dict[str, Any]],
    ) -> None:
        super().__init__()
        self.role = role
        self.current_cfg = dict(current_cfg)
        self.catalogs = list(catalogs)
        self._by_id = {str(c.get("id")): c for c in self.catalogs}
        self._selected_cli = str(current_cfg.get("cli") or (next(iter(self._by_id), "agy")))
        if self._selected_cli not in self._by_id and self._by_id:
            self._selected_cli = next(iter(self._by_id))
        self._selected_model = str(current_cfg.get("model") or "")

    def compose(self) -> ComposeResult:
        cli_opts = _cli_select_options(self.catalogs)
        valid_ids = {v for _, v in cli_opts}
        if self._selected_cli not in valid_ids:
            self._selected_cli = cli_opts[0][1]
        status = self._by_id.get(self._selected_cli)
        supports_eff, eff_opts = _effort_options_for(status, self._selected_cli)
        curr_eff = str(self.current_cfg.get("reasoning_effort") or "")
        if curr_eff not in {v for _, v in eff_opts}:
            curr_eff = ""

        with Vertical(classes="modal-dialog"):
            yield Static(f"Configure {self.role.title()} CLI & Model", classes="modal-title")
            yield Static(
                "Pick CLI -> choose confirmed model or enter manual ID -> validate before save.",
                classes="modal-subtitle",
            )

            yield Static("1. CLI Provider", classes="modal-field-label")
            yield Select(cli_opts, value=self._selected_cli, allow_blank=False, id="picker-cli")
            yield Static("", id="picker-cli-meta", classes="modal-subtitle")

            yield Static("2. Accessible Models (type to filter)", classes="modal-field-label")
            yield Input(placeholder="Filter models or leave empty...", id="picker-model-filter")
            yield OptionList(id="picker-model-list")

            yield Static("3. Manual Model ID (optional override)", classes="modal-field-label")
            yield Input(
                value=self._selected_model,
                placeholder="Exact model ID or blank to use selection above",
                id="picker-manual-model",
            )
            yield Checkbox(
                "Allow custom/manual model ID even when catalog exists",
                value=False,
                id="picker-allow-manual",
            )

            yield Static("4. Reasoning Effort", classes="modal-field-label")
            yield Select(
                eff_opts,
                value=curr_eff,
                allow_blank=False,
                disabled=not supports_eff,
                id="picker-effort",
            )
            yield Static("", id="picker-error", classes="error-text")

            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Cancel [Esc]", id="picker-cancel")
                yield Button("Save Selection", id="picker-save", variant="primary")

    def on_mount(self) -> None:
        self._refresh_provider_details(preserve_model=True)
        self.query_one("#picker-cli", Select).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#picker-cancel")
    def _on_cancel(self) -> None:
        self.dismiss(None)

    @on(Select.Changed, "#picker-cli")
    def _on_cli_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value:
            self._selected_cli = event.value
            self._selected_model = ""
            self.query_one("#picker-manual-model", Input).value = ""
            self.query_one("#picker-model-filter", Input).value = ""
            self._refresh_provider_details(preserve_model=False)

    @on(Input.Changed, "#picker-model-filter")
    def _on_filter_changed(self, event: Input.Changed) -> None:
        self._populate_model_list(query=event.value)

    @on(OptionList.OptionSelected, "#picker-model-list")
    def _on_model_picked(self, event: OptionList.OptionSelected) -> None:
        opt_id = event.option.id
        model_id = "" if opt_id in (None, "__default__") else str(opt_id)
        self._selected_model = model_id
        self.query_one("#picker-manual-model", Input).value = model_id
        self.query_one("#picker-error", Static).update("")

    def _refresh_provider_details(self, preserve_model: bool) -> None:
        status = self._by_id.get(self._selected_cli) or {}
        installed = bool(status.get("installed"))
        auth_val = status.get("authenticated")
        auth_detail = str(status.get("auth_detail") or "")
        exe = str(status.get("executable") or "not found")
        disc_err = str(status.get("discovery_error") or "")
        meta = f"Path: {truncate_middle(exe, 54)} | Auth: {auth_detail or ('OK' if auth_val is True else 'Unknown')}"
        if not installed:
            meta = f"Not installed on PATH ({disc_err or 'install binary or set custom provider'})."
        elif disc_err:
            meta += f" | Note: {truncate_middle(disc_err, 42)}"
        self.query_one("#picker-cli-meta", Static).update(meta)

        self._populate_model_list(query="")
        supports_eff, eff_opts = _effort_options_for(status, self._selected_cli)
        eff_sel = self.query_one("#picker-effort", Select)
        eff_sel.set_options(eff_opts)
        eff_sel.disabled = not supports_eff
        curr_eff = str(self.current_cfg.get("reasoning_effort") or "") if preserve_model else ""
        if curr_eff not in {v for _, v in eff_opts}:
            curr_eff = ""
        eff_sel.value = curr_eff

    def _populate_model_list(self, query: str) -> None:
        opt_list = self.query_one("#picker-model-list", OptionList)
        opt_list.clear_options()
        status = self._by_id.get(self._selected_cli) or {}
        models = status.get("models") or []
        q = query.strip().lower()

        opt_list.add_option(Option("Default / Auto (use CLI default model)", id="__default__"))
        highlight_idx = 0
        row_idx = 1
        for m in models:
            mid = str(m.get("id") or "")
            lbl = str(m.get("label") or mid)
            effs = m.get("reasoning_efforts") or []
            if q and q not in mid.lower() and q not in lbl.lower():
                continue
            eff_hint = f" [{', '.join(effs)}]" if effs else ""
            text = f"{lbl} ({mid}){eff_hint}" if lbl != mid else f"{mid}{eff_hint}"
            opt_list.add_option(Option(text, id=mid))
            if self._selected_model and mid == self._selected_model:
                highlight_idx = row_idx
            row_idx += 1
        if opt_list.option_count > 0:
            opt_list.highlighted = min(highlight_idx, opt_list.option_count - 1)

    @on(Button.Pressed, "#picker-save")
    def _on_save(self) -> None:
        manual = self.query_one("#picker-manual-model", Input).value.strip()
        allow_manual = bool(self.query_one("#picker-allow-manual", Checkbox).value)
        chosen_model = manual if manual else self._selected_model
        eff_sel = self.query_one("#picker-effort", Select)
        chosen_effort = "" if eff_sel.disabled or not isinstance(eff_sel.value, str) else eff_sel.value

        status = self._by_id.get(self._selected_cli)
        ok, msg, probed = providers.validate_role_selection(
            self._selected_cli,
            model=chosen_model,
            reasoning_effort=chosen_effort,
            executable=str((status or {}).get("executable") or ""),
            provider_status=status,
            allow_manual_when_discovered=allow_manual,
        )
        if not ok:
            self.query_one("#picker-error", Static).update(f"Error: {msg}")
            return
        self.dismiss(
            {
                "cli": self._selected_cli,
                "executable": str(probed.get("executable") or ""),
                "model": chosen_model,
                "reasoning_effort": chosen_effort,
                "allow_manual": "1" if allow_manual else "",
            }
        )


class SetupWizardScreen(ModalScreen[dict[str, Any] | None]):
    """Two-step interactive wizard to configure both Developer & Reviewer CLIs + models."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(
        self,
        settings: dict[str, dict[str, str]],
        catalogs: list[dict[str, Any]],
    ) -> None:
        super().__init__()
        self.settings = {
            "developer": dict(settings.get("developer") or {}),
            "reviewer": dict(settings.get("reviewer") or {}),
        }
        self.catalogs = list(catalogs)
        self._by_id = {str(c.get("id")): c for c in self.catalogs}
        self._step = 1  # 1 = Developer, 2 = Reviewer

    def compose(self) -> ComposeResult:
        cli_opts = _cli_select_options(self.catalogs)
        init_cli = str(self.settings["developer"].get("cli") or "")
        valid_ids = {v for _, v in cli_opts}
        if init_cli not in valid_ids:
            init_cli = cli_opts[0][1]
        with Vertical(classes="modal-dialog"):
            yield Static("A2A Multi-CLI Setup Wizard", id="wiz-title", classes="modal-title")
            yield Static(
                "Configure Developer and Reviewer independently. Only confirmed accessible CLIs/models validate cleanly.",
                id="wiz-subtitle",
                classes="modal-subtitle",
            )
            yield Static("Step 1 of 2: Developer Role", id="wiz-step-banner", classes="modal-field-label")

            yield Static("CLI Provider", classes="modal-field-label")
            yield Select(cli_opts, value=init_cli, allow_blank=False, id="wiz-cli")
            yield Static("", id="wiz-cli-info", classes="modal-subtitle")

            yield Static("Model (select from catalog or leave blank for Auto/Default)", classes="modal-field-label")
            yield Select([("Default / Auto", "")], value="", allow_blank=False, id="wiz-model")
            yield Input(placeholder="Optional manual model override (blank uses dropdown)", id="wiz-manual-model")

            yield Static("Reasoning Effort", classes="modal-field-label")
            yield Select([("Default", "")], value="", allow_blank=False, id="wiz-effort")
            yield Checkbox("Enable global A2A immediately after saving", value=True, id="wiz-enable-a2a")
            yield Static("", id="wiz-error", classes="error-text")

            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Cancel [Esc]", id="wiz-cancel")
                yield Button("Back", id="wiz-back", disabled=True)
                yield Button("Next: Reviewer ->", id="wiz-next", variant="primary")

    def on_mount(self) -> None:
        self._load_step(1)
        self.query_one("#wiz-cli", Select).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#wiz-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#wiz-back")
    def _back(self) -> None:
        if self._step == 2:
            self._load_step(1)

    @on(Select.Changed, "#wiz-cli")
    def _cli_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value:
            self._sync_cli_controls(event.value, current_model="", current_effort="")

    @on(Button.Pressed, "#wiz-next")
    def _next_or_save(self) -> None:
        role = "developer" if self._step == 1 else "reviewer"
        cli_id = str(self.query_one("#wiz-cli", Select).value or "")
        manual = self.query_one("#wiz-manual-model", Input).value.strip()
        drop_model = str(self.query_one("#wiz-model", Select).value or "")
        model = manual or drop_model
        eff_sel = self.query_one("#wiz-effort", Select)
        effort = "" if eff_sel.disabled or not isinstance(eff_sel.value, str) else eff_sel.value

        status = self._by_id.get(cli_id)
        ok, msg, probed = providers.validate_role_selection(
            cli_id,
            model=model,
            reasoning_effort=effort,
            executable=str((status or {}).get("executable") or ""),
            provider_status=status,
            allow_manual_when_discovered=bool(manual),
        )
        if not ok:
            self.query_one("#wiz-error", Static).update(f"Error: {msg}")
            return

        self.settings[role] = {
            "cli": cli_id,
            "executable": str(probed.get("executable") or ""),
            "model": model,
            "reasoning_effort": effort,
            "allow_manual": "1" if manual else "",
        }
        if self._step == 1:
            self._load_step(2)
            return

        enable = bool(self.query_one("#wiz-enable-a2a", Checkbox).value)
        self.dismiss({"developer": self.settings["developer"], "reviewer": self.settings["reviewer"], "enable": enable})

    def _load_step(self, step: int) -> None:
        self._step = step
        role = "developer" if step == 1 else "reviewer"
        cfg = self.settings[role]
        banner = "Step 1 of 2: Developer Role (writes code only)" if step == 1 else "Step 2 of 2: Reviewer Role (reviews + runs tests)"
        self.query_one("#wiz-step-banner", Static).update(banner)
        self.query_one("#wiz-error", Static).update("")
        self.query_one("#wiz-back", Button).disabled = (step == 1)
        self.query_one("#wiz-next", Button).label = "Next: Reviewer ->" if step == 1 else "Save & Apply"

        cli_opts = _cli_select_options(self.catalogs)
        valid_ids = {v for _, v in cli_opts}
        cli_id = str(cfg.get("cli") or "")
        if cli_id not in valid_ids:
            cli_id = cli_opts[0][1]
        cli_sel = self.query_one("#wiz-cli", Select)
        cli_sel.value = cli_id
        self._sync_cli_controls(
            cli_id,
            current_model=str(cfg.get("model") or ""),
            current_effort=str(cfg.get("reasoning_effort") or ""),
        )

    def _sync_cli_controls(self, cli_id: str, current_model: str, current_effort: str) -> None:
        status = self._by_id.get(cli_id) or {}
        installed = bool(status.get("installed"))
        auth = status.get("auth_detail") or ("OK" if status.get("authenticated") is True else "Unknown")
        self.query_one("#wiz-cli-info", Static).update(
            f"Installed: {'Yes' if installed else 'No'} | Auth: {auth}"
        )

        model_opts: list[tuple[str, str]] = [("Default / Auto", "")]
        seen_ids = {""}
        for m in status.get("models") or []:
            mid = str(m.get("id") or "")
            if not mid or mid in seen_ids:
                continue
            seen_ids.add(mid)
            lbl = str(m.get("label") or mid)
            model_opts.append((f"{lbl} ({mid})" if lbl != mid else mid, mid))

        model_sel = self.query_one("#wiz-model", Select)
        model_sel.set_options(model_opts)
        if current_model in seen_ids:
            model_sel.value = current_model
            self.query_one("#wiz-manual-model", Input).value = ""
        else:
            model_sel.value = ""
            self.query_one("#wiz-manual-model", Input).value = current_model

        supports_eff, eff_opts = _effort_options_for(status, cli_id)
        eff_sel = self.query_one("#wiz-effort", Select)
        eff_sel.set_options(eff_opts)
        eff_sel.disabled = not supports_eff
        eff_sel.value = current_effort if current_effort in {v for _, v in eff_opts} else ""


class PromptLaunchModal(ModalScreen[dict[str, Any] | None]):
    """Start interactive `a2a dev` or background headless coordinator run."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, has_existing_req: bool, default_max_iter: int, default_timeout: int) -> None:
        super().__init__()
        self._has_req = has_existing_req
        self._default_max_iter = default_max_iter
        self._default_timeout = default_timeout

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-dialog"):
            yield Static("Start A2A Workflow", classes="modal-title")
            yield Static(
                "Run interactively (suspends TUI for Developer CLI TUI) or Headless inside live background worker.",
                classes="modal-subtitle",
            )
            yield Static("Prompt / Task Description", classes="modal-field-label")
            yield Input(
                placeholder="e.g. Build REST API with JWT login (leave empty for interactive session)"
                if not self._has_req
                else "Leave empty to use existing .workflow/requirement.md",
                id="launch-prompt",
            )
            yield Static("Execution Mode", classes="modal-field-label")
            yield Select(
                [
                    ("Headless Coordinator (runs live inside TUI worker)", "headless"),
                    ("Interactive Native CLI (hands terminal to Developer CLI)", "interactive"),
                ],
                value="headless",
                allow_blank=False,
                id="launch-mode",
            )
            yield Static("Max Iterations (0 = dynamic unlimited)", classes="modal-field-label")
            yield Input(value=str(self._default_max_iter), id="launch-max-iter")
            yield Static("Timeout (seconds, 1..3600)", classes="modal-field-label")
            yield Input(value=str(self._default_timeout), id="launch-timeout")
            yield Static("", id="launch-error", classes="error-text")

            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Cancel [Esc]", id="launch-cancel")
                yield Button("Launch", id="launch-go", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#launch-prompt", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#launch-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#launch-go")
    def _submit(self) -> None:
        prompt = self.query_one("#launch-prompt", Input).value.strip()
        mode = str(self.query_one("#launch-mode", Select).value or "headless")
        raw_max = self.query_one("#launch-max-iter", Input).value.strip()
        raw_to = self.query_one("#launch-timeout", Input).value.strip()

        try:
            max_iter = coordinator.parse_config_value("max_iterations", raw_max)
            timeout_val = coordinator.parse_config_value("timeout", raw_to)
        except ValueError as exc:
            self.query_one("#launch-error", Static).update(f"Error: {exc}")
            return

        if mode == "headless" and not prompt and not self._has_req:
            self.query_one("#launch-error", Static).update(
                "Error: Headless mode needs a prompt or existing .workflow/requirement.md."
            )
            return

        self.dismiss(
            {
                "mode": mode,
                "prompt": prompt,
                "max_iterations": int(max_iter),
                "timeout": int(timeout_val),
            }
        )


class ConfigEditModal(ModalScreen[tuple[str, str] | None]):
    """Validated editor for a single .workflow/config.json key with smart controls."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, key: str, current_value: Any) -> None:
        super().__init__()
        self._key = key
        self._current = current_value

    def compose(self) -> ComposeResult:
        hints = {
            "max_iterations": "Enter 0 for dynamic unlimited iterations, or an integer >= 1 (e.g. 5).",
            "timeout": "Enter CLI timeout in seconds (1 to 3600).",
            "block_on_severities": "Comma-separated severities from: critical, high, medium, low.",
            "preflight_checks": "Enable or disable 0-quota Python/JSON syntax preflight.",
            "diff_scoped": "Scope re-review prompts to recent file changes.",
            "reviewer_profile": "Choose audit focus: default, qa, security, or performance.",
            "test_command": "Host shell test command verified before approval (leave blank to skip).",
        }
        with Vertical(classes="modal-dialog"):
            yield Static(f"Edit Project Config: {self._key}", classes="modal-title")
            yield Static(hints.get(self._key, "Validated immediately against coordinator config rules."), classes="modal-subtitle")
            if self._key in ("preflight_checks", "diff_scoped"):
                yield Select(
                    [("true (Enabled)", "true"), ("false (Disabled)", "false")],
                    value="true" if bool(self._current) else "false",
                    allow_blank=False,
                    id="cfg-edit-select",
                )
            elif self._key == "reviewer_profile":
                curr_p = str(self._current or "default").lower()
                if curr_p not in ("default", "qa", "security", "performance"):
                    curr_p = "default"
                yield Select(
                    [
                        ("default (Balanced practical)", "default"),
                        ("qa (Edge cases & test coverage)", "qa"),
                        ("security (Auth, injection & boundaries)", "security"),
                        ("performance (Complexity & resource leaks)", "performance"),
                    ],
                    value=curr_p,
                    allow_blank=False,
                    id="cfg-edit-select",
                )
            elif self._key == "block_on_severities":
                val_str = (
                    ",".join(self._current)
                    if isinstance(self._current, list)
                    else str(self._current)
                )
                active_sevs = {s.strip().lower() for s in val_str.split(",") if s.strip()}
                with HorizontalGroup(classes="sev-chip-bar"):
                    for sev in ("critical", "high", "medium", "low"):
                        yield Button(
                            sev.capitalize(),
                            id=f"cfg-sev-{sev}",
                            classes="sev-chip-btn",
                            variant="primary" if sev in active_sevs else "default",
                        )
                yield Input(value=val_str, id="cfg-edit-input")
            else:
                val_str = (
                    ",".join(self._current)
                    if isinstance(self._current, list)
                    else str(self._current)
                )
                yield Input(value=val_str, id="cfg-edit-input")
            yield Static("", id="cfg-edit-error", classes="error-text")
            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Cancel [Esc]", id="cfg-edit-cancel")
                yield Button("Save", id="cfg-edit-save", variant="primary")

    def on_mount(self) -> None:
        if self._key in ("preflight_checks", "diff_scoped", "reviewer_profile"):
            self.query_one("#cfg-edit-select", Select).focus()
        else:
            self.query_one("#cfg-edit-input", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#cfg-edit-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#cfg-edit-save")
    def _save(self) -> None:
        if self._key in ("preflight_checks", "diff_scoped", "reviewer_profile"):
            raw = str(self.query_one("#cfg-edit-select", Select).value or "")
        else:
            raw = self.query_one("#cfg-edit-input", Input).value
        try:
            coordinator.parse_config_value(self._key, raw)
        except ValueError as exc:
            self.query_one("#cfg-edit-error", Static).update(f"Error: {exc}")
            return
        self.dismiss((self._key, raw))

    @on(Button.Pressed, ".sev-chip-btn")
    def _toggle_sev_chip(self, event: Button.Pressed) -> None:
        btn_id = str(event.button.id or "")
        if not btn_id.startswith("cfg-sev-"):
            return
        sev = btn_id[len("cfg-sev-") :]
        inp = self.query_one("#cfg-edit-input", Input)
        order = ("critical", "high", "medium", "low")
        curr = {s.strip().lower() for s in inp.value.split(",") if s.strip()}
        if sev in curr:
            curr.remove(sev)
        else:
            curr.add(sev)
        ordered = [s for s in order if s in curr]
        inp.value = ",".join(ordered)
        for s in order:
            try:
                b = self.query_one(f"#cfg-sev-{s}", Button)
                b.variant = "primary" if s in curr else "default"
            except Exception:
                pass


class IssueDetailModal(ModalScreen[None]):
    """Full-detail inspection modal for a selected audit issue (supports narrow terminals cleanly)."""

    BINDINGS = [Binding("escape", "close", "Close", priority=True)]

    def __init__(self, issue: dict[str, Any]) -> None:
        super().__init__()
        self._issue = issue

    def compose(self) -> ComposeResult:
        i = self._issue
        sev = str(i.get("severity") or "medium").upper()
        loc = f"{i.get('file') or '?'}:{i.get('line') or '-'}"
        desc = str(i.get("description") or "")
        fix = str(i.get("suggested_fix") or "None provided.")
        with Vertical(classes="modal-dialog"):
            yield Static(f"Issue Details [{sev}]", classes="modal-title")
            yield Static(f"Location: {loc}", classes="modal-field-label")
            with VerticalScroll():
                yield Static(f"\nDescription:\n{desc}\n\nSuggested Fix:\n{fix}")
            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Close [Esc]", id="issue-close", variant="primary")

    def action_close(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#issue-close")
    def _close(self) -> None:
        self.dismiss(None)


class ThemePickerModal(ModalScreen[str | None]):
    """Interactive curated color-palette switcher with instant live preview."""

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, current_theme_id: str) -> None:
        super().__init__()
        self._original = current_theme_id
        self._selected = current_theme_id

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-dialog"):
            yield Static("Studio Theme & Color Palette", classes="modal-title")
            yield Static(
                "Move cursor to preview palettes live. Press Enter or Apply to save, Esc to revert.",
                classes="modal-subtitle",
            )
            yield OptionList(id="theme-option-list")
            yield Static("", id="theme-preview-swatches", classes="modal-subtitle")
            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Cancel [Esc]", id="theme-cancel")
                yield Button("Apply Theme", id="theme-apply", variant="primary")

    def on_mount(self) -> None:
        from rich.text import Text
        from a2a_tui.themes import is_no_color

        opt_list = self.query_one("#theme-option-list", OptionList)
        active_idx = 0
        for idx, (tid, label, desc, spec) in enumerate(THEME_CATALOG):
            mode_tag = "DARK " if spec.get("dark", True) else "LIGHT"
            if is_no_color():
                opt_list.add_option(Option(f"* [{mode_tag}] {label:<20}  {desc}", id=tid))
            else:
                row = Text()
                row.append("■", style=spec["primary"])
                row.append("■", style=spec["secondary"])
                row.append("■ ", style=spec["accent"])
                row.append(f"[{mode_tag}] ", style=spec["muted"])
                row.append(f"{label:<20} ", style="bold")
                row.append(desc, style=spec["muted"])
                opt_list.add_option(Option(row, id=tid))
            if tid == self._original:
                active_idx = idx
        opt_list.highlighted = active_idx
        self._update_swatch_preview(self._original)
        opt_list.focus()

    def _update_swatch_preview(self, theme_id: str) -> None:
        for tid, label, _, spec in THEME_CATALOG:
            if tid == theme_id:
                preview = (
                    f"[bold {spec['primary']}]■ Primary[/]  "
                    f"[bold {spec['secondary']}]■ Secondary[/]  "
                    f"[bold {spec['accent']}]■ Accent[/]  "
                    f"[bold {spec['success']}]■ Success[/]  "
                    f"[bold {spec['warning']}]■ Warn[/]  "
                    f"[bold {spec['error']}]■ Error[/]"
                )
                self.query_one("#theme-preview-swatches", Static).update(preview)
                break

    @on(OptionList.OptionHighlighted, "#theme-option-list")
    def _on_highlight(self, event: OptionList.OptionHighlighted) -> None:
        if event.option and event.option.id:
            tid = str(event.option.id)
            self._selected = tid
            self.app.theme = tid
            self._update_swatch_preview(tid)

    @on(OptionList.OptionSelected, "#theme-option-list")
    def _on_select(self, event: OptionList.OptionSelected) -> None:
        if event.option and event.option.id:
            self.dismiss(str(event.option.id))

    @on(Button.Pressed, "#theme-apply")
    def _apply(self) -> None:
        self.dismiss(self._selected)

    @on(Button.Pressed, "#theme-cancel")
    def _cancel_btn(self) -> None:
        self.action_cancel()

    def action_cancel(self) -> None:
        self.app.theme = self._original
        self.dismiss(None)


class HelpModal(ModalScreen[None]):
    """Contextual keyboard shortcuts overlay (`?`)."""

    BINDINGS = [Binding("escape", "close", "Close", priority=True)]

    def compose(self) -> ComposeResult:
        from rich.table import Table
        from a2a_tui.themes import DARK_THEME_NAME, get_theme_meta, is_no_color, sym

        rows = [
            ("1 / 2 / 3 / 4", "Switch workspace tab (Monitor / Logs / Audit / Providers)"),
            ("d / r", "Launch Interactive Dev or Start Headless / Prompt workflow"),
            ("x / u", "Stop active workflow cleanly / Resume interrupted session"),
            ("a / p / s", "Toggle Global A2A / Toggle Project A2A / Swap Dev <-> Rev"),
            ("w / c / v", "Setup Wizard / Configure Developer / Configure Reviewer"),
            ("t / ctrl+r", "Refresh snapshot / Probe live provider catalogs"),
            ("/ / f / g", "Filter logs / Toggle log Follow mode / Toggle log wrap"),
            ("ctrl+p / :", "Open searchable Command Palette"),
            ("ctrl+t / ?", "Open Studio Theme & Color Palette / Show Help"),
            ("q / ctrl+c", "Quit cleanly (cancels active task first on Ctrl+C)"),
        ]
        tid = str(getattr(self.app, "theme", "") or DARK_THEME_NAME)
        meta = get_theme_meta(tid)
        grid = Table.grid(padding=(0, 2), expand=True)
        grid.add_column(style="bold" if is_no_color() else f"bold {meta['primary']}", width=16)
        grid.add_column(style="" if is_no_color() else meta["foreground"])
        for k, v in rows:
            grid.add_row(k, v)

        with Vertical(classes="modal-dialog"):
            yield Static(f"{sym('◆', '*')} A2A Studio Keyboard Shortcuts", classes="modal-title")
            yield Static("Navigate without a mouse across every panel, modal, and workflow.", classes="modal-subtitle")
            yield Static(grid)
            with HorizontalGroup(classes="modal-buttons"):
                yield Button("Close [Esc]", id="help-close", variant="primary")

    def action_close(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#help-close")
    def _close(self) -> None:
        self.dismiss(None)


class A2ACommandProvider(Provider):
    """Searchable Command Palette (`Ctrl+P` / `:`) exposing every A2A Studio action."""

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        app = self.app
        commands = [
            ("Start Interactive Developer Session (d)", "action_start_interactive", "Suspend TUI and launch configured Developer CLI"),
            ("Run Workflow / Prompt (r)", "action_launch_prompt", "Start headless loop or custom interactive prompt"),
            ("Stop Active Workflow (x)", "action_stop_workflow", "Kill active process tree & write resumable checkpoint"),
            ("Resume Interrupted Workflow (u)", "action_resume_workflow", "Continue from last checkpoint"),
            ("Open Setup Wizard (w)", "action_open_wizard", "Configure both Developer and Reviewer CLIs"),
            ("Configure Developer CLI & Model (c)", "action_pick_developer", "Change Developer CLI, model, or effort"),
            ("Configure Reviewer CLI & Model (v)", "action_pick_reviewer", "Change Reviewer CLI, model, or effort"),
            ("Swap Developer and Reviewer Roles (s)", "action_swap_roles", "Flip Developer <-> Reviewer configs"),
            ("Toggle Global A2A Mode ON/OFF (a)", "action_toggle_global", "Enable or disable A2A hooks globally"),
            ("Toggle Per-Project Opt-Out (p)", "action_toggle_project", "Enable or disable A2A for current workspace"),
            ("Edit Project Config (e)", "action_edit_project_config", "Edit max_iterations, timeout, severities, profile, or test_command"),
            ("Reset Project Config Defaults", "action_reset_project_config", "Restore .workflow/config.json to default settings"),
            ("Refresh Live Provider & Model Discovery (ctrl+r)", "action_refresh_providers", "Re-probe installed CLIs without cache"),
            ("Run Installation Doctor", "action_run_doctor", "Run a2a doctor diagnostics into Logs"),
            ("Sync Global Hooks & VS Code Extension", "action_run_sync", "Deploy repo files to ~/.gemini/config & ~/.vscode"),
            ("Clean Stale .workflow Signal Files", "action_clean_signals", "Remove stale markers in .workflow/"),
            ("Clear Workflow State & Start Fresh (ctrl+x)", "action_reset_workflow", "Stop active run and wipe .workflow/ state, audits, requirement & tests"),
            ("Toggle Log Follow Mode (f)", "action_toggle_log_follow", "Pin/unpin live log stream bottom"),
            ("Choose Color Theme (ctrl+t)", "action_toggle_theme", "Preview and switch curated studio color palettes"),
            ("Show Keyboard Shortcuts (?)", "action_show_help", "Open keybindings reference"),
        ]
        for title, action_name, help_text in commands:
            score = matcher.match(title)
            if score > 0 or not query.strip():
                display = matcher.highlight(title) if query.strip() else title
                callback = getattr(app, action_name, None)
                if callable(callback):
                    yield Hit(score if score > 0 else 0.5, display, callback, help=help_text)
