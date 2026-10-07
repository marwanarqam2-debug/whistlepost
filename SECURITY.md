# Security

## Model

Whistlepost is a local CLI over one SQLite file. There is no
server and no network listener. `--actor` is an attribution label
recorded in the audit trail, not an authentication credential --
but once the actor registry holds anyone (`actor add NAME --role
admin|operator|viewer`, schema v114), writes are authorised
against it: only registered, active operators and admins may
change anything, viewers may write nothing, and a refused change
rolls back whole. The first actor registered must be an admin,
only admins manage the registry, and the last active admin can
neither be suspended nor demoted. An empty registry keeps the
original free-text attribution, so existing databases keep
working until the railway chooses to register its people -- or
an admin sets the actor policy (`actor policy set
--require-registry`, schema v120), after which an empty registry
refuses every write except registering the first admin, so a
fresh database can be locked before it is handed over.

That is authorisation, not authentication: there is still no
credential, so it stops honest mistakes and casual misuse, not a
determined person with the database file. Treat the database
file itself as the security boundary:

- Database, export and backup files are created `0600` and are
  never overwritten silently. They contain personal data (bookings,
  memberships, crew medicals, accounts) — store and move them like
  it, and never attach a live database to a bug report.
- Keep the file on storage only the railway's operators can read.
  For shared use, run Whistlepost under a dedicated OS account and
  let filesystem permissions decide who may write.
- Backups are verified (integrity check, schema version, table
  inventory) before a restore replaces anything, and the replaced
  database is kept, not deleted.

## Input handling

All SQL is parameterised; the few dynamic identifiers come from
closed literals and pass an allowlist (`identifiers.py`). Money,
distances, weights and times are parsed exactly (no fractional
cents, no float money) and every domain validates its inputs and
state transitions before writing. Imports are checksummed
(SHA-256) and refuse damaged, edited or schema-mismatched files.

## Dependencies

The runtime is Python standard library only. The pinned dev
toolchain (pytest, ruff, mypy, pip-audit) is audited with
`pip-audit` in CI and kept current by Dependabot.

## Supported versions

Only the latest release is supported. Schema migrations are
append-only, so upgrading never requires exporting and re-importing.

## Reporting

Report security issues privately to the maintainer named in
`pyproject.toml`, with a minimal reproduction against a throwaway
database — never a live one.
