"""CLI handlers for charters, footplate experiences and station hires."""

from __future__ import annotations

import argparse
from typing import Any

from . import charters
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charter": charters.create_charter(
            store,
            args.actor,
            customer=args.customer,
            kind=args.kind,
            hire_date=parse_date(args.date),
            starts_min=parse_time_minutes(args.starts),
            ends_min=parse_time_minutes(args.ends),
            party_size=args.party,
            formation=args.formation,
            locomotive=args.locomotive,
            station=args.station,
            from_station=args.from_station,
            to_station=args.to_station,
            notes=args.notes or "",
            on=optional_on(args),
        )
    }


def _quote(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charter": charters.quote_charter(
            store,
            args.actor,
            args.ref,
            price_cents=parse_money_cents(args.price),
            deposit_cents=parse_money_cents(args.deposit) if args.deposit else 0,
        )
    }


def _confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charter": charters.confirm_charter(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charter": charters.complete_charter(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charter": charters.cancel_charter(
            store, args.actor, args.ref, on=optional_on(args), reason=args.reason or ""
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charters": charters.list_charters(
            store,
            status=args.status,
            kind=args.kind,
            from_date=parse_date(args.from_date) if args.from_date else None,
            to_date=parse_date(args.to_date) if args.to_date else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"charter": charters.show_charter(store, args.ref)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "charters": charters.charter_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "charter", help="charter trains, footplate experiences, station hires"
    )
    sub = cmd.add_subparsers(dest="charter_command", required=True)

    create = sub.add_parser("create", help="open a hire enquiry")
    create.add_argument("customer")
    create.add_argument("--kind", choices=charters.CHARTER_KINDS, required=True)
    create.add_argument("--date", required=True, help="hire date YYYY-MM-DD")
    create.add_argument("--starts", required=True, help="HH:MM")
    create.add_argument("--ends", required=True, help="HH:MM")
    create.add_argument("--party", type=int, default=1)
    create.add_argument("--formation", help="charter_train: formation code")
    create.add_argument("--from", dest="from_station", help="charter_train: from")
    create.add_argument("--to", dest="to_station", help="charter_train: to")
    create.add_argument("--locomotive", help="footplate: locomotive number")
    create.add_argument("--station", help="station_event: station code")
    create.add_argument("--notes")
    create.add_argument("--on", help="today, for backdated entry checks")
    create.set_defaults(handler=_create)

    quote = sub.add_parser("quote", help="price an enquiry")
    quote.add_argument("ref")
    quote.add_argument("--price", required=True, help="e.g. 2500.00")
    quote.add_argument("--deposit", help="e.g. 500.00")
    quote.set_defaults(handler=_quote)

    confirm = sub.add_parser("confirm", help="confirm and invoice the deposit")
    confirm.add_argument("ref")
    confirm.add_argument("--on")
    confirm.set_defaults(handler=_confirm)

    complete = sub.add_parser("complete", help="complete and invoice the balance")
    complete.add_argument("ref")
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel with notice-based fee tiers")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.add_argument("--reason")
    cancel.set_defaults(handler=_cancel)

    listing = sub.add_parser("list", help="list hires")
    listing.add_argument("--status", choices=charters.CHARTER_STATUSES)
    listing.add_argument("--kind", choices=charters.CHARTER_KINDS)
    listing.add_argument("--from", dest="from_date")
    listing.add_argument("--to", dest="to_date")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one hire with its invoices")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    report = sub.add_parser("report", help="hires, value, fees by period")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
