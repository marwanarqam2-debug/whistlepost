# Changelog

## 1.31.0 - 2026-12-25

- Actor policy (schema 120): `actor policy set --require-registry`
  makes an empty registry refuse every write except registering
  the first admin, so a fresh database can be locked before
  handover; only admins change the policy once anyone is
  registered
- Structured operational logging: `WHISTLEPOST_LOG` (file path or
  `stderr`) mirrors every mutation and refused command as JSON
  lines; unset, nothing is logged

## 1.30.0 - 2026-12-25

- Verified grade-fix round: one shared `station_code` in lookups
  (energy, parcels, rescues and winter operations each defined
  their own), codes-aware `person_code`
- Trespass list/report views batch places, reporters, owners and
  actions into a constant number of queries instead of per-row
  lookups
- `Store.authorize` caches the actor-registry size keyed by
  `PRAGMA data_version`; `next_code` is one aggregate query over
  the code index instead of fetching every matching code

## 1.29.0 - 2026-12-25

- Lineside trespass (schema 119): incidents by kind at exactly one section or station, with trains affected, delay and police reference
- Owned follow-up actions (fence repair, signage, patrol) that gate incident closure
- No-further-action closure requires a stated reason
- Hotspot report: repeated places in a window, overdue actions, operational cost

## 1.28.1 - 2026-12-25

- Fix boiler-water table names colliding with the water-column book and the alkalinity limit scale

## 1.28.0 - 2026-12-25

- Boiler water treatment (schema 118): samples per steam locomotive with integer-exact pH, alkalinity, hardness and TDS
- Specification derived from published limits; diesels refused
- Out-of-specification opens one treatment action; dose, blowdown and washout recorded against it
- Only a later in-specification retest closes the action; overdue and in-spec-rate report

## 1.27.0 - 2026-12-25

- Edmondson ticket stock (schema 117): serial-range books per station and ticket kind with face value
- Issue and spoil movements contiguous from the next serial, so gaps cannot be written down
- Physical counts compared with the book; a variance opens a discrepancy resolved with a reason, never by editing the count
- Serial ranges never overlap for a station and kind, even across closed books; low-stock and face-value report

## 1.26.0 - 2026-12-25

- Rule book amendments (schema 116): drafted against bound safety-critical roles, issued with an effective date
- Acknowledgements only from active people holding a live competency in a bound role; late ones flagged
- Outstanding list derived from the competency register, so new qualifiers appear automatically
- An acknowledged amendment is superseded by its replacement, never quietly withdrawn; report of in-force gaps

## 1.25.0 - 2026-12-25

- Brake tests (schema 115): continuity, leakage and full tests with derived verdicts from vacuum creation and leak limits
- Per-vehicle cylinder, handbrake and piston-travel checks on full tests
- A failed test restricts the locomotive; only a passing full test lifts the restriction
- Report of restricted, stale-pass and retest-awaiting locomotives with window pass rate

## 1.24.0 - 2026-12-25

- Observability: the audit trail folded into per-book and per-actor activity, busiest days, stale books and audit-coverage blind spots (tables with rows but no audit entries), plus database metrics -- as-of is a stated parameter, never a hidden today, and row counts come from one batched query

## 1.23.0 - 2026-12-25

- Timetable robustness: scheduled duration against minimum running time from section limits and locomotive maximum (restricted sections capped), slack minutes and percent, same-formation turnaround margins, opposing single-line crossing separation estimated by interpolating booked times, and delay absorption from actuals -- thresholds as stated parameters, two batched queries

## 1.22.0 - 2026-12-25

- Crew fatigue: train turns (at actual times where recorded) and duty shifts folded per person into minutes, days worked, longest consecutive run, heaviest rolling seven days, night turns and rest breaches between consecutive turns however they were booked, with thresholds as stated parameters

## 1.21.2 - 2026-12-25

- Quality: winter ice, suspension and review lists resolve station, section, person, plan and clearance-run codes through one batched CodeBook query per table instead of per row, and review actions load in one query for the whole list; a trace test holds the query count constant as rows grow

## 1.21.1 - 2026-12-25

- Quality: the README feature wall is now grouped by operating area -- line and trains, passengers and revenue, people, stock and safety, money and governance, the place itself -- so the surface can be navigated
- Quality: requirements-dev.lock pins the whole dev toolchain with hashes, generated from requirements-dev.txt; CI installs from the lock on Python 3.12 and CONTRIBUTING.md says how to regenerate it

## 1.21.0 - 2026-12-25

- Actor registry: who may write, in what role -- admin, operator or viewer -- with the first actor an admin, only admins managing the registry, and the last active admin protected from suspension and demotion (schema v114)
- Once anyone is registered, every mutation is authorised at its audit write inside the same transaction: unregistered, suspended and viewer actors are refused and the change rolls back whole; an empty registry keeps the original free-text attribution
- The report names dormant actors and pre-registry audit history; SECURITY.md states plainly that this is authorisation, not authentication

## 1.20.1 - 2026-12-25

- Quality: the verbatim _require_active copies in seven books, _require_any_competency in two and _bucket_sums in two now live once in crew.py and lookups.py, with the refusal wording unchanged
- Quality: fresh databases start at 1 KiB pages and land the whole schema in one transaction, so an empty database is a third of its former size and creation is one fsync instead of one per migration; upgrades keep per-migration transactions
- Quality: the render test asserts the missing-cell dash on the row itself instead of an either-way assertion

## 1.20.0 - 2026-12-25

- Station adoption: one live community group per station with a named lead, committed tasks that record volunteers and minutes on completion, and independent inspections the lead cannot self-award (schema v113)
- The report lists unadopted stations, overdue tasks, volunteer minutes and stale or missing inspections; a group ends only with no planned tasks outstanding

## 1.19.0 - 2026-12-25

- Load factor: formation capacity, bookings and station distances folded per service into load percentage, seat-kilometres offered and filled, and revenue per seat-kilometre
- Cuts by kind, weekday, departure band and locomotive, with sell-outs and near-empty services named and a fullest-services ranking

## 1.18.0 - 2026-12-25

- Competency succession: per-role depth derived from in-date active holders with critical/thin/healthy verdicts, sole holders and key people named (schema v112)
- Succession plans pair a candidate with a mentor who holds the role, and ready is granted only once the candidate's competency is on the book; uncovered thin roles and overdue plans are flagged

## 1.17.0 - 2026-12-25

- Risk register: hazards scored five-by-five with incident-book categories, controls by kind, and reviews that re-score residual risk and move the review date on (schema v111)
- A high or extreme residual risk cannot close -- mitigate or accept by name -- and the report flags overdue reviews and incident categories with no live hazard

## 1.16.0 - 2026-12-25

- Departure boards and journey planning derived from the service book: station boards with distance-interpolated intermediate calls, cancelled trains kept on the board, next catchable trains, and the whole day's calling patterns
- Journey options direct or with one change, earliest arrival first, honouring a minimum connection time at the change station

## 1.15.0 - 2026-12-25

- Fare reviews: a baseline window frozen from paid and checked-in bookings, proposals projected with a stated demand elasticity and a sensitivity table, and a 50% single-review guardrail per fare (schema v110)
- Only an approved review applies, applying refuses a stale snapshot (fare repriced or retired since drafting), and sold tickets keep their snapshot prices

## 1.14.0 - 2026-12-25

- Locomotive lifecycle cost: fuel issues, completed workshop jobs, overhaul spend, steamings and completed services folded per locomotive into period cost, cost per kilometre and cost per steaming, with a fleet league table (schema v109)
- Overhaul sinking funds: one active fund per locomotive with straight-line pace against its cycle, releases paid only against real overhaul-project spend on the same engine, and closing only at a zero balance

## 1.13.0 - 2026-12-25

- Volunteer retention: activity derived from completed duty shifts and rostered train turns into per-person standing (active/quiet/never active), an at-risk chase list that spares anyone with a turn booked, and cohort retention by joining year (schema v108)
- Long-service awards present once per milestone after its anniversary, and check-ins record return plans, mentor pairings and exit interviews with follow-up dates that surface when overdue

## 1.12.0 - 2026-12-25

- Volunteer recruitment: role-targeted campaigns with a screened, inducted and trialled applicant funnel, every stage change evented (schema v107)
- Acceptance joins the crew book in the same transaction, a filled campaign waitlists instead of over-recruiting, closing with undecided applicants refuses or withdraws them on the record, and the report derives funnel conversion, source yield, median days to acceptance and stale applicants

## 1.11.0 - 2026-12-25

- Fleet forecast: boiler certificates, exam dates, open defects and workshop bookings folded into a per-asset weekly verdict (available/at risk/unavailable) against the timetable requirement, with shortfall weeks counted (schema v106)
- Forecasts publish as frozen snapshots, superseding the previous forecast for the same horizon, and compare names every asset-week that drifted between two snapshots

## 1.10.2 - 2026-12-25

- Quality: block register and fencing list resolve foreign keys in batched queries (constant query count, trace-tested) instead of per-row lookups
- Quality: the last three private _rows copies (adhesion, recorders, washouts) now use the shared lookups.child_rows

## 1.10.1 - 2026-12-25

- CI: tag-driven release workflow builds sdist and wheel, smoke-tests the
  wheel in a clean environment and publishes artefacts with checksums

## 1.10.0 - 2026-12-25

- Board pack: any period folded across operations, passengers, retail,
  membership, charters, invoicing, safety, maintenance, people and fleet,
  with previous-period deltas and an attention list (`board pack`)

## 1.9.1 - 2026-12-25

- Quality: one shared copy of person-code, month-addition and moment helpers
  (lookups/values) instead of per-domain re-implementations

## 1.9.0 - 2026-12-25

- Winter operations: readiness plans derived from ploughs, heaters, water points and de-icer stock
- Forecast-triggered standby, snow clearance runs, suspension and reopening gates, post-event reviews

## 1.8.0 - 2026-12-25

- Wheelsets and tyres: profile measurements judged against condemning limits, restrictions, fitting and atomic swaps
- Lathe turning, ultrasonic axle tests, bearing exams, wear-rate forecasts and condemnation with witness

## 1.7.0 - 2026-12-25

- Ballast and sleeper renewal: approved sources, weighbridge deliveries, ledger stockpiles, renewal jobs with possession and profile gates
- Tamping, settlement, excavation and spoil accounting with exact cent costs

## 1.6.1 - 2026-12-25

- Detonators CLI test reads the weather observation code from the nested observation payload.

## 1.6.0 - 2026-12-25

- Detonators: explosives stores and batches with expiry, ledger-only stock accounting, FEFO issues to competent crew, fog-working and protection use with misfire workflow, quarantine and witnessed disposal, inspections and stocktakes with discrepancy freeze (schema v102).

## 1.5.0 - 2026-12-25

- Event recorders: recorder units fitted to locomotives with calibration due dates, verified downloads with checksum and coverage-gap accounting, analysed events (overspeed against section limits, harsh braking, AWS/TPWS interventions, overruns, SPADs) with severity floors, review workflow linked to incidents and defects, and overspeed league reporting (schema v101).

## 1.4.1 - 2026-12-25

- Gauging: a fresh assessment now supersedes the pair's stale assessment too, not only a current one, so the register never shows two live verdicts for one profile over one section.

## 1.4.0 - 2026-12-25

- Gauging: vehicle/locomotive loading-gauge profiles with examiner approval, structure clearances with re-survey due dates, worst-margin clearance assessments with derived speed restrictions, manual restrictions, route clearance checks, and physical gauging runs whose foul findings raise safety defects (schema v100).

## 1.3.1 - 2026-12-25

- Washout stage-parser typing fix (mypy strict) and stage-duration test now records the fresh water test before the early-return attempt

## 1.3.0 - 2026-12-25

- Boiler washout jobs built on the shed book: due by steaming days or calendar, stage-gated drain/plugs/wash/inspect/refill/steam-test/return
- Inspection findings with severity floors; critical findings raise safety defects and block refill and return
- Water-treatment tests with derived verdicts; consecutive out-of-spec results shorten the next interval

## 1.2.0 - 2026-12-25

- Low-adhesion reports with assessment, severity-capped temporary speed restrictions and supersede rules
- Sandite treatment runs gated on locomotive fitness, blocking defects, fresh sander checks and route knowledge, gel quantity derived from section length
- Retest clearance lifts restrictions; delay attribution totals by section, season and cause with worst-section ranking

## 1.1.2 - 2026-12-25

- Shared helpers: lookups.person_code and lookups.child_rows replace the copy-pasted _person_code/_rows/_children in apprentices, documents, ecology, galas, rescues and visitors; child_rows validates table, foreign-key and order identifiers against the allowlist (the apprentices _children interpolated them unchecked)
- values.add_months replaces five identical _add_months copies; stored-date parsing now calls store.parse_stored_date directly instead of per-module _parse/_d wrappers

## 1.1.1 - 2026-12-25

- Rescue CLI flow test now grants route knowledge through the route-knowledge command

## 1.1.0 - 2026-12-25

- Failed-train rescues: reported to assessed to dispatched to coupled to hauled clear to reopened
- Single-line token, pilotman and block authority with expiry gating every movement
- Rescue locomotive fitness, gradient-reduced haulage and braked-ratio checks
- Passenger detrainment reconciliation, welfare checks and onward transport
- Knock-on cancellations with refund liability, rescue costs and settlement close gates

## 1.0.0 - 2026-12-25

- Gala weekends: draft to published to running to closed with readiness gates
- Home and visiting locomotives rostered with fitness, insurance and double-rostering checks
- Gala timetable slots with section, platform and locomotive conflict detection
- Rover ticket products with daily capacity, refund tiers and wristband check-in
- Crew shifts with competency, rest and weekly-hours rules; settlement and hire-fee close gate

## 0.99.0 - 2026-12-25

- Visiting locomotives: hire-in agreements with owner, transport movements, insurance spanning the visit and deposit
- Route availability assessed per section by axle load and gauging verdict with permitted speeds
- Arrival and first-steaming gates: papers in date, overall gauging passed, home pilot recorded
- Running days charged with coal and water, damage liability split, cancellation tiers, extension and settlement

## 0.98.0 - 2026-12-25

- Lineside patrols: routes over section chainage with daily to monthly due-date series and grace
- Walkers need an in-date competency, no person or possession clashes, plan schedules a range all-or-nothing
- Completion by covered distance and pace, partial and missed rules, severe-weather cancellation
- Findings raise severity-timed follow-up actions with evidence closure, due list and compliance report

## 0.97.0 - 2026-12-25

- Period uniforms: garment catalogue by kind and size with stock, replacement and cleaning costs
- Issues checked against in-date role competencies, one open garment per kind, deposits paid in instalments
- Returns with damage/loss charges capped at replacement cost, deposit refunds net of charges, laundry cycle before reissue
- Size exchange carrying the deposit, write-offs, retire guards, due list and deposits/charges report

## 0.96.0 - 2026-12-25

- Guided tours: shed tours, signal-box visits and yard walks led by a guide holding the kind's competency in date, with capacity caps, minimum ages and minimum group sizes
- Party bookings at per-head prices with quarter-price deposits, refund by notice, possession checks on yard sections, and completion only when confirmed bookings are paid in full

## 0.95.0 - 2026-12-25

- Drone flights: registered pilots holding in-date drone_pilot competency, commercial insurance covering the flight date, and purpose envelopes for filming/inspection/survey altitude, distance and duration
- Flights are refused over live timetabled services (with buffer) at request and again at approval; neighbouring land needs recorded consent; approval only by a station master who is not the pilot

## 0.94.0 - 2026-12-25

- Lineside wire circuits: block bells, telephones and telegraph pairs between stations, with measured insulation/loop/battery tests and per-kind derived verdicts
- A failed test raises a fault with severity-derived due date; reliance is derived from last passing test and open faults, and pair reliance answers whether a working bell or phone links two boxes

## 0.93.0 - 2026-12-25

- Footplate experiences: steam driving/firing and diesel cab rides beside a named instructor on a named locomotive, with fitness and competency checked at booking, reschedule and completion
- Staged money: quarter-price deposit to confirm, full payment to complete, refunds by notice period; overlap and minimum-age rules enforced

## 0.92.0 - 2026-12-25

- Volunteer bothy: rooms with fire-limit occupancy, beds and bookings tied optionally to volunteer shifts
- Key deposits paid before check-in, deductions with reasons and refunds on check-out or cancel
- Cleaning turnarounds derived from checkout versus cleaning times; dirty rooms refuse check-in

## 0.91.0 - 2026-12-25

- Paint shop: liveries, paint batches with shelf-life expiry and quarantine, spray booths with clash-checked bookings
- Staged repaint jobs per vehicle/locomotive with ordered stages, skippable lining/signwriting and mandatory QC sign-off
- Batch use decrements stock and refuses expired, quarantined or paint-type-mismatched paint

## 0.90.0 - 2026-12-25

- First-aid book: AEDs, kits, burns kits and eyewash units with pad/battery/contents expiry tracking
- Unit checks on interval with overdue reporting; using an AED takes it out of service until pads are replaced
- Qualified first aiders with certificate expiry and cover reporting

## 0.89.0 - 2026-12-25

- Safeguarding: disclosure checks by level and barred list, one live check per person, newer checks superseding older ones.
- Roles declare their requirements -- Santa and education need enhanced barred-list checks for children, the designated lead both lists and level 3 training -- and assignment is refused with every unmet reason listed.
- Revoking a check names the live assignments it leaves uncovered, and the due list keeps naming them until they are covered or ended.
- Concerns: high and critical cases must be referred to the statutory body before closure; closure always records the outcome.

## 0.88.0 - 2026-12-25

- Lineside drainage: culverts, ditches, catchpits, outfalls and drain runs placed by section and milepost, refused outside their section.
- Inspections grade silt and condition; the worse signal sets the next due date (90 days urgent, a year watch, two years sound) and recommends clearance.
- Clearance jobs are planned once per asset and kind, and completing one records the silt actually removed so risk lists drop at once.
- Flood events carry depth and line-closed minutes; a major flood must record its closure, and resolution needs a cause.

## 0.87.0 - 2026-12-25

- Consolidate the duplicated coded-record lookup from ten domain modules into store.get_record, with parse_stored_date alongside it; behaviour is unchanged (case-insensitive codes, numeric id fallback, named not-found errors) and the shared helpers carry their own tests.

## 0.86.0 - 2026-12-25

- Added heritage engineering apprenticeships: programmes with funding-band caps, prior-learning reductions, mentor capacity, breaks in learning that shift the derived planned end, and withdrawal that stops funding.
- Added workshop rotations with supervisor sign-off, monthly off-the-job hours against the required percentage, progress reviews with derived due dates, and English/maths recording.
- Added the apprenticeship funding ledger (monthly instalments to the cent, employer co-investment split, break pro-rating, withheld completion payment) plus the gateway gate and independent end-point assessment with resit rules.

## 0.85.0 - 2026-12-25

- Added an asbestos register: management, refurbishment and demolition surveys of stations, locomotives, vehicles, structures and buildings, with materials scored by derived material and priority assessments into risk bands that set the recommended action and reinspection interval.
- Samples confirm presumed materials, and downgrading to not-asbestos needs a none-detected sample cited by a second person; management actions, reinspections with history, and a due list keep the register current.
- Licensed removal jobs enforce contractor licensing, fourteen days' notification, enclosures and clearance with air test and waste consignment before a material is marked removed, and a permit check gates intrusive work at any location.

## 0.84.0 - 2026-12-25

- Add camping coaches: converted carriages at stations let by the night, with seasonal peak/off-peak rates, berths and facilities, and out-of-service closures that refuse to overlap held bookings.
- Bookings run enquiry to reserved (seven-day hold) to confirmed with the price frozen at confirmation, a 25% deposit, balance plus a refundable damage hold due before arrival, tiered cancellation refunds, and no-show handling.
- Check-in needs the bill settled and the turnaround (cleaning, linen, gas and water) signed off; check-out settles damage against the hold with second-person approval above $50, and occupancy/revenue reporting runs by coach and month.

## 0.83.0 - 2026-12-25

- Railwayana auction sales (draft to settled) with terms frozen at cataloguing, consigned lots with estimates and reserves, and reserve moves after cataloguing reserved to a second person
- Paddle bidders with a published increment table and genuine proxy absentee bidding; sellers cannot bid on their own lots and ceilings are never exposed
- Hammer-frozen premium, commission and lot-fee splits to the cent, partial buyer payments without overpay, collection gated on payment in full, seller payouts only after the buyer pays and never by whoever closed the sale, plus settlement report and overdue due list

## 0.82.0 - 2026-12-25

- Sponsorable assets (locomotive, vehicle, station, structure, signal box) with exclusive or shared tiers and a frozen rate card; availability derived from occupying agreements
- Agreements with exclusivity and shared-cap overlap rules, naming rights on exclusive deals only, instalment schedules splitting to the cent and activation gated on the first instalment
- Benefit allowances by fee band per agreement year without rollover, plaque approval by a different actor, renewal windows and derived overdue and annualised income

## 0.81.0 - 2026-12-25

- Legacy pledges by kind (pecuniary, residuary share, specific asset) with restriction categories, matured only when an estate opens
- Estates through probate to distribution with interim receipt caps, final entitlement, costs and contested branch returning to its prior state
- Restricted allocations capped by the derived unallocated balance, spends that cannot overspend, write-off approval by a different person and recognition thresholds

## 0.80.0 - 2026-12-25

- Heritage bus feeder routes with sequenced stops, derived readiness and implied-speed checks; suspended routes take no new trips and retirement is refused with future trips
- Buses and drivers gated on test, insurance, licence and medical expiry at the trip date, with daily driving caps, rest gaps and overlap checks re-verified at departure
- Trips optionally connect to a timetabled train with a derived connection window; bookings freeze distance-banded fares and cannot exceed seats or wheelchair spaces, with disruption swaps under the same gates

## 0.79.0 - 2026-12-25

- Add archives domain: storage locations with derived occupancy and environmental readings
- Artefacts with condition, valuation and derived insurance; conservation treatments with cost ledger
- Outward loans gated on insurance cover and condition checks, digitisation and deaccession approval

## 0.78.0 - 2026-12-25

- Add ecology domain: habitat sites, species records and seasonal restriction windows
- Works clearance gated on licences and completed mitigation, invasive stands with eradication rules
- Condition surveys with review dates, due list and ecology report

## 0.77.0 - 2026-12-25

- Add energy domain: supply meters with monotonic/rollover readings and frozen tariff costs
- Bills reconciled against readings, solar arrays with performance ratios, versioned carbon factors
- Efficiency projects verified from metered savings, spike anomalies and a due list

## 0.76.0 - 2026-12-25

- Education book: programmes by age band with derived adult ratios and per-pupil fees
- Visits gated on capacity, ratio, risk assessment, safeguarding lead and deposit before confirmation
- Session timetables with facilitator clash checks, cancellation tiers, refunds and teacher feedback

## 0.75.0 - 2026-12-25

- Filming book: shoots from enquiry through recce, quote, confirmation, shooting and wrap to a settled final account
- Exclusive location days cannot clash at a station; requirements, insurance and risk assessment gate confirmation
- Deposit, balance and refund ledger that never overpays, with cancellation tiers by notice

## 0.74.0 - 2026-12-25

- Shared require_choice in values, replacing five verbatim copies
- next_code moved from billing to store, derived from the highest existing suffix so deletions cannot cause a collision, with identifier and prefix validation
- Section listing batches station codes in one query instead of one per section
- README feature list grouped into bullets; mangled operations sections repaired

## 0.73.0 - 2026-12-25

- Lamps stand in the lamp room by kind -- tail, head, signal, hand and platform -- oil or electric, each at its home station with a service clock by kind
- Fitness is derived: in service, a passed service in date with wick trimmed and fuel or battery worth the trip, and no open defect; a failed service raises a defect and only a passed service proves the lamp back
- Only fit lamps are issued, to one named holder and optionally to a train, one tail and one head lamp per service, and platform lamps never leave; issuing an oil lamp draws its top-up from the home station paraffin ledger, and short stock blocks the issue
- Returns record condition -- damaged raises a defect, empty or flat takes the lamp out until serviced; deliveries credit the ledger with cost, and the due list names unfit lamps and low paraffin

## 0.72.0 - 2026-12-25

- Lifting kit is registered at a station by kind -- mobile and jib cranes, gantry, chain block, slings and shackles -- each with its safe working load, and cranes with rated and maximum radius
- Thorough examinations run on kind clocks, accessories half-yearly and cranes yearly; fitness is derived from an in-date passed exam and no open major or critical defect, and a remedy alone does not restore kit until an exam proves it
- A crane derates with radius by its load chart and is refused beyond maximum radius; a planned lift names an appointed person who is not the operator, needs a written plan over five tonnes, tandem or near the limit, and tandem lifts share the load between two fit cranes at one station
- Completing a lift re-checks fitness on the day; the due list names unfit kit, exams falling due and stale planned lifts, and the report totals kilograms lifted

## 0.71.0 - 2026-12-24

- Turntables and traversers stand at a station by kind and drive -- manual, vacuum or electric -- with a deck length and a capacity in tonnes; one live table of a kind per station
- Fitness is derived: in service, inspected within half a year and not failed, no open major or critical defect, and no lockout in force; a failed inspection raises a defect and takes the table out, and only a passed inspection proves it back
- Turning checks the locomotive as presented against the deck and its registered weight against capacity, tight clearance needs a named banksman, the operator holds shunter competency in date, and wind limits bind manual and vacuum drives
- Lockouts block turning and withdrawal and may be open-ended; the due list names unfit tables, inspections falling due and overdue defects, and the report counts movements and the busiest table

## 0.70.0 - 2026-12-24

- Radio sets are registered by kind -- handset, base, mobile, repeater -- with channel and home station; base and repeater sets are fixed at a station, and two base sets may not work one channel at one station
- Fitness is derived: in service, a passed check within the week, no open fault, and a handset battery worth starting a shift with; only fit handsets are issued, to one named person at a time
- A failed check or a set returned damaged raises a fault at once with a severity-derived due date; remedying the fault is not enough -- the set returns to service only when a check proves the repair
- Coverage is tested section by section; one bar or none is a dead spot recorded with where the signal died, the latest test is the verdict, and a section untested for half a year owes a retest

## 0.69.0 - 2026-12-24

- Waste streams stand at a station in a container suited to the category -- oil, batteries and hazardous waste sealed in a drum, tank or cage, food waste lidded -- each with a capacity deposits may not exceed and a storage clock by kind, from fourteen days for food to a quarter for oil
- Carriers are registered with their licence number and expiry; a collection by a suspended carrier or one whose licence has lapsed is refused, and hazardous waste moves only with a hazardous-licensed carrier and a consignment note number
- Deposits record who put what in and from where; a contaminated deposit in a recycling stream flags the whole load, so the collection is recorded as contaminated and the recycling rate derived in the report tells the truth
- The due list names containers near full or past their storage limit and carrier licences expiring within sixty days; the report totals deposited and collected kilograms and cost by category

## 0.68.0 - 2026-12-24

- Fire equipment stands at a station, on a locomotive or in a vehicle, and the kind must suit the place -- water, foam and wet-chemical extinguishers are not carried on a locomotive, and a hose reel is plumbed in at a station
- Each kind keeps its own clocks: extinguishers looked at monthly and serviced yearly, alarm points tested weekly, emergency lights monthly and yearly; a failed check raises a defect at once, major when a service fails
- An extinguisher discharged on a fire, in training or by accident is out of use until a service check passes it back; defects carry severity-derived due dates and close only with a named remedy and its cost
- Station drills derive their verdict from who got out and how long it took -- everyone out in six minutes passes, ten is an advisory, anyone left inside fails and owes a written follow-up; a station is ready when its equipment is in date, its defects closed and its last drill passed in time

## 0.67.0 - 2026-12-24

- Track lengths stand on one section between mileposts with a rail profile, joint and sleeper kind and ballast state, never overlapping; what they are made of and how old they are set the walking clock -- jointed timber monthly, welded concrete quarterly, anything over forty years monthly again
- Inspections measure gauge against the 1435 standard, twist, broken sleepers and head wear and derive the verdict from the worst measure; a failure raises a defect of the kind the worst measure names, critical when two measures fail
- Defect severity derives its due date and the section restriction -- critical closes the section, major caps speed at 10 km/h, minor at 20, tightest open defect wins; a broken rail is critical by definition and welded rail has no joint to dip
- Works are counted in metres, or in sleepers for re-sleepering, never more than the length holds; completing the work planned for a defect closes it, ballast cleaning and joint welding change the length itself, and the length then owes a re-inspection

## 0.66.0 - 2026-12-24

- Quality round from the 0.46.0 grade findings, verified against the
  current tree: pip-audit in CI, Dependabot, `.env.example`,
  `WHISTLEPOST_DB` and the architecture section in the README, the
  expanded SECURITY.md and direct render tests were already in place
  and are unchanged
- What remained is now done: every handler parses `--on` through the
  one `optional_on` helper -- the `_on` alias in 34 modules and the
  inline `parse_date(args.on) if args.on else None` variant in 12
  more are gone -- and "blocking defect" has a single definition in
  `stock.open_blocking_defects`, shared by stock status changes,
  formation fitness and steamings instead of two copies of the query
- Direct tests for `handler_helpers.optional_on` and for render edge
  cases (missing cells, nested tables, negative money)

## 0.65.0 - 2026-12-24

- Boundary runs stand on one side of a section between mileposts or around a station, never overlapping on a side; what lies beyond sets the inspection clock -- livestock or a public footpath quarterly, ordinary runs half-yearly, hedges yearly
- Inspections count gaps, broken posts and gate security and derive the verdict: the same gap is an advisory beside an empty field and a failure beside livestock, and a failure raises a breach at once
- Breaches carry severity-derived due dates, may tie to the incident they caused, and close in two honest stages -- a temporary repair that makes the boundary safe, then a permanent repair with its cost; renewal is planned by the metre, never more than the run has, with cost per metre derived

## 0.64.0 - 2026-12-24

- Embankments, cuttings and rock faces stand on a section between mileposts on one side and may not overlap on that side; height, angle and material set the inspection clock -- tall, steep or badly drained ground half-yearly, the rest yearly, monitored slopes half-yearly too
- Inspections measure movement, cracking, waterlogging and burrows and derive the verdict, worst measure wins; principal inspections are a structures examiner's work and a failure raises a defect at once and puts the slope under monitoring
- Defect severity derives its due date and the section restriction -- critical closes the section, major caps speed at 15, minor at 25 -- and remedial works planned by a lead or a contractor close the defect they were planned for, leaving the slope owing a re-inspection

## 0.63.0 - 2026-12-24

- Signal boxes, frames, semaphore and colour-light signals, points and track circuits stand at a station or on a section; only boxes and frames carry levers and a box belongs at a station
- Each kind is tested on its own clock -- signals and points quarterly, track circuits half-yearly, frames and boxes yearly -- by a signalling technician, except a signalman may test a signal; a failed test raises a fault on the asset at once
- Faults carry severity, may tie to the incident or disruption they caused (checked against the asset's place), and are restored only by a technician with downtime derived; reliance is derived from test currency and open major/safety faults, and section reliance answers whether a section's signalling may be relied on

## 0.62.0 - 2026-12-24

- Vegetation zones divide a section by chainage and side and may not overlap on the same side, each with habitat, leaf-fall risk and protected-species flags
- Surveys measure clearance to the rail, sighting obstruction and hazardous trees with a derived verdict; an infringement stands until a later survey clears it, and surveys fall due yearly or twice a year at high leaf-fall risk
- Felling, hedge-laying and clearance in the nesting season or where protected species are known need a named nesting check before planning; completed work leaves the zone owing a re-survey, and leaf-fall adhesion risk with a recommended speed cap is derived per section

## 0.61.0 - 2026-12-24

- Structures stand on a section between its end mileposts or at a station, with a maximum axle load, an optional speed cap and, over a watercourse, a named scour risk -- a culvert carries water by definition
- General exams fall due yearly, principal exams every six years under a structures-examiner competency, and scour exams every three years over water; condition is scored 1-5 and the verdict derived
- Defects carry severity-derived due dates and derive the restriction themselves -- critical closes the structure to traffic, major caps speed and axle load, minor caps speed -- remedial works planned against a defect close it on completion with the cost recorded, and section limits aggregate every structure on the section

## 0.60.0 - 2026-12-24

- Cleaning jobs snapshot the vehicles then in a formation into per-vehicle tasks -- carriages and brake van for turnaround, deep and interior cleans, every vehicle for an exterior wash -- with a lead, a team size and a window that must fit the derived estimate from vehicles and seats, refused at scheduling rather than discovered with passengers waiting
- A turnaround tied to a service must be that formation's service on that date and finish 15 minutes before departure; overlapping jobs on one rake are refused
- Work is recorded per vehicle, a failed task with its reason blocks sign-off until re-cleaned with attempts counted, and completion is quality-scored by an inspector who is not the lead -- below 3 of 5 the job is recorded failed, not completed -- with consumables cost; cleanliness is derived and the due list names overdue jobs, rakes running tomorrow with no clean booked and carriages never cleaned

## 0.59.0 - 2026-12-24

- Water columns stand at stations with water, draw from mains, borehole, stream or a storage tank whose level is refill-minus-fill arithmetic, and carry a base treatment dose rate
- Samples record hardness, pH and chloride with a derived verdict -- worst measure wins -- and a column never sampled, stale over 30 days or failing does not fill a boiler; returning an out-of-service column needs a fresh passing sample taken since it went out
- Fills are steam-only, optionally tied to that locomotive's steaming that day, dosed in whole millilitres scaled by sampled hardness and drawn from a treatment-chemical stock that deliveries replenish at recorded cost and wastage writes off; no chemical, no fill, and the due list names stale and failing samples, low tanks and low chemical

## 0.58.0 - 2026-12-24

- Sidings belong to a station with a kind -- carriage, wagon, locomotive, mixed, headshunt -- and a capacity in metres; occupancy is the summed lengths standing there in numbered positions, never a hand-typed figure, and a road never takes more metres than it has or a vehicle its kind does not suit
- Points and track are examined at least every 90 days: a failed inspection blocks the road until a pass clears it, a hand block is cleared only by name, and stale or uninspected roads take no stock
- Later movements are planned shunts by a named shunter holding the competency in date, checked against projected occupancy counting other planned moves, and completed only after re-checking the road as it then stands with a passed brake test for braked stock; failed tests fail the move, stock in a ready formation is not shunted, and the due list names blocked, overdue, nearly-full and stale work plus operational stock standing nowhere

## 0.57.0 - 2026-12-24

- Locks are registered by place -- signal box, shed, office, station building, cabinet, gate -- optionally at a station, each with a cap on live copies and the cost of rekeying it; cutting a copy needs a named active authoriser and a stamped serial unique within the lock's generation, so duplicates are controlled rather than discovered
- A key is in the safe, issued to one active person with a due date (never a second key to the same lock, never for more than a year), lost, destroyed under witness or superseded; holders verify their key periodically, damaged returns are destroyed instead of reshelved, and overdue and unverified keys are derived
- Losing a key flags its lock as needing a rekey and blocks cutting more copies of the compromised generation; rekeying bumps the generation, supersedes every surviving old key, recalls open issues and records the reason and cost, and the due list and report name overdue returns, locks awaiting rekey with their exposure, and the rekey bill to date

## 0.56.0 - 2026-12-24

- PPE and uniform catalogue items carry sizes, unit cost and service life, and safety items must carry an inspection interval no longer than that life; stock is held per size with a movement book for receipts, issues and returns
- Issuing takes from stock to an active person only, one of each item per person; expiry and next inspection are derived from the catalogue, inspecting records pass or fail by somebody other than the holder, and a fail condemns the item on the spot so it never returns to stock
- Replacement closes the old issue with its reason and opens a fresh one in one act, refused without touching the old issue when no replacement is in stock; good returns restock, worn or damaged returns are written off, losses are recorded, and the due list and report name overdue inspections, expired kit, kit held by people who have left, low sizes, write-off cost and replacements falling due

## 0.55.0 - 2026-12-24

- Gift Aid declarations name the donor (linked to a member where there is one, and setting the member's flag), carry the audited address, are signed on a date and cover retrospectively up to four years; one active declaration per member or named donor, and cancelling cannot be backdated past a payment already gathered into a claim
- Claim batches gather every eligible unclaimed flagged donation and membership payment in their period at a 25% reclaim floored to whole cents per line; a payment can sit on one claim line ever, so double-claiming is impossible, and overlapping live claim periods are refused
- Drafts refresh when a late declaration makes older payments eligible and can shed a line with a reason; claims are submitted after their period ends, paid in full or in part but never more than claimed, or rejected with the lines released for a corrected batch, and the report shows outstanding reclaim by source plus flagged donations with no covering declaration

## 0.54.0 - 2026-12-24

- Annual budgets hold income and expenditure lines by cost centre and are approved by a named person only when planned expenditure fits planned income plus the reserve the board will draw on; overlapping live budgets are refused
- Expenditure lines take commitments that encumber the line before money moves, settling records the actual and cancelling frees the room; commitments plus actuals can never pass the planned figure, and income lines take receipts only
- Revisions keep the old figure, the new figure and the reason, and cannot cut a line below what is committed and spent; variance by cost centre, forecast balance and a straight-line expectation for the date are derived, and closing needs no open commitment

## 0.53.0 - 2026-12-24

- Grant awards name a funder, purpose, window and match rate, optionally linked to a fundraising appeal; the spend needed to draw the whole award, and the shortfall against it, are derived
- Eligible costs are recorded inside the grant window and gathered once-only into period claims priced at the match rate and capped by the award remaining; overlapping claim periods are refused
- Claims are submitted, paid (never more than claimed) or rejected with the costs released for a later claim; completion needs nothing in flight and names the award forfeited, and the due list watches closing windows and unpaid claims

## 0.52.0 - 2026-12-24

- Controlled documents -- rule book, operating instructions, safety policy, maintenance manual, emergency plan -- each with an owner, a review interval and an audience named by crew role
- A version is drafted (one draft at a time), approved by somebody other than its author, and becomes the single current issue, superseding the last; acknowledgement is per person per version, so a new issue resets every signature
- Only active people holding a live audience competency can acknowledge, and only once the issue is in effect; outstanding, review-due and compliance are derived from the competency book and the current issue's effective date

## 0.51.0 - 2026-12-24

- Audits are scheduled by area -- operations, rolling stock, infrastructure, crew, passengers, finance -- under a named active auditor, one live audit per area per day
- Findings carry evidence and severity, and the corrective-action deadline tightens with severity: critical within 30 days, major 90, minor 180, enforced when raised or agreed; a finding can point at its incident or defect
- A critical finding cannot be closed by its own owner, completion needs every finding closed or action-agreed, the outcome is derived from what was found, overdue actions escalate in the due list, repeat findings are named, and completion can schedule the successor audit

## 0.50.0 - 2026-12-24

- A day close derives expected lines for one date from every money book -- retail sales and refunds, invoice payments, donations, membership and pass payments, catering and its refunds, parking fees and voucher redemptions -- grouped by source and payment method
- Each line is counted against the safe and the card batch; signing needs every line counted and every variance beyond tolerance explained on the line, and rebuilding after a late sale keeps counts already entered
- Exceptions no count can fix are named on the close: cash taken with no cash-up, cash-up variances, cars still parked, catering unpaid; reopening a signed close needs a reason and is audited

## 0.49.0 - 2026-12-24

- An operating day is opened per date under a named duty officer; assessment derives blocker, caution and info checks from live services, formations, locomotive fitness and fitness-to-run exams, open defects, crew rosters and competencies, possessions, crossing faults, overdue inspections, weather restrictions and unacknowledged safety notices
- Blockers cannot be accepted away; cautions can, by a named person with a reason, and acceptance survives re-assessment until its cause disappears
- Sign-off needs no open blockers or unaccepted cautions and freezes the evidence; a day that cannot run is stood down with a reason, and the report totals verdicts and blockers by category

## 0.48.0 - 2026-12-24

- Export writes every table to one checksummed JSON document; import refuses damaged, edited or schema-mismatched files and only writes into a fresh, empty database, all-or-nothing
- Backup uses SQLite's backup API on the live database; restore verifies integrity and schema first and keeps the replaced database beside the new one; export and backup files are 0600 and never overwritten silently
- Health reports integrity, foreign-key violations, counts and audit span in one command; CI now runs pip-audit and builds the wheel, Dependabot watches the dev pins, and the copy-pasted --on handler helper is shared

## 0.47.0 - 2026-12-24

- A connection protection joins an inbound arrival to an outbound departure at one station, refusing timetables that leave less than the minimum change time
- The verdict -- safe, tight or broken -- is derived from the inbound's actual running or its disruption decision, with live bookings and assistance passengers counted at stake
- Holding the outbound is a recorded decision bounded by an agreed maximum; a broken connection cannot be released as made, nor a safe one recorded as missed

## 0.46.0 - 2026-12-24

- A disruption is declared against one section or station for a window; affected live services are derived from the routes they actually traverse
- Each affected service gets exactly one recovery decision -- cancel (which cancels the service), delay, short-turn at a loop station short of the destination, retime, bus substitution, or unaffected
- Passenger announcements are logged with the next promised update, and clearing is refused while any affected train still has no plan

## 0.45.0 - 2026-12-24

- Station car parking: each park's capacity splits into standard, accessible and EV bays, and the split is real -- accessible bays need a blue badge, EV bays a car that plugs in, standard cars never spill over
- Season, staff, volunteer and member permits run for fixed dates, one live permit per registration per park, fee invoiced once-only; permit holders park free but still take a bay
- A stay is one car for one day, daily rate exact at the barrier plus an hourly overstay charge past the maximum stay

## 0.44.0 - 2026-12-24

- Museum collection: artefacts accessioned once with kind, ownership, station, condition and insured value; loaned-in pieces name their owner and go home, never lent on
- Loans out are agreed for fixed dates with no double-promising, dispatched only when due, fee invoiced once-only through billing, overdue derived from the due-back date
- A piece returned worse than it left goes straight to conservation; condition checks fall due sooner on open display than in store, and deaccession needs a reason

## 0.43.0 - 2026-12-24

- Crew medicals for safety-critical roles -- driver, fireman, guard, signalman, shunter -- where the latest examination is the one that counts
- A failed periodic grounds a volunteer until a return-to-work exam clears them; fit-with-restrictions names glasses, hearing aid, no lone or night working, no footplate, light duties
- Medical status and service check name who is out of date, unfit, or working under a restriction the turn must honour; due list covers expiring, unfit and missing medicals

## 0.42.0 - 2026-12-24

- Station units -- cafe, shop, workshop arch -- are let to tenants on monthly rent in advance against a deposit paid exactly before the keys change hands; a unit is never let twice over the same days
- Rent periods are generated for the term, pro-rata for a part month, and invoiced once-only so the rent run is idempotent; arrears are invoiced rent past its due date
- Rent reviews lift unbilled periods only, break clauses hold rent to the break date, and ending settles the deposit against arrears and dilapidations

## 0.41.0 - 2026-12-24

- Insurance policies cover a locomotive, vehicle or station, or the railway's public and employers' liability; the same risk cannot be double-insured over the same days
- Cover starts only when the premium is paid exactly; claims hang off the incident that caused them, the excess comes off first and payouts erode an aggregate sum insured
- Cancelling live cover refunds the unused premium tail, renewal quotes the successor term, and cover check names every reason a risk is not covered

## 0.40.0 - 2026-12-24

- Locomotive hires: visiting engines hired in and home engines hired out, daily rate plus transport, overlap refused
- Return invoices the days actually held through once-only charge wiring; cancellation fees scale with notice given

## 0.39.0 - 2026-12-24

- Overhaul projects: weighted milestones, categorised costs, budget and appeal-funding tracking for long workshop jobs
- Starting moves the asset to maintenance, one active project per asset; completing needs every milestone done or waived and returns the asset to stored

## 0.38.0 - 2026-12-24

- Fitness-to-run (FTR) exams: daily and weekly checklists per asset kind, signed by a fitter (new competency role), with derived pass/conditional/fail results
- Failed items raise defects at once, safety items at safety severity; ftr check and ftr due answer cover for the day

## 0.37.0 - 2026-12-24

- Steamings record one locomotive in steam for one day, lit by a named driver and fireman in date and disposed with coal, water and miles actually used; only a fit steam locomotive free of blocking defects lights up, one live steaming per locomotive per day
- Boiler washouts run on a cycle counted in steaming days and calendar days, whichever bites first; no washout on the book means no steaming, steaming check names every reason, and steaming due is the foreman's washout list

## 0.36.0 - 2026-12-24

- Fundraising appeals carry a target, a window and optional matched funding with a cap; donors pledge then pay exactly, Gift Aid needs a named donor, and matching is snapshotted per pledge as money lands
- Closing is arithmetic -- paid plus Gift Aid reclaim plus matched against the target decides success or failure; a failed appeal refunds every paid pledge, and appeal chase lists unpaid pledges, refunds owed and appeals closing soon

## 0.35.0 - 2026-12-24

- Level crossings stand on a real section at a real milepost; manned crossings name a keeper holding the signalman competency in date, and one open fault per category per crossing is enforced by a partial unique index
- Stop faults are cleared only by a competent person with a stated remedy; a failed inspection closes the crossing until a passing one reopens it, and crossing check names every reason a section's crossings are not clear to run

## 0.34.0 - 2026-12-24

- Block register: token-section movements accepted, entered and cleared by a named signalman holding the competency in date, one live movement per section enforced by a partial unique index
- Occupation timed against the section's speed-limit expectation, with overlong occupations flagged as irregularities in the report

## 0.33.0 - 2026-12-24

- Operating notices: drafted, issued for a validity window, scoped to a section or station and addressed to crew roles, with named acknowledgement
- Service readiness check naming rostered crew who have not read live important or safety-critical notices for the sections their train traverses; supersession withdraws the old notice on the record

## 0.32.0 - 2026-12-24

- Parcels office: carriage priced by weight band and line distance, fragile/perishable/valuable surcharges, exact payment at the counter
- Custody chain from acceptance through loading onto a named service to the destination shelf, with storage fees after grace days, recipient-only handover for valuables, refunds, disposal of long-unclaimed parcels and capped loss compensation

## 0.31.0 - 2026-12-24

- Seat reservations pin a booking to named seats in a named carriage of the formation actually running, one live holder per seat per service enforced by a partial unique index
- Seats are named explicitly or auto-assigned as the first contiguous block that keeps the party together in one carriage; never more reserved seats than the party, and seats of a cancelled booking quietly return to the pool
- The per-seat fee is paid exactly for the booking's held seats together; releasing two or more days out refunds in full, inside that the fee is kept, and the seat map is what the guard prints

## 0.30.0 - 2026-12-24

- Nobody goes lineside without a safety briefing: briefings run twelve months from an active instructor, one live briefing per holder, and a permit cannot outlive the briefing it leans on
- Permits name their sections, snapshot the fee with a quarter off for members in date, activate only on exact payment, and refund by notice -- full before the first day, pro-rata for a season's unused tail
- Permit check answers with every reason the holder may not be there: unpaid, cancelled, out of date, wrong section, briefing revoked or expired, section closed, under possession, or weather-closed

## 0.29.0 - 2026-12-24

- Expense claims price mileage from miles at a snapshotted rate; uniform, tools and anything over the threshold need a receipt, meals are capped, and a claim may hang off a duty shift only when the claimant really signed up for it
- Approval needs a second pair of eyes -- the claimant can never decide their own claim -- may cut with a reason but never raise, and rejection always says why; stale claims over ninety days, duplicates and anything past the monthly cap are refused
- The due list is the treasurer's chase list of decisions and payments owed; the report totals claimed, approved and paid by category with rejection rate and decision/payment speeds

## 0.28.0 - 2026-12-24

- Courses grant a role competency for a set validity (or nothing, for inductions), with prerequisites; sessions are taught only by an instructor holding that competency in date, and station/instructor clashes are refused
- Enrolment checks the whole railway: active person, prerequisite in date, refresher still in date, not already competent beyond the gain, not unavailable, rostered, shift-signed or in another session across the hours; full sessions waitlist and withdrawal promotes the longest-waiting eligible person
- Assessment is scored with a 70 pass mark and passing writes the real competency through the crew rules in the same transaction; training due lists expiring papers with no refresher booked, and the report totals sessions, pass rate and competencies granted

## 0.27.0 - 2026-12-24

- Feedback cases hang off a booking (inheriting its service), a service, a station on its route or a recorded incident; a journey-category complaint cannot arrive before the train runs, and one open case per booking, kind and category is enforced
- A complaint needs a contact and carries a promise -- acknowledge in five days, resolve in twenty-eight, tightened to two and seven at high severity, and safety complaints are high by definition; escalation re-stamps the clocks from the received date
- Investigation needs an active owner, goodwill is capped at the booking value (flat ceiling otherwise) and waits for investigation on safety cases, resolved cases reopen inside 28 days, closing records satisfaction, and overdue/report measure the promise

## 0.26.0 - 2026-12-24

- Buffet pre-orders hang off a booking and are built only from food/drink stocked at the station the train leaves from, with price/cost snapshots, a serve-at station on the route, and orders closing the day before travel
- An allergy flag without a note is refused; paying exactly takes stock out of station inventory in the same transaction (sale movements), cancelling before the day restocks and refunds by notice (two days full, day before half)
- Kitchen list aggregates what to make per product for a day with allergy orders named; preparing/served/no-show on the day, and the report totals items, takings, refunds and gross margin from snapshots

## 0.25.0 - 2026-12-24

- Van space is derived from the formation running: brake van six spaces, van ten, carriage vestibule two; a tandem counts double, folding cycles and prams travel free, large luggage pays a small fee, all snapshotted at reservation
- Reservations hang off a booking with route-checked boarding/alighting stations and party-plausible limits (one cycle per passenger, two large cases each); a full van waitlists in order and a cancellation promotes the longest-waiting party that fits in the same transaction
- Exact-fee payment, cancellation refunds by notice (week full, two days half, inside that nothing), loaded/collected/no-show on the day, cycle availability per service and a report of items, spaces, fees and waitlist

## 0.24.0 - 2026-12-24

- Station access profiles record step-free route, boarding ramp, accessible toilet, hearing loop and staffed hours; a ramp without a step-free route is refused as a contradiction
- Assistance requests hang off a ticket booking with boarding/alighting stations checked against the train's route and direction, one live request per booking and need, companions inside the party, and short-notice (under two days) flagged rather than refused
- Confirmation checks the promises: ramp/wheelchair needs step-free profiles at both ends, wheelchair spaces fit two tip-up spaces per carriage counting confirmed requests, escort names an active person, hearing needs a loop; assist check quotes every problem without writing, due is the coordinator list and the report totals needs, fulfilment and short notice

## 0.23.0 - 2026-12-24

- Revenue protection: a fare inspection records an active ticket inspector with competency in date checking a passenger service and how many passengers were checked; penalty notices hang off the inspection, so every notice traces to a train, a date and an inspector, and an inspection cannot produce more notices than passengers checked
- The penalty is the greater of a flat minimum and twice the fare that should have been bought, snapshotted at issue; paid within 21 days it halves, and an appeal inside the same window freezes the clock — a rejected appeal extends the early deadline by the days the appeal took, an accepted appeal cancels the notice
- Unpaid after 42 days a notice escalates with an administration fee, then is paid in full or written off with a reason; payment is exact, penalty overdue is the chase list, and the report totals inspections, passengers checked, collection, outstanding and appeal outcomes

## 0.22.0 - 2026-12-24

- Gift vouchers are a balance with a ledger: sold for a face value valid a set number of months (twelve by default), spent in parts against ticket bookings (capped at what the booking owes beyond earlier voucher money) or invoices — redeeming against an invoice really pays it, method voucher with the voucher code as reference, in the same transaction (invoice payment methods widened by table rebuild)
- A voucher is redeemable up to and including its expiry date; the sweep expires what is left and reports the unspent balance as breakage, voucher expiring is the reminder chase list, and vouchers are transferable between recipients while live
- A purchaser may cancel within a 14-day cooling-off window for a refund of the unspent balance; after that the voucher stands. The report totals issued face value, redemptions, breakage, cooling-off refunds and the outstanding liability still in passengers' pockets

## 0.21.0 - 2026-12-24

- Delay compensation claims hang off a ticket booking and the actual running of its service: 30-59 minutes late repays a quarter of the fare, 60-119 half, two hours or a cancelled/part-cancelled train the whole fare, on the booking total less any refund already given so nothing is paid twice
- Only paid or checked-in bookings claim, within 28 days of travel, one live claim per booking (a rejected claim may be re-submitted); compensation check quotes eligibility with every problem named before anything is written
- Approval re-derives the amount from the current actual and refund, so an amended record settles correctly and a claim that is no longer payable must be rejected with a reason; payment records method and date, compensation due is the 14-day decision chase list and the report totals paid/outstanding, approval rate and average delay

## 0.20.0 - 2026-12-24

- Lost property: found items logged by category with where they were found (station, service or named carriage, validated against the timetable/stock) and where they are stored, transferable between stations; retention is snapshotted by category — perishables 2 days, valuables and documents far longer than an umbrella
- lost enquiries score stored items by category, same service, station/route proximity, days since the loss and shared description words (an item found before the loss is never suggested); claims record the claimant and the identity document type checked, link the customer and close the enquiry
- disposal only after retention and by category rules — documents and perishables destroyed, valuables never to charity, return to finder needs a finder contact, auction proceeds recorded; lost due is the disposal chase list and lost report totals found/claimed rate, days to claim and proceeds

## 0.19.0 - 2026-12-24

- Season tickets/travel passes: pass types by holder category (adult/child/senior/member) with duration, price, member discount, replacement/admin fees and an optional station-to-station zone (whole line when unset); issuing snapshots price, fees, duration and zone, checks member/customer standing, and refuses an overlapping live pass of the same type for the same holder
- pass use records a journey on a real passenger service inside validity, with the board-to-alight stretch inside the zone (one use per service); lost/stolen/damaged passes block at once, reinstate if found, or replace for the snapshot fee keeping the same validity
- pass surrender pays a pro-rata refund for whole unused days less the admin fee, pass sweep expires ended passes, pass expiring is the renewal chase list, and pass report totals issues, ledger revenue (issues, replacement fees, refunds) and usage

## 0.18.0 - 2026-12-24

- Volunteer duty shifts away from the footplate (station host, booking office, cafe, shop, lineside, museum guide, cleaner, car park): dated shifts with a needed headcount, created singly or as a weekday series through an until date
- Signup checks the shared person record: active, not unavailable, no overlapping shift, not rostered on a train at the same time, and shift minutes plus rostered train minutes share the weekly cap; a full shift waitlists in order and a withdrawal promotes the longest-waiting eligible person
- Completing a shift credits hours to everyone who turned up (no-shows marked beforehand earn nothing), cancelling releases everyone, shift understaffed is the coordinator's chase list, and shift report totals completed hours by person, role and station

## 0.17.0 - 2026-12-24

- Actual running: recording what a confirmed service did (ran / part-cancelled / cancelled with a reason code) closes it out to completed or cancelled, so the timetable and the record of the day cannot disagree; times can be amended with a reason, never the outcome
- Delay attribution by cause (locomotive, crew, signalling, weather, passengers, infrastructure, late inbound, other) and place, capped at the gross minutes actually lost (late start plus extra running time), with recovered and unattributed minutes stated; the view flags a tight turnaround onto the formation's next booked train
- actual missing lists confirmed services with no actual recorded; actual report totals ran/part-cancelled/cancelled, on-time share within five minutes, average delays, cancellations by reason, delay minutes by cause and the worst arrivals

## 0.16.0 - 2026-12-24

- Seasonal timetable patterns: a named train (formation, route, booked times, weekdays, season window) created once as draft, activated only on a ready formation, suspended and retired through a state machine
- pattern generate turns an active pattern into real dated services through the ordinary planning checks (fitness, weather, single-line conflicts); generation is idempotent via a pattern/date ledger, a cancelled generated service is never resurrected, and dates that fail are reported with reasons and left for a re-run to fill
- Per-date exceptions cancel or retime one day before generation (refused once that date is generated); pattern preview dry-runs dates with conflicts, and pattern report totals generated/completed/cancelled/upcoming per pattern

## 0.15.0 - 2026-12-24

- Special-event trains (gala, Santa special, dining, murder mystery, photography, real ale) wrapping a special service with theme, title, own ticket price/capacity and a sales window; ordinary and group tickets cannot be sold on an event service, and event seats count against formation capacity
- Publishing checks the service is confirmed, the formation is fit on the day (boiler certificate included), the roster fills the train's roles plus the theme's extra roles (Santa: station master and ticket inspector) with papers in date, and no weather closure sits over the route; an organiser's event fee is invoiced once on publish
- Event bookings with sales-window and capacity rules, snapshot pricing, party amendment, paid/check-in lifecycle (check-in on the day) and customer refund tiers; cancelling an event refunds every paid ticket in full and settles the organiser fee by notice tiers (30+ free, 14+ half, else all)

## 0.14.0 - 2026-12-24

- Group bookings for coach parties and schools: a customer books several fare lines at once (minimum 10 paying, one free organiser place per 20 paying) on a service, optionally reserving a named carriage in the formation; group seats count against the same capacity as individual tickets from the provisional hold onwards
- Money in stages through once-only charge invoices (invoice charge sources widened by table rebuild): provisional hold with expiry sweep, 25% deposit invoice, confirmation only once the deposit is paid, balance invoice due before travel, completion only once settled
- Cancellation notice tiers against the whole value (30+ days free, 14+ the deposit, 7+ half, under 7 three quarters) settling deposit/balance invoices — voiding unpaid, crediting part-paid, invoicing any fee shortfall, reporting refunds due; shared settlement helper in billing, also used by charter cancellation

## 0.13.0 - 2026-12-24

- Weather observations at stations/sections (heat, high wind, fog, flood, snow, ice, leaf fall, lightning, clear) with the measurement each condition requires and a derived recommendation: fog under 50m visibility or flood water over the ballast closes the line, lesser readings cap speed
- Speed restrictions and closures as dated windows on a section; overlapping restrictions stack with the strictest governing, a redundant looser cap is refused, and lifting the strictest falls back to the next; lifecycle imposed/lifted/expired (sweep)/cancelled with reasons
- Planning and confirming a service consult the caps in force: a weather closure refuses the train, and a cap that makes the booked time unachievable refuses it too; `weather show` and `weather service-check` list affected trains with expected delay, and the report totals restricted section-hours

## 0.12.0 - 2026-12-24

- Products stocked at the station that sells them (retail/book/model/clothing/food/drink), weighted-average cost on deliveries, reasoned adjustments and wastage, low-stock list
- Sales with price/cost snapshots (repricing never rewrites sold lines), oversell and wrong-station refusals, 10% member discount for members in date (lapsed refused loudly), refunds that restock
- Cashing up per station/day against cash sales with variance; retail report with takings, gross margin, category split, wastage value and cash variance

## 0.11.0 - 2026-12-24

- Incidents and near misses with kind/severity floors (a derailment, collision, SPAD, passenger injury or fire is at least major), location context (station/section/service/stock), people involved and immediate action
- Notifiable incidents (serious, or derailment/collision/SPAD/level crossing/passenger injury) cannot close until regulator notification is recorded; investigation actions are owned and dated, open actions block closure, major/serious need a root cause
- Raising a defect straight from an incident grounds implicated stock through the maintenance rules; summary report with near-miss share, awaiting-notification and overdue actions

## 0.10.0 - 2026-12-24

- Customers (individual/organisation, block/reactivate, outstanding balance) and invoices: draft lines, issue with due date, part-payments with overpayment refused, void only before money moves, overdue derived from the due date
- Charter trains, footplate experiences (max 2 guests) and station events: enquiry, quote, confirm, complete, cancel; confirming checks formation/locomotive fitness, seats, single-line service conflicts, possessions and other hires of the same stock or station
- Money follows the hire through once-only charge invoices: deposit on confirm, balance on complete, notice-based cancellation tiers (30+ days free, 7-29 half the deposit, under 7 the whole deposit) with void/credit/refund handling for unpaid and part-paid deposits

## 0.9.0 - 2026-12-24

- Membership types (price, duration in months with 0 = life, household size cap, retire/reactivate) and members with auto codes, email validation and Gift Aid declarations
- Join/renewal payments snapshot the price paid; early renewal extends from expiry, lapsed renewal restarts from today and reactivates; explicit audited lapse sweep
- Donations standalone or per member (member Gift Aid declaration applies by default) with purpose breakdown and 25% Gift Aid reclaim in the report

## 0.8.0 - 2026-12-24

- Inspections (track/signalling/structure/vegetation/level crossing) on sections and stations with per-kind cycles, pass/advisory/fail results and next-due tracking; a fail or a safety finding restricts the section, a clean pass reopens it
- Findings with severity-based due dates, closure and overdue listing; due list includes never-inspected section/kind pairs
- Engineering possessions that refuse overlap with other possessions and with any planned/confirmed service traversing the section; activation re-checks against trains planned since

## 0.7.0 - 2026-12-24

- Coal, diesel and water stocks at stations with the facility (coal stage / water column), capacity and reorder levels, weighted-average unit cost
- Deliveries, issues to locomotives (steam takes coal/water, diesel takes diesel; an issue may name the service it fuelled, which must be hauled by that locomotive) and reasoned stocktake adjustments
- Low-stock list and a fuel report: deliveries, issues, per-locomotive consumption and stock value

## 0.6.0

- Defects (minor/major/safety) and workshop jobs (exam/repair/
  overhaul/inspection). A safety defect on operational stock moves
  it to maintenance immediately; open major/safety defects make a
  formation unfit and bar return to service. Completing a job
  resolves its linked defect; completing an exam job renews the
  exam date. Maintenance report: open defects, overdue jobs, spend.

## 0.5.0

- Fares (adult/child/senior/member/group x single/return/day rover,
  group minimums, repricing that never rewrites sold tickets) and
  passenger bookings against the formation's real seat capacity:
  reserved/paid/checked-in/cancelled lifecycle, party amendment,
  notice-based refund tiers, availability and revenue reporting.

## 0.4.0

- People (staff/volunteers), role competencies and per-section route
  knowledge with expiry, unavailability, and crew rostering onto
  services: active/competent/route-known checks, overlap, 12-hour
  rest and weekly-hours caps. Required roles derive from the train
  (steam needs a fireman, passenger trains a guard); `roster service`
  reports gaps and lapsed papers.

## 0.3.0

- Formations (locomotive + ordered vehicles) with haulage, braked
  weight and purpose shape rules; a vehicle/locomotive can only be in
  one live formation. Services (timetabled/special/charter/empty) with
  route continuity, minimum running time, platform length and
  single-line section conflict detection; confirmation re-validates.

## 0.2.0

- Locomotives (steam/diesel, wheel arrangement, haulage and tractive
  effort, boiler certificate and exam dates) and vehicles (carriages,
  brake vans, wagons, vans with seats/payload/brake type). Fitness is
  derived per date; entering service with expired papers is refused.
  Paper renewals never move backwards; `stock expiring` lists
  certificates and exams coming due.

## 0.1.0

- Initial release: database scaffold with append-only migrations,
  audit trail, stations/stops and line sections (gradient, speed
  limit, token/block), station/section status machines with
  cross-rules, and a whole-line summary.
