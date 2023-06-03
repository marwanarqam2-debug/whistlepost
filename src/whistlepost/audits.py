"""Safety audit programme: planned audits, findings, corrective action.

A heritage railway proves its safety management by looking at itself
on a programme, not only after something goes wrong.  An audit is
scheduled against one area -- operations, rolling stock,
infrastructure, crew, passengers, finance -- with a named auditor
who must be a person on the book.  While it runs, findings are
raised at minor, major or critical severity; the worse the finding,
the sooner its corrective action falls due, and that deadline is
enforced when the finding is raised, not wished for afterwards.

A finding can point at the incident or defect that evidences it.
Closing one needs a note saying what changed, and a critical
finding cannot be closed by its own owner -- somebody else must be
satisfied.  An audit completes only when every finding is closed
or has an agreed action with an owner and a date; its outcome is
derived from what was found, never chosen for comfort.  Overdue
actions escalate in the due list by severity and days late, repeat
findings across audits are named as repeats, and completing an
audit can schedule its successor so the programme never lapses
by forgetfulness.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import require_int_range, require_text

AREAS = (
    "operations",
    "rolling_stock",
    "infrastructure",
    "crew",
    "passengers",
    "finance",
)
STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
SEVERITIES = ("minor", "major", "critical")
# Longest corrective-action window each severity may be given.
MAX_DUE_DAYS = {"critical": 30, "major": 90, "minor": 180}
FINDING_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("action_agreed", "closed"),
    "action_agreed": ("closed", "open"),
    "closed": (),
}
OUTCOMES = ("satisfactory", "improvements_required", "serious_concerns")


def get_audit(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "safety_audits",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such safety audit: {ref!r}")
    return row


def _finding_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    owner = None
    if row["owner_person_id"] is not None:
        person = store.one(
            "SELECT code, name FROM people WHERE id = ?",
            (row["owner_person_id"],),
        )
        owner = person["code"] if person else None
    due = date.fromisoformat(row["due_on"]) if row["due_on"] else None
    return {
        "id": row["id"],
        "title": row["title"],
        "severity": row["severity"],
        "status": row["status"],
        "evidence": row["evidence"],
        "action": row["action"],
        "owner": owner,
        "due_on": row["due_on"],
        "days_overdue": (
            (on - due).days
            if due is not None and row["status"] != "closed" and on > due
            else 0
        ),
        "incident_id": row["incident_id"],
        "defect_id": row["defect_id"],
        "closed_on": row["closed_on"],
        "closure_note": row["closure_note"],
    }


def _view(store: Store, row: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    auditor = store.one(
        "SELECT code, name FROM people WHERE id = ?",
        (row["auditor_person_id"],),
    )
    findings = [
        _finding_view(store, r, on)
        for r in store.all(
            "SELECT * FROM audit_findings WHERE audit_id = ?"
            " ORDER BY CASE severity WHEN 'critical' THEN 0"
            " WHEN 'major' THEN 1 ELSE 2 END, id",
            (row["id"],),
        )
    ]
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "area": row["area"],
        "scheduled_on": row["scheduled_on"],
        "auditor": auditor["code"] if auditor else None,
        "auditor_name": auditor["name"] if auditor else None,
        "status": row["status"],
        "completed_on": row["completed_on"],
        "outcome": row["outcome"] or None,
        "summary": row["summary"],
        "findings": findings,
        "open_findings": sum(1 for f in findings if f["status"] != "closed"),
        "overdue_findings": sum(1 for f in findings if int(f["days_overdue"]) > 0),
        "by_severity": {
            severity: sum(1 for f in findings if f["severity"] == severity)
            for severity in SEVERITIES
        },
    }


def schedule_audit(
    store: Store,
    actor: str,
    *,
    title: str,
    area: str,
    scheduled_on: date,
    auditor_ref: str | int,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="audit title", max_len=200)
    if area not in AREAS:
        raise ValidationError(f"area must be one of {', '.join(AREAS)}")
    with store.write():
        auditor = get_person(store, auditor_ref)
        if auditor["status"] != "active":
            raise ConflictError(
                f"auditor {auditor['code']} is {auditor['status']}," " not active"
            )
        clash = store.one(
            "SELECT code FROM safety_audits WHERE area = ?"
            " AND scheduled_on = ? AND status IN ('planned', 'in_progress')",
            (area, scheduled_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{area} already has audit {clash['code']} scheduled"
                f" on {scheduled_on.isoformat()}"
            )
        code = next_code(store, "safety_audits", "AUD")
        audit_id = store.execute(
            "INSERT INTO safety_audits (code, title, area, scheduled_on,"
            " auditor_person_id, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'planned', ?)",
            (code, title, area, scheduled_on.isoformat(), auditor["id"], now_iso()),
        )
        store.audit(
            actor,
            "audit.schedule",
            "safety_audit",
            audit_id,
            {"code": code, "area": area},
        )
        return _view(store, get_audit(store, audit_id))


def start_audit(store: Store, actor: str, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        audit = get_audit(store, ref)
        check_transition("safety audit", audit["status"], "in_progress", STATUSES)
        store.execute(
            "UPDATE safety_audits SET status = 'in_progress' WHERE id = ?",
            (audit["id"],),
        )
        store.audit(
            actor, "audit.start", "safety_audit", audit["id"], {"code": audit["code"]}
        )
        return _view(store, get_audit(store, audit["id"]))


def raise_finding(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    title: str,
    severity: str,
    evidence: str,
    owner_ref: str | int | None = None,
    action: str = "",
    due_on: date | None = None,
    incident_id: int | None = None,
    defect_id: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="finding title", max_len=200)
    evidence = require_text(evidence, what="finding evidence", max_len=500)
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {', '.join(SEVERITIES)}")
    on = on or date.today()
    with store.write():
        audit = get_audit(store, ref)
        if audit["status"] != "in_progress":
            raise ConflictError(
                f"audit {audit['code']} is {audit['status']};"
                " findings are raised while it runs"
            )
        if due_on is not None:
            if due_on < on:
                raise ValidationError("corrective action is due in the past")
            if due_on > on + timedelta(days=MAX_DUE_DAYS[severity]):
                raise ValidationError(
                    f"a {severity} finding's action must fall due within"
                    f" {MAX_DUE_DAYS[severity]} days"
                )
        owner_id = None
        if owner_ref is not None:
            owner = get_person(store, owner_ref)
            if owner["status"] != "active":
                raise ConflictError(
                    f"owner {owner['code']} is {owner['status']}, not active"
                )
            owner_id = int(owner["id"])
        if (
            incident_id is not None
            and store.one("SELECT id FROM incidents WHERE id = ?", (incident_id,))
            is None
        ):
            raise NotFoundError(f"no such incident: {incident_id}")
        if (
            defect_id is not None
            and store.one("SELECT id FROM defects WHERE id = ?", (defect_id,)) is None
        ):
            raise NotFoundError(f"no such defect: {defect_id}")
        status = "action_agreed" if owner_id and action.strip() and due_on else "open"
        finding_id = store.execute(
            "INSERT INTO audit_findings (audit_id, title, severity,"
            " status, evidence, action, owner_person_id, due_on,"
            " incident_id, defect_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                audit["id"],
                title,
                severity,
                status,
                evidence,
                action.strip()[:500],
                owner_id,
                due_on.isoformat() if due_on else None,
                incident_id,
                defect_id,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "audit.finding",
            "safety_audit",
            audit["id"],
            {"finding_id": finding_id, "severity": severity},
        )
        return _view(store, get_audit(store, audit["id"]), on)


def _get_finding(
    store: Store, audit: dict[str, Any], finding_id: int
) -> dict[str, Any]:
    row = store.one(
        "SELECT * FROM audit_findings WHERE id = ? AND audit_id = ?",
        (finding_id, audit["id"]),
    )
    if row is None:
        raise NotFoundError(f"no finding {finding_id} on audit {audit['code']}")
    return row


def agree_action(
    store: Store,
    actor: str,
    ref: str | int,
    finding_id: int,
    *,
    owner_ref: str | int,
    action: str,
    due_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    action = require_text(action, what="corrective action", max_len=500)
    on = on or date.today()
    with store.write():
        audit = get_audit(store, ref)
        finding = _get_finding(store, audit, finding_id)
        check_transition(
            "finding", finding["status"], "action_agreed", FINDING_STATUSES
        )
        if due_on < on:
            raise ValidationError("corrective action is due in the past")
        if due_on > on + timedelta(days=MAX_DUE_DAYS[finding["severity"]]):
            raise ValidationError(
                f"a {finding['severity']} finding's action must fall"
                f" due within {MAX_DUE_DAYS[finding['severity']]} days"
            )
        owner = get_person(store, owner_ref)
        if owner["status"] != "active":
            raise ConflictError(
                f"owner {owner['code']} is {owner['status']}, not active"
            )
        store.execute(
            "UPDATE audit_findings SET status = 'action_agreed',"
            " owner_person_id = ?, action = ?, due_on = ? WHERE id = ?",
            (owner["id"], action, due_on.isoformat(), finding_id),
        )
        store.audit(
            actor,
            "audit.agree_action",
            "safety_audit",
            audit["id"],
            {"finding_id": finding_id, "owner": owner["code"]},
        )
        return _view(store, get_audit(store, audit["id"]), on)


def close_finding(
    store: Store,
    actor: str,
    ref: str | int,
    finding_id: int,
    *,
    note: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="closure note", max_len=500)
    on = on or date.today()
    with store.write():
        audit = get_audit(store, ref)
        finding = _get_finding(store, audit, finding_id)
        check_transition("finding", finding["status"], "closed", FINDING_STATUSES)
        if finding["severity"] == "critical" and (
            finding["owner_person_id"] is not None
        ):
            owner = store.one(
                "SELECT name, code FROM people WHERE id = ?",
                (finding["owner_person_id"],),
            )
            if owner is not None and actor.strip().lower() in (
                str(owner["name"]).lower(),
                str(owner["code"]).lower(),
            ):
                raise ConflictError(
                    "a critical finding cannot be closed by its own"
                    " owner; somebody else must be satisfied"
                )
        store.execute(
            "UPDATE audit_findings SET status = 'closed', closed_on = ?,"
            " closure_note = ? WHERE id = ?",
            (on.isoformat(), note, finding_id),
        )
        store.audit(
            actor,
            "audit.close_finding",
            "safety_audit",
            audit["id"],
            {"finding_id": finding_id},
        )
        return _view(store, get_audit(store, audit["id"]), on)


def complete_audit(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    summary: str,
    on: date | None = None,
    repeat_months: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    summary = require_text(summary, what="audit summary", max_len=1000)
    on = on or date.today()
    if repeat_months is not None:
        require_int_range(repeat_months, what="repeat months", low=1, high=36)
    with store.write():
        audit = get_audit(store, ref)
        check_transition("safety audit", audit["status"], "completed", STATUSES)
        findings = store.all(
            "SELECT * FROM audit_findings WHERE audit_id = ?",
            (audit["id"],),
        )
        unagreed = [f for f in findings if f["status"] == "open"]
        if unagreed:
            raise ConflictError(
                f"{len(unagreed)} finding(s) have no agreed action;"
                " agree or close them before completing"
            )
        severities = {f["severity"] for f in findings}
        if "critical" in severities:
            outcome = "serious_concerns"
        elif "major" in severities:
            outcome = "improvements_required"
        else:
            outcome = "satisfactory"
        store.execute(
            "UPDATE safety_audits SET status = 'completed',"
            " completed_on = ?, outcome = ?, summary = ? WHERE id = ?",
            (on.isoformat(), outcome, summary, audit["id"]),
        )
        successor = None
        if repeat_months is not None:
            month = on.month - 1 + repeat_months
            year = on.year + month // 12
            month = month % 12 + 1
            day = min(on.day, 28)
            next_on = date(year, month, day)
            successor = schedule_audit(
                store,
                actor,
                title=audit["title"],
                area=audit["area"],
                scheduled_on=next_on,
                auditor_ref=int(audit["auditor_person_id"]),
            )["code"]
        store.audit(
            actor,
            "audit.complete",
            "safety_audit",
            audit["id"],
            {"code": audit["code"], "outcome": outcome, "successor": successor},
        )
        view = _view(store, get_audit(store, audit["id"]), on)
        view["successor"] = successor
        return view


def cancel_audit(
    store: Store, actor: str, ref: str | int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="cancellation reason", max_len=300)
    with store.write():
        audit = get_audit(store, ref)
        check_transition("safety audit", audit["status"], "cancelled", STATUSES)
        store.execute(
            "UPDATE safety_audits SET status = 'cancelled', summary = ?"
            " WHERE id = ?",
            (note, audit["id"]),
        )
        store.audit(
            actor,
            "audit.cancel",
            "safety_audit",
            audit["id"],
            {"code": audit["code"], "note": note},
        )
        return _view(store, get_audit(store, audit["id"]))


def show(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    return _view(store, get_audit(store, ref), on)


def list_audits(
    store: Store, *, status: str | None = None, area: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(sorted(STATUSES))}")
    if area is not None and area not in AREAS:
        raise ValidationError(f"area must be one of {', '.join(AREAS)}")
    sql = "SELECT * FROM safety_audits WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if area is not None:
        sql += " AND area = ?"
        params.append(area)
    sql += " ORDER BY scheduled_on, id"
    return [_view(store, row) for row in store.all(sql, tuple(params))]


def due_findings(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    rows = store.all(
        "SELECT f.*, a.code AS audit_code, a.area FROM audit_findings f"
        " JOIN safety_audits a ON a.id = f.audit_id"
        " WHERE f.status <> 'closed' AND f.due_on IS NOT NULL"
        " AND f.due_on < ?"
        " ORDER BY CASE f.severity WHEN 'critical' THEN 0"
        " WHEN 'major' THEN 1 ELSE 2 END, f.due_on",
        (on.isoformat(),),
    )
    overdue = []
    for row in rows:
        view = _finding_view(store, row, on)
        view["audit"] = row["audit_code"]
        view["area"] = row["area"]
        overdue.append(view)
    upcoming = store.one(
        "SELECT COUNT(*) AS n FROM audit_findings"
        " WHERE status <> 'closed' AND due_on >= ? AND due_on <= ?",
        (on.isoformat(), (on + timedelta(days=30)).isoformat()),
    )
    return {
        "on": on.isoformat(),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "critical_overdue": sum(1 for f in overdue if f["severity"] == "critical"),
        "due_within_30_days": int(upcoming["n"]) if upcoming else 0,
    }


def programme_report(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    on: date | None = None,
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    on = on or date.today()
    audits = store.all(
        "SELECT * FROM safety_audits WHERE scheduled_on BETWEEN ? AND ?"
        " ORDER BY scheduled_on",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_area: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_outcome: dict[str, int] = {}
    for audit in audits:
        by_area[audit["area"]] = by_area.get(audit["area"], 0) + 1
        by_status[audit["status"]] = by_status.get(audit["status"], 0) + 1
        if audit["outcome"]:
            by_outcome[audit["outcome"]] = by_outcome.get(audit["outcome"], 0) + 1
    repeats = store.all(
        "SELECT LOWER(title) AS title, COUNT(DISTINCT audit_id) AS audits"
        " FROM audit_findings GROUP BY LOWER(title)"
        " HAVING COUNT(DISTINCT audit_id) > 1 ORDER BY audits DESC, title"
    )
    due = due_findings(store, on=on)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "audits": len(audits),
        "by_area": by_area,
        "by_status": by_status,
        "by_outcome": by_outcome,
        "areas_without_audit": [area for area in AREAS if area not in by_area],
        "repeat_findings": [
            {"title": row["title"], "audits": int(row["audits"])} for row in repeats
        ],
        "overdue_findings": due["overdue_count"],
        "critical_overdue": due["critical_overdue"],
    }
