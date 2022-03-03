"""Incidents and near misses: report, investigate, act, close.

Every occurrence worth learning from is recorded with where it
happened (station, section, service, stock) and who was involved.
Some kinds can never be minor — a derailment is at least major — and
serious or listed kinds are notifiable to the regulator: the flag is
fixed at report time and a notifiable incident cannot close until
the notification is recorded. Investigation raises owned actions
with due dates; an incident with open actions cannot close, and
major or serious incidents need a root cause. Where stock is
implicated, a defect can be raised straight from the incident, so a
serious finding grounds the locomotive through the usual rules.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from . import maintenance
from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import format_time, normalize_code, require_int_range, require_text

INCIDENT_KINDS = (
    "derailment",
    "collision",
    "spad",
    "near_miss",
    "level_crossing",
    "trespass",
    "passenger_injury",
    "staff_injury",
    "fire",
    "infrastructure_failure",
    "other",
)
SEVERITIES = ("minor", "major", "serious")
_SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}
# Kinds that can never be filed below this severity.
_MINIMUM_SEVERITY = {
    "derailment": "major",
    "collision": "major",
    "spad": "major",
    "passenger_injury": "major",
    "fire": "major",
}
# Kinds the regulator must hear about whatever the severity.
_NOTIFIABLE_KINDS = frozenset(
    ("derailment", "collision", "spad", "level_crossing", "passenger_injury")
)
PERSON_ROLES = (
    "driver",
    "fireman",
    "guard",
    "signalman",
    "shunter",
    "witness",
    "injured",
    "reporter",
)
INCIDENT_STATUSES = ("reported", "investigating", "actions_pending", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "closed"),
    "investigating": ("actions_pending", "closed"),
    "actions_pending": ("closed",),
    "closed": (),
}
_DEFECT_SEVERITY = {"minor": "minor", "major": "major", "serious": "safety"}


def is_notifiable(kind: str, severity: str) -> bool:
    return severity == "serious" or kind in _NOTIFIABLE_KINDS


def get_incident(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "incidents", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such incident: {ref!r}")
    return row


def _incident_view(
    store: Store, row: dict[str, Any], *, detail: bool = False
) -> dict[str, Any]:
    open_actions = store.one(
        "SELECT COUNT(*) AS n FROM incident_actions"
        " WHERE incident_id = ? AND status = 'open'",
        (row["id"],),
    )
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "severity": row["severity"],
        "occurred_on": row["occurred_on"],
        "occurred_at": (
            format_time(row["occurred_min"])
            if row["occurred_min"] is not None
            else None
        ),
        "title": row["title"],
        "status": row["status"],
        "notifiable": bool(row["notifiable"]),
        "notified_on": row["notified_on"],
        "open_actions": int(open_actions["n"]) if open_actions else 0,
    }
    if row["station_id"] is not None:
        view["station"] = get_station(store, row["station_id"])["code"]
    if row["section_id"] is not None:
        view["section"] = get_section(store, row["section_id"])["code"]
    if row["service_id"] is not None:
        service = get_service(store, row["service_id"])
        view["service"] = f"{service['code']} {service['service_date']}"
    if row["locomotive_id"] is not None:
        view["locomotive"] = get_locomotive(store, row["locomotive_id"])["number"]
    if row["vehicle_id"] is not None:
        view["vehicle"] = get_vehicle(store, row["vehicle_id"])["number"]
    if detail:
        view["description"] = row["description"]
        view["immediate_action"] = row["immediate_action"]
        view["root_cause"] = row["root_cause"]
        view["closed_on"] = row["closed_on"]
        view["people"] = [
            {
                "person": get_person(store, link["person_id"])["code"],
                "name": get_person(store, link["person_id"])["name"],
                "role": link["role"],
                "note": link["note"],
            }
            for link in store.all(
                "SELECT * FROM incident_people WHERE incident_id = ?"
                " ORDER BY role, person_id",
                (row["id"],),
            )
        ]
        view["actions"] = [
            _action_view(store, action)
            for action in store.all(
                "SELECT * FROM incident_actions WHERE incident_id = ?"
                " ORDER BY due_on, id",
                (row["id"],),
            )
        ]
    return view


def _action_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "incident": get_incident(store, row["incident_id"])["code"],
        "title": row["title"],
        "owner": (
            get_person(store, row["owner_person_id"])["code"]
            if row["owner_person_id"] is not None
            else None
        ),
        "due_on": row["due_on"],
        "status": row["status"],
        "completed_on": row["completed_on"],
        "completion": row["completion"],
    }


def report_incident(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    severity: str,
    occurred_on: date,
    title: str,
    occurred_min: int | None = None,
    station: str | int | None = None,
    section: str | int | None = None,
    service: str | int | None = None,
    service_date: date | None = None,
    locomotive: str | int | None = None,
    vehicle: str | int | None = None,
    reported_by: str | int | None = None,
    description: str = "",
    immediate_action: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in INCIDENT_KINDS:
        raise ValidationError(f"kind must be one of {INCIDENT_KINDS}: {kind!r}")
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {SEVERITIES}: {severity!r}")
    minimum = _MINIMUM_SEVERITY.get(kind)
    if minimum and _SEVERITY_RANK[severity] < _SEVERITY_RANK[minimum]:
        raise ValidationError(
            f"a {kind.replace('_', ' ')} is at least {minimum}, not {severity}"
        )
    title = require_text(title, what="incident title", max_len=200)
    if occurred_min is not None:
        require_int_range(occurred_min, what="occurred minute", low=0, high=1439)
    description = description.strip()
    immediate_action = immediate_action.strip()
    if len(description) > 2000 or len(immediate_action) > 2000:
        raise ValidationError("description/action is longer than 2000 characters")
    on = on or date.today()
    if occurred_on > on:
        raise ValidationError(
            f"incident date {occurred_on.isoformat()} is in the future"
        )
    with store.write():
        station_id = get_station(store, station)["id"] if station else None
        section_id = get_section(store, section)["id"] if section else None
        service_id = None
        if service is not None:
            service_id = get_service(store, service, on=service_date)["id"]
        locomotive_id = get_locomotive(store, locomotive)["id"] if locomotive else None
        vehicle_id = get_vehicle(store, vehicle)["id"] if vehicle else None
        reporter_id = get_person(store, reported_by)["id"] if reported_by else None
        code = next_code(store, "incidents", "INC")
        notifiable = is_notifiable(kind, severity)
        incident_id = store.execute(
            "INSERT INTO incidents (code, kind, severity, occurred_on,"
            " occurred_min, station_id, section_id, service_id, locomotive_id,"
            " vehicle_id, reported_by_person_id, title, description,"
            " immediate_action, notifiable, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                severity,
                occurred_on.isoformat(),
                occurred_min,
                station_id,
                section_id,
                service_id,
                locomotive_id,
                vehicle_id,
                reporter_id,
                title,
                description,
                immediate_action,
                int(notifiable),
                now_iso(),
            ),
        )
        if reporter_id is not None:
            store.execute(
                "INSERT INTO incident_people (incident_id, person_id, role)"
                " VALUES (?, ?, 'reporter')",
                (incident_id, reporter_id),
            )
        store.audit(
            actor,
            "incident.report",
            "incident",
            incident_id,
            {
                "code": code,
                "kind": kind,
                "severity": severity,
                "notifiable": notifiable,
            },
        )
        return _incident_view(store, get_incident(store, incident_id), detail=True)


def notify_regulator(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        incident = get_incident(store, ref)
        if not incident["notifiable"]:
            raise ConflictError(f"incident {incident['code']} is not notifiable")
        if incident["notified_on"] is not None:
            raise ConflictError(
                f"incident {incident['code']} was already notified on"
                f" {incident['notified_on']}"
            )
        if incident["status"] == "closed":
            raise ConflictError(f"incident {incident['code']} is closed")
        if on.isoformat() < incident["occurred_on"]:
            raise ValidationError("notification cannot predate the incident")
        store.execute(
            "UPDATE incidents SET notified_on = ? WHERE id = ?",
            (on.isoformat(), incident["id"]),
        )
        store.audit(
            actor,
            "incident.notify",
            "incident",
            incident["id"],
            {"notified_on": on.isoformat()},
        )
        return _incident_view(store, get_incident(store, incident["id"]))


def set_incident_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    """Move to investigating/actions_pending; closing has its own guards."""
    actor = require_actor(actor)
    if status == "closed":
        raise ValidationError("use close to close an incident (guards apply)")
    with store.write():
        incident = get_incident(store, ref)
        check_transition("incident", incident["status"], status, _TRANSITIONS)
        store.execute(
            "UPDATE incidents SET status = ? WHERE id = ?",
            (status, incident["id"]),
        )
        store.audit(
            actor,
            "incident.status",
            "incident",
            incident["id"],
            {"from": incident["status"], "to": status},
        )
        return _incident_view(store, get_incident(store, incident["id"]))


def close_incident(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    root_cause: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    root_cause = root_cause.strip()
    if len(root_cause) > 2000:
        raise ValidationError("root cause is longer than 2000 characters")
    with store.write():
        incident = get_incident(store, ref)
        check_transition("incident", incident["status"], "closed", _TRANSITIONS)
        if incident["notifiable"] and incident["notified_on"] is None:
            raise ConflictError(
                f"incident {incident['code']} is notifiable and has not"
                " been notified to the regulator"
            )
        open_actions = store.one(
            "SELECT COUNT(*) AS n FROM incident_actions"
            " WHERE incident_id = ? AND status = 'open'",
            (incident["id"],),
        )
        if open_actions and int(open_actions["n"]):
            raise ConflictError(
                f"incident {incident['code']} still has"
                f" {open_actions['n']} open action(s)"
            )
        cause = root_cause or incident["root_cause"]
        if incident["severity"] in ("major", "serious") and not cause:
            raise ValidationError(
                f"a {incident['severity']} incident needs a root cause to close"
            )
        if on.isoformat() < incident["occurred_on"]:
            raise ValidationError("closure cannot predate the incident")
        store.execute(
            "UPDATE incidents SET status = 'closed', closed_on = ?,"
            " root_cause = ? WHERE id = ?",
            (on.isoformat(), cause, incident["id"]),
        )
        store.audit(
            actor,
            "incident.close",
            "incident",
            incident["id"],
            {"closed_on": on.isoformat()},
        )
        return _incident_view(store, get_incident(store, incident["id"]), detail=True)


def add_incident_person(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    person: str | int,
    role: str,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if role not in PERSON_ROLES:
        raise ValidationError(f"role must be one of {PERSON_ROLES}: {role!r}")
    note = note.strip()
    if len(note) > 500:
        raise ValidationError("note is longer than 500 characters")
    with store.write():
        incident = get_incident(store, ref)
        if incident["status"] == "closed":
            raise ConflictError(f"incident {incident['code']} is closed")
        person_row = get_person(store, person)
        existing = store.one(
            "SELECT 1 AS x FROM incident_people WHERE incident_id = ?"
            " AND person_id = ? AND role = ?",
            (incident["id"], person_row["id"], role),
        )
        if existing is not None:
            raise ConflictError(
                f"{person_row['code']} is already recorded as {role}"
                f" on {incident['code']}"
            )
        store.execute(
            "INSERT INTO incident_people (incident_id, person_id, role, note)"
            " VALUES (?, ?, ?, ?)",
            (incident["id"], person_row["id"], role, note),
        )
        store.audit(
            actor,
            "incident.person_add",
            "incident",
            incident["id"],
            {"person": person_row["code"], "role": role},
        )
        return _incident_view(store, get_incident(store, incident["id"]), detail=True)


def add_action(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    title: str,
    due_on: date,
    owner: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="action title", max_len=200)
    with store.write():
        incident = get_incident(store, ref)
        if incident["status"] == "closed":
            raise ConflictError(f"incident {incident['code']} is closed")
        if due_on.isoformat() < incident["occurred_on"]:
            raise ValidationError("action cannot be due before the incident")
        owner_id = get_person(store, owner)["id"] if owner else None
        action_id = store.execute(
            "INSERT INTO incident_actions (incident_id, title, owner_person_id,"
            " due_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (incident["id"], title, owner_id, due_on.isoformat(), now_iso()),
        )
        # An investigating incident with actions is actions_pending.
        if incident["status"] == "investigating":
            store.execute(
                "UPDATE incidents SET status = 'actions_pending' WHERE id = ?",
                (incident["id"],),
            )
        store.audit(
            actor,
            "incident.action_add",
            "incident",
            incident["id"],
            {"action": action_id, "due_on": due_on.isoformat()},
        )
        row = store.one("SELECT * FROM incident_actions WHERE id = ?", (action_id,))
        if row is None:  # pragma: no cover - just inserted
            raise NotFoundError(f"no such incident action: {action_id!r}")
        return _action_view(store, row)


def complete_action(
    store: Store,
    actor: str | None,
    action_id: int,
    *,
    completion: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    completion = completion.strip()
    if len(completion) > 500:
        raise ValidationError("completion note is longer than 500 characters")
    with store.write():
        row = store.one("SELECT * FROM incident_actions WHERE id = ?", (action_id,))
        if row is None:
            raise NotFoundError(f"no such incident action: {action_id!r}")
        if row["status"] == "done":
            raise ConflictError(f"action {action_id} is already done")
        store.execute(
            "UPDATE incident_actions SET status = 'done', completed_on = ?,"
            " completion = ? WHERE id = ?",
            (on.isoformat(), completion, action_id),
        )
        store.audit(
            actor,
            "incident.action_done",
            "incident",
            row["incident_id"],
            {"action": action_id},
        )
        updated = store.one("SELECT * FROM incident_actions WHERE id = ?", (action_id,))
        if updated is None:  # pragma: no cover - just updated
            raise NotFoundError(f"no such incident action: {action_id!r}")
        return _action_view(store, updated)


def list_actions(
    store: Store, *, overdue_only: bool = False, on: date | None = None
) -> list[dict[str, Any]]:
    on = on or date.today()
    sql = "SELECT * FROM incident_actions WHERE status = 'open'"
    params: list[Any] = []
    if overdue_only:
        sql += " AND due_on < ?"
        params.append(on.isoformat())
    sql += " ORDER BY due_on, id"
    return [_action_view(store, r) for r in store.all(sql, tuple(params))]


def raise_defect(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    title: str | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Raise a maintenance defect on the stock this incident implicates."""
    actor = require_actor(actor)
    with store.write():
        incident = get_incident(store, ref)
        if incident["status"] == "closed":
            raise ConflictError(f"incident {incident['code']} is closed")
        if incident["locomotive_id"] is None and incident["vehicle_id"] is None:
            raise ValidationError(
                f"incident {incident['code']} names no locomotive or vehicle"
            )
        defect = maintenance.report_defect(
            store,
            actor,
            title=title or f"{incident['code']}: {incident['title']}",
            severity=_DEFECT_SEVERITY[incident["severity"]],
            locomotive=incident["locomotive_id"],
            vehicle=(
                None
                if incident["locomotive_id"] is not None
                else incident["vehicle_id"]
            ),
            reported_on=on,
        )
        store.audit(
            actor,
            "incident.defect_raise",
            "incident",
            incident["id"],
            {"defect": defect["id"]},
        )
        return {"incident": incident["code"], "defect": defect}


def list_incidents(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    severity: str | None = None,
    awaiting_notification: bool = False,
) -> list[dict[str, Any]]:
    if status is not None and status not in INCIDENT_STATUSES:
        raise ValidationError(f"unknown incident status: {status!r}")
    if kind is not None and kind not in INCIDENT_KINDS:
        raise ValidationError(f"unknown incident kind: {kind!r}")
    if severity is not None and severity not in SEVERITIES:
        raise ValidationError(f"unknown severity: {severity!r}")
    sql = "SELECT * FROM incidents WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if severity is not None:
        sql += " AND severity = ?"
        params.append(severity)
    if awaiting_notification:
        sql += " AND notifiable = 1 AND notified_on IS NULL AND status <> 'closed'"
    sql += " ORDER BY occurred_on, code"
    return [_incident_view(store, r) for r in store.all(sql, tuple(params))]


def show_incident(store: Store, ref: str | int) -> dict[str, Any]:
    return _incident_view(store, get_incident(store, ref), detail=True)


def incident_report(
    store: Store, *, from_date: date, to_date: date, on: date | None = None
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    on = on or date.today()
    rows = store.all(
        "SELECT * FROM incidents WHERE occurred_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_kind = {kind: 0 for kind in INCIDENT_KINDS}
    by_severity = {severity: 0 for severity in SEVERITIES}
    by_status = {status: 0 for status in INCIDENT_STATUSES}
    close_days: list[int] = []
    for row in rows:
        by_kind[row["kind"]] += 1
        by_severity[row["severity"]] += 1
        by_status[row["status"]] += 1
        if row["closed_on"]:
            close_days.append(
                (
                    date.fromisoformat(row["closed_on"])
                    - date.fromisoformat(row["occurred_on"])
                ).days
            )
    near_misses = by_kind["near_miss"]
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "total": len(rows),
        "by_kind": by_kind,
        "by_severity": by_severity,
        "by_status": by_status,
        "near_misses": near_misses,
        "near_miss_share_percent": (
            round(100 * near_misses / len(rows)) if rows else 0
        ),
        "awaiting_notification": len(list_incidents(store, awaiting_notification=True)),
        "open_actions": len(list_actions(store, on=on)),
        "overdue_actions": len(list_actions(store, overdue_only=True, on=on)),
        "average_days_to_close": (
            round(sum(close_days) / len(close_days), 1) if close_days else None
        ),
    }
