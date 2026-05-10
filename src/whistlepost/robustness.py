"""Timetable robustness: where the slack is, and where it is not.

A booked path can look comfortable in the working timetable and
still have nothing to give: two minutes over the minimum running
time, a four-minute turnround at the terminus, an opposing train
booked onto the single line moments after this one clears it.
No single book shows that.  The service book knows the booked
times, the line book knows section lengths and speed limits, the
formation book knows which set works the next train, and the
actuals book knows whether a late start was recovered or carried
to the destination.

This module folds those books per service over any window and
derives, at read time in two queries:

* scheduled minutes against the minimum running time over the
  sections between the booked stations (the same route rule as
  ``line.sections_between``: every section whose endpoints both
  lie between the two mileposts), at the lower of section limit
  and locomotive maximum, with restricted sections capped at
  15 km/h exactly as service planning caps them -- so slack is
  scheduled minus that minimum, and slack percent is slack as a
  share of the scheduled minutes.  Weather caps are not applied:
  this is the booked timetable against the booked line, not
  against a particular day's restrictions;
* the turnround margin to the same formation's next service that
  day, and whether that next service even starts where this one
  finishes;
* single-line crossing tightness against opposing services of a
  different formation sharing a single-track section.  There are
  no booked intermediate times, so each service's occupancy of a
  section is estimated by interpolating its booked times by
  cumulative section length along the route (the departure
  board's own convention), and the separation is the gap between
  the two estimated occupancies -- negative if they overlap.
  It is an estimate and is labelled as one in the detail view;
* delay absorption where actuals were recorded: departure delay
  against arrival delay, minutes absorbed (negative when the
  train lost more time on the road) and, for a late departure,
  the share of that lateness recovered by arrival.

Thresholds are parameters with stated defaults, not hidden
constants: a service is flagged, never silently judged.
Cancelled services are excluded; planned, confirmed and
completed services are the timetable being judged.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ValidationError
from .store import Store
from .trains import get_service
from .values import format_time, require_int_range

DEFAULT_MIN_SLACK_MINUTES = 5
DEFAULT_MIN_TURNAROUND_MINUTES = 15
DEFAULT_MIN_CROSSING_MINUTES = 5
RESTRICTED_SPEED_KMH = 15


def _check_window(from_date: date, to_date: date) -> None:
    if to_date < from_date:
        raise ValidationError(
            f"window ends {to_date.isoformat()} before it starts"
            f" {from_date.isoformat()}"
        )


def _check_thresholds(
    min_slack_minutes: int,
    min_turnaround_minutes: int,
    min_crossing_minutes: int,
) -> None:
    require_int_range(min_slack_minutes, what="minimum slack minutes", low=0, high=240)
    require_int_range(
        min_turnaround_minutes,
        what="minimum turnaround minutes",
        low=0,
        high=480,
    )
    require_int_range(
        min_crossing_minutes,
        what="minimum crossing separation minutes",
        low=0,
        high=240,
    )


def _sections(store: Store) -> list[dict[str, Any]]:
    """Every section with its endpoint mileposts, in one query."""
    rows = store.all(
        "SELECT s.id AS id, s.code AS code, s.length_m AS length_m,"
        " s.track AS track, s.speed_limit_kmh AS speed_limit_kmh,"
        " s.status AS status,"
        " a.milepost_m AS from_milepost_m, b.milepost_m AS to_milepost_m"
        " FROM sections s"
        " JOIN stations a ON a.id = s.from_station_id"
        " JOIN stations b ON b.id = s.to_station_id"
        " ORDER BY MIN(a.milepost_m, b.milepost_m), s.id"
    )
    for row in rows:
        row["low_m"] = min(int(row["from_milepost_m"]), int(row["to_milepost_m"]))
        row["high_m"] = max(int(row["from_milepost_m"]), int(row["to_milepost_m"]))
    return rows


def _route(
    sections: list[dict[str, Any]], from_m: int, to_m: int
) -> list[dict[str, Any]]:
    """Sections between two mileposts, in running order.

    The same rule ``line.sections_between`` applies per service,
    folded over the one batched section list instead of a query
    per service.
    """
    low, high = min(from_m, to_m), max(from_m, to_m)
    route = [
        section
        for section in sections
        if low <= int(section["low_m"]) and int(section["high_m"]) <= high
    ]
    if from_m > to_m:
        route.reverse()
    return route


def _route_complete(route: list[dict[str, Any]], from_m: int, to_m: int) -> bool:
    """Whether the sections chain unbroken between the mileposts."""
    if not route:
        return False
    low, high = min(from_m, to_m), max(from_m, to_m)
    cursor = low
    for section in sorted(route, key=lambda s: int(s["low_m"])):
        if int(section["low_m"]) != cursor:
            return False
        cursor = int(section["high_m"])
    return cursor == high


def _effective_speed_kmh(section: dict[str, Any], loco_max_speed_kmh: int) -> int:
    speed = min(int(section["speed_limit_kmh"]), loco_max_speed_kmh)
    if section["status"] == "restricted":
        speed = min(speed, RESTRICTED_SPEED_KMH)
    return speed


def _minimum_minutes(route: list[dict[str, Any]], loco_max_speed_kmh: int) -> float:
    return sum(
        int(section["length_m"])
        / 1000
        / _effective_speed_kmh(section, loco_max_speed_kmh)
        * 60
        for section in route
    )


def _section_windows(
    route: list[dict[str, Any]], depart_min: int, arrive_min: int
) -> dict[int, tuple[float, float]]:
    """Estimated occupancy of each section, interpolated by length."""
    total_m = sum(int(section["length_m"]) for section in route)
    windows: dict[int, tuple[float, float]] = {}
    if not total_m:
        return windows
    span = arrive_min - depart_min
    done_m = 0
    for section in route:
        length_m = int(section["length_m"])
        entry = depart_min + span * done_m / total_m
        done_m += length_m
        windows[int(section["id"])] = (
            entry,
            depart_min + span * done_m / total_m,
        )
    return windows


def _actual(row: dict[str, Any]) -> dict[str, Any] | None:
    if row["actual_outcome"] is None:
        return None
    depart_delay = int(row["actual_depart_min"]) - int(row["depart_min"])
    arrive_delay: int | None = None
    absorbed: int | None = None
    absorption_percent: float | None = None
    actual_minutes: int | None = None
    if row["actual_arrive_min"] is not None:
        arrive_delay = int(row["actual_arrive_min"]) - int(row["arrive_min"])
        absorbed = depart_delay - arrive_delay
        actual_minutes = int(row["actual_arrive_min"]) - int(row["actual_depart_min"])
        if depart_delay > 0:
            absorption_percent = round(100.0 * absorbed / depart_delay, 1)
    return {
        "outcome": row["actual_outcome"],
        "actual_depart": format_time(int(row["actual_depart_min"])),
        "actual_arrive": (
            format_time(int(row["actual_arrive_min"]))
            if row["actual_arrive_min"] is not None
            else None
        ),
        "actual_minutes": actual_minutes,
        "depart_delay_minutes": depart_delay,
        "arrive_delay_minutes": arrive_delay,
        "absorbed_minutes": absorbed,
        "absorption_percent": absorption_percent,
    }


def _service_rows(store: Store, from_date: date, to_date: date) -> list[dict[str, Any]]:
    """One derived row per service in the window, two queries total."""
    services = store.all(
        "SELECT s.id AS id, s.code AS code, s.service_date AS service_date,"
        " s.depart_min AS depart_min, s.arrive_min AS arrive_min,"
        " s.kind AS kind, s.status AS status, s.formation_id AS formation_id,"
        " f.code AS formation, l.number AS locomotive,"
        " l.max_speed_kmh AS loco_max_speed_kmh,"
        " a.code AS from_station, a.milepost_m AS from_milepost_m,"
        " t.code AS to_station, t.milepost_m AS to_milepost_m,"
        " act.outcome AS actual_outcome,"
        " act.actual_depart_min AS actual_depart_min,"
        " act.actual_arrive_min AS actual_arrive_min"
        " FROM services s"
        " JOIN formations f ON f.id = s.formation_id"
        " JOIN locomotives l ON l.id = f.locomotive_id"
        " JOIN stations a ON a.id = s.from_station_id"
        " JOIN stations t ON t.id = s.to_station_id"
        " LEFT JOIN service_actuals act ON act.service_id = s.id"
        " WHERE s.service_date BETWEEN ? AND ?"
        " AND s.status IN ('planned', 'confirmed', 'completed')"
        " ORDER BY s.service_date, s.depart_min, s.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    sections = _sections(store)
    rows = []
    for service in services:
        from_m = int(service["from_milepost_m"])
        to_m = int(service["to_milepost_m"])
        route = _route(sections, from_m, to_m)
        scheduled = int(service["arrive_min"]) - int(service["depart_min"])
        complete = _route_complete(route, from_m, to_m)
        minimum = (
            _minimum_minutes(route, int(service["loco_max_speed_kmh"]))
            if route
            else None
        )
        slack = scheduled - minimum if minimum is not None else None
        rows.append(
            {
                "service": service["code"],
                "service_date": service["service_date"],
                "kind": service["kind"],
                "status": service["status"],
                "formation": service["formation"],
                "locomotive": service["locomotive"],
                "from_station": service["from_station"],
                "to_station": service["to_station"],
                "depart": format_time(int(service["depart_min"])),
                "arrive": format_time(int(service["arrive_min"])),
                "depart_min": int(service["depart_min"]),
                "arrive_min": int(service["arrive_min"]),
                "scheduled_minutes": scheduled,
                "distance_m": abs(to_m - from_m),
                "sections": [str(section["code"]) for section in route],
                "single_line_sections": [
                    str(section["code"])
                    for section in route
                    if section["track"] == "single"
                ],
                "route_complete": complete,
                "minimum_minutes": (round(minimum, 1) if minimum is not None else None),
                "slack_minutes": round(slack, 1) if slack is not None else None,
                "slack_percent": (
                    round(100.0 * slack / scheduled, 1) if slack is not None else None
                ),
                "next_service": None,
                "turnaround_minutes": None,
                "turnaround_same_station": None,
                "crossing_count": 0,
                "min_crossing_separation_minutes": None,
                "actual": _actual(service),
                "flags": [],
                "_id": int(service["id"]),
                "_formation_id": int(service["formation_id"]),
                "_direction": 1 if to_m > from_m else -1,
                "_route": route,
                "_windows": _section_windows(
                    route, int(service["depart_min"]), int(service["arrive_min"])
                ),
                "_loco_max_speed_kmh": int(service["loco_max_speed_kmh"]),
            }
        )
    return rows


def _add_turnarounds(rows: list[dict[str, Any]]) -> None:
    """Each service's margin to its formation's next service that day."""
    by_formation_day: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = (int(row["_formation_id"]), str(row["service_date"]))
        by_formation_day.setdefault(key, []).append(row)
    for group in by_formation_day.values():
        group.sort(key=lambda r: (int(r["depart_min"]), int(r["_id"])))
        for earlier, later in zip(group, group[1:], strict=False):
            earlier["next_service"] = later["service"]
            earlier["turnaround_minutes"] = int(later["depart_min"]) - int(
                earlier["arrive_min"]
            )
            earlier["turnaround_same_station"] = (
                later["from_station"] == earlier["to_station"]
            )


def _separation(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Gap between two occupancies; negative when they overlap."""
    if first[1] <= second[0]:
        return second[0] - first[1]
    if second[1] <= first[0]:
        return first[0] - second[1]
    return -(min(first[1], second[1]) - max(first[0], second[0]))


def _crossings(
    rows: list[dict[str, Any]], min_crossing_minutes: int
) -> list[dict[str, Any]]:
    """Opposing pairs sharing single line, tightest separation first.

    Same-formation pairs are excluded: a set turning round to work
    back is a turnround, not a crossing with itself.
    """
    pairs = []
    by_day: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_day.setdefault(str(row["service_date"]), []).append(row)
    for day, group in by_day.items():
        for index, first in enumerate(group):
            first_single = {
                int(section["id"]): section
                for section in first["_route"]
                if section["track"] == "single"
            }
            if not first_single:
                continue
            for second in group[index + 1 :]:
                if int(second["_direction"]) == int(first["_direction"]):
                    continue
                if int(second["_formation_id"]) == int(first["_formation_id"]):
                    continue
                shared = sorted(
                    (
                        section
                        for section in second["_route"]
                        if int(section["id"]) in first_single
                    ),
                    key=lambda section: int(section["low_m"]),
                )
                if not shared:
                    continue
                separations = [
                    {
                        "section": section["code"],
                        "separation_minutes": round(
                            _separation(
                                first["_windows"][int(section["id"])],
                                second["_windows"][int(section["id"])],
                            ),
                            1,
                        ),
                    }
                    for section in shared
                ]
                separations.sort(
                    key=lambda s: (float(s["separation_minutes"]), str(s["section"]))
                )
                tightest = separations[0]
                separation = float(tightest["separation_minutes"])
                pairs.append(
                    {
                        "service_date": day,
                        "services": [first["service"], second["service"]],
                        "formations": [first["formation"], second["formation"]],
                        "shared_single_line_sections": [
                            str(section["code"]) for section in shared
                        ],
                        "separations": separations,
                        "tightest_section": tightest["section"],
                        "separation_minutes": separation,
                        "tight": separation < min_crossing_minutes,
                        "_ids": (int(first["_id"]), int(second["_id"])),
                    }
                )
                for row in (first, second):
                    row["crossing_count"] += 1
                    current = row["min_crossing_separation_minutes"]
                    if current is None or separation < float(current):
                        row["min_crossing_separation_minutes"] = separation
    pairs.sort(
        key=lambda p: (
            float(p["separation_minutes"]),
            str(p["service_date"]),
            [str(code) for code in p["services"]],
        )
    )
    return pairs


def _add_flags(
    rows: list[dict[str, Any]],
    *,
    min_slack_minutes: int,
    min_turnaround_minutes: int,
    min_crossing_minutes: int,
) -> None:
    for row in rows:
        flags = []
        if not row["route_complete"]:
            flags.append("no_route")
        slack = row["slack_minutes"]
        if slack is not None and float(slack) < 0:
            flags.append("below_minimum")
        if slack is not None and float(slack) < min_slack_minutes:
            flags.append("tight_slack")
        turnaround = row["turnaround_minutes"]
        if turnaround is not None and int(turnaround) < min_turnaround_minutes:
            flags.append("tight_turnaround")
        if row["turnaround_same_station"] is False:
            flags.append("formation_starts_elsewhere")
        separation = row["min_crossing_separation_minutes"]
        if separation is not None and float(separation) < min_crossing_minutes:
            flags.append("tight_crossing")
        row["flags"] = flags


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def _public_crossing(pair: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in pair.items() if not key.startswith("_")}


def _average(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _absorption(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ran = [
        row["actual"]
        for row in rows
        if row["actual"] is not None
        and row["actual"]["arrive_delay_minutes"] is not None
    ]
    return {
        "services_with_actuals": sum(1 for row in rows if row["actual"] is not None),
        "ran_with_actuals": len(ran),
        "late_departures": sum(
            1 for actual in ran if int(actual["depart_delay_minutes"]) > 0
        ),
        "average_depart_delay_minutes": _average(
            [float(actual["depart_delay_minutes"]) for actual in ran]
        ),
        "average_arrive_delay_minutes": _average(
            [float(actual["arrive_delay_minutes"]) for actual in ran]
        ),
        "total_absorbed_minutes": sum(
            int(actual["absorbed_minutes"]) for actual in ran
        ),
        "fully_recovered": sum(
            1
            for actual in ran
            if int(actual["depart_delay_minutes"]) > 0
            and int(actual["arrive_delay_minutes"]) <= 0
        ),
        "lost_more_time": sum(
            1 for actual in ran if int(actual["absorbed_minutes"]) < 0
        ),
    }


def _by_day(
    rows: list[dict[str, Any]], pairs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    days: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        days.setdefault(str(row["service_date"]), []).append(row)
    result = []
    for day in sorted(days):
        group = days[day]
        slacks = [
            float(row["slack_minutes"])
            for row in group
            if row["slack_minutes"] is not None
        ]
        arrive_delays = [
            float(row["actual"]["arrive_delay_minutes"])
            for row in group
            if row["actual"] is not None
            and row["actual"]["arrive_delay_minutes"] is not None
        ]
        result.append(
            {
                "service_date": day,
                "services": len(group),
                "average_slack_minutes": _average(slacks),
                "minimum_slack_minutes": min(slacks) if slacks else None,
                "tight_slack": sum(1 for row in group if "tight_slack" in row["flags"]),
                "tight_turnarounds": sum(
                    1 for row in group if "tight_turnaround" in row["flags"]
                ),
                "tight_crossings": sum(
                    1 for pair in pairs if pair["service_date"] == day and pair["tight"]
                ),
                "services_with_actuals": sum(
                    1 for row in group if row["actual"] is not None
                ),
                "average_arrive_delay_minutes": _average(arrive_delays),
            }
        )
    return result


def _derived(
    store: Store,
    from_date: date,
    to_date: date,
    *,
    min_slack_minutes: int,
    min_turnaround_minutes: int,
    min_crossing_minutes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = _service_rows(store, from_date, to_date)
    _add_turnarounds(rows)
    pairs = _crossings(rows, min_crossing_minutes)
    _add_flags(
        rows,
        min_slack_minutes=min_slack_minutes,
        min_turnaround_minutes=min_turnaround_minutes,
        min_crossing_minutes=min_crossing_minutes,
    )
    return rows, pairs


def robustness_report(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    min_slack_minutes: int = DEFAULT_MIN_SLACK_MINUTES,
    min_turnaround_minutes: int = DEFAULT_MIN_TURNAROUND_MINUTES,
    min_crossing_minutes: int = DEFAULT_MIN_CROSSING_MINUTES,
) -> dict[str, Any]:
    """Slack, turnrounds, crossings and absorption over a window."""
    _check_window(from_date, to_date)
    _check_thresholds(min_slack_minutes, min_turnaround_minutes, min_crossing_minutes)
    rows, pairs = _derived(
        store,
        from_date,
        to_date,
        min_slack_minutes=min_slack_minutes,
        min_turnaround_minutes=min_turnaround_minutes,
        min_crossing_minutes=min_crossing_minutes,
    )
    slacks = [
        float(row["slack_minutes"]) for row in rows if row["slack_minutes"] is not None
    ]
    slack_percents = [
        float(row["slack_percent"]) for row in rows if row["slack_percent"] is not None
    ]
    turnarounds = [
        int(row["turnaround_minutes"])
        for row in rows
        if row["turnaround_minutes"] is not None
    ]
    tight_crossings = [pair for pair in pairs if pair["tight"]]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "thresholds": {
            "min_slack_minutes": min_slack_minutes,
            "min_turnaround_minutes": min_turnaround_minutes,
            "min_crossing_minutes": min_crossing_minutes,
        },
        "services": len(rows),
        "days": len({str(row["service_date"]) for row in rows}),
        "scheduled_minutes": sum(int(row["scheduled_minutes"]) for row in rows),
        "average_slack_minutes": _average(slacks),
        "minimum_slack_minutes": min(slacks) if slacks else None,
        "average_slack_percent": _average(slack_percents),
        "tight_slack": [
            {
                "service": row["service"],
                "service_date": row["service_date"],
                "slack_minutes": row["slack_minutes"],
                "slack_percent": row["slack_percent"],
            }
            for row in rows
            if "tight_slack" in row["flags"]
        ],
        "turnarounds": len(turnarounds),
        "average_turnaround_minutes": _average([float(value) for value in turnarounds]),
        "minimum_turnaround_minutes": min(turnarounds) if turnarounds else None,
        "tight_turnarounds": [
            {
                "service": row["service"],
                "service_date": row["service_date"],
                "next_service": row["next_service"],
                "formation": row["formation"],
                "turnaround_minutes": row["turnaround_minutes"],
                "same_station": row["turnaround_same_station"],
            }
            for row in rows
            if "tight_turnaround" in row["flags"]
        ],
        "crossing_pairs": len(pairs),
        "tight_crossing_count": len(tight_crossings),
        "crossings": [_public_crossing(pair) for pair in pairs],
        "tight_crossings": [_public_crossing(pair) for pair in tight_crossings],
        "absorption": _absorption(rows),
        "by_day": _by_day(rows, pairs),
        "flagged": [
            {
                "service": row["service"],
                "service_date": row["service_date"],
                "flags": row["flags"],
            }
            for row in rows
            if row["flags"]
        ],
        "rows": [_public(row) for row in rows],
    }


def service_robustness(
    store: Store,
    ref: str | int,
    *,
    on: date | None = None,
    min_slack_minutes: int = DEFAULT_MIN_SLACK_MINUTES,
    min_turnaround_minutes: int = DEFAULT_MIN_TURNAROUND_MINUTES,
    min_crossing_minutes: int = DEFAULT_MIN_CROSSING_MINUTES,
) -> dict[str, Any]:
    """One service in detail, judged against its whole day.

    Turnround and crossing figures need the rest of that day's
    timetable, so the derivation runs over the service's date and
    the one row is picked out of it.
    """
    _check_thresholds(min_slack_minutes, min_turnaround_minutes, min_crossing_minutes)
    service = get_service(store, ref, on=on)
    if service["status"] == "cancelled":
        raise ValidationError(
            f"service {service['code']} on {service['service_date']} is"
            " cancelled; robustness covers planned, confirmed and"
            " completed services"
        )
    day = date.fromisoformat(str(service["service_date"]))
    rows, pairs = _derived(
        store,
        day,
        day,
        min_slack_minutes=min_slack_minutes,
        min_turnaround_minutes=min_turnaround_minutes,
        min_crossing_minutes=min_crossing_minutes,
    )
    row = next(r for r in rows if int(r["_id"]) == int(service["id"]))
    loco_max = int(row["_loco_max_speed_kmh"])
    sections = []
    for section in row["_route"]:
        entry, exit_ = row["_windows"][int(section["id"])]
        speed = _effective_speed_kmh(section, loco_max)
        sections.append(
            {
                "section": section["code"],
                "track": section["track"],
                "status": section["status"],
                "length_m": int(section["length_m"]),
                "speed_limit_kmh": int(section["speed_limit_kmh"]),
                "effective_speed_kmh": speed,
                "minimum_minutes": round(
                    int(section["length_m"]) / 1000 / speed * 60, 1
                ),
                "estimated_entry": format_time(round(entry)),
                "estimated_exit": format_time(round(exit_)),
                "estimated_entry_min": round(entry, 1),
                "estimated_exit_min": round(exit_, 1),
            }
        )
    detail = _public(row)
    detail["thresholds"] = {
        "min_slack_minutes": min_slack_minutes,
        "min_turnaround_minutes": min_turnaround_minutes,
        "min_crossing_minutes": min_crossing_minutes,
    }
    detail["section_detail"] = sections
    detail["crossings"] = [
        _public_crossing(pair) for pair in pairs if int(service["id"]) in pair["_ids"]
    ]
    return detail
