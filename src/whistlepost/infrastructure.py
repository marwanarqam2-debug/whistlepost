"""Inspections, findings and possessions: the permanent way.

Track, signalling, structures, vegetation and level crossings are
inspected on a cycle; each inspection lands pass, advisory or fail
and sets the next due date. A fail on a section restricts it at once
(the same operational honesty as a safety defect), and it only
reopens when a later inspection passes with no open safety findings
against it. Findings are the actionable residue, with severities and
due dates.

A possession takes a section out of traffic for engineering work. It
may not overlap another live possession of the same section, nor any
planned or confirmed service that actually traverses the section in
that window — the route is derived from station mileposts, so a
through train two stations away still blocks the possession.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station, sections_between
from .mutations import check_transition, require_actor
from .store import Store, now_iso
from .values import format_time, require_int_range, require_text

INSPECTION_KINDS = ("track", "signalling", "structure", "vegetation", "level_crossing")
RESULTS = ("pass", "advisory", "fail")
SEVERITIES = ("minor", "major", "safety")
# Default re-inspection cycle per kind, in days.
CYCLES = {
    "track": 90,
    "signalling": 180,
    "structure": 365,
    "vegetation": 180,
    "level_crossing": 180,
}
POSSESSION_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
LIVE_POSSESSIONS = ("planned", "active")


def _target(
    store: Store, section: str | int | None, station: str | int | None
) -> tuple[str, dict[str, Any]]:
    if (section is None) == (station is None):
        raise ValidationError("name exactly one of a section or a station")
    if section is not None:
        return "section", get_section(store, section)
    return "station", get_station(store, station)  # type: ignore[arg-type]


def _inspection_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    if row["section_id"] is not None:
        target_kind, target = "section", get_section(store, row["section_id"])["code"]
    else:
        target_kind, target = "station", get_station(store, row["station_id"])["code"]
    findings = store.all(
        "SELECT * FROM inspection_findings WHERE inspection_id = ? ORDER BY id",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "target_kind": target_kind,
        "target": target,
        "kind": row["kind"],
        "inspected_on": row["inspected_on"],
        "inspector": row["inspector"],
        "result": row["result"],
        "next_due": row["next_due"],
        "notes": row["notes"],
        "open_findings": sum(1 for f in findings if f["status"] == "open"),
        "findings": [_finding_view(f) for f in findings],
    }


def _finding_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "inspection_id": row["inspection_id"],
        "title": row["title"],
        "severity": row["severity"],
        "status": row["status"],
        "due_on": row["due_on"],
        "closed_on": row["closed_on"],
        "closure": row["closure"],
    }


def get_inspection(store: Store, inspection_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM inspections WHERE id = ?", (inspection_id,))
    if row is None:
        raise NotFoundError(f"no such inspection: {inspection_id!r}")
    return row


def _open_safety_findings(store: Store, section_id: int) -> int:
    row = store.one(
        "SELECT COUNT(*) AS n FROM inspection_findings f"
        " JOIN inspections i ON i.id = f.inspection_id"
        " WHERE i.section_id = ? AND f.status = 'open'"
        " AND f.severity = 'safety'",
        (section_id,),
    )
    return int(row["n"]) if row else 0


def record_inspection(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    result: str,
    section: str | int | None = None,
    station: str | int | None = None,
    inspected_on: date | None = None,
    next_due: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in INSPECTION_KINDS:
        raise ValidationError(f"kind must be one of {INSPECTION_KINDS}: {kind!r}")
    if result not in RESULTS:
        raise ValidationError(f"result must be one of {RESULTS}: {result!r}")
    inspected_on = inspected_on or date.today()
    next_due = next_due or inspected_on + timedelta(days=CYCLES[kind])
    if next_due <= inspected_on:
        raise ValidationError("next due date must be after the inspection")
    with store.write():
        target_kind, target = _target(store, section, station)
        inspection_id = store.execute(
            "INSERT INTO inspections (section_id, station_id, kind,"
            " inspected_on, inspector, result, next_due, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                target["id"] if target_kind == "section" else None,
                target["id"] if target_kind == "station" else None,
                kind,
                inspected_on.isoformat(),
                actor,
                result,
                next_due.isoformat(),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "inspection.record",
            "inspection",
            inspection_id,
            {"target": target["code"], "kind": kind, "result": result},
        )
        if target_kind == "section":
            _apply_result_to_section(store, actor, target, result, inspection_id)
        return _inspection_view(store, get_inspection(store, inspection_id))


def _apply_result_to_section(
    store: Store,
    actor: str,
    section: dict[str, Any],
    result: str,
    inspection_id: int,
) -> None:
    """A fail restricts the section; a clean pass may reopen it."""
    current = get_section(store, section["id"])["status"]
    if result == "fail" and current == "open":
        store.execute(
            "UPDATE sections SET status = 'restricted' WHERE id = ?",
            (section["id"],),
        )
        store.audit(
            actor,
            "section.status",
            "section",
            section["id"],
            {"from": "open", "to": "restricted", "inspection": inspection_id},
        )
    elif (
        result == "pass"
        and current == "restricted"
        and _open_safety_findings(store, section["id"]) == 0
    ):
        store.execute(
            "UPDATE sections SET status = 'open' WHERE id = ?", (section["id"],)
        )
        store.audit(
            actor,
            "section.status",
            "section",
            section["id"],
            {"from": "restricted", "to": "open", "inspection": inspection_id},
        )


def add_finding(
    store: Store,
    actor: str | None,
    inspection_id: int,
    *,
    title: str,
    severity: str,
    due_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="finding title", max_len=200)
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {SEVERITIES}: {severity!r}")
    with store.write():
        inspection = get_inspection(store, inspection_id)
        if due_on is None:
            base = date.fromisoformat(inspection["inspected_on"])
            due_on = base + timedelta(
                days={"safety": 7, "major": 30, "minor": 90}[severity]
            )
        finding_id = store.execute(
            "INSERT INTO inspection_findings (inspection_id, title, severity,"
            " due_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (inspection_id, title, severity, due_on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "finding.add",
            "inspection_finding",
            finding_id,
            {"inspection": inspection_id, "severity": severity},
        )
        # A safety finding restricts its section even on an advisory.
        if severity == "safety" and inspection["section_id"] is not None:
            section = get_section(store, inspection["section_id"])
            if section["status"] == "open":
                store.execute(
                    "UPDATE sections SET status = 'restricted' WHERE id = ?",
                    (section["id"],),
                )
                store.audit(
                    actor,
                    "section.status",
                    "section",
                    section["id"],
                    {"from": "open", "to": "restricted", "finding": finding_id},
                )
        row = store.one("SELECT * FROM inspection_findings WHERE id = ?", (finding_id,))
        if row is None:  # pragma: no cover - just written
            raise NotFoundError("finding vanished")
        return _finding_view(row)


def close_finding(
    store: Store,
    actor: str | None,
    finding_id: int,
    *,
    closure: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    closure = require_text(closure, what="closure", max_len=500)
    on = on or date.today()
    with store.write():
        row = store.one("SELECT * FROM inspection_findings WHERE id = ?", (finding_id,))
        if row is None:
            raise NotFoundError(f"no such finding: {finding_id!r}")
        if row["status"] == "closed":
            raise ConflictError(f"finding {finding_id} is already closed")
        store.execute(
            "UPDATE inspection_findings SET status = 'closed', closed_on = ?,"
            " closure = ? WHERE id = ?",
            (on.isoformat(), closure, finding_id),
        )
        store.audit(actor, "finding.close", "inspection_finding", finding_id, {})
        updated = store.one(
            "SELECT * FROM inspection_findings WHERE id = ?", (finding_id,)
        )
        if updated is None:  # pragma: no cover - just written
            raise NotFoundError("finding vanished")
        return _finding_view(updated)


def list_findings(
    store: Store,
    *,
    status: str | None = None,
    severity: str | None = None,
    overdue_on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in ("open", "closed"):
        raise ValidationError(f"unknown finding status: {status!r}")
    if severity is not None and severity not in SEVERITIES:
        raise ValidationError(f"unknown severity: {severity!r}")
    sql = "SELECT * FROM inspection_findings WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if severity is not None:
        sql += " AND severity = ?"
        params.append(severity)
    if overdue_on is not None:
        sql += " AND status = 'open' AND due_on < ?"
        params.append(overdue_on.isoformat())
    sql += " ORDER BY due_on, id"
    return [_finding_view(r) for r in store.all(sql, tuple(params))]


def list_inspections(
    store: Store, *, kind: str | None = None, result: str | None = None
) -> list[dict[str, Any]]:
    if kind is not None and kind not in INSPECTION_KINDS:
        raise ValidationError(f"unknown inspection kind: {kind!r}")
    if result is not None and result not in RESULTS:
        raise ValidationError(f"unknown result: {result!r}")
    sql = "SELECT * FROM inspections WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if result is not None:
        sql += " AND result = ?"
        params.append(result)
    sql += " ORDER BY inspected_on DESC, id DESC"
    return [_inspection_view(store, r) for r in store.all(sql, tuple(params))]


def show_inspection(store: Store, inspection_id: int) -> dict[str, Any]:
    return _inspection_view(store, get_inspection(store, inspection_id))


def due_inspections(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    """Latest inspection per target+kind whose next due has arrived,
    plus section/kind pairs never inspected at all."""
    on = on or date.today()
    due: list[dict[str, Any]] = []
    for section in store.all("SELECT * FROM sections ORDER BY code"):
        for kind in INSPECTION_KINDS:
            latest = store.one(
                "SELECT * FROM inspections WHERE section_id = ? AND kind = ?"
                " ORDER BY inspected_on DESC, id DESC LIMIT 1",
                (section["id"], kind),
            )
            if latest is None:
                due.append(
                    {
                        "target_kind": "section",
                        "target": section["code"],
                        "kind": kind,
                        "last_inspected": None,
                        "next_due": None,
                        "overdue_days": None,
                    }
                )
            elif latest["next_due"] <= on.isoformat():
                due.append(
                    {
                        "target_kind": "section",
                        "target": section["code"],
                        "kind": kind,
                        "last_inspected": latest["inspected_on"],
                        "next_due": latest["next_due"],
                        "overdue_days": (
                            on - date.fromisoformat(latest["next_due"])
                        ).days,
                    }
                )
    return due


def _possession_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "section": get_section(store, row["section_id"])["code"],
        "possession_date": row["possession_date"],
        "starts": format_time(row["starts_min"]),
        "ends": format_time(row["ends_min"]),
        "duration_min": row["ends_min"] - row["starts_min"],
        "reason": row["reason"],
        "status": row["status"],
    }


def get_possession(store: Store, possession_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM possessions WHERE id = ?", (possession_id,))
    if row is None:
        raise NotFoundError(f"no such possession: {possession_id!r}")
    return row


def possession_conflicts(
    store: Store,
    *,
    section_id: int,
    on: date,
    starts_min: int,
    ends_min: int,
    exclude_id: int | None = None,
) -> list[str]:
    """Why this window cannot be possessed: other possessions, trains."""
    problems: list[str] = []
    for other in store.all(
        "SELECT * FROM possessions WHERE section_id = ?"
        " AND possession_date = ? AND status IN ('planned', 'active')"
        " AND starts_min < ? AND ends_min > ? ORDER BY starts_min",
        (section_id, on.isoformat(), ends_min, starts_min),
    ):
        if exclude_id is not None and other["id"] == exclude_id:
            continue
        problems.append(
            f"possession {other['id']} already holds the section"
            f" {format_time(other['starts_min'])}-{format_time(other['ends_min'])}"
            f" ({other['reason']})"
        )
    for svc in store.all(
        "SELECT * FROM services WHERE service_date = ?"
        " AND status IN ('planned', 'confirmed')"
        " AND depart_min < ? AND arrive_min > ? ORDER BY depart_min",
        (on.isoformat(), ends_min, starts_min),
    ):
        traversed = sections_between(
            store, svc["from_station_id"], svc["to_station_id"]
        )
        if any(s["id"] == section_id for s in traversed):
            problems.append(
                f"service {svc['code']} traverses the section"
                f" {format_time(svc['depart_min'])}-{format_time(svc['arrive_min'])}"
            )
    return problems


def plan_possession(
    store: Store,
    actor: str | None,
    *,
    section: str | int,
    on: date,
    starts_min: int,
    ends_min: int,
    reason: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="possession reason", max_len=200)
    require_int_range(starts_min, what="start minute", low=0, high=1439)
    require_int_range(ends_min, what="end minute", low=1, high=1440)
    if ends_min <= starts_min:
        raise ValidationError("possession must end after it starts")
    with store.write():
        section_row = get_section(store, section)
        problems = possession_conflicts(
            store,
            section_id=section_row["id"],
            on=on,
            starts_min=starts_min,
            ends_min=ends_min,
        )
        if problems:
            raise ConflictError("; ".join(problems))
        possession_id = store.execute(
            "INSERT INTO possessions (section_id, possession_date, starts_min,"
            " ends_min, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                section_row["id"],
                on.isoformat(),
                starts_min,
                ends_min,
                reason,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "possession.plan",
            "possession",
            possession_id,
            {"section": section_row["code"], "date": on.isoformat()},
        )
        return _possession_view(store, get_possession(store, possession_id))


def set_possession_status(
    store: Store, actor: str | None, possession_id: int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_possession(store, possession_id)
        check_transition("possession", row["status"], status, POSSESSION_STATUSES)
        if status == "active":
            # Re-check: a train may have been planned since.
            problems = possession_conflicts(
                store,
                section_id=row["section_id"],
                on=date.fromisoformat(row["possession_date"]),
                starts_min=row["starts_min"],
                ends_min=row["ends_min"],
                exclude_id=possession_id,
            )
            train_problems = [p for p in problems if p.startswith("service")]
            if train_problems:
                raise ConflictError("; ".join(train_problems))
        store.execute(
            "UPDATE possessions SET status = ? WHERE id = ?", (status, possession_id)
        )
        store.audit(
            actor,
            "possession.status",
            "possession",
            possession_id,
            {"from": row["status"], "to": status},
        )
        return _possession_view(store, get_possession(store, possession_id))


def list_possessions(
    store: Store, *, on: date | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in POSSESSION_STATUSES:
        raise ValidationError(f"unknown possession status: {status!r}")
    sql = "SELECT * FROM possessions WHERE 1 = 1"
    params: list[Any] = []
    if on is not None:
        sql += " AND possession_date = ?"
        params.append(on.isoformat())
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY possession_date, starts_min, id"
    return [_possession_view(store, r) for r in store.all(sql, tuple(params))]


def infrastructure_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    open_findings = list_findings(store, status="open")
    by_severity = {s: 0 for s in SEVERITIES}
    for finding in open_findings:
        by_severity[finding["severity"]] += 1
    sections = store.all("SELECT * FROM sections ORDER BY code")
    return {
        "on": on.isoformat(),
        "sections": [{"code": s["code"], "status": s["status"]} for s in sections],
        "restricted_sections": [s["code"] for s in sections if s["status"] != "open"],
        "open_findings": by_severity,
        "overdue_findings": len(list_findings(store, overdue_on=on)),
        "inspections_due": len(due_inspections(store, on=on)),
        "live_possessions": len(
            [p for p in list_possessions(store) if p["status"] in LIVE_POSSESSIONS]
        ),
    }
