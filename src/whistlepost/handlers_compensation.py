"""CLI handlers for delay compensation claims."""

from __future__ import annotations

import argparse
from typing import Any

from . import compensation
from .store import Store
from .values import parse_date


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "assessment": compensation.check_booking(
            store, args.booking, on=parse_date(args.on) if args.on else None
        )
    }


def _claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": compensation.submit_claim(
            store,
            args.actor,
            args.booking,
            claimant_name=args.claimant,
            contact=args.contact or "",
            on=parse_date(args.on) if args.on else None,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"claims": compensation.list_claims(store, status=args.status)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"claim": compensation.show_claim(store, args.ref)}


def _approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": compensation.approve_claim(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": compensation.reject_claim(
            store,
            args.actor,
            args.ref,
            reason=args.reason,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": compensation.pay_claim(
            store,
            args.actor,
            args.ref,
            method=args.method,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return compensation.decision_due(store, on=parse_date(args.on) if args.on else None)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return compensation.compensation_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("compensation", help="delay compensation claims")
    sub = cmd.add_subparsers(dest="compensation_command", required=True)

    check = sub.add_parser("check", help="what a booking could claim")
    check.add_argument("booking")
    check.add_argument("--on", help="claim date, default today")
    check.set_defaults(handler=_check)

    claim = sub.add_parser("claim", help="submit a claim for a booking")
    claim.add_argument("booking")
    claim.add_argument("--claimant", help="default: the booking customer")
    claim.add_argument("--contact")
    claim.add_argument("--on", help="submitted date, default today")
    claim.set_defaults(handler=_claim)

    listing = sub.add_parser("list", help="list claims")
    listing.add_argument("--status", choices=compensation.CLAIM_STATUSES)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one claim")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    approve = sub.add_parser("approve", help="approve at today's facts")
    approve.add_argument("ref")
    approve.add_argument("--on")
    approve.set_defaults(handler=_approve)

    reject = sub.add_parser("reject", help="reject with a reason")
    reject.add_argument("ref")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_reject)

    pay = sub.add_parser("pay", help="pay an approved claim")
    pay.add_argument("ref")
    pay.add_argument("--method", choices=compensation.PAYMENT_METHODS, required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    due = sub.add_parser("due", help="claims past the decision SLA")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="claims, amounts and approval rate")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
