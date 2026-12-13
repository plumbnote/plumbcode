"""`plumbcode tui`: the full-screen terminal app (needs the optional `tui` extra, Textual).

Every action calls the same code the CLI commands use (SessionEngine, CheckpointStore,
ProviderRouter, cli.run_session, trust, guide); this module only lays it out and keeps it live.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    OptionList,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
    TextArea,
)

from plumbcode import __version__, demo, guide, ui
from plumbcode.checkpoint import WorkspaceBusyError
from plumbcode.cli import _ensure_git_repo, run_session
from plumbcode.engine import ALL_UNAVAILABLE, SessionEngine
from plumbcode.models import Checkpoint
from plumbcode.providers import setup_help
from plumbcode.trust import describe as describe_trust
from plumbcode.trust import is_trusted, record_trust


def _theme(name: str) -> Theme:
    t = ui.TOKENS[name]
    return Theme(
        name=f"plumbnote-{name}",
        primary=t["accent"],
        accent=t["accent"],
        foreground=t["text_primary"],
        background=t["bg_window"],
        surface=t["bg_surface"],
        panel=t["bg_sidebar"],
        success=t["success"],
        warning=t["warning"],
        error=t["danger"],
        dark=name == "dark",
        variables={"border": t["border_default"], "text-muted": t["text_muted"]},
    )


THEMES = {name: _theme(name) for name in ui.TOKENS}

CSS = """
Screen { layout: vertical; }
#body { height: 1fr; }
#side { width: 40%; min-width: 30; max-width: 52; background: $panel; border-right: solid $border; padding: 0 1; }
#try-demo { margin-top: 1; }
.heading { text-style: bold; margin-top: 1; }
.muted { color: $text-muted; }
#agents { height: auto; max-height: 12; }
#main { width: 1fr; }
#log { background: $surface; }
DataTable { background: $surface; }
ModalScreen { align: center middle; }
.dialog { width: 90; max-width: 100%; height: auto; max-height: 90%; background: $surface; border: round $border; padding: 1 2; }
.dialog Input, .dialog TextArea, .dialog Checkbox { margin-bottom: 1; }
.dialog TextArea { height: 6; }
.buttons { height: auto; align-horizontal: right; }
.buttons Button { margin-left: 2; }
#guide { width: 110; max-width: 100%; height: 90%; padding: 0 1; }
#guide-main { height: 1fr; }
#guide-topics { width: 28; height: 1fr; }
#guide-body { padding: 0 1; }
#guide .buttons { margin-top: 1; }
/* Narrow terminals: topics above the steps instead of beside them. */
#guide.narrow #guide-main { layout: vertical; }
#guide.narrow #guide-topics { width: 100%; height: auto; max-height: 6; }
"""


def _badge(status: str, tokens: dict) -> Text:
    """A status word as a soft tint with coloured text, like ui._badge (DESIGN.md)."""
    tone = ui._BADGE_TONES.get(status.upper(), "neutral")
    return Text(f" {status.capitalize()} ", style=f"{tokens[tone]} on {tokens[tone + '_soft']}")


def _diff_text(diff: str, tokens: dict) -> Text:
    text = Text()
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            style = tokens["success"]
        elif line.startswith("-") and not line.startswith("---"):
            style = tokens["danger"]
        elif line.startswith(("@@", "diff ", "index ", "+++", "---")):
            style = tokens["text_muted"]
        else:
            style = ""
        text.append(line + "\n", style=style)
    return text


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "dismiss(False)", "Cancel")]

    def __init__(self, title: str, body: str, ok: str) -> None:
        super().__init__()
        self._title, self._body, self._ok = title, body, ok

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="heading")
            yield Static(self._body)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button(self._ok, id="ok", variant="primary")

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "ok")


class NewSessionScreen(ModalScreen[dict | None]):
    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("New session", classes="heading")
            yield Label("Goal", classes="muted")
            yield Input(placeholder="Fix the parser dropping the last row", id="goal")
            yield Label("Plan, one step per line", classes="muted")
            yield TextArea(id="plan")
            yield Label("First thing the agent should do (optional)", classes="muted")
            yield Input(id="next")
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Start session", id="ok", variant="primary")

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "ok":
            self.dismiss(None)
            return
        goal = self.query_one("#goal", Input).value.strip()
        if not goal:
            self.notify("Write the goal first.", severity="warning")
            return
        plan = [line.strip() for line in self.query_one("#plan", TextArea).text.splitlines() if line.strip()]
        self.dismiss({"goal": goal, "plan": plan, "next_action": self.query_one("#next", Input).value.strip()})


class HandoverScreen(ModalScreen[dict | None]):
    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def __init__(self, provider: str | None) -> None:
        super().__init__()
        self._provider = provider

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(f"Hand over from {self._provider or '(no agent)'}", classes="heading")
            yield Static("PlumbCode saves the checkpoint and passes the session to the next eligible agent.",
                         classes="muted")
            yield Label("Reason", classes="muted")
            yield Input("usage limit reached", id="reason")
            yield Checkbox(f"Put {self._provider or 'it'} on cooldown", True, id="limit")
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Hand over", id="ok", variant="primary")

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "ok":
            self.dismiss(None)
            return
        self.dismiss({
            "reason": self.query_one("#reason", Input).value.strip() or "usage limit reached",
            "mark_limited": self.query_one("#limit", Checkbox).value,
        })


class GuideScreen(ModalScreen[None]):
    """`plumbcode guide` in a window: topics on the left, the steps on the right."""

    BINDINGS = [Binding("escape,q,question_mark", "dismiss", "Close")]

    def __init__(self, topic: str = "first-run") -> None:
        super().__init__()
        self._topic = topic

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="guide"):
            yield Label("PlumbCode guides", classes="heading")
            with Horizontal(id="guide-main"):
                yield OptionList(*(f"{title}" for title, _, _ in guide.TOPICS.values()), id="guide-topics")
                with VerticalScroll():
                    yield Static(id="guide-body")
            with Horizontal(classes="buttons"):
                yield Button("Close (Esc)", id="guide-close", variant="primary")

    def on_mount(self) -> None:
        topics = self.query_one("#guide-topics", OptionList)
        topics.highlighted = list(guide.TOPICS).index(self._topic)
        topics.focus()
        self._fit(self.size.width)

    def on_resize(self, event) -> None:
        self._fit(event.size.width)

    def _fit(self, width: int) -> None:
        self.query_one("#guide").set_class(width < 90, "narrow")

    @on(Button.Pressed, "#guide-close")
    def _close(self) -> None:
        self.dismiss()

    @on(OptionList.OptionHighlighted)
    def _show(self, event: OptionList.OptionHighlighted) -> None:
        topic = list(guide.TOPICS)[event.option_index]
        accent = ui.TOKENS[self.app.tokens_name]["accent"]
        body = Text(guide.render(topic))
        body.highlight_regex(r"(?m)^\s+\$ .*$", f"bold {accent}")
        self.query_one("#guide-body", Static).update(body)


class PlumbCodeApp(App):
    TITLE = "PlumbCode"
    CSS = CSS
    BINDINGS = [
        Binding("n", "new_session", "New session"),
        Binding("r", "run", "Run"),
        Binding("h", "handover", "Hand over"),
        Binding("f5", "refresh", "Refresh"),
        Binding("d", "toggle_theme", "Light/dark"),
        Binding("question_mark", "guide", "Guide"),
        Binding("q", "request_quit", "Quit"),
    ]

    def __init__(self, workspace: Path, engine: SessionEngine | None = None) -> None:
        super().__init__()
        self.workspace = Path(workspace)
        self.engine = engine or SessionEngine(self.workspace)
        self.session_id: str | None = None  # None = the latest, like the CLI's default
        self.running = False
        self.tokens_name = ui.theme()
        self._agent_notes: dict[str, str] = {}

    # ── layout ────────────────────────────────────────────────────────────
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="body"):
            with VerticalScroll(id="side"):
                yield Static(id="session")
                yield Button("Try the demo", id="try-demo", variant="primary")
                yield Label("Plan", classes="heading")
                yield Static(id="plan")
                yield Label("Agents (handover order)", classes="heading")
                yield DataTable(id="agents", cursor_type="row")
                yield Static(id="agent-note", classes="muted")
            with TabbedContent(id="main"):
                with TabPane("Live output", id="tab-log"):
                    yield RichLog(id="log", wrap=True, markup=False)
                with TabPane("Diff", id="tab-diff"):
                    with VerticalScroll():
                        yield Static(id="diff")
                with TabPane("Tests", id="tab-tests"):
                    yield DataTable(id="evidence", cursor_type="row")
                with TabPane("Timeline", id="tab-timeline"):
                    with VerticalScroll():
                        yield Static(id="timeline")
                with TabPane("Brief", id="tab-brief"):
                    with VerticalScroll():
                        yield Static(id="brief")
                with TabPane("Sessions", id="tab-sessions"):
                    yield DataTable(id="sessions", cursor_type="row")
        yield Footer()

    def on_mount(self) -> None:
        for theme in THEMES.values():
            self.register_theme(theme)
        self.theme = f"plumbnote-{self.tokens_name}"
        self.sub_title = f"{self.workspace}  ·  v{__version__}"
        self.query_one("#agents", DataTable).add_columns("", "Agent", "Type", "Status")
        self.query_one("#evidence", DataTable).add_columns("Status", "Exit", "Command", "Summary")
        self.query_one("#sessions", DataTable).add_columns("Session", "Status", "Agent", "Plan", "Goal")
        self.refresh_view()
        self.refresh_agents()
        if not self.engine.store.list_sessions():
            self.push_screen(GuideScreen("first-run"))

    @property
    def tokens(self) -> dict:
        return ui.TOKENS[self.tokens_name]

    # ── reading state (the same files the CLI reads) ──────────────────────
    def load(self) -> Checkpoint | None:
        try:
            return self.engine.store.load(self.session_id)
        except FileNotFoundError:
            return None
        except ValueError as exc:  # a corrupt checkpoint names the file and how to recover
            self.notify(str(exc), severity="error", timeout=10)
            return None

    def refresh_view(self) -> None:
        cp = self.load()
        self.query_one("#session", Static).update(self._session_text(cp))
        self.query_one("#try-demo", Button).display = cp is None
        self.query_one("#plan", Static).update(self._plan_text(cp))
        snap = cp.workspace if cp else None
        if snap and (snap.diff_stat or snap.diff_excerpt):
            diff = Text(snap.diff_stat + "\n\n", style="bold") + _diff_text(snap.diff_excerpt, self.tokens)
        else:
            diff = Text("No changes against the session's starting commit yet.", style=self.tokens["text_muted"])
        self.query_one("#diff", Static).update(diff)
        evidence = self.query_one("#evidence", DataTable)
        evidence.clear()
        for o in cp.command_outcomes if cp else []:
            evidence.add_row(_badge(o.status or "unknown", self.tokens), str(o.exit_code), o.command, o.summary)
        self.query_one("#timeline", Static).update(
            ui.render_handover_timeline(cp) if cp else "No session yet.")
        self.query_one("#brief", Static).update(
            ui.clean_multiline(self.engine.store.render_handover_brief(cp)) if cp else "No session yet.")
        sessions = self.query_one("#sessions", DataTable)
        sessions.clear()
        for s in sorted(self.engine.store.list_sessions(), key=lambda c: c.updated_at, reverse=True):
            done = sum(1 for p in s.plan if p.status == "completed")
            sessions.add_row(s.session_id, _badge(s.display_status, self.tokens), s.active_provider or "-",
                             f"{done}/{len(s.plan)}", s.goal[:60], key=s.session_id)

    def _session_text(self, cp: Checkpoint | None) -> Text:
        if cp is None:
            return Text.assemble(
                ("No session yet\n", "bold"),
                ("Press ", self.tokens["text_muted"]), ("n", f"bold {self.tokens['accent']}"),
                (" to start one, ", self.tokens["text_muted"]), ("?", f"bold {self.tokens['accent']}"),
                (" for the guides,\nor try a full handover with simulated agents:", self.tokens["text_muted"]),
            )
        muted = self.tokens["text_muted"]
        text = Text.assemble(("Session ", "bold"), cp.session_id, "  ", _badge(cp.display_status, self.tokens), "\n")
        text.append_text(Text.assemble(("Agent  ", muted), cp.active_provider or "(none)", "\n"))
        text.append_text(Text.assemble(("Goal   ", muted), cp.goal, "\n"))
        if cp.next_action:
            text.append_text(Text.assemble(("Next   ", muted), (cp.next_action, self.tokens["accent"]), "\n"))
        if cp.pause_reason:
            text.append_text(Text.assemble(("Paused ", muted), (cp.pause_reason, self.tokens["warning"]), "\n"))
        if cp.workspace.branch:
            text.append_text(Text.assemble(("Branch ", muted), cp.workspace.branch))
        return text

    def _plan_text(self, cp: Checkpoint | None) -> Text:
        if cp is None or not cp.plan:
            return Text("No plan steps.", style=self.tokens["text_muted"])
        marks = {"completed": ("✓", "success"), "failed": ("✗", "danger"), "in_progress": ("▶", "accent")}
        text = Text()
        for step in cp.plan:
            mark, tone = marks.get(step.status, ("○", "text_muted"))
            text.append(f"{mark} ", style=self.tokens[tone])
            text.append(f"{step.description}\n")
        return text

    @work(thread=True, exclusive=True, group="agents")
    def refresh_agents(self) -> None:
        # Availability probe: CLIs are looked up on PATH (never started); Ollama gets one HTTP ping.
        rows = self.engine.router.list_statuses(check_availability=True)
        self.call_from_thread(self._fill_agents, rows)

    def _fill_agents(self, rows: list[dict]) -> None:
        cp = self.load()
        local_only = self.engine.router.config.local_only
        table = self.query_one("#agents", DataTable)
        table.clear()
        for row in rows:
            active = cp is not None and cp.active_provider == row["name"]
            table.add_row(
                Text("▶", style=self.tokens["accent"]) if active else "",
                row["name"], "Local" if row["is_local"] else "Cloud",
                _badge(ui._provider_status(row, local_only), self.tokens),
                key=row["name"],
            )
        self._agent_notes = {row["name"]: row["reason"] for row in rows}
        self._show_agent_note(rows[0]["name"] if rows else None)

    def _show_agent_note(self, name: str | None) -> None:
        note = self._agent_notes.get(name, "") if name else ""
        hint = "Enter on an agent: hand the session to it and run."
        self.query_one("#agent-note", Static).update(f"{name}: {note}\n{hint}" if note else hint)

    @on(DataTable.RowHighlighted, "#agents")
    def _agent_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_agent_note(event.row_key.value)

    # ── actions ───────────────────────────────────────────────────────────
    def action_refresh(self) -> None:
        self.refresh_view()
        self.refresh_agents()

    def action_toggle_theme(self) -> None:
        self.tokens_name = "light" if self.tokens_name == "dark" else "dark"
        self.theme = f"plumbnote-{self.tokens_name}"
        self.action_refresh()

    def action_guide(self) -> None:
        self.push_screen(GuideScreen())

    def action_request_quit(self) -> None:
        if self.running:
            self.notify("An agent is running. PlumbCode saves the checkpoint when it ends; "
                        "press Ctrl+Q to quit anyway.", severity="warning")
            return
        self.exit()

    def action_new_session(self) -> None:
        if not self._idle():
            return

        def start(values: dict | None) -> None:
            if not values:
                return
            with contextlib.redirect_stderr(io.StringIO()):  # its note would draw over the screen
                _ensure_git_repo(self.workspace)
            cp = self.engine.start_session(values["goal"], values["plan"], next_action=values["next_action"])
            self.session_id = cp.session_id
            if cp.pause_reason:
                self.notify(f"Paused: {cp.pause_reason}", severity="warning", timeout=8)
                self._log_setup_help()
            else:
                self.notify(f"Session {cp.session_id} started with {cp.active_provider}. Press r to run it.")
            self.action_refresh()

        self.push_screen(NewSessionScreen(), start)

    def action_run(self, provider: str | None = None) -> None:
        cp = self.load()
        if not self._idle():
            return
        if cp is None:
            self._no_session()
            return
        if cp.status in ("completed", "unverified") and not provider:
            self.notify(f"Session {cp.session_id} is {cp.display_status}; nothing to run.")
            return
        if provider and self.engine.router.eligible(provider) is None:
            # Never silently swap the agent the user asked for.
            self.notify(f"{provider} is not eligible (disabled, cooling down, or blocked by local-only mode).",
                        severity="error")
            return
        resume = bool(provider) or cp.status in ("paused", "failed")
        self._with_trust(lambda: self._run_worker(cp, resume, provider))

    def action_handover(self) -> None:
        cp = self.load()
        if not self._idle():
            return
        if cp is None:
            self._no_session()
            return

        def go(values: dict | None) -> None:
            if values:
                self._with_trust(lambda: self._handover_worker(cp.session_id, **values))

        self.push_screen(HandoverScreen(cp.active_provider), go)

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        yield SystemCommand("Try the demo", "A full handover with simulated agents in a temporary repo",
                            self.action_demo)
        yield SystemCommand("Guide", "Step-by-step guides for each workflow", self.action_guide)

    @on(Button.Pressed, "#try-demo")
    def action_demo(self) -> None:
        """`plumbcode demo --dir <temp> --keep`, inside the app: SIMULATED agents, real repo and tests."""
        if self._idle():
            self._demo_worker()

    @on(DataTable.RowSelected, "#agents")
    def _agent_selected(self, event: DataTable.RowSelected) -> None:
        name = event.row_key.value
        cp = self.load()
        if cp is None:
            self._no_session()
            return
        self.push_screen(
            ConfirmScreen(f"Hand the session to {name}?",
                          f"{name} gets the handover brief (goal, plan, diff, test evidence) and runs in "
                          f"{self.workspace}. PlumbCode hands over again if it hits a limit.",
                          f"Run {name}"),
            lambda ok: ok and self.action_run(provider=name),
        )

    @on(DataTable.RowSelected, "#sessions")
    def _session_selected(self, event: DataTable.RowSelected) -> None:
        self.session_id = event.row_key.value
        self.action_refresh()
        self.query_one("#main", TabbedContent).active = "tab-log"

    # ── helpers ───────────────────────────────────────────────────────────
    def _idle(self) -> bool:
        if self.running:
            self.notify("An agent is running; wait for it to finish.", severity="warning")
        return not self.running

    def _no_session(self) -> None:
        self.notify("No session yet: press n to start one.", severity="warning")

    def _with_trust(self, then) -> None:
        """Repo-supplied commands (verify, hooks, custom CLIs) run only once trusted, like the CLI."""
        config = self.engine.router.config
        if is_trusted(self.workspace, config):
            then()
            return

        def answer(ok: bool) -> None:
            if ok:
                record_trust(self.workspace, config)
                then()
            else:
                self.notify("Not trusted, so nothing was run.", severity="warning")

        self.push_screen(
            ConfirmScreen("Trust this workspace's commands?",
                          f".plumbcode/config.json in {self.workspace} will run:\n{describe_trust(config)}",
                          "Trust and continue"),
            answer,
        )

    def _show_tab(self, tab: str = "tab-log") -> None:
        self.query_one("#main", TabbedContent).active = tab

    def _log(self, line: str | Text) -> None:
        self.query_one("#log", RichLog).write(line)

    def _log_setup_help(self) -> None:
        text = setup_help(self.engine.router)
        if text:
            self._log(text)

    @work(thread=True, exclusive=True, group="run")
    def _run_worker(self, cp: Checkpoint, resume: bool, provider: str | None) -> None:
        self.running = True
        self.call_from_thread(self._show_tab)
        emit = lambda ev: self.call_from_thread(self._log, ui.render_streaming_event(ev))  # noqa: E731
        try:
            final, _ = run_session(
                self.engine, cp, resume=resume, provider=provider, on_event=emit,
                on_not_active=lambda c: self.call_from_thread(
                    self._log, f"Session is {c.status}; nothing was executed."),
            )
            self.call_from_thread(self._log, Text.assemble(
                "Finished: ", _badge(final.display_status, self.tokens),
                f"  {final.pause_reason}" if final.pause_reason else ""))
            if final.pause_reason == ALL_UNAVAILABLE:
                self.call_from_thread(self._log_setup_help)
        except WorkspaceBusyError as exc:
            self.call_from_thread(self.notify, str(exc), severity="error")
        except (OSError, ValueError) as exc:
            self.call_from_thread(self.notify, f"Run failed: {exc}", severity="error", timeout=10)
        finally:
            self.running = False
            self.call_from_thread(self.action_refresh)

    def _use_workspace(self, engine: SessionEngine, session_id: str) -> None:
        self.workspace, self.engine, self.session_id = engine.workspace_dir, engine, session_id
        self.sub_title = f"DEMO (simulated agents)  ·  {self.workspace}  ·  v{__version__}"
        self.action_refresh()

    @work(thread=True, exclusive=True, group="run")
    def _demo_worker(self) -> None:
        self.running = True
        self.call_from_thread(self._show_tab)
        demo_dir = Path(tempfile.mkdtemp(prefix="plumbcode-demo-"))
        try:
            engine, cp = demo.start_demo_session(demo_dir)
            self.call_from_thread(self._use_workspace, engine, cp.session_id)
            self.call_from_thread(self._log, Text(
                "Demo: the agents are SIMULATED (a scripted local CLI: no account, no network, no model).\n"
                f"Real: the Git repo, subprocesses, limit detection, checkpoint and test runs. Kept at {demo_dir}",
                style=self.tokens["text_muted"]))
            final, _ = run_session(
                engine, cp, on_event=lambda ev: self.call_from_thread(self._log, ui.render_streaming_event(ev)))
            self.call_from_thread(self._log, Text.assemble("Finished: ", _badge(final.display_status, self.tokens)))
            self.call_from_thread(self._show_tab, "tab-timeline")
        except (OSError, ValueError) as exc:  # Git missing (FileNotFoundError), or a busy/corrupt workspace
            self.call_from_thread(self.notify, f"Demo failed: {exc}", severity="error", timeout=10)
        finally:
            self.running = False
            self.call_from_thread(self.action_refresh)

    @work(thread=True, exclusive=True, group="run")
    def _handover_worker(self, session_id: str, reason: str, mark_limited: bool) -> None:
        self.running = True
        try:
            cp, provider = self.engine.handover(session_id=session_id, reason=reason, mark_limited=mark_limited)
            message = f"Handed over to {provider.name}. Press r to run it." if provider else \
                f"Session paused: {cp.pause_reason}"
            self.call_from_thread(self._log, message)
            self.call_from_thread(self.notify, message, severity="information" if provider else "warning")
        except (OSError, ValueError) as exc:
            self.call_from_thread(self.notify, f"Handover failed: {exc}", severity="error", timeout=10)
        finally:
            self.running = False
            self.call_from_thread(self.action_refresh)


def run(workspace: Path) -> int:
    PlumbCodeApp(workspace).run()
    return 0
