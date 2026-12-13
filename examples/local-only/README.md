# Local only (Ollama)

The local-only variant of the demo: one simulated local provider and no cloud CLI. In a real
repo, local-only routing means PlumbCode only ever hands work to Ollama on this machine, so no
prompt or code leaves it.

## Run it

```bash
plumbcode demo --local-only
```

Exit code 0 means the simulated local provider fixed the bug and the tests pass.

## The same setting in your own repo

```bash
plumbcode init --local-only           # new config that only routes to Ollama
plumbcode config --local-only true    # or switch an existing config
plumbcode providers --check           # is the Ollama server answering?
```

`OLLAMA_HOST` points PlumbCode at another Ollama server (default `http://127.0.0.1:11434`).
Ollama runs in advisory mode: it proposes changes and the session pauses for you to apply them,
because `ollama run` cannot edit files. See [docs/LOCAL_VS_CLOUD.md](../../docs/LOCAL_VS_CLOUD.md).
