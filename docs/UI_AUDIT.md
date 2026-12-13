# PlumbCode look and feel: audit

PlumbCode has no window. Its interface is its terminal output, `--help`, the `guide` command,
the HTML report and this docs site. This audit brings all of them onto the PlumbNote family look
from plumbnote-common (`DESIGN.md` and `docs/ROLLOUT.md` on the `feat/design-system` branch), in
the same way PlumbCenter was redesigned.

## Method

1. Ran each screen with colour forced on, in the offline demo workspace (simulated providers, no
   accounts), and saved it with `python scripts/screenshots.py docs/design/before`.
2. Checked each screen against the DESIGN.md rules: the accent marks only the next action, the
   current place and focus; a status is a soft tint with coloured text and no border; sentence
   case; one neutral palette shared by the family.
3. Fixed the findings below, then saved `docs/design/after` with the same script and the same
   commands.

The script filters provider CLIs off `PATH` and asserts none can be found, so nothing can start
a real AI tool.

## Findings

| # | Where | Before | After |
|---|---|---|---|
| 1 | Every coloured screen | Raw ANSI cyan, green, yellow and red, unrelated to the family palette | Colours come from the PlumbNote tokens: 24-bit where the terminal supports it, otherwise the nearest of the 16 standard colours |
| 2 | Headings (status, timeline, replay, tables) | Bold cyan, so headings looked like the call to action | Bold primary text. The accent is only on the next action, the active provider and commands to run |
| 3 | Status badges | `[READY]` in bold green, `[ENABLED]` dimmed, anything unknown in cyan | A soft tint with coloured text in sentence case (`Ready`) and no brackets. Unknown statuses are neutral, never the accent |
| 4 | Tables (`providers`, `doctor`) | Column rules in full-brightness text; doctor's OK/WARN/ERROR uncoloured | Rules and headers are muted; doctor's status column uses the success, warning and danger tones |
| 5 | Plan progress | Cyan bar | Accent bar while in progress (where you are), success when every step is done; step marks are green ✓, red ✗ or muted ○ |
| 6 | Handover timeline | Every line the same weight | Tree lines and timestamps are muted, so the events and the current provider stand out |
| 7 | Errors | `plumbcode: error:` plain on every terminal | The label is red and bold when stderr is a terminal; the message stays plain |
| 8 | `--help` | A `{init,wizard,config,...}` list of 21 names before the commands | A `commands:` section with one row per command; bold sentence-case headings in colour |
| 9 | `guide` | Plain text | Title bold, commands in the accent (the next thing to type), step numbers muted |
| 10 | HTML report | Its own greys, green and red | Family tokens, light by default and dark when the reader's system is dark; results are soft-tint pills |
| 11 | Docs site | Stock minima theme | Minima with the family tokens (`docs/assets/main.scss`), light and dark |

## Before and after

| Screen | Before | After |
|---|---|---|
| `plumbcode demo` | ![before](design/before/demo.svg) | ![after](design/after/demo.svg) |
| `plumbcode status` | ![before](design/before/status.svg) | ![after](design/after/status.svg) |
| `plumbcode providers` | ![before](design/before/providers.svg) | ![after](design/after/providers.svg) |
| `plumbcode doctor` | ![before](design/before/doctor.svg) | ![after](design/after/doctor.svg) |
| `plumbcode --help` | ![before](design/before/help.svg) | ![after](design/after/help.svg) |
| `plumbcode guide` | ![before](design/before/guide.svg) | ![after](design/after/guide.svg) |
| An error | ![before](design/before/error.svg) | ![after](design/after/error.svg) |

The timeline and `guide first-run --print` screens are in the same folders.

## What did not change

- **Plain output.** With `NO_COLOR`, `--no-color`, a pipe or a file, every screen prints the same
  text as before (`[READY]`, `[FAILED]`), apart from `--help`, which now lists one command per row.
- **Exit codes, `--json` output and stored key names.** The redesign touches only rendering.
  `tests/test_look.py` checks that colour never reaches `--json` and that exit codes stay the same.
- **No new dependency.** plumbnote-common is not on PyPI and PlumbCode has no runtime
  dependencies, so `ui.py` keeps a copy of the token values. `tests/test_look.py` pins the values
  that matter.

## Colour rules in the code

- `ui.TOKENS` has the dark and light values. The theme is dark unless `COLORFGBG` says the
  background is light.
- 24-bit colour is used when `COLORTERM` is `truecolor` or `24bit`, or the terminal is Windows
  Terminal, VS Code, iTerm2, WezTerm or Ghostty. Other terminals get the 16 standard colours and
  keep the bracketed badges, because a tint cannot be drawn.
- `NO_COLOR` always wins. `FORCE_COLOR` turns colour on for a pipe (the screenshots use it).

## Open decisions

1. **Long doctor details.** The doctor table is as wide as its longest detail and wraps in a
   narrow terminal. Cutting or wrapping the Detail column on a terminal would help, but it would
   make the terminal text differ from piped text. Left as is for now.
2. **Light-theme detection.** Only terminals that set `COLORFGBG` are recognised as light. A
   `PLUMBCODE_THEME` setting could cover the others; it was left out until someone asks for it.
