"""CLI handlers for signalling assets."""

from __future__ import annotations

import argparse
from typing import Any

from . import signalling
from .handler_helpers import optional_on
from .store import Store
from .values import parse_time_minutes


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.add_asset(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        station_ref=args.station,
        section_ref=args.section,
        milepost_m=args.milepost,
        levers=args.levers or 0,
        installed_year=args.installed_year,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.set_status(
        store,
        args.actor,
        args.asset,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _test(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.record_test(
        store,
        args.actor,
        args.asset,
        tester_ref=args.by,
        passed=not args.fail,
        on=optional_on(args),
        note=args.note or "",
    )


def _fault(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.report_fault(
        store,
        args.actor,
        args.asset,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        reported_by_ref=args.by,
        on=optional_on(args),
        at_min=parse_time_minutes(args.at) if args.at else 0,
        incident_ref=args.incident,
        disruption_ref=args.disruption,
    )


def _restore(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.restore_fault(
        store,
        args.actor,
        args.fault,
        restored_by_ref=args.by,
        note=args.note,
        on=optional_on(args),
        at_min=parse_time_minutes(args.at) if args.at else 0,
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = signalling.list_assets(
        store,
        kind=args.kind,
        status=args.status,
        section_ref=args.section,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"assets": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.show_asset(store, args.asset, on=optional_on(args))


def _reliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.section_reliance(store, args.section, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return signalling.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("signalling", help="signalling assets")
    sub = cmd.add_subparsers(dest="signalling_command", required=True)

    add = sub.add_parser("add", help="register a signalling asset")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", required=True)
    add.add_argument("--station")
    add.add_argument("--section")
    add.add_argument("--milepost", type=int, required=True, help="metres")
    add.add_argument("--levers", type=int)
    add.add_argument("--installed-year", type=int)
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="take out of use, return, remove")
    status.add_argument("asset")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    test = sub.add_parser("test", help="record a periodic test")
    test.add_argument("asset")
    test.add_argument("--by", required=True)
    test.add_argument("--fail", action="store_true")
    test.add_argument("--on")
    test.add_argument("--note")
    test.set_defaults(handler=_test)

    fault = sub.add_parser("fault", help="report a fault")
    fault.add_argument("asset")
    fault.add_argument("--kind", required=True)
    fault.add_argument("--severity", required=True)
    fault.add_argument("--description", required=True)
    fault.add_argument("--by", required=True)
    fault.add_argument("--on")
    fault.add_argument("--at", help="HH:MM")
    fault.add_argument("--incident")
    fault.add_argument("--disruption")
    fault.set_defaults(handler=_fault)

    restore = sub.add_parser("restore", help="restore a fault")
    restore.add_argument("fault")
    restore.add_argument("--by", required=True)
    restore.add_argument("--note", required=True)
    restore.add_argument("--on")
    restore.add_argument("--at", help="HH:MM")
    restore.set_defaults(handler=_restore)

    listing = sub.add_parser("list", help="list signalling assets")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--section")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one asset")
    show.add_argument("asset")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    reliance = sub.add_parser(
        "reliance", help="may a section's signalling be relied on?"
    )
    reliance.add_argument("section")
    reliance.add_argument("--on")
    reliance.set_defaults(handler=_reliance)

    due = sub.add_parser("due", help="overdue tests, open faults, unreliable")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="asset totals and fault downtime")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
