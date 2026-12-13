# PlumbCode Release Checklist

Use this checklist before tagging a release (`vX.Y.Z`) or publishing packages.

## 1. Automated Verification
- [ ] Run the full test suite locally on a clean checkout:
  ```bash
  pip install -e ".[dev]"
  pytest -v
  ```
- [ ] Verify CLI entry point and reproducible handover demo:
  ```bash
  plumbcode --version
  plumbcode --no-color providers
  plumbcode demo --json
  plumbcode demo --local-only --json
  ```
- [ ] Verify GitHub Actions CI (`ci.yml`) is 100% green on `main`: tests on Ubuntu and Windows (Python 3.11, 3.12, 3.13) and the one-line installer job on Ubuntu, macOS, and Windows.

## 2. Packaging & Install Smoke Test
- [ ] Perform a non-editable install smoke test in a clean environment:
  ```bash
  python -m venv .venv-smoke
  .venv-smoke/Scripts/pip install --no-deps .   # or .venv-smoke/bin/pip on POSIX
  .venv-smoke/Scripts/plumbcode --version
  .venv-smoke/Scripts/plumbcode demo --json
  ```
- [ ] Set the version in `src/plumbcode/__init__.py` (`pyproject.toml` reads it from there).
- [ ] Set the same version in `server.json` (twice), `plugins/plumbcode/plugin.json` and `plugins/plumbcode/.claude-plugin/plugin.json`. `tests/test_parity.py` fails until they match, and the MCP Registry job in `publish.yml` refuses a mismatch.
- [ ] After the PyPI upload, `publish.yml` lists the version in the MCP Registry (`io.github.plumbnote/plumbcode`) with GitHub OIDC. The registry checks that the PyPI README contains `mcp-name: io.github.plumbnote/plumbcode`, so the first release that includes this marker is the first one it accepts.
- [ ] Confirm zero third-party runtime dependencies are required.

## 3. Documentation & Privacy Scrub
- [ ] Audit `README.md`, `CHANGELOG.md`, `RELEASE.md`, `pyproject.toml`, and `tests/` for any local user paths, personal emails, API keys, or private tokens.
- [ ] Verify `LICENSE` (MIT) and `CHANGELOG.md` are up to date for the new version.
- [ ] Confirm `.gitignore` excludes `.plumbcode/`, `.pytest_cache/`, `dist/`, `build/`, and `*.egg-info/`.

## 4. Tag & GitHub Release
- [ ] Confirm `main` is fast-forwarded and clean (`git status` empty).
- [ ] Create annotated tag and push:
  ```bash
  git tag -a vX.Y.Z -m "PlumbCode vX.Y.Z"
  git push origin vX.Y.Z
  ```
- [ ] Make the `CHANGELOG.md` heading `## [X.Y.Z] - YYYY-MM-DD` first (replace `Unreleased` with the date): the release workflow uses that section as the release notes and fails if it is missing. It also attaches `SHA256SUMS`.
- [ ] When the Release workflow succeeds, `publish.yml` uploads the tag to PyPI with trusted publishing. One-time setup on pypi.org: a trusted publisher for owner `plumbnote`, repository `plumbcode`, workflow `publish.yml`, environment `pypi`.
