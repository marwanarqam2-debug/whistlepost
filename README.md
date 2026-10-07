# Whistlepost

Heritage railway operations in one stdlib-only Python CLI, backed by a single SQLite database.

Whistlepost models the whole operating railway, in books that
check each other rather than merely recording:

**The line and the trains**

- Stations and sections with gradients, speed limits and
  token/block working; locomotives and vehicles with certificates;
  train formations with haulage and brake rules
- Timetabled and special services with single-line conflict
  detection, seasonal patterns, actual running and delay
  attribution, departure boards, journey planning and timetable
  robustness (slack against minimum running time, turnarounds,
  crossing separation, delay absorption)
- A signalman's block register, level crossings, operating
  notices with crew acknowledgement, disruption declaration with
  per-service recovery, protected connections, and an operating-day
  readiness sign-off derived from stock, crew, infrastructure,
  weather and notices

**Passengers and revenue**

- Tickets, group bookings with staged deposit/balance invoicing,
  charters, season tickets and travel passes, reserved seats,
  cycle-van reservations, passenger assistance
- Delay compensation, penalty fares, gift vouchers, lost
  property, catering pre-orders, passenger feedback, parcels with
  a custody chain
- Evidence-based fare reviews that freeze a booking baseline and
  refuse to apply a stale snapshot; load-factor reporting in
  seat-kilometres and revenue per seat-kilometre

**People**

- Crew rostering with route knowledge, rest hours and competency
  expiry; fatigue reporting that folds train turns and duty shifts
  into rest breaches and consecutive days; training and assessment;
  medicals with restrictions; competency succession and key-person risk
- Volunteer duty shifts, recruitment campaigns with a screened
  applicant funnel, retention standing and long-service awards,
  expenses, PPE and uniform issue, period uniforms
- An actor registry: once anyone is registered, only active
  operators and admins may write, and every change is audited

**Stock, infrastructure and safety**

- Maintenance, fitness-to-run exams, overhaul projects and
  sinking funds, locomotive lifecycle cost, hires in and out,
  visiting locomotives with gauging, gala weekends
- Track, structures, earthworks, drainage, fencing and vegetation
  books whose inspections derive verdicts, raise defects and set
  restrictions; signalling assets with reliance derived from test
  currency; winter operations; low-adhesion management
- Incidents, a five-by-five risk register, safety audits with
  corrective actions, controlled documents, safeguarding,
  first aid, fire safety, asbestos, keys and padlocks

**Money and governance**

- Memberships, fundraising appeals, Gift Aid reclaim batches
  that can never double-claim, grants, budgets with variance,
  legacies, sponsorships, auctions, tenancies, insurance,
  retail and cafe sales, a day-end financial close, and a board
  pack folding any period with deltas

**The place itself**

- Station adoption by community groups, museum collection,
  archives, camping-coach lets, filming, school visits, guided
  tours, footplate experiences, heritage bus feeders, car
  parking, photography permits, energy and carbon reporting

Brake continuity, leakage and full tests derive their verdict from vacuum limits and per-vehicle checks, and a failure restricts the locomotive until a passing full test lifts it.
Rule book amendments bind safety-critical roles and derive their outstanding acknowledgement list from the live competency register, so a newly qualified driver appears on it unprompted.
Edmondson ticket stock is controlled like cash: serial ranges never overlap for a station and kind, movements are contiguous from the next serial, and a count variance opens a discrepancy that blocks closing.
Boiler water samples derive their specification verdict from published pH, alkalinity, hardness and TDS limits, and an out-of-specification sample opens a treatment action only a retest can close.
Lineside trespass and crime incidents are placed at exactly one section or station, carry owned follow-up actions that gate closure, and fold into hotspot evidence for fencing budgets.
Every book validates at the boundary, derives state rather than
storing it twice, and writes an audit row for every change.
Observability reporting folds that audit trail into per-book and
per-actor activity, stale books and audit-coverage blind spots.
Exports are checksummed and backups verified before restore.
See `docs/operations.md` for the full operating model.

## Quick start

```bash
pip install .
whistlepost --db line.db init
whistlepost --db line.db --actor "A. Signalman" station add ALP "Alport" --milepost-km 0 --loop --water --coal
whistlepost --db line.db --actor "A. Signalman" station add BEX "Bexhill Road" --milepost-km 6.4 --loop
whistlepost --db line.db --actor "A. Signalman" section add S1 ALP BEX --length-km 6.4 --gradient 75 --speed-limit 40
whistlepost --db line.db line summary
whistlepost --db line.db --json station list
```

Money is integer USD cents, distances integer metres, weights integer
kilograms, times integer minutes after midnight. Every mutation needs
`--actor` and writes an audit row in the same transaction. Exit codes:
`0` answered, `1` negative answer about valid input (conflict, illegal
transition, unfit train), `2` unusable input or environment.

## Configuration

Whistlepost reads one environment variable, `WHISTLEPOST_DB`, for the
database path (see `.env.example`); `--db` overrides it, and without
either `./whistlepost.db` is used. There are no other settings and no
runtime dependencies: Python 3.10+ standard library only.

## Architecture

The code is layered so domain rules never depend on presentation:

- `values.py` — exact parsing/formatting (money as integer cents,
  metres, kilograms, minutes after midnight); no floats for money.
- `store.py` + `schema.py` — SQLite persistence. Every mutation runs
  in one `BEGIN IMMEDIATE` transaction and writes its audit row in
  the same transaction. Schema changes are append-only migrations;
  a database from any earlier version upgrades in place.
- Domain modules (`trains.py`, `tickets.py`, `disruption.py`, …) —
  one per operating area, each stating its rules in its docstring,
  validating at the boundary and deriving state rather than storing
  it twice. Typed errors carry stable codes and the exit-code
  contract above.
- `handlers_*.py` — thin `argparse` translation only; shared
  argument helpers live in `handler_helpers.py`.
- `render.py` — human tables or `--json` from the same payload dicts.
- `structured_logging.py` — opt-in JSON-lines operational log
  (`WHISTLEPOST_LOG`) mirroring the audit trail.

## Your data

```bash
whistlepost --db line.db --actor "A. Signalman" export line-export.json
whistlepost --db fresh.db init
whistlepost --db fresh.db --actor "A. Signalman" import line-export.json
whistlepost --db line.db --actor "A. Signalman" backup line-backup.db
whistlepost --db line.db --actor "A. Signalman" restore line-backup.db
whistlepost --db line.db health
```

Exports are checksummed JSON (SHA-256 over every table) and import
only into a fresh, empty database, all-or-nothing. Backups use
SQLite's backup API; restore verifies integrity and schema before
replacing anything and keeps the replaced database beside the new
one. Export and backup files contain personal data and are created
`0600`; neither overwrites an existing file silently.

## Development

```bash
pip install -e ".[dev]"
ruff check src tests && ruff format src tests
mypy src
python -m pytest -q --cov=src/whistlepost --cov-fail-under=90
```

See `docs/operations.md` for the operating model and `CHANGELOG.md`
for release history.

## License

MIT — see `LICENSE`.
