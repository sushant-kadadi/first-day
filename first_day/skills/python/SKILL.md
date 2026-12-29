---
name: python
description: Python projects (pip, venv, poetry, uv, hatch, pytest, tox, nox)
detect: pyproject.toml, setup.py, setup.cfg, requirements*.txt, Pipfile, poetry.lock, uv.lock, tox.ini
---
# Python onboarding playbook

## Find the intended toolchain first
- Python version: check `.python-version`, `pyproject.toml` (`requires-python`), `tox.ini`,
  CI workflow files (`.github/workflows/*.yml`), and `Dockerfile`, in that order. If the
  version in the sandbox doesn't satisfy it, log `environment` friction with the exact
  requirement and where it's declared.
- Package manager: `poetry.lock` → poetry, `uv.lock` → uv, `Pipfile.lock` → pipenv,
  `hatch.toml` or `[tool.hatch]` → hatch, otherwise pip. Use the one the repo uses, even if
  the README forgets to mention it, and log `missing_docs` if it doesn't.

## Standard path
1. `python -m venv .venv && . .venv/bin/activate` (keep every later command in the same
   shell line, e.g. `. .venv/bin/activate && pytest -q`, because each command runs in a
   fresh shell).
2. Install the way the docs say. Common forms: `pip install -e ".[dev]"`,
   `pip install -r requirements-dev.txt`, `poetry install`, `uv sync`.
3. Tests: the documented command first; otherwise `pytest -q`, `tox -e py`, or `nox`.

## Friction worth logging
- Extras referenced in docs (`.[dev]`, `.[test]`) that don't exist in `pyproject.toml`.
- Tests needing services (Postgres, Redis) or env vars nobody documented.
- Pinned versions that no longer install on a current Python (wheel build failures).
- `pip install` succeeding but tests failing on an import: a dependency missing from the
  declared list (`missing_dependency`).

## Don't
- Don't `pip install` packages globally with `sudo`, and don't edit `pyproject.toml` or
  `requirements*.txt` to make installs work. Install the missing package ad hoc and log it.
