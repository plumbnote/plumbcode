"""Capture PlumbCode's coloured terminal output as SVG screenshots (docs/design/).

Usage: python scripts/screenshots.py OUT_DIR

Runs real `plumbcode` commands against the offline demo (simulated providers, no accounts, no
network) with colour forced on, then renders the ANSI output to SVG with a small built-in
renderer. Provider CLIs are filtered off PATH so nothing can start a real AI tool.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

PROVIDER_PROGRAMS = {"claude", "codex", "kimi", "opencode", "ollama", "gemini"}

# Terminal background and default text: PlumbNote dark tokens bg_window and text_primary.
BG, FG = "#0e0f12", "#ecedf0"
# 16-colour fallback (Windows Terminal "Campbell"), indexes 0-15.
BASIC = ["#0c0c0c", "#c50f1f", "#13a10e", "#c19c00", "#0037da", "#881798", "#3a96dd", "#cccccc",
         "#767676", "#e74856", "#16c60c", "#f9f1a5", "#3b78ff", "#b4009e", "#61d6d6", "#f2f2f2"]
CELL_W, LINE_H, FONT = 8.4, 19, 14
SGR = re.compile(r"\x1b\[([0-9;]*)m")


def _has_provider(directory: str) -> bool:
    try:
        return any(os.path.splitext(n)[0].lower() in PROVIDER_PROGRAMS for n in os.listdir(directory))
    except OSError:
        return False


def spans(line: str) -> list[tuple[str, str | None, str | None, bool, bool]]:
    """Split one line into (text, fg, bg, bold, dim) runs."""
    out, fg, bg, bold, dim, pos = [], None, None, False, False, 0
    for m in SGR.finditer(line):
        if m.start() > pos:
            out.append((line[pos:m.start()], fg, bg, bold, dim))
        pos = m.end()
        codes = [int(c) for c in m.group(1).split(";") if c] or [0]
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == 0:
                fg, bg, bold, dim = None, None, False, False
            elif c == 1:
                bold = True
            elif c == 2:
                dim = True
            elif c == 22:
                bold = dim = False
            elif c in (38, 48) and codes[i + 1:i + 2] == [2]:
                rgb = "#%02x%02x%02x" % tuple(codes[i + 2:i + 5])
                fg, bg = (rgb, bg) if c == 38 else (fg, rgb)
                i += 4
            elif c == 39:
                fg = None
            elif c == 49:
                bg = None
            elif 30 <= c <= 37:
                fg = BASIC[c - 30]
            elif 90 <= c <= 97:
                fg = BASIC[c - 90 + 8]
            elif 40 <= c <= 47:
                bg = BASIC[c - 40]
            i += 1
    if pos < len(line):
        out.append((line[pos:], fg, bg, bold, dim))
    return out


def clip(line: str, cols: int) -> str:
    """Cut a line to `cols` visible characters (keeping its escape codes), marking the cut."""
    out, seen, pos = [], 0, 0
    for m in list(SGR.finditer(line)) + [None]:
        end = m.start() if m else len(line)
        chunk = line[pos:end]
        if seen + len(chunk) > cols:
            return "".join(out) + chunk[: cols - seen - 1] + "…\x1b[0m"
        out.append(chunk)
        seen += len(chunk)
        if m:
            out.append(m.group(0))
            pos = m.end()
    return line


def to_svg(text: str, title: str, max_cols: int = 110) -> str:
    lines = [clip(ln, max_cols) for ln in text.rstrip("\n").split("\n")]
    cols = max([len(SGR.sub("", ln)) for ln in lines] + [40])
    pad = 16
    width, height = int(cols * CELL_W + 2 * pad), len(lines) * LINE_H + 2 * pad + 28
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
        f'<rect width="100%" height="100%" rx="8" fill="{BG}"/>',
        f'<text x="{pad}" y="22" fill="#8d919b" font-family="system-ui,sans-serif" font-size="12">'
        f"{escape(title)}</text>",
        f'<g font-family="Cascadia Mono,Consolas,Menlo,monospace" font-size="{FONT}" xml:space="preserve">',
    ]
    for row, line in enumerate(lines):
        y, col = pad + 28 + row * LINE_H, 0
        for chunk, fg, bg, bold, dim in spans(line):
            x = pad + col * CELL_W
            if bg:
                parts.append(f'<rect x="{x:.1f}" y="{y - LINE_H + 5}" width="{len(chunk) * CELL_W:.1f}" '
                             f'height="{LINE_H}" rx="3" fill="{bg}"/>')
            attrs = f' fill="{fg or FG}"' + (' font-weight="bold"' if bold else "") + (
                ' opacity="0.6"' if dim else "")
            # Non-breaking spaces: SVG viewers collapse leading spaces in a run even with xml:space.
            parts.append(f'<text x="{x:.1f}" y="{y}"{attrs}>{escape(chunk).replace(" ", chr(160))}</text>')
            col += len(chunk)
    parts += ["</g>", "</svg>"]
    return "\n".join(parts) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "FORCE_COLOR": "1",
        "COLORTERM": "truecolor",
        "PYTHONIOENCODING": "utf-8",
        "PLUMBCODE_NO_UPDATE_CHECK": "1",
        "COLUMNS": "100",
        "PATH": os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep)
                                if d and not _has_provider(d)),
    }
    env.pop("NO_COLOR", None)
    for program in PROVIDER_PROGRAMS:
        assert shutil.which(program, path=env["PATH"]) is None, f"{program} is still on PATH"

    with tempfile.TemporaryDirectory(prefix="plumbcode-shots-") as tmp:
        demo = Path(tmp) / "demo"
        home = Path(tmp) / "home"
        env["PLUMBNOTE_HOME"] = str(home)

        def run(name: str, title: str, *args: str) -> None:
            proc = subprocess.run([sys.executable, "-m", "plumbcode", *args], env=env, capture_output=True,
                                  text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
            text = proc.stdout + proc.stderr
            for local, shown in ((sys.executable, "python"), (tmp, "/tmp/plumbcode"), (str(Path.home()), "~")):
                text = text.replace(local, shown).replace(local.replace("\\", "/"), shown)
            (out / f"{name}.svg").write_text(to_svg(text, title), encoding="utf-8")
            print(f"{name}.svg  exit {proc.returncode}")

        run("demo", "plumbcode demo", "demo", "--dir", str(demo), "--keep")
        ws = ["--workspace", str(demo)]
        run("status", "plumbcode status", *ws, "status")
        run("timeline", "plumbcode timeline", *ws, "timeline")
        run("providers", "plumbcode providers", *ws, "providers")
        run("doctor", "plumbcode doctor", *ws, "doctor")
        run("help", "plumbcode --help", "--help")
        run("guide", "plumbcode guide", "guide")
        run("guide-topic", "plumbcode guide first-run --print", "guide", "first-run", "--print")
        run("error", "plumbcode status (no session)", "--workspace", tmp, "status")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
