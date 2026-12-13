#!/bin/sh
# PlumbCode installer for macOS / Linux / WSL / Git Bash.
#   curl -fsSL https://raw.githubusercontent.com/plumbnote/plumbcode/main/install.sh | sh
#
# Env overrides:
#   PLUMBCODE_REF     git ref to install (default: the v1.3.1 release tag; "main" for unreleased code)
#   PLUMBCODE_SOURCE  pip-installable source (default: the GitHub repo at PLUMBCODE_REF)
#   PLUMBCODE_HOME    venv location when neither pipx nor uv is available (default: ~/.local/share/plumbcode)
set -eu

REF="${PLUMBCODE_REF:-v1.3.1}"
if [ "$REF" = main ]; then
    printf '%s\n' "plumbcode-install: note: installing the unreleased main branch (beta); unset PLUMBCODE_REF to install the latest release"
fi
SRC="${PLUMBCODE_SOURCE:-git+https://github.com/plumbnote/plumbcode.git@$REF}"
BIN_DIR="$HOME/.local/bin"

say() { printf '%s\n' "plumbcode-install: $*"; }
die() { say "error: $*" >&2; exit 1; }

PY=""
for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1 &&
        "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        PY="$cand"
        break
    fi
done
[ -n "$PY" ] || die "Python 3.11+ is required (https://www.python.org/downloads/)."
case "$SRC" in git+*) command -v git >/dev/null 2>&1 || die "git is required (https://git-scm.com/downloads)." ;; esac

if command -v pipx >/dev/null 2>&1; then
    say "installing with pipx from $SRC"
    pipx install --force --python "$PY" "$SRC"
elif command -v uv >/dev/null 2>&1; then
    say "installing with uv from $SRC"
    uv tool install --force --python "$PY" "$SRC"
else
    # Private venv sidesteps PEP 668 "externally-managed-environment" errors on modern distros.
    VENV="${PLUMBCODE_HOME:-$HOME/.local/share/plumbcode}/venv"
    say "installing into $VENV from $SRC"
    "$PY" -m venv "$VENV"
    if [ -x "$VENV/bin/python" ]; then VPY="$VENV/bin/python"; VBIN="$VENV/bin"; else VPY="$VENV/Scripts/python"; VBIN="$VENV/Scripts"; fi
    "$VPY" -m pip install --quiet --upgrade pip
    "$VPY" -m pip install --quiet --upgrade "$SRC"
    mkdir -p "$BIN_DIR"
    if [ -e "$VBIN/plumbcode.exe" ]; then
        # Git Bash on Windows: symlinks are unreliable, use a tiny forwarding script.
        printf '#!/bin/sh\nexec "%s" "$@"\n' "$VBIN/plumbcode.exe" > "$BIN_DIR/plumbcode"
        chmod +x "$BIN_DIR/plumbcode"
    else
        ln -sf "$VBIN/plumbcode" "$BIN_DIR/plumbcode"
    fi
fi

if command -v plumbcode >/dev/null 2>&1; then
    say "installed: $(plumbcode --version)"
elif [ -x "$BIN_DIR/plumbcode" ]; then
    say "installed: $("$BIN_DIR/plumbcode" --version)"
    say "add $BIN_DIR to your PATH, e.g.:  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.profile"
else
    say "installed, but 'plumbcode' is not on PATH yet. Run 'pipx ensurepath' or 'uv tool update-shell', then open a new shell."
fi
say "next: run 'plumbcode demo' to see a handover (no setup needed), then 'plumbcode doctor' inside your git repo."
