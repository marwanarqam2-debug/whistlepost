"""Paintshop: liveries, paint batches, booths and repaint jobs.

A heritage carriage in fresh crimson lake is the photograph every
visitor takes home, and the paintshop is where that finish is
earned: weeks of stripping, filling, priming and lining in a booth
that only holds one vehicle at a time.  This module keeps that
work honest.  A livery is the recorded scheme -- body, lining,
roof and underframe colours and the signwriting it carries -- so a
repaint reproduces a scheme rather than somebody's memory of one,
and a retired livery starts no new job.  Paint arrives in batches
with a shelf life; a batch past its expiry, quarantined, empty or
disposed of is never drawn on, using paint decrements the tin, and
the paint type must suit the stage: primer on the primer stage,
lining enamel for the lining and the signwriting.

A job paints one vehicle or one locomotive, never both, and a
vehicle carries only one live job at a time.  Each job type lays
down its own stage sequence, worked in order; only lining and
signwriting may be skipped, with a reason, and QC is never
skipped.  A job completes only with every stage closed, QC done
and a name signing the work off.  Booth bookings clash-check, the
booth must be long enough for what goes into it, and an
out-of-service booth takes no bookings.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

from .errors import ConflictError, ValidationError
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, now_iso
from .store import get_record as _get
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int

LIVERY_STATUSES = ("active", "retired")
PAINT_TYPES = ("primer", "undercoat", "topcoat", "lining", "varnish")
BATCH_STATUSES = ("in_stock", "quarantined", "empty", "disposed")
BOOTH_STATUSES = ("in_service", "out_of_service")
JOB_TYPES = ("full_repaint", "touch_up", "lining_only", "signwriting_only")
JOB_STATUSES = ("planned", "in_progress", "on_hold", "completed", "cancelled")
ACTIVE_JOB_STATUSES = ("planned", "in_progress", "on_hold")
STAGES = (
    "strip",
    "prep",
    "primer",
    "undercoat",
    "topcoat",
    "lining",
    "signwriting",
    "varnish",
    "qc",
)
STAGE_STATUSES = ("pending", "in_progress", "done", "skipped")
BOOKING_STATUSES = ("booked", "cancelled", "completed")
STAGE_SEQUENCE = {
    "full_repaint": STAGES,
    "touch_up": ("prep", "undercoat", "topcoat", "qc"),
    "lining_only": ("prep", "lining", "varnish", "qc"),
    "signwriting_only": ("prep", "signwriting", "varnish", "qc"),
}
SKIPPABLE_STAGES = ("lining", "signwriting")
STAGE_PAINT_TYPES: dict[str, tuple[str, ...]] = {
    "primer": ("primer",),
    "undercoat": ("undercoat",),
    "topcoat": ("topcoat",),
    "lining": ("lining",),
    "signwriting": ("lining",),
    "varnish": ("varnish",),
}
JOB_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "on_hold", "cancelled"),
    "in_progress": ("on_hold", "completed", "cancelled"),
    "on_hold": ("planned", "in_progress", "cancelled"),
    "completed": (),
    "cancelled": (),
}


def get_livery(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "paint_liveries", ref, "livery")


def get_batch(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "paint_batches", ref, "paint batch")


def get_booth(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "paint_booths", ref, "paint booth")


def get_job(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "paint_jobs", ref, "paint job")


def _add_months(day: date, months: int) -> date:
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _livery_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "era": row["era"] or None,
        "body_colour": row["body_colour"],
        "lining_colour": row["lining_colour"] or None,
        "roof_colour": row["roof_colour"] or None,
        "underframe_colour": row["underframe_colour"] or None,
        "signwriting_text": row["signwriting_text"] or None,
        "status": row["status"],
    }


def _batch_view(row: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return {
        "id": row["id"],
        "code": row["code"],
        "colour_name": row["colour_name"],
        "paint_type": row["paint_type"],
        "supplier": row["supplier"] or None,
        "received_on": row["received_on"],
        "shelf_life_months": row["shelf_life_months"],
        "expires_on": row["expires_on"],
        "volume_ml": row["volume_ml"],
        "remaining_ml": row["remaining_ml"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "status": row["status"],
        "expired": str(row["expires_on"]) < on.isoformat(),
    }


def _booth_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "length_m": row["length_m"],
        "status": row["status"],
    }


def _subject(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    if row["vehicle_id"] is not None:
        subject, kind = get_vehicle(store, int(row["vehicle_id"])), "vehicle"
    else:
        subject = get_locomotive(store, int(row["locomotive_id"]))
        kind = "locomotive"
    return {
        "subject_kind": kind,
        "subject": subject["number"],
        "subject_type": subject["kind"],
        "subject_length_m": subject["length_m"],
        "subject_status": subject["status"],
    }


def _stages(store: Store, job_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM paint_job_stages WHERE job_id = ?" " ORDER BY position",
        (job_id,),
    )


def _stage_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "stage": row["stage"],
        "position": row["position"],
        "status": row["status"],
        "started_on": row["started_on"],
        "finished_on": row["finished_on"],
        "done_by": row["done_by"] or None,
        "skip_reason": row["skip_reason"] or None,
    }


def _job_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    stages = _stages(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        **_subject(store, row),
        "livery": get_livery(store, int(row["livery_id"]))["code"],
        "job_type": row["job_type"],
        "status": row["status"],
        "planned_start_on": row["planned_start_on"],
        "planned_finish_on": row["planned_finish_on"],
        "started_on": row["started_on"],
        "completed_on": row["completed_on"],
        "signed_off_by": row["signed_off_by"] or None,
        "estimated_cost_cents": row["estimated_cost_cents"],
        "estimated_cost": format_money(int(row["estimated_cost_cents"])),
        "stages_done": sum(1 for s in stages if s["status"] == "done"),
        "stages_total": len(stages),
        "current_stage": next(
            (s["stage"] for s in stages if s["status"] == "in_progress"), None
        ),
        "notes": row["notes"] or None,
    }


def add_livery(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    body_colour: str,
    era: str = "",
    lining_colour: str = "",
    roof_colour: str = "",
    underframe_colour: str = "",
    signwriting_text: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="livery code")
    name = require_text(name, what="livery name", max_len=120)
    body_colour = require_text(body_colour, what="body colour", max_len=80)
    with store.write():
        if store.one("SELECT id FROM paint_liveries WHERE code = ?", (code,)):
            raise ConflictError(f"livery code {code} already exists")
        livery_id = store.execute(
            "INSERT INTO paint_liveries (code, name, era, body_colour,"
            " lining_colour, roof_colour, underframe_colour, signwriting_text,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                era.strip(),
                body_colour,
                lining_colour.strip(),
                roof_colour.strip(),
                underframe_colour.strip(),
                signwriting_text.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor, "paintshop.livery_add", "paint_livery", livery_id, {"code": code}
        )
        return _livery_view(get_livery(store, livery_id))


def retire_livery(
    store: Store, actor: str | None, ref: Ref, *, reason: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_livery(store, ref)
        if row["status"] == "retired":
            raise ConflictError(f"livery {row['code']} is already retired")
        live = store.one(
            "SELECT code FROM paint_jobs WHERE livery_id = ? AND status IN"
            " ('planned', 'in_progress', 'on_hold') LIMIT 1",
            (row["id"],),
        )
        if live:
            raise ConflictError(
                f"livery {row['code']} is in use on live job"
                f" {live['code']}; it is retired when that"
                " job closes"
            )
        store.execute(
            "UPDATE paint_liveries SET status = 'retired'" " WHERE id = ?", (row["id"],)
        )
        store.audit(
            actor,
            "paintshop.livery_retire",
            "paint_livery",
            int(row["id"]),
            {"code": row["code"], "reason": reason.strip()},
        )
        return _livery_view(get_livery(store, int(row["id"])))


def list_liveries(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, LIVERY_STATUSES, "status")
    rows = store.all("SELECT * FROM paint_liveries ORDER BY code")
    return [_livery_view(r) for r in rows if status is None or r["status"] == status]


def add_batch(
    store: Store,
    actor: str | None,
    *,
    code: str,
    colour_name: str,
    paint_type: str,
    received_on: date,
    shelf_life_months: int,
    volume_ml: int,
    supplier: str = "",
    expires_on: date | None = None,
    cost_cents: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="paint batch code")
    colour_name = require_text(colour_name, what="colour name", max_len=80)
    require_choice(paint_type, PAINT_TYPES, "paint type")
    require_int_range(shelf_life_months, what="shelf life months", low=1, high=120)
    require_int_range(volume_ml, what="volume_ml", low=1, high=1_000_000)
    require_int_range(cost_cents, what="cost_cents", low=0, high=100_000_000)
    expires = expires_on or _add_months(received_on, shelf_life_months)
    if expires <= received_on:
        raise ValidationError("the batch expires before it was received")
    with store.write():
        if store.one("SELECT id FROM paint_batches WHERE code = ?", (code,)):
            raise ConflictError(f"paint batch code {code} already exists")
        batch_id = store.execute(
            "INSERT INTO paint_batches (code, colour_name, paint_type, supplier,"
            " received_on, shelf_life_months, expires_on, volume_ml,"
            " remaining_ml, cost_cents, status, created_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'in_stock', ?)",
            (
                code,
                colour_name,
                paint_type,
                supplier.strip(),
                received_on.isoformat(),
                shelf_life_months,
                expires.isoformat(),
                volume_ml,
                volume_ml,
                cost_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "paintshop.batch_add",
            "paint_batch",
            batch_id,
            {"code": code, "paint_type": paint_type},
        )
        return _batch_view(get_batch(store, batch_id), received_on)


def list_batches(
    store: Store,
    *,
    status: str | None = None,
    paint_type: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, BATCH_STATUSES, "status")
    if paint_type is not None:
        require_choice(paint_type, PAINT_TYPES, "paint type")
    rows = store.all("SELECT * FROM paint_batches ORDER BY expires_on, code")
    return [
        _batch_view(r, on)
        for r in rows
        if (status is None or r["status"] == status)
        and (paint_type is None or r["paint_type"] == paint_type)
    ]


def quarantine_batch(
    store: Store, actor: str | None, ref: Ref, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="quarantine reason")
    with store.write():
        row = get_batch(store, ref)
        if row["status"] != "in_stock":
            raise ConflictError(
                f"batch {row['code']} is {row['status']}; only"
                " an in-stock batch is quarantined"
            )
        store.execute(
            "UPDATE paint_batches SET status = 'quarantined'" " WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "paintshop.batch_quarantine",
            "paint_batch",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _batch_view(get_batch(store, int(row["id"])))


def add_booth(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    length_m: int,
    status: str = "in_service",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="paint booth code")
    name = require_text(name, what="booth name", max_len=120)
    require_int_range(length_m, what="length_m", low=2, high=80)
    require_choice(status, BOOTH_STATUSES, "status")
    with store.write():
        if store.one("SELECT id FROM paint_booths WHERE code = ?", (code,)):
            raise ConflictError(f"paint booth code {code} already exists")
        booth_id = store.execute(
            "INSERT INTO paint_booths (code, name, length_m, status, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (code, name, length_m, status, now_iso()),
        )
        store.audit(
            actor, "paintshop.booth_add", "paint_booth", booth_id, {"code": code}
        )
        return _booth_view(get_booth(store, booth_id))


def list_booths(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, BOOTH_STATUSES, "status")
    rows = store.all("SELECT * FROM paint_booths ORDER BY code")
    return [_booth_view(r) for r in rows if status is None or r["status"] == status]


def add_job(
    store: Store,
    actor: str | None,
    *,
    code: str,
    livery_ref: Ref,
    job_type: str,
    vehicle_ref: Ref | None = None,
    locomotive_ref: Ref | None = None,
    planned_start_on: date | None = None,
    planned_finish_on: date | None = None,
    estimated_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="paint job code")
    require_choice(job_type, JOB_TYPES, "job type")
    require_int_range(
        estimated_cost_cents, what="estimated_cost_cents", low=0, high=100_000_000
    )
    if (vehicle_ref is None) == (locomotive_ref is None):
        raise ValidationError("a paint job paints exactly one vehicle" " or locomotive")
    if planned_start_on and planned_finish_on and planned_finish_on < planned_start_on:
        raise ValidationError("planned finish is before planned start")
    with store.write():
        if store.one("SELECT id FROM paint_jobs WHERE code = ?", (code,)):
            raise ConflictError(f"paint job code {code} already exists")
        livery = get_livery(store, livery_ref)
        if livery["status"] == "retired":
            raise ConflictError(
                f"livery {livery['code']} is retired; it starts" " no new job"
            )
        if vehicle_ref is not None:
            subject, column = get_vehicle(store, vehicle_ref), "vehicle_id"
        else:
            subject = get_locomotive(store, locomotive_ref)  # type: ignore[arg-type]
            column = "locomotive_id"
        if subject["status"] == "withdrawn":
            raise ConflictError(
                f"{subject['number']} is withdrawn; it is not" " repainted"
            )
        live = store.one(
            f"SELECT code FROM paint_jobs WHERE {column} = ?"  # noqa: S608
            " AND status IN ('planned', 'in_progress', 'on_hold') LIMIT 1",
            (subject["id"],),
        )
        if live:
            raise ConflictError(
                f"{subject['number']} already has live paint" f" job {live['code']}"
            )
        job_id = store.execute(
            "INSERT INTO paint_jobs (code, vehicle_id, locomotive_id, livery_id,"
            " job_type, status, planned_start_on, planned_finish_on,"
            " estimated_cost_cents, notes, created_at) VALUES"
            " (?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?)",
            (
                code,
                subject["id"] if column == "vehicle_id" else None,
                subject["id"] if column == "locomotive_id" else None,
                livery["id"],
                job_type,
                planned_start_on.isoformat() if planned_start_on else None,
                planned_finish_on.isoformat() if planned_finish_on else None,
                estimated_cost_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        for position, stage in enumerate(STAGE_SEQUENCE[job_type], start=1):
            store.execute(
                "INSERT INTO paint_job_stages (job_id, stage, position, status,"
                " created_at) VALUES (?, ?, ?, 'pending', ?)",
                (job_id, stage, position, now_iso()),
            )
        store.audit(
            actor,
            "paintshop.job_add",
            "paint_job",
            job_id,
            {"code": code, "job_type": job_type, "subject": subject["number"]},
        )
        return _job_view(store, get_job(store, job_id))


def list_jobs(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, JOB_STATUSES, "status")
    rows = store.all("SELECT * FROM paint_jobs ORDER BY code")
    return [
        _job_view(store, r) for r in rows if status is None or r["status"] == status
    ]


def show_job(store: Store, ref: Ref) -> dict[str, Any]:
    row = get_job(store, ref)
    view = _job_view(store, row)
    view["stages"] = [_stage_view(s) for s in _stages(store, int(row["id"]))]
    view["bookings"] = [
        {
            "id": b["id"],
            "booth": b["booth_code"],
            "from_date": b["from_date"],
            "to_date": b["to_date"],
            "status": b["status"],
        }
        for b in store.all(
            "SELECT b.*, bo.code AS booth_code FROM paint_booth_bookings b"
            " JOIN paint_booths bo ON bo.id = b.booth_id WHERE b.job_id = ?"
            " ORDER BY b.from_date, b.id",
            (row["id"],),
        )
    ]
    view["batch_uses"] = [
        {
            "batch": u["batch_code"],
            "stage": u["stage"],
            "used_on": u["used_on"],
            "volume_ml": u["volume_ml"],
            "used_by": u["used_by"],
        }
        for u in store.all(
            "SELECT u.*, ba.code AS batch_code FROM paint_batch_uses u"
            " JOIN paint_batches ba ON ba.id = u.batch_id WHERE u.job_id = ?"
            " ORDER BY u.used_on, u.id",
            (row["id"],),
        )
    ]
    return view


def _live_job(
    store: Store, ref: Ref, *, for_stage_work: bool = False
) -> dict[str, Any]:
    row = get_job(store, ref)
    if row["status"] in ("completed", "cancelled"):
        raise ConflictError(f"job {row['code']} is {row['status']}; it is closed")
    if for_stage_work and row["status"] == "on_hold":
        raise ConflictError(f"job {row['code']} is on hold; stage work waits")
    return row


def _stage_row(store: Store, job: dict[str, Any], stage: str) -> dict[str, Any]:
    require_choice(stage, STAGES, "stage")
    row = store.one(
        "SELECT * FROM paint_job_stages WHERE job_id = ?" " AND stage = ?",
        (job["id"], stage),
    )
    if row is None:
        raise ValidationError(
            f"job {job['code']} ({job['job_type']}) has no" f" {stage} stage"
        )
    return row


def _earlier_open(store: Store, job_id: int, position: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM paint_job_stages WHERE job_id = ? AND position < ?"
        " AND status NOT IN ('done', 'skipped') ORDER BY position LIMIT 1",
        (job_id, position),
    )


def _check_earlier_closed(
    store: Store, job: dict[str, Any], row: dict[str, Any], stage: str
) -> None:
    earlier = _earlier_open(store, int(job["id"]), int(row["position"]))
    if earlier:
        raise ConflictError(
            f"the {earlier['stage']} stage comes before {stage}"
            f" and is {earlier['status']}; stages are worked"
            " in order"
        )


def start_stage(
    store: Store, actor: str | None, ref: Ref, stage: str, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        job = _live_job(store, ref, for_stage_work=True)
        row = _stage_row(store, job, stage)
        if row["status"] != "pending":
            raise ConflictError(
                f"the {stage} stage of job {job['code']} is" f" {row['status']}"
            )
        _check_earlier_closed(store, job, row, stage)
        store.execute(
            "UPDATE paint_job_stages SET status = 'in_progress',"
            " started_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        if job["status"] == "planned":
            store.execute(
                "UPDATE paint_jobs SET status = 'in_progress',"
                " started_on = COALESCE(started_on, ?) WHERE id = ?",
                (on.isoformat(), job["id"]),
            )
        store.audit(
            actor,
            "paintshop.stage_start",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "stage": stage},
        )
        return show_job(store, int(job["id"]))


def finish_stage(
    store: Store,
    actor: str | None,
    ref: Ref,
    stage: str,
    *,
    done_by: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        job = _live_job(store, ref, for_stage_work=True)
        row = _stage_row(store, job, stage)
        if row["status"] != "in_progress":
            raise ConflictError(
                f"the {stage} stage of job {job['code']} is"
                f" {row['status']}; only a started stage is"
                " finished"
            )
        if row["started_on"] and on.isoformat() < str(row["started_on"]):
            raise ValidationError("the stage finishes before it started")
        store.execute(
            "UPDATE paint_job_stages SET status = 'done', finished_on = ?,"
            " done_by = ? WHERE id = ?",
            (on.isoformat(), done_by.strip() or actor, row["id"]),
        )
        store.audit(
            actor,
            "paintshop.stage_done",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "stage": stage},
        )
        return show_job(store, int(job["id"]))


def skip_stage(
    store: Store, actor: str | None, ref: Ref, stage: str, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="skip reason")
    with store.write():
        job = _live_job(store, ref, for_stage_work=True)
        row = _stage_row(store, job, stage)
        if stage == "qc":
            raise ConflictError("QC is never skipped")
        if stage not in SKIPPABLE_STAGES:
            raise ConflictError(
                f"the {stage} stage is not skipped; only lining"
                " and signwriting may be"
            )
        if row["status"] != "pending":
            raise ConflictError(
                f"the {stage} stage of job {job['code']} is" f" {row['status']}"
            )
        _check_earlier_closed(store, job, row, stage)
        store.execute(
            "UPDATE paint_job_stages SET status = 'skipped',"
            " skip_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "paintshop.stage_skip",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "stage": stage, "reason": reason},
        )
        return show_job(store, int(job["id"]))


def use_batch(
    store: Store,
    actor: str | None,
    ref: Ref,
    batch_ref: Ref,
    *,
    stage: str,
    volume_ml: int,
    used_by: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(volume_ml, what="volume_ml", low=1, high=1_000_000)
    on = on or date.today()
    with store.write():
        job = _live_job(store, ref, for_stage_work=True)
        row = _stage_row(store, job, stage)
        if row["status"] != "in_progress":
            raise ConflictError(
                f"the {stage} stage of job {job['code']} is"
                f" {row['status']}; paint is drawn only on a"
                " stage in progress"
            )
        batch = get_batch(store, batch_ref)
        allowed = STAGE_PAINT_TYPES.get(stage, ())
        if batch["paint_type"] not in allowed:
            raise ConflictError(
                f"batch {batch['code']} is {batch['paint_type']} paint; the"
                f" {stage} stage takes"
                f" {' or '.join(allowed) if allowed else 'no paint'}"
            )
        if batch["status"] != "in_stock":
            raise ConflictError(
                f"batch {batch['code']} is {batch['status']};" " it is not drawn on"
            )
        if on.isoformat() > str(batch["expires_on"]):
            raise ConflictError(
                f"batch {batch['code']} expired on" f" {batch['expires_on']}"
            )
        if volume_ml > int(batch["remaining_ml"]):
            raise ConflictError(
                f"batch {batch['code']} holds"
                f" {batch['remaining_ml']}ml; {volume_ml}ml"
                " cannot be drawn from it"
            )
        remaining = int(batch["remaining_ml"]) - volume_ml
        use_id = store.execute(
            "INSERT INTO paint_batch_uses (job_id, batch_id, stage, used_on,"
            " volume_ml, used_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                job["id"],
                batch["id"],
                stage,
                on.isoformat(),
                volume_ml,
                used_by.strip() or actor,
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE paint_batches SET remaining_ml = ?, status = ? WHERE id = ?",
            (remaining, "empty" if remaining == 0 else "in_stock", batch["id"]),
        )
        store.audit(
            actor,
            "paintshop.batch_use",
            "paint_job",
            int(job["id"]),
            {
                "code": job["code"],
                "batch": batch["code"],
                "stage": stage,
                "volume_ml": volume_ml,
            },
        )
        return {
            "id": use_id,
            "job": job["code"],
            "batch": batch["code"],
            "stage": stage,
            "used_on": on.isoformat(),
            "volume_ml": volume_ml,
            "remaining_ml": remaining,
            "batch_status": "empty" if remaining == 0 else "in_stock",
        }


def book_booth(
    store: Store,
    actor: str | None,
    booth_ref: Ref,
    ref: Ref,
    *,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if to_date < from_date:
        raise ValidationError("booking end is before its start")
    with store.write():
        booth = get_booth(store, booth_ref)
        job = _live_job(store, ref)
        if booth["status"] != "in_service":
            raise ConflictError(
                f"booth {booth['code']} is out of service; it" " takes no bookings"
            )
        subject = _subject(store, job)
        if int(booth["length_m"]) < int(subject["subject_length_m"]):
            raise ConflictError(
                f"booth {booth['code']} is {booth['length_m']}m;"
                f" {subject['subject']} is"
                f" {subject['subject_length_m']}m and does"
                " not fit"
            )
        if job["planned_start_on"] and from_date.isoformat() < str(
            job["planned_start_on"]
        ):
            raise ConflictError(
                f"the booking starts before job {job['code']}"
                " is planned to start"
                f" ({job['planned_start_on']})"
            )
        if job["planned_finish_on"] and to_date.isoformat() > str(
            job["planned_finish_on"]
        ):
            raise ConflictError(
                f"the booking ends after job {job['code']} is"
                " planned to finish"
                f" ({job['planned_finish_on']})"
            )
        clash = store.one(
            "SELECT b.*, j.code AS job_code FROM paint_booth_bookings b"
            " JOIN paint_jobs j ON j.id = b.job_id WHERE b.booth_id = ?"
            " AND b.status = 'booked' AND b.from_date <= ? AND b.to_date >= ?"
            " LIMIT 1",
            (booth["id"], to_date.isoformat(), from_date.isoformat()),
        )
        if clash:
            raise ConflictError(
                f"booth {booth['code']} is booked for job"
                f" {clash['job_code']} {clash['from_date']} to"
                f" {clash['to_date']}"
            )
        booking_id = store.execute(
            "INSERT INTO paint_booth_bookings (booth_id, job_id, from_date,"
            " to_date, status, created_at) VALUES (?, ?, ?, ?, 'booked', ?)",
            (
                booth["id"],
                job["id"],
                from_date.isoformat(),
                to_date.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "paintshop.booth_book",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "booth": booth["code"], "booking_id": booking_id},
        )
        return {
            "id": booking_id,
            "booth": booth["code"],
            "job": job["code"],
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
            "status": "booked",
        }


def cancel_booth_booking(
    store: Store, actor: str | None, booking_id: int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = store.one(
            "SELECT b.*, bo.code AS booth_code, j.code AS job_code"
            " FROM paint_booth_bookings b JOIN paint_booths bo"
            " ON bo.id = b.booth_id JOIN paint_jobs j ON j.id = b.job_id"
            " WHERE b.id = ?",
            (booking_id,),
        )
        if row is None:
            raise ValidationError(f"no such booth booking: {booking_id!r}")
        if row["status"] != "booked":
            raise ConflictError(
                f"booking {booking_id} is {row['status']}; it" " is not cancelled"
            )
        store.execute(
            "UPDATE paint_booth_bookings SET status = 'cancelled'" " WHERE id = ?",
            (booking_id,),
        )
        store.audit(
            actor,
            "paintshop.booth_cancel",
            "paint_job",
            int(row["job_id"]),
            {"code": row["job_code"], "booking_id": booking_id},
        )
        return {
            "id": booking_id,
            "booth": row["booth_code"],
            "job": row["job_code"],
            "from_date": row["from_date"],
            "to_date": row["to_date"],
            "status": "cancelled",
        }


def hold_job(store: Store, actor: str | None, ref: Ref) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        job = get_job(store, ref)
        check_transition("paint job", str(job["status"]), "on_hold", JOB_TRANSITIONS)
        store.execute(
            "UPDATE paint_jobs SET status = 'on_hold' WHERE id = ?", (job["id"],)
        )
        store.audit(
            actor,
            "paintshop.job_hold",
            "paint_job",
            int(job["id"]),
            {"code": job["code"]},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def resume_job(store: Store, actor: str | None, ref: Ref) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        job = get_job(store, ref)
        target = "in_progress" if job["started_on"] else "planned"
        check_transition("paint job", str(job["status"]), target, JOB_TRANSITIONS)
        store.execute(
            "UPDATE paint_jobs SET status = ? WHERE id = ?", (target, job["id"])
        )
        store.audit(
            actor,
            "paintshop.job_resume",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "to": target},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def complete_job(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    signed_off_by: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    signed_off_by = require_text(signed_off_by, what="sign-off name", max_len=80)
    on = on or date.today()
    with store.write():
        job = get_job(store, ref)
        if job["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"job {job['code']} is {job['status']}; it is" " closed"
            )
        if job["status"] == "on_hold":
            raise ConflictError(f"job {job['code']} is on hold; resume it first")
        stages = _stages(store, int(job["id"]))
        open_stages = [
            s["stage"] for s in stages if s["status"] in ("pending", "in_progress")
        ]
        if open_stages:
            raise ConflictError(
                f"job {job['code']} still has open stages:" f" {', '.join(open_stages)}"
            )
        qc = next((s for s in stages if s["stage"] == "qc"), None)
        if qc is None or qc["status"] != "done":
            raise ConflictError(f"job {job['code']} has no completed QC stage")
        check_transition("paint job", str(job["status"]), "completed", JOB_TRANSITIONS)
        store.execute(
            "UPDATE paint_jobs SET status = 'completed', completed_on = ?,"
            " signed_off_by = ? WHERE id = ?",
            (on.isoformat(), signed_off_by, job["id"]),
        )
        store.execute(
            "UPDATE paint_booth_bookings SET status = 'completed'"
            " WHERE job_id = ? AND status = 'booked'",
            (job["id"],),
        )
        store.audit(
            actor,
            "paintshop.job_complete",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "signed_off_by": signed_off_by},
        )
        return show_job(store, int(job["id"]))


def cancel_job(
    store: Store, actor: str | None, ref: Ref, *, reason: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        job = get_job(store, ref)
        check_transition("paint job", str(job["status"]), "cancelled", JOB_TRANSITIONS)
        notes = (
            f"{job['notes']} cancelled: {reason.strip()}".strip()
            if reason.strip()
            else job["notes"]
        )
        store.execute(
            "UPDATE paint_jobs SET status = 'cancelled', notes = ?" " WHERE id = ?",
            (notes, job["id"]),
        )
        store.execute(
            "UPDATE paint_booth_bookings SET status = 'cancelled'"
            " WHERE job_id = ? AND status = 'booked'",
            (job["id"],),
        )
        store.audit(
            actor,
            "paintshop.job_cancel",
            "paint_job",
            int(job["id"]),
            {"code": job["code"], "reason": reason.strip()},
        )
        return _job_view(store, get_job(store, int(job["id"])))


def paintshop_report(
    store: Store,
    *,
    from_date: date,
    to_date: date,
    within_days: int = 30,
    on: date | None = None,
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    require_int_range(within_days, what="within days", low=0, high=730)
    on = on or date.today()
    horizon = (on + timedelta(days=within_days)).isoformat()
    jobs = list_jobs(store)
    by_status: dict[str, int] = {}
    for job in jobs:
        by_status[str(job["status"])] = by_status.get(str(job["status"]), 0) + 1
    uses = store.all(
        "SELECT u.*, ba.code AS batch_code, ba.cost_cents,"
        " ba.volume_ml AS batch_volume_ml, j.code AS job_code"
        " FROM paint_batch_uses u JOIN paint_batches ba ON ba.id = u.batch_id"
        " JOIN paint_jobs j ON j.id = u.job_id"
        " WHERE u.used_on BETWEEN ? AND ? ORDER BY u.used_on, u.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    paint_cost = sum(
        round(int(u["volume_ml"]) * int(u["cost_cents"]) / int(u["batch_volume_ml"]))
        for u in uses
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "on": on.isoformat(),
        "within_days": within_days,
        "jobs": len(jobs),
        "jobs_by_status": by_status,
        "jobs_completed": sum(
            1
            for j in jobs
            if j["completed_on"]
            and from_date.isoformat() <= str(j["completed_on"]) <= to_date.isoformat()
        ),
        "batches_expiring": [
            b
            for b in list_batches(store, status="in_stock", on=on)
            if on.isoformat() <= str(b["expires_on"]) <= horizon
        ],
        "booth_bookings_upcoming": [
            {
                "id": b["id"],
                "booth": b["booth_code"],
                "job": b["job_code"],
                "from_date": b["from_date"],
                "to_date": b["to_date"],
            }
            for b in store.all(
                "SELECT b.*, bo.code AS booth_code, j.code AS job_code"
                " FROM paint_booth_bookings b JOIN paint_booths bo"
                " ON bo.id = b.booth_id JOIN paint_jobs j ON j.id = b.job_id"
                " WHERE b.status = 'booked' AND b.to_date >= ?"
                " ORDER BY b.from_date, b.id",
                (on.isoformat(),),
            )
        ],
        "paint_uses": len(uses),
        "paint_used_ml": sum(int(u["volume_ml"]) for u in uses),
        "paint_cost_cents": paint_cost,
        "paint_cost": format_money(paint_cost),
    }
