"""People, competencies, route knowledge and crew rostering.

A person (staff or volunteer) holds competencies for safety-critical
roles, each with an expiry date, and route knowledge for individual
line sections. Rostering a person onto a service checks, inside one
transaction: the person is active, holds the role competency on the
service date, knows every section the train traverses (footplate and
guard roles), is not already booked on an overlapping train, is not
marked unavailable, gets at least twelve hours' rest either side of
the turn, and stays within their weekly hours cap.

Which roles a train needs depends on what it is: passenger trains
need a driver and a guard, empty stock a driver, and any train
hauled by a steam locomotive needs a fireman as well.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_section, get_station, sections_between
from .mutations import check_transition, require_actor
from .stock import get_locomotive
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_formation, get_service
from .values import format_time, normalize_code, require_int_range, require_text

ROLES = (
    "driver",
    "fireman",
    "guard",
    "signalman",
    "shunter",
    "ticket_inspector",
    "station_master",
    "fitter",
    "structures_examiner",
    "signalling_technician",
    "drone_pilot",
)
# Roles that must know every section the train runs over.
ROUTE_KNOWLEDGE_ROLES = ("driver", "fireman", "guard")
PERSON_KINDS = ("staff", "volunteer")
PERSON_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
ASSIGNMENT_STATUSES = ("assigned", "confirmed", "withdrawn")
MIN_REST_MINUTES = 12 * 60
DEFAULT_WEEKLY_MINUTES = {"staff": 48 * 60, "volunteer": 24 * 60}


def get_person(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "people", "code", ref, normalize=lambda s: s.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such person: {ref!r}")
    return row


def require_competency(
    store: Store, person: dict[str, Any], role: str, on: date
) -> None:
    """The person is active and holds ``role`` in date on ``on``."""
    if person["status"] != "active":
        raise ConflictError(f"{person['code']} is {person['status']}, not active")
    row = store.one(
        "SELECT expires_on FROM competencies WHERE person_id = ? AND role = ?",
        (person["id"], role),
    )
    if row is None:
        raise ConflictError(f"{person['code']} holds no {role} competency")
    if str(row["expires_on"]) < on.isoformat():
        raise ConflictError(
            f"{person['code']}'s {role} competency expired {row['expires_on']}"
        )


def require_active_person(
    person: dict[str, Any], what: str, *, staff: str = "staff"
) -> None:
    """The person is active, or ``what`` is refused by name."""
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done"
            f" by active {staff}"
        )


def require_any_competency(
    store: Store,
    person: dict[str, Any],
    roles: tuple[str, ...],
    on: date,
    *,
    work: str,
    refusal: str,
) -> str:
    """The first of ``roles`` the person holds in date, or refusal.

    ``require_competency`` answers for one role; some work accepts
    several, so each is tried and the refusal names them all rather
    than whichever happened to be tried last.
    """
    require_active_person(person, work)
    for role in roles:
        try:
            require_competency(store, person, role, on)
        except ConflictError:
            continue
        return role
    raise ConflictError(
        f"{person['code']} holds no live {'/'.join(roles)} competency"
        f" on {on.isoformat()}; {refusal}"
    )


def _person_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    competencies = store.all(
        "SELECT role, assessed_on, expires_on FROM competencies"
        " WHERE person_id = ? ORDER BY role",
        (row["id"],),
    )
    knowledge = store.all(
        "SELECT s.code AS section, rk.expires_on FROM route_knowledge rk"
        " JOIN sections s ON s.id = rk.section_id"
        " WHERE rk.person_id = ? ORDER BY s.code",
        (row["id"],),
    )
    home = None
    if row["home_station_id"] is not None:
        home = get_station(store, row["home_station_id"])["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "status": row["status"],
        "home_station": home,
        "joined_on": row["joined_on"],
        "max_weekly_hours": row["max_weekly_minutes"] // 60,
        "competencies": [
            {
                "role": c["role"],
                "assessed_on": c["assessed_on"],
                "expires_on": c["expires_on"],
                "valid": c["expires_on"] >= on.isoformat(),
            }
            for c in competencies
        ],
        "route_knowledge": [
            {
                "section": k["section"],
                "expires_on": k["expires_on"],
                "valid": k["expires_on"] >= on.isoformat(),
            }
            for k in knowledge
        ],
    }


def add_person(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    kind: str = "volunteer",
    home_station: str | int | None = None,
    joined_on: date | None = None,
    max_weekly_hours: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="person code")
    name = require_text(name, what="person name", max_len=120)
    if kind not in PERSON_KINDS:
        raise ValidationError(f"kind must be one of {PERSON_KINDS}: {kind!r}")
    if max_weekly_hours is None:
        weekly = DEFAULT_WEEKLY_MINUTES[kind]
    else:
        weekly = (
            require_int_range(max_weekly_hours, what="max weekly hours", low=1, high=80)
            * 60
        )
    with store.write():
        home_id = None
        if home_station is not None:
            home_id = get_station(store, home_station)["id"]
        try:
            person_id = store.execute(
                "INSERT INTO people (code, name, kind, home_station_id,"
                " joined_on, max_weekly_minutes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    kind,
                    home_id,
                    (joined_on or date.today()).isoformat(),
                    weekly,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"person code already exists: {code}"
            ) from exc
        store.audit(actor, "person.add", "person", person_id, {"code": code})
        return _person_view(store, get_person(store, person_id), date.today())


def list_people(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in PERSON_STATUSES:
        raise ValidationError(f"unknown person status: {status!r}")
    if kind is not None and kind not in PERSON_KINDS:
        raise ValidationError(f"unknown person kind: {kind!r}")
    sql = "SELECT * FROM people WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY code"
    return [
        _person_view(store, r, on or date.today())
        for r in store.all(sql, tuple(params))
    ]


def show_person(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _person_view(store, get_person(store, ref), on or date.today())


def set_person_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        person = get_person(store, ref)
        check_transition("person", person["status"], status, PERSON_STATUSES)
        if status != "active":
            live = store.all(
                "SELECT s.code AS code, s.service_date AS service_date"
                " FROM roster_assignments ra"
                " JOIN services s ON s.id = ra.service_id"
                " WHERE ra.person_id = ? AND ra.status IN ('assigned', 'confirmed')"
                " AND s.status IN ('planned', 'confirmed')",
                (person["id"],),
            )
            if live:
                turns = ", ".join(f"{t['code']} on {t['service_date']}" for t in live)
                raise ConflictError(
                    f"{person['code']} still has rostered turns: {turns};"
                    " withdraw them first"
                )
        store.execute(
            "UPDATE people SET status = ? WHERE id = ?", (status, person["id"])
        )
        store.audit(
            actor,
            "person.status",
            "person",
            person["id"],
            {"from": person["status"], "to": status},
        )
        return _person_view(store, get_person(store, person["id"]), date.today())


def grant_competency(
    store: Store,
    actor: str | None,
    person_ref: str | int,
    *,
    role: str,
    assessed_on: date,
    expires_on: date,
) -> dict[str, Any]:
    """Record (or renew) a role competency; renewals never shorten."""
    actor = require_actor(actor)
    if role not in ROLES:
        raise ValidationError(f"role must be one of {ROLES}: {role!r}")
    if expires_on <= assessed_on:
        raise ValidationError("competency expiry must be after assessment")
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] == "left":
            raise ConflictError(f"{person['code']} has left; no new competencies")
        existing = store.one(
            "SELECT * FROM competencies WHERE person_id = ? AND role = ?",
            (person["id"], role),
        )
        if existing is not None and expires_on.isoformat() <= existing["expires_on"]:
            raise ValidationError(
                f"{person['code']} already holds {role} until"
                f" {existing['expires_on']}; renewal must extend it"
            )
        store.execute(
            "INSERT INTO competencies (person_id, role, assessed_on, expires_on)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(person_id, role) DO UPDATE SET"
            " assessed_on = excluded.assessed_on,"
            " expires_on = excluded.expires_on",
            (person["id"], role, assessed_on.isoformat(), expires_on.isoformat()),
        )
        store.audit(
            actor,
            "person.competency",
            "person",
            person["id"],
            {"role": role, "expires_on": expires_on.isoformat()},
        )
        return _person_view(store, person, date.today())


def grant_route_knowledge(
    store: Store,
    actor: str | None,
    person_ref: str | int,
    *,
    section_ref: str | int,
    expires_on: date,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] == "left":
            raise ConflictError(f"{person['code']} has left; no new route knowledge")
        section = get_section(store, section_ref)
        existing = store.one(
            "SELECT * FROM route_knowledge WHERE person_id = ? AND section_id = ?",
            (person["id"], section["id"]),
        )
        if existing is not None and expires_on.isoformat() <= existing["expires_on"]:
            raise ValidationError(
                f"{person['code']} already knows {section['code']} until"
                f" {existing['expires_on']}; renewal must extend it"
            )
        store.execute(
            "INSERT INTO route_knowledge (person_id, section_id, expires_on)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(person_id, section_id) DO UPDATE SET"
            " expires_on = excluded.expires_on",
            (person["id"], section["id"], expires_on.isoformat()),
        )
        store.audit(
            actor,
            "person.route_knowledge",
            "person",
            person["id"],
            {"section": section["code"], "expires_on": expires_on.isoformat()},
        )
        return _person_view(store, person, date.today())


def add_unavailability(
    store: Store,
    actor: str | None,
    person_ref: str | int,
    *,
    from_date: date,
    to_date: date,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if to_date < from_date:
        raise ValidationError("unavailability end is before its start")
    reason = reason.strip()[:200]
    with store.write():
        person = get_person(store, person_ref)
        clash = store.one(
            "SELECT s.code AS code, s.service_date AS service_date"
            " FROM roster_assignments ra JOIN services s ON s.id = ra.service_id"
            " WHERE ra.person_id = ? AND ra.status IN ('assigned', 'confirmed')"
            " AND s.status IN ('planned', 'confirmed')"
            " AND s.service_date BETWEEN ? AND ?",
            (person["id"], from_date.isoformat(), to_date.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{person['code']} is rostered on {clash['code']}"
                f" ({clash['service_date']}) inside that period"
            )
        record_id = store.execute(
            "INSERT INTO unavailability (person_id, from_date, to_date, reason)"
            " VALUES (?, ?, ?, ?)",
            (person["id"], from_date.isoformat(), to_date.isoformat(), reason),
        )
        store.audit(
            actor,
            "person.unavailable",
            "person",
            person["id"],
            {"from": from_date.isoformat(), "to": to_date.isoformat()},
        )
        return {
            "id": record_id,
            "person": person["code"],
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
            "reason": reason,
        }


def required_roles(store: Store, service: dict[str, Any]) -> list[str]:
    """Roles this train must have filled before it can run."""
    roles = ["driver"]
    formation = get_formation(store, service["formation_id"])
    loco = get_locomotive(store, formation["locomotive_id"])
    if loco["kind"] == "steam":
        roles.append("fireman")
    if service["kind"] != "empty":
        roles.append("guard")
    return roles


def _absolute_minutes(service_date: str, minute: int) -> int:
    return date.fromisoformat(service_date).toordinal() * 1440 + minute


def assignment_problems(
    store: Store,
    person: dict[str, Any],
    service: dict[str, Any],
    role: str,
) -> list[str]:
    """Every reason this person may not take this turn."""
    problems: list[str] = []
    service_date = service["service_date"]
    if person["status"] != "active":
        problems.append(f"{person['code']} is {person['status']}, not active")
    competency = store.one(
        "SELECT * FROM competencies WHERE person_id = ? AND role = ?",
        (person["id"], role),
    )
    if competency is None:
        problems.append(f"{person['code']} holds no {role} competency")
    elif competency["expires_on"] < service_date:
        problems.append(
            f"{person['code']}'s {role} competency expired"
            f" {competency['expires_on']}"
        )
    if role in ROUTE_KNOWLEDGE_ROLES:
        sections = sections_between(
            store, service["from_station_id"], service["to_station_id"]
        )
        known = {
            row["section_id"]: row["expires_on"]
            for row in store.all(
                "SELECT section_id, expires_on FROM route_knowledge"
                " WHERE person_id = ?",
                (person["id"],),
            )
        }
        for section in sections:
            expiry = known.get(section["id"])
            if expiry is None:
                problems.append(
                    f"{person['code']} does not know section {section['code']}"
                )
            elif expiry < service_date:
                problems.append(
                    f"{person['code']}'s knowledge of {section['code']}"
                    f" expired {expiry}"
                )
    unavailable = store.one(
        "SELECT * FROM unavailability WHERE person_id = ?"
        " AND ? BETWEEN from_date AND to_date",
        (person["id"], service_date),
    )
    if unavailable is not None:
        problems.append(
            f"{person['code']} is unavailable {unavailable['from_date']}"
            f" to {unavailable['to_date']}"
        )
    start = _absolute_minutes(service_date, service["depart_min"])
    end = _absolute_minutes(service_date, service["arrive_min"])
    others = store.all(
        "SELECT s.* FROM roster_assignments ra"
        " JOIN services s ON s.id = ra.service_id"
        " WHERE ra.person_id = ? AND ra.status IN ('assigned', 'confirmed')"
        " AND s.status IN ('planned', 'confirmed') AND s.id <> ?",
        (person["id"], service["id"]),
    )
    week_minutes = service["arrive_min"] - service["depart_min"]
    service_day = date.fromisoformat(service_date)
    week_start = service_day - timedelta(days=service_day.weekday())
    week_end = week_start + timedelta(days=6)
    for other in others:
        other_start = _absolute_minutes(other["service_date"], other["depart_min"])
        other_end = _absolute_minutes(other["service_date"], other["arrive_min"])
        if other_start < end and start < other_end:
            problems.append(
                f"{person['code']} is already on {other['code']}"
                f" {format_time(other['depart_min'])}-"
                f"{format_time(other['arrive_min'])} that day"
            )
        elif other_end <= start and start - other_end < MIN_REST_MINUTES:
            problems.append(
                f"only {(start - other_end) // 60}h rest after"
                f" {other['code']} (minimum 12h)"
            )
        elif end <= other_start and other_start - end < MIN_REST_MINUTES:
            problems.append(
                f"only {(other_start - end) // 60}h rest before"
                f" {other['code']} (minimum 12h)"
            )
        other_day = date.fromisoformat(other["service_date"])
        if week_start <= other_day <= week_end:
            week_minutes += other["arrive_min"] - other["depart_min"]
    if week_minutes > person["max_weekly_minutes"]:
        problems.append(
            f"turn would take {person['code']} to {week_minutes // 60}h"
            f" that week, over their {person['max_weekly_minutes'] // 60}h cap"
        )
    return problems


def _assignment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    person = get_person(store, row["person_id"])
    service = get_service(store, row["service_id"])
    return {
        "id": row["id"],
        "service": service["code"],
        "service_date": service["service_date"],
        "depart": format_time(service["depart_min"]),
        "arrive": format_time(service["arrive_min"]),
        "person": person["code"],
        "name": person["name"],
        "role": row["role"],
        "status": row["status"],
    }


def assign_crew(
    store: Store,
    actor: str | None,
    *,
    service_ref: str | int,
    person_ref: str | int,
    role: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if role not in ROLES:
        raise ValidationError(f"role must be one of {ROLES}: {role!r}")
    with store.write():
        service = get_service(store, service_ref, on=on)
        if service["status"] not in ("planned", "confirmed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']};"
                " crew can only be rostered on planned/confirmed trains"
            )
        person = get_person(store, person_ref)
        existing = store.one(
            "SELECT * FROM roster_assignments WHERE service_id = ? AND person_id = ?",
            (service["id"], person["id"]),
        )
        if existing is not None and existing["status"] != "withdrawn":
            raise ConflictError(
                f"{person['code']} is already rostered on"
                f" {service['code']} as {existing['role']}"
            )
        problems = assignment_problems(store, person, service, role)
        if problems:
            raise FitnessError(
                f"cannot roster {person['code']} as {role} on"
                f" {service['code']}: " + "; ".join(problems)
            )
        if existing is not None:
            store.execute(
                "UPDATE roster_assignments SET role = ?, status = 'assigned'"
                " WHERE id = ?",
                (role, existing["id"]),
            )
            assignment_id = existing["id"]
        else:
            assignment_id = store.execute(
                "INSERT INTO roster_assignments"
                " (service_id, person_id, role, created_at) VALUES (?, ?, ?, ?)",
                (service["id"], person["id"], role, now_iso()),
            )
        store.audit(
            actor,
            "roster.assign",
            "service",
            service["id"],
            {"person": person["code"], "role": role},
        )
        row = store.one(
            "SELECT * FROM roster_assignments WHERE id = ?", (assignment_id,)
        )
        if row is None:  # pragma: no cover - just written
            raise NotFoundError("assignment vanished")
        return _assignment_view(store, row)


def withdraw_crew(
    store: Store,
    actor: str | None,
    *,
    service_ref: str | int,
    person_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        service = get_service(store, service_ref, on=on)
        person = get_person(store, person_ref)
        row = store.one(
            "SELECT * FROM roster_assignments WHERE service_id = ? AND person_id = ?",
            (service["id"], person["id"]),
        )
        if row is None or row["status"] == "withdrawn":
            raise NotFoundError(
                f"{person['code']} is not rostered on {service['code']}"
            )
        store.execute(
            "UPDATE roster_assignments SET status = 'withdrawn' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "roster.withdraw",
            "service",
            service["id"],
            {"person": person["code"], "role": row["role"]},
        )
        updated = store.one(
            "SELECT * FROM roster_assignments WHERE id = ?", (row["id"],)
        )
        if updated is None:  # pragma: no cover - just written
            raise NotFoundError("assignment vanished")
        return _assignment_view(store, updated)


def roster_for_service(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    service = get_service(store, service_ref, on=on)
    rows = store.all(
        "SELECT * FROM roster_assignments WHERE service_id = ?"
        " AND status IN ('assigned', 'confirmed') ORDER BY role, person_id",
        (service["id"],),
    )
    crew = [_assignment_view(store, r) for r in rows]
    required = required_roles(store, service)
    filled = {c["role"] for c in crew}
    missing = [role for role in required if role not in filled]
    # Re-check every filled turn: papers may have lapsed since rostering.
    problems: list[str] = []
    for row in rows:
        person = get_person(store, row["person_id"])
        for problem in assignment_problems(store, person, service, row["role"]):
            # Overlap/rest checks compare against other trains, which
            # were fine at assignment; only paper problems are news.
            if "competency" in problem or "know" in problem or "not active" in problem:
                problems.append(problem)
    return {
        "service": service["code"],
        "service_date": service["service_date"],
        "required_roles": required,
        "crew": crew,
        "missing_roles": missing,
        "problems": problems,
        "complete": not missing and not problems,
    }


def roster_for_person(
    store: Store,
    person_ref: str | int,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    person = get_person(store, person_ref)
    sql = (
        "SELECT ra.* FROM roster_assignments ra"
        " JOIN services s ON s.id = ra.service_id"
        " WHERE ra.person_id = ? AND ra.status IN ('assigned', 'confirmed')"
    )
    params: list[Any] = [person["id"]]
    if from_date is not None:
        sql += " AND s.service_date >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND s.service_date <= ?"
        params.append(to_date.isoformat())
    sql += " ORDER BY s.service_date, s.depart_min"
    return [_assignment_view(store, r) for r in store.all(sql, tuple(params))]


def expiring_competencies(
    store: Store, *, within_days: int = 90, on: date | None = None
) -> list[dict[str, Any]]:
    """Competencies and route knowledge lapsing soon (or already gone)."""
    require_int_range(within_days, what="within days", low=0, high=3650)
    start = on or date.today()
    horizon = (start + timedelta(days=within_days)).isoformat()
    rows = store.all(
        "SELECT p.code AS person, c.role AS item, c.expires_on AS expires_on"
        " FROM competencies c JOIN people p ON p.id = c.person_id"
        " WHERE c.expires_on <= ? AND p.status = 'active'"
        " UNION ALL"
        " SELECT p.code, 'route:' || s.code, rk.expires_on"
        " FROM route_knowledge rk JOIN people p ON p.id = rk.person_id"
        " JOIN sections s ON s.id = rk.section_id"
        " WHERE rk.expires_on <= ? AND p.status = 'active'"
        " ORDER BY expires_on, person",
        (horizon, horizon),
    )
    return [
        {
            "person": r["person"],
            "item": r["item"],
            "expires_on": r["expires_on"],
            "days_left": (date.fromisoformat(r["expires_on"]) - start).days,
        }
        for r in rows
    ]
