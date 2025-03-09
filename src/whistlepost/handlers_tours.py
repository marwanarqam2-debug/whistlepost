"""CLI handlers for guided tours."""

from __future__ import annotations

import argparse
from typing import Any

from . import tours
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.add_tour(
        store,
        args.actor,
        kind=args.kind,
        guide_ref=args.guide,
        station_ref=args.station,
        tour_on=parse_date(args.date),
        start_min=parse_time_minutes(args.start),
        end_min=parse_time_minutes(args.end),
        price_per_head_cents=parse_money_cents(args.price),
        section_ref=args.section,
        capacity=args.capacity,
        on=optional_on(args),
    )


def _book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.book(
        store,
        args.actor,
        args.tour,
        lead_name=args.lead,
        party_size=args.party,
        youngest_age=args.youngest,
        on=optional_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.pay(
        store,
        args.actor,
        args.booking,
        amount_cents=parse_money_cents(args.amount),
        method=args.method,
        on=optional_on(args),
    )


def _confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.confirm_booking(store, args.actor, args.booking, on=optional_on(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.cancel_booking(
        store, args.actor, args.booking, reason=args.reason, on=optional_on(args)
    )


def _no_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.no_show(store, args.actor, args.booking, on=optional_on(args))


def _confirm_tour(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.confirm_tour(store, args.actor, args.tour, on=optional_on(args))


def _reschedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.reschedule(
        store,
        args.actor,
        args.tour,
        tour_on=parse_date(args.date),
        start_min=parse_time_minutes(args.start) if args.start else None,
        end_min=parse_time_minutes(args.end) if args.end else None,
        on=optional_on(args),
    )


def _cancel_tour(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.cancel_tour(
        store, args.actor, args.tour, reason=args.reason, on=optional_on(args)
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.complete(store, args.actor, args.tour, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = tours.list_tours(
        store,
        status=args.status,
        kind=args.kind,
        guide_ref=args.guide,
        on=optional_on(args),
    )
    return {"tours": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.show_tour(store, args.tour, on=optional_on(args))


def _show_booking(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.show_booking(store, args.booking, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tours.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("tour", help="guided tours")
    sub = cmd.add_subparsers(dest="tour_command", required=True)

    add = sub.add_parser("add", help="schedule a guided tour")
    add.add_argument("--kind", choices=tours.KINDS, required=True)
    add.add_argument("--guide", required=True)
    add.add_argument("--station", required=True, help="meeting station")
    add.add_argument("--section", help="section walked (required for yard_walk)")
    add.add_argument("--date", required=True)
    add.add_argument("--start", required=True, help="HH:MM")
    add.add_argument("--end", required=True, help="HH:MM")
    add.add_argument("--price", required=True, help="per head, dollars e.g. 15")
    add.add_argument("--capacity", type=int, help="below the kind's cap")
    add.add_argument("--on", help="booking date")
    add.set_defaults(handler=_add)

    book = sub.add_parser("book", help="book a party onto a tour")
    book.add_argument("tour")
    book.add_argument("--lead", required=True, help="lead visitor name")
    book.add_argument("--party", type=int, required=True, help="party size")
    book.add_argument("--youngest", type=int, required=True, help="youngest age")
    book.add_argument("--on")
    book.set_defaults(handler=_book)

    pay = sub.add_parser("pay", help="take a booking payment")
    pay.add_argument("booking")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--method", choices=tours.PAYMENT_METHODS, default="card")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    confirm = sub.add_parser("confirm", help="confirm a booking, deposit in")
    confirm.add_argument("booking")
    confirm.add_argument("--on")
    confirm.set_defaults(handler=_confirm)

    cancel = sub.add_parser("cancel", help="cancel a booking, refund by notice")
    cancel.add_argument("booking")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    no_show = sub.add_parser("no-show", help="party never arrived")
    no_show.add_argument("booking")
    no_show.add_argument("--on")
    no_show.set_defaults(handler=_no_show)

    confirm_tour = sub.add_parser(
        "confirm-tour", help="commit to run it, minimum group met"
    )
    confirm_tour.add_argument("tour")
    confirm_tour.add_argument("--on")
    confirm_tour.set_defaults(handler=_confirm_tour)

    move = sub.add_parser("reschedule", help="move a tour")
    move.add_argument("tour")
    move.add_argument("--date", required=True)
    move.add_argument("--start")
    move.add_argument("--end")
    move.add_argument("--on")
    move.set_defaults(handler=_reschedule)

    cancel_tour = sub.add_parser("cancel-tour", help="railway cancels, full refunds")
    cancel_tour.add_argument("tour")
    cancel_tour.add_argument("--reason", required=True)
    cancel_tour.add_argument("--on")
    cancel_tour.set_defaults(handler=_cancel_tour)

    complete = sub.add_parser("complete", help="complete a run tour")
    complete.add_argument("tour")
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    listing = sub.add_parser("list", help="list tours")
    listing.add_argument("--status", choices=tours.TOUR_STATUSES)
    listing.add_argument("--kind", choices=tours.KINDS)
    listing.add_argument("--guide")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one tour with its bookings")
    show.add_argument("tour")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    show_booking = sub.add_parser("show-booking", help="show one booking")
    show_booking.add_argument("booking")
    show_booking.add_argument("--on")
    show_booking.set_defaults(handler=_show_booking)

    due = sub.add_parser("due", help="deposits, balances and thin tours due")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="guided tour totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
