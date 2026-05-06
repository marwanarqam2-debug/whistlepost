# Contributing

- Python 3.10+, standard library only at runtime.
- One coherent feature per change: domain module, CLI handlers,
  rendering, tests, docs and a changelog entry.
- Schema changes are append-only migrations in `schema.py`; never
  edit a shipped migration.
- Every mutation takes an actor, runs inside `Store.write()`
  (BEGIN IMMEDIATE) and writes an audit row in the same transaction.
- Gates before committing: `ruff check src tests`,
  `ruff format src tests`, `mypy src` (strict), and
  `python -m pytest -q --cov=src/whistlepost --cov-fail-under=90`.
- The dev toolchain pins live in `pyproject.toml` and
  `requirements-dev.txt` (the same five direct pins);
  `requirements-dev.lock` is the hashed, fully-resolved lock
  generated from them for Python 3.12
  (`pip-compile --generate-hashes --output-file=requirements-dev.lock requirements-dev.txt`).
  CI installs from the lock on 3.12 and from the pins elsewhere.
  Regenerate the lock whenever a pin changes.
