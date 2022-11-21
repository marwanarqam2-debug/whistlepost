"""CLI handlers for fundraising appeals."""

from __future__ import annotations

import argparse
from typing import Any

from . import appeals
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.create_appeal(
        store,
        args.actor,
        code=args.code,
        title=args.title,
        purpose=args.purpose,
        target_cents=parse_money_cents(args.target),
        opens_on=parse_date(args.opens),
        closes_on=parse_date(args.closes),
        match_percent=args.match_percent or 0,
        match_cap_cents=(parse_money_cents(args.match_cap) if args.match_cap else 0),
    )


def _open(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.open_appeal(store, args.actor, appeal_ref=args.appeal, on=_on(args))


def _extend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.extend_appeal(
        store,
        args.actor,
        appeal_ref=args.appeal,
        closes_on=parse_date(args.closes),
        reason=args.reason,
    )


def _pledge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.pledge(
        store,
        args.actor,
        appeal_ref=args.appeal,
        donor_name=args.donor or "",
        member_ref=args.member,
        amount_cents=parse_money_cents(args.amount),
        gift_aid=True if args.gift_aid else None,
        pledged_on=_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.pay_pledge(
        store,
        args.actor,
        pledge_ref=args.pledge,
        amount_cents=parse_money_cents(args.amount),
        method=args.method,
        paid_on=_on(args),
    )


def _cancel_pledge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.cancel_pledge(
        store, args.actor, pledge_ref=args.pledge, reason=args.reason
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.close_appeal(
        store,
        args.actor,
        appeal_ref=args.appeal,
        on=_on(args),
        force=args.force,
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.cancel_appeal(
        store,
        args.actor,
        appeal_ref=args.appeal,
        reason=args.reason,
        on=_on(args),
    )


def _refund(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.refund_pledge(
        store, args.actor, pledge_ref=args.pledge, refunded_on=_on(args)
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = appeals.list_appeals(store, status=args.status)
    return {"appeals": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.show_appeal(store, args.appeal)


def _chase(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.chase_list(store, on=_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return appeals.appeals_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "appeal", help="fundraising appeals, pledges and refunds"
    )
    sub = cmd.add_subparsers(dest="appeal_command", required=True)

    create = sub.add_parser("create", help="draft an appeal")
    create.add_argument("code")
    create.add_argument("title")
    create.add_argument("--purpose", choices=appeals.PURPOSES, required=True)
    create.add_argument("--target", required=True, help="money, e.g. 50000")
    create.add_argument("--opens", required=True)
    create.add_argument("--closes", required=True)
    create.add_argument("--match-percent", type=int)
    create.add_argument("--match-cap", help="money cap on matching")
    create.set_defaults(handler=_create)

    open_cmd = sub.add_parser("open", help="open a draft appeal")
    open_cmd.add_argument("appeal")
    open_cmd.add_argument("--on")
    open_cmd.set_defaults(handler=_open)

    extend = sub.add_parser("extend", help="move the closing date")
    extend.add_argument("appeal")
    extend.add_argument("--closes", required=True)
    extend.add_argument("--reason", required=True)
    extend.set_defaults(handler=_extend)

    pledge = sub.add_parser("pledge", help="record a donor pledge")
    pledge.add_argument("appeal")
    pledge.add_argument("--donor")
    pledge.add_argument("--member")
    pledge.add_argument("--amount", required=True)
    pledge.add_argument("--gift-aid", action="store_true")
    pledge.add_argument("--on")
    pledge.set_defaults(handler=_pledge)

    pay = sub.add_parser("pay", help="bank a pledge exactly")
    pay.add_argument("pledge")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--method", choices=appeals.METHODS, required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    cancel_pledge = sub.add_parser("cancel-pledge", help="cancel a pledge")
    cancel_pledge.add_argument("pledge")
    cancel_pledge.add_argument("--reason", required=True)
    cancel_pledge.set_defaults(handler=_cancel_pledge)

    close = sub.add_parser("close", help="close; arithmetic decides success or failure")
    close.add_argument("appeal")
    close.add_argument("--on")
    close.add_argument(
        "--force", action="store_true", help="close short of target before the date"
    )
    close.set_defaults(handler=_close)

    cancel = sub.add_parser("cancel", help="cancel an appeal with no money")
    cancel.add_argument("appeal")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    refund = sub.add_parser("refund", help="refund a failed appeal pledge")
    refund.add_argument("pledge")
    refund.add_argument("--on")
    refund.set_defaults(handler=_refund)

    listing = sub.add_parser("list", help="appeals by closing date")
    listing.add_argument("--status", choices=appeals.STATUSES)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one appeal with its pledges")
    show.add_argument("appeal")
    show.set_defaults(handler=_show)

    chase = sub.add_parser("chase", help="unpaid pledges, refunds owed, closing soon")
    chase.add_argument("--on")
    chase.set_defaults(handler=_chase)

    report = sub.add_parser("report", help="appeals by purpose")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
