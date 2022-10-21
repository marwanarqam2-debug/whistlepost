"""Operating notices: what every crew member must have read.

Railways run on paper that bites: the weekly operating notice, the
urgent speed restriction, the engineering possession that changes how
a section is worked.  A notice here is drafted, issued for a validity
window, scoped to a section or station when it is about a place, and
addressed to the roles it applies to.  Crew acknowledge it by name;
the acknowledgement is the record that they read it, not a hope.

The teeth are in readiness.  Before a service runs, the rostered crew
are checked against live safety-critical and important notices scoped
to the sections that train will traverse (or unscoped, so line-wide):
anyone who has not acknowledged one is named, with the notice, so the
station master can get it read before departure rather than after an
incident.  Superseding a notice withdraws the old one on the record;
notices are never quietly edited once issued.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import next_code
from .crew import ROLES, get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station, sections_between
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import require_text

CATEGORIES = ("safety", "speed", "engineering", "event", "general")
SEVERITIES = ("info", "important", "safety_critical")
STATUSES = ("draft", "issued", "withdrawn", "expired")
READINESS_SEVERITIES = ("important", "safety_critical")


def get_notice(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "operating_notices",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such operating notice: {ref!r}")
    return row


def _roles_of(notice: dict[str, Any]) -> list[str]:
    text = str(notice["applies_to_roles"] or "")
    return [r for r in text.split(",") if r]


def _person_roles(store: Store, person_id: int, on: date) -> list[str]:
    rows = store.all(
        "SELECT role FROM competencies WHERE person_id = ?"
        " AND expires_on >= ? ORDER BY role",
        (person_id, on.isoformat()),
    )
    return [str(r["role"]) for r in rows]


def _applies_to_person(
    store: Store, notice: dict[str, Any], person: dict[str, Any], on: date
) -> bool:
    wanted = _roles_of(notice)
    if not wanted:
        return True
    return bool(set(wanted) & set(_person_roles(store, int(person["id"]), on)))


def _acknowledged_ids(store: Store, notice_id: int) -> set[int]:
    rows = store.all(
        "SELECT person_id FROM notice_acknowledgements WHERE notice_id = ?",
        (notice_id,),
    )
    return {int(r["person_id"]) for r in rows}


def _audience(store: Store, notice: dict[str, Any], on: date) -> list[dict[str, Any]]:
    people = store.all("SELECT * FROM people WHERE status = 'active' ORDER BY code")
    return [p for p in people if _applies_to_person(store, notice, p, on)]


def _view(store: Store, row: dict[str, Any], *, on: date) -> dict[str, Any]:
    audience = _audience(store, row, on) if row["status"] == "issued" else []
    acked = _acknowledged_ids(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "body": row["body"],
        "category": row["category"],
        "severity": row["severity"],
        "section": get_section(store, int(row["section_id"]))["code"]
        if row["section_id"] is not None
        else None,
        "station": get_station(store, int(row["station_id"]))["code"]
        if row["station_id"] is not None
        else None,
        "applies_to_roles": _roles_of(row),
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "status": row["status"],
        "live": row["status"] == "issued"
        and str(row["valid_from"]) <= on.isoformat() <= str(row["valid_to"]),
        "supersedes": get_notice(store, int(row["supersedes_id"]))["code"]
        if row["supersedes_id"] is not None
        else None,
        "issued_on": row["issued_on"],
        "issued_by": row["issued_by"] or None,
        "withdrawn_on": row["withdrawn_on"],
        "withdraw_reason": row["withdraw_reason"] or None,
        "audience": len(audience),
        "acknowledged": len(acked),
        "outstanding": sum(1 for p in audience if int(p["id"]) not in acked),
    }


def create_notice(
    store: Store,
    actor: str | None,
    *,
    title: str,
    body: str,
    valid_from: date,
    valid_to: date,
    category: str = "general",
    severity: str = "info",
    section: str | int | None = None,
    station: str | int | None = None,
    roles: list[str] | None = None,
    supersedes: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="notice title")
    body = require_text(body, what="notice body", max_len=4000)
    if category not in CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(CATEGORIES)}")
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    if valid_to < valid_from:
        raise ValidationError("notice validity ends before it starts")
    roles = roles or []
    unknown = [r for r in roles if r not in ROLES]
    if unknown:
        raise ValidationError(
            f"unknown roles {', '.join(unknown)};" f" roles are {', '.join(ROLES)}"
        )
    if category in ("safety", "speed") and section is None and station is None:
        raise ValidationError(
            f"a {category} notice must name the section or station"
            " it is about; unscoped warnings warn nobody"
        )
    with store.write():
        section_id = (
            int(get_section(store, section)["id"]) if section is not None else None
        )
        station_id = (
            int(get_station(store, station)["id"]) if station is not None else None
        )
        supersedes_id = None
        if supersedes is not None:
            old = get_notice(store, supersedes)
            if old["status"] not in ("issued", "draft"):
                raise ConflictError(
                    f"notice {old['code']} is {old['status']};"
                    " only a live notice can be superseded"
                )
            supersedes_id = int(old["id"])
        code = next_code(store, "operating_notices", "WON")
        notice_id = store.execute(
            "INSERT INTO operating_notices (code, title, body, category,"
            " severity, section_id, station_id, applies_to_roles,"
            " valid_from, valid_to, supersedes_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                body,
                category,
                severity,
                section_id,
                station_id,
                ",".join(sorted(set(roles))),
                valid_from.isoformat(),
                valid_to.isoformat(),
                supersedes_id,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "notice.create",
            "notice",
            notice_id,
            {
                "code": code,
                "category": category,
                "severity": severity,
            },
        )
        return _view(store, get_notice(store, notice_id), on=valid_from)


def issue_notice(
    store: Store,
    actor: str | None,
    *,
    notice_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        notice = get_notice(store, notice_ref)
        if notice["status"] != "draft":
            raise ConflictError(
                f"notice {notice['code']} is {notice['status']};"
                " only a draft can be issued"
            )
        if on.isoformat() > str(notice["valid_to"]):
            raise ValidationError(
                f"notice {notice['code']} was valid to"
                f" {notice['valid_to']}; issuing it on {on.isoformat()}"
                " helps nobody"
            )
        store.execute(
            "UPDATE operating_notices SET status = 'issued',"
            " issued_on = ?, issued_by = ? WHERE id = ?",
            (on.isoformat(), actor, notice["id"]),
        )
        superseded = None
        if notice["supersedes_id"] is not None:
            old = get_notice(store, int(notice["supersedes_id"]))
            if old["status"] == "issued":
                store.execute(
                    "UPDATE operating_notices SET status = 'withdrawn',"
                    " withdrawn_on = ?, withdraw_reason = ? WHERE id = ?",
                    (on.isoformat(), f"superseded by {notice['code']}", old["id"]),
                )
                superseded = old["code"]
                store.audit(
                    actor,
                    "notice.withdraw",
                    "notice",
                    int(old["id"]),
                    {
                        "code": old["code"],
                        "reason": f"superseded by {notice['code']}",
                    },
                )
        store.audit(
            actor,
            "notice.issue",
            "notice",
            int(notice["id"]),
            {
                "code": notice["code"],
                "superseded": superseded,
            },
        )
        view = _view(store, get_notice(store, int(notice["id"])), on=on)
        view["superseded"] = superseded
        return view


def withdraw_notice(
    store: Store,
    actor: str | None,
    *,
    notice_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="withdrawal reason")
    with store.write():
        notice = get_notice(store, notice_ref)
        if notice["status"] not in ("draft", "issued"):
            raise ConflictError(
                f"notice {notice['code']} is {notice['status']};"
                " it cannot be withdrawn"
            )
        store.execute(
            "UPDATE operating_notices SET status = 'withdrawn',"
            " withdrawn_on = ?, withdraw_reason = ? WHERE id = ?",
            (on.isoformat(), reason, notice["id"]),
        )
        store.audit(
            actor,
            "notice.withdraw",
            "notice",
            int(notice["id"]),
            {
                "code": notice["code"],
                "reason": reason,
            },
        )
        return _view(store, get_notice(store, int(notice["id"])), on=on)


def acknowledge_notice(
    store: Store,
    actor: str | None,
    *,
    notice_ref: str | int,
    person_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        notice = get_notice(store, notice_ref)
        person = get_person(store, person_ref)
        if notice["status"] != "issued":
            raise ConflictError(
                f"notice {notice['code']} is {notice['status']};"
                " only an issued notice is acknowledged"
            )
        if not str(notice["valid_from"]) <= on.isoformat() <= str(notice["valid_to"]):
            raise ConflictError(
                f"notice {notice['code']} is valid"
                f" {notice['valid_from']} to {notice['valid_to']};"
                f" {on.isoformat()} is outside it"
            )
        if person["status"] != "active":
            raise ConflictError(
                f"{person['name']} is {person['status']};"
                " acknowledgements come from active crew"
            )
        if not _applies_to_person(store, notice, person, on):
            raise ValidationError(
                f"notice {notice['code']} applies to"
                f" {', '.join(_roles_of(notice))}; {person['name']}"
                " holds none of those competencies in date"
            )
        if int(person["id"]) in _acknowledged_ids(store, int(notice["id"])):
            raise ConflictError(
                f"{person['name']} has already acknowledged" f" {notice['code']}"
            )
        store.execute(
            "INSERT INTO notice_acknowledgements (notice_id, person_id,"
            " acknowledged_on, created_at) VALUES (?, ?, ?, ?)",
            (notice["id"], person["id"], on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "notice.acknowledge",
            "notice",
            int(notice["id"]),
            {
                "code": notice["code"],
                "person": person["code"],
            },
        )
        view = _view(store, get_notice(store, int(notice["id"])), on=on)
        view["acknowledged_by"] = person["code"]
        return view


def show_notice(
    store: Store, notice_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    notice = get_notice(store, notice_ref)
    view = _view(store, notice, on=on)
    acks = store.all(
        "SELECT p.code, p.name, a.acknowledged_on"
        " FROM notice_acknowledgements a"
        " JOIN people p ON p.id = a.person_id"
        " WHERE a.notice_id = ? ORDER BY a.acknowledged_on, p.code",
        (notice["id"],),
    )
    acked_ids = _acknowledged_ids(store, int(notice["id"]))
    view["acknowledgements"] = [
        {"person": a["code"], "name": a["name"], "on": a["acknowledged_on"]}
        for a in acks
    ]
    view["outstanding_people"] = (
        [
            {"person": p["code"], "name": p["name"]}
            for p in _audience(store, notice, on)
            if int(p["id"]) not in acked_ids
        ]
        if notice["status"] == "issued"
        else []
    )
    return view


def list_notices(
    store: Store,
    *,
    status: str | None = None,
    live_on: date | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    rows = store.all("SELECT * FROM operating_notices ORDER BY valid_from, id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    if live_on is not None:
        rows = [
            r
            for r in rows
            if r["status"] == "issued"
            and str(r["valid_from"]) <= live_on.isoformat() <= str(r["valid_to"])
        ]
    return [_view(store, r, on=on) for r in rows]


def outstanding_for_person(
    store: Store, person_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    person = get_person(store, person_ref)
    rows = store.all(
        "SELECT * FROM operating_notices WHERE status = 'issued'"
        " AND valid_from <= ? AND valid_to >= ? ORDER BY id",
        (on.isoformat(), on.isoformat()),
    )
    outstanding = []
    for notice in rows:
        if not _applies_to_person(store, notice, person, on):
            continue
        if int(person["id"]) in _acknowledged_ids(store, int(notice["id"])):
            continue
        outstanding.append(_view(store, notice, on=on))
    return {
        "person": person["code"],
        "name": person["name"],
        "on": on.isoformat(),
        "outstanding": outstanding,
        "count": len(outstanding),
    }


def service_readiness(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Rostered crew vs live notices scoped to this train's route."""
    service = get_service(store, service_ref, on=on)
    service_day = date.fromisoformat(str(service["service_date"]))
    sections = sections_between(
        store, int(service["from_station_id"]), int(service["to_station_id"])
    )
    section_ids = {int(s["id"]) for s in sections}
    notices = store.all(
        "SELECT * FROM operating_notices WHERE status = 'issued'"
        " AND valid_from <= ? AND valid_to >= ?"
        " AND severity IN ('important', 'safety_critical') ORDER BY id",
        (service_day.isoformat(), service_day.isoformat()),
    )
    relevant = [
        n
        for n in notices
        if n["section_id"] is None or int(n["section_id"]) in section_ids
    ]
    crew_rows = store.all(
        "SELECT ra.role, p.* FROM roster_assignments ra"
        " JOIN people p ON p.id = ra.person_id"
        " WHERE ra.service_id = ? AND ra.status IN ('assigned', 'confirmed')"
        " ORDER BY ra.role, p.code",
        (service["id"],),
    )
    problems: list[dict[str, Any]] = []
    for member in crew_rows:
        for notice in relevant:
            wanted = _roles_of(notice)
            if wanted and member["role"] not in wanted:
                continue
            if int(member["id"]) in _acknowledged_ids(store, int(notice["id"])):
                continue
            problems.append(
                {
                    "person": member["code"],
                    "name": member["name"],
                    "role": member["role"],
                    "notice": notice["code"],
                    "severity": notice["severity"],
                    "title": notice["title"],
                }
            )
    return {
        "service": service["code"],
        "service_date": service["service_date"],
        "sections": [s["code"] for s in sections],
        "crew": len(crew_rows),
        "notices_checked": len(relevant),
        "ready": not problems,
        "problems": problems,
    }


def expire_notices(
    store: Store, actor: str | None, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        rows = store.all(
            "SELECT * FROM operating_notices WHERE status = 'issued'"
            " AND valid_to < ? ORDER BY id",
            (on.isoformat(),),
        )
        for row in rows:
            store.execute(
                "UPDATE operating_notices SET status = 'expired'" " WHERE id = ?",
                (row["id"],),
            )
            store.audit(
                actor,
                "notice.expire",
                "notice",
                int(row["id"]),
                {
                    "code": row["code"],
                },
            )
        return {
            "on": on.isoformat(),
            "expired": [r["code"] for r in rows],
            "count": len(rows),
        }


def notice_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM operating_notices WHERE valid_from BETWEEN ? AND ?"
        " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_category: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    ack_days: list[int] = []
    total_acks = 0
    for row in rows:
        for bucket, key in (
            (by_category, "category"),
            (by_severity, "severity"),
            (by_status, "status"),
        ):
            bucket[str(row[key])] = bucket.get(str(row[key]), 0) + 1
        acks = store.all(
            "SELECT acknowledged_on FROM notice_acknowledgements"
            " WHERE notice_id = ?",
            (row["id"],),
        )
        total_acks += len(acks)
        if row["issued_on"]:
            issued = date.fromisoformat(str(row["issued_on"]))
            ack_days.extend(
                (date.fromisoformat(str(a["acknowledged_on"])) - issued).days
                for a in acks
            )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "notices": len(rows),
        "by_category": by_category,
        "by_severity": by_severity,
        "by_status": by_status,
        "acknowledgements": total_acks,
        "average_ack_days": (
            round(sum(ack_days) / len(ack_days), 2) if ack_days else None
        ),
    }
