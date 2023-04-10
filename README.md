# Whistlepost

Heritage railway operations in one stdlib-only Python CLI, backed by a
single SQLite database. Whistlepost models the line (stations and
sections with gradients, speed limits and token/block working),
locomotives and vehicles with certificates, train formations with
haulage and brake rules, timetabled and special services with
single-line conflict detection, crew rostering, tickets, group
bookings with staged deposit/balance invoicing, charters and invoicing, maintenance, inspections,
memberships, retail, incidents, special-event trains, seasonal timetable patterns, actual running and delay attribution, volunteer duty shifts,
weather-related speed restrictions, season
tickets/travel passes, lost
property, delay compensation, gift vouchers, penalty fares, passenger assistance, cycle van reservations, catering pre-orders, passenger feedback and complaints, training and competency assessment, volunteer expenses, lineside photography permits, reserved seats, a parcels office with
priced carriage and a custody chain, operating notices with crew
acknowledgement and service readiness checks, a signalman's block
register for token sections, level crossings with fault and inspection books, fundraising appeals with pledges and refunds, a shed book of steamings and boiler washouts, fitness-to-run exams signed by fitters, overhaul projects with milestones and budgets, locomotive hires in and out, insurance policies and claims with aggregate cover limits, station tenancies with monthly rent periods and deposit settlement, crew medicals with restrictions and service checks, a museum collection with accessioned artefacts and loans out, station car parking with permits and bay rules, disruption declaration with per-service recovery decisions and passenger announcements, protected connections held for a late inbound, and reporting — with an audit row for every change.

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
