"""CLI handlers for carriage cleaning and turnaround."""

from __future__ import annotations

import argparse
from typing import Any

from . import cleaning
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _schedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.schedule_job(
        store,
        args.actor,
        formation_ref=args.formation,
        kind=args.kind,
        scheduled_on=parse_date(args.date),
        window_start_min=parse_time_minutes(args.from_time),
        window_end_min=parse_time_minutes(args.to_time),
        lead_ref=args.lead,
        team_size=args.team or 2,
        service_ref=args.service,
    )


def _start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.start_job(store, args.actor, args.job, on=optional_on(args))


def _task(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.record_task(
        store,
        args.actor,
        args.job,
        vehicle_ref=args.vehicle,
        cleaned_by_ref=args.by,
        passed=not args.fail,
        note=args.note or "",
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.complete_job(
        store,
        args.actor,
        args.job,
        inspector_ref=args.inspector,
        quality_score=args.quality,
        consumables_cents=(
            parse_money_cents(args.consumables) if args.consumables else 0
        ),
        on=optional_on(args),
        note=args.note or "",
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.cancel_job(store, args.actor, args.job, note=args.note)


def _jobs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = cleaning.list_jobs(
        store,
        formation_ref=args.formation,
        status=args.status,
        kind=args.kind,
        on=optional_on(args),
    )
    return {"jobs": rows, "count": len(rows)}


def _job(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.show_job(store, args.job)


def _cleanliness(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.formation_cleanliness(store, args.formation, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cleaning.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("cleaning", help="carriage cleaning and turnaround")
    sub = cmd.add_subparsers(dest="cleaning_command", required=True)

    schedule = sub.add_parser("schedule", help="schedule a cleaning job")
    schedule.add_argument("--formation", required=True)
    schedule.add_argument("--kind", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--from", dest="from_time", required=True, help="HH:MM")
    schedule.add_argument("--to", dest="to_time", required=True, help="HH:MM")
    schedule.add_argument("--lead", required=True)
    schedule.add_argument("--team", type=int)
    schedule.add_argument("--service")
    schedule.set_defaults(handler=_schedule)

    start = sub.add_parser("start", help="start a scheduled job")
    start.add_argument("job")
    start.add_argument("--on")
    start.set_defaults(handler=_start)

    task = sub.add_parser("task", help="record one vehicle cleaned or failed")
    task.add_argument("job")
    task.add_argument("--vehicle", required=True)
    task.add_argument("--by", required=True)
    task.add_argument("--fail", action="store_true")
    task.add_argument("--note")
    task.set_defaults(handler=_task)

    complete = sub.add_parser("complete", help="inspect and sign a job off")
    complete.add_argument("job")
    complete.add_argument("--inspector", required=True)
    complete.add_argument("--quality", type=int, required=True, help="1-5")
    complete.add_argument("--consumables")
    complete.add_argument("--on")
    complete.add_argument("--note")
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel a job")
    cancel.add_argument("job")
    cancel.add_argument("--note", required=True)
    cancel.set_defaults(handler=_cancel)

    jobs = sub.add_parser("jobs", help="list cleaning jobs")
    jobs.add_argument("--formation")
    jobs.add_argument("--status")
    jobs.add_argument("--kind")
    jobs.add_argument("--on")
    jobs.set_defaults(handler=_jobs)

    job = sub.add_parser("job", help="show one cleaning job")
    job.add_argument("job")
    job.set_defaults(handler=_job)

    cleanliness = sub.add_parser("cleanliness", help="is a formation clean?")
    cleanliness.add_argument("formation")
    cleanliness.add_argument("--on")
    cleanliness.set_defaults(handler=_cleanliness)

    due = sub.add_parser("due", help="overdue, unclean tomorrow, never cleaned")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="cleaning totals and quality")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
