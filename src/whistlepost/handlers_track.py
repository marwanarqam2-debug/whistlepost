"""CLI handlers for the permanent way book."""

from __future__ import annotations

import argparse
from typing import Any

from . import track
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.add_length(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        section_ref=args.section,
        from_m=args.from_m,
        to_m=args.to_m,
        rail_profile=args.rail,
        joints=args.joints or "jointed",
        sleepers=args.sleepers or "timber",
        ballast=args.ballast or "clean",
        installed_on=parse_date(args.installed) if args.installed else None,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.set_status(
        store,
        args.actor,
        args.length,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.record_inspection(
        store,
        args.actor,
        args.length,
        inspector_ref=args.by,
        gauge_mm=args.gauge_mm,
        twist_mm=args.twist_mm or 0,
        broken_sleepers=args.broken_sleepers or 0,
        head_wear_mm=args.head_wear_mm or 0,
        on=optional_on(args),
        note=args.note or "",
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.report_defect(
        store,
        args.actor,
        args.length,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        reported_by_ref=args.by,
        on=optional_on(args),
    )


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.plan_work(
        store,
        args.actor,
        args.length,
        kind=args.kind,
        description=args.description,
        planned_on=parse_date(args.planned),
        metres=args.metres or 0,
        sleepers=args.sleepers or 0,
        defect_ref=args.defect,
        lead_ref=args.lead,
        contractor=args.contractor or "",
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.complete_work(
        store,
        args.actor,
        args.work,
        completed_by_ref=args.by,
        cost_cents=args.cost_cents or 0,
        outcome_note=args.note,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = track.list_lengths(
        store,
        status=args.status,
        section_ref=args.section,
        rail_profile=args.rail,
        sleepers=args.sleepers,
        on=optional_on(args),
    )
    return {"lengths": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.show_length(store, args.length, on=optional_on(args))


def _restriction(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.section_restriction(store, args.section, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return track.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("track", help="permanent way: rail and sleepers")
    sub = cmd.add_subparsers(dest="track_command", required=True)

    add = sub.add_parser("add", help="register a track length")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--section", required=True)
    add.add_argument("--from-m", type=int, required=True, help="metres")
    add.add_argument("--to-m", type=int, required=True, help="metres")
    add.add_argument("--rail", required=True, help="rail profile")
    add.add_argument("--joints", help="jointed or welded")
    add.add_argument("--sleepers", help="timber, concrete, steel or composite")
    add.add_argument("--ballast", help="clean, fouled, ash or earth")
    add.add_argument("--installed", help="date the rail was laid")
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="lift a track length")
    status.add_argument("length")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    inspect = sub.add_parser("inspect", help="record a measured track inspection")
    inspect.add_argument("length")
    inspect.add_argument("--by", required=True)
    inspect.add_argument("--gauge-mm", type=int, required=True)
    inspect.add_argument("--twist-mm", type=int)
    inspect.add_argument("--broken-sleepers", type=int)
    inspect.add_argument("--head-wear-mm", type=int)
    inspect.add_argument("--on")
    inspect.add_argument("--note")
    inspect.set_defaults(handler=_inspect)

    defect = sub.add_parser("defect", help="report a track defect")
    defect.add_argument("length")
    defect.add_argument("--kind", required=True)
    defect.add_argument("--severity", required=True)
    defect.add_argument("--description", required=True)
    defect.add_argument("--by", required=True)
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    plan = sub.add_parser("plan", help="plan permanent way work")
    plan.add_argument("length")
    plan.add_argument("--kind", required=True)
    plan.add_argument("--description", required=True)
    plan.add_argument("--planned", required=True, help="planned date")
    plan.add_argument("--metres", type=int)
    plan.add_argument("--sleepers", type=int)
    plan.add_argument("--defect")
    plan.add_argument("--lead")
    plan.add_argument("--contractor")
    plan.set_defaults(handler=_plan)

    complete = sub.add_parser("complete", help="complete planned work")
    complete.add_argument("work")
    complete.add_argument("--by", required=True)
    complete.add_argument("--cost-cents", type=int)
    complete.add_argument("--note", required=True)
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    listing = sub.add_parser("list", help="list track lengths")
    listing.add_argument("--status")
    listing.add_argument("--section")
    listing.add_argument("--rail")
    listing.add_argument("--sleepers")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one track length")
    show.add_argument("length")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    restriction = sub.add_parser(
        "restriction", help="the restriction a section's track derives"
    )
    restriction.add_argument("section")
    restriction.add_argument("--on")
    restriction.set_defaults(handler=_restriction)

    due = sub.add_parser("due", help="overdue inspections and defects")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="track totals and works cost")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
