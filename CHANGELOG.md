# Changelog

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
