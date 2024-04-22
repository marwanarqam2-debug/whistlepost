"""CLI handlers for the radio book."""

from __future__ import annotations

import argparse
from typing import Any

from . import radio
from .handler_helpers import optional_on
from .store import Store


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.add_set(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        station_ref=args.station,
        channel=args.channel or 1,
        serial=args.serial or "",
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.set_status(
        store,
        args.actor,
        args.set,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.record_check(
        store,
        args.actor,
        args.set,
        by_ref=args.by,
        result=args.result,
        signal_bars=args.signal_bars,
        battery_percent=args.battery_percent,
        on=optional_on(args),
        note=args.note or "",
    )


def _fault(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.report_fault(
        store,
        args.actor,
        args.set,
        severity=args.severity,
        description=args.description,
        by_ref=args.by,
        on=optional_on(args),
    )


def _remedy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.remedy_fault(
        store,
        args.actor,
        args.fault,
        by_ref=args.by,
        remedy_note=args.note,
        cost_cents=args.cost_cents or 0,
        on=optional_on(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.issue_set(
        store,
        args.actor,
        args.set,
        holder_ref=args.to,
        on=optional_on(args),
        note=args.note or "",
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.return_set(
        store,
        args.actor,
        args.set,
        condition_in=args.condition or "good",
        on=optional_on(args),
        note=args.note or "",
    )


def _coverage(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.record_coverage(
        store,
        args.actor,
        args.section,
        by_ref=args.by,
        signal_bars=args.signal_bars,
        set_ref=args.set,
        on=optional_on(args),
        note=args.note or "",
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = radio.list_sets(
        store,
        status=args.status,
        kind=args.kind,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"sets": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.show_set(store, args.set, on=optional_on(args))


def _coverage_report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.coverage_report(store, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return radio.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("radio", help="radio sets, issues and coverage")
    sub = cmd.add_subparsers(dest="radio_command", required=True)

    add = sub.add_parser("add", help="register a radio set")
    add.add_argument("code")
    add.add_argument("--kind", required=True, help="handset, base, mobile, repeater")
    add.add_argument("--station")
    add.add_argument("--channel", type=int)
    add.add_argument("--serial")
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="withdraw a set")
    status.add_argument("set")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    check = sub.add_parser("check", help="record a set check")
    check.add_argument("set")
    check.add_argument("--by", required=True)
    check.add_argument("--result", required=True, help="pass or fail")
    check.add_argument("--signal-bars", type=int)
    check.add_argument("--battery-percent", type=int)
    check.add_argument("--note")
    check.add_argument("--on")
    check.set_defaults(handler=_check)

    fault = sub.add_parser("fault", help="report a fault on a set")
    fault.add_argument("set")
    fault.add_argument("--severity", required=True)
    fault.add_argument("--description", required=True)
    fault.add_argument("--by", required=True)
    fault.add_argument("--on")
    fault.set_defaults(handler=_fault)

    remedy = sub.add_parser("remedy", help="remedy a fault")
    remedy.add_argument("fault")
    remedy.add_argument("--by", required=True)
    remedy.add_argument("--note", required=True)
    remedy.add_argument("--cost-cents", type=int)
    remedy.add_argument("--on")
    remedy.set_defaults(handler=_remedy)

    issue = sub.add_parser("issue", help="issue a handset to a person")
    issue.add_argument("set")
    issue.add_argument("--to", required=True)
    issue.add_argument("--note")
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)

    ret = sub.add_parser("return", help="take a handset back")
    ret.add_argument("set")
    ret.add_argument("--condition", help="good, damaged or flat_battery")
    ret.add_argument("--note")
    ret.add_argument("--on")
    ret.set_defaults(handler=_return)

    coverage = sub.add_parser("coverage", help="test signal on a section")
    coverage.add_argument("section")
    coverage.add_argument("--by", required=True)
    coverage.add_argument("--signal-bars", type=int, required=True)
    coverage.add_argument("--set")
    coverage.add_argument("--note")
    coverage.add_argument("--on")
    coverage.set_defaults(handler=_coverage)

    listing = sub.add_parser("list", help="list radio sets")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one set and its history")
    show.add_argument("set")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    cov = sub.add_parser("coverage-report", help="coverage verdict per section")
    cov.add_argument("--on")
    cov.set_defaults(handler=_coverage_report)

    due = sub.add_parser("due", help="unfit sets, overdue faults, dead spots")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="radio totals and coverage")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
