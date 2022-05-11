"""CLI handlers for season tickets and travel passes."""

from __future__ import annotations

import argparse
from typing import Any

from . import passes
from .store import Store
from .values import parse_date, parse_money_cents


def _type_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass_type": passes.add_pass_type(
            store,
            args.actor,
            code=args.code,
            name=args.name,
            category=args.category,
            duration_days=args.days,
            price_cents=parse_money_cents(args.price),
            member_discount_percent=args.member_discount,
            replacement_fee_cents=parse_money_cents(args.replacement_fee or "0"),
            admin_fee_cents=parse_money_cents(args.admin_fee or "0"),
            zone_from_ref=args.zone_from,
            zone_to_ref=args.zone_to,
        )
    }


def _type_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"pass_types": passes.list_pass_types(store, status=args.status)}


def _type_price(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass_type": passes.set_pass_type_price(
            store, args.actor, args.ref, parse_money_cents(args.price)
        )
    }


def _type_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass_type": passes.set_pass_type_status(
            store, args.actor, args.ref, args.status
        )
    }


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.issue_pass(
            store,
            args.actor,
            type_ref=args.type,
            holder_name=args.holder,
            holder_category=args.category,
            member_ref=args.member,
            customer_ref=args.customer,
            valid_from=parse_date(args.from_date) if args.from_date else None,
            issued_on=parse_date(args.on) if args.on else None,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "passes": passes.list_passes(
            store,
            status=args.status,
            member_ref=args.member,
            type_ref=args.type,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.show_pass(
            store, args.ref, on=parse_date(args.on) if args.on else None
        )
    }


def _use(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.record_use(
            store,
            args.actor,
            args.ref,
            args.service,
            on=parse_date(args.on) if args.on else None,
            board_ref=args.board,
            alight_ref=args.alight,
        )
    }


def _uses(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"uses": passes.list_uses(store, args.ref)}


def _block(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.block_pass(
            store,
            args.actor,
            args.ref,
            reason=args.reason,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _reinstate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.reinstate_pass(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _replace(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.replace_pass(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
            fee_cents=parse_money_cents(args.fee) if args.fee else None,
        )
    }


def _surrender(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pass": passes.surrender_pass(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _sweep(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return passes.expiry_sweep(
        store, args.actor, on=parse_date(args.on) if args.on else None
    )


def _expiring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return passes.expiring(
        store,
        on=parse_date(args.on) if args.on else None,
        within_days=args.within,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return passes.pass_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("pass", help="season tickets and travel passes")
    sub = cmd.add_subparsers(dest="pass_command", required=True)

    type_add = sub.add_parser("type-add", help="define a pass type")
    type_add.add_argument("code")
    type_add.add_argument("name")
    type_add.add_argument("--category", choices=passes.PASS_CATEGORIES, required=True)
    type_add.add_argument("--days", type=int, required=True)
    type_add.add_argument("--price", required=True, help="e.g. 120.00")
    type_add.add_argument("--member-discount", type=int, default=0, help="percent")
    type_add.add_argument("--replacement-fee", help="e.g. 10.00")
    type_add.add_argument("--admin-fee", help="surrender admin fee, e.g. 5.00")
    type_add.add_argument("--zone-from", help="zone end station (omit: whole line)")
    type_add.add_argument("--zone-to")
    type_add.set_defaults(handler=_type_add)

    type_list = sub.add_parser("type-list", help="list pass types")
    type_list.add_argument("--status")
    type_list.set_defaults(handler=_type_list)

    type_price = sub.add_parser("type-price", help="reprice a pass type")
    type_price.add_argument("ref")
    type_price.add_argument("price")
    type_price.set_defaults(handler=_type_price)

    type_status = sub.add_parser("type-status", help="retire or revive a type")
    type_status.add_argument("ref")
    type_status.add_argument("status", choices=sorted(passes.TYPE_STATUSES))
    type_status.set_defaults(handler=_type_status)

    issue = sub.add_parser("issue", help="issue a pass to a holder")
    issue.add_argument("--type", required=True)
    issue.add_argument("--holder", required=True)
    issue.add_argument("--category", choices=passes.PASS_CATEGORIES)
    issue.add_argument("--member", help="member code (required for member passes)")
    issue.add_argument("--customer")
    issue.add_argument("--from", dest="from_date", help="first valid day")
    issue.add_argument("--on", help="issue date, default today")
    issue.set_defaults(handler=_issue)

    listing = sub.add_parser("list", help="list passes")
    listing.add_argument("--status")
    listing.add_argument("--member")
    listing.add_argument("--type")
    listing.add_argument("--on", help="date for in-date/days-remaining")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one pass")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    use = sub.add_parser("use", help="record a journey on a service")
    use.add_argument("ref")
    use.add_argument("service")
    use.add_argument("--on", help="service date")
    use.add_argument("--board", help="boarding station (default service start)")
    use.add_argument("--alight", help="alighting station (default service end)")
    use.set_defaults(handler=_use)

    uses = sub.add_parser("uses", help="journeys recorded on a pass")
    uses.add_argument("ref")
    uses.set_defaults(handler=_uses)

    block = sub.add_parser("block", help="block a lost/stolen/damaged pass")
    block.add_argument("ref")
    block.add_argument("--reason", choices=passes.BLOCK_REASONS, required=True)
    block.add_argument("--on")
    block.set_defaults(handler=_block)

    reinstate = sub.add_parser("reinstate", help="unblock a pass that turned up")
    reinstate.add_argument("ref")
    reinstate.add_argument("--on")
    reinstate.set_defaults(handler=_reinstate)

    replace = sub.add_parser("replace", help="replace a blocked pass for the fee")
    replace.add_argument("ref")
    replace.add_argument("--on")
    replace.add_argument("--fee", help="override the snapshot fee, e.g. 0")
    replace.set_defaults(handler=_replace)

    surrender = sub.add_parser("surrender", help="pro-rata refund and cancel")
    surrender.add_argument("ref")
    surrender.add_argument("--on")
    surrender.set_defaults(handler=_surrender)

    sweep = sub.add_parser("sweep", help="expire passes past their last day")
    sweep.add_argument("--on")
    sweep.set_defaults(handler=_sweep)

    expiring = sub.add_parser("expiring", help="passes ending soon")
    expiring.add_argument("--on")
    expiring.add_argument("--within", type=int, default=30)
    expiring.set_defaults(handler=_expiring)

    report = sub.add_parser("report", help="issues, revenue and usage")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
