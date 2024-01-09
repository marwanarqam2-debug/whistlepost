"""CLI handlers for memberships and donations."""

from __future__ import annotations

import argparse
from typing import Any

from . import membership
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _type_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "membership_type": membership.add_type(
            store,
            args.actor,
            code=args.code,
            name=args.name,
            price_cents=parse_money_cents(args.price),
            duration_months=args.months,
            max_people=args.max_people,
        )
    }


def _type_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"membership_types": membership.list_types(store)}


def _type_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "membership_type": membership.set_type_status(
            store, args.actor, args.code, args.status
        )
    }


def _join(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "member": membership.join(
            store,
            args.actor,
            name=args.name,
            type_ref=args.type,
            email=args.email or "",
            people=args.people,
            gift_aid=args.gift_aid,
            on=optional_on(args),
            code=args.code,
        )
    }


def _member_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "members": membership.list_members(
            store,
            status=args.status,
            expiring_within_days=args.expiring_days,
            on=optional_on(args),
        )
    }


def _member_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"member": membership.show_member(store, args.ref, on=optional_on(args))}


def _renew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "member": membership.renew(store, args.actor, args.ref, on=optional_on(args))
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "member": membership.cancel_member(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _lapse(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "lapse_sweep": membership.lapse_sweep(store, args.actor, on=optional_on(args))
    }


def _donate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "donation": membership.record_donation(
            store,
            args.actor,
            amount_cents=parse_money_cents(args.amount),
            donor_name=args.donor or "",
            member=args.member,
            purpose=args.purpose,
            gift_aid=True if args.gift_aid else None,
            on=optional_on(args),
        )
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "membership": membership.membership_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
            on=optional_on(args),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("member", help="memberships and donations")
    sub = cmd.add_subparsers(dest="member_command", required=True)

    type_add = sub.add_parser("type-add", help="define a membership type")
    type_add.add_argument("code")
    type_add.add_argument("name")
    type_add.add_argument("--price", required=True, help="e.g. 35.00")
    type_add.add_argument("--months", type=int, default=12, help="0 = life")
    type_add.add_argument("--max-people", type=int, default=1)
    type_add.set_defaults(handler=_type_add)

    type_list = sub.add_parser("types", help="list membership types")
    type_list.set_defaults(handler=_type_list)

    type_status = sub.add_parser("type-status", help="retire/reactivate a type")
    type_status.add_argument("code")
    type_status.add_argument("status", choices=("active", "retired"))
    type_status.set_defaults(handler=_type_status)

    join = sub.add_parser("join", help="join a member")
    join.add_argument("name")
    join.add_argument("--type", required=True)
    join.add_argument("--email")
    join.add_argument("--people", type=int, default=1)
    join.add_argument("--gift-aid", action="store_true")
    join.add_argument("--code", help="member code (default auto M0001...)")
    join.add_argument("--on")
    join.set_defaults(handler=_join)

    listing = sub.add_parser("list", help="list members")
    listing.add_argument("--status", choices=("active", "lapsed", "cancelled"))
    listing.add_argument("--expiring-days", type=int)
    listing.add_argument("--on")
    listing.set_defaults(handler=_member_list)

    show = sub.add_parser("show", help="show one member")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_member_show)

    renew = sub.add_parser("renew", help="renew a membership")
    renew.add_argument("ref")
    renew.add_argument("--on")
    renew.set_defaults(handler=_renew)

    cancel = sub.add_parser("cancel", help="cancel a membership")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    lapse = sub.add_parser("lapse-sweep", help="mark expired members lapsed")
    lapse.add_argument("--on")
    lapse.set_defaults(handler=_lapse)

    donate = sub.add_parser("donate", help="record a donation")
    donate.add_argument("amount", help="e.g. 50.00")
    donate.add_argument("--donor")
    donate.add_argument("--member", help="member code")
    donate.add_argument("--purpose", choices=membership.PURPOSES, default="general")
    donate.add_argument("--gift-aid", action="store_true")
    donate.add_argument("--on")
    donate.set_defaults(handler=_donate)

    report = sub.add_parser("report", help="members, income, Gift Aid reclaim")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
