"""CLI handlers for level crossings."""

from __future__ import annotations

import argparse
from typing import Any

from . import crossings
from .store import Store
from .values import parse_date, parse_km_metres


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.add_crossing(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        section_ref=args.section,
        milepost_m=parse_km_metres(args.milepost_km),
        kind=args.kind,
        road_name=args.road or "",
        keeper_ref=args.keeper,
        inspection_interval_days=args.interval_days,
        commissioned_on=_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = crossings.list_crossings(
        store, section_ref=args.section, status=args.status, on=_on(args)
    )
    return {"crossings": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.show_crossing(store, args.crossing, on=_on(args))


def _fault(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.report_fault(
        store,
        args.actor,
        crossing_ref=args.crossing,
        category=args.category,
        severity=args.severity,
        description=args.description,
        reported_on=_on(args),
    )


def _clear(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.clear_fault(
        store,
        args.actor,
        fault_ref=args.fault,
        cleared_by_ref=args.by,
        remedy=args.remedy,
        cleared_on=_on(args),
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.record_inspection(
        store,
        args.actor,
        crossing_ref=args.crossing,
        inspector_ref=args.inspector,
        result=args.result,
        notes=args.notes or "",
        inspected_on=_on(args),
    )


def _status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return crossings.set_status(
            store,
            args.actor,
            crossing_ref=args.crossing,
            status=status,
            reason=getattr(args, "reason", "") or "",
            on=_on(args),
        )

    return handler


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = crossings.due_inspections(store, on=_on(args))
    return {"due": rows, "count": len(rows)}


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.section_check(store, args.section, on=_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return crossings.crossings_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "crossing", help="level crossings, faults and inspections"
    )
    sub = cmd.add_subparsers(dest="crossing_command", required=True)

    add = sub.add_parser("add", help="commission a crossing on a section")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--section", required=True)
    add.add_argument("--milepost-km", required=True)
    add.add_argument("--kind", choices=crossings.KINDS, default="automatic")
    add.add_argument("--road")
    add.add_argument("--keeper", help="keeper person code (manned only)")
    add.add_argument("--interval-days", type=int)
    add.add_argument("--on", help="commissioned date")
    add.set_defaults(handler=_add)

    listing = sub.add_parser("list", help="crossings in milepost order")
    listing.add_argument("--section")
    listing.add_argument("--status", choices=crossings.STATUSES)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one crossing with its faults")
    show.add_argument("crossing")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    fault = sub.add_parser("fault", help="report a crossing fault")
    fault.add_argument("crossing")
    fault.add_argument("--category", choices=crossings.FAULT_CATEGORIES, required=True)
    fault.add_argument("--severity", choices=crossings.SEVERITIES, required=True)
    fault.add_argument("--description", required=True)
    fault.add_argument("--on")
    fault.set_defaults(handler=_fault)

    clear = sub.add_parser("clear", help="clear a fault with a remedy")
    clear.add_argument("fault")
    clear.add_argument("--by", required=True)
    clear.add_argument("--remedy", required=True)
    clear.add_argument("--on")
    clear.set_defaults(handler=_clear)

    inspect = sub.add_parser("inspect", help="record an inspection")
    inspect.add_argument("crossing")
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--result", choices=crossings.RESULTS, required=True)
    inspect.add_argument("--notes")
    inspect.add_argument("--on")
    inspect.set_defaults(handler=_inspect)

    for name, status, help_text in (
        ("close", "closed", "close a crossing with a reason"),
        ("reopen", "open", "reopen a closed crossing"),
        ("remove", "removed", "remove a crossing for good"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("crossing")
        if status != "open":
            parser.add_argument("--reason", required=True)
        parser.add_argument("--on")
        parser.set_defaults(handler=_status(status))

    due = sub.add_parser("due", help="inspections due or overdue")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    check = sub.add_parser("check", help="every crossing problem on a section")
    check.add_argument("section")
    check.add_argument("--on")
    check.set_defaults(handler=_check)

    report = sub.add_parser("report", help="faults and inspections")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
