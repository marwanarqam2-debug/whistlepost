"""CLI handlers for special-event trains."""

from __future__ import annotations

import argparse
from typing import Any

from . import events
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "event": events.create_event(
            store,
            args.actor,
            service_ref=args.service,
            theme=args.theme,
            title=args.title,
            capacity=args.capacity,
            ticket_price_cents=parse_money_cents(args.price),
            sales_open_on=parse_date(args.sales_open),
            sales_close_on=parse_date(args.sales_close),
            organiser=args.organiser,
            event_fee_cents=parse_money_cents(args.fee) if args.fee else 0,
            notes=args.notes or "",
            service_date=parse_date(args.service_date) if args.service_date else None,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"events": events.list_events(store, status=args.status, theme=args.theme)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"event": events.show_event(store, args.ref)}


def _publish(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "event": events.publish_event(store, args.actor, args.ref, on=optional_on(args))
    }


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"event": events.close_event(store, args.actor, args.ref)}


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "event": events.complete_event(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "event": events.cancel_event(
            store, args.actor, args.ref, on=optional_on(args), reason=args.reason or ""
        )
    }


def _book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "booking": events.book_event(
            store,
            args.actor,
            args.ref,
            customer_name=args.customer,
            party_size=args.party,
            contact=args.contact or "",
            notes=args.notes or "",
            on=optional_on(args),
        )
    }


def _bookings(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"bookings": events.list_event_bookings(store, args.ref, status=args.status)}


def _booking_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "booking": events.set_event_booking_status(
            store, args.actor, args.ref, args.status, on=optional_on(args)
        )
    }


def _booking_amend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "booking": events.amend_event_booking(
            store, args.actor, args.ref, party_size=args.party
        )
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "events": events.event_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("event", help="special-event trains")
    sub = cmd.add_subparsers(dest="event_command", required=True)

    create = sub.add_parser("create", help="create a draft event on a special service")
    create.add_argument("service")
    create.add_argument("--theme", choices=events.THEMES, required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--capacity", type=int, required=True)
    create.add_argument("--price", required=True, help="ticket price, e.g. 45.00")
    create.add_argument("--sales-open", required=True)
    create.add_argument("--sales-close", required=True)
    create.add_argument("--organiser", help="organiser customer code")
    create.add_argument("--fee", help="organiser event fee, e.g. 500.00")
    create.add_argument("--notes")
    create.add_argument("--service-date")
    create.set_defaults(handler=_create)

    listing = sub.add_parser("list", help="list special events")
    listing.add_argument("--status", choices=events.EVENT_STATUSES)
    listing.add_argument("--theme", choices=events.THEMES)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one event, crew gaps and invoices")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    publish = sub.add_parser(
        "publish", help="put tickets on sale (crew/fitness checks)"
    )
    publish.add_argument("ref")
    publish.add_argument("--on")
    publish.set_defaults(handler=_publish)

    close = sub.add_parser("close", help="close ticket sales")
    close.add_argument("ref")
    close.set_defaults(handler=_close)

    complete = sub.add_parser("complete", help="complete after the event runs")
    complete.add_argument("ref")
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel, refunding paid tickets in full")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.add_argument("--reason")
    cancel.set_defaults(handler=_cancel)

    book = sub.add_parser("book", help="book event tickets")
    book.add_argument("ref")
    book.add_argument("--customer", required=True)
    book.add_argument("--party", type=int, required=True)
    book.add_argument("--contact")
    book.add_argument("--notes", help="dietary/access notes")
    book.add_argument("--on")
    book.set_defaults(handler=_book)

    bookings = sub.add_parser("bookings", help="list an event's bookings")
    bookings.add_argument("ref")
    bookings.add_argument("--status", choices=tuple(events.BOOKING_STATUSES))
    bookings.set_defaults(handler=_bookings)

    booking_status = sub.add_parser("booking-status", help="paid/checked_in/cancelled")
    booking_status.add_argument("ref")
    booking_status.add_argument("status", choices=("paid", "checked_in", "cancelled"))
    booking_status.add_argument("--on")
    booking_status.set_defaults(handler=_booking_status)

    booking_amend = sub.add_parser("booking-amend", help="change a reserved party size")
    booking_amend.add_argument("ref")
    booking_amend.add_argument("--party", type=int, required=True)
    booking_amend.set_defaults(handler=_booking_amend)

    report = sub.add_parser("report", help="event summary over a range")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
