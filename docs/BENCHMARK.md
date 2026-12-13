# Benchmark

How long PlumbCode's own work takes, measured with
[scripts/benchmark.py](https://github.com/plumbnote/plumbcode/blob/main/scripts/benchmark.py).
These numbers are PlumbCode's overhead only. In a real session almost all of the time is the
provider CLI working, which PlumbCode does not control and this page does not measure. No AI model
was called for any number here.

## Results

Measured on 2026-12-13.

| Measurement | Runs | Median | Min | Max |
| --- | --- | --- | --- | --- |
| `plumbcode --version` (process start) | 10 | 1104 ms | 1039 ms | 1320 ms |
| `plumbcode doctor --json` (empty Git repo) | 10 | 3905 ms | 3599 ms | 4045 ms |
| MCP: start server, initialize, tools/list, read docs/cli | 10 | 1068 ms | 993 ms | 1155 ms |
| `plumbcode report --out` (demo session, 4 formats) | 10 | 1071 ms | 887 ms | 1256 ms |
| `plumbcode demo` (2 simulated providers, 1 handover, 2 test runs) | 5 | 9536 ms | 9236 ms | 10319 ms |
| `plumbcode demo --local-only` | 5 | 5744 ms | 5557 ms | 5980 ms |
| Stub-provider example: real `plumbcode run`, 1 handover | 5 | 14102 ms | 13162 ms | 14728 ms |

## Machine

- Windows 11 Pro (build 26300), Intel Core i7-13700H (20 logical CPUs), 32 GB RAM, NVMe SSD
  (KIOXIA), on mains power.
- Python 3.11.8 in a fresh virtual environment, Git 2.53.0 for Windows.
- PlumbCode 1.2.0 plus the changes that added this page, installed from the checkout.
- Antivirus (Microsoft Defender) on, as on a normal developer machine. Starting a Python process
  takes about one second on this machine, which is most of the first four rows; expect less on
  Linux and macOS.

## Method

- Every row is a fresh process (`python -m plumbcode ...`), timed from start to exit with
  `time.perf_counter()`; the table shows the median, minimum and maximum of the runs.
- Every measured process gets a `PATH` with no provider CLI on it (`claude`, `codex`, `kimi`,
  `opencode`, `ollama`, `gemini` are filtered out, and the script checks they cannot be found), so
  nothing can start a real provider, not even `doctor`'s `--version` probe. The update check is off.
- `doctor` runs in an empty Git repository with no config.
- The MCP row starts the server, sends `initialize`, `notifications/initialized`, `tools/list` and
  `resources/read plumbcode://docs/cli`, then closes stdin.
- `report --out` writes `report.html`, `report.json`, `junit.xml` and `report.md` for one demo
  session.
- `demo` rows run the built-in demo in a new folder each time: Git repo creation, two simulated
  provider subprocesses (or one for `--local-only`), a usage limit, a checkpoint, a handover and the
  unit tests run by PlumbCode.
- The stub-provider row runs
  [examples/stub-providers](https://github.com/plumbnote/plumbcode/tree/main/examples/stub-providers):
  `plumbcode init`, `start`, `run --trust` (two stub CLIs, one handover, two test runs), `timeline`
  and `report --out`, each a separate process.

## Run it yourself

From a checkout:

```bash
pip install -e .
python scripts/benchmark.py --runs 10
```

It prints the machine line and the table in the same format. Please include both if you share
results in an issue.
