"""CLI handlers for defects and workshop jobs."""

from __future__ import annotations

import argparse
from typing import Any

from . import maintenance
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _defect_report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "defect": maintenance.report_defect(
            store,
            args.actor,
            title=args.title,
            severity=args.severity,
            locomotive=args.locomotive,
            vehicle=args.vehicle,
            reported_on=_on(args),
        )
    }


def _defect_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "defects": maintenance.list_defects(
            store, status=args.status, severity=args.severity
        )
    }


def _defect_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"defect": maintenance.show_defect(store, args.id)}


def _defect_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "defect": maintenance.set_defect_status(
            store,
            args.actor,
            args.id,
            args.status,
            resolution=args.resolution or "",
            on=_on(args),
        )
    }


def _job_create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "job": maintenance.create_job(
            store,
            args.actor,
            title=args.title,
            kind=args.kind,
            scheduled_on=parse_date(args.scheduled),
            locomotive=args.locomotive,
            vehicle=args.vehicle,
            defect_id=args.defect,
            cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        )
    }


def _job_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "jobs": maintenance.list_jobs(
            store,
            status=args.status,
            overdue_on=parse_date(args.overdue_on) if args.overdue_on else None,
        )
    }


def _job_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"job": maintenance.show_job(store, args.id)}


def _job_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "job": maintenance.set_job_status(
            store,
            args.actor,
            args.id,
            args.status,
            on=_on(args),
            cost_cents=parse_money_cents(args.cost) if args.cost else None,
            next_exam_due=parse_date(args.next_exam_due)
            if args.next_exam_due
            else None,
            resolution=args.resolution or "",
        )
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "maintenance": maintenance.maintenance_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
            on=_on(args),
        )
    }


def _asset_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--locomotive")
    parser.add_argument("--vehicle")


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    defect = subparsers.add_parser("defect", help="defects on locomotives/vehicles")
    defect_sub = defect.add_subparsers(dest="defect_command", required=True)

    report = defect_sub.add_parser("report", help="report a defect")
    report.add_argument("title")
    report.add_argument("--severity", choices=maintenance.SEVERITIES, required=True)
    _asset_args(report)
    report.add_argument("--on", help="reported date YYYY-MM-DD")
    report.set_defaults(handler=_defect_report)

    listing = defect_sub.add_parser("list", help="list defects")
    listing.add_argument("--status", choices=sorted(maintenance.DEFECT_STATUSES))
    listing.add_argument("--severity", choices=maintenance.SEVERITIES)
    listing.set_defaults(handler=_defect_list)

    show = defect_sub.add_parser("show", help="show one defect")
    show.add_argument("id", type=int)
    show.set_defaults(handler=_defect_show)

    status = defect_sub.add_parser("status", help="open/in_progress/resolved/deferred")
    status.add_argument("id", type=int)
    status.add_argument("status", choices=sorted(maintenance.DEFECT_STATUSES))
    status.add_argument("--resolution")
    status.add_argument("--on")
    status.set_defaults(handler=_defect_status)

    job = subparsers.add_parser("job", help="workshop jobs")
    job_sub = job.add_subparsers(dest="job_command", required=True)

    create = job_sub.add_parser("create", help="plan a workshop job")
    create.add_argument("title")
    create.add_argument("--kind", choices=maintenance.JOB_KINDS, required=True)
    create.add_argument("--scheduled", required=True, help="YYYY-MM-DD")
    _asset_args(create)
    create.add_argument("--defect", type=int)
    create.add_argument("--cost", help="estimated cost e.g. 450.00")
    create.set_defaults(handler=_job_create)

    listing = job_sub.add_parser("list", help="list workshop jobs")
    listing.add_argument("--status", choices=sorted(maintenance.JOB_STATUSES))
    listing.add_argument("--overdue-on", help="only jobs overdue on this date")
    listing.set_defaults(handler=_job_list)

    show = job_sub.add_parser("show", help="show one job")
    show.add_argument("id", type=int)
    show.set_defaults(handler=_job_show)

    status = job_sub.add_parser("status", help="in_progress/completed/cancelled")
    status.add_argument("id", type=int)
    status.add_argument("status", choices=sorted(maintenance.JOB_STATUSES))
    status.add_argument("--on", help="completion date")
    status.add_argument("--cost", help="final cost")
    status.add_argument("--next-exam-due", help="exam jobs: new exam due date")
    status.add_argument("--resolution", help="defect resolution text")
    status.set_defaults(handler=_job_status)

    report_cmd = job_sub.add_parser("report", help="open defects, overdue, spend")
    report_cmd.add_argument("--from", dest="from_date", required=True)
    report_cmd.add_argument("--to", dest="to_date", required=True)
    report_cmd.add_argument("--on")
    report_cmd.set_defaults(handler=_report)
