"""CLI handlers for lineside telegraph/telephone circuits."""

from __future__ import annotations

import argparse
from typing import Any

from . import telegraph
from .handler_helpers import optional_on
from .store import Store


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.add_circuit(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        station_a_ref=args.station_a,
        station_b_ref=args.station_b,
        pairs=args.pairs,
        spare_pairs=args.spare_pairs,
        commissioned_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.set_status(
        store,
        args.actor,
        args.circuit,
        args.status,
        reason=args.reason,
        on=optional_on(args),
    )


def _test(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.record_test(
        store,
        args.actor,
        args.circuit,
        tester_ref=args.by,
        insulation_mohm=args.insulation,
        loop_ohms=args.loop_ohms,
        battery_tenths=args.battery_tenths,
        on=optional_on(args),
        note=args.note or "",
    )


def _fault(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.report_fault(
        store,
        args.actor,
        args.circuit,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        reported_by_ref=args.by,
        on=optional_on(args),
        incident_ref=args.incident,
    )


def _restore(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.restore_fault(
        store,
        args.actor,
        args.fault,
        restored_by_ref=args.by,
        note=args.note,
        cost_cents=args.cost_cents,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = telegraph.list_circuits(
        store,
        kind=args.kind,
        status=args.status,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"circuits": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.show_circuit(store, args.circuit, on=optional_on(args))


def _reliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.pair_reliance(
        store,
        args.station_a,
        args.station_b,
        kind=args.kind,
        on=optional_on(args),
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return telegraph.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("telegraph", help="lineside wire circuits")
    sub = cmd.add_subparsers(dest="telegraph_command", required=True)

    add = sub.add_parser("add", help="register a circuit")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", choices=telegraph.KINDS, required=True)
    add.add_argument("--station-a", required=True)
    add.add_argument("--station-b", required=True)
    add.add_argument("--pairs", type=int, default=1)
    add.add_argument("--spare-pairs", type=int, default=0)
    add.add_argument("--on", help="commissioning date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="take out of use / decommission")
    status.add_argument("circuit")
    status.add_argument("status", choices=tuple(telegraph.STATUSES))
    status.add_argument("--reason", required=True)
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    test = sub.add_parser("test", help="record a measured test")
    test.add_argument("circuit")
    test.add_argument("--by", required=True)
    test.add_argument("--insulation", type=int, required=True, help="Mohm")
    test.add_argument("--loop-ohms", type=int, required=True)
    test.add_argument("--battery-tenths", type=int, default=0, help="tenths of a volt")
    test.add_argument("--on")
    test.add_argument("--note")
    test.set_defaults(handler=_test)

    fault = sub.add_parser("fault", help="report a fault")
    fault.add_argument("circuit")
    fault.add_argument("--kind", choices=telegraph.FAULT_KINDS, required=True)
    fault.add_argument("--severity", choices=telegraph.SEVERITIES, required=True)
    fault.add_argument("--description", required=True)
    fault.add_argument("--by", required=True)
    fault.add_argument("--incident")
    fault.add_argument("--on")
    fault.set_defaults(handler=_fault)

    restore = sub.add_parser("restore", help="restore a fault")
    restore.add_argument("fault")
    restore.add_argument("--by", required=True)
    restore.add_argument("--note", required=True)
    restore.add_argument("--cost-cents", type=int, default=0)
    restore.add_argument("--on")
    restore.set_defaults(handler=_restore)

    listing = sub.add_parser("list", help="list circuits")
    listing.add_argument("--kind", choices=telegraph.KINDS)
    listing.add_argument("--status", choices=tuple(telegraph.STATUSES))
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one circuit")
    show.add_argument("circuit")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    reliance = sub.add_parser("reliance", help="working circuit between boxes?")
    reliance.add_argument("station_a")
    reliance.add_argument("station_b")
    reliance.add_argument("--kind", choices=telegraph.KINDS, default="block_bell")
    reliance.add_argument("--on")
    reliance.set_defaults(handler=_reliance)

    due = sub.add_parser("due", help="overdue tests and faults")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="circuit totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
