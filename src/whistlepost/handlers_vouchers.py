"""CLI handlers for gift vouchers."""

from __future__ import annotations

import argparse
from typing import Any

from . import vouchers
from .store import Store
from .values import parse_date, parse_money_cents


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "voucher": vouchers.issue_voucher(
            store,
            args.actor,
            purchaser_name=args.purchaser,
            recipient_name=args.recipient,
            face_cents=parse_money_cents(args.amount),
            contact=args.contact or "",
            months=args.months,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "vouchers": vouchers.list_vouchers(
            store,
            status=args.status,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "voucher": vouchers.show_voucher(
            store, args.ref, on=parse_date(args.on) if args.on else None
        )
    }


def _redeem(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "voucher": vouchers.redeem_voucher(
            store,
            args.actor,
            args.ref,
            amount_cents=parse_money_cents(args.amount),
            booking_ref=args.booking,
            invoice_ref=args.invoice,
            notes=args.notes or "",
            on=parse_date(args.on) if args.on else None,
        )
    }


def _transfer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "voucher": vouchers.transfer_voucher(
            store,
            args.actor,
            args.ref,
            recipient_name=args.recipient,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "voucher": vouchers.cancel_voucher(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _sweep(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vouchers.sweep_vouchers(
        store, args.actor, on=parse_date(args.on) if args.on else None
    )


def _expiring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vouchers.expiring_vouchers(
        store,
        within_days=args.within,
        on=parse_date(args.on) if args.on else None,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vouchers.voucher_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("voucher", help="gift vouchers")
    sub = cmd.add_subparsers(dest="voucher_command", required=True)

    issue = sub.add_parser("issue", help="sell a gift voucher")
    issue.add_argument("--purchaser", required=True)
    issue.add_argument("--recipient", required=True)
    issue.add_argument("--amount", required=True, help="face value, e.g. 50.00")
    issue.add_argument("--contact")
    issue.add_argument("--months", type=int, default=vouchers.DEFAULT_MONTHS)
    issue.add_argument("--on", help="issued date, default today")
    issue.set_defaults(handler=_issue)

    listing = sub.add_parser("list", help="list vouchers")
    listing.add_argument("--status", choices=vouchers.VOUCHER_STATUSES)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one voucher and its ledger")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    redeem = sub.add_parser("redeem", help="spend part of a voucher")
    redeem.add_argument("ref")
    redeem.add_argument("--amount", required=True, help="e.g. 20.00")
    redeem.add_argument("--booking", help="ticket booking reference")
    redeem.add_argument("--invoice", help="invoice code to pay")
    redeem.add_argument("--notes")
    redeem.add_argument("--on")
    redeem.set_defaults(handler=_redeem)

    transfer = sub.add_parser("transfer", help="change the recipient")
    transfer.add_argument("ref")
    transfer.add_argument("--recipient", required=True)
    transfer.add_argument("--on")
    transfer.set_defaults(handler=_transfer)

    cancel = sub.add_parser("cancel", help="cooling-off cancellation")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    sweep = sub.add_parser("sweep", help="expire vouchers past their date")
    sweep.add_argument("--on")
    sweep.set_defaults(handler=_sweep)

    expiring = sub.add_parser("expiring", help="live vouchers expiring soon")
    expiring.add_argument("--within", type=int, default=30)
    expiring.add_argument("--on")
    expiring.set_defaults(handler=_expiring)

    report = sub.add_parser("report", help="issued, redeemed and outstanding")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
