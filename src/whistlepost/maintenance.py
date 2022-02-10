"""Defects and workshop jobs: keeping stock fit to run.

A defect is reported against a locomotive or a vehicle with a
severity. Safety defects are operational facts, not paperwork:
reporting one on operational stock moves it to maintenance at once,
and any open safety or major defect makes a formation unfit (checked
in ``trains.formation_problems``) and blocks a return to operational
status. Minor defects are recorded and tracked but do not stop trains.

Workshop jobs plan the work: exams, repairs, overhauls and
inspections, optionally linked to the defect they fix. Completing an
exam job renews the asset's exam date (never backwards); completing
a job linked to a defect resolves that defect. Costs accumulate into
the maintenance report.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, now_iso
from .values import format_money, require_int_range, require_text

SEVERITIES = ("minor", "major", "safety")
DEFECT_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "resolved", "deferred"),
    "in_progress": ("resolved", "deferred", "open"),
    "deferred": ("open", "in_progress"),
    "resolved": (),
}
JOB_KINDS = ("exam", "repair", "overhaul", "inspection")
JOB_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
BLOCKING_SEVERITIES = ("major", "safety")


def _asset(
    store: Store, locomotive: str | int | None, vehicle: str | int | None
) -> tuple[str, dict[str, Any]]:
    if (locomotive is None) == (vehicle is None):
        raise ValidationError("name exactly one of a locomotive or a vehicle")
    if locomotive is not None:
        return "locomotive", get_locomotive(store, locomotive)
    return "vehicle", get_vehicle(store, vehicle)  # type: ignore[arg-type]


def _asset_columns(kind: str, asset_id: int) -> tuple[int | None, int | None]:
    return (asset_id, None) if kind == "locomotive" else (None, asset_id)


def open_blocking_defects(
    store: Store, kind: str, asset_id: int
) -> list[dict[str, Any]]:
    """Open major/safety defects that stop this asset running."""
    column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
    return store.all(
        f"SELECT * FROM defects WHERE {column} = ?"  # noqa: S608
        " AND status IN ('open', 'in_progress')"
        " AND severity IN ('major', 'safety') ORDER BY id",
        (asset_id,),
    )


def get_defect(store: Store, defect_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM defects WHERE id = ?", (defect_id,))
    if row is None:
        raise NotFoundError(f"no such defect: {defect_id!r}")
    return row


def _defect_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    if row["locomotive_id"] is not None:
        asset = get_locomotive(store, row["locomotive_id"])["number"]
        kind = "locomotive"
    else:
        asset = get_vehicle(store, row["vehicle_id"])["number"]
        kind = "vehicle"
    return {
        "id": row["id"],
        "asset_kind": kind,
        "asset": asset,
        "title": row["title"],
        "severity": row["severity"],
        "status": row["status"],
        "reported_on": row["reported_on"],
        "reported_by": row["reported_by"],
        "resolved_on": row["resolved_on"],
        "resolution": row["resolution"],
    }


def report_defect(
    store: Store,
    actor: str | None,
    *,
    title: str,
    severity: str,
    locomotive: str | int | None = None,
    vehicle: str | int | None = None,
    reported_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="defect title", max_len=200)
    if severity not in SEVERITIES:
        raise ValidationError(f"severity must be one of {SEVERITIES}")
    with store.write():
        kind, asset = _asset(store, locomotive, vehicle)
        if asset["status"] == "withdrawn":
            raise ConflictError(f"{kind} {asset['number']} is withdrawn")
        loco_id, vehicle_id = _asset_columns(kind, asset["id"])
        defect_id = store.execute(
            "INSERT INTO defects (locomotive_id, vehicle_id, title,"
            " severity, reported_on, reported_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                loco_id,
                vehicle_id,
                title,
                severity,
                (reported_on or date.today()).isoformat(),
                actor,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "defect.report",
            "defect",
            defect_id,
            {"asset": asset["number"], "severity": severity},
        )
        if severity == "safety" and asset["status"] == "operational":
            table = "locomotives" if kind == "locomotive" else "vehicles"
            store.execute(
                f"UPDATE {table} SET status = 'maintenance' WHERE id = ?",  # noqa: S608
                (asset["id"],),
            )
            store.audit(
                actor,
                f"{kind}.status",
                kind,
                asset["id"],
                {"from": "operational", "to": "maintenance", "defect": defect_id},
            )
        return _defect_view(store, get_defect(store, defect_id))


def set_defect_status(
    store: Store,
    actor: str | None,
    defect_id: int,
    status: str,
    *,
    resolution: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        defect = get_defect(store, defect_id)
        check_transition("defect", defect["status"], status, DEFECT_STATUSES)
        if status == "resolved":
            resolution = require_text(resolution, what="resolution", max_len=500)
            store.execute(
                "UPDATE defects SET status = 'resolved', resolved_on = ?,"
                " resolution = ? WHERE id = ?",
                ((on or date.today()).isoformat(), resolution, defect_id),
            )
        else:
            store.execute(
                "UPDATE defects SET status = ? WHERE id = ?", (status, defect_id)
            )
        store.audit(
            actor,
            "defect.status",
            "defect",
            defect_id,
            {"from": defect["status"], "to": status},
        )
        return _defect_view(store, get_defect(store, defect_id))


def list_defects(
    store: Store,
    *,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in DEFECT_STATUSES:
        raise ValidationError(f"unknown defect status: {status!r}")
    if severity is not None and severity not in SEVERITIES:
        raise ValidationError(f"unknown severity: {severity!r}")
    sql = "SELECT * FROM defects WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if severity is not None:
        sql += " AND severity = ?"
        params.append(severity)
    sql += " ORDER BY reported_on, id"
    return [_defect_view(store, r) for r in store.all(sql, tuple(params))]


def show_defect(store: Store, defect_id: int) -> dict[str, Any]:
    return _defect_view(store, get_defect(store, defect_id))


def get_job(store: Store, job_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM workshop_jobs WHERE id = ?", (job_id,))
    if row is None:
        raise NotFoundError(f"no such workshop job: {job_id!r}")
    return row


def _job_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    if row["locomotive_id"] is not None:
        asset = get_locomotive(store, row["locomotive_id"])["number"]
        kind = "locomotive"
    else:
        asset = get_vehicle(store, row["vehicle_id"])["number"]
        kind = "vehicle"
    return {
        "id": row["id"],
        "asset_kind": kind,
        "asset": asset,
        "title": row["title"],
        "kind": row["kind"],
        "status": row["status"],
        "defect_id": row["defect_id"],
        "scheduled_on": row["scheduled_on"],
        "completed_on": row["completed_on"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(row["cost_cents"]),
    }


def create_job(
    store: Store,
    actor: str | None,
    *,
    title: str,
    kind: str,
    scheduled_on: date,
    locomotive: str | int | None = None,
    vehicle: str | int | None = None,
    defect_id: int | None = None,
    cost_cents: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="job title", max_len=200)
    if kind not in JOB_KINDS:
        raise ValidationError(f"job kind must be one of {JOB_KINDS}")
    require_int_range(cost_cents, what="cost cents", low=0, high=100_000_000)
    with store.write():
        asset_kind, asset = _asset(store, locomotive, vehicle)
        if defect_id is not None:
            defect = get_defect(store, defect_id)
            defect_asset = (
                defect["locomotive_id"]
                if asset_kind == "locomotive"
                else defect["vehicle_id"]
            )
            if defect_asset != asset["id"]:
                raise ValidationError(
                    f"defect {defect_id} is not on {asset_kind} {asset['number']}"
                )
            if defect["status"] == "resolved":
                raise ConflictError(f"defect {defect_id} is already resolved")
        loco_id, vehicle_id = _asset_columns(asset_kind, asset["id"])
        job_id = store.execute(
            "INSERT INTO workshop_jobs (locomotive_id, vehicle_id, defect_id,"
            " title, kind, scheduled_on, cost_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                loco_id,
                vehicle_id,
                defect_id,
                title,
                kind,
                scheduled_on.isoformat(),
                cost_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "job.create",
            "workshop_job",
            job_id,
            {"asset": asset["number"], "kind": kind},
        )
        return _job_view(store, get_job(store, job_id))


def set_job_status(
    store: Store,
    actor: str | None,
    job_id: int,
    status: str,
    *,
    on: date | None = None,
    cost_cents: int | None = None,
    next_exam_due: date | None = None,
    resolution: str = "",
) -> dict[str, Any]:
    """Move a job; completion settles its defect and exam paperwork."""
    actor = require_actor(actor)
    on = on or date.today()
    if cost_cents is not None:
        require_int_range(cost_cents, what="cost cents", low=0, high=100_000_000)
    with store.write():
        job = get_job(store, job_id)
        check_transition("workshop job", job["status"], status, JOB_STATUSES)
        if status != "completed":
            if next_exam_due is not None:
                raise ValidationError("next exam date only applies on completion")
            store.execute(
                "UPDATE workshop_jobs SET status = ? WHERE id = ?", (status, job_id)
            )
        else:
            if job["kind"] == "exam" and next_exam_due is None:
                raise ValidationError(
                    "completing an exam job needs the next exam due date"
                )
            if job["kind"] != "exam" and next_exam_due is not None:
                raise ValidationError("only exam jobs renew the exam date")
            final_cost = job["cost_cents"] if cost_cents is None else cost_cents
            store.execute(
                "UPDATE workshop_jobs SET status = 'completed',"
                " completed_on = ?, cost_cents = ? WHERE id = ?",
                (on.isoformat(), final_cost, job_id),
            )
            if next_exam_due is not None:
                kind = "locomotive" if job["locomotive_id"] else "vehicle"
                asset_id = job["locomotive_id"] or job["vehicle_id"]
                table = "locomotives" if kind == "locomotive" else "vehicles"
                asset = store.one(
                    f"SELECT * FROM {table} WHERE id = ?",  # noqa: S608
                    (asset_id,),
                )
                if asset is None:  # pragma: no cover - FK guarantees it
                    raise NotFoundError("job asset vanished")
                if next_exam_due.isoformat() <= asset["exam_due"]:
                    raise ValidationError(
                        f"next exam {next_exam_due} does not extend the"
                        f" current due date {asset['exam_due']}"
                    )
                store.execute(
                    f"UPDATE {table} SET exam_due = ? WHERE id = ?",  # noqa: S608
                    (next_exam_due.isoformat(), asset_id),
                )
                store.audit(
                    actor,
                    f"{kind}.exam",
                    kind,
                    asset_id,
                    {"exam_due": next_exam_due.isoformat(), "job": job_id},
                )
            if job["defect_id"] is not None:
                defect = get_defect(store, job["defect_id"])
                if defect["status"] != "resolved":
                    text = resolution.strip() or f"Fixed by workshop job {job_id}"
                    store.execute(
                        "UPDATE defects SET status = 'resolved',"
                        " resolved_on = ?, resolution = ? WHERE id = ?",
                        (on.isoformat(), text[:500], defect["id"]),
                    )
                    store.audit(
                        actor,
                        "defect.status",
                        "defect",
                        defect["id"],
                        {"from": defect["status"], "to": "resolved", "job": job_id},
                    )
        store.audit(
            actor,
            "job.status",
            "workshop_job",
            job_id,
            {"from": job["status"], "to": status},
        )
        return _job_view(store, get_job(store, job_id))


def list_jobs(
    store: Store,
    *,
    status: str | None = None,
    overdue_on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in JOB_STATUSES:
        raise ValidationError(f"unknown job status: {status!r}")
    sql = "SELECT * FROM workshop_jobs WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if overdue_on is not None:
        sql += " AND status IN ('planned', 'in_progress')" " AND scheduled_on < ?"
        params.append(overdue_on.isoformat())
    sql += " ORDER BY scheduled_on, id"
    return [_job_view(store, r) for r in store.all(sql, tuple(params))]


def show_job(store: Store, job_id: int) -> dict[str, Any]:
    return _job_view(store, get_job(store, job_id))


def maintenance_report(
    store: Store, *, from_date: date, to_date: date, on: date | None = None
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    on = on or date.today()
    open_rows = store.all(
        "SELECT severity, COUNT(*) AS n FROM defects"
        " WHERE status IN ('open', 'in_progress', 'deferred')"
        " GROUP BY severity"
    )
    open_by_severity = {severity: 0 for severity in SEVERITIES}
    for row in open_rows:
        open_by_severity[row["severity"]] = int(row["n"])
    completed = store.all(
        "SELECT kind, cost_cents FROM workshop_jobs"
        " WHERE status = 'completed' AND completed_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    spend_by_kind: dict[str, dict[str, int]] = {}
    total = 0
    for row in completed:
        total += row["cost_cents"]
        bucket = spend_by_kind.setdefault(row["kind"], {"jobs": 0, "cost_cents": 0})
        bucket["jobs"] += 1
        bucket["cost_cents"] += row["cost_cents"]
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "open_defects": open_by_severity,
        "overdue_jobs": len(list_jobs(store, overdue_on=on)),
        "completed_jobs": len(completed),
        "spend_cents": total,
        "spend": format_money(total),
        "spend_by_kind": [
            {"kind": kind, **values} for kind, values in sorted(spend_by_kind.items())
        ],
    }
