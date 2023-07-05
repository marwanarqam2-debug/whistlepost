"""CLI handlers for Gift Aid declarations and claims."""

from __future__ import annotations

import argparse
from typing import Any

from . import giftaid
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _declare(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.create_declaration(
        store,
        args.actor,
        donor_name=args.donor or "",
        member_ref=args.member,
        address=args.address,
        postcode=args.postcode,
        signed_on=parse_date(args.signed) if args.signed else None,
        covers_from=parse_date(args.covers_from) if args.covers_from else None,
        note=args.note or "",
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.cancel_declaration(
        store,
        args.actor,
        args.declaration,
        on=optional_on(args),
        reason=args.reason or "",
    )


def _declarations(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = giftaid.list_declarations(store, status=args.status)
    return {"declarations": rows, "count": len(rows)}


def _declaration(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.show_declaration(store, args.declaration)


def _claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.create_claim(
        store,
        args.actor,
        period_from=parse_date(args.from_date),
        period_to=parse_date(args.to_date),
    )


def _refresh(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.refresh_claim(store, args.actor, args.claim)


def _remove_line(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.remove_line(
        store, args.actor, args.claim, args.line, reason=args.reason
    )


def _submit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.submit_claim(
        store,
        args.actor,
        args.claim,
        on=optional_on(args),
        reference=args.reference or "",
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.pay_claim(
        store,
        args.actor,
        args.claim,
        paid_cents=parse_money_cents(args.amount) if args.amount else None,
        on=optional_on(args),
        reference=args.reference or "",
    )


def _reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.reject_claim(store, args.actor, args.claim, reason=args.reason)


def _claims(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = giftaid.list_claims(store, status=args.status)
    return {"claims": rows, "count": len(rows)}


def _show_claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.show_claim(store, args.claim)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return giftaid.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("gift-aid", help="Gift Aid declarations and claims")
    sub = cmd.add_subparsers(dest="gift_aid_command", required=True)

    declare = sub.add_parser("declare", help="record a donor declaration")
    declare.add_argument("--donor", help="donor name (defaults to the member's)")
    declare.add_argument("--member", help="member code the declaration belongs to")
    declare.add_argument("--address", required=True)
    declare.add_argument("--postcode", required=True)
    declare.add_argument("--signed", help="date signed (default today)")
    declare.add_argument("--covers-from", help="retrospective cover start")
    declare.add_argument("--note")
    declare.set_defaults(handler=_declare)

    cancel = sub.add_parser("cancel", help="cancel a declaration")
    cancel.add_argument("declaration")
    cancel.add_argument("--on")
    cancel.add_argument("--reason")
    cancel.set_defaults(handler=_cancel)

    declarations = sub.add_parser("declarations", help="list declarations")
    declarations.add_argument("--status")
    declarations.set_defaults(handler=_declarations)

    declaration = sub.add_parser("declaration", help="show one declaration")
    declaration.add_argument("declaration")
    declaration.set_defaults(handler=_declaration)

    claim = sub.add_parser("claim", help="gather a claim batch for a period")
    claim.add_argument("--from", dest="from_date", required=True)
    claim.add_argument("--to", dest="to_date", required=True)
    claim.set_defaults(handler=_claim)

    refresh = sub.add_parser("refresh", help="gather newly eligible payments")
    refresh.add_argument("claim")
    refresh.set_defaults(handler=_refresh)

    remove = sub.add_parser("remove-line", help="take a line off a draft claim")
    remove.add_argument("claim")
    remove.add_argument("line", type=int)
    remove.add_argument("--reason", required=True)
    remove.set_defaults(handler=_remove_line)

    submit = sub.add_parser("submit", help="submit a draft claim")
    submit.add_argument("claim")
    submit.add_argument("--on")
    submit.add_argument("--reference")
    submit.set_defaults(handler=_submit)

    pay = sub.add_parser("pay", help="record a claim payment")
    pay.add_argument("claim")
    pay.add_argument("--amount", help="paid amount (default the full reclaim)")
    pay.add_argument("--on")
    pay.add_argument("--reference")
    pay.set_defaults(handler=_pay)

    reject = sub.add_parser("reject", help="reject a claim, releasing its lines")
    reject.add_argument("claim")
    reject.add_argument("--reason", required=True)
    reject.set_defaults(handler=_reject)

    claims = sub.add_parser("claims", help="list claim batches")
    claims.add_argument("--status")
    claims.set_defaults(handler=_claims)

    show = sub.add_parser("show-claim", help="show one claim batch")
    show.add_argument("claim")
    show.set_defaults(handler=_show_claim)

    report = sub.add_parser("report", help="outstanding reclaim and claim totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
