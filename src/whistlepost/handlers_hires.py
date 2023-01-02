"""CLI handlers for locomotive hires."""

from __future__ import annotations

import argparse
from typing import Any

from . import hires
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return hires.book_hire(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        customer_ref=args.customer,
        direction=args.direction,
        starts_on=parse_date(args.from_date),
        ends_on=parse_date(args.to_date),
        daily_rate_cents=parse_money_cents(args.daily_rate),
        transport_cents=parse_money_cents(args.transport) if args.transport else 0,
        notes=args.notes or "",
    )


def _arrive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return hires.arrive_hire(store, args.actor, args.hire, on=_on(args))


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return hires.return_hire(store, args.actor, args.hire, on=_on(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return hires.cancel_hire(
        store, args.actor, args.hire, reason=args.reason, on=_on(args)
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = hires.list_hires(
        store,
        status=args.status,
        direction=args.direction,
        locomotive_ref=args.locomotive,
    )
    return {"hires": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return hires.show_hire(store, args.hire)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return hires.hires_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("hire", help="locomotive hires in and out")
    sub = cmd.add_subparsers(dest="hire_command", required=True)

    book = sub.add_parser("book", help="book a locomotive hire")
    book.add_argument("locomotive")
    book.add_argument("--customer", required=True)
    book.add_argument("--direction", choices=hires.DIRECTIONS, required=True)
    book.add_argument("--from", dest="from_date", required=True)
    book.add_argument("--to", dest="to_date", required=True)
    book.add_argument("--daily-rate", required=True)
    book.add_argument("--transport")
    book.add_argument("--notes")
    book.set_defaults(handler=_book)

    arrive = sub.add_parser("arrive", help="the engine arrives; clock starts")
    arrive.add_argument("hire")
    arrive.add_argument("--on")
    arrive.set_defaults(handler=_arrive)

    returning = sub.add_parser("return", help="return the engine and invoice")
    returning.add_argument("hire")
    returning.add_argument("--on")
    returning.set_defaults(handler=_return)

    cancel = sub.add_parser("cancel", help="cancel before arrival")
    cancel.add_argument("hire")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    listing = sub.add_parser("list", help="the hire book")
    listing.add_argument("--status", choices=hires.STATUSES)
    listing.add_argument("--direction", choices=hires.DIRECTIONS)
    listing.add_argument("--locomotive")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one hire")
    show.add_argument("hire")
    show.set_defaults(handler=_show)

    report = sub.add_parser("report", help="hires, billing and steaming days")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
