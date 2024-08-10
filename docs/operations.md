# Operating model

Whistlepost keeps one heritage line in one SQLite database.

## The line

Stations sit at a milepost (metres from the datum) with platform
count and facilities (passing loop, water column, coaling stage).
Sections join two stations and carry length, single/double track,
ruling gradient (1 in N, 0 = level), speed limit and whether
token/block working protects the section. A section's length may not
be shorter than the milepost distance between its ends, a station
with open sections running into it cannot be closed, and a section
cannot be opened into a closed station.

Station status: `open -> seasonal|closed`, `seasonal -> open|closed`,
`closed -> open`. Section status: `open -> restricted|closed`,
`restricted -> open|closed`, `closed -> open`.

## Conventions

- Money: integer USD cents. Distance: integer metres. Weight:
  integer kilograms. Time of day: integer minutes after midnight.
- Every mutation requires `--actor` and writes an audit row in the
  same `BEGIN IMMEDIATE` transaction.
- Exit codes: 0 answered, 1 negative answer, 2 unusable input.
- `--json` renders any payload as JSON.
- Schema migrations are append-only; old databases upgrade in place.

## Rolling stock

Steam locomotives carry a boiler certificate expiry; diesels must not.
Every locomotive and vehicle carries an exam due date. Fitness for a
date is derived from status plus papers — it is never stored — and
`operational` cannot be entered with expired papers. Renewals only
extend dates. Stock status: `stored -> operational|maintenance|
withdrawn`, `operational -> maintenance|stored|withdrawn`,
`maintenance -> operational|stored|withdrawn`, `withdrawn -> stored`.

## Formations and services

A formation is a locomotive plus an ordered rake. It becomes `ready`
only when papers are in order for the date, trailing weight is within
the haulage limit, at least half the trailing weight is braked
(vacuum/air full, hand half), passenger/mixed trains include a
carriage, freight excludes carriages, and freight/mixed trains end
with a brake van. Only draft formations can be edited.

Planning a service checks route continuity over open sections, the
minimum running time at section limits (restricted sections cap at
15 km/h), platform length at both ends, and conflicts: the same
formation, or any shared single-line section, at an overlapping time
on the same date. Confirming re-runs every check.

## Crew

`person add` registers staff/volunteers; `person competency` and
`person route-knowledge` record expiring papers (renewals must
extend). `roster assign SERVICE PERSON ROLE` refuses anyone inactive,
unqualified, expired, route-unknown (driver/fireman/guard),
unavailable, double-booked, short of 12 hours' rest, or over their
weekly cap. `roster service` lists required roles, gaps and lapsed
papers; `person expiring` warns ahead of lapses.

## Tickets

`fare add` defines products; group fares need `--group-min`.
`booking create SERVICE --fare CODE --customer NAME --party N`
reserves seats (capacity is the formation's carriage seats, checked
in-transaction) at a snapshot price. `booking status` moves
reserved -> paid -> checked_in; cancelling a paid booking refunds in
full at 7+ days' notice, half at 2+, none inside 2 days.
`booking availability` and `booking revenue --from --to` report
seats and takings.

## Maintenance

`defect report TITLE --severity minor|major|safety --locomotive N`
(or `--vehicle`). Safety defects pull operational stock into
maintenance at once; open major/safety defects make formations
unfit and block `status operational`. `job create` plans workshop
work, optionally `--defect ID`; completing it resolves that defect,
and completing an exam job with `--next-exam-due` renews the exam.
`job report --from --to` summarises open defects, overdue jobs and
spend.

## Fuel

`fuel configure STATION coal --capacity KG --reorder-level KG` sets up a stock (coal needs a coal stage, water a water column). `fuel delivery` adds at a unit cost (weighted average), `fuel issue STATION coal KG --locomotive N [--service CODE]` costs consumption at that average and refuses the wrong commodity for the locomotive kind or more than the pile holds. `fuel adjust` is a signed, reasoned stocktake correction. `fuel stock --low` and `fuel report --from --to` cover reorder warnings and per-locomotive consumption.

## Infrastructure

`inspection record --kind track --result fail --section S1` restricts S1 at once; it reopens only on a later pass with no open safety findings. `finding add ID TITLE --severity safety` is due in 7 days (major 30, minor 90). `inspection due` lists overdue and never-done pairs. `possession plan S2 --on DATE --starts 12:00 --ends 15:00 --reason ...` refuses windows a through train traverses; `possession status ID active` re-checks. `possession report` summarises restrictions, findings and due inspections.

## Membership

`member type-add FAM Family --price 55.00 --max-people 4` (months 0 = life). `member join NAME --type FAM --people 4 --gift-aid` auto-codes M0001...; `member renew CODE` loses no time when early and reactivates when lapsed; `member lapse-sweep` marks expired members. `member donate 100.00 --member M0001 --purpose locomotive` inherits the Gift Aid declaration; `member report --from --to` totals income, donations by purpose and the 25% reclaim.

## Charters and invoicing

`customer add NAME --kind organisation` auto-codes C0001...; `invoice create C0001`, `invoice line INV0001 DESC --unit-price 120.00`, `invoice issue`, `invoice pay INV0001 250.00 --method bank`; `invoice list --overdue` and `invoice report --from --to` track what is owed.
Charter trains: `charter create C0001 --kind charter_train --formation SET-A --from ALP --to CIN --date DATE --starts 10:00 --ends 13:00 --party 80`, then `charter quote CH0001 --price 2500.00 --deposit 500.00`, `charter confirm` (fitness, seats, timetable, possession and double-hire checks; deposit invoice raised), `charter complete` on the day (balance invoice). Footplate: `--kind footplate --locomotive 7802` (at most 2 guests). Station events: `--kind station_event --station ALP`. `charter cancel` applies the notice tiers against the deposit.

## Incidents and near misses

`incident report --kind spad --severity major --date DATE --time 10:05 --title ... --section S1 --reported-by GRD1` auto-codes INC0001... and flags notifiable kinds. `incident notify INC0001`, `incident status INC0001 investigating`, `incident action INC0001 TITLE --due DATE --owner DRV1`, `incident actions --overdue`, `incident close INC0001 --root-cause ...` (refused while unnotified or actions are open). `incident defect INC0001` raises a maintenance defect on the implicated locomotive/vehicle. `incident summary --from --to` reports kinds, near-miss share and closure times.

## Station retail and cafe

`shop product-add TEA "Pot of tea" --category drink --station ALP --price 3.50 --cost 0.80 --reorder-level 10`, `shop receive TEA 50 --unit-cost 0.80`, `shop sale ALP TEA:2 GUIDE:1 --member M0001 --method cash` (10% member discount), `shop refund SALE0001` restocks. `shop adjust TEA -3 --reason stale --wastage`; `shop products --low-stock`. `shop cash-up ALP --date DATE --counted 132.50` compares the till with the day's cash sales; `shop report --from --to` totals takings, margin and variance.

## Weather restrictions

`weather observe --condition fog --date DATE --time 07:00 --section S1 --visibility 120` records what was measured (fog needs visibility, wind needs `--wind`, heat/ice/snow `--temperature`, flood `--rainfall`) and derives the warranted restriction. `weather impose --observation WX0001 --from DATE --from-time 07:00 --to DATE --to-time 12:00` puts that cap (or closure) on the section; explicit `--section/--cause/--max-speed` or `--closure` overrides the recommendation. Restrictions are windows: overlapping caps stack, the strictest governs, a redundant looser cap is refused, and lifting the strictest falls back to the next. `weather lift WR0001 --date DATE --time 11:00 --reason ...` ends one in force, `weather cancel` withdraws a future one, and `weather sweep --date DATE` expires windows that have ended. Planning or confirming a service through a weather closure is refused, as is a booked time the caps make unachievable; `weather show WR0001` and `weather service-check 2A01` list affected trains with expected delay, and `weather report --from --to` totals restricted section-hours.

## Group bookings

`group create C0001 2A01 --line CH-RTN:30 --line AD-RTN:4 --organiser "Ms Patel" --vehicle SET-A-1 --on DATE` places a provisional hold: at least 10 paying passengers across the fare lines, one free organiser place per 20 paying, seats counted against the formation alongside individual tickets, and an optional reserved carriage that must be in the rake and big enough. The hold expires (14 days, or a week before travel) unless `group deposit GRP0001` invoices the 25% deposit; `group sweep` frees expired holds. `group amend` reprices a provisional hold. `group confirm` refuses until the deposit invoice is paid, then invoices the balance due before travel; `group complete` after the day refuses while the balance is outstanding. `group cancel` applies notice tiers against the whole value (30+ days free, 14+ the deposit, 7+ half, under 7 three quarters), voiding unpaid invoices, crediting part-paid ones, invoicing any fee shortfall and reporting refunds due. `group report --from --to` totals passengers, value and outstanding money.

## Special-event trains

Plan a `special` service, confirm it, then `event create SANTA1 --theme santa_special --title "Santa Special" --capacity 100 --price 25.00 --sales-open DATE --sales-close DATE --organiser C0001 --fee 500.00`. `event publish EVT0001` refuses unless the service is confirmed, the formation is fit on the day (boiler certificate included), the roster fills the train's roles plus the theme's extras (Santa wants a station master and ticket inspector; photography a signalman) with papers in date, and no weather closure covers the route; publishing invoices the organiser's fee once. While an event holds a service, ordinary and group tickets cannot be sold on it. `event book EVT0001 --customer NAME --party 4 --on DATE` sells inside the sales window against event capacity and formation seats; `event booking-status EVB-000001 paid|checked_in|cancelled` (check-in on the day; customer refunds full at 14+ days, half at 7+). `event close`, `event complete` (fee settled), and `event cancel` — which refunds every paid ticket in full and settles the organiser fee by notice (30+ days free, 14+ half, else all). `event report --from --to` totals sales and fees.

## Seasonal timetable patterns

pattern create 2A01 --name NAME --formation SET-A --from ALP --to CIN --depart 09:00 --arrive 09:35 --weekdays sat,sun --season-start DATE --season-end DATE drafts a seasonal train; pattern status 2A01 active refuses unless the formation is ready.
pattern exception-add 2A01 --on DATE --kind cancelled
retimed [--depart HH:MM --arrive HH:MM] overrides one date before it is generated; exception-list and exception-remove manage them.
pattern preview 2A01 --from DATE --to DATE dry-runs the dates with conflicts; pattern generate creates the services idempotently, reporting created/skipped/failed per date; pattern report --from --to totals outcomes.

## Actual running and punctuality

actual record 2A01 --on DATE --depart 09:10 --arrive 09:50 closes a confirmed service as completed; --outcome cancelled
part_cancelled takes --reason-code instead of (or with only a departure) times.
actual delay-add 2A01 --minutes 10 --cause locomotive --station ALP attributes delay, refused beyond the gross minutes lost; actual amend corrects times with --reason; actual delays lists the events.
actual missing --from DATE --to DATE is the end-of-day chase list; actual report totals punctuality, cancellations by reason and delay by cause.

## Volunteer duty shifts

shift create --role cafe --on DATE --start 09:00 --end 13:00 --station ALP --needed 2, optionally --repeat-weekdays sat,sun --repeat-until DATE for a series.
shift signup SHF0001 VOL1 waitlists when the shift is full; shift withdraw promotes the waitlist head; shift no-show marks an absence before shift complete credits the hours.
shift understaffed --from DATE --to DATE lists places to fill; shift report totals completed volunteer hours by person, role and station.

## Season tickets and travel passes

pass type-add AD-ZONE "Adult zone 30" --category adult --days 30 --price 90.00 --zone-from ALP --zone-to BEX --replacement-fee 10.00 --admin-fee 5.00 defines a zoned type (omit the zone for whole line; member types carry no second discount, other types may discount in-date members).
pass issue --type AD-ZONE --holder NAME [--member M0001] [--customer C0001] snapshots everything and refuses an overlapping live pass of the same type for that holder.
pass use PAS0001 2A01 --board ALP --alight BEX records a journey: active pass, passenger train, service date in validity, stretch inside the zone, once per service.
pass block PAS0001 --reason lost, then pass reinstate if it turns up or pass replace for the fee (same validity, old pass dead). pass surrender pays whole unused days pro-rata less the admin fee; pass sweep expires ended passes, pass expiring lists renewals due, pass report totals ledger revenue and usage.

## Lost property

lost add --category bag --description "canvas satchel" --found-by "Guard Price" --stored-at CIN [--where service --service 2A01 
 --where carriage --vehicle SET-A-1] logs a find with category retention (perishable 2 days, jewellery 270). lost transfer LOST0001 ALP moves it between stations.
lost enquire --name NAME --category bag --description "..." --lost-on DATE [--station CIN] [--service 2A01] then lost matches ENQ0001 ranks stored items (category, same service, station/route, date proximity, shared words); items found before the loss are excluded.
lost claim LOST0001 --claimant NAME --id-type passport [--enquiry ENQ0001] [--customer C0001] records the ID type checked (never the number) and closes the enquiry as matched.
lost dispose LOST0001 --method charity|destroyed|returned_to_finder|auction, only after retention, with category rules (documents/perishables destroyed, valuables not to charity, finder return needs a contact). lost due lists overdue disposal; lost report totals claimed rate and proceeds.

## Delay compensation

Claims are submitted against a booking reference once actual running is recorded; compensation check previews the tier and amount. Decisions are due within 14 days (compensation due), approval re-derives from the current actual, and payment is by cash, card, bank or voucher.

## Gift vouchers

Issue with voucher issue, spend with voucher redeem against --booking or --invoice. Run voucher sweep after expiry dates pass; voucher expiring lists live balances about to lapse and voucher report states the outstanding liability.

## Penalty fares

Record checks with penalty inspect, issue notices against the inspection, and chase with penalty overdue. Appeals freeze the early-payment clock; escalate only after 42 unpaid days.

## Passenger assistance

assist profile ALP --step-free --ramp records what a station can actually offer.
assist request hangs help off a booking; assist confirm re-checks both stations, wheelchair capacity and the named escort before promising anything.
assist due --on DATE is the coordinator list, unconfirmed and short-notice first.

## Cycles and bulky items

cycle availability --service CODE shows van spaces taken and waiting.
cycle reserve hangs items off a booking; when the van is full the party waitlists and is promoted automatically on a cancellation.
cycle cancel refunds by notice and reports who was promoted.

## Catering pre-orders

catering place --line TEA:2 --line SCONE:1 builds a pre-order on a booking.
catering pay takes the stock; catering cancel before the day puts it back and refunds by notice.
catering kitchen --on DATE is the buffet's making list, allergy orders named.

## Passenger feedback and complaints

Record with feedback add --kind complaint --category cleanliness --booking REF --contact ...; the office works feedback overdue, assigns an owner, acknowledges, investigates and resolves with optional --goodwill. feedback report measures acknowledgement/resolution times against the promise.

## Training and competency assessment

Define with training course add GRD1 --kind competency --role guard, schedule with training session schedule, enrol and assess; a pass grants the papers at once. training due is the refresher chase list.

## Volunteer expenses

Volunteers claim out-of-pocket costs with `expense submit`: mileage is priced from `--miles` at a snapshotted rate, other categories claim the amount spent, and uniform, tools and larger sums need `--receipt`. A claim linked with `--shift` must belong to someone signed up for that shift. `expense approve` refuses the claimant as approver and may cut the amount with `--reason`; `expense reject`, `expense pay` and `expense withdraw` complete the life cycle. `expense due` lists stale decisions and payments, and `expense report` totals the month by category.

## Lineside photography permits

Record a briefing with `permit briefing record`, issue against it with `permit issue --section` (repeat per section, `--member` for the member rate), and activate with exact `permit pay`. `permit check PHO0001 --section S1 --on DATE` is the lineside answer, naming every problem. `permit briefing revoke` after a safety breach fails every check on that briefing at once; `permit expiring` is the renewal chase list and `permit report` totals permits, fees and briefings.

## Reserved seats

Reserve with `seat reserve --booking REF --vehicle SET-A-1 --seats 12,13,14`, or `--auto` for the first contiguous block. `seat pay` settles the booking's held seats exactly, `seat release` returns them (full refund two or more days before travel), `seat booking REF` lists a party's seats and `seat map 2A01 --on DATE` prints the guard's map per carriage. `seat report` totals the reserved share of capacity, fees and refunds.

## Parcels office

Parcels are accepted at one station for another and priced by weight band plus the distance the sections between them actually run; fragile, perishable and valuable parcels carry surcharges, and a valuable parcel needs a declared value. Loading checks the service really runs the parcel's way and that perishables travel within a day. Arrival starts two grace days, then storage is charged per day and collected exactly; valuables are handed only to their named recipient. Unshipped parcels refund in full, carried ones half; long-unclaimed parcels are disposed of on the record and lost ones compensated up to a cap. Every custody change is a parcel event.

## Operating notices

A notice is drafted and issued for a validity window; safety and speed notices must name their section or station. Crew acknowledge by name, and only active crew holding an addressed competency in date can. The readiness check compares a service's rostered crew against live important and safety-critical notices scoped to its sections (or unscoped) and names anyone who has not read one. Superseding withdraws the old notice with the reason on record, and expired notices are swept explicitly.

## Block register

A movement is accepted only for a service that really traverses the section, on an open token-worked section, by an active signalman whose competency is in date. A partial unique index guarantees one live movement per section. A train in section clears or is rescued, never cancelled on paper; only an accepted movement can be cancelled, with a reason. Occupation is compared with the time the section should take at its speed limit and flagged when it runs to three times that.

## Level crossings

Commission with `crossing add LC1 "Mill Lane" --section S1 --milepost-km 3.2` (manned crossings add `--keeper`); report faults with `crossing fault`, clear them with a remedy via `crossing clear`, and inspect with `crossing inspect`. A stop fault needs a competent clearer, a failed inspection closes the crossing until one passes, `crossing due` is the inspector's chase list, and `crossing check S1` names every problem before trains run.

## Fundraising appeals

Draft with `appeal create BOILER "No. 3 boiler overhaul" --purpose locomotive --target 50000 --opens ... --closes ...` (add `--match-percent` and `--match-cap` for matched funding), open it, record pledges with `appeal pledge` and bank them exactly with `appeal pay`. `appeal close` lets the arithmetic decide success or failure; failed appeals refund paid pledges one by one with `appeal refund`, and `appeal chase` is the treasurer's list.

## Steamings and boiler washouts

Record the baseline with `steaming washout 7802 --by SM01`, check with `steaming check 7802`, light up with `steaming light-up 7802 --driver DR01 --fireman FM01 --at 06:00`, and dispose with coal, water and distance via `steaming dispose`. The washout cycle bites at 28 steaming days or 42 calendar days; `steaming due` lists locomotives approaching it and `steaming report` totals consumption per mile.

## Fitness-to-run exams

whistlepost ftr exam --locomotive 7802 --by FT01 --item lamps=attention --note lamps='one lamp glass cracked'
whistlepost ftr check --locomotive 7802
whistlepost ftr due
whistlepost ftr report --from 2024-06-01 --to 2024-06-30

A daily exam covers its day, a weekly exam seven days. The result is derived from the items, never chosen: any fail fails the exam and raises a defect, attention items pass conditionally and are listed in the shed book.

## Overhaul projects

whistlepost overhaul create --locomotive 7802 --title 'Ten-year boiler overhaul' --kind boiler --budget 45000.00 --appeal BOILER
whistlepost overhaul milestone OVP0001 --title 'Boiler out' --weight 40
whistlepost overhaul status OVP0001 active
whistlepost overhaul cost OVP0001 --category materials --description 'new tubes' --amount 1200.50
whistlepost overhaul report

Progress is done milestone weight; spent against budget and appeal funding raised against spent are shown on every project view.

## Locomotive hires

whistlepost hire book 7802 --customer NBRLY --direction out --from 2024-07-01 --to 2024-07-10 --daily-rate 850.00 --transport 1200.00
whistlepost hire arrive HIR0001 --on 2024-07-01
whistlepost hire return HIR0001 --on 2024-07-13
whistlepost hire report --from 2024-07-01 --to 2024-07-31

Billable days run arrival to return inclusive, so an engine kept late is billed for the extra days. Cancellation inside thirty days charges a quarter of booked value, inside a week half.

## Insurance

whistlepost insurance quote --insurer HMUT --kind locomotive --asset 7802 --from 2024-01-01 --to 2024-12-31 --sum-insured 500000 --premium 12000 --excess 2500
whistlepost insurance activate POL0001 --paid 12000
whistlepost insurance claim POL0001 --occurred 2024-06-06 --description 'Frames bent' --amount 40000
whistlepost insurance check --kind locomotive --asset 7802 --on 2024-06-06

A quoted policy is not cover: activation refuses anything but the exact premium. Approval fixes the gross loss, the excess comes off, and what is payable is capped by the aggregate cover remaining.

## Station tenancies

whistlepost tenancy unit-add ALP-CAFE --station ALP --name 'Station cafe' --kind cafe --area-sqm 64
whistlepost tenancy reserve ALP-CAFE --tenant TEA --from 2024-04-01 --to 2025-03-31 --monthly-rent 800 --deposit 1600
whistlepost tenancy activate TEN0001 --deposit-paid 1600
whistlepost tenancy charge TEN0001 --on 2024-05-15

Charge invoices every period that has started and is unbilled; re-running it bills nothing twice. The due list is the estates chase list: expiring tenancies, arrears, unbilled rent and vacant units.

## Crew medicals

whistlepost medical record DR01 --kind initial --examiner 'Dr E. Sight' --examined 2024-01-10 --result fit_with_restrictions --restriction glasses
whistlepost medical status DR01 --role driver
whistlepost medical check-service SVC0001
whistlepost medical due

Validity is counted in months from the examination and expiry is derived, never stored. A plain fit carries no restrictions and an unfit result carries a reason instead.

## Museum collection

whistlepost collection accession 2024.001 --name 'Brass signal lamp' --kind signalling --acquired 2024-01-15 --station ALP --insured-value 2500 --on-display
whistlepost collection loan ART0001 --borrower 'County Museum' --purpose 'Signals exhibition' --from 2024-07-01 --due-back 2024-09-30
whistlepost collection dispatch ARL0001 --on 2024-07-01
whistlepost collection due

An unvalued piece does not travel: insured value must be on the book before a loan is agreed.

## Station car parking

whistlepost parking park-add ALP-P --station ALP --name 'Alport station car park' --capacity 60 --daily-rate 6 --accessible-bays 4 --ev-bays 2
whistlepost parking permit ALP-P XY99ZZZ --holder 'Season Holder' --kind season --from 2024-04-01 --to 2024-10-31 --fee 120 --customer C0001
whistlepost parking enter ALP-P AB12CDE --on 2024-06-06 --at 09:00
whistlepost parking occupancy ALP-P --on 2024-06-06

A park cannot close with cars still inside it.

## Disruption and recovery

Declare with `disruption declare --section S2 --on DATE --at HH:MM --summary TEXT` (or `--station`); only one live disruption per place per day.
Work it with `disruption assess DIS0001 SERVICE --impact delayed --delay-minutes 25` (or cancelled / short_turned --turn-at BEX / retimed / bus_substituted / unaffected).
Log what passengers were told with `disruption announce`, then `disruption status DIS0001 --status cleared --cleared-at HH:MM` once every affected train has a decision; `disruption report` totals kinds, impacts, delay minutes and clearance times.

## Protected connections

Protect with `connection protect INBOUND OUTBOUND --on DATE --min-change 5 --hold-max 10`; both services must be live passenger workings changing at one station.
On the day `connection show CON0001` derives the verdict from actuals and disruption decisions; `connection hold CON0001 --minutes 5` holds within the agreed maximum.
Close with `connection close CON0001 --status released` (or missed); `connection report` totals holds, misses and passengers at stake.

## Export, backup, restore and health

`export PATH` / `import PATH` (fresh database only), `backup PATH` / `restore PATH` (verified, previous database kept), and `health` for integrity and counts.
All five need `--actor` except health; files are created 0600 and existing files are never overwritten.

## Operating-day readiness

Open with `day open --on DATE --officer NAME`, then `day assess DAY0001` derives the checks and verdict (ready / ready_with_cautions / not_ready).
Accept a caution with `day accept DAY0001 CHECK_ID --note TEXT`; blockers must be fixed, then re-assessed.
Close with `day sign-off DAY0001` or `day stand-down DAY0001 --note TEXT`; `day report` totals a period.

## Day-end financial close

Open with `close open --on DATE --tolerance 5`, derive with `close build CLS0001`, count with `close count CLS0001 retail cash 7.00`.
Sign with `close sign CLS0001` once counted and explained; `close reopen CLS0001 --note TEXT` reopens with a reason.
Totals by source and method: `close report --from DATE --to DATE`.

## Safety audit programme

Schedule with `safety-audit schedule TITLE --area rolling_stock --on DATE --auditor CODE`, run with `safety-audit start AUD0001`, raise with `safety-audit finding AUD0001 TITLE --severity critical --evidence TEXT --owner CODE --action TEXT --due DATE`.
Complete with `safety-audit complete AUD0001 --summary TEXT --repeat-months 6`; `safety-audit due` lists overdue actions, `safety-audit report` shows coverage, repeats and areas without an audit.

## Controlled documents

Create with `document create TITLE --kind rule_book --owner CODE --role driver --role guard --review-months 12`, draft with `document draft DOC0001 --summary TEXT --author CODE`, and approve with `document approve DOC0001 --approver CODE --effective DATE` (never the author; the old issue is superseded).
`document acknowledge DOC0001 --person CODE` signs the current issue only, so a new issue resets every signature; `document outstanding`, `document due` and `document report` derive who owes a signature, which reviews fall due, and overall compliance.

## Grant funding

Record an offer with `grant create TITLE --funder NAME --purpose locomotive --awarded 1000 --match-percent 50 --starts DATE --ends DATE`, accept it, then log eligible spend with `grant cost GRT0001 DESCRIPTION --on DATE --category contractors --amount 400`.
`grant claim GRT0001 --from DATE --to DATE` gathers the period's unclaimed costs and prices the funder's share, capped by the award left; submit, pay (never more than claimed) or reject (which releases the costs) by claim id.
`grant due` warns of windows closing with award unclaimed and claims sitting unpaid; completing a grant names the award forfeited.

## Annual budgets

Draft with `budget create TITLE --from DATE --to DATE --reserve 200`, add lines with `budget line BUD0001 NAME --centre rolling_stock --kind expenditure --planned 1200`, and approve with `budget approve BUD0001 --approver CODE` (planned spend may not pass income plus reserve).
`budget commit BUD0001 LINE DESCRIPTION --on DATE --amount 400` encumbers a line before money moves; `budget settle` records the actual, `budget cancel-commitment` frees the room, and `budget spend` records direct actuals and income receipts.
Overspend is argued first: `budget revise BUD0001 LINE --planned 1500 --reason TEXT` keeps old and new figures; `budget report BUD0001` shows variance by cost centre against a straight-line expectation.

## Gift Aid

Record the paperwork with `gift-aid declare --member M0001 --address TEXT --postcode TEXT --signed DATE --covers-from DATE` (cover reaches back at most four years; a named donor without a member uses `--donor NAME`), and cancel with `gift-aid cancel GAD0001 --on DATE` -- never backdated past a payment already gathered into a claim.
`gift-aid claim --from DATE --to DATE` gathers every eligible unclaimed donation and membership payment in the period at a 25% reclaim floored per line; a payment can sit on one claim line ever.
Refresh a draft when a late declaration makes older payments eligible, take a line off with `gift-aid remove-line`, then `submit`, `pay` (never more than claimed) or `reject` (which releases the lines for a corrected batch); `gift-aid report` shows the outstanding reclaim, flagged donations with no covering declaration, and claims awaiting payment.

## PPE and uniform

Catalogue kit with `ppe add HIVIS 'Hi-vis vest' --category safety --size M --size L --cost 15 --life-months 24 --inspection-months 6` (safety items must carry an inspection interval), stock it with `ppe receive HIVIS --size M --quantity 3`, and issue with `ppe issue HIVIS --person JD01 --size M` -- active people only, one of each item per person.
`ppe inspect PPE0001 --inspector SM01` records a pass and moves the next inspection on; `--fail` condemns the item on the spot, and nobody inspects their own kit.
`ppe replace PPE0001 --reason worn` closes the old issue and opens a fresh one in one act (refused, leaving the old kit in hand, when no replacement is in stock); `ppe return` restocks only good-condition kit, worn or damaged returns are written off, and `ppe lost` records a loss.
`ppe due` names overdue inspections, expired kit, kit held by people who have left and sizes running low; `ppe report` prices stock, kit out, write-offs and replacements falling due.

## Keys and padlocks

Register a lock with `key add-lock ALP-SB 'Alport signal box' --kind signal_box --station ALP --max-copies 2 --rekey-cost 120`, and cut copies only under authorisation with `key cut ALP-SB --serial A1 --authoriser SM01` -- the copy cap and stamped serials control duplicates.
`key issue KEY0001 --person JD01 --due DATE` puts a key in one active person's hands (never a second key to the same lock); `key verify KEY0001` records the holder presenting it, `key return` takes it back (a damaged key is destroyed, not reshelved), and `key destroy KEY0002 --witness SM01` destroys a spare under witness.
`key lost KEY0001` flags the lock as needing a rekey and blocks cutting further copies of the compromised generation; `key rekey ALP-SB --reason TEXT` supersedes every old key, recalls open issues, records the cost, and only then can new copies be cut.
`key due` names overdue returns, unverified holders, kit held by people who have left and locks awaiting rekey; `key report` totals the register and the rekey bill.

## Yard and shunting

Register roads with `yard add-siding ALP-CS 'Carriage siding' --station ALP --kind carriage --capacity 40`, examine them with `yard inspect ALP-CS --inspector SM01` (a `--fail` blocks the road until a pass; inspections fall due every 90 days and stale roads take no stock), and record where stock stands with `yard place ALP-CS --vehicle M123 --by SH01` -- the placer must hold the shunter competency, the siding kind must suit the vehicle, and occupancy is the summed lengths, so a road never takes more metres than it has.
Later movements are planned: `yard plan --vehicle M123 --to ALP-MX --shunter SH01 --date DATE` checks the destination against projected occupancy counting other planned moves, and `yard complete SHN0001 --brake-test-passed` re-checks the road as it then stands; a failed test is recorded with `yard fail`, stock in a ready formation is not shunted, and planning with no `--to` takes stock off the book.
`yard where --vehicle M123` answers where anything stands, `yard due` names blocked and inspection-overdue roads, nearly-full roads, stale moves and operational stock standing nowhere, and `yard report` totals capacity, occupancy and moves.

## Water columns and treatment

Register a column with `water add-column ALP-WC 'Alport column' --station ALP --source tank --flow 900 --tank-capacity 20000` (the station must have water; only tank-fed columns carry a tank, refilled with `water refill ALP-WC --litres 15000 --cost 45` and never past capacity).
Sample with `water sample ALP-WC --by SM01 --hardness 200 --ph 7.8 --chloride 60`: the verdict is derived from fixed limits, worst measure wins, and a column never sampled, stale over 30 days or failing does not fill a boiler.
Stock the compound with `water deliver-chemical --quantity-ml 20000 --cost 180 --supplier BoilerCare`, then `water fill ALP-WC --locomotive 7802 --litres 4000 --steaming STM0001` doses by litres and sampled hardness, draws the tank and the chemical stock down, and refuses steam-only, steaming-mismatch and short-stock fills alike.
`water status ALP-WC out_of_service --reason TEXT` takes a column out; returning it needs a fresh passing sample taken since it went out. `water due` names stale and failing samples, low tanks and low chemical; `water report` totals litres and dose by locomotive.

## Carriage cleaning and turnaround

Schedule with `cleaning schedule --formation F1 --kind turnaround --date DATE --from 07:30 --to 08:30 --lead LD01 --team 2 --service SVC1`: the vehicles then in the formation are snapshotted into tasks, estimated minutes are derived from the vehicles and seats divided by the team, a window shorter than the estimate is refused, and a turnaround tied to a service must finish 15 minutes before departure.
Work is per vehicle: `cleaning start CLN0001`, then `cleaning task CLN0001 --vehicle M123 --by CL01`, with `--fail --note TEXT` for a vehicle that cannot pass; a failed task blocks sign-off until re-cleaned, attempts counted.
`cleaning complete CLN0001 --inspector SM01 --quality 4 --consumables 12.50` signs off by somebody other than the lead; below 3 of 5 the job is recorded failed, not completed. `cleaning cleanliness F1` derives whether a rake is clean for a date, `cleaning due` names overdue jobs, rakes running tomorrow with no clean booked and carriages never cleaned, and `cleaning report` totals quality and consumables.

## Structures

Register with `structure add BR1 'River bridge' --kind bridge --section S1 --milepost 3200 --span 24 --max-axle 20 --watercourse --scour-risk high` (the milepost must lie on the section; a station structure uses `--station ALP`).
Examine with `structure exam BR1 --kind principal --examiner EX01 --condition 3`: general exams are yearly, principal six-yearly and scour three-yearly over water, and principal/scour examiners must hold the structures-examiner competency in date.
Raise defects with `structure defect BR1 --severity major --category scour --description TEXT --by EX01`; restrictions are derived from open defects, never flagged. Plan and complete remedial works with `structure plan-work` / `structure complete-work SWK0001 --by SM01 --cost 4500`, which closes the defect the work was planned for.
**`structure limits S1`** aggregates a section's structures into the speed and axle load a train may use; `structure due` names overdue exams and defects, critical defects and restricted structures, and `structure report` totals kinds, open severities and remedial spend.

## Lineside vegetation

Register zones with `vegetation add-zone VZ1 'Alport cutting' --section S1 --from 1000 --to 3000 --side up --habitat cutting --leaf-risk high`; zones on the same side of a section may not overlap.
Survey with `vegetation survey VZ1 --by PW01 --clearance-mm 900 --hazardous-trees 2`: growth inside 1.5m of the rail or any hazardous tree fails, inside 3m or obstructed sighting is advisory, and an infringement stands until a later survey clears it.
Plan work with `vegetation plan-work VZ1 --kind tree_fell --description TEXT --planned DATE --contractor Treeworks`; disturbing work in the nesting season (March to August) or where protected species are known needs `--nesting-check-by`. Completing work leaves the zone owing a re-survey.
**`vegetation leaf-risk S1`** derives leaf-fall adhesion risk and a recommended speed cap for the season; `vegetation due` names overdue surveys, infringements, hazardous trees and zones awaiting re-survey, and `vegetation report` totals habitats, chainage and spend.

## Signalling assets

Register with `signalling add ALP-SB 'Alport signal box' --kind signal_box --station ALP --milepost 50 --levers 21` and `signalling add S1-HOME 'Home signal' --kind semaphore_signal --section S1 --milepost 800`.
Test with `signalling test S1-HOME --by SG01`: signals and points are quarterly, track circuits half-yearly, frames and boxes yearly; a signalling technician tests everything, a signalman may test a signal, and `--fail --note TEXT` raises a fault at once.
Report faults with `signalling fault S1-TC --kind track_circuit_failure --severity safety --description TEXT --by SG01 --incident INC0001` and restore with `signalling restore SFT0001 --by ST01 --note TEXT` (technicians only, downtime derived).
**`signalling reliance S1`** answers whether a section's signalling may be relied on -- in use, test passed in date, no open major or safety fault; `signalling due` and `signalling report` name overdue tests, open faults, unreliable assets and downtime.

## Earthworks

Register with `earthworks add S1-EMB 'Alport embankment' --kind embankment --section S1 --from-m 500 --to-m 1800 --side up --height-cm 650 --angle 33 --material clay`; slopes on one side of a section may not overlap, a rock face stands at 45 degrees or steeper in rock, and an embankment steeper than 45 degrees is refused as a wall.
Inspect with `earthworks inspect S1-EMB --by PW01 --movement-mm 12 --waterlogged`: the verdict is derived from movement, cracking, waterlogging and burrows, `--kind principal` needs a structures examiner, and a failure raises a defect at once and monitors the slope.
Report defects with `earthworks defect S2-ROCK --kind rockfall --severity major --description TEXT --by PW01`, plan with `earthworks plan EWD0001 --kind netting --description TEXT --planned DATE --contractor RockCo` and `earthworks complete EWW0001 --by PW01 --cost-cents 480000 --note TEXT` closes the defect and leaves a re-inspection owing.
**`earthworks risk S1`** answers the restriction a section's slopes derive -- critical closes it, major caps 15 km/h, minor 25; `earthworks due` and `earthworks report` name overdue inspections and defects, re-inspections owed and works cost.

## Boundary fencing

Register with `fencing add S1-UP 'Meadow boundary' --kind stock_fence --section S1 --from-m 0 --to-m 3200 --side up --gate --livestock`; a stock fence without livestock beyond it is refused, and station runs take `--station ALP --length-m 180` instead.
Inspect with `fencing inspect S1-UP --by PW01 --gaps 1 --note TEXT`: the verdict is derived from gaps, broken posts and gate security against what lies beyond, and a failure raises a breach at once.
Report with `fencing breach S1-UP --kind livestock_escape --severity critical --description TEXT --by PW01`, make safe with `fencing temporary FBR0001 --by PW01 --note TEXT` and close with `fencing repair FBR0001 --by PW01 --cost-cents 36000 --note TEXT`; a temporary fix never closes a breach.
Plan renewal with `fencing plan S1-UP --kind renewal --metres 800 --description TEXT --planned DATE --contractor FenceCo` and `fencing complete FRN0001 --by PW01 --cost-cents 960000 --note TEXT`; **`fencing integrity S1`** answers whether a section's boundary is secure, and `fencing due`/`fencing report` name overdue inspections, breaches awaiting permanent repair and cost per metre.

## Permanent way

Register with `track add S1-A 'Alport straight' --section S1 --from-m 0 --to-m 3200 --rail bs95r --ballast fouled --installed 1980-05-01`; lengths may not overlap on a section.
Inspect with `track inspect S1-A --by PW01 --gauge-mm 1455 --twist-mm 20 --note TEXT`: gauge, twist, broken sleepers and head wear derive the verdict, and a failure raises a defect at once.
Report with `track defect S1-A --kind dipped_joint --severity minor --description TEXT --by PW01`; severity derives the due date and the section restriction.
Plan with `track plan S1-A --kind resleeper --sleepers 240 --defect TDF0001 --lead PW01 --planned DATE --description TEXT` and `track complete TWK0001 --by PW01 --cost-cents 1200000 --note TEXT`; **`track restriction S1`** answers what the track allows, and `track due`/`track report` name overdue walks, lengths owing re-inspection and cost per metre.

## Fire safety

Register with `fire add EXT-ALP-1 --kind extinguisher_foam --station ALP --location 'booking hall' --capacity 9l`, or `--locomotive 7802` / `--vehicle NUMBER` for stock.
Check with `fire check EXT-ALP-1 --kind routine --result pass --by FS01` and `--kind service`; a failed check needs `--note TEXT` and raises a defect at once.
Record use with `fire discharge EXT-7802 --reason fire --by FS01 --note TEXT`; only a passed service check returns it to use. Close defects with `fire remedy FDF0001 --by FS01 --note TEXT --cost-cents 4500`.
Drill with `fire drill ALP --scenario station_building --by FS01 --present 42 --evacuated 42 --minutes 4`; **`fire readiness ALP`** answers whether a station could deal with a fire today, and `fire due`/`fire report` name overdue checks, discharged extinguishers and stations not ready.

## Waste

Commands: `waste add
status
carrier-add
carrier-status
carrier-renew
deposit
collect
list
carriers
show
due
report`.
A stream closes only when empty; a carrier licence renewal must extend the expiry.
Hazardous categories are oil, batteries and hazardous; recyclable categories are recycling, glass, metal, wood and green, counted only when the collected load was clean.

## Radios

Commands: `radio add
status
check
fault
remedy
issue
return
coverage
list
show
coverage-report
due
report`.
A set withdraws only when it is not issued out and carries no open fault.
Checks run weekly; coverage tests half-yearly per section.

## Turntables

Turntables and traversers are registered at a station with kind, drive, deck length and capacity; fitness is derived from inspection age, open defects and lockouts.
turntable add
turntable inspect
turntable defect / remedy
turntable lockout / release
turntable turn --loco CODE --operator CODE
turntable list / show / due / report

## Lifting equipment

Lifting equipment is registered with SWL and, for cranes, radius limits; exams, defects and planned lifts follow the load chart.
lifting add
lifting exam
lifting defect / remedy
lifting plan --load TEXT --load-kg N --appointed CODE --operator CODE
lifting complete / abort / cancel
lifting list / show / lifts / due / report

## Lamp room

The lamp room registers lamps by kind and power; services, defects, issues and the paraffin ledger keep every lamp accounted for.
lamp add
lamp service
lamp defect / remedy
lamp issue --to CODE [--service CODE]
lamp return
lamp fuel-deliver / fuel
lamp list / show / due / report

## Quality fixes

Quality fixes from the 0.73.0 grade: one shared enum check, code generation in the store layer, and no per-section station query in listings.

## Filming and location shoots

film add/recce/location/requirement/compliance/quote/pay/confirm run a location shoot; confirmation needs a suitable recce, decided requirements, insurance, an approved risk assessment and the deposit held.
film start/wrap-day/wrap/invoice/close finish the shoot and settle the account; film report shows the pipeline, deposits held and station utilisation.

## School and education visits

education programme-add/book/party/risk/safeguarding/session-add run a school visit; confirmation needs the ratio met, risk assessment acknowledged, a safeguarding lead and the deposit paid or waived.
education due lists unready visits, unpaid balances, refunds due and feedback owed; education report counts pupils reached by band.

## Utilities, generation and carbon

Supply points are meters at a station for electricity, gas or water; readings are cumulative and must move forward, with dial rollover accepted only when the implied use is plausible.
Each reading freezes its consumption and cost (units at tariff plus standing charge by days), so later tariff changes never rewrite history.
Bills reconcile against the readings covering their period; paying a different amount or a variance over ten percent needs an explanation on record.
Solar arrays record generation periods with an export split and income, judged against a seasonal expected-yield table.
Carbon factors are versioned by effective date and applied per reading; units before any factor are reported as unfactored, never as zero.
Efficiency projects move proposed to approved to installed to verified, and verification is measured from metered daily use either side of installation.

## Lineside ecology and protected species

Habitat sites sit at a station, on a section, or both when the station ends that section.
Protected classes carry seasonal restriction windows: nesting birds and schedule 1 species March to August, bats in hibernation and maternity seasons, great crested newts in spring, badgers through winter and spring.
Disturbing works are checked against species recorded at the site within the lookback period; a licence covering class, place and whole period, with its planned mitigation completed first, is the only way through.
Invasive stands track treatment rounds and clear checks; eradication needs three consecutive clear checks spanning a year, and a positive check reactivates the stand.
Condition surveys set the site score and the next review date two years out.

## Heritage archive and artefacts

Storage locations hold items up to a derived occupancy; sensitive categories and fragile items cannot enter an uncontrolled store, and environmental readings flag excursions from the location targets.
Items move accessioned to catalogued to on display, on loan or in conservation; insurance value is derived from valuation, with a higher uplift for fragile pieces.
Conservation treatments carry a cost ledger and may not worsen condition on completion.
Outward loans reserve items by period, freeze the required insurance cover when agreed, and need condition checks out and in; a damaged return quarantines the item and plans a follow-up assessment.
Digitisation needs a catalogued item, format-appropriate resolution and a unique checksum; deaccession needs an approver different from the proposer.

## Heritage bus feeders

Feeder routes link the home station to a town, mainline interchange, park-and-ride or event shuttle.
Stops are sequenced by minutes from the terminus and a route is only ready to schedule once its terminus and station stops exist.
Trips carry a bus and driver whose papers must cover the trip date, and may connect to a train service within the allowed window.
Bookings are capacity-gated against the assigned bus, fares are frozen at booking, and revenue and load are derived per route and date.

## Legacies and bequests

Pledged legacies record kind, estimate or share and any restriction while the supporter lives.
On notification an estate opens, maturing its pledge, and moves through probate before distribution.
Receipts before grant are interim and capped; allocations respect the restriction category and never exceed money received less costs.
Shortfalls close only through a separately approved write-off, and recognition is gated on money actually received.

## Sponsorship and naming

Assets are registered once with a tier and an annual rate; availability is derived, never stored.
Exclusive agreements may not overlap on an asset and shared deals are capped; naming rights need an exclusive deal.
Instalments are generated at signing, activation needs the first paid in full, and overdue is derived from the schedule.
Benefits are allowances per agreement year, plaques are approved by somebody other than the proposer, and renewal re-derives the rate.

## Railwayana auctions

Draft a sale with `auction sale-add` (buyer premium and seller commission percents, a per-lot fee on sold lots, and payment, collection and return deadlines in days), consign lots with `auction lot-add` while it is in draft, then `auction sale-catalogue` to freeze the terms and catalogue. After cataloguing, lots may only be withdrawn before the sale opens and a reserve may only be moved by someone other than whoever catalogued the sale.
Register bidders with `auction bidder-add` to issue paddle numbers, open the sale, and bid with `auction bid-add`: `--amount` is a floor bid, `--max` an absentee ceiling, and ceilings auto-raise by the published increments (`auction increments`) up to their maximum without ever being shown. Sellers cannot bid on their own lots. `auction lot-hammer` closes each lot sold at the top bid if it meets the reserve, otherwise unsold, freezing the premium, commission and fee split to the cent; the sale cannot close until every catalogued lot is hammered.
Buyers pay with `auction payment-add` (part payments allowed, never overpaying) and collect with `auction lot-collect` only once paid in full. Sellers are paid their frozen proceeds with `auction payout-add` only after the buyer has paid and the sale has closed, and never by whoever closed the sale. Unsold and withdrawn lots go back with `auction lot-return`; `auction sale-settle` reconciles the sale once every buyer and seller is paid. `auction report --sale CODE` is the settlement summary and `auction due` lists overdue payments, collections and returns, payouts ready to make and sales due to open.

## Camping coaches

A camping coach is a converted carriage parked at a station and let by the night (`camping coach-add`), registered with its berths, bedrooms, facilities and its own peak and off-peak nightly rates; peak season is July and August plus 20 December to 2 January. Stays are at least two nights -- three when they take in a peak-season Friday or Saturday night -- and at most twenty-eight. Taking a coach out of service (`camping closure-add`) refuses to overlap a booking that holds the dates, and bookings in turn refuse dates inside a closure; the closure end date is the first day the coach can be let again.
A booking starts as an enquiry, a priced quote that does not hold the dates and reports any clash, can be reserved to hold the dates for seven days, and is confirmed to freeze the price: nights at the seasonal rates plus per-night child and dog extras, a 25% deposit due within seven days, and the balance plus a refundable $150 damage hold due fourteen days before arrival. Payments are partial-friendly but may not overpay, and no money is taken before confirmation. Cancelling refunds a tiered share of the price paid by notice given (100% at 56 days down to nothing inside a week) with the damage hold always returned whole; a no-show forfeits the price and returns only the hold.
Check-in needs the bill settled in full and the coach turned round: the turnaround raised at the previous departure -- cleaning, linen, gas and water checks, each recorded as it is done -- must be signed off first. Check-out records the coach's condition and any damage charge against the hold, the unspent remainder being the refund and any excess staying owed; a charge above $50 must name a second actor who approved it. `camping due` lists overdue deposits, balances falling due, today's arrivals and departures, expiring holds and pending turnarounds, and `camping report` gives occupancy and revenue by coach and by month, with revenue recognised night by night from the frozen rates.

## Asbestos register

Surveys are commissioned against a station, locomotive, vehicle, structure or free-text building as management, refurbishment or demolition work, and run commissioned, in progress, reported, then closed by a second person who is neither the surveyor nor the commissioner. A management survey may close with materials left in place once each is priority-assessed and has a management action; a refurbishment or demolition survey may only close when nothing asbestos-containing remains present.
Each material's risk is derived, never asserted: a material score from product, fibre, condition and surface tables (unknown fibre is presumed crocidolite until sampled) plus a priority score from occupancy, activity, exposure and maintenance gives a combined band that sets the recommended action and the reinspection interval. Unassessed materials are chased monthly. Samples confirm presumed materials, and a material is downgraded to not-asbestos only on the latest none-detected sample, cited by someone other than the sampler and the recorder.
Management actions (monitor, encapsulate, enclose, remove, restrict access) carry an owner and due date, with overdue derived; encapsulation seals the surface and enclosure makes the material inaccessible, both re-deriving the score. Licensable removal -- friable products, amphibole board, or a high material score -- needs a licensed contractor, fourteen days' notification and an enclosure, and completes only with a clearance certificate, a passed air test, a waste consignment reference and the cost recorded. Before intrusive work, run the permit check for the location: it is blocked by the absence of a reported survey, unassessed presumed materials, overdue actions on high-risk materials, a restriction in force, or a removal enclosure currently up.

## Apprenticeships: programmes, rotations, funding and gateway

A programme is the standard the workshops train to: level, planned duration, funding-band cap, off-the-job percentage, review interval, required rotation areas, English and maths levels, and the share of funding withheld until completion. An apprentice is a crew person on one programme with a mentor (at most four live apprentices each), an employer co-investing a percentage of the funding, and recognised prior learning that shortens the duration and shrinks the cap in proportion, never below twelve months. Planned end is always derived from the start, the effective duration and every day spent on a break in learning, so a break visibly pushes the end date out; withdrawal from any live state stops funding at once.
Rotations through the boiler shop, machine shop, carriage and wagon, permanent way, signalling, electrical and fabrication areas may not overlap each other or a break, must sit inside the apprenticeship dates, and are signed off by their supervisor once they have run their course. Off-the-job hours are logged monthly against contracted hours, with the percentage and shortfall derived from the totals, and progress reviews fall due every programme interval from the start or the last review, so overdue reviews surface in the due list and report. Funding is its own ledger: the completion share is withheld, the rest spreads over the effective duration in monthly instalments that sum to the cent, each claim splits between employer co-investment and levy, a month partly on a break is pro-rated by its active days, and claims are paid against a reference or reversed with a reason.
Gateway is a gate, not a formality: minimum duration served, the planned end in sight, every required area signed off with no rotation left unsigned, the off-the-job percentage met, a current review at ninety percent progress or better, English and maths at the required levels, and a mentor in place -- `gateway-check` lists exactly what blocks it. The end-point assessment is booked with an independent assessor, never the mentor, a rotation supervisor, a reviewer or the apprentice, and graded pass, merit, distinction or fail; a fail returns the apprentice to gateway for a resit at least four weeks later up to the attempt limit. A pass completes the apprenticeship, issues the certificate reference, and only then releases the withheld completion funding.

## Shared record lookup

The coded-record lookup and stored-date parsing live once in store.py (get_record, parse_stored_date); domain modules import them instead of carrying verbatim copies, so a fix to lookup semantics lands everywhere at once.

## Lineside drainage

Drainage assets sit inside the section they claim: the milepost must fall between its two stations. Culverts and siphons register by bore diameter, ditches and drain runs by length.
An inspection's silt share and condition grade set a risk band -- urgent (condition 4-5 or half-silted) returns in 90 days, watch in a year, sound in two years -- and inspections are never backdated over a newer one.
Jetting, rodding, desilting and excavation complete by writing a clearance inspection with the silt removed, so the asset's risk reflects work done, not work intended. Retiring an asset with planned work is refused.
A flood is reported against the asset that failed or its section, with water depth and closed minutes; major means the line closed, and a flood resolves only with a recorded cause.

## Safeguarding

A disclosure check records level, barred lists searched, certificate number and expiry (three years by default); a basic or standard check searches no barred list, and an enhanced barred check must say which list. One live check per person: recording a newer one supersedes the old.
Each safeguarded role declares its minimum check level, required barred list and training level. Clearance lists every reason a person is not cleared on a given day -- wrong level, wrong list, expired check or training -- and assignment to a role is refused until the list is empty.
Revoking the live check (for example when the update service flags new information) reports the assignments it uncovers; safeguarding due keeps listing uncovered assignments, expiring checks and open concerns by age.
A concern can be raised against a person or a situation. High and critical concerns are referred externally before they can close -- never closed in-house -- and every closure records its outcome.

## First aid

Register AEDs and kits with `firstaid unit-add`; AEDs need a serial number and pad/battery expiry dates.
Record interval checks with `firstaid check`; `firstaid overdue` lists units past their check interval or expiry.
Log a use with `firstaid use`; an AED then waits for new pads before returning to service.
Track qualified first aiders and certificate expiry with `firstaid qualify` and `firstaid cover`.

## Paint shop

Define liveries and register paint batches with `paintshop livery-add` and `paintshop batch-add`; expiry is received date plus shelf life.
Book spray booths with `paintshop booth-book`; overlaps, short booths and out-of-service booths are refused.
Run repaint jobs stage by stage with `paintshop stage-start`/`stage-done`; only lining and signwriting may be skipped, with a reason.
Complete with `paintshop complete` once QC is done and a sign-off name is given.

## Volunteer bothy

Add rooms and beds with `bothy room-add` and `bothy bed-add`; occupancy is capped at the room fire limit.
Book with `bothy book`; a bed or person cannot hold overlapping bookings.
Pay the key deposit with `bothy deposit` before `bothy check-in` issues the key.
Check out with the key returned, then record cleaning with `bothy clean` before the next arrival.

## Footplate experiences

Book with `footplate book`, take staged payments with `footplate pay`, then `confirm`, `reschedule`, `cancel` (refund by notice), `complete` or `no-show`.
The locomotive must be fit and the instructor competent in date on the session day; overlapping sessions for either are refused.
Use `footplate due` for sessions awaiting deposit or balance and `footplate report` for the money summary.

## Lineside telegraph and telephone circuits

Register circuits with `telegraph add`, record measured tests with `telegraph test`, report and restore faults with `telegraph fault`/`restore` (signalling technician only).
Reliance is derived, never flagged: `telegraph reliance` says whether a working circuit of a kind links two stations today.
Use `telegraph due` for overdue tests and open faults; a circuit with open faults cannot be decommissioned.

## Drone flights

Register pilots with `drones pilot-add`, renew cover with `drones insurance`, then `request`, `approve`/`reject`, `cancel`, `complete` and `link-incident` for flights that went wrong.
A flight overlapping a live service over the same station or section is refused, as are overlapping flights for one pilot or at one location.
Use `drones due` for expiring insurance/competency and stale requests, and `drones report` for totals by status and purpose.

## Guided tours

Schedule with `tour add`, take party bookings with `tour book` and staged payments with `tour pay`, then `confirm`, `cancel` or `no-show` per booking.
Confirm the departure with `tour confirm-tour` once the minimum group is confirmed; `tour complete` records attended heads.
Use `tour due` for outstanding deposits, balances and tours below minimum group, and `tour report` for heads and money totals.

## Uniforms

Uniform garments are catalogued by kind and size with stock, replacement cost, deposit and cleaning turnaround; available stock is derived from issued, laundry and written-off counts.
An issue needs an active person holding an in-date competency for the garment's roles, one open garment per kind, and no unpaid charge outstanding. Deposits default to half the replacement cost and may be paid in instalments.
Returns in good or worn condition carry no charge; damaged defaults to half replacement and lost to full replacement, explicit charges capped at replacement cost. The deposit refund is net of charges and any excess stays owing.
Returned garments go through laundry and cannot be collected before their ready date; a size exchange carries the deposit across. Write-offs need a reason and cannot exceed shelf stock; a garment cannot retire while pieces are out or in laundry.

## Lineside patrols

A patrol route covers a chainage stretch of one section on one side; live routes may not overlap the same ground. Frequency and anchor generate due dates with a grace window by frequency.
The walker must hold an in-date patrol competency on the day, rechecked on assignment, rescheduling and completion; patrols clash with neither the walker's other patrols nor engineering possessions of the section.
Completion needs at least 95 percent of the route covered at an inspecting pace; a partial walk of half or more is recorded with notes and the route stays due, and a missed patrol may be rescheduled within limits.
Findings must lie within the covered stretch and each raises a follow-up action due by severity; closure needs an evidence note. The compliance report compares generated due dates with completed and partial walks per route and section.

## Visiting locomotives

A visiting locomotive never joins home stock: the agreement records owner, identity, weight, certificates, transport mode, daily fee and planned running days.
Insurance must span arrival to departure with minimum cover, and the deposit (default a quarter of planned hire) must be paid before arrival; inbound movement must have landed.
An assessor records each section's axle limit and gauging verdict; permitted sections and speeds derive from axle load, gauging, section limits and steep gradients. First steaming needs overall gauging passed and a home pilot whose competency runs to departure.
Running days charge the daily fee plus coal and water at agreed rates; damage liability is split by percentage and unnotified damage blocks departure. Cancellation fees tier by notice, extensions recheck insurance and pilot, and settlement needs damage resolved and the balance paid.

## Gala weekends

A gala is planned in draft, published once a locomotive is rostered and a service planned, started only when readiness blockers are clear, and closed after the last day once hire fees are paid or waived.
Rover sales respect daily admission capacity, refund tiers by notice, and single wristband check-in inside validity.
Cancelling a gala refunds live sales in full and releases slots, shifts and fees.

## Failed-train rescues

A rescue cannot move without a live authority for the occupied section; expired authority blocks dispatch, coupling and hauling clear.
Passengers aboard must reconcile exactly with detrained plus remaining before close, with welfare checks every 45 minutes while anyone waits.
Close requires the line reopened, authority surrendered, transport finished and costs recorded.

## Low adhesion and leaf fall

A poor-adhesion report names the section, railhead condition and any wheelslip or slide; operations assess it and may impose a temporary speed restriction capped by severity and line speed.
Treatment runs need a fit locomotive with a passed sander check inside seven days; gel use is derived from section length and costed exactly.
A passing retest after treatment clears the report and lifts its restrictions; delays are attributed per service and section.

## Boiler washouts and water treatment

A washout falls due after the steaming-day or calendar limit from the shed book baseline; returning a locomotive writes the shed-book washout row so the two never disagree.
Stages enforce cooling, washing and steam-raising minima, and inspection needs a fitter with current competency.
Critical findings raise safety defects immediately; return needs a fresh in-spec water test and current boiler certificate and exam.

## Gauging and clearance

Loading-gauge profiles are measured as half-widths at heights plus sway and bounce allowances, approved by a structures examiner who did not measure them; approving a new profile supersedes the old one and stales its assessments.
Structure clearances (platforms, bridges, tunnels, signals) are surveyed per section or station with re-survey due dates; track work pulls due dates in and stales assessments.
Assessments derive clear/restricted/foul verdicts from the worst margin, capping speed at 25/10/5 km/h as margins shrink and prohibiting foul stock; overdue surveys cap the verdict.
Gauging runs prove the envelope physically: contact or negative-margin findings are critical, raise a safety defect, invalidate the clearance, and block completion until resolved.

## Event recorders

Recorder units are fitted only with calibration in date; removal needs a download covering the fitted period, and a fault on a locomotive raises a major defect.
Downloads are checksum-verified, non-overlapping, and gap-accounted; a checksum mismatch quarantines the unit at once.
Events derive severity floors from overspeed magnitude, deceleration, overrun distance and gap length that the recorder cannot talk down; critical events raise incidents automatically.
Review is by a competent person who is not the driver; major and critical events cannot close without an incident or defect carrying them, and linked defects/incidents must be resolved/closed first.

## Detonators and fog signals

Every quantity change is a movement row with signed bucket deltas; shelf, outstanding and quarantine balances are derived sums, never counters.
Expired stock is never issued, placed or transferred; issues are FEFO and competency-checked by destination, with due-back clocks.
Fog working needs a same-day fog observation under 500m visibility and at least two detonators placed; protection needs three; a misfire raises a major incident and enforces the thirty-minute wait.
Disposal needs a station-master authoriser and a different witness; a stocktake discrepancy freezes the store until a different station master resolves it.

## Ballast and sleeper renewal

Ballast renewal is ledger-based: pile and job balances are sums over movements, never counters.
A renewal job completes only when placed and installed quantities, tamping passes, spoil remainder, after-profile tolerances and settlement all pass, signed off by someone other than the supervisor.

## Wheelsets and tyres

Wheelset profile dimensions are integer tenths of a millimetre; a measurement is judged pass, monitor, restricted, quarantined or condemned against the set's own limits.
A condemned or quarantined set cannot be fitted, turning cannot go below minimum diameter, and restrictions clear only through the answering work.

## Winter operations

Winter readiness is derived, never declared: checklist settled, a serviceable in-date plough, de-icer at or above minimum, no open heater fault and no frozen water point.
A section reopens only on a fresh reading at or below the reopen threshold after a completed clearance run, with no open high-risk ice inspection.

## Board pack

`board pack --from DATE --to DATE` folds one period (up to a year) across every department from the source books at read time: services planned, ran, cancelled and unrecorded with arrival punctuality and delay causes; passengers and net ticket yield; retail; membership joins, lapses, payments and gift-aided donations; charter hire value and cancellation fees; invoices issued, cash received and overdue at period end; incidents by severity with unnotified notifiable cases; defect backlog movement and workshop cost; duty-shift fill rate; and fleet status with boiler certificates and exams falling due in 90 days.
The previous period of the same length rides alongside with headline deltas, and an attention list names unnotified incidents, overdue invoices, unrecorded services, expiring certificates and unfilled duty places.
Rates with a zero denominator are null, never a fabricated zero.

## Fleet availability forecast

A forecast (`fleetcast create --from DATE --weeks N --required-locomotives N --required-carriages N`) derives one verdict per locomotive and vehicle per week from the books as they stand: withdrawn or in-maintenance stock is unavailable, stored stock is at risk, a boiler certificate or exam expiring inside a week puts that week at risk and every later week unavailable, an open safety defect is unavailable and a major one at risk, and a workshop job scheduled in a week puts it at risk (an overhaul makes it unavailable).
The weekly summary counts available locomotives and carriages against the requirement the forecast was made with, so shortfall weeks are named numbers. `fleetcast publish` freezes a draft as the current forecast, superseding any published forecast for the same start date; the replaced snapshot stays on the book.
When the books change, make a new forecast and `fleetcast compare OLD NEW` names every asset-week whose verdict moved, in which direction, plus assets that joined or left the fleet book. `fleetcast report --on DATE` answers from the published forecast covering that date.

## Volunteer recruitment

A campaign (`recruit campaign add TITLE --role ROLE --target N --opens DATE --closes DATE`, then `recruit campaign open`) names the role it is filling -- crew roles and station duty roles alike -- and how many people it needs. Applicants (`recruit applicant add`) join only an open campaign inside its window, once per contact, with their source recorded.
The funnel runs applied, screened, induction, trial, then accepted or waitlisted; rejection and withdrawal require a reason and every move is an event row, so the history is the audit trail. Acceptance (`recruit applicant advance APP accepted --person-code CODE` or `--person CODE`) creates or links the crew-book person in the same transaction. A campaign that has accepted its target refuses another acceptance -- waitlist instead.
Closing or cancelling with undecided applicants refuses unless `--force` withdraws each of them with the reason recorded. `recruit report` derives funnel conversion by stage, acceptance rate by source, median days from application to acceptance, and applicants sitting in one stage beyond the stale threshold.

## Volunteer retention

Activity is derived from the books that already record turns: completed duty shifts and rostered turns on completed services. `retention person CODE` folds them into tenure, years of service, lifetime and last-year minutes, no-show rate, last activity and a standing -- active, quiet (no turn inside the quiet threshold and nothing booked), never active (past the new-joiner grace with no turn at all), settling in, suspended or left. `retention at-risk` is the coordinator's chase list, worst first; a quiet volunteer with a turn booked is not chased.
Long-service awards (`retention award add CODE --years N`) present once per milestone (1, 5, 10, 15, 20, 25, 30, 40, 50 years) and only after the anniversary has passed; `retention milestones --within-days N` lists anniversaries due and near. Check-ins (`retention checkin add CODE --kind check_in|return_plan|mentor|exit_interview --outcome ...`) record the intervention: a return plan needs a follow-up date, a mentor pairing names an active mentor, and overdue follow-ups surface in `retention report` alongside cohort retention by joining year, standings and median tenure.

## Locomotive lifecycle cost and overhaul funds

`lifecycle cost LOCO --from DATE --to DATE` folds the books a locomotive's cost is scattered across -- fuel issues by commodity, completed workshop jobs, overhaul project spend, steamings and completed services hauled -- into total cost, cost per kilometre and cost per steaming for the period. `lifecycle report` is the fleet league table for a period plus fund pace.
An overhaul fund (`lifecycle fund add LOCO --target AMOUNT --from DATE --months N`) is the sinking fund for the next overhaul: one active fund per locomotive, contributions build the balance, and pace is straight-line against the cycle (expected balance today, funded share, monthly amount still needed). A release (`lifecycle fund release FND --amount AMOUNT --project OVP`) pays only against real overhaul-project spend on the same locomotive, never more than the project has spent or the fund holds. A fund closes only at a zero balance, freeing the locomotive for the next cycle.

## Fare reviews

A fare review (`farereview create TITLE --from DATE --to DATE --propose CODE=AMOUNT [--propose ...] --elasticity -0.40`) freezes a baseline window from the booking book -- paid and checked-in passengers, bookings and gross per fare -- and prices each proposal against it with a stated demand elasticity, projecting passengers and revenue per line plus a sensitivity table at other elasticities. No fare may move more than half in one review, and a proposal must actually change the price.
A draft is approved or rejected; only an approved review applies (`farereview apply FRV`), and applying refuses if any fare was repriced or retired since the snapshot, so a stale review is remade rather than forced. Applying writes through the ordinary fare-price path, so sold tickets keep their snapshot prices.

## Departure boards and journeys

`departures board STATION --on DATE` derives the public board from the service book: every train calling at the station, intermediate times interpolated by distance between the booked endpoints, cancelled trains kept on the board and marked. `departures next STATION --after HH:MM` lists the next catchable trains, and `departures day` prints the whole day's calling patterns.
`departures journey FROM TO --on DATE [--after HH:MM] [--min-connection N]` offers direct and one-change options earliest-arrival first, honouring the minimum connection time at the change station. Nothing here writes; if the board is wrong, the service book is wrong.

## Risk register

A hazard (`risks add TITLE --category KIND --likelihood N --severity N --owner CODE --review-due DATE [--station CODE|--section CODE]`) is scored on the five-by-five matrix and banded low, medium, high or extreme; categories match the incident book's kinds so the two read against each other. Controls (`risks control RSK --kind elimination|engineering|administrative|ppe`) record what stands between the hazard and harm, and a review (`risks review RSK --reviewer CODE --likelihood N --severity N --decision continue|escalate|accept|close`) re-scores the residual risk and moves the review date on.
A hazard whose residual band is high or extreme cannot close; it must be mitigated further or formally accepted with a reason. `risks report` ranks live hazards by residual score, lists overdue reviews, and sets incident counts per category over the last year beside the hazards, flagging categories with incidents but no live hazard.

## Competency succession

Depth is derived from the crew book: `succession depth` counts, per role, the active holders whose competency is in date, those expiring soon, and a verdict against a minimum depth -- critical at one holder or none, thin below the minimum, healthy at it. A person who is the sole holder of several roles is named as a key person.
A plan (`succession plan add --role ROLE --candidate CODE --mentor CODE --target DATE`) names a candidate who does not hold the role yet and a mentor who does; it moves planned, in training, then ready only once the candidate's competency is on the book and in date. `succession report` flags roles below minimum depth with no live plan, and plans past their target date.

## Load factor

`loadfactor report --from DATE --to DATE` folds formation capacity, bookings and station distances per service: seats offered, passengers carried (paid and checked in), load percentage, seat-kilometres offered and filled, and revenue per seat-kilometre. Cuts by service kind, weekday, departure band and locomotive ride alongside, with sell-outs (at or over `--sellout` percent) and near-empty services (at or under `--empty` percent) named. `loadfactor fullest` ranks the fullest services in a period for formation planning.

## Station adoption

A community group adopts a station (`adoption group add NAME --station CODE --lead CODE`): one live group per station, led by an active volunteer. Tasks (`adoption task add ADOPT TITLE --kind gardening|cleaning|painting|posters|litter|planters|inspection|other --due DATE`) commit the group to work; completing one records the volunteers and minutes actually given. Inspections (`adoption inspect ADOPT --inspector CODE --score N`) are independent -- the group lead cannot inspect their own station.
A group ends only with no planned tasks outstanding. `adoption report` lists unadopted stations, overdue tasks, total volunteer minutes, and groups whose latest inspection is stale or missing.

## Actor registry

An actor (`actor add NAME --role ROLE [--person CODE]`, ROLE one of admin, operator, viewer) is a named writer on the registry. The first actor registered must be an admin, and from then on only admins register, suspend (`actor suspend ACT --reason TEXT`), reinstate or re-role (`actor role ACT ROLE`) anyone; the last active admin can neither be suspended nor demoted.
Once the registry holds anyone, every write is authorised at its audit row inside the same transaction: an unregistered name, a suspended actor or a viewer is refused with `not_authorized` and nothing is left behind. An empty registry enforces nothing, so a database that never registers anyone behaves exactly as before -- unless the actor policy requires a registry (`actor policy set --require-registry`; `actor policy show` reads it back), in which case an empty registry refuses every write except registering the first admin. Only admins change the policy once anyone is registered. Importing into a fresh empty database is exempt, because the registry arrives with the data.
**`actor report`** shows whether enforcement is on, the role counts, suspended and dormant actors, and the audit history written by names that were never registered.

## Crew fatigue

fatigue report --from DATE --to DATE [--min-rest-hours 12] [--max-week-hours 60] [--max-consecutive-days 6] ranks people heaviest first and flags rest breaches, heavy weeks and long runs.
fatigue person CODE --from DATE --to DATE lists one person's turns with the rest before each, so a late duty shift before an early train is visible even though neither book alone would refuse it.

## Timetable robustness

robustness report --from DATE --to DATE [--min-slack-minutes 5] [--min-turnaround-minutes 15] [--min-crossing-minutes 5] lists tight-slack services, tight turnarounds, crossing pairs tightest first, absorption aggregates and a per-day breakdown.
robustness service CODE [--on DATE] re-derives one service in its whole day's context, with per-section effective speeds and estimated entry and exit times. Cancelled services are excluded and refused in detail; a broken route is flagged, never guessed.

## Observability

observability report [--as-of DATE] [--stale-days 30] bounds the audit trail at as-of so past reports re-run identically; child tables audited through their parent are named as blind spots, not accusations.
observability actor NAME [--as-of DATE] breaks one writer's activity down by book and action; an unknown actor is refused, not reported empty.

## Brake tests

Record a test with `braketest record LOCO --tester CODE --kind continuity
leakage
full --vehicles N --created INHG --held INHG --held-minutes M`; a full test adds `--vehicle NUMBER:PISTON_MM:ok
fail:ok
fail` per vehicle. The verdict is derived from the limits, never declared.
A failure places one live restriction on the locomotive; only a later passing full test lifts it. `braketest restrictions` lists them and `braketest report` shows restricted, stale-pass and retest-awaiting locomotives with the window pass rate.

## Rule book amendments

Draft with `rulebook amendment add TITLE --section S --summary TEXT --role driver --role guard`, issue with `rulebook amendment issue RULE --effective DATE`, and record reading with `rulebook ack RULE --person CODE`. Only active people holding a live competency in a bound role can acknowledge.
The outstanding list is derived from the competency register at asking time. `rulebook report` names amendments in force with people still outstanding and those taking effect soon.

## Edmondson ticket stock

Open a book with `ticketstock book add --station CODE --kind adult --serial-from N --serial-to N --face 12.50`; move stock with `ticketstock issue TSB --quantity N --by CODE` and `ticketstock spoil TSB --quantity N --by CODE --reason TEXT`, always contiguous from the next serial.
Count with `ticketstock count TSB --counted N --by CODE`; a variance opens a discrepancy that must be resolved (`ticketstock resolve TSC --resolution TEXT`) before the book closes. `ticketstock report` shows remaining stock, face value, low books and open discrepancies.

## Boiler water treatment

Sample with `waterchem sample LOCO --by CODE --ph 10.8 --alkalinity 2200 --hardness 4 --tds 1800`. The verdict is derived from the limits. An out-of-specification sample opens one action per locomotive.
Treat with `waterchem treat WQA --kind dose
blowdown
washout
inspect --by CODE`; the action stays open until a retest sample is back in specification. `waterchem report` shows open actions, overdue samples and the in-spec rate.

## Lineside trespass

Record with `trespass record --kind trespass --section S1 --by CODE --description TEXT` (or `--station`, exactly one place). Plan follow-ups with `trespass action add TRS TITLE --kind fence_repair --owner CODE --due DATE`.
An incident closes only with no planned actions outstanding; `--status no_further_action` needs a reason. `trespass report` folds incidents into hotspots, overdue actions and delay cost.

## Structured logging

Set `WHISTLEPOST_LOG` to a file path (created `0600`) or `stderr` and every mutation's audit write and every refused command is mirrored as one JSON object per line -- timestamp, level, actor, action, entity, error code -- for log tooling. Unset, nothing is logged; the in-database audit trail is unaffected either way.
