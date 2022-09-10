"""CLI handlers for lineside photography permits."""

from __future__ import annotations

import argparse
from typing import Any

from . import permits
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _briefing_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "briefing": permits.record_briefing(
            store,
            args.actor,
            holder_name=args.holder,
            instructor_ref=args.instructor,
            briefed_on=parse_date(args.date),
            contact=args.contact or "",
            on=_on(args),
        )
    }


def _briefing_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"briefings": permits.list_briefings(store)}


def _briefing_revoke(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "briefing": permits.revoke_briefing(
            store, args.actor, args.ref, reason=args.reason
        )
    }


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "permit": permits.issue_permit(
            store,
            args.actor,
            briefing_ref=args.briefing,
            kind=args.kind,
            valid_from=parse_date(args.from_date),
            valid_to=parse_date(args.to_date) if args.to_date else None,
            section_refs=list(args.sections),
            member_ref=args.member,
        )
    }


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "permit": permits.pay_permit(
            store,
            args.actor,
            args.ref,
            amount_cents=parse_money_cents(args.amount),
            method=args.method,
            on=_on(args),
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "permit": permits.cancel_permit(
            store, args.actor, args.ref, reason=args.reason, on=_on(args)
        )
    }


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return permits.check_permit(
        store, args.ref, section_ref=args.section, on=parse_date(args.on)
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"permits": permits.list_permits(store, status=args.status)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"permit": permits.show_permit(store, args.ref)}


def _expiring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return permits.permits_expiring(
        store, on=parse_date(args.on), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return permits.permit_report(
        store, from_date=parse_date(args.from_date), to_date=parse_date(args.to_date)
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("permit", help="lineside photography permits")
    sub = cmd.add_subparsers(dest="permit_command", required=True)

    briefing = sub.add_parser("briefing", help="safety briefings")
    briefing_sub = briefing.add_subparsers(dest="briefing_command", required=True)
    record = briefing_sub.add_parser("record", help="record a briefing given")
    record.add_argument("--holder", required=True)
    record.add_argument("--instructor", required=True, help="person code")
    record.add_argument("--date", required=True)
    record.add_argument("--contact")
    record.add_argument("--on", help="recording date (default today)")
    record.set_defaults(handler=_briefing_record)
    briefings = briefing_sub.add_parser("list", help="list briefings")
    briefings.set_defaults(handler=_briefing_list)
    revoke = briefing_sub.add_parser("revoke", help="revoke after a safety breach")
    revoke.add_argument("ref")
    revoke.add_argument("--reason", required=True)
    revoke.set_defaults(handler=_briefing_revoke)

    issue = sub.add_parser("issue", help="issue a permit against a briefing")
    issue.add_argument("--briefing", required=True)
    issue.add_argument("--kind", choices=permits.PERMIT_KINDS, required=True)
    issue.add_argument("--from", dest="from_date", required=True)
    issue.add_argument("--to", dest="to_date", help="season permits only")
    issue.add_argument(
        "--section",
        dest="sections",
        action="append",
        required=True,
        help="section covered; repeat for more",
    )
    issue.add_argument("--member", help="member code for the member rate")
    issue.set_defaults(handler=_issue)

    pay = sub.add_parser("pay", help="pay the exact fee to activate")
    pay.add_argument("ref")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--method", choices=permits.PAY_METHODS, default="card")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    cancel = sub.add_parser("cancel", help="cancel, refunding by notice")
    cancel.add_argument("ref")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    check = sub.add_parser("check", help="may the holder be there that day?")
    check.add_argument("ref")
    check.add_argument("--section", required=True)
    check.add_argument("--on", required=True)
    check.set_defaults(handler=_check)

    listing = sub.add_parser("list", help="list permits")
    listing.add_argument("--status", choices=permits.PERMIT_STATUSES)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one permit")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    expiring = sub.add_parser("expiring", help="briefings and permits running out")
    expiring.add_argument("--on", required=True)
    expiring.add_argument(
        "--within-days", type=int, default=permits.EXPIRING_WINDOW_DAYS
    )
    expiring.set_defaults(handler=_expiring)

    report = sub.add_parser("report", help="permits, fees and briefings")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
