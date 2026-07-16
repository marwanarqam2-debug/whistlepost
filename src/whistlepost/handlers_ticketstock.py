"""CLI handlers for Edmondson ticket stock."""

from __future__ import annotations

import argparse
from typing import Any

from . import ticketstock
from .handler_helpers import optional_on
from .store import Store
from .values import parse_money_cents


def _book_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.open_book(
        store,
        args.actor,
        station_ref=args.station,
        kind=args.kind,
        serial_from=args.serial_from,
        serial_to=args.serial_to,
        face_cents=parse_money_cents(args.face),
        on=optional_on(args),
    )


def _book_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ticketstock.list_books(store, station_ref=args.station, status=args.status)
    return {"books": rows, "count": len(rows)}


def _book_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.show_book(store, args.book)


def _book_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.close_book(
        store, args.actor, args.book, reason=args.reason or "", on=optional_on(args)
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.issue(
        store,
        args.actor,
        args.book,
        quantity=args.quantity,
        person_ref=args.by,
        on=optional_on(args),
    )


def _spoil(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.spoil(
        store,
        args.actor,
        args.book,
        quantity=args.quantity,
        person_ref=args.by,
        reason=args.reason,
        on=optional_on(args),
    )


def _count(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.count_stock(
        store,
        args.actor,
        args.book,
        counted_remaining=args.counted,
        counted_by_ref=args.by,
        on=optional_on(args),
    )


def _resolve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.resolve_count(
        store, args.actor, args.count, resolution=args.resolution, on=optional_on(args)
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ticketstock.ticketstock_report(store, low_stock=args.low_stock)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "ticketstock", help="Edmondson ticket stock books and counts"
    )
    sub = cmd.add_subparsers(dest="ticketstock_command", required=True)

    book = sub.add_parser("book", help="stock books")
    book_sub = book.add_subparsers(dest="book_command", required=True)
    add = book_sub.add_parser("add", help="open a serial-range book")
    add.add_argument("--station", required=True)
    add.add_argument("--kind", choices=ticketstock.TICKET_KINDS, required=True)
    add.add_argument("--serial-from", type=int, required=True)
    add.add_argument("--serial-to", type=int, required=True)
    add.add_argument("--face", required=True, help="face value, e.g. 12.50")
    add.add_argument("--on")
    add.set_defaults(handler=_book_add)
    listing = book_sub.add_parser("list", help="stock books")
    listing.add_argument("--station")
    listing.add_argument("--status", choices=tuple(ticketstock.BOOK_STATUSES))
    listing.set_defaults(handler=_book_list)
    show = book_sub.add_parser("show", help="one book with movements and counts")
    show.add_argument("book")
    show.set_defaults(handler=_book_show)
    close = book_sub.add_parser("close", help="close a book")
    close.add_argument("book")
    close.add_argument("--reason")
    close.add_argument("--on")
    close.set_defaults(handler=_book_close)

    issue = sub.add_parser("issue", help="issue the next serials to the window")
    issue.add_argument("book")
    issue.add_argument("--quantity", type=int, required=True)
    issue.add_argument("--by", required=True)
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)

    spoil = sub.add_parser("spoil", help="spoil the next serials, reason stated")
    spoil.add_argument("book")
    spoil.add_argument("--quantity", type=int, required=True)
    spoil.add_argument("--by", required=True)
    spoil.add_argument("--reason", required=True)
    spoil.add_argument("--on")
    spoil.set_defaults(handler=_spoil)

    count = sub.add_parser("count", help="count remaining stock against the book")
    count.add_argument("book")
    count.add_argument("--counted", type=int, required=True)
    count.add_argument("--by", required=True)
    count.add_argument("--on")
    count.set_defaults(handler=_count)

    resolve = sub.add_parser("resolve", help="resolve a count discrepancy")
    resolve.add_argument("count")
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--on")
    resolve.set_defaults(handler=_resolve)

    report = sub.add_parser(
        "report", help="remaining stock, face value and discrepancies"
    )
    report.add_argument("--low-stock", type=int, default=ticketstock.DEFAULT_LOW_STOCK)
    report.set_defaults(handler=_report)
