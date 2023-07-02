"""CLI handlers for grant funding."""

from __future__ import annotations

import argparse
from typing import Any

from . import grants
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.create_grant(
        store,
        args.actor,
        funder=args.funder,
        title=args.title,
        purpose=args.purpose,
        awarded_cents=parse_money_cents(args.awarded),
        match_percent=args.match_percent,
        starts_on=parse_date(args.starts),
        ends_on=parse_date(args.ends),
        appeal_ref=args.appeal,
    )


def _accept(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.accept_grant(store, args.actor, args.grant)


def _cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.add_cost(
        store,
        args.actor,
        args.grant,
        spent_on=parse_date(args.on),
        category=args.category,
        description=args.description,
        amount_cents=parse_money_cents(args.amount),
        invoice_ref=args.invoice or "",
    )


def _claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.build_claim(
        store,
        args.actor,
        args.grant,
        period_from=parse_date(args.from_date),
        period_to=parse_date(args.to_date),
    )


def _submit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.submit_claim(
        store,
        args.actor,
        args.grant,
        args.claim,
        on=optional_on(args),
        reference=args.reference or "",
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.pay_claim(
        store,
        args.actor,
        args.grant,
        args.claim,
        paid_cents=(parse_money_cents(args.amount) if args.amount else None),
        on=optional_on(args),
    )


def _reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.reject_claim(
        store, args.actor, args.grant, args.claim, note=args.note
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.complete_grant(store, args.actor, args.grant, note=args.note or "")


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.withdraw_grant(store, args.actor, args.grant, note=args.note)


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.show(store, args.grant, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = grants.list_grants(
        store, status=args.status, purpose=args.purpose, on=optional_on(args)
    )
    return {"grants": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.due(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return grants.grants_report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("grant", help="grant funding and claims")
    sub = cmd.add_subparsers(dest="grant_command", required=True)

    create = sub.add_parser("create", help="record a grant offer")
    create.add_argument("title")
    create.add_argument("--funder", required=True)
    create.add_argument("--purpose", required=True)
    create.add_argument("--awarded", required=True)
    create.add_argument("--match-percent", type=int, required=True)
    create.add_argument("--starts", required=True)
    create.add_argument("--ends", required=True)
    create.add_argument("--appeal")
    create.set_defaults(handler=_create)

    accept = sub.add_parser("accept", help="accept an offered grant")
    accept.add_argument("grant")
    accept.set_defaults(handler=_accept)

    cost = sub.add_parser("cost", help="record eligible spend")
    cost.add_argument("grant")
    cost.add_argument("description")
    cost.add_argument("--on", required=True)
    cost.add_argument("--category", required=True)
    cost.add_argument("--amount", required=True)
    cost.add_argument("--invoice")
    cost.set_defaults(handler=_cost)

    claim = sub.add_parser("claim", help="build a claim from a period")
    claim.add_argument("grant")
    claim.add_argument("--from", dest="from_date", required=True)
    claim.add_argument("--to", dest="to_date", required=True)
    claim.set_defaults(handler=_claim)

    submit = sub.add_parser("submit", help="submit a draft claim")
    submit.add_argument("grant")
    submit.add_argument("claim", type=int)
    submit.add_argument("--on")
    submit.add_argument("--reference")
    submit.set_defaults(handler=_submit)

    pay = sub.add_parser("pay", help="record claim payment")
    pay.add_argument("grant")
    pay.add_argument("claim", type=int)
    pay.add_argument("--amount")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    reject = sub.add_parser("reject", help="reject a submitted claim")
    reject.add_argument("grant")
    reject.add_argument("claim", type=int)
    reject.add_argument("--note", required=True)
    reject.set_defaults(handler=_reject)

    complete = sub.add_parser("complete", help="complete a grant")
    complete.add_argument("grant")
    complete.add_argument("--note")
    complete.set_defaults(handler=_complete)

    withdraw = sub.add_parser("withdraw", help="withdraw a grant")
    withdraw.add_argument("grant")
    withdraw.add_argument("--note", required=True)
    withdraw.set_defaults(handler=_withdraw)

    show = sub.add_parser("show", help="show one grant")
    show.add_argument("grant")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="list grants")
    listing.add_argument("--status")
    listing.add_argument("--purpose")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    due = sub.add_parser("due", help="closing windows and unpaid claims")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="grant funding report")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
