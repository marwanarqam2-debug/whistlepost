"""CLI handlers for cycle and bulky-item van reservations."""

from __future__ import annotations

import argparse
from typing import Any

from . import cycles
from .store import Store
from .values import parse_date, parse_money_cents


def _availability(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cycles.availability(
        store, args.service, on=parse_date(args.on) if args.on else None
    )


def _reserve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "reservation": cycles.reserve(
            store,
            args.actor,
            booking_ref=args.booking,
            board_station=args.board,
            alight_station=args.alight,
            item_kind=args.kind,
            quantity=args.quantity,
            on=parse_date(args.on) if args.on else None,
            notes=args.notes or "",
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "reservations": cycles.list_reservations(
            store,
            status=args.status,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"reservation": cycles.show_reservation(store, args.ref)}


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "reservation": cycles.pay(
            store,
            args.actor,
            args.ref,
            amount_cents=parse_money_cents(args.amount),
            method=args.method,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "reservation": cycles.cancel(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return {
            "reservation": cycles.set_status(
                store,
                args.actor,
                args.ref,
                status=status,
                on=parse_date(args.on) if args.on else None,
            )
        }

    return handler


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return cycles.cycle_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("cycle", help="cycles and bulky items")
    sub = cmd.add_subparsers(dest="cycle_command", required=True)

    availability = sub.add_parser("availability", help="van spaces on a service")
    availability.add_argument("--service", required=True)
    availability.add_argument("--on", help="service date")
    availability.set_defaults(handler=_availability)

    reserve = sub.add_parser("reserve", help="reserve van space on a booking")
    reserve.add_argument("--booking", required=True)
    reserve.add_argument("--board", required=True)
    reserve.add_argument("--alight", required=True)
    reserve.add_argument("--kind", choices=cycles.ITEM_KINDS, required=True)
    reserve.add_argument("--quantity", type=int, default=1)
    reserve.add_argument("--on", help="reservation date")
    reserve.add_argument("--notes")
    reserve.set_defaults(handler=_reserve)

    listing = sub.add_parser("list", help="list reservations")
    listing.add_argument("--status", choices=cycles.STATUSES)
    listing.add_argument("--on", help="travel date")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one reservation")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    pay = sub.add_parser("pay", help="pay the exact fee")
    pay.add_argument("ref")
    pay.add_argument("--amount", required=True, help="e.g. 5.00")
    pay.add_argument("--method", choices=cycles.PAYMENT_METHODS, required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    cancel = sub.add_parser("cancel", help="cancel, refunding by notice")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    for name, status, help_text in (
        ("load", "loaded", "items loaded on the train"),
        ("collect", "collected", "items collected at destination"),
        ("no-show", "no_show", "paid but never turned up"),
    ):
        outcome = sub.add_parser(name, help=help_text)
        outcome.add_argument("ref")
        outcome.add_argument("--on")
        outcome.set_defaults(handler=_status(status))

    report = sub.add_parser("report", help="items, fees and waitlist")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
