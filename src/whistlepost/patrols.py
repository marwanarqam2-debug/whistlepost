"""Lineside patrols: walking the boundary before trouble walks in.

A patrol route is a stretch of one line section, between two
chainages on a stated side, walked at a stated frequency from an
anchor date: daily where trespass is rife, weekly on an ordinary
boundary, fortnightly or monthly where the fields are quiet.  The
anchor and the frequency generate the due dates; a route is due
when its next unmet due date arrives and overdue once the grace
for its frequency runs out.  Two live routes may not claim the same
ground on the same side of a section, because a metre of boundary
with two books is a metre nobody owns.

A scheduled patrol names the person who walks it.  They must hold
a lineside competency -- structures examiner, shunter or station
master -- in date on the patrol date, checked when the patrol is
scheduled, when it is moved or reassigned and again when it is
completed, because a ticket can expire in between.  One person
walks one patrol at a time, one route is walked once a day, nobody
patrols a section under an engineering possession, and nobody is
rostered on a day they have marked unavailable.  The planned
window must be walkable: at an inspecting pace of fifty metres a
minute a route has an expected duration, and a window under half
of it is a fantasy, not a patrol.

Completion records what was actually walked.  Covering at least
ninety-five per cent of the route is a completed patrol and meets
the due date; covering half or more is a partial patrol, honestly
recorded with the reason it fell short, and the route stays due;
covering less than half is not a patrol at all and is refused --
mark it missed instead.  Nobody completes a patrol in a storm:
that patrol is cancelled for weather, with the severe weather
named, and the due date stands.  A patrol whose day passes
unwalked is missed, and a missed patrol may be rescheduled inside
a week; beyond that the book keeps the miss and a fresh patrol is
scheduled, so compliance figures cannot be tidied away.

Findings are what the walk turned up: a fence breach, trespass,
vegetation, litter, structure damage, a blocked ditch, a damaged
sign -- or an explicit ``none``, the nil return that proves the
walk happened.  A finding sits at a chainage the patrol actually
covered, carries a severity (a fence breach or structure damage
is never merely minor), and raises a follow-up action at once
with a due date the severity sets.  The action may be owned by a
named person and is closed only with an evidence note saying what
was done; overdue actions escalate by severity in the due list
and the report.  The fencing, vegetation and track books keep
their own defect registers -- a patrol finding is the walker's
report and its follow-up, not a second copy of those books.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .values import (
    format_time,
    require_choice,
    require_int_range,
    require_text,
)

SIDES = ("up", "down", "both")
FREQUENCIES = ("daily", "weekly", "fortnightly", "monthly")
INTERVAL_DAYS = {"daily": 1, "weekly": 7, "fortnightly": 14}
GRACE_DAYS = {"daily": 0, "weekly": 2, "fortnightly": 3, "monthly": 7}
ROUTE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
PATROL_ROLES = ("structures_examiner", "shunter", "station_master")
PATROL_STATUSES = ("scheduled", "completed", "partial", "missed", "cancelled")
WEATHERS = ("clear", "rain", "fog", "wind", "snow", "storm")
SEVERE_WEATHERS = ("fog", "snow", "storm")
FINDING_KINDS = (
    "fence_breach",
    "trespass",
    "vegetation",
    "litter",
    "structure_damage",
    "drainage_blocked",
    "sign_damage",
    "none",
)
SEVERITIES = ("minor", "major", "critical")
SEVERITY_FLOOR = {"fence_breach": "major", "structure_damage": "major"}
ACTION_DUE_DAYS = {"critical": 2, "major": 14, "minor": 45}
ESCALATE_AFTER_DAYS = {"critical": 0, "major": 7, "minor": 30}
PACE_M_PER_MIN = 50
MAX_PACE_M_PER_MIN = 80
MIN_ROUTE_M = 100
MAX_RESCHEDULES = 3
MISSED_RESCHEDULE_DAYS = 7
FINDING_WINDOW_DAYS = 14
COMPLETE_RECORD_DAYS = 2
MAX_PLAN_DAYS = 92
MAX_PLAN_PATROLS = 31


def get_route(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "patrol_routes", ref, "patrol route")


def get_patrol(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "patrols", ref, "patrol")


def get_finding(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "patrol_findings", ref, "patrol finding")


def get_action(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "patrol_actions", ref, "patrol action")


def _route_length(row: dict[str, Any]) -> int:
    return int(row["to_chainage_m"]) - int(row["from_chainage_m"])


def _expected_minutes(row: dict[str, Any]) -> int:
    return max(15, -(-_route_length(row) // PACE_M_PER_MIN))


def _add_months(day: date, months: int) -> date:
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last_day = (next_month - timedelta(days=1)).day
    return date(year, month, min(day.day, last_day))


def _series_date(anchor: date, frequency: str, index: int) -> date:
    if frequency == "monthly":
        return _add_months(anchor, index)
    return anchor + timedelta(days=INTERVAL_DAYS[frequency] * index)


def _due_series(row: dict[str, Any], from_on: date, to_on: date) -> list[date]:
    """Due dates the route's anchor and frequency generate in a range."""
    anchor = parse_stored_date(row["anchor_on"])
    frequency = str(row["frequency"])
    dates: list[date] = []
    index = 0
    while True:
        due = _series_date(anchor, frequency, index)
        if due > to_on:
            break
        if due >= from_on:
            dates.append(due)
        index += 1
    return dates


def _patrols_of_route(store: Store, route_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM patrols WHERE route_id = ? ORDER BY patrol_on, id",
        (route_id,),
    )


def _next_due(store: Store, row: dict[str, Any]) -> date:
    """First generated due date no completed patrol has met.

    A completed patrol meets every due date up to its own day; a
    partial, missed or cancelled patrol meets none of them.
    """
    anchor = parse_stored_date(row["anchor_on"])
    last_done: date | None = None
    for patrol in _patrols_of_route(store, int(row["id"])):
        if patrol["status"] == "completed":
            walked = parse_stored_date(patrol["patrol_on"])
            if last_done is None or walked > last_done:
                last_done = walked
    if last_done is None or last_done < anchor:
        return anchor
    index = 0
    while _series_date(anchor, str(row["frequency"]), index) <= last_done:
        index += 1
    return _series_date(anchor, str(row["frequency"]), index)


def _require_patroller(store: Store, person: dict[str, Any], on: date) -> None:
    """Active, and holding a lineside competency in date on ``on``."""
    if person["status"] != "active":
        raise ConflictError(f"{person['code']} is {person['status']}, not active")
    rows = store.all(
        "SELECT role, expires_on FROM competencies WHERE person_id = ?"
        " AND role IN (?, ?, ?)",
        (person["id"], *PATROL_ROLES),
    )
    if not rows:
        raise ConflictError(
            f"{person['code']} holds no patrol competency"
            f" ({', '.join(PATROL_ROLES)})"
        )
    if all(str(r["expires_on"]) < on.isoformat() for r in rows):
        latest = max(str(r["expires_on"]) for r in rows)
        raise ConflictError(f"{person['code']}'s patrol competency expired {latest}")


def _check_possession(
    store: Store,
    section: dict[str, Any],
    on: date,
    start_min: int,
    end_min: int,
) -> None:
    for possession in store.all(
        "SELECT * FROM possessions WHERE section_id = ?"
        " AND possession_date = ? AND status IN ('planned', 'active')"
        " AND starts_min < ? AND ? < ends_min",
        (section["id"], on.isoformat(), end_min, start_min),
    ):
        raise ConflictError(
            f"section {section['code']} is under possession"
            f" {format_time(int(possession['starts_min']))}"
            f"-{format_time(int(possession['ends_min']))}"
            f" ({possession['reason']}); no patrol walks it then"
        )


def _check_window(route: dict[str, Any], start_min: int, end_min: int) -> None:
    require_int_range(start_min, what="start", low=0, high=1439)
    require_int_range(end_min, what="end", low=1, high=1440)
    if end_min <= start_min:
        raise ValidationError("a patrol ends after it starts")
    expected = _expected_minutes(route)
    if end_min - start_min < -(-expected // 2):
        raise ValidationError(
            f"{route['code']} is {_route_length(route)}m and takes about"
            f" {expected} minutes to walk; a {end_min - start_min}-minute"
            " window is not a patrol"
        )
    if end_min - start_min > 480:
        raise ValidationError("no patrol window runs over eight hours")


def _check_clash(
    store: Store,
    *,
    route_id: int,
    person_id: int,
    on: date,
    start_min: int,
    end_min: int,
    exclude_id: int | None = None,
) -> None:
    rows = store.all(
        "SELECT id, code, route_id, person_id, start_min, end_min"
        " FROM patrols WHERE patrol_on = ? AND status = 'scheduled'",
        (on.isoformat(),),
    )
    for row in rows:
        if exclude_id is not None and int(row["id"]) == exclude_id:
            continue
        if int(row["route_id"]) == route_id:
            raise ConflictError(
                f"that route is already patrolled that day ({row['code']})"
            )
        if (
            int(row["person_id"]) == person_id
            and int(row["start_min"]) < end_min
            and start_min < int(row["end_min"])
        ):
            raise ConflictError(f"the patroller already has patrol {row['code']} then")


def _check_unavailable(store: Store, person: dict[str, Any], on: date) -> None:
    clash = store.one(
        "SELECT reason FROM unavailability WHERE person_id = ?"
        " AND from_date <= ? AND ? <= to_date",
        (person["id"], on.isoformat(), on.isoformat()),
    )
    if clash is not None:
        raise ConflictError(
            f"{person['code']} is unavailable on {on.isoformat()}"
            + (f" ({clash['reason']})" if clash["reason"] else "")
        )


def _check_walkable(
    store: Store,
    route: dict[str, Any],
    person: dict[str, Any],
    on: date,
    start_min: int,
    end_min: int,
    *,
    exclude_id: int | None = None,
) -> None:
    """Every rule a scheduled walk must satisfy, in one place."""
    _require_patroller(store, person, on)
    _check_unavailable(store, person, on)
    _check_possession(
        store, get_section(store, int(route["section_id"])), on, start_min, end_min
    )
    _check_clash(
        store,
        route_id=int(route["id"]),
        person_id=int(person["id"]),
        on=on,
        start_min=start_min,
        end_min=end_min,
        exclude_id=exclude_id,
    )


def _route_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    patrols = _patrols_of_route(store, int(row["id"]))
    next_due = _next_due(store, row)
    grace = GRACE_DAYS[str(row["frequency"])]
    completed = [p for p in patrols if p["status"] == "completed"]
    open_actions = store.one(
        "SELECT COUNT(*) AS n FROM patrol_actions a"
        " JOIN patrol_findings f ON f.id = a.finding_id"
        " JOIN patrols p ON p.id = f.patrol_id"
        " WHERE p.route_id = ? AND a.status = 'open'",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "section": section["code"],
        "from_chainage_m": row["from_chainage_m"],
        "to_chainage_m": row["to_chainage_m"],
        "length_m": _route_length(row),
        "side": row["side"],
        "frequency": row["frequency"],
        "anchor_on": row["anchor_on"],
        "expected_minutes": _expected_minutes(row),
        "grace_days": grace,
        "status": row["status"],
        "next_due_on": next_due.isoformat(),
        "due": row["status"] == "active" and next_due <= on,
        "overdue": (
            row["status"] == "active" and next_due + timedelta(days=grace) < on
        ),
        "days_overdue": max(0, (on - next_due).days - grace),
        "patrols": len(patrols),
        "completed": len(completed),
        "partial": sum(1 for p in patrols if p["status"] == "partial"),
        "missed": sum(1 for p in patrols if p["status"] == "missed"),
        "last_completed_on": (
            max(str(p["patrol_on"]) for p in completed) if completed else None
        ),
        "open_actions": int(open_actions["n"]) if open_actions else 0,
    }


def _findings_of_patrol(store: Store, patrol_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM patrol_findings WHERE patrol_id = ?" " ORDER BY chainage_m, id",
        (patrol_id,),
    )


def _action_of_finding(store: Store, finding_id: int) -> dict[str, Any] | None:
    return store.one("SELECT * FROM patrol_actions WHERE finding_id = ?", (finding_id,))


def _patrol_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    route = get_route(store, int(row["route_id"]))
    person = get_person(store, int(row["person_id"]))
    section = get_section(store, int(route["section_id"]))
    covered = None
    coverage_pct = None
    if row["covered_from_m"] is not None:
        covered = int(row["covered_to_m"]) - int(row["covered_from_m"])
        coverage_pct = round(100.0 * covered / _route_length(route), 1)
    findings = _findings_of_patrol(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "route": route["code"],
        "section": section["code"],
        "person": person["code"],
        "patrol_on": row["patrol_on"],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "planned_minutes": int(row["end_min"]) - int(row["start_min"]),
        "actual_start": (
            format_time(int(row["actual_start_min"]))
            if row["actual_start_min"] is not None
            else None
        ),
        "actual_end": (
            format_time(int(row["actual_end_min"]))
            if row["actual_end_min"] is not None
            else None
        ),
        "actual_minutes": (
            int(row["actual_end_min"]) - int(row["actual_start_min"])
            if row["actual_start_min"] is not None
            else None
        ),
        "covered_from_m": row["covered_from_m"],
        "covered_to_m": row["covered_to_m"],
        "covered_m": covered,
        "route_length_m": _route_length(route),
        "coverage_pct": coverage_pct,
        "weather": row["weather"],
        "status": row["status"],
        "reschedules": row["reschedules"],
        "days_until": (parse_stored_date(row["patrol_on"]) - on).days,
        "findings": len(findings),
        "open_actions": sum(
            1
            for f in findings
            if (a := _action_of_finding(store, int(f["id"]))) is not None
            and a["status"] == "open"
        ),
        "cancel_reason": row["cancel_reason"],
        "notes": row["notes"],
    }


def _finding_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    patrol = get_patrol(store, int(row["patrol_id"]))
    route = get_route(store, int(patrol["route_id"]))
    section = get_section(store, int(route["section_id"]))
    station = (
        get_station(store, int(row["station_id"]))["code"]
        if row["station_id"] is not None
        else None
    )
    action = _action_of_finding(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "patrol": patrol["code"],
        "route": route["code"],
        "section": section["code"],
        "station": station,
        "patrol_on": patrol["patrol_on"],
        "kind": row["kind"],
        "severity": row["severity"],
        "chainage_m": row["chainage_m"],
        "description": row["description"],
        "action": _action_view(store, action, on) if action else None,
    }


def _action_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    finding = get_finding(store, int(row["finding_id"]))
    patrol = get_patrol(store, int(finding["patrol_id"]))
    route = get_route(store, int(patrol["route_id"]))
    owner = (
        get_person(store, int(row["owner_id"]))["code"]
        if row["owner_id"] is not None
        else None
    )
    due = parse_stored_date(row["due_on"])
    overdue_days = max(0, (on - due).days) if row["status"] == "open" else 0
    severity = str(finding["severity"])
    return {
        "id": row["id"],
        "code": row["code"],
        "finding": finding["code"],
        "kind": finding["kind"],
        "severity": severity,
        "route": route["code"],
        "chainage_m": finding["chainage_m"],
        "owner": owner,
        "due_on": row["due_on"],
        "status": row["status"],
        "overdue_days": overdue_days,
        "escalated": (
            row["status"] == "open" and overdue_days > ESCALATE_AFTER_DAYS[severity]
        ),
        "closed_on": row["closed_on"],
        "evidence": row["evidence"],
    }


def add_route(
    store: Store,
    actor: str | None,
    *,
    name: str,
    section_ref: str | int,
    from_chainage_m: int,
    to_chainage_m: int,
    frequency: str,
    anchor_on: date,
    side: str = "both",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    name = require_text(name, what="route name", max_len=120)
    frequency = require_choice(frequency, FREQUENCIES, "frequency")
    side = require_choice(side, SIDES, "side")
    require_int_range(from_chainage_m, what="from chainage", low=0, high=500_000)
    require_int_range(to_chainage_m, what="to chainage", low=0, high=500_000)
    if to_chainage_m - from_chainage_m < MIN_ROUTE_M:
        raise ValidationError(
            f"a patrol route runs at least {MIN_ROUTE_M}m;"
            f" {to_chainage_m - from_chainage_m}m is a doorstep"
        )
    with store.write():
        section = get_section(store, section_ref)
        if to_chainage_m > int(section["length_m"]):
            raise ValidationError(
                f"chainage {to_chainage_m}m runs past the end of"
                f" {section['code']} ({section['length_m']}m)"
            )
        for other in store.all(
            "SELECT * FROM patrol_routes WHERE section_id = ?"
            " AND status != 'retired'",
            (section["id"],),
        ):
            sides_clash = (
                side == "both" or other["side"] == "both" or other["side"] == side
            )
            overlaps = int(
                other["from_chainage_m"]
            ) < to_chainage_m and from_chainage_m < int(other["to_chainage_m"])
            if sides_clash and overlaps:
                raise ConflictError(
                    f"{other['code']} already patrols"
                    f" {other['from_chainage_m']}-{other['to_chainage_m']}m"
                    f" on the {other['side']} side of {section['code']}"
                )
        code = next_code(store, "patrol_routes", "PRTE")
        route_id = store.execute(
            "INSERT INTO patrol_routes (code, name, section_id,"
            " from_chainage_m, to_chainage_m, side, frequency, anchor_on,"
            " status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                section["id"],
                from_chainage_m,
                to_chainage_m,
                side,
                frequency,
                anchor_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "patrol.route_add",
            "patrol_route",
            route_id,
            {"code": code, "section": section["code"], "frequency": frequency},
        )
        return _route_view(store, get_route(store, route_id), on)


def set_route_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        route = get_route(store, ref)
        check_transition("patrol route", str(route["status"]), status, ROUTE_STATUSES)
        if status != "active":
            live = [
                p["code"]
                for p in _patrols_of_route(store, int(route["id"]))
                if p["status"] == "scheduled"
                and parse_stored_date(p["patrol_on"]) >= on
            ]
            if live:
                raise ConflictError(
                    f"{route['code']} still has scheduled patrols:"
                    f" {', '.join(str(c) for c in live)}; cancel them first"
                )
        store.execute(
            "UPDATE patrol_routes SET status = ? WHERE id = ?",
            (status, route["id"]),
        )
        store.audit(
            actor,
            "patrol.route_status",
            "patrol_route",
            int(route["id"]),
            {"code": route["code"], "from": route["status"], "to": status},
        )
        return _route_view(store, get_route(store, int(route["id"])), on)


def due_dates(
    store: Store, ref: str | int, *, from_on: date, to_on: date
) -> dict[str, Any]:
    if to_on < from_on:
        raise ValidationError("the range ends before it starts")
    if (to_on - from_on).days > 366:
        raise ValidationError("ask for at most a year of due dates")
    route = get_route(store, ref)
    dates = _due_series(route, from_on, to_on)
    return {
        "route": route["code"],
        "frequency": route["frequency"],
        "from_on": from_on.isoformat(),
        "to_on": to_on.isoformat(),
        "due_dates": [d.isoformat() for d in dates],
        "count": len(dates),
    }


def _insert_patrol(
    store: Store,
    actor: str,
    route: dict[str, Any],
    person: dict[str, Any],
    patrol_on: date,
    start_min: int,
    end_min: int,
) -> int:
    code = next_code(store, "patrols", "PTRL")
    patrol_id = store.execute(
        "INSERT INTO patrols (code, route_id, person_id, patrol_on,"
        " start_min, end_min, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?)",
        (
            code,
            route["id"],
            person["id"],
            patrol_on.isoformat(),
            start_min,
            end_min,
            now_iso(),
        ),
    )
    store.audit(
        actor,
        "patrol.schedule",
        "patrol",
        patrol_id,
        {
            "code": code,
            "route": route["code"],
            "person": person["code"],
            "patrol_on": patrol_on.isoformat(),
        },
    )
    return patrol_id


def schedule(
    store: Store,
    actor: str | None,
    route_ref: str | int,
    *,
    person_ref: str | int,
    patrol_on: date,
    start_min: int,
    end_min: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if patrol_on < on:
        raise ValidationError("a patrol cannot be scheduled in the past")
    with store.write():
        route = get_route(store, route_ref)
        if route["status"] != "active":
            raise ConflictError(
                f"{route['code']} is {route['status']}; no patrols are"
                " scheduled on it"
            )
        end = start_min + _expected_minutes(route) if end_min is None else end_min
        _check_window(route, start_min, end)
        person = get_person(store, person_ref)
        _check_walkable(store, route, person, patrol_on, start_min, end)
        patrol_id = _insert_patrol(
            store, actor, route, person, patrol_on, start_min, end
        )
        return _patrol_view(store, get_patrol(store, patrol_id), on)


def plan(
    store: Store,
    actor: str | None,
    route_ref: str | int,
    *,
    person_ref: str | int,
    from_on: date,
    to_on: date,
    start_min: int,
    on: date | None = None,
) -> dict[str, Any]:
    """Schedule every generated due date in a range, all or nothing."""
    actor = require_actor(actor)
    on = on or date.today()
    if to_on < from_on:
        raise ValidationError("the range ends before it starts")
    if (to_on - from_on).days > MAX_PLAN_DAYS:
        raise ValidationError(f"plan at most {MAX_PLAN_DAYS} days at a time")
    if from_on < on:
        raise ValidationError("a patrol cannot be scheduled in the past")
    with store.write():
        route = get_route(store, route_ref)
        if route["status"] != "active":
            raise ConflictError(
                f"{route['code']} is {route['status']}; no patrols are"
                " scheduled on it"
            )
        dates = _due_series(route, from_on, to_on)
        if not dates:
            raise ValidationError(f"{route['code']} falls due on no day in that range")
        if len(dates) > MAX_PLAN_PATROLS:
            raise ValidationError(
                f"that range generates {len(dates)} patrols;"
                f" plan at most {MAX_PLAN_PATROLS} at a time"
            )
        end = start_min + _expected_minutes(route)
        _check_window(route, start_min, end)
        person = get_person(store, person_ref)
        created: list[dict[str, Any]] = []
        for patrol_on in dates:
            try:
                _check_walkable(store, route, person, patrol_on, start_min, end)
            except ConflictError as exc:
                raise ConflictError(f"{patrol_on.isoformat()}: {exc.message}") from exc
            patrol_id = _insert_patrol(
                store, actor, route, person, patrol_on, start_min, end
            )
            created.append(_patrol_view(store, get_patrol(store, patrol_id), on))
        return {
            "route": route["code"],
            "person": person["code"],
            "scheduled": [p["code"] for p in created],
            "patrol_dates": [p["patrol_on"] for p in created],
            "count": len(created),
        }


def assign(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    person_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_patrol(store, ref)
        if row["status"] != "scheduled":
            raise ConflictError(f"{row['code']} is {row['status']}, not scheduled")
        route = get_route(store, int(row["route_id"]))
        person = get_person(store, person_ref)
        if int(person["id"]) == int(row["person_id"]):
            raise ConflictError(f"{person['code']} already walks {row['code']}")
        _check_walkable(
            store,
            route,
            person,
            parse_stored_date(row["patrol_on"]),
            int(row["start_min"]),
            int(row["end_min"]),
            exclude_id=int(row["id"]),
        )
        store.execute(
            "UPDATE patrols SET person_id = ? WHERE id = ?",
            (person["id"], row["id"]),
        )
        store.audit(
            actor,
            "patrol.assign",
            "patrol",
            int(row["id"]),
            {"code": row["code"], "person": person["code"]},
        )
        return _patrol_view(store, get_patrol(store, int(row["id"])), on)


def reschedule(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    patrol_on: date,
    start_min: int | None = None,
    end_min: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if patrol_on < on:
        raise ValidationError("a patrol cannot move into the past")
    with store.write():
        row = get_patrol(store, ref)
        if row["status"] not in ("scheduled", "missed"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        if int(row["reschedules"]) >= MAX_RESCHEDULES:
            raise ConflictError(
                f"{row['code']} has already moved {MAX_RESCHEDULES} times;"
                " cancel it and schedule afresh"
            )
        if row["status"] == "missed":
            walked = parse_stored_date(row["patrol_on"])
            if on > walked + timedelta(days=MISSED_RESCHEDULE_DAYS):
                raise ConflictError(
                    f"{row['code']} was missed on {walked.isoformat()};"
                    f" after {MISSED_RESCHEDULE_DAYS} days the miss stands"
                    " and a fresh patrol is scheduled"
                )
        route = get_route(store, int(row["route_id"]))
        if route["status"] != "active":
            raise ConflictError(f"{route['code']} is {route['status']}")
        start = int(row["start_min"]) if start_min is None else start_min
        end = int(row["end_min"]) if end_min is None else end_min
        _check_window(route, start, end)
        person = get_person(store, int(row["person_id"]))
        _check_walkable(
            store,
            route,
            person,
            patrol_on,
            start,
            end,
            exclude_id=int(row["id"]),
        )
        store.execute(
            "UPDATE patrols SET patrol_on = ?, start_min = ?, end_min = ?,"
            " status = 'scheduled', reschedules = reschedules + 1"
            " WHERE id = ?",
            (patrol_on.isoformat(), start, end, row["id"]),
        )
        store.audit(
            actor,
            "patrol.reschedule",
            "patrol",
            int(row["id"]),
            {"code": row["code"], "patrol_on": patrol_on.isoformat()},
        )
        return _patrol_view(store, get_patrol(store, int(row["id"])), on)


def cancel(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str = "",
    weather: str | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancel reason", max_len=300)
    if weather is not None:
        weather = require_choice(weather, WEATHERS, "weather")
        if weather not in SEVERE_WEATHERS:
            raise ValidationError(
                f"{weather} is walking weather; a weather cancellation"
                f" names severe weather ({', '.join(SEVERE_WEATHERS)})"
            )
    with store.write():
        row = get_patrol(store, ref)
        if row["status"] != "scheduled":
            raise ConflictError(f"{row['code']} is {row['status']}, not scheduled")
        store.execute(
            "UPDATE patrols SET status = 'cancelled', cancel_reason = ?,"
            " weather = ? WHERE id = ?",
            (reason, weather, row["id"]),
        )
        store.audit(
            actor,
            "patrol.cancel",
            "patrol",
            int(row["id"]),
            {"code": row["code"], "weather": weather, "reason": reason},
        )
        return _patrol_view(store, get_patrol(store, int(row["id"])), on)


def mark_missed(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_patrol(store, ref)
        if row["status"] != "scheduled":
            raise ConflictError(f"{row['code']} is {row['status']}, not scheduled")
        if parse_stored_date(row["patrol_on"]) >= on:
            raise ConflictError(
                f"{row['code']} is due {row['patrol_on']}; it is not missed yet"
            )
        store.execute("UPDATE patrols SET status = 'missed' WHERE id = ?", (row["id"],))
        store.audit(
            actor,
            "patrol.missed",
            "patrol",
            int(row["id"]),
            {"code": row["code"], "patrol_on": row["patrol_on"]},
        )
        return _patrol_view(store, get_patrol(store, int(row["id"])), on)


def complete(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    actual_start_min: int,
    actual_end_min: int,
    covered_from_m: int | None = None,
    covered_to_m: int | None = None,
    weather: str = "clear",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    weather = require_choice(weather, WEATHERS, "weather")
    notes = notes.strip()
    if len(notes) > 500:
        raise ValidationError("notes are longer than 500 characters")
    require_int_range(actual_start_min, what="actual start", low=0, high=1439)
    require_int_range(actual_end_min, what="actual end", low=1, high=1440)
    if actual_end_min <= actual_start_min:
        raise ValidationError("a patrol ends after it starts")
    with store.write():
        row = get_patrol(store, ref)
        if row["status"] != "scheduled":
            raise ConflictError(f"{row['code']} is {row['status']}, not scheduled")
        patrol_on = parse_stored_date(row["patrol_on"])
        if on < patrol_on:
            raise ConflictError(f"{row['code']} has not been walked yet")
        if on > patrol_on + timedelta(days=COMPLETE_RECORD_DAYS):
            raise ConflictError(
                f"{row['code']} was due {patrol_on.isoformat()}; recorded"
                f" more than {COMPLETE_RECORD_DAYS} days late it is marked"
                " missed, not completed from memory"
            )
        if weather == "storm":
            raise ConflictError(
                "no patrol completes in a storm; cancel it for weather"
                " and the due date stands"
            )
        route = get_route(store, int(row["route_id"]))
        person = get_person(store, int(row["person_id"]))
        _require_patroller(store, person, patrol_on)
        covered_from = (
            int(route["from_chainage_m"]) if covered_from_m is None else covered_from_m
        )
        covered_to = (
            int(route["to_chainage_m"]) if covered_to_m is None else covered_to_m
        )
        if not (
            int(route["from_chainage_m"])
            <= covered_from
            < covered_to
            <= int(route["to_chainage_m"])
        ):
            raise ValidationError(
                f"covered chainage {covered_from}-{covered_to}m lies outside"
                f" {route['code']}"
                f" ({route['from_chainage_m']}-{route['to_chainage_m']}m)"
            )
        covered = covered_to - covered_from
        length = _route_length(route)
        minutes = actual_end_min - actual_start_min
        if covered > MAX_PACE_M_PER_MIN * minutes:
            raise ValidationError(
                f"{covered}m in {minutes} minutes is faster than an"
                " inspecting walk; check the times or the chainages"
            )
        if covered * 2 < length:
            raise ConflictError(
                f"{covered}m of {length}m is less than half the route;"
                " that is not a patrol -- mark it missed"
            )
        full = covered * 100 >= 95 * length
        if not full and not notes:
            raise ValidationError(
                "a partial patrol records why it fell short (--notes)"
            )
        status = "completed" if full else "partial"
        store.execute(
            "UPDATE patrols SET status = ?, actual_start_min = ?,"
            " actual_end_min = ?, covered_from_m = ?, covered_to_m = ?,"
            " weather = ?, notes = ? WHERE id = ?",
            (
                status,
                actual_start_min,
                actual_end_min,
                covered_from,
                covered_to,
                weather,
                notes,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "patrol.complete",
            "patrol",
            int(row["id"]),
            {"code": row["code"], "status": status, "covered_m": covered},
        )
        view = _patrol_view(store, get_patrol(store, int(row["id"])), on)
        view["uncovered_m"] = length - covered
        view["route_next_due_on"] = _next_due(store, route).isoformat()
        return view


def add_finding(
    store: Store,
    actor: str | None,
    patrol_ref: str | int,
    *,
    kind: str,
    chainage_m: int,
    severity: str | None = None,
    description: str = "",
    station_ref: str | int | None = None,
    owner_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    kind = require_choice(kind, FINDING_KINDS, "kind")
    if kind == "none":
        if severity is not None:
            raise ValidationError("a nil return carries no severity")
        if owner_ref is not None:
            raise ValidationError("a nil return raises no action to own")
    else:
        if severity is None:
            raise ValidationError(f"a {kind} finding names its severity")
        severity = require_choice(severity, SEVERITIES, "severity")
        floor = SEVERITY_FLOOR.get(kind)
        if floor is not None and SEVERITIES.index(severity) < SEVERITIES.index(floor):
            raise ValidationError(
                f"a {kind} is at least {floor}; {severity} understates it"
            )
        description = require_text(description, what="finding description", max_len=500)
    require_int_range(chainage_m, what="chainage", low=0, high=500_000)
    with store.write():
        patrol = get_patrol(store, patrol_ref)
        if patrol["status"] not in ("completed", "partial"):
            raise ConflictError(
                f"{patrol['code']} is {patrol['status']}; findings come"
                " from a walked patrol"
            )
        patrol_on = parse_stored_date(patrol["patrol_on"])
        if on < patrol_on:
            raise ConflictError(f"{patrol['code']} has not been walked yet")
        if on > patrol_on + timedelta(days=FINDING_WINDOW_DAYS):
            raise ConflictError(
                f"findings are recorded within {FINDING_WINDOW_DAYS} days"
                f" of the walk; {patrol['code']} walked"
                f" {patrol_on.isoformat()}"
            )
        if not (
            int(patrol["covered_from_m"]) <= chainage_m <= int(patrol["covered_to_m"])
        ):
            raise ValidationError(
                f"chainage {chainage_m}m was not covered by"
                f" {patrol['code']}"
                f" ({patrol['covered_from_m']}-{patrol['covered_to_m']}m);"
                " a finding sits where the walker walked"
            )
        route = get_route(store, int(patrol["route_id"]))
        station_id = None
        if station_ref is not None:
            station = get_station(store, station_ref)
            section = get_section(store, int(route["section_id"]))
            if int(station["id"]) not in (
                int(section["from_station_id"]),
                int(section["to_station_id"]),
            ):
                raise ConflictError(
                    f"{station['code']} is not an end of {section['code']}"
                )
            station_id = int(station["id"])
        existing = _findings_of_patrol(store, int(patrol["id"]))
        if kind == "none" and existing:
            raise ConflictError(
                f"{patrol['code']} already has findings; it cannot also"
                " be a nil return"
            )
        if kind != "none" and any(f["kind"] == "none" for f in existing):
            raise ConflictError(
                f"{patrol['code']} filed a nil return; findings cannot" " follow it"
            )
        for other in existing:
            if other["kind"] == kind and int(other["chainage_m"]) == chainage_m:
                raise ConflictError(
                    f"{other['code']} already records a {kind} at"
                    f" {chainage_m}m on {patrol['code']}"
                )
        owner = get_person(store, owner_ref) if owner_ref is not None else None
        if owner is not None and owner["status"] != "active":
            raise ConflictError(f"{owner['code']} is {owner['status']}, not active")
        code = next_code(store, "patrol_findings", "PFND")
        finding_id = store.execute(
            "INSERT INTO patrol_findings (code, patrol_id, station_id, kind,"
            " severity, chainage_m, description, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                patrol["id"],
                station_id,
                kind,
                severity,
                chainage_m,
                description.strip(),
                now_iso(),
            ),
        )
        action_code = None
        if kind != "none" and severity is not None:
            action_code = next_code(store, "patrol_actions", "PACT")
            due_on = patrol_on + timedelta(days=ACTION_DUE_DAYS[severity])
            action_id = store.execute(
                "INSERT INTO patrol_actions (code, finding_id, owner_id,"
                " due_on, status, created_at)"
                " VALUES (?, ?, ?, ?, 'open', ?)",
                (
                    action_code,
                    finding_id,
                    int(owner["id"]) if owner is not None else None,
                    due_on.isoformat(),
                    now_iso(),
                ),
            )
            store.audit(
                actor,
                "patrol.action_raise",
                "patrol_action",
                action_id,
                {"code": action_code, "finding": code, "due_on": due_on.isoformat()},
            )
        store.audit(
            actor,
            "patrol.finding",
            "patrol_finding",
            finding_id,
            {"code": code, "patrol": patrol["code"], "kind": kind},
        )
        return _finding_view(store, get_finding(store, finding_id), on)


def assign_action(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    owner_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_action(store, ref)
        if row["status"] != "open":
            raise ConflictError(f"{row['code']} is {row['status']}, not open")
        owner = get_person(store, owner_ref)
        if owner["status"] != "active":
            raise ConflictError(f"{owner['code']} is {owner['status']}, not active")
        store.execute(
            "UPDATE patrol_actions SET owner_id = ? WHERE id = ?",
            (owner["id"], row["id"]),
        )
        store.audit(
            actor,
            "patrol.action_assign",
            "patrol_action",
            int(row["id"]),
            {"code": row["code"], "owner": owner["code"]},
        )
        return _action_view(store, get_action(store, int(row["id"])), on)


def close_action(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    evidence: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    evidence = require_text(evidence, what="evidence note", max_len=500)
    with store.write():
        row = get_action(store, ref)
        if row["status"] != "open":
            raise ConflictError(f"{row['code']} is {row['status']}, not open")
        finding = get_finding(store, int(row["finding_id"]))
        patrol = get_patrol(store, int(finding["patrol_id"]))
        if on < parse_stored_date(patrol["patrol_on"]):
            raise ConflictError(
                f"{row['code']} cannot close before the patrol that" " raised it"
            )
        store.execute(
            "UPDATE patrol_actions SET status = 'closed', closed_on = ?,"
            " evidence = ? WHERE id = ?",
            (on.isoformat(), evidence, row["id"]),
        )
        store.audit(
            actor,
            "patrol.action_close",
            "patrol_action",
            int(row["id"]),
            {
                "code": row["code"],
                "late_days": max(0, (on - parse_stored_date(row["due_on"])).days),
            },
        )
        view = _action_view(store, get_action(store, int(row["id"])), on)
        view["closed_late_days"] = max(0, (on - parse_stored_date(row["due_on"])).days)
        return view


def list_routes(
    store: Store,
    *,
    status: str | None = None,
    section_ref: str | int | None = None,
    frequency: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, tuple(ROUTE_STATUSES), "status")
    if frequency is not None:
        require_choice(frequency, FREQUENCIES, "frequency")
    sql = "SELECT * FROM patrol_routes WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if frequency is not None:
        sql += " AND frequency = ?"
        params.append(frequency)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    sql += " ORDER BY code"
    return [_route_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_route(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_route(store, ref)
    view = _route_view(store, row, on)
    patrols = _patrols_of_route(store, int(row["id"]))
    view["patrol_rows"] = [_patrol_view(store, p, on) for p in patrols[-10:]]
    view["next_due_dates"] = [
        d.isoformat() for d in _due_series(row, on, on + timedelta(days=92))
    ][:6]
    return view


def list_patrols(
    store: Store,
    *,
    status: str | None = None,
    route_ref: str | int | None = None,
    person_ref: str | int | None = None,
    from_on: date | None = None,
    to_on: date | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, PATROL_STATUSES, "status")
    sql = "SELECT * FROM patrols WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if route_ref is not None:
        sql += " AND route_id = ?"
        params.append(get_route(store, route_ref)["id"])
    if person_ref is not None:
        sql += " AND person_id = ?"
        params.append(get_person(store, person_ref)["id"])
    if from_on is not None:
        sql += " AND patrol_on >= ?"
        params.append(from_on.isoformat())
    if to_on is not None:
        sql += " AND patrol_on <= ?"
        params.append(to_on.isoformat())
    sql += " ORDER BY patrol_on, start_min, id"
    return [_patrol_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_patrol(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_patrol(store, ref)
    view = _patrol_view(store, row, on)
    view["finding_rows"] = [
        _finding_view(store, f, on) for f in _findings_of_patrol(store, int(row["id"]))
    ]
    return view


def list_findings(
    store: Store,
    *,
    kind: str | None = None,
    severity: str | None = None,
    route_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if kind is not None:
        require_choice(kind, FINDING_KINDS, "kind")
    if severity is not None:
        require_choice(severity, SEVERITIES, "severity")
    sql = (
        "SELECT f.* FROM patrol_findings f"
        " JOIN patrols p ON p.id = f.patrol_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if kind is not None:
        sql += " AND f.kind = ?"
        params.append(kind)
    if severity is not None:
        sql += " AND f.severity = ?"
        params.append(severity)
    if route_ref is not None:
        sql += " AND p.route_id = ?"
        params.append(get_route(store, route_ref)["id"])
    sql += " ORDER BY p.patrol_on, f.chainage_m, f.id"
    return [_finding_view(store, r, on) for r in store.all(sql, tuple(params))]


def list_actions(
    store: Store,
    *,
    status: str | None = None,
    owner_ref: str | int | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, ("open", "closed"), "status")
    sql = "SELECT * FROM patrol_actions WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if owner_ref is not None:
        sql += " AND owner_id = ?"
        params.append(get_person(store, owner_ref)["id"])
    if overdue_only:
        sql += " AND status = 'open' AND due_on < ?"
        params.append(on.isoformat())
    sql += " ORDER BY due_on, id"
    return [_action_view(store, r, on) for r in store.all(sql, tuple(params))]


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    routes = list_routes(store, status="active", on=on)
    patrols = list_patrols(store, on=on)
    actions = list_actions(store, status="open", on=on)
    overdue_by_severity: dict[str, int] = {}
    for action in actions:
        if int(action["overdue_days"]) > 0:
            key = str(action["severity"])
            overdue_by_severity[key] = overdue_by_severity.get(key, 0) + 1
    return {
        "on": on.isoformat(),
        "routes_due": [
            {
                "code": r["code"],
                "section": r["section"],
                "next_due_on": r["next_due_on"],
                "days_overdue": r["days_overdue"],
            }
            for r in routes
            if r["due"]
        ],
        "routes_overdue": [r["code"] for r in routes if r["overdue"]],
        "unwalked_past": [
            p["code"]
            for p in patrols
            if p["status"] == "scheduled" and int(p["days_until"]) < 0
        ],
        "patrols_next_week": [
            {"code": p["code"], "route": p["route"], "patrol_on": p["patrol_on"]}
            for p in patrols
            if p["status"] == "scheduled" and 0 <= int(p["days_until"]) <= 7
        ],
        "actions_overdue": [
            {
                "code": a["code"],
                "finding": a["finding"],
                "severity": a["severity"],
                "due_on": a["due_on"],
                "overdue_days": a["overdue_days"],
                "escalated": a["escalated"],
                "owner": a["owner"],
            }
            for a in actions
            if int(a["overdue_days"]) > 0
        ],
        "actions_escalated": [a["code"] for a in actions if a["escalated"]],
        "overdue_by_severity": overdue_by_severity,
        "actions_unowned": [a["code"] for a in actions if a["owner"] is None],
    }


def _compliance(store: Store, route: dict[str, Any], on: date) -> dict[str, Any]:
    anchor = parse_stored_date(route["anchor_on"])
    due_count = len(_due_series(route, anchor, on)) if anchor <= on else 0
    patrols = [
        p
        for p in _patrols_of_route(store, int(route["id"]))
        if parse_stored_date(p["patrol_on"]) <= on
    ]
    completed = sum(1 for p in patrols if p["status"] == "completed")
    partial = sum(1 for p in patrols if p["status"] == "partial")
    credit = completed + 0.5 * partial
    pct = round(min(100.0, 100.0 * credit / due_count), 1) if due_count else 100.0
    return {
        "route": route["code"],
        "section": get_section(store, int(route["section_id"]))["code"],
        "frequency": route["frequency"],
        "due_count": due_count,
        "completed": completed,
        "partial": partial,
        "missed": sum(1 for p in patrols if p["status"] == "missed"),
        "cancelled": sum(1 for p in patrols if p["status"] == "cancelled"),
        "compliance_pct": pct,
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    routes = store.all("SELECT * FROM patrol_routes ORDER BY code")
    patrols = list_patrols(store, on=on)
    findings = list_findings(store, on=on)
    actions = list_actions(store, on=on)
    by_status: dict[str, int] = {}
    for p in patrols:
        by_status[str(p["status"])] = by_status.get(str(p["status"]), 0) + 1
    by_kind: dict[str, int] = {}
    for f in findings:
        by_kind[str(f["kind"])] = by_kind.get(str(f["kind"]), 0) + 1
    compliance = [_compliance(store, r, on) for r in routes]
    sections: dict[str, dict[str, Any]] = {}
    for entry in compliance:
        bucket = sections.setdefault(
            str(entry["section"]),
            {
                "section": entry["section"],
                "routes": 0,
                "due_count": 0,
                "completed": 0,
                "partial": 0,
            },
        )
        bucket["routes"] = int(bucket["routes"]) + 1
        bucket["due_count"] = int(bucket["due_count"]) + int(entry["due_count"])
        bucket["completed"] = int(bucket["completed"]) + int(entry["completed"])
        bucket["partial"] = int(bucket["partial"]) + int(entry["partial"])
    for bucket in sections.values():
        due_count = int(bucket["due_count"])
        credit = int(bucket["completed"]) + 0.5 * int(bucket["partial"])
        bucket["compliance_pct"] = (
            round(min(100.0, 100.0 * credit / due_count), 1) if due_count else 100.0
        )
    walked = [p for p in patrols if p["covered_m"] is not None]
    return {
        "on": on.isoformat(),
        "routes": len(routes),
        "patrols": len(patrols),
        "by_status": by_status,
        "findings": len(findings),
        "findings_by_kind": by_kind,
        "nil_returns": by_kind.get("none", 0),
        "actions_open": sum(1 for a in actions if a["status"] == "open"),
        "actions_closed": sum(1 for a in actions if a["status"] == "closed"),
        "actions_escalated": sum(1 for a in actions if a["escalated"]),
        "metres_walked": sum(int(p["covered_m"]) for p in walked),
        "minutes_walked": sum(int(p["actual_minutes"] or 0) for p in walked),
        "compliance_by_route": compliance,
        "compliance_by_section": [sections[k] for k in sorted(sections)],
        "due": due_list(store, on=on),
    }
