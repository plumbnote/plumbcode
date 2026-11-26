# PlumbCode v1.0.0 Release Checklist

Use this checklist before tagging `v1.0.0` or publishing packages.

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
- [ ] Verify GitHub Actions CI (`ci.yml`) is 100% green on `main` across Ubuntu and Windows (Python 3.10, 3.11, 3.12).

## 2. Packaging & Install Smoke Test
- [ ] Perform a non-editable install smoke test in a clean environment:
  ```bash
  python -m venv .venv-smoke
  .venv-smoke/Scripts/pip install --no-deps .   # or .venv-smoke/bin/pip on POSIX
  .venv-smoke/Scripts/plumbcode --version
  .venv-smoke/Scripts/plumbcode demo --json
  ```
- [ ] Confirm `pyproject.toml` version matches `plumbcode.__version__` (`1.0.0`).
- [ ] Confirm zero third-party runtime dependencies are required.

## 3. Documentation & Privacy Scrub
- [ ] Audit `README.md`, `CHANGELOG.md`, `RELEASE.md`, `pyproject.toml`, and `tests/` for any local user paths, personal emails, API keys, or private tokens.
- [ ] Verify `LICENSE` (MIT) and `CHANGELOG.md` are up to date for `1.0.0`.
- [ ] Confirm `.gitignore` excludes `.plumbcode/`, `.pytest_cache/`, `dist/`, `build/`, and `*.egg-info/`.

## 4. Tag & GitHub Release
- [ ] Confirm `main` is fast-forwarded and clean (`git status` empty).
- [ ] Create annotated tag and push:
  ```bash
  git tag -a v1.0.0 -m "PlumbCode v1.0.0"
  git push origin v1.0.0
  ```
- [ ] Publish the GitHub Release using the `1.0.0` notes from `CHANGELOG.md`.
