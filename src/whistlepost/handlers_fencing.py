"""CLI handlers for boundary fencing."""

from __future__ import annotations

import argparse
from typing import Any

from . import fencing
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.add_run(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        section_ref=args.section,
        station_ref=args.station,
        from_m=args.from_m,
        to_m=args.to_m,
        side=args.side,
        length_m=args.length_m,
        height_cm=args.height_cm or 120,
        has_gate=args.gate,
        livestock_adjacent=args.livestock,
        public_footpath=args.footpath,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.set_status(
        store,
        args.actor,
        args.run,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.record_inspection(
        store,
        args.actor,
        args.run,
        inspector_ref=args.by,
        gaps=args.gaps or 0,
        broken_posts=args.broken_posts or 0,
        gate_secure=not args.gate_insecure,
        on=optional_on(args),
        note=args.note or "",
    )


def _breach(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.report_breach(
        store,
        args.actor,
        args.run,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        reported_by_ref=args.by,
        on=optional_on(args),
        incident_ref=args.incident,
    )


def _temporary(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.temporary_repair(
        store,
        args.actor,
        args.breach,
        repaired_by_ref=args.by,
        note=args.note,
        on=optional_on(args),
    )


def _repair(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.permanent_repair(
        store,
        args.actor,
        args.breach,
        repaired_by_ref=args.by,
        cost_cents=args.cost_cents or 0,
        note=args.note,
        on=optional_on(args),
    )


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.plan_renewal(
        store,
        args.actor,
        args.run,
        kind=args.kind,
        metres=args.metres,
        description=args.description,
        planned_on=parse_date(args.planned),
        lead_ref=args.lead,
        contractor=args.contractor or "",
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.complete_renewal(
        store,
        args.actor,
        args.renewal,
        completed_by_ref=args.by,
        cost_cents=args.cost_cents or 0,
        outcome_note=args.note,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = fencing.list_runs(
        store,
        kind=args.kind,
        status=args.status,
        section_ref=args.section,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"runs": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.show_run(store, args.run, on=optional_on(args))


def _integrity(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.section_integrity(store, args.section, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fencing.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("fencing", help="boundary fencing runs")
    sub = cmd.add_subparsers(dest="fencing_command", required=True)

    add = sub.add_parser("add", help="register a boundary run")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", required=True)
    add.add_argument("--section")
    add.add_argument("--station")
    add.add_argument("--from-m", type=int, help="metres")
    add.add_argument("--to-m", type=int, help="metres")
    add.add_argument("--side", help="up or down")
    add.add_argument("--length-m", type=int, help="station runs only")
    add.add_argument("--height-cm", type=int)
    add.add_argument("--gate", action="store_true")
    add.add_argument("--livestock", action="store_true")
    add.add_argument("--footpath", action="store_true")
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="remove a boundary run")
    status.add_argument("run")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    inspect = sub.add_parser("inspect", help="record a boundary inspection")
    inspect.add_argument("run")
    inspect.add_argument("--by", required=True)
    inspect.add_argument("--gaps", type=int)
    inspect.add_argument("--broken-posts", type=int)
    inspect.add_argument("--gate-insecure", action="store_true")
    inspect.add_argument("--on")
    inspect.add_argument("--note")
    inspect.set_defaults(handler=_inspect)

    breach = sub.add_parser("breach", help="report a boundary breach")
    breach.add_argument("run")
    breach.add_argument("--kind", required=True)
    breach.add_argument("--severity", required=True)
    breach.add_argument("--description", required=True)
    breach.add_argument("--by", required=True)
    breach.add_argument("--on")
    breach.add_argument("--incident")
    breach.set_defaults(handler=_breach)

    temporary = sub.add_parser("temporary", help="temporary repair of a breach")
    temporary.add_argument("breach")
    temporary.add_argument("--by", required=True)
    temporary.add_argument("--note", required=True)
    temporary.add_argument("--on")
    temporary.set_defaults(handler=_temporary)

    repair = sub.add_parser("repair", help="permanent repair of a breach")
    repair.add_argument("breach")
    repair.add_argument("--by", required=True)
    repair.add_argument("--cost-cents", type=int)
    repair.add_argument("--note", required=True)
    repair.add_argument("--on")
    repair.set_defaults(handler=_repair)

    plan = sub.add_parser("plan", help="plan renewal by the metre")
    plan.add_argument("run")
    plan.add_argument("--kind", required=True)
    plan.add_argument("--metres", type=int, required=True)
    plan.add_argument("--description", required=True)
    plan.add_argument("--planned", required=True, help="planned date")
    plan.add_argument("--lead")
    plan.add_argument("--contractor")
    plan.set_defaults(handler=_plan)

    complete = sub.add_parser("complete", help="complete a renewal")
    complete.add_argument("renewal")
    complete.add_argument("--by", required=True)
    complete.add_argument("--cost-cents", type=int)
    complete.add_argument("--note", required=True)
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    listing = sub.add_parser("list", help="list boundary runs")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--section")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one boundary run")
    show.add_argument("run")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    integrity = sub.add_parser("integrity", help="is a section's boundary secure?")
    integrity.add_argument("section")
    integrity.add_argument("--on")
    integrity.set_defaults(handler=_integrity)

    due = sub.add_parser("due", help="overdue inspections and breaches")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="boundary totals and renewal cost")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
