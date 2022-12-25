"""CLI handlers for overhaul projects."""

from __future__ import annotations

import argparse
from typing import Any

from . import overhauls
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.create_project(
        store,
        args.actor,
        title=args.title,
        kind=args.kind,
        budget_cents=parse_money_cents(args.budget),
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        appeal_ref=args.appeal,
        target_date=parse_date(args.target) if args.target else None,
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.set_project_status(
        store,
        args.actor,
        args.project,
        args.status,
        on=_on(args),
        reason=args.reason or "",
    )


def _milestone_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.add_milestone(
        store,
        args.actor,
        args.project,
        title=args.title,
        weight_percent=args.weight,
        due_on=parse_date(args.due) if args.due else None,
    )


def _milestone_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.set_milestone_status(
        store,
        args.actor,
        args.milestone_id,
        args.status,
        on=_on(args),
        notes=args.notes or "",
    )


def _cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.add_cost(
        store,
        args.actor,
        args.project,
        category=args.category,
        description=args.description,
        amount_cents=parse_money_cents(args.amount),
        spent_on=_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = overhauls.list_projects(store, status=args.status)
    return {"projects": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.show_project(store, args.project)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return overhauls.overhauls_report(store, on=_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("overhaul", help="overhaul projects")
    sub = cmd.add_subparsers(dest="overhaul_command", required=True)

    create = sub.add_parser("create", help="plan an overhaul project")
    group = create.add_mutually_exclusive_group(required=True)
    group.add_argument("--locomotive")
    group.add_argument("--vehicle")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", choices=overhauls.KINDS, required=True)
    create.add_argument("--budget", required=True, help="e.g. 45000.00")
    create.add_argument("--appeal", help="fundraising appeal code")
    create.add_argument("--target", help="target completion YYYY-MM-DD")
    create.set_defaults(handler=_create)

    status = sub.add_parser("status", help="start, hold, complete or cancel")
    status.add_argument("project")
    status.add_argument("status", choices=sorted(overhauls.STATUSES))
    status.add_argument("--on")
    status.add_argument("--reason")
    status.set_defaults(handler=_status)

    milestone = sub.add_parser("milestone", help="add a weighted milestone")
    milestone.add_argument("project")
    milestone.add_argument("--title", required=True)
    milestone.add_argument("--weight", type=int, default=0, help="percent of work")
    milestone.add_argument("--due")
    milestone.set_defaults(handler=_milestone_add)

    milestone_status = sub.add_parser(
        "milestone-status", help="mark a milestone done, waived or pending"
    )
    milestone_status.add_argument("milestone_id", type=int)
    milestone_status.add_argument("status", choices=("done", "waived", "pending"))
    milestone_status.add_argument("--on")
    milestone_status.add_argument("--notes")
    milestone_status.set_defaults(handler=_milestone_status)

    cost = sub.add_parser("cost", help="enter a cost against the project")
    cost.add_argument("project")
    cost.add_argument("--category", choices=overhauls.COST_CATEGORIES, required=True)
    cost.add_argument("--description", required=True)
    cost.add_argument("--amount", required=True)
    cost.add_argument("--on")
    cost.set_defaults(handler=_cost)

    listing = sub.add_parser("list", help="all overhaul projects")
    listing.add_argument("--status", choices=sorted(overhauls.STATUSES))
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one project with milestones and costs")
    show.add_argument("project")
    show.set_defaults(handler=_show)

    report = sub.add_parser("report", help="live budgets, overruns, late targets")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
