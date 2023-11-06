"""CLI handlers for earthworks slopes."""

from __future__ import annotations

import argparse
from typing import Any

from . import earthworks
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.add_slope(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        section_ref=args.section,
        from_m=args.from_m,
        to_m=args.to_m,
        side=args.side,
        height_cm=args.height_cm,
        angle_deg=args.angle,
        material=args.material,
        drainage=args.drainage or "good",
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.set_status(
        store,
        args.actor,
        args.slope,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.record_inspection(
        store,
        args.actor,
        args.slope,
        inspector_ref=args.by,
        kind=args.kind or "routine",
        movement_mm=args.movement_mm or 0,
        cracking=args.cracking,
        waterlogged=args.waterlogged,
        burrows=args.burrows or 0,
        on=optional_on(args),
        note=args.note or "",
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.report_defect(
        store,
        args.actor,
        args.slope,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        reported_by_ref=args.by,
        on=optional_on(args),
    )


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.plan_work(
        store,
        args.actor,
        args.defect,
        kind=args.kind,
        description=args.description,
        planned_on=parse_date(args.planned),
        lead_ref=args.lead,
        contractor=args.contractor or "",
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.complete_work(
        store,
        args.actor,
        args.work,
        completed_by_ref=args.by,
        cost_cents=args.cost_cents or 0,
        outcome_note=args.note,
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.cancel_work(
        store, args.actor, args.work, reason=args.reason, on=optional_on(args)
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = earthworks.list_slopes(
        store,
        kind=args.kind,
        status=args.status,
        section_ref=args.section,
        side=args.side,
        on=optional_on(args),
    )
    return {"slopes": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.show_slope(store, args.slope, on=optional_on(args))


def _risk(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.section_risk(store, args.section, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return earthworks.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("earthworks", help="embankments and cuttings")
    sub = cmd.add_subparsers(dest="earthworks_command", required=True)

    add = sub.add_parser("add", help="register a slope")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", required=True)
    add.add_argument("--section", required=True)
    add.add_argument("--from-m", type=int, required=True, help="metres")
    add.add_argument("--to-m", type=int, required=True, help="metres")
    add.add_argument("--side", required=True, help="up or down")
    add.add_argument("--height-cm", type=int, required=True)
    add.add_argument("--angle", type=int, required=True, help="degrees")
    add.add_argument("--material", required=True)
    add.add_argument("--drainage")
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="monitor, return or close a slope")
    status.add_argument("slope")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    inspect = sub.add_parser("inspect", help="record a measured inspection")
    inspect.add_argument("slope")
    inspect.add_argument("--by", required=True)
    inspect.add_argument("--kind", help="routine, principal or post_storm")
    inspect.add_argument("--movement-mm", type=int)
    inspect.add_argument("--cracking", action="store_true")
    inspect.add_argument("--waterlogged", action="store_true")
    inspect.add_argument("--burrows", type=int)
    inspect.add_argument("--on")
    inspect.add_argument("--note")
    inspect.set_defaults(handler=_inspect)

    defect = sub.add_parser("defect", help="report a slope defect")
    defect.add_argument("slope")
    defect.add_argument("--kind", required=True)
    defect.add_argument("--severity", required=True)
    defect.add_argument("--description", required=True)
    defect.add_argument("--by", required=True)
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    plan = sub.add_parser("plan", help="plan remedial work for a defect")
    plan.add_argument("defect")
    plan.add_argument("--kind", required=True)
    plan.add_argument("--description", required=True)
    plan.add_argument("--planned", required=True, help="planned date")
    plan.add_argument("--lead")
    plan.add_argument("--contractor")
    plan.set_defaults(handler=_plan)

    complete = sub.add_parser("complete", help="complete remedial work")
    complete.add_argument("work")
    complete.add_argument("--by", required=True)
    complete.add_argument("--cost-cents", type=int)
    complete.add_argument("--note", required=True)
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel planned work")
    cancel.add_argument("work")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    listing = sub.add_parser("list", help="list slopes")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--section")
    listing.add_argument("--side")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one slope")
    show.add_argument("slope")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    risk = sub.add_parser("risk", help="restriction a section's slopes derive")
    risk.add_argument("section")
    risk.add_argument("--on")
    risk.set_defaults(handler=_risk)

    due = sub.add_parser("due", help="overdue inspections and defects")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="slope totals and works cost")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
