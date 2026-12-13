"""`plumbcode guide`: step-by-step walkthroughs of the main workflows.

Every command shown here is checked against the real parser by the test suite, so the guide
cannot drift from the CLI. The MCP server serves the same text as `plumbcode://guide/<topic>`.
"""

from __future__ import annotations

import sys

# topic -> (title, summary, [(explanation, command or "")])
TOPICS: dict[str, tuple[str, str, list[tuple[str, str]]]] = {
    "first-run": ("First run", "See a full handover in a throwaway repo. No account, key or config.", [
        ("Run the demo. A simulated Claude Code writes a failing test and hits its usage limit; "
         "PlumbCode runs the tests, then hands the brief to a simulated Codex, which fixes the bug.",
         "plumbcode demo"),
        ("The same story with one simulated local provider (the Ollama path).", "plumbcode demo --local-only"),
        ("Keep the demo repo so you can look inside it, including the .plumbcode/ checkpoints.",
         "plumbcode demo --dir plumbcode-demo --keep"),
        ("Turn the demo session into HTML, JSON, JUnit and Markdown reports.",
         "plumbcode report --workspace plumbcode-demo --out plumbcode-report"),
    ]),
    "setup": ("Set up your own repo", "Find which provider CLIs you have and choose the order.", [
        ("Check Git, config, trust, PlumbCenter keys and which provider CLIs are installed. "
         "It never starts a provider.", "plumbcode doctor"),
        ("Choose your provider order interactively (reads PlumbCenter's providers.json if you have it).",
         "plumbcode wizard"),
        ("Give PlumbCode your test command. It runs it itself at a limit and after completion, so "
         "\"completed\" means your tests passed.", 'plumbcode config --verify "pytest -q"'),
        ("See the routing order and who is cooling down.", "plumbcode providers --check"),
        ("If the config came with the repo, review the commands it runs and trust them once.",
         "plumbcode trust"),
    ]),
    "session": ("Run a session", "Start a session, run it with automatic handover, and follow it.", [
        ("Record the goal and plan. Nothing runs yet.",
         'plumbcode start --goal "Fix the parser" --plan "Reproduce the bug" --plan "Fix it"'),
        ("Run the first eligible provider. At a usage limit PlumbCode checkpoints and hands over.",
         "plumbcode run --stream"),
        ("Where is the session now?", "plumbcode status"),
        ("Every handover, with the test evidence.", "plumbcode timeline"),
        ("All sessions in this repo, newest first.", "plumbcode history"),
        ("The exact brief the next provider would receive.", "plumbcode checkpoint --brief"),
        ("Continue a paused session (for example after every provider hit a limit).", "plumbcode resume --run"),
    ]),
    "handover": ("Handovers and cooldowns", "Steer handovers by hand when you need to.", [
        ("Hand over now, without waiting for a limit, and skip the cooldown.",
         'plumbcode handover --reason "switching model" --no-limit'),
        ("Put a provider on cooldown for an hour.", "plumbcode config --cooldown codex 3600"),
        ("Make a cooling-down provider eligible again.", "plumbcode config --clear-cooldown codex"),
        ("Resume with a specific provider and see the replay first.",
         "plumbcode resume --provider opencode --replay"),
        ("Record what you decided so the next provider knows.",
         'plumbcode checkpoint --decision "Keep the public API unchanged"'),
    ]),
    "local": ("Local only (Ollama)", "Keep every prompt on this machine.", [
        ("Create a config that only routes to local providers.", "plumbcode init --local-only"),
        ("Or switch an existing config to local only.", "plumbcode config --local-only true"),
        ("Check that the Ollama server answers (OLLAMA_HOST, default http://127.0.0.1:11434).",
         "plumbcode providers --check"),
    ]),
    "agent": ("Use it from your AI app", "Connect Claude, Cursor, VS Code, Codex, Gemini CLI or OpenCode.", [
        ("See what each client needs. Changes nothing.", "plumbcode mcp setup"),
        ("Add PlumbCode to Claude Desktop's config (restart Claude Desktop afterwards).",
         "plumbcode mcp setup --client claude-desktop"),
        ("Print the command for Claude Code.", "plumbcode mcp setup --client claude-code"),
        ("Install the Claude Code skill that tells Claude when to use PlumbCode.", "plumbcode skill install"),
        ("Ask your agent: \"Use PlumbCode to check this repo\". It calls the read-only doctor, "
         "session_status and handover_brief tools; get_reference serves these docs.", ""),
    ]),
    "reports": ("Reports", "Share a session's result or feed it to CI.", [
        ("All four formats at once: report.html, report.json, junit.xml, report.md.",
         "plumbcode report --out plumbcode-report"),
        ("One format to a file.", "plumbcode report --format junit --output junit.xml"),
        ("One session only (IDs come from plumbcode history).", "plumbcode report --session ID --format html --output s.html"),
    ]),
    "ci": ("GitHub Action", "Check PlumbCode in CI with no accounts.", [
        ("Add `uses: plumbnote/plumbcode@main` to a workflow (pin a release tag once one ships the Action). By default it runs the offline demo, writes "
         "the reports, a job summary and (on pull requests) one comment. See docs/GITHUB_ACTION.md.", ""),
        ("Locally, the same check is:", "plumbcode demo --dir plumbcode-demo --keep"),
        ("followed by:", "plumbcode report --workspace plumbcode-demo --out plumbcode-report"),
    ]),
}


def render(topic: str) -> str:
    title, summary, steps = TOPICS[topic]
    lines = [f"# {title}", "", summary, ""]
    for i, (text, command) in enumerate(steps, 1):
        lines.append(f"{i}. {text}")
        if command:
            lines.append(f"   $ {command}")
    return "\n".join(lines) + "\n"


def overview() -> str:
    lines = ["PlumbCode guides. Run: plumbcode guide TOPIC", ""]
    lines += [f"  {name:<10} {title}: {summary}" for name, (title, summary, _) in TOPICS.items()]
    return "\n".join(lines) + "\n"


def run(topic: str | None, print_all: bool = False, stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    if topic is None:
        stdout.write(overview())
        return 0
    if topic not in TOPICS:
        print(f"plumbcode: error: no guide called {topic!r}. Topics: {', '.join(TOPICS)}", file=sys.stderr)
        return 2
    if print_all or not stdin.isatty():
        stdout.write(render(topic))
        return 0
    title, summary, steps = TOPICS[topic]
    stdout.write(f"{title}: {summary}\nPress Enter for the next step, q then Enter to stop.\n")
    for i, (text, command) in enumerate(steps, 1):
        stdout.write(f"\nStep {i}/{len(steps)}: {text}\n" + (f"  $ {command}\n" if command else ""))
        stdout.flush()
        if i < len(steps) and stdin.readline().strip().lower() in ("q", "quit"):
            break
    stdout.write("\nMore guides: plumbcode guide\n")
    return 0
