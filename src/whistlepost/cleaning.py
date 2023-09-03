"""Carriage cleaning and turnaround: the rake passengers meet.

A formation is cleaned as a job with a window, a lead and a team.
Scheduling snapshots the vehicles then in the formation into tasks
-- carriages for an interior or turnaround clean, every vehicle for
an exterior wash -- so the book shows what was actually cleaned
even if the rake is remarshalled afterwards.  The window must fit
the work: estimated minutes are derived from the vehicles and
their seats and divided by the team size, and a window shorter
than the estimate is refused at scheduling, not discovered with
passengers on the platform.  Tied to a service, a turnaround must
finish at least fifteen minutes before departure, on the service's
own date, for the service's own formation.

Work is recorded per vehicle.  A task can be failed with a reason
-- a torn seat found, a toilet blocked -- and a failed task blocks
completion until it is re-cleaned and passed, attempts counted.
Completion is signed off by an inspector who is not the lead, with
a quality score; below three of five the job is recorded failed,
not quietly completed, and the rake needs another job.  Consumables
cost is recorded with the sign-off.

Readiness is derived, never flagged: a formation is clean for a
date when a turnaround or deep job completed within the previous
day, and the due list names overdue jobs, rakes running tomorrow
with no completed clean, and vehicles that have never been cleaned
at all.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .stock import get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .trains import formation_vehicles, get_formation, get_service
from .values import format_money, format_time, require_int_range, require_text

JOB_KINDS = ("turnaround", "deep", "interior", "exterior")
JOB_STATUSES: dict[str, tuple[str, ...]] = {
    "scheduled": ("in_progress", "cancelled"),
    "in_progress": ("completed", "failed", "cancelled"),
    "completed": (),
    "failed": (),
    "cancelled": (),
}
TASK_STATUSES = ("pending", "done", "failed")
# Base minutes per vehicle by kind, plus a minute per ten seats.
_BASE_MINUTES = {"turnaround": 12, "deep": 45, "interior": 25, "exterior": 20}
TURNAROUND_BUFFER_MIN = 15
CLEAN_WITHIN_DAYS = 1
MIN_QUALITY = 3


def get_job(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "cleaning_jobs", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such cleaning job: {ref!r}")
    return row


def _task_vehicles(
    store: Store, formation: dict[str, Any], kind: str
) -> list[dict[str, Any]]:
    vehicles = formation_vehicles(store, int(formation["id"]))
    if kind == "exterior":
        return vehicles
    return [v for v in vehicles if v["kind"] in ("carriage", "brake_van")]


def estimate_minutes(vehicles: list[dict[str, Any]], kind: str, team_size: int) -> int:
    work = sum(_BASE_MINUTES[kind] + math.ceil(int(v["seats"]) / 10) for v in vehicles)
    return math.ceil(work / team_size)


def _tasks(store: Store, job_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT t.*, v.number AS vehicle_number, p.code AS cleaned_by_code"
        " FROM cleaning_tasks t JOIN vehicles v ON v.id = t.vehicle_id"
        " LEFT JOIN people p ON p.id = t.cleaned_by_id"
        " WHERE t.job_id = ? ORDER BY t.id",
        (job_id,),
    )


def _job_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    formation = get_formation(store, int(row["formation_id"]))
    lead = get_person(store, int(row["lead_id"]))
    service = None
    if row["service_id"]:
        found = get_service(store, int(row["service_id"]))
        service = f"{found['code']} {found['service_date']}"
    tasks = _tasks(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "formation": formation["code"],
        "service": service,
        "kind": row["kind"],
        "status": row["status"],
        "scheduled_on": row["scheduled_on"],
        "window": (
            f"{format_time(int(row['window_start_min']))}-"
            f"{format_time(int(row['window_end_min']))}"
        ),
        "window_minutes": int(row["window_end_min"]) - int(row["window_start_min"]),
        "estimated_minutes": row["estimated_minutes"],
        "team_size": row["team_size"],
        "lead": lead["code"],
        "tasks": [
            {
                "vehicle": t["vehicle_number"],
                "status": t["status"],
                "attempts": t["attempts"],
                "cleaned_by": t["cleaned_by_code"],
                "note": t["note"],
            }
            for t in tasks
        ],
        "tasks_done": sum(1 for t in tasks if t["status"] == "done"),
        "tasks_total": len(tasks),
        "quality_score": row["quality_score"],
        "consumables_cents": row["consumables_cents"],
        "consumables": format_money(int(row["consumables_cents"])),
        "completed_on": row["completed_on"],
        "outcome_note": row["outcome_note"],
    }


def schedule_job(
    store: Store,
    actor: str | None,
    *,
    formation_ref: str | int,
    kind: str,
    scheduled_on: date,
    window_start_min: int,
    window_end_min: int,
    lead_ref: str | int,
    team_size: int = 2,
    service_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in JOB_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(JOB_KINDS)}")
    require_int_range(window_start_min, what="window start", low=0, high=1439)
    require_int_range(window_end_min, what="window end", low=0, high=1439)
    require_int_range(team_size, what="team size", low=1, high=20)
    if window_end_min <= window_start_min:
        raise ValidationError("the cleaning window must end after it starts")
    with store.write():
        formation = get_formation(store, formation_ref)
        if formation["status"] == "disbanded":
            raise ConflictError(f"formation {formation['code']} is disbanded")
        lead = get_person(store, lead_ref)
        if lead["status"] != "active":
            raise ConflictError(f"lead {lead['code']} is not active")
        vehicles = _task_vehicles(store, formation, kind)
        if not vehicles:
            raise ConflictError(
                f"formation {formation['code']} has no vehicles" f" for a {kind} clean"
            )
        estimate = estimate_minutes(vehicles, kind, team_size)
        window = window_end_min - window_start_min
        if window < estimate:
            raise ConflictError(
                f"a {kind} clean of {len(vehicles)} vehicle(s) by"
                f" {team_size} needs about {estimate} minutes;"
                f" the window is {window}"
            )
        service_id = None
        if service_ref is not None:
            service = get_service(store, service_ref, on=scheduled_on)
            if int(service["formation_id"]) != int(formation["id"]):
                raise ConflictError(
                    f"service {service['code']} is not formation"
                    f" {formation['code']}'s service"
                )
            if str(service["service_date"]) != scheduled_on.isoformat():
                raise ConflictError(
                    f"service {service['code']} runs"
                    f" {service['service_date']}, not {scheduled_on.isoformat()}"
                )
            if service["status"] == "cancelled":
                raise ConflictError(f"service {service['code']} is cancelled")
            if kind == "turnaround" and window_end_min > (
                int(service["depart_min"]) - TURNAROUND_BUFFER_MIN
            ):
                deadline = int(service["depart_min"]) - TURNAROUND_BUFFER_MIN
                raise ConflictError(
                    f"a turnaround for {service['code']} must finish by"
                    f" {format_time(deadline)}"
                    f" ({TURNAROUND_BUFFER_MIN} minutes before departure)"
                )
            service_id = int(service["id"])
        clash = store.one(
            "SELECT code FROM cleaning_jobs WHERE formation_id = ?"
            " AND scheduled_on = ? AND status IN ('scheduled', 'in_progress')"
            " AND window_start_min < ? AND ? < window_end_min",
            (
                formation["id"],
                scheduled_on.isoformat(),
                window_end_min,
                window_start_min,
            ),
        )
        if clash is not None:
            raise ConflictError(
                f"formation {formation['code']} already has cleaning job"
                f" {clash['code']} overlapping that window"
            )
        code = next_code(store, "cleaning_jobs", "CLN")
        job_id = store.execute(
            "INSERT INTO cleaning_jobs (code, formation_id, service_id, kind,"
            " scheduled_on, window_start_min, window_end_min,"
            " estimated_minutes, team_size, lead_id, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?)",
            (
                code,
                formation["id"],
                service_id,
                kind,
                scheduled_on.isoformat(),
                window_start_min,
                window_end_min,
                estimate,
                team_size,
                lead["id"],
                now_iso(),
            ),
        )
        for vehicle in vehicles:
            store.execute(
                "INSERT INTO cleaning_tasks (job_id, vehicle_id, status,"
                " attempts, created_at) VALUES (?, ?, 'pending', 0, ?)",
                (job_id, vehicle["id"], now_iso()),
            )
        store.audit(
            actor,
            "cleaning.schedule",
            "cleaning_job",
            job_id,
            {"code": code, "formation": formation["code"], "kind": kind},
        )
        return _job_view(store, get_job(store, job_id))


def start_job(
    store: Store, actor: str | None, job_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        job = get_job(store, job_ref)
        check_transition(
            "cleaning job", str(job["status"]), "in_progress", JOB_STATUSES
        )
        if on < date.fromisoformat(str(job["scheduled_on"])):
            raise ValidationError("a cleaning job cannot start before its day")
        lead = get_person(store, int(job["lead_id"]))
        if lead["status"] != "active":
            raise ConflictError(f"lead {lead['code']} is no longer active")
        store.execute(
            "UPDATE cleaning_jobs SET status = 'in_progress' WHERE id = ?",
            (job["id"],),
        )
        store.audit(
            actor,
            "cleaning.start",
            "cleaning_job",
            int(job["id"]),
            {"code": job["code"]},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def _task_for(
    store: Store, job: dict[str, Any], vehicle_ref: str | int
) -> dict[str, Any]:
    vehicle = get_vehicle(store, vehicle_ref)
    task = store.one(
        "SELECT * FROM cleaning_tasks WHERE job_id = ? AND vehicle_id = ?",
        (job["id"], vehicle["id"]),
    )
    if task is None:
        raise ConflictError(
            f"vehicle {vehicle['number']} is not on cleaning job {job['code']}"
        )
    return task


def record_task(
    store: Store,
    actor: str | None,
    job_ref: str | int,
    *,
    vehicle_ref: str | int,
    cleaned_by_ref: str | int,
    passed: bool = True,
    note: str = "",
) -> dict[str, Any]:
    """Record one vehicle cleaned, or failed with the reason why."""
    actor = require_actor(actor)
    if not passed:
        note = require_text(note, what="failure note", max_len=300)
    with store.write():
        job = get_job(store, job_ref)
        if job["status"] != "in_progress":
            raise ConflictError(
                f"cleaning job {job['code']} is {job['status']};"
                " start it before recording work"
            )
        task = _task_for(store, job, vehicle_ref)
        if task["status"] == "done":
            raise ConflictError(
                f"vehicle already passed on job {job['code']};"
                " a passed vehicle is not re-cleaned on the same job"
            )
        cleaner = get_person(store, cleaned_by_ref)
        if cleaner["status"] != "active":
            raise ConflictError(f"cleaner {cleaner['code']} is not active")
        store.execute(
            "UPDATE cleaning_tasks SET status = ?, attempts = attempts + 1,"
            " cleaned_by_id = ?, note = ? WHERE id = ?",
            (
                "done" if passed else "failed",
                cleaner["id"],
                note.strip()[:300],
                task["id"],
            ),
        )
        store.audit(
            actor,
            "cleaning.task",
            "cleaning_job",
            int(job["id"]),
            {"code": job["code"], "passed": passed},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def complete_job(
    store: Store,
    actor: str | None,
    job_ref: str | int,
    *,
    inspector_ref: str | int,
    quality_score: int,
    consumables_cents: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(quality_score, what="quality score", low=1, high=5)
    require_int_range(consumables_cents, what="consumables cost", low=0, high=10**9)
    with store.write():
        job = get_job(store, job_ref)
        if job["status"] != "in_progress":
            raise ConflictError(
                f"cleaning job {job['code']} is {job['status']};"
                " only a started job is signed off"
            )
        if on < date.fromisoformat(str(job["scheduled_on"])):
            raise ValidationError("a cleaning job cannot complete before its day")
        inspector = get_person(store, inspector_ref)
        if inspector["status"] != "active":
            raise ConflictError(f"inspector {inspector['code']} is not active")
        if int(inspector["id"]) == int(job["lead_id"]):
            raise ConflictError("the lead does not sign off their own clean")
        tasks = _tasks(store, int(job["id"]))
        unfinished = [t for t in tasks if t["status"] != "done"]
        if unfinished:
            names = ", ".join(
                f"{t['vehicle_number']} ({t['status']})" for t in unfinished
            )
            raise ConflictError(
                f"job {job['code']} cannot be signed off: {names}" " still to pass"
            )
        status = "completed" if quality_score >= MIN_QUALITY else "failed"
        outcome = note.strip()[:300]
        if status == "failed" and not outcome:
            outcome = f"quality score {quality_score} of 5 at sign-off"
        store.execute(
            "UPDATE cleaning_jobs SET status = ?, quality_score = ?,"
            " consumables_cents = ?, completed_on = ?, outcome_note = ?,"
            " inspector_id = ? WHERE id = ?",
            (
                status,
                quality_score,
                consumables_cents,
                on.isoformat(),
                outcome,
                inspector["id"],
                job["id"],
            ),
        )
        store.audit(
            actor,
            "cleaning.complete",
            "cleaning_job",
            int(job["id"]),
            {"code": job["code"], "status": status, "quality_score": quality_score},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def cancel_job(
    store: Store, actor: str | None, job_ref: str | int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="cancellation note", max_len=300)
    with store.write():
        job = get_job(store, job_ref)
        check_transition("cleaning job", str(job["status"]), "cancelled", JOB_STATUSES)
        store.execute(
            "UPDATE cleaning_jobs SET status = 'cancelled', outcome_note = ?"
            " WHERE id = ?",
            (note, job["id"]),
        )
        store.audit(
            actor,
            "cleaning.cancel",
            "cleaning_job",
            int(job["id"]),
            {"code": job["code"], "note": note},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def list_jobs(
    store: Store,
    *,
    formation_ref: str | int | None = None,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in JOB_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(JOB_STATUSES))}"
        )
    if kind is not None and kind not in JOB_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(JOB_KINDS)}")
    sql = "SELECT * FROM cleaning_jobs WHERE 1 = 1"
    params: list[Any] = []
    if formation_ref is not None:
        sql += " AND formation_id = ?"
        params.append(get_formation(store, formation_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if on is not None:
        sql += " AND scheduled_on = ?"
        params.append(on.isoformat())
    sql += " ORDER BY scheduled_on, window_start_min, code"
    return [_job_view(store, r) for r in store.all(sql, tuple(params))]


def show_job(store: Store, ref: str | int) -> dict[str, Any]:
    return _job_view(store, get_job(store, ref))


def formation_cleanliness(
    store: Store, formation_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    formation = get_formation(store, formation_ref)
    last = store.one(
        "SELECT * FROM cleaning_jobs WHERE formation_id = ?"
        " AND status = 'completed' AND kind IN ('turnaround', 'deep')"
        " AND completed_on <= ? ORDER BY completed_on DESC, id DESC",
        (formation["id"], on.isoformat()),
    )
    clean = bool(
        last
        and date.fromisoformat(str(last["completed_on"]))
        >= on - timedelta(days=CLEAN_WITHIN_DAYS)
    )
    return {
        "formation": formation["code"],
        "on": on.isoformat(),
        "clean": clean,
        "last_completed_job": last["code"] if last else None,
        "last_completed_on": last["completed_on"] if last else None,
        "last_kind": last["kind"] if last else None,
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    jobs = list_jobs(store)
    overdue = [
        j
        for j in jobs
        if j["status"] in ("scheduled", "in_progress")
        and str(j["scheduled_on"]) < on.isoformat()
    ]
    tomorrow = on + timedelta(days=1)
    services = store.all(
        "SELECT s.code AS code, f.code AS formation, f.id AS formation_id"
        " FROM services s JOIN formations f ON f.id = s.formation_id"
        " WHERE s.service_date = ? AND s.status IN ('planned', 'confirmed')"
        " ORDER BY s.depart_min, s.code",
        (tomorrow.isoformat(),),
    )
    unclean = []
    for service in services:
        state = formation_cleanliness(store, int(service["formation_id"]), on=tomorrow)
        booked = store.one(
            "SELECT code FROM cleaning_jobs WHERE formation_id = ?"
            " AND scheduled_on IN (?, ?)"
            " AND status IN ('scheduled', 'in_progress', 'completed')",
            (service["formation_id"], on.isoformat(), tomorrow.isoformat()),
        )
        if not state["clean"] and booked is None:
            unclean.append(
                {"service": service["code"], "formation": service["formation"]}
            )
    never = store.all(
        "SELECT number FROM vehicles WHERE kind = 'carriage'"
        " AND status <> 'withdrawn' AND id NOT IN"
        " (SELECT vehicle_id FROM cleaning_tasks WHERE status = 'done')"
        " ORDER BY number"
    )
    return {
        "on": on.isoformat(),
        "overdue_jobs": overdue,
        "unclean_for_tomorrow": unclean,
        "never_cleaned_carriages": [str(r["number"]) for r in never],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    jobs = list_jobs(store)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for job in jobs:
        by_status[str(job["status"])] = by_status.get(str(job["status"]), 0) + 1
        by_kind[str(job["kind"])] = by_kind.get(str(job["kind"]), 0) + 1
    scored = [j for j in jobs if j["quality_score"] is not None]
    tasks = store.one(
        "SELECT COALESCE(SUM(attempts), 0) AS attempts,"
        " SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed"
        " FROM cleaning_tasks"
    )
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "jobs": len(jobs),
        "by_status": by_status,
        "by_kind": by_kind,
        "average_quality": (
            round(sum(int(j["quality_score"]) for j in scored) / len(scored), 2)
            if scored
            else None
        ),
        "consumables_cents": sum(int(j["consumables_cents"]) for j in jobs),
        "task_attempts": int(tasks["attempts"]) if tasks else 0,
        "tasks_failed": int(tasks["failed"] or 0) if tasks else 0,
        "overdue_jobs": [j["code"] for j in due["overdue_jobs"]],
        "unclean_for_tomorrow": due["unclean_for_tomorrow"],
        "never_cleaned_carriages": due["never_cleaned_carriages"],
    }
