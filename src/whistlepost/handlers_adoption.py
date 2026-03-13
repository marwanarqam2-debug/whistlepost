"""CLI handlers for station adoption."""

from __future__ import annotations

import argparse
from typing import Any

from . import adoption
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _group_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adoption.create_group(
        store,
        args.actor,
        name=args.name,
        station_ref=args.station,
        lead_ref=args.lead,
        started_on=optional_on(args),
    )


def _group_status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return adoption.set_group_status(
            store, args.actor, args.group, status, on=optional_on(args)
        )

    return handler


def _group_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = adoption.list_groups(store, status=args.status, on=optional_on(args))
    return {"groups": rows, "count": len(rows)}


def _task_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adoption.add_task(
        store,
        args.actor,
        args.group,
        title=args.title,
        kind=args.kind,
        due_on=parse_date(args.due),
        on=optional_on(args),
    )


def _task_done(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adoption.complete_task(
        store,
        args.actor,
        args.task,
        volunteers=args.volunteers,
        volunteer_minutes=args.minutes,
        on=optional_on(args),
    )


def _task_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adoption.cancel_task(store, args.actor, args.task, on=optional_on(args))


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adoption.record_inspection(
        store,
        args.actor,
        args.group,
        inspector_ref=args.inspector,
        score=args.score,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adoption.adoption_report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "adoption", help="station adoption groups, tasks and inspections"
    )
    sub = cmd.add_subparsers(dest="adoption_command", required=True)

    group = sub.add_parser("group", help="adoption groups")
    group_sub = group.add_subparsers(dest="group_command", required=True)
    add = group_sub.add_parser("add", help="adopt a station")
    add.add_argument("name")
    add.add_argument("--station", required=True)
    add.add_argument("--lead", required=True)
    add.add_argument("--on")
    add.set_defaults(handler=_group_add)
    for name, help_text in (
        ("pause", "pause a group"),
        ("resume", "resume a paused group"),
        ("end", "end a group with no planned tasks"),
    ):
        action = group_sub.add_parser(name, help=help_text)
        action.add_argument("group")
        action.add_argument("--on")
        status = {"pause": "paused", "resume": "active", "end": "ended"}[name]
        action.set_defaults(handler=_group_status(status))
    listing = group_sub.add_parser("list", help="groups on the book")
    listing.add_argument("--status", choices=tuple(adoption.GROUP_STATUSES))
    listing.add_argument("--on")
    listing.set_defaults(handler=_group_list)

    task = sub.add_parser("task", help="adoption tasks")
    task_sub = task.add_subparsers(dest="task_command", required=True)
    add_t = task_sub.add_parser("add", help="commit a group to a task")
    add_t.add_argument("group")
    add_t.add_argument("title")
    add_t.add_argument("--kind", choices=adoption.TASK_KINDS, required=True)
    add_t.add_argument("--due", required=True)
    add_t.add_argument("--on")
    add_t.set_defaults(handler=_task_add)
    done = task_sub.add_parser("done", help="complete a task with hours")
    done.add_argument("task")
    done.add_argument("--volunteers", type=int, required=True)
    done.add_argument("--minutes", type=int, required=True)
    done.add_argument("--on")
    done.set_defaults(handler=_task_done)
    cancel = task_sub.add_parser("cancel", help="cancel a planned task")
    cancel.add_argument("task")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_task_cancel)

    inspect = sub.add_parser("inspect", help="inspect an adopted station")
    inspect.add_argument("group")
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--score", type=int, required=True)
    inspect.add_argument("--on")
    inspect.add_argument("--notes")
    inspect.set_defaults(handler=_inspect)

    report = sub.add_parser(
        "report", help="unadopted stations, overdue tasks, stale inspections"
    )
    report.add_argument("--on")
    report.set_defaults(handler=_report)
