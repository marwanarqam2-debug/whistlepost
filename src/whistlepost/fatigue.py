"""Crew fatigue: the hours nobody adds up until someone is tired.

The roster book refuses a train turn that breaks twelve hours'
rest against another train turn, but a volunteer's week is not
made of train turns alone: duty shifts in the booking office, a
late gala finish, an early footplate start and six days in a row
all land on the same person, and no single book sees the whole
of it.  This module folds roster assignments (at actual times
where the actuals book recorded them, planned times otherwise)
and duty-shift signups into one turn list per person, then
derives the figures a roster clerk actually worries about:
minutes worked, days worked, the longest run of consecutive
days, the heaviest rolling seven days, night turns, and rest
breaches between consecutive turns however they were booked.

Thresholds are parameters with stated defaults, not hidden
constants: a turn list is flagged, never silently judged.
Everything is derived at read time in two queries.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ValidationError
from .lookups import CodeBook
from .store import Store
from .values import format_time, require_int_range

DEFAULT_MIN_REST_MINUTES = 12 * 60
DEFAULT_MAX_WEEK_MINUTES = 60 * 60
DEFAULT_MAX_CONSECUTIVE_DAYS = 6
NIGHT_START_MIN = 22 * 60
NIGHT_END_MIN = 6 * 60


def _check_window(from_date: date, to_date: date) -> None:
    if to_date < from_date:
        raise ValidationError(
            f"window ends {to_date.isoformat()} before it starts"
            f" {from_date.isoformat()}"
        )


def _turns(
    store: Store, from_date: date, to_date: date
) -> dict[int, list[dict[str, Any]]]:
    """Every turn per person in the window, train and duty alike."""
    turns: dict[int, list[dict[str, Any]]] = {}
    trains = store.all(
        "SELECT ra.person_id AS person_id, ra.role AS role,"
        " s.code AS service, s.service_date AS day,"
        " COALESCE(a.actual_depart_min, s.depart_min) AS start_min,"
        " COALESCE(a.actual_arrive_min, s.arrive_min) AS end_min,"
        " (a.id IS NOT NULL) AS actual"
        " FROM roster_assignments ra"
        " JOIN services s ON s.id = ra.service_id"
        " LEFT JOIN service_actuals a ON a.service_id = s.id"
        "   AND a.outcome IN ('ran', 'part_cancelled')"
        " WHERE ra.status IN ('assigned', 'confirmed')"
        " AND s.status IN ('planned', 'confirmed', 'completed')"
        " AND s.service_date BETWEEN ? AND ?"
        " ORDER BY s.service_date, start_min, ra.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    for row in trains:
        turns.setdefault(int(row["person_id"]), []).append(
            {
                "kind": "train",
                "ref": row["service"],
                "role": row["role"],
                "day": row["day"],
                "start_min": int(row["start_min"]),
                "end_min": int(row["end_min"]),
                "actual": bool(row["actual"]),
            }
        )
    duties = store.all(
        "SELECT ss.person_id AS person_id, ds.role AS role,"
        " ds.code AS shift, ds.shift_date AS day,"
        " ds.start_min AS start_min, ds.end_min AS end_min"
        " FROM shift_signups ss"
        " JOIN duty_shifts ds ON ds.id = ss.shift_id"
        " WHERE ss.status IN ('signed_up', 'completed')"
        " AND ds.status IN ('open', 'completed')"
        " AND ds.shift_date BETWEEN ? AND ?"
        " ORDER BY ds.shift_date, ds.start_min, ss.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    for row in duties:
        turns.setdefault(int(row["person_id"]), []).append(
            {
                "kind": "duty",
                "ref": row["shift"],
                "role": row["role"],
                "day": row["day"],
                "start_min": int(row["start_min"]),
                "end_min": int(row["end_min"]),
                "actual": False,
            }
        )
    for person_turns in turns.values():
        person_turns.sort(key=lambda t: (t["day"], t["start_min"], t["ref"]))
    return turns


def _absolute(day: str, minute: int) -> int:
    """Minutes since a fixed epoch, for rest arithmetic across days."""
    return date.fromisoformat(day).toordinal() * 1440 + minute


def _person_summary(
    turns: list[dict[str, Any]],
    *,
    min_rest_minutes: int,
    max_week_minutes: int,
    max_consecutive_days: int,
) -> dict[str, Any]:
    minutes = sum(t["end_min"] - t["start_min"] for t in turns)
    days = sorted({str(t["day"]) for t in turns})
    longest_run = 0
    run = 0
    previous: date | None = None
    for day in days:
        current = date.fromisoformat(day)
        run = run + 1 if previous and (current - previous).days == 1 else 1
        longest_run = max(longest_run, run)
        previous = current
    # Heaviest rolling seven days, by turn start day.
    by_day: dict[str, int] = {}
    for turn in turns:
        by_day[str(turn["day"])] = by_day.get(str(turn["day"]), 0) + (
            turn["end_min"] - turn["start_min"]
        )
    heaviest_week = 0
    for day in days:
        start = date.fromisoformat(day)
        window = sum(
            by_day.get((start + timedelta(days=offset)).isoformat(), 0)
            for offset in range(7)
        )
        heaviest_week = max(heaviest_week, window)
    breaches = []
    for earlier, later in zip(turns, turns[1:], strict=False):
        rest = _absolute(str(later["day"]), int(later["start_min"])) - _absolute(
            str(earlier["day"]), int(earlier["end_min"])
        )
        if rest < min_rest_minutes:
            breaches.append(
                {
                    "after": earlier["ref"],
                    "before": later["ref"],
                    "rest_minutes": rest,
                    "rest": f"{rest // 60}h{rest % 60:02d}m",
                }
            )
    night_turns = sum(
        1
        for t in turns
        if int(t["start_min"]) < NIGHT_END_MIN or int(t["end_min"]) > NIGHT_START_MIN
    )
    flags = []
    if breaches:
        flags.append("rest_breach")
    if heaviest_week > max_week_minutes:
        flags.append("heavy_week")
    if longest_run > max_consecutive_days:
        flags.append("long_run")
    return {
        "turns": len(turns),
        "train_turns": sum(1 for t in turns if t["kind"] == "train"),
        "duty_turns": sum(1 for t in turns if t["kind"] == "duty"),
        "minutes": minutes,
        "hours": round(minutes / 60, 1),
        "days_worked": len(days),
        "longest_consecutive_days": longest_run,
        "heaviest_seven_days_minutes": heaviest_week,
        "heaviest_seven_days_hours": round(heaviest_week / 60, 1),
        "night_turns": night_turns,
        "earliest_start": format_time(min(int(t["start_min"]) for t in turns)),
        "latest_finish": format_time(max(int(t["end_min"]) for t in turns)),
        "longest_turn_minutes": max(
            int(t["end_min"]) - int(t["start_min"]) for t in turns
        ),
        "rest_breaches": breaches,
        "flags": flags,
    }


def fatigue_report(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    min_rest_minutes: int = DEFAULT_MIN_REST_MINUTES,
    max_week_minutes: int = DEFAULT_MAX_WEEK_MINUTES,
    max_consecutive_days: int = DEFAULT_MAX_CONSECUTIVE_DAYS,
) -> dict[str, Any]:
    """Per-person fatigue figures over a window, heaviest first."""
    _check_window(from_date, to_date)
    min_rest_minutes = require_int_range(
        min_rest_minutes, what="minimum rest minutes", low=0, high=2880
    )
    max_week_minutes = require_int_range(
        max_week_minutes, what="maximum week minutes", low=60, high=10080
    )
    max_consecutive_days = require_int_range(
        max_consecutive_days, what="maximum consecutive days", low=1, high=31
    )
    turns = _turns(store, from_date, to_date)
    codes = CodeBook(store, {"people": list(turns)})
    people = []
    for person_id, person_turns in turns.items():
        summary = _person_summary(
            person_turns,
            min_rest_minutes=min_rest_minutes,
            max_week_minutes=max_week_minutes,
            max_consecutive_days=max_consecutive_days,
        )
        summary["person"] = codes.code("people", person_id)
        people.append(summary)
    people.sort(key=lambda p: (-int(p["minutes"]), str(p["person"])))
    flagged = [p for p in people if p["flags"]]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "thresholds": {
            "min_rest_minutes": min_rest_minutes,
            "max_week_minutes": max_week_minutes,
            "max_consecutive_days": max_consecutive_days,
        },
        "people": people,
        "people_count": len(people),
        "flagged": [p["person"] for p in flagged],
        "rest_breach_count": sum(len(p["rest_breaches"]) for p in people),
    }


def person_fatigue(
    store: Store,
    ref: str | int,
    *,
    from_date: date,
    to_date: date,
    min_rest_minutes: int = DEFAULT_MIN_REST_MINUTES,
) -> dict[str, Any]:
    """One person's turn list with the rest before each turn."""
    _check_window(from_date, to_date)
    person = get_person(store, ref)
    turns = _turns(store, from_date, to_date).get(int(person["id"]), [])
    rows = []
    previous_end: int | None = None
    for turn in turns:
        start = _absolute(str(turn["day"]), int(turn["start_min"]))
        rest_before = None if previous_end is None else start - previous_end
        rows.append(
            {
                "day": turn["day"],
                "kind": turn["kind"],
                "ref": turn["ref"],
                "role": turn["role"],
                "start": format_time(int(turn["start_min"])),
                "end": format_time(int(turn["end_min"])),
                "minutes": int(turn["end_min"]) - int(turn["start_min"]),
                "actual_times": turn["actual"],
                "rest_before_minutes": rest_before,
                "rest_breach": (
                    rest_before is not None and rest_before < min_rest_minutes
                ),
            }
        )
        previous_end = _absolute(str(turn["day"]), int(turn["end_min"]))
    summary = (
        _person_summary(
            turns,
            min_rest_minutes=min_rest_minutes,
            max_week_minutes=DEFAULT_MAX_WEEK_MINUTES,
            max_consecutive_days=DEFAULT_MAX_CONSECUTIVE_DAYS,
        )
        if turns
        else None
    )
    return {
        "person": person["code"],
        "name": person["name"],
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "turns": rows,
        "summary": summary,
    }
