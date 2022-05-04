"""Volunteer duty shifts away from the footplate.

Crew rostering covers safety-critical turns on trains; this module
covers everything else that keeps a heritage line open — station
hosts, booking office, cafe, shop, lineside work, museum guides,
cleaners and the car park. A shift states where, what role, when and
how many people it needs; people sign up against it.

Signup is checked against the same person record the roster uses:
the person must be active, not marked unavailable, not already on an
overlapping shift, and not rostered on a train at the same time.
Shift minutes and rostered train minutes share the person's weekly
cap, so a volunteer cannot be worked past it by splitting their week
between the cafe and the footplate.

A full shift waitlists further signups in order; a withdrawal
promotes the longest-waiting person automatically, re-checking that
they are still eligible at promotion time. Completing a shift
credits the hours to everyone who turned up; no-shows are marked
before completion and earn nothing. ``understaffed`` is the
coordinator's chase list, and the hours report totals completed
volunteer time by person, role and station.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .timetable import format_weekdays
from .values import format_time, normalize_code, require_int_range

SHIFT_ROLES = (
    "station_host",
    "booking_office",
    "cafe",
    "shop",
    "lineside",
    "museum_guide",
    "cleaner",
    "car_park",
)
# Roles that happen at a station; lineside work may have none.
STATION_ROLES = tuple(r for r in SHIFT_ROLES if r != "lineside")
SIGNUP_STATUSES = ("signed_up", "waitlisted", "withdrawn", "completed", "no_show")
ACTIVE_SIGNUPS = ("signed_up", "waitlisted")
MAX_SHIFT_MINUTES = 12 * 60
MAX_REPEAT_DAYS = 366


def get_shift(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "duty_shifts",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="shift code"),
    )
    if row is None:
        raise NotFoundError(f"no such duty shift: {ref!r}")
    return row


def _signup_rows(store: Store, shift_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT su.*, p.code AS person_code, p.name AS person_name"
        " FROM shift_signups su JOIN people p ON p.id = su.person_id"
        " WHERE su.shift_id = ? ORDER BY su.id",
        (shift_id,),
    )


def _shift_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    signups = _signup_rows(store, int(row["id"]))
    signed = [s for s in signups if s["status"] == "signed_up"]
    waitlisted = [s for s in signups if s["status"] == "waitlisted"]
    station = None
    if row["station_id"] is not None:
        station = get_station(store, row["station_id"])["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "station": station,
        "role": row["role"],
        "shift_date": row["shift_date"],
        "weekday": format_weekdays(
            1 << date.fromisoformat(row["shift_date"]).weekday()
        )[0],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "duration_min": int(row["end_min"]) - int(row["start_min"]),
        "needed_count": row["needed_count"],
        "signed_up_count": len(signed),
        "waitlisted_count": len(waitlisted),
        "places_free": max(0, int(row["needed_count"]) - len(signed)),
        "status": row["status"],
        "people": [s["person_code"] for s in signed],
        "waitlist": [s["person_code"] for s in waitlisted],
        "notes": row["notes"],
    }


def _create_one(
    store: Store,
    actor: str,
    *,
    station_id: int | None,
    role: str,
    shift_date: date,
    start_min: int,
    end_min: int,
    needed_count: int,
    notes: str,
) -> dict[str, Any]:
    code = next_code(store, "duty_shifts", "SHF")
    try:
        shift_id = store.execute(
            "INSERT INTO duty_shifts (code, station_id, role, shift_date,"
            " start_min, end_min, needed_count, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station_id,
                role,
                shift_date.isoformat(),
                start_min,
                end_min,
                needed_count,
                notes,
                now_iso(),
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise conflict_or_validation(exc, f"shift {code} already exists") from exc
    store.audit(
        actor,
        "shift.create",
        "duty_shift",
        shift_id,
        {"code": code, "role": role, "date": shift_date.isoformat()},
    )
    return _shift_view(store, get_shift(store, shift_id))


def create_shift(
    store: Store,
    actor: str | None,
    *,
    role: str,
    shift_date: date,
    start_min: int,
    end_min: int,
    station_ref: str | int | None = None,
    needed_count: int = 1,
    notes: str = "",
    repeat_weekdays_mask: int | None = None,
    repeat_until: date | None = None,
) -> dict[str, Any]:
    """Create one shift, or a weekday series of them through repeat_until."""
    actor = require_actor(actor)
    if role not in SHIFT_ROLES:
        raise ValidationError(f"role must be one of {SHIFT_ROLES}: {role!r}")
    require_int_range(start_min, what="shift start", low=0, high=1439)
    require_int_range(end_min, what="shift end", low=0, high=1439)
    if end_min <= start_min:
        raise ValidationError("shift end must be after its start")
    if end_min - start_min > MAX_SHIFT_MINUTES:
        raise ValidationError("a shift is at most 12 hours")
    require_int_range(needed_count, what="needed count", low=1, high=50)
    if (repeat_weekdays_mask is None) != (repeat_until is None):
        raise ValidationError("repeating needs both weekdays and an until date")
    dates = [shift_date]
    if repeat_weekdays_mask is not None and repeat_until is not None:
        require_int_range(repeat_weekdays_mask, what="weekdays mask", low=1, high=127)
        if repeat_until < shift_date:
            raise ValidationError("repeat-until is before the first shift")
        if (repeat_until - shift_date).days > MAX_REPEAT_DAYS:
            raise ValidationError("a shift series spans at most a year")
        dates = []
        day = shift_date
        while day <= repeat_until:
            if repeat_weekdays_mask & (1 << day.weekday()):
                dates.append(day)
            day += timedelta(days=1)
        if not dates:
            raise ValidationError("no matching weekdays in the repeat window")
    with store.write():
        station_id = None
        if station_ref is not None:
            station = get_station(store, station_ref)
            if station["status"] == "closed":
                raise FitnessError(f"station {station['code']} is closed")
            station_id = int(station["id"])
        elif role in STATION_ROLES:
            raise ValidationError(f"a {role} shift needs a station")
        created = [
            _create_one(
                store,
                actor,
                station_id=station_id,
                role=role,
                shift_date=day,
                start_min=start_min,
                end_min=end_min,
                needed_count=needed_count,
                notes=notes.strip(),
            )
            for day in dates
        ]
    if len(created) == 1:
        return {"shift": created[0]}
    return {"shifts": created, "created_count": len(created)}


def list_shifts(
    store: Store,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    role: str | None = None,
    station_ref: str | int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if role is not None and role not in SHIFT_ROLES:
        raise ValidationError(f"unknown shift role: {role!r}")
    if status is not None and status not in ("open", "completed", "cancelled"):
        raise ValidationError(f"unknown shift status: {status!r}")
    sql = "SELECT * FROM duty_shifts WHERE 1 = 1"
    params: list[Any] = []
    if from_date is not None:
        sql += " AND shift_date >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND shift_date <= ?"
        params.append(to_date.isoformat())
    if role is not None:
        sql += " AND role = ?"
        params.append(role)
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(int(get_station(store, station_ref)["id"]))
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY shift_date, start_min, code"
    return [_shift_view(store, r) for r in store.all(sql, tuple(params))]


def show_shift(store: Store, ref: str | int) -> dict[str, Any]:
    return _shift_view(store, get_shift(store, ref))


def _week_bounds(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def _committed_week_minutes(
    store: Store, person_id: int, day: date, *, exclude_shift_id: int
) -> int:
    """Shift + rostered-train minutes already committed that week."""
    week_start, week_end = _week_bounds(day)
    shift_row = store.one(
        "SELECT COALESCE(SUM(ds.end_min - ds.start_min), 0) AS total"
        " FROM shift_signups su JOIN duty_shifts ds ON ds.id = su.shift_id"
        " WHERE su.person_id = ? AND su.status = 'signed_up'"
        " AND ds.status = 'open' AND ds.id <> ?"
        " AND ds.shift_date BETWEEN ? AND ?",
        (person_id, exclude_shift_id, week_start.isoformat(), week_end.isoformat()),
    )
    roster_row = store.one(
        "SELECT COALESCE(SUM(s.arrive_min - s.depart_min), 0) AS total"
        " FROM roster_assignments ra JOIN services s ON s.id = ra.service_id"
        " WHERE ra.person_id = ?"
        " AND ra.status IN ('assigned', 'confirmed')"
        " AND s.status IN ('planned', 'confirmed')"
        " AND s.service_date BETWEEN ? AND ?",
        (person_id, week_start.isoformat(), week_end.isoformat()),
    )
    return int(shift_row["total"] if shift_row else 0) + int(
        roster_row["total"] if roster_row else 0
    )


def signup_problems(
    store: Store, person: dict[str, Any], shift: dict[str, Any]
) -> list[str]:
    """Every reason this person may not take this shift."""
    problems: list[str] = []
    shift_day = date.fromisoformat(shift["shift_date"])
    if person["status"] != "active":
        problems.append(f"{person['code']} is {person['status']}, not active")
    unavailable = store.one(
        "SELECT * FROM unavailability WHERE person_id = ?"
        " AND ? BETWEEN from_date AND to_date",
        (person["id"], shift["shift_date"]),
    )
    if unavailable is not None:
        problems.append(
            f"{person['code']} is unavailable {unavailable['from_date']}"
            f" to {unavailable['to_date']}"
        )
    overlapping = store.all(
        "SELECT ds.* FROM shift_signups su"
        " JOIN duty_shifts ds ON ds.id = su.shift_id"
        " WHERE su.person_id = ? AND su.status = 'signed_up'"
        " AND ds.status = 'open' AND ds.id <> ? AND ds.shift_date = ?"
        " AND ds.start_min < ? AND ? < ds.end_min",
        (
            person["id"],
            shift["id"],
            shift["shift_date"],
            shift["end_min"],
            shift["start_min"],
        ),
    )
    for other in overlapping:
        problems.append(
            f"{person['code']} is already on shift {other['code']}"
            f" {format_time(int(other['start_min']))}-"
            f"{format_time(int(other['end_min']))} that day"
        )
    trains = store.all(
        "SELECT s.* FROM roster_assignments ra"
        " JOIN services s ON s.id = ra.service_id"
        " WHERE ra.person_id = ?"
        " AND ra.status IN ('assigned', 'confirmed')"
        " AND s.status IN ('planned', 'confirmed')"
        " AND s.service_date = ?"
        " AND s.depart_min < ? AND ? < s.arrive_min",
        (person["id"], shift["shift_date"], shift["end_min"], shift["start_min"]),
    )
    for train in trains:
        problems.append(
            f"{person['code']} is rostered on train {train['code']}"
            f" {format_time(int(train['depart_min']))}-"
            f"{format_time(int(train['arrive_min']))} that day"
        )
    duration = int(shift["end_min"]) - int(shift["start_min"])
    committed = _committed_week_minutes(
        store, int(person["id"]), shift_day, exclude_shift_id=int(shift["id"])
    )
    if committed + duration > int(person["max_weekly_minutes"]):
        problems.append(
            f"shift would take {person['code']} to"
            f" {(committed + duration) // 60}h that week, over their"
            f" {int(person['max_weekly_minutes']) // 60}h cap"
            " (shifts and rostered trains combined)"
        )
    return problems


def sign_up(
    store: Store, actor: str | None, shift_ref: str | int, person_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        shift = get_shift(store, shift_ref)
        if shift["status"] != "open":
            raise ConflictError(
                f"shift {shift['code']} is {shift['status']};" " signups are closed"
            )
        person = get_person(store, person_ref)
        existing = store.one(
            "SELECT * FROM shift_signups WHERE shift_id = ? AND person_id = ?",
            (shift["id"], person["id"]),
        )
        if existing is not None and existing["status"] in ACTIVE_SIGNUPS:
            raise ConflictError(
                f"{person['code']} is already {existing['status']}"
                f" for shift {shift['code']}"
            )
        problems = signup_problems(store, person, shift)
        if problems:
            raise FitnessError(
                f"cannot sign {person['code']} up for {shift['code']}: "
                + "; ".join(problems)
            )
        signed = store.one(
            "SELECT COUNT(*) AS n FROM shift_signups"
            " WHERE shift_id = ? AND status = 'signed_up'",
            (shift["id"],),
        )
        status = (
            "signed_up"
            if int(signed["n"] if signed else 0) < int(shift["needed_count"])
            else "waitlisted"
        )
        if existing is not None:
            # Rejoining after a withdrawal goes to the back of the queue.
            store.execute("DELETE FROM shift_signups WHERE id = ?", (existing["id"],))
        store.execute(
            "INSERT INTO shift_signups (shift_id, person_id, status, created_at)"
            " VALUES (?, ?, ?, ?)",
            (shift["id"], person["id"], status, now_iso()),
        )
        store.audit(
            actor,
            "shift.signup",
            "duty_shift",
            int(shift["id"]),
            {"person": person["code"], "status": status},
        )
        view = _shift_view(store, get_shift(store, int(shift["id"])))
        view["signup_status"] = status
        return view


def _promote_waitlist(store: Store, actor: str, shift: dict[str, Any]) -> str | None:
    """Fill a freed place from the waitlist, re-checking eligibility."""
    signed = store.one(
        "SELECT COUNT(*) AS n FROM shift_signups"
        " WHERE shift_id = ? AND status = 'signed_up'",
        (shift["id"],),
    )
    if int(signed["n"] if signed else 0) >= int(shift["needed_count"]):
        return None
    for candidate in _signup_rows(store, int(shift["id"])):
        if candidate["status"] != "waitlisted":
            continue
        person = get_person(store, int(candidate["person_id"]))
        if signup_problems(store, person, shift):
            continue  # no longer eligible; stays waitlisted, next in line
        store.execute(
            "UPDATE shift_signups SET status = 'signed_up' WHERE id = ?",
            (candidate["id"],),
        )
        store.audit(
            actor,
            "shift.promote",
            "duty_shift",
            int(shift["id"]),
            {"person": person["code"]},
        )
        return str(person["code"])
    return None


def withdraw(
    store: Store, actor: str | None, shift_ref: str | int, person_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        shift = get_shift(store, shift_ref)
        if shift["status"] != "open":
            raise ConflictError(f"shift {shift['code']} is {shift['status']}")
        person = get_person(store, person_ref)
        signup = store.one(
            "SELECT * FROM shift_signups WHERE shift_id = ? AND person_id = ?",
            (shift["id"], person["id"]),
        )
        if signup is None or signup["status"] not in ACTIVE_SIGNUPS:
            raise ConflictError(
                f"{person['code']} is not signed up for shift {shift['code']}"
            )
        was_signed = signup["status"] == "signed_up"
        store.execute(
            "UPDATE shift_signups SET status = 'withdrawn' WHERE id = ?",
            (signup["id"],),
        )
        store.audit(
            actor,
            "shift.withdraw",
            "duty_shift",
            int(shift["id"]),
            {"person": person["code"]},
        )
        promoted = _promote_waitlist(store, actor, shift) if was_signed else None
        view = _shift_view(store, get_shift(store, int(shift["id"])))
        view["promoted"] = promoted
        return view


def mark_no_show(
    store: Store, actor: str | None, shift_ref: str | int, person_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        shift = get_shift(store, shift_ref)
        if shift["status"] != "open":
            raise ConflictError(f"shift {shift['code']} is {shift['status']}")
        person = get_person(store, person_ref)
        signup = store.one(
            "SELECT * FROM shift_signups WHERE shift_id = ? AND person_id = ?",
            (shift["id"], person["id"]),
        )
        if signup is None or signup["status"] != "signed_up":
            raise ConflictError(
                f"{person['code']} is not signed up for shift {shift['code']}"
            )
        store.execute(
            "UPDATE shift_signups SET status = 'no_show' WHERE id = ?",
            (signup["id"],),
        )
        store.audit(
            actor,
            "shift.no_show",
            "duty_shift",
            int(shift["id"]),
            {"person": person["code"]},
        )
        return _shift_view(store, get_shift(store, int(shift["id"])))


def complete_shift(
    store: Store,
    actor: str | None,
    shift_ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        shift = get_shift(store, shift_ref)
        if shift["status"] != "open":
            raise ConflictError(f"shift {shift['code']} is {shift['status']}")
        if (on or date.today()).isoformat() < shift["shift_date"]:
            raise ConflictError(
                f"shift {shift['code']} is on {shift['shift_date']};"
                " it cannot be completed before the day"
            )
        credited = []
        for signup in _signup_rows(store, int(shift["id"])):
            if signup["status"] == "signed_up":
                store.execute(
                    "UPDATE shift_signups SET status = 'completed' WHERE id = ?",
                    (signup["id"],),
                )
                credited.append(signup["person_code"])
            elif signup["status"] == "waitlisted":
                store.execute(
                    "UPDATE shift_signups SET status = 'withdrawn' WHERE id = ?",
                    (signup["id"],),
                )
        store.execute(
            "UPDATE duty_shifts SET status = 'completed' WHERE id = ?",
            (shift["id"],),
        )
        store.audit(
            actor,
            "shift.complete",
            "duty_shift",
            int(shift["id"]),
            {"credited": credited},
        )
        view = _shift_view(store, get_shift(store, int(shift["id"])))
        view["credited"] = credited
        view["credited_minutes_each"] = int(shift["end_min"]) - int(shift["start_min"])
        return view


def cancel_shift(
    store: Store, actor: str | None, shift_ref: str | int, *, reason: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        shift = get_shift(store, shift_ref)
        if shift["status"] != "open":
            raise ConflictError(f"shift {shift['code']} is {shift['status']}")
        released = [
            s["person_code"]
            for s in _signup_rows(store, int(shift["id"]))
            if s["status"] in ACTIVE_SIGNUPS
        ]
        store.execute(
            "UPDATE shift_signups SET status = 'withdrawn'"
            " WHERE shift_id = ? AND status IN ('signed_up', 'waitlisted')",
            (shift["id"],),
        )
        store.execute(
            "UPDATE duty_shifts SET status = 'cancelled' WHERE id = ?",
            (shift["id"],),
        )
        store.audit(
            actor,
            "shift.cancel",
            "duty_shift",
            int(shift["id"]),
            {"reason": reason.strip(), "released": released},
        )
        view = _shift_view(store, get_shift(store, int(shift["id"])))
        view["released"] = released
        return view


def understaffed(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("window end is before its start")
    rows = [
        _shift_view(store, r)
        for r in store.all(
            "SELECT * FROM duty_shifts WHERE status = 'open'"
            " AND shift_date BETWEEN ? AND ?"
            " ORDER BY shift_date, start_min, code",
            (from_date.isoformat(), to_date.isoformat()),
        )
    ]
    short = [r for r in rows if r["places_free"] > 0]
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "understaffed": short,
        "understaffed_count": len(short),
        "places_to_fill": sum(int(r["places_free"]) for r in short),
    }


def hours_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    window = (from_date.isoformat(), to_date.isoformat())
    by_person = store.all(
        "SELECT p.code AS person, p.name AS name, COUNT(*) AS shifts,"
        " SUM(ds.end_min - ds.start_min) AS minutes"
        " FROM shift_signups su"
        " JOIN duty_shifts ds ON ds.id = su.shift_id"
        " JOIN people p ON p.id = su.person_id"
        " WHERE su.status = 'completed' AND ds.shift_date BETWEEN ? AND ?"
        " GROUP BY p.id ORDER BY minutes DESC, p.code",
        window,
    )
    by_role = store.all(
        "SELECT ds.role AS role, COUNT(*) AS signups,"
        " SUM(ds.end_min - ds.start_min) AS minutes"
        " FROM shift_signups su JOIN duty_shifts ds ON ds.id = su.shift_id"
        " WHERE su.status = 'completed' AND ds.shift_date BETWEEN ? AND ?"
        " GROUP BY ds.role ORDER BY minutes DESC",
        window,
    )
    by_station = store.all(
        "SELECT COALESCE(st.code, 'lineside') AS station, COUNT(*) AS signups,"
        " SUM(ds.end_min - ds.start_min) AS minutes"
        " FROM shift_signups su JOIN duty_shifts ds ON ds.id = su.shift_id"
        " LEFT JOIN stations st ON st.id = ds.station_id"
        " WHERE su.status = 'completed' AND ds.shift_date BETWEEN ? AND ?"
        " GROUP BY station ORDER BY minutes DESC",
        window,
    )
    no_shows = store.one(
        "SELECT COUNT(*) AS n FROM shift_signups su"
        " JOIN duty_shifts ds ON ds.id = su.shift_id"
        " WHERE su.status = 'no_show' AND ds.shift_date BETWEEN ? AND ?",
        window,
    )
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "total_minutes": sum(int(r["minutes"]) for r in by_person),
        "total_hours": round(sum(int(r["minutes"]) for r in by_person) / 60, 1),
        "no_shows": int(no_shows["n"]) if no_shows else 0,
        "by_person": [
            {
                "person": r["person"],
                "name": r["name"],
                "shifts": int(r["shifts"]),
                "minutes": int(r["minutes"]),
            }
            for r in by_person
        ],
        "by_role": [
            {
                "role": r["role"],
                "signups": int(r["signups"]),
                "minutes": int(r["minutes"]),
            }
            for r in by_role
        ],
        "by_station": [
            {
                "station": r["station"],
                "signups": int(r["signups"]),
                "minutes": int(r["minutes"]),
            }
            for r in by_station
        ],
    }
