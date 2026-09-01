"""Lineside trespass and crime: where the fence is not enough.

Every heritage line has its shortcuts: the gap by the footbridge,
the embankment path to the village, the siding where cable goes
missing.  Trespass is a safety problem first -- a person on the
line where a driver does not expect one -- and a pattern problem
second: the same place, again and again, until the fencing,
signage or patrol pattern changes.

This book records each incident against the section or station
where it happened, with its kind, whether trains were affected,
and the police reference when one exists.  Incidents carry
follow-up actions -- fence repair, signage, vegetation cut back,
patrol -- owned by a named person with a due date, and an
incident closes only when its actions are done or it is recorded
as no further action with a reason.  The report folds the book
into hotspots: places with repeated incidents inside a window,
actions overdue, and how often trains were stopped, which is
the evidence a fencing budget is argued from.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_active_person
from .errors import ConflictError, ValidationError
from .line import get_section, get_station
from .lookups import CodeBook, child_rows, person_code
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

INCIDENT_KINDS = (
    "trespass",
    "vandalism",
    "theft",
    "obstruction",
    "livestock",
    "vehicle",
    "other",
)
ACTION_KINDS = (
    "fence_repair",
    "signage",
    "vegetation",
    "patrol",
    "lighting",
    "police_liaison",
    "other",
)
INCIDENT_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("closed", "no_further_action"),
    "closed": (),
    "no_further_action": (),
}
ACTION_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("done", "cancelled"),
    "done": (),
    "cancelled": (),
}
DEFAULT_WINDOW_DAYS = 90
HOTSPOT_MINIMUM = 3


def get_incident(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "trespass_incidents", ref, "trespass incident")


def get_action(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "trespass_actions", ref, "trespass action")


def _incident_view(
    store: Store,
    row: dict[str, Any],
    *,
    on: date,
    codes: CodeBook | None = None,
    actions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One incident; list views pass batched ``codes``/``actions``.

    Without them this resolves its own place, reporter and
    actions -- right for a single row, and the N+1 the list and
    report paths avoid by building one CodeBook and one actions
    query for every incident they render.
    """
    if actions is None:
        actions = child_rows(
            store, "trespass_actions", "incident_id", int(row["id"]), "id"
        )
    if codes is None:
        codes = CodeBook(
            store,
            {
                "sections": [row["section_id"]],
                "stations": [row["station_id"]],
                "people": [row["reported_by_id"]] + [a["owner_id"] for a in actions],
            },
        )
    section = codes.code("sections", row["section_id"])
    station = codes.code("stations", row["station_id"])
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "place": f"section {section}" if section else f"station {station}",
        "section": section,
        "station": station,
        "on": row["on_date"],
        "reported_by": person_code(store, row["reported_by_id"], codes),
        "description": row["description"],
        "trains_affected": row["trains_affected"],
        "delay_minutes": row["delay_minutes"],
        "police_ref": row["police_ref"],
        "status": row["status"],
        "closed_on": row["closed_on"],
        "close_reason": row["close_reason"],
        "actions": [
            _action_view(store, a, on=on, codes=codes, incident_code=row["code"])
            for a in actions
        ],
        "open_actions": sum(1 for a in actions if a["status"] == "planned"),
        "overdue_actions": sum(
            1
            for a in actions
            if a["status"] == "planned" and str(a["due_on"]) < on.isoformat()
        ),
    }


def _action_view(
    store: Store,
    row: dict[str, Any],
    *,
    on: date,
    codes: CodeBook | None = None,
    incident_code: str | None = None,
) -> dict[str, Any]:
    if incident_code is None:
        incident_code = str(get_incident(store, int(row["incident_id"]))["code"])
    return {
        "id": row["id"],
        "code": row["code"],
        "incident": incident_code,
        "kind": row["kind"],
        "title": row["title"],
        "owner": person_code(store, row["owner_id"], codes),
        "due_on": row["due_on"],
        "status": row["status"],
        "completed_on": row["completed_on"],
        "overdue": bool(
            row["status"] == "planned" and str(row["due_on"]) < on.isoformat()
        ),
    }


def record_incident(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    description: str,
    reported_by_ref: str | int,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    trains_affected: int = 0,
    delay_minutes: int = 0,
    police_ref: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, INCIDENT_KINDS, "incident kind")
    description = require_text(description, what="description", max_len=1000)
    require_int_range(trains_affected, what="trains affected", low=0, high=200)
    require_int_range(delay_minutes, what="delay minutes", low=0, high=100_000)
    if (section_ref is None) == (station_ref is None):
        raise ValidationError(
            "an incident is placed at exactly one section or station;"
            " hotspots are argued place by place"
        )
    if delay_minutes and not trains_affected:
        raise ValidationError("delay minutes with no trains affected does not add up")
    police_ref = (
        require_text(police_ref, what="police reference", max_len=60)
        if police_ref.strip()
        else ""
    )
    with store.write():
        section = get_section(store, section_ref) if section_ref else None
        station = get_station(store, station_ref) if station_ref else None
        reporter = get_person(store, reported_by_ref)
        require_active_person(reporter, "reporting a lineside incident")
        code = next_code(store, "trespass_incidents", "TRS")
        incident_id = store.execute(
            "INSERT INTO trespass_incidents (code, kind, section_id,"
            " station_id, reported_by_id, on_date, description,"
            " trains_affected, delay_minutes, police_ref, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                section["id"] if section else None,
                station["id"] if station else None,
                reporter["id"],
                on.isoformat(),
                description,
                trains_affected,
                delay_minutes,
                police_ref,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"trespass.incident_{kind}",
            "trespass_incident",
            incident_id,
            {"code": code, "trains_affected": trains_affected},
        )
        return _incident_view(store, get_incident(store, incident_id), on=on)


def add_action(
    store: Store,
    actor: str | None,
    incident_ref: str | int,
    *,
    kind: str,
    title: str,
    owner_ref: str | int,
    due_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, ACTION_KINDS, "action kind")
    title = require_text(title, what="action title", max_len=200)
    with store.write():
        incident = get_incident(store, incident_ref)
        if incident["status"] != "open":
            raise ConflictError(
                f"incident {incident['code']} is {incident['status']};"
                " actions belong to an open incident"
            )
        owner = get_person(store, owner_ref)
        require_active_person(owner, "owning a trespass action")
        code = next_code(store, "trespass_actions", "TRA")
        action_id = store.execute(
            "INSERT INTO trespass_actions (code, incident_id, kind,"
            " title, owner_id, due_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                incident["id"],
                kind,
                title,
                owner["id"],
                due_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "trespass.action_add",
            "trespass_incident",
            int(incident["id"]),
            {"code": incident["code"], "action": code, "kind": kind},
        )
        return _action_view(store, get_action(store, action_id), on=on)


def complete_action(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    return _set_action_status(store, actor, ref, "done", on=on)


def cancel_action(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    return _set_action_status(store, actor, ref, "cancelled", on=on)


def _set_action_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        action = get_action(store, ref)
        check_transition(
            "trespass action", str(action["status"]), status, ACTION_STATUSES
        )
        store.execute(
            "UPDATE trespass_actions SET status = ?, completed_on = ?" " WHERE id = ?",
            (
                status,
                on.isoformat() if status == "done" else None,
                action["id"],
            ),
        )
        store.audit(
            actor,
            f"trespass.action_{status}",
            "trespass_action",
            int(action["id"]),
            {"code": action["code"]},
        )
        return _action_view(store, get_action(store, int(action["id"])), on=on)


def close_incident(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    status: str = "closed",
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Close when actions are done, or record no further action."""
    actor = require_actor(actor)
    on = on or date.today()
    if status not in ("closed", "no_further_action"):
        raise ValidationError("an incident closes as closed or no_further_action")
    if status == "no_further_action":
        reason = require_text(reason, what="no-further-action reason", max_len=500)
    elif reason.strip():
        reason = require_text(reason, what="close reason", max_len=500)
    with store.write():
        incident = get_incident(store, ref)
        check_transition(
            "trespass incident", str(incident["status"]), status, INCIDENT_STATUSES
        )
        open_actions = [
            a
            for a in child_rows(
                store, "trespass_actions", "incident_id", int(incident["id"]), "id"
            )
            if a["status"] == "planned"
        ]
        if open_actions:
            raise ConflictError(
                f"incident {incident['code']} still has"
                f" {len(open_actions)} planned action(s); finish or"
                " cancel them first"
            )
        store.execute(
            "UPDATE trespass_incidents SET status = ?, closed_on = ?,"
            " close_reason = ? WHERE id = ?",
            (status, on.isoformat(), reason, incident["id"]),
        )
        store.audit(
            actor,
            f"trespass.incident_{status}",
            "trespass_incident",
            int(incident["id"]),
            {"code": incident["code"]},
        )
        return _incident_view(store, get_incident(store, int(incident["id"])), on=on)


def list_incidents(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in INCIDENT_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(INCIDENT_STATUSES)}")
    if kind is not None:
        require_choice(kind, INCIDENT_KINDS, "incident kind")
    sql = "SELECT * FROM trespass_incidents"
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY on_date, id"
    rows = store.all(sql, tuple(params))
    if not rows:
        return []
    # One query for every action of every listed incident, and
    # one CodeBook for every place, reporter and owner displayed:
    # the list costs a constant number of queries, not O(rows).
    marks = ", ".join("?" for _ in rows)
    action_rows = store.all(
        "SELECT * FROM trespass_actions"  # noqa: S608
        f" WHERE incident_id IN ({marks}) ORDER BY id",
        tuple(int(r["id"]) for r in rows),
    )
    actions_by_incident: dict[int, list[dict[str, Any]]] = {}
    for action in action_rows:
        actions_by_incident.setdefault(int(action["incident_id"]), []).append(action)
    codes = CodeBook(
        store,
        {
            "sections": [r["section_id"] for r in rows],
            "stations": [r["station_id"] for r in rows],
            "people": [r["reported_by_id"] for r in rows]
            + [a["owner_id"] for a in action_rows],
        },
    )
    return [
        _incident_view(
            store,
            row,
            on=on,
            codes=codes,
            actions=actions_by_incident.get(int(row["id"]), []),
        )
        for row in rows
    ]


def show_incident(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _incident_view(store, get_incident(store, ref), on=on or date.today())


def trespass_report(
    store: Store,
    *,
    on: date | None = None,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict[str, Any]:
    """Hotspots, overdue actions and the operational cost."""
    on = on or date.today()
    require_int_range(window_days, what="window days", low=1, high=730)
    window_from = (on - timedelta(days=window_days)).isoformat()
    incidents = list_incidents(store, on=on)
    in_window = [i for i in incidents if str(i["on"]) >= window_from]
    by_place: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for incident in in_window:
        by_place[str(incident["place"])] = by_place.get(str(incident["place"]), 0) + 1
        by_kind[str(incident["kind"])] = by_kind.get(str(incident["kind"]), 0) + 1
    hotspots = [
        {"place": place, "incidents": count}
        for place, count in sorted(by_place.items(), key=lambda kv: -kv[1])
        if count >= HOTSPOT_MINIMUM
    ]
    overdue = [
        action
        for incident in incidents
        for action in incident["actions"]
        if action["overdue"]
    ]
    return {
        "on": on.isoformat(),
        "window_days": window_days,
        "incidents_in_window": len(in_window),
        "open_incidents": sum(1 for i in incidents if i["status"] == "open"),
        "by_kind": by_kind,
        "hotspots": hotspots,
        "overdue_actions": overdue,
        "trains_affected_in_window": sum(int(i["trains_affected"]) for i in in_window),
        "delay_minutes_in_window": sum(int(i["delay_minutes"]) for i in in_window),
        "with_police_ref": sum(1 for i in in_window if i["police_ref"]),
    }
