# Whistlepost

Heritage railway operations in one stdlib-only Python CLI, backed by a single SQLite database.

Whistlepost models:

- The line (stations and sections with gradients, speed limits and token/block working), locomotives and vehicles with certificates, train formations with haulage and brake rules, timetabled and special services with single-line conflict detection
- Crew rostering, tickets, group bookings with staged deposit/balance invoicing, charters and invoicing, maintenance, inspections, memberships, retail, incidents, special-event trains, seasonal timetable patterns, actual running and delay attribution, volunteer duty shifts, weather-related speed restrictions
- Season tickets/travel passes, lost property, delay compensation, gift vouchers, penalty fares, passenger assistance, cycle van reservations, catering pre-orders, passenger feedback and complaints, training and competency assessment, volunteer expenses, lineside photography permits, reserved seats
- A parcels office with priced carriage and a custody chain, operating notices with crew acknowledgement and service readiness checks, a signalman's block register for token sections, level crossings with fault and inspection books
- Fundraising appeals with pledges and refunds, a shed book of steamings and boiler washouts, fitness-to-run exams signed by fitters, overhaul projects with milestones and budgets, locomotive hires in and out, insurance policies and claims with aggregate cover limits, station tenancies with monthly rent periods and deposit settlement, crew medicals with restrictions and service checks, a museum collection with accessioned artefacts and loans out, station car parking with permits and bay rules
- Disruption declaration with per-service recovery decisions and passenger announcements, protected connections held for a late inbound, operating-day readiness sign-off derived from stock, crew, infrastructure, weather and notices, a day-end financial close reconciling every money book to the counted cash
- A safety audit programme with severity-bound corrective actions, controlled documents with version approval and per-person acknowledgement by audience role, grant funding with match rates and claims against eligible spend, annual budgets by cost centre with commitments, revisions and variance, Gift Aid declarations with retrospective cover and reclaim claim batches that can never double-claim a payment, PPE and uniform issue with size stock, safety inspections and replacement rules, a key and padlock register with copy caps, holder verification and rekeying after a loss
- A yard book of sidings with metre capacities, inspection-blocked roads, ordered placements and planned shunt moves completed only on a passed brake test, water columns with sampled hardness/pH/chloride verdicts gating dosed boiler fills from a tracked treatment-chemical stock, carriage cleaning and turnaround jobs whose windows must fit the derived work, with per-vehicle tasks, re-cleaned failures and quality-scored sign-off, a structures book of bridges, tunnels, culverts and retaining walls with general, principal and scour examination clocks, severity-derived defect due dates and traffic restrictions, and remedial works that close the defect they were planned for
- Lineside vegetation zones that may not overlap on a side, with derived survey verdicts, nesting-season and protected-species work gates, re-survey after clearance and leaf-fall adhesion risk per section, a signalling asset book of boxes, frames, signals, points and track circuits tested on per-kind clocks, where a failed test raises a fault at once and reliance is derived from test currency and open faults, an earthworks book of embankments, cuttings and rock faces that may not overlap on a side, with measured inspections deriving their verdict, a failure raising a defect at once, severity-derived due dates and section restrictions, and remedial works that close their defect and leave the slope owing a re-inspection, a boundary fencing book whose inspection clock is set by what lies beyond the fence -- livestock and footpaths quarterly, hedges yearly -- with counted inspections deriving their verdict, a failure raising a breach at once, breaches closed in two honest stages from temporary to permanent repair, and renewal planned by the metre with its cost per metre derived, a permanent way book of track lengths that may not overlap on a section, walked on a clock set by rail, sleepers and age, with measured gauge, twist, broken-sleeper and head-wear inspections deriving their verdict, a failure raising a defect at once, severity-derived section restrictions, and works counted in metres or sleepers that close the defect they were planned for and leave the length owing a re-inspection
- A fire safety book of extinguishers, alarm points, emergency lights and hose reels standing at stations, on locomotives and in vehicles, each kind on its own routine and service clocks, with failed checks raising defects at once, discharges taking an extinguisher out of use until a service check passes it back, and station drills deriving their verdict from who got out and how long it took, a waste book of streams and sealed containers by category, deposits that may not overfill, storage clocks by kind, licensed carriers whose expiry is checked at the gate, hazardous collections only with a consignment note, and contamination that honestly taints the recycling rate, a radio book of handsets, base sets, mobiles and repeaters, fitness derived from weekly checks, battery and open faults, handsets issued to one named person only when fit, failed checks and damaged returns raising faults that repair alone does not clear, and section-by-section coverage tests naming the dead spots
- Turntable turning with fit and wind rules, lifting equipment exams and planned lifts, lamp room issues and paraffin stock, a filming book of location shoots with recces, exclusive location days, requirements, compliance gates and a fee ledger, a school visits book with band ratios, safeguarding and risk gates, session timetables and facilitator clash checks, utility meters, solar generation and carbon reporting, protected-species restrictions, licences and works clearance, archive accessions, conservation, loans and digitisation, heritage bus feeder routes with connection-checked trips, driver-hours and capacity-gated bookings, legacy pledges and estate administration with restricted-fund allocations, asset sponsorship and naming agreements with instalments, plaques and benefits, railwayana auction sales with consigned lots, paddle bidders, proxy absentee bidding, hammer settlement, buyer payments and second-person seller payouts, camping-coach holiday lets with seasonal rates, booking deposits, damage holds and turnarounds, an asbestos register with scored surveys, licensed removal and work-permit checks, heritage engineering apprenticeships with workshop rotations, off-the-job training, funding instalments, gateway checks and independent end-point assessment, lineside drainage assets with risk-banded inspections, clearance jobs and flood events, safeguarding disclosure checks, cleared roles and a concern log, first-aid units with check intervals, uses and qualified first aiders, a paint shop book of liveries, batches, booth bookings and staged repaint jobs, volunteer bothy rooms and beds with deposits, key issue and cleaning turnarounds, footplate experiences with deposit, balance and notice-based refunds, lineside telegraph/telephone circuits with measured tests and derived reliance, drone flights with pilot competency, insurance and timetable clash checks, guided shed, signal-box and yard tours with party bookings, period uniforms with deposits, laundry and loss charges, lineside patrol routes, findings and follow-up actions, visiting locomotives with gauging, insurance and settlement, gala weekends with rostered locomotives, rover tickets and settlement, failed-train rescue operations with token authority and passenger reconciliation, low-adhesion and leaf-fall management with temporary speed restrictions, sandite treatment runs gated on sander checks and delay attribution, boiler washout jobs with stage gates, inspection findings that raise defects, and water-treatment tests that shorten the washout interval, loading-gauge clearance assessments and gauging runs, on-train event recorders with overspeed analysis, detonator stores with ledger accounting and misfire handling, a ballast and sleeper renewal book with ledger-derived stockpiles, renewal jobs, profiles, tamping and spoil, a wheelset and tyre book with profile measurements, condemning limits, lathe turning, axle testing and wear forecasts, a winter operations book with readiness plans, snowploughs, points heaters, de-icer ledger, standby rosters and clearance runs, a board pack that folds any period across operations, passengers, retail, membership, charters, invoicing, safety, maintenance, people and fleet with the previous period and deltas alongside, a fleet availability forecast that folds boiler certificates, exam dates, open defects and workshop bookings into a per-asset weekly verdict against the timetable's requirement, published as a frozen snapshot whose drift from the last forecast is named asset-week by asset-week, a volunteer recruitment pipeline of role-targeted campaigns and a screened, inducted, trialled applicant funnel whose acceptance joins the crew book in the same transaction, with waitlisting at target, reasoned rejections and source-yield reporting, a volunteer retention book that derives standing from completed shifts and rostered turns, chases quiet and never-active volunteers, presents long-service milestone awards and records check-ins with follow-ups, a locomotive lifecycle book that folds fuel, workshop, overhaul, steaming and service records into cost per kilometre, with overhaul sinking funds whose releases pay only against real project spend, evidence-based fare reviews that freeze a booking baseline, project proposals under a stated elasticity with sensitivity, and refuse to apply a stale snapshot, departure boards and journey planning derived from the service book, with interpolated intermediate calls, cancelled trains kept on the board, and one-change options honouring a minimum connection, a risk register scoring hazards five-by-five against incident categories, with controls, residual-risk reviews and closure gates for high residual risk, competency succession that derives per-role depth and key-person risk from the crew book, with mentor-paired plans that complete only when the competency is held, load-factor reporting that folds formation capacity, bookings and station distances into load percentage, seat-kilometres and revenue per seat-kilometre, naming sell-outs and near-empty services, station adoption by community groups with committed tasks, recorded volunteer hours and independent inspections, checksummed export/import and verified backup/restore, and reporting — with an audit row for every change.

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
