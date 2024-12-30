"""CLI handlers for the paintshop."""

from __future__ import annotations

import argparse
from typing import Any

from . import paintshop
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _livery_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.add_livery(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        body_colour=args.body_colour,
        era=args.era or "",
        lining_colour=args.lining_colour or "",
        roof_colour=args.roof_colour or "",
        underframe_colour=args.underframe_colour or "",
        signwriting_text=args.signwriting or "",
    )


def _livery_retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.retire_livery(
        store, args.actor, args.livery, reason=args.reason or ""
    )


def _liveries(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = paintshop.list_liveries(store, status=args.status)
    return {"liveries": rows, "count": len(rows)}


def _batch_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.add_batch(
        store,
        args.actor,
        code=args.code,
        colour_name=args.colour,
        paint_type=args.paint_type,
        supplier=args.supplier or "",
        received_on=parse_date(args.received_on),
        shelf_life_months=args.shelf_life_months,
        expires_on=parse_date(args.expires_on) if args.expires_on else None,
        volume_ml=args.volume_ml,
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
    )


def _batches(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = paintshop.list_batches(
        store, status=args.status, paint_type=args.paint_type, on=optional_on(args)
    )
    return {"batches": rows, "count": len(rows)}


def _batch_quarantine(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.quarantine_batch(store, args.actor, args.batch, reason=args.reason)


def _booth_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.add_booth(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        length_m=args.length_m,
        status=args.status,
    )


def _booths(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = paintshop.list_booths(store, status=args.status)
    return {"booths": rows, "count": len(rows)}


def _job_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.add_job(
        store,
        args.actor,
        code=args.code,
        livery_ref=args.livery,
        job_type=args.job_type,
        vehicle_ref=args.vehicle,
        locomotive_ref=args.locomotive,
        planned_start_on=(
            parse_date(args.planned_start) if args.planned_start else None
        ),
        planned_finish_on=(
            parse_date(args.planned_finish) if args.planned_finish else None
        ),
        estimated_cost_cents=(
            parse_money_cents(args.estimated_cost) if args.estimated_cost else 0
        ),
        notes=args.notes or "",
    )


def _jobs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = paintshop.list_jobs(store, status=args.status)
    return {"jobs": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.show_job(store, args.job)


def _stage_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.start_stage(
        store, args.actor, args.job, args.stage, on=optional_on(args)
    )


def _stage_done(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.finish_stage(
        store,
        args.actor,
        args.job,
        args.stage,
        done_by=args.done_by or "",
        on=optional_on(args),
    )


def _stage_skip(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.skip_stage(
        store, args.actor, args.job, args.stage, reason=args.reason
    )


def _use_batch(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.use_batch(
        store,
        args.actor,
        args.job,
        args.batch,
        stage=args.stage,
        volume_ml=args.volume_ml,
        used_by=args.used_by or "",
        on=optional_on(args),
    )


def _booth_book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.book_booth(
        store,
        args.actor,
        args.booth,
        args.job,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def _booth_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.cancel_booth_booking(store, args.actor, args.booking)


def _hold(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.hold_job(store, args.actor, args.job)


def _resume(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.resume_job(store, args.actor, args.job)


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.complete_job(
        store,
        args.actor,
        args.job,
        signed_off_by=args.signed_off_by,
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.cancel_job(store, args.actor, args.job, reason=args.reason or "")


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return paintshop.paintshop_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        within_days=args.within_days,
        on=optional_on(args),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "paintshop", help="liveries, paint batches, booths and repaint jobs"
    )
    sub = cmd.add_subparsers(dest="paintshop_command", required=True)

    p = sub.add_parser("livery-add", help="record a livery scheme")
    p.add_argument("code")
    p.add_argument("--name", required=True)
    p.add_argument("--body-colour", required=True)
    p.add_argument("--era")
    p.add_argument("--lining-colour")
    p.add_argument("--roof-colour")
    p.add_argument("--underframe-colour")
    p.add_argument("--signwriting")
    p.set_defaults(handler=_livery_add)

    p = sub.add_parser("livery-retire", help="retire a livery")
    p.add_argument("livery")
    p.add_argument("--reason")
    p.set_defaults(handler=_livery_retire)

    p = sub.add_parser("liveries", help="the livery register")
    p.add_argument("--status", choices=paintshop.LIVERY_STATUSES)
    p.set_defaults(handler=_liveries)

    p = sub.add_parser("batch-add", help="receive a paint batch")
    p.add_argument("code")
    p.add_argument("--colour", required=True)
    p.add_argument("--paint-type", choices=paintshop.PAINT_TYPES, required=True)
    p.add_argument("--supplier")
    p.add_argument("--received-on", required=True)
    p.add_argument("--shelf-life-months", type=int, required=True)
    p.add_argument("--expires-on")
    p.add_argument("--volume-ml", type=int, required=True)
    p.add_argument("--cost", help="batch cost, e.g. 120.50")
    p.set_defaults(handler=_batch_add)

    p = sub.add_parser("batches", help="paint in stock")
    p.add_argument("--status", choices=paintshop.BATCH_STATUSES)
    p.add_argument("--paint-type", choices=paintshop.PAINT_TYPES)
    p.add_argument("--on")
    p.set_defaults(handler=_batches)

    p = sub.add_parser("batch-quarantine", help="quarantine a paint batch")
    p.add_argument("batch")
    p.add_argument("--reason", required=True)
    p.set_defaults(handler=_batch_quarantine)

    p = sub.add_parser("booth-add", help="add a paint booth")
    p.add_argument("code")
    p.add_argument("--name", required=True)
    p.add_argument("--length-m", type=int, required=True)
    p.add_argument("--status", choices=paintshop.BOOTH_STATUSES, default="in_service")
    p.set_defaults(handler=_booth_add)

    p = sub.add_parser("booths", help="the paint booths")
    p.add_argument("--status", choices=paintshop.BOOTH_STATUSES)
    p.set_defaults(handler=_booths)

    p = sub.add_parser("job-add", help="plan a repaint job")
    p.add_argument("code")
    p.add_argument("--livery", required=True)
    p.add_argument("--job-type", choices=paintshop.JOB_TYPES, required=True)
    p.add_argument("--vehicle")
    p.add_argument("--locomotive")
    p.add_argument("--planned-start")
    p.add_argument("--planned-finish")
    p.add_argument("--estimated-cost")
    p.add_argument("--notes")
    p.set_defaults(handler=_job_add)

    p = sub.add_parser("jobs", help="repaint jobs")
    p.add_argument("--status", choices=paintshop.JOB_STATUSES)
    p.set_defaults(handler=_jobs)

    p = sub.add_parser("show", help="one job with stages, bookings and paint used")
    p.add_argument("job")
    p.set_defaults(handler=_show)

    for name, handler, help_text in (
        ("stage-start", _stage_start, "start a job stage"),
        ("stage-done", _stage_done, "finish a job stage"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("job")
        p.add_argument("stage", choices=paintshop.STAGES)
        if name == "stage-done":
            p.add_argument("--done-by")
        p.add_argument("--on")
        p.set_defaults(handler=handler)

    p = sub.add_parser("stage-skip", help="skip lining or signwriting, with a reason")
    p.add_argument("job")
    p.add_argument("stage", choices=paintshop.STAGES)
    p.add_argument("--reason", required=True)
    p.set_defaults(handler=_stage_skip)

    p = sub.add_parser("use-batch", help="draw paint from a batch on a stage")
    p.add_argument("job")
    p.add_argument("batch")
    p.add_argument("--stage", choices=paintshop.STAGES, required=True)
    p.add_argument("--volume-ml", type=int, required=True)
    p.add_argument("--used-by")
    p.add_argument("--on")
    p.set_defaults(handler=_use_batch)

    p = sub.add_parser("booth-book", help="book a booth for a job")
    p.add_argument("booth")
    p.add_argument("job")
    p.add_argument("--from", dest="from_date", required=True)
    p.add_argument("--to", dest="to_date", required=True)
    p.set_defaults(handler=_booth_book)

    p = sub.add_parser("booth-cancel", help="cancel a booth booking")
    p.add_argument("booking", type=int)
    p.set_defaults(handler=_booth_cancel)

    for name, handler, help_text in (
        ("hold", _hold, "put a job on hold"),
        ("resume", _resume, "resume a held job"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("job")
        p.set_defaults(handler=handler)

    p = sub.add_parser("complete", help="complete and sign off a job")
    p.add_argument("job")
    p.add_argument("--signed-off-by", required=True)
    p.add_argument("--on")
    p.set_defaults(handler=_complete)

    p = sub.add_parser("cancel", help="cancel a job")
    p.add_argument("job")
    p.add_argument("--reason")
    p.set_defaults(handler=_cancel)

    p = sub.add_parser("report", help="jobs, expiring paint, bookings and paint used")
    p.add_argument("--from", dest="from_date", required=True)
    p.add_argument("--to", dest="to_date", required=True)
    p.add_argument("--within-days", type=int, default=30)
    p.add_argument("--on")
    p.set_defaults(handler=_report)
