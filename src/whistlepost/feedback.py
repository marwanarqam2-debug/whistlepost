"""Passenger feedback and complaints: every letter answered in time.

A case hangs off whatever it is about -- a booking (whose service it
inherits), a service, a station, a recorded incident -- so a complaint
about a train can be traced to that train, and a complaint about a
journey that has not happened yet is refused for the categories that
only make sense after travel.  Complaints carry a service promise:
acknowledge within five days (two when severity is high) and resolve
within twenty-eight (seven when high); a safety complaint is high
severity by definition, never by the reporter's optimism.  Compliments
and suggestions are logged on the same register with gentler clocks so
the report can weigh praise against complaint by category.

Resolving may offer goodwill money, capped at what the booking cost
(or a flat ceiling with no booking) and never for a compliment.
A resolved case the reporter disputes reopens inside twenty-eight
days; closing records their satisfaction when they give it.  The
overdue list is the office chase list, and the report measures the
promise: acknowledgement and resolution times, on-time share,
goodwill paid and satisfaction.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_booking
from .trains import get_service
from .values import format_money, require_int_range, require_text

KINDS = ("complaint", "compliment", "suggestion")
CATEGORIES = (
    "punctuality",
    "cleanliness",
    "staff",
    "fares",
    "catering",
    "accessibility",
    "safety",
    "facilities",
    "booking",
    "other",
)
SEVERITIES = ("low", "normal", "high")
CHANNELS = ("email", "phone", "in_person", "letter", "social")
STATUSES = ("new", "acknowledged", "investigating", "resolved", "closed")
GOODWILL_METHODS = ("cash", "card", "bank", "voucher")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "new": ("acknowledged",),
    "acknowledged": ("investigating", "resolved"),
    "investigating": ("resolved",),
    "resolved": ("closed", "investigating"),
    "closed": ("investigating",),
}
OPEN_STATUSES = ("new", "acknowledged", "investigating")
# Categories that describe the journey itself; they cannot be
# complained about before the train has run.
_AFTER_TRAVEL = ("punctuality", "cleanliness", "staff", "catering", "safety")
ACK_DAYS = {"high": 2, "normal": 5, "low": 5}
RESOLVE_DAYS = {"high": 7, "normal": 28, "low": 28}
GENTLE_RESOLVE_DAYS = 60
GOODWILL_CEILING_CENTS = 5000
REOPEN_DAYS = 28


def _dues(kind: str, severity: str, received: date) -> tuple[date, date]:
    ack = received + timedelta(days=ACK_DAYS[severity])
    days = RESOLVE_DAYS[severity] if kind == "complaint" else GENTLE_RESOLVE_DAYS
    return ack, received + timedelta(days=days)


def get_case(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "feedback_cases",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such feedback case: {ref!r}")
    return row


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "category": row["category"],
        "severity": row["severity"],
        "channel": row["channel"],
        "reporter": row["reporter_name"],
        "contact": row["contact"] or None,
        "subject": row["subject"],
        "details": row["details"],
        "status": row["status"],
        "received_on": row["received_on"],
        "acknowledge_due": row["ack_due"],
        "resolve_due": row["resolve_due"],
        "acknowledged_on": row["acknowledged_on"],
        "resolved_on": row["resolved_on"],
        "resolution": row["resolution"] or None,
        "goodwill_cents": row["goodwill_cents"],
        "goodwill": format_money(int(row["goodwill_cents"])),
        "goodwill_method": row["goodwill_method"] or None,
        "satisfaction": row["satisfaction"],
        "reopen_count": row["reopen_count"],
        "booking": None,
        "service": None,
        "station": None,
        "incident": None,
        "owner": None,
    }
    if row["booking_id"] is not None:
        view["booking"] = get_booking(store, int(row["booking_id"]))["reference"]
    if row["service_id"] is not None:
        view["service"] = get_service(store, int(row["service_id"]))["code"]
    if row["station_id"] is not None:
        view["station"] = get_station(store, int(row["station_id"]))["code"]
    if row["incident_id"] is not None:
        incident = store.one(
            "SELECT code FROM incidents WHERE id = ?", (row["incident_id"],)
        )
        view["incident"] = incident["code"] if incident else None
    if row["owner_person_id"] is not None:
        view["owner"] = get_person(store, int(row["owner_person_id"]))["code"]
    if row["acknowledged_on"] is not None:
        view["acknowledged_late"] = row["acknowledged_on"] > row["ack_due"]
    if row["resolved_on"] is not None:
        view["resolved_late"] = row["resolved_on"] > row["resolve_due"]
    return view


def record_feedback(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    category: str,
    reporter_name: str,
    subject: str,
    details: str,
    severity: str = "normal",
    channel: str = "email",
    contact: str = "",
    booking_ref: str | int | None = None,
    service_ref: str | int | None = None,
    station_ref: str | int | None = None,
    incident_ref: str | int | None = None,
    received_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    received = received_on or date.today()
    if kind not in KINDS:
        raise ValidationError(f"unknown feedback kind: {kind!r}")
    if category not in CATEGORIES:
        raise ValidationError(f"unknown feedback category: {category!r}")
    if severity not in SEVERITIES:
        raise ValidationError(f"unknown severity: {severity!r}")
    if channel not in CHANNELS:
        raise ValidationError(f"unknown channel: {channel!r}")
    if kind == "compliment" and severity != "low":
        raise ValidationError("a compliment is low severity by definition")
    if kind == "suggestion" and severity == "high":
        raise ValidationError("a suggestion cannot be high severity")
    if kind == "complaint" and category == "safety":
        severity = "high"
    reporter_name = require_text(reporter_name, what="reporter name", max_len=120)
    subject = require_text(subject, what="subject", max_len=160)
    details = require_text(details, what="details", max_len=2000)
    contact = contact.strip()
    if kind == "complaint" and not contact:
        raise ValidationError(
            "a complaint needs a contact so the railway can answer it"
        )
    with store.write():
        booking = get_booking(store, booking_ref) if booking_ref else None
        service = get_service(store, service_ref) if service_ref else None
        if booking is not None:
            booked_service = get_service(store, int(booking["service_id"]))
            if service is not None and int(service["id"]) != int(booked_service["id"]):
                raise ValidationError(
                    f"booking {booking['reference']} travelled on"
                    f" {booked_service['code']}, not {service['code']}"
                )
            service = booked_service
        station = get_station(store, station_ref) if station_ref else None
        incident = None
        if incident_ref:
            incident = lookup_code_or_id(
                store,
                "incidents",
                "code",
                incident_ref,
                normalize=lambda v: v.strip().upper(),
            )
            if incident is None:
                raise NotFoundError(f"no such incident: {incident_ref!r}")
        if service is not None and station is not None:
            origin = get_station(store, int(service["from_station_id"]))
            destination = get_station(store, int(service["to_station_id"]))
            low = min(int(origin["milepost_m"]), int(destination["milepost_m"]))
            high = max(int(origin["milepost_m"]), int(destination["milepost_m"]))
            if not low <= int(station["milepost_m"]) <= high:
                raise ValidationError(
                    f"{station['code']} is not on {service['code']}'s route"
                    f" ({origin['code']} to {destination['code']})"
                )
        if (
            kind == "complaint"
            and category in _AFTER_TRAVEL
            and service is not None
            and received < date.fromisoformat(service["service_date"])
        ):
            raise ValidationError(
                f"a {category} complaint about {service['code']} cannot"
                f" arrive before it runs on {service['service_date']}"
            )
        if booking is not None:
            duplicate = store.one(
                "SELECT code FROM feedback_cases WHERE booking_id = ?"
                " AND kind = ? AND category = ?"
                " AND status IN ('new', 'acknowledged', 'investigating')",
                (booking["id"], kind, category),
            )
            if duplicate is not None:
                raise ConflictError(
                    f"booking {booking['reference']} already has an open"
                    f" {category} {kind}: {duplicate['code']}"
                )
        ack_due, resolve_due = _dues(kind, severity, received)
        code = next_code(store, "feedback_cases", "FB")
        try:
            case_id = store.execute(
                "INSERT INTO feedback_cases (code, kind, category, severity,"
                " channel, reporter_name, contact, booking_id, service_id,"
                " station_id, incident_id, subject, details, received_on,"
                " ack_due, resolve_due, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    kind,
                    category,
                    severity,
                    channel,
                    reporter_name,
                    contact,
                    booking["id"] if booking else None,
                    service["id"] if service else None,
                    station["id"] if station else None,
                    incident["id"] if incident else None,
                    subject,
                    details,
                    received.isoformat(),
                    ack_due.isoformat(),
                    resolve_due.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(exc, f"feedback case {code} exists") from exc
        store.audit(
            actor,
            "feedback.record",
            "feedback_case",
            case_id,
            {"code": code, "kind": kind, "category": category},
        )
        return _view(store, get_case(store, case_id))


def list_cases(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for column, value, allowed in (
        ("status", status, STATUSES),
        ("kind", kind, KINDS),
        ("category", category, CATEGORIES),
    ):
        if value is not None:
            if value not in allowed:
                raise ValidationError(f"unknown {column}: {value!r}")
            clauses.append(f"{column} = ?")
            params.append(value)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM feedback_cases{where} ORDER BY received_on, id",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row) for row in rows]


def show_case(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_case(store, ref))


def _move(
    store: Store,
    actor: str,
    row: dict[str, Any],
    target: str,
    *,
    on: date,
    updates: dict[str, Any],
    action: str,
) -> dict[str, Any]:
    check_transition("feedback case", row["status"], target, _TRANSITIONS)
    if on < date.fromisoformat(row["received_on"]):
        raise ValidationError("a case cannot move before it was received")
    assignments = "".join(f", {column} = ?" for column in updates)
    store.execute(
        f"UPDATE feedback_cases SET status = ?{assignments} WHERE id = ?",  # noqa: S608
        (target, *updates.values(), row["id"]),
    )
    store.audit(actor, action, "feedback_case", int(row["id"]), {"code": row["code"]})
    return _view(store, get_case(store, int(row["id"])))


def assign_case(
    store: Store, actor: str | None, ref: str | int, *, person_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_case(store, ref)
        if row["status"] in ("resolved", "closed"):
            raise ConflictError(f"case {row['code']} is {row['status']}")
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']} and cannot own a case"
            )
        store.execute(
            "UPDATE feedback_cases SET owner_person_id = ? WHERE id = ?",
            (person["id"], row["id"]),
        )
        store.audit(
            actor,
            "feedback.assign",
            "feedback_case",
            int(row["id"]),
            {"code": row["code"], "owner": person["code"]},
        )
        return _view(store, get_case(store, int(row["id"])))


def acknowledge_case(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_case(store, ref)
        return _move(
            store,
            actor,
            row,
            "acknowledged",
            on=on,
            updates={"acknowledged_on": on.isoformat()},
            action="feedback.acknowledge",
        )


def investigate_case(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_case(store, ref)
        if row["status"] == "acknowledged" and row["owner_person_id"] is None:
            raise ConflictError(
                f"case {row['code']} needs an owner before investigation"
            )
        return _move(
            store,
            actor,
            row,
            "investigating",
            on=on,
            updates={},
            action="feedback.investigate",
        )


def resolve_case(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    resolution: str,
    goodwill_cents: int = 0,
    goodwill_method: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    resolution = require_text(resolution, what="resolution", max_len=2000)
    require_int_range(
        goodwill_cents, what="goodwill", low=0, high=GOODWILL_CEILING_CENTS * 20
    )
    if goodwill_cents and goodwill_method not in GOODWILL_METHODS:
        raise ValidationError("goodwill needs a payment method")
    if not goodwill_cents and goodwill_method:
        raise ValidationError("a goodwill method without goodwill money")
    with store.write():
        row = get_case(store, ref)
        if goodwill_cents and row["kind"] != "complaint":
            raise ValidationError(f"goodwill is not paid on a {row['kind']}")
        if (
            goodwill_cents
            and row["category"] == "safety"
            and row["status"] != "investigating"
        ):
            raise ConflictError(
                "a safety complaint is investigated before goodwill is offered"
            )
        ceiling = GOODWILL_CEILING_CENTS
        if row["booking_id"] is not None:
            booking = get_booking(store, int(row["booking_id"]))
            ceiling = int(booking["total_cents"]) - int(booking["refund_cents"])
        if goodwill_cents > ceiling:
            raise ValidationError(
                f"goodwill {format_money(goodwill_cents)} exceeds the"
                f" {format_money(ceiling)} ceiling for case {row['code']}"
            )
        return _move(
            store,
            actor,
            row,
            "resolved",
            on=on,
            updates={
                "resolved_on": on.isoformat(),
                "resolution": resolution,
                "goodwill_cents": goodwill_cents,
                "goodwill_method": goodwill_method,
            },
            action="feedback.resolve",
        )


def close_case(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    satisfaction: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if satisfaction is not None:
        require_int_range(satisfaction, what="satisfaction", low=1, high=5)
    with store.write():
        row = get_case(store, ref)
        return _move(
            store,
            actor,
            row,
            "closed",
            on=on,
            updates={"satisfaction": satisfaction},
            action="feedback.close",
        )


def reopen_case(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="reopen reason", max_len=500)
    with store.write():
        row = get_case(store, ref)
        if row["resolved_on"] is not None:
            resolved = date.fromisoformat(row["resolved_on"])
            if on > resolved + timedelta(days=REOPEN_DAYS):
                raise ConflictError(
                    f"case {row['code']} resolved on {row['resolved_on']};"
                    f" reopening closes {REOPEN_DAYS} days later --"
                    " record a new case"
                )
        view = _move(
            store,
            actor,
            row,
            "investigating",
            on=on,
            updates={
                "resolved_on": None,
                "resolution": "",
                "goodwill_cents": 0,
                "goodwill_method": "",
                "satisfaction": None,
                "reopen_count": int(row["reopen_count"]) + 1,
                "resolve_due": (
                    on + timedelta(days=RESOLVE_DAYS[row["severity"]])
                ).isoformat(),
            },
            action="feedback.reopen",
        )
        store.audit(
            actor,
            "feedback.reopen_reason",
            "feedback_case",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return view


def escalate_case(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    severity: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if severity not in SEVERITIES:
        raise ValidationError(f"unknown severity: {severity!r}")
    with store.write():
        row = get_case(store, ref)
        if row["status"] in ("resolved", "closed"):
            raise ConflictError(f"case {row['code']} is {row['status']}")
        if SEVERITIES.index(severity) <= SEVERITIES.index(row["severity"]):
            raise ValidationError(
                f"escalation raises severity; {row['code']} is already"
                f" {row['severity']}"
            )
        if row["kind"] != "complaint":
            raise ValidationError(f"a {row['kind']} does not escalate")
        received = date.fromisoformat(row["received_on"])
        ack_due, resolve_due = _dues(row["kind"], severity, received)
        store.execute(
            "UPDATE feedback_cases SET severity = ?, ack_due = ?,"
            " resolve_due = ? WHERE id = ?",
            (severity, ack_due.isoformat(), resolve_due.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "feedback.escalate",
            "feedback_case",
            int(row["id"]),
            {"code": row["code"], "severity": severity, "on": on.isoformat()},
        )
        return _view(store, get_case(store, int(row["id"])))


def overdue_cases(store: Store, *, on: date) -> dict[str, Any]:
    rows = store.all(
        "SELECT * FROM feedback_cases WHERE status IN"
        " ('new', 'acknowledged', 'investigating')"
        " AND (ack_due < ? OR resolve_due < ?)"
        " ORDER BY resolve_due, id",
        (on.isoformat(), on.isoformat()),
    )
    overdue: list[dict[str, Any]] = []
    for row in rows:
        view = _view(store, row)
        view["acknowledgement_overdue"] = (
            row["status"] == "new" and row["ack_due"] < on.isoformat()
        )
        view["resolution_overdue"] = row["resolve_due"] < on.isoformat()
        overdue.append(view)
    return {"on": on.isoformat(), "overdue": overdue, "count": len(overdue)}


def feedback_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM feedback_cases WHERE received_on BETWEEN ? AND ?"
        " ORDER BY received_on, id",
        (from_date.isoformat(), to_date.isoformat()),
    )

    def tally(column: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in rows:
            counts[row[column]] = counts.get(row[column], 0) + 1
        return dict(sorted(counts.items()))

    ack_days = [
        (
            date.fromisoformat(row["acknowledged_on"])
            - date.fromisoformat(row["received_on"])
        ).days
        for row in rows
        if row["acknowledged_on"] is not None
    ]
    ack_on_time = sum(
        1
        for row in rows
        if row["acknowledged_on"] is not None
        and row["acknowledged_on"] <= row["ack_due"]
    )
    resolve_days = [
        (
            date.fromisoformat(row["resolved_on"])
            - date.fromisoformat(row["received_on"])
        ).days
        for row in rows
        if row["resolved_on"] is not None
    ]
    satisfactions = [
        int(row["satisfaction"]) for row in rows if row["satisfaction"] is not None
    ]
    complaints = [row for row in rows if row["kind"] == "complaint"]
    compliments = [row for row in rows if row["kind"] == "compliment"]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "cases": len(rows),
        "by_kind": tally("kind"),
        "by_category": tally("category"),
        "by_status": tally("status"),
        "open": sum(1 for row in rows if row["status"] in OPEN_STATUSES),
        "complaints_per_compliment": (
            round(len(complaints) / len(compliments), 2) if compliments else None
        ),
        "acknowledged": len(ack_days),
        "acknowledged_on_time": ack_on_time,
        "average_acknowledge_days": (
            round(sum(ack_days) / len(ack_days), 2) if ack_days else None
        ),
        "resolved": len(resolve_days),
        "average_resolve_days": (
            round(sum(resolve_days) / len(resolve_days), 2) if resolve_days else None
        ),
        "goodwill_cents": sum(int(row["goodwill_cents"]) for row in rows),
        "goodwill": format_money(sum(int(row["goodwill_cents"]) for row in rows)),
        "reopened": sum(int(row["reopen_count"]) for row in rows),
        "average_satisfaction": (
            round(sum(satisfactions) / len(satisfactions), 2) if satisfactions else None
        ),
    }
