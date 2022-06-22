"""CLI handlers for fare inspections and penalty notices."""

from __future__ import annotations

import argparse
from typing import Any

from . import penalties
from .store import Store
from .values import parse_date, parse_money_cents


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "inspection": penalties.record_inspection(
            store,
            args.actor,
            service_ref=args.service,
            inspector_ref=args.inspector,
            passengers_checked=args.checked,
            service_on=parse_date(args.on) if args.on else None,
            notes=args.notes or "",
        )
    }


def _inspections(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"inspections": penalties.list_inspections(store)}


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.issue_notice(
            store,
            args.actor,
            args.inspection,
            passenger_name=args.passenger,
            reason=args.reason,
            fare_ref=args.fare,
            contact=args.contact or "",
            on=parse_date(args.on) if args.on else None,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notices": penalties.list_notices(
            store,
            status=args.status,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.show_notice(
            store, args.ref, on=parse_date(args.on) if args.on else None
        )
    }


def _appeal(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.appeal_notice(
            store,
            args.actor,
            args.ref,
            reason=args.reason,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _decide(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.decide_appeal(
            store,
            args.actor,
            args.ref,
            upheld=args.upheld,
            reason=args.reason,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.pay_notice(
            store,
            args.actor,
            args.ref,
            amount_cents=parse_money_cents(args.amount),
            method=args.method,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _escalate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.escalate_notice(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _write_off(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "notice": penalties.write_off_notice(
            store,
            args.actor,
            args.ref,
            reason=args.reason,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _overdue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return penalties.overdue_notices(store, on=parse_date(args.on) if args.on else None)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return penalties.penalty_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("penalty", help="fare inspections and penalties")
    sub = cmd.add_subparsers(dest="penalty_command", required=True)

    inspect = sub.add_parser("inspect", help="record a fare inspection")
    inspect.add_argument("--service", required=True)
    inspect.add_argument("--on", help="service date")
    inspect.add_argument("--inspector", required=True, help="person code")
    inspect.add_argument("--checked", type=int, required=True)
    inspect.add_argument("--notes")
    inspect.set_defaults(handler=_inspect)

    inspections = sub.add_parser("inspections", help="list inspections")
    inspections.set_defaults(handler=_inspections)

    issue = sub.add_parser("issue", help="issue a penalty notice")
    issue.add_argument("inspection")
    issue.add_argument("--passenger", required=True)
    issue.add_argument("--reason", choices=penalties.REASONS, required=True)
    issue.add_argument(
        "--fare", required=True, help="fare that should have been bought"
    )
    issue.add_argument("--contact")
    issue.add_argument("--on", help="issued date, default the service date")
    issue.set_defaults(handler=_issue)

    listing = sub.add_parser("list", help="list penalty notices")
    listing.add_argument("--status", choices=penalties.NOTICE_STATUSES)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one notice and what it owes")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    appeal = sub.add_parser("appeal", help="appeal a notice")
    appeal.add_argument("ref")
    appeal.add_argument("--reason", required=True)
    appeal.add_argument("--on")
    appeal.set_defaults(handler=_appeal)

    decide = sub.add_parser("decide", help="decide an appeal")
    decide.add_argument("ref")
    decide.add_argument("--upheld", action="store_true", help="notice stands")
    decide.add_argument("--reason", required=True)
    decide.add_argument("--on")
    decide.set_defaults(handler=_decide)

    pay = sub.add_parser("pay", help="pay the exact amount due")
    pay.add_argument("ref")
    pay.add_argument("--amount", required=True, help="e.g. 25.00")
    pay.add_argument("--method", choices=penalties.PAYMENT_METHODS, required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    escalate = sub.add_parser("escalate", help="escalate an unpaid notice")
    escalate.add_argument("ref")
    escalate.add_argument("--on")
    escalate.set_defaults(handler=_escalate)

    write_off = sub.add_parser("write-off", help="write off an escalated notice")
    write_off.add_argument("ref")
    write_off.add_argument("--reason", required=True)
    write_off.add_argument("--on")
    write_off.set_defaults(handler=_write_off)

    overdue = sub.add_parser("overdue", help="unpaid notices past the early window")
    overdue.add_argument("--on")
    overdue.set_defaults(handler=_overdue)

    report = sub.add_parser("report", help="inspections, notices and collection")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
