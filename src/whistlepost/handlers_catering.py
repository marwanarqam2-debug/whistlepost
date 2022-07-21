"""CLI handlers for onboard catering pre-orders."""

from __future__ import annotations

import argparse
from typing import Any

from . import catering
from .errors import ValidationError
from .store import Store
from .values import parse_date, parse_money_cents


def _parse_lines(raw: list[str]) -> list[tuple[str, int]]:
    lines: list[tuple[str, int]] = []
    for entry in raw:
        code, sep, qty = entry.partition(":")
        if not sep or not qty.isdigit():
            raise ValidationError(f"line must look like PRODUCT:QTY, got {entry!r}")
        lines.append((code, int(qty)))
    return lines


def _place(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "order": catering.place_order(
            store,
            args.actor,
            booking_ref=args.booking,
            serve_station=args.serve_at,
            lines=_parse_lines(args.line),
            allergy=args.allergy,
            dietary_notes=args.dietary or "",
            on=parse_date(args.on) if args.on else None,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "orders": catering.list_orders(
            store,
            status=args.status,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"order": catering.show_order(store, args.ref)}


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "order": catering.pay_order(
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
        "order": catering.cancel_order(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return {
            "order": catering.set_order_status(
                store,
                args.actor,
                args.ref,
                status=status,
                on=parse_date(args.on) if args.on else None,
            )
        }

    return handler


def _kitchen(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return catering.kitchen_list(store, on=parse_date(args.on))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return catering.catering_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("catering", help="buffet pre-orders")
    sub = cmd.add_subparsers(dest="catering_command", required=True)

    place = sub.add_parser("place", help="place a pre-order on a booking")
    place.add_argument("--booking", required=True)
    place.add_argument("--serve-at", required=True, help="station code")
    place.add_argument(
        "--line",
        action="append",
        required=True,
        help="PRODUCT:QTY, repeatable",
    )
    place.add_argument("--allergy", action="store_true")
    place.add_argument("--dietary", help="allergy/dietary note")
    place.add_argument("--on", help="order date")
    place.set_defaults(handler=_place)

    listing = sub.add_parser("list", help="list pre-orders")
    listing.add_argument("--status", choices=catering.STATUSES)
    listing.add_argument("--on", help="travel date")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one order")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    pay = sub.add_parser("pay", help="pay exactly; stock is taken")
    pay.add_argument("ref")
    pay.add_argument("--amount", required=True, help="e.g. 12.50")
    pay.add_argument("--method", choices=catering.PAYMENT_METHODS, required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    cancel = sub.add_parser("cancel", help="cancel, refunding by notice")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    for name, status, help_text in (
        ("prepare", "preparing", "buffet is making it"),
        ("serve", "served", "handed to the passenger"),
        ("no-show", "no_show", "paid but never collected"),
    ):
        outcome = sub.add_parser(name, help=help_text)
        outcome.add_argument("ref")
        outcome.add_argument("--on")
        outcome.set_defaults(handler=_status(status))

    kitchen = sub.add_parser("kitchen", help="what to make for a day")
    kitchen.add_argument("--on", required=True)
    kitchen.set_defaults(handler=_kitchen)

    report = sub.add_parser("report", help="orders, margin and refunds")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
