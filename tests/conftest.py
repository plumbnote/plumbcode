"""Test-suite guard: no test may ever launch a real AI coding CLI.

A real provider run spends money and edits files. Two layers stop it:
1. PATH is filtered so neither this process nor any child (`python -m plumbcode ...`) can
   find a provider CLI installed on the machine.
2. `subprocess.Popen` raises if it is asked to start a provider program that lives outside
   pytest's temp directory (fake CLIs written by tests live there and stay allowed).
`doctor`'s `--version` probe is stubbed too (opt out with `@pytest.mark.allow_version_probe`),
so results never depend on the machine.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

PROVIDER_PROGRAMS = {"claude", "codex", "kimi", "opencode", "ollama", "gemini"}
_SHELLS = {"cmd", "sh", "bash", "zsh", "powershell", "pwsh"}


def _stem(prog: str) -> str:
    return os.path.splitext(os.path.basename(prog.strip("\"'")))[0].lower()


def _is_real_provider(prog: str, allowed_root: str) -> bool:
    if _stem(prog) not in PROVIDER_PROGRAMS:
        return False
    if os.path.dirname(prog):
        return not os.path.normcase(os.path.realpath(prog)).startswith(allowed_root)
    return True  # a bare name would be looked up on the real PATH


def _has_provider_program(directory: str) -> bool:
    try:
        names = os.listdir(directory)
    except OSError:
        return False
    return any(_stem(n) in PROVIDER_PROGRAMS for n in names)


@pytest.fixture(autouse=True)
def _block_real_provider_clis(monkeypatch, tmp_path_factory, request):
    allowed_root = os.path.normcase(os.path.realpath(tmp_path_factory.getbasetemp()))

    path = os.environ.get("PATH", "").split(os.pathsep)
    monkeypatch.setenv(
        "PATH",
        os.pathsep.join(
            d for d in path
            if d and (os.path.normcase(os.path.realpath(d)).startswith(allowed_root) or not _has_provider_program(d))
        ),
    )
    # Trust records and PlumbCenter files go to a per-test home, never the user's ~/.plumbnote.
    monkeypatch.setenv("PLUMBNOTE_HOME", str(tmp_path_factory.mktemp("plumbnote-home")))
    # The real OS keyring is never read: `import keyring` fails inside tests.
    monkeypatch.setitem(sys.modules, "keyring", None)
    # Ollama probes go to a closed loopback port unless a test sets its own host.
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")

    real_init = subprocess.Popen.__init__

    def guarded_init(self, args, *a, **kw):
        if isinstance(args, (str, bytes, os.PathLike)):
            tokens = os.fsdecode(args).split() if kw.get("shell") else [os.fsdecode(args)]
        else:
            tokens = [os.fsdecode(t) if isinstance(t, (bytes, os.PathLike)) else str(t) for t in args]
        if tokens and _stem(tokens[0]) in _SHELLS:
            checked = [w for t in tokens[1:] for w in t.split()]
        else:
            checked = tokens[:1]
        for prog in checked:
            if _is_real_provider(prog, allowed_root):
                raise RuntimeError(f"test tried to launch a real provider CLI: {tokens!r}")
        return real_init(self, args, *a, **kw)

    monkeypatch.setattr(subprocess.Popen, "__init__", guarded_init)

    if "allow_version_probe" not in request.keywords:
        import functools

        from plumbcode import doctor

        monkeypatch.setattr(doctor, "_probe_version", functools.lru_cache(maxsize=None)(lambda command: ""))
    yield
