# Changelog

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
