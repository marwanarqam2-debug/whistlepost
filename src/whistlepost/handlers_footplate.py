"""CLI handlers for footplate experiences."""

from __future__ import annotations

import argparse
from typing import Any

from . import footplate
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.book(
        store,
        args.actor,
        kind=args.kind,
        locomotive_ref=args.locomotive,
        instructor_ref=args.instructor,
        participant_name=args.participant,
        participant_age=args.age,
        session_on=parse_date(args.date),
        start_min=parse_time_minutes(args.start),
        end_min=parse_time_minutes(args.end),
        price_cents=parse_money_cents(args.price),
        station_ref=args.station,
        on=optional_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.pay(
        store,
        args.actor,
        args.session,
        amount_cents=parse_money_cents(args.amount),
        method=args.method,
        on=optional_on(args),
    )


def _confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.confirm(store, args.actor, args.session, on=optional_on(args))


def _reschedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.reschedule(
        store,
        args.actor,
        args.session,
        session_on=parse_date(args.date),
        start_min=parse_time_minutes(args.start) if args.start else None,
        end_min=parse_time_minutes(args.end) if args.end else None,
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.cancel(
        store, args.actor, args.session, reason=args.reason, on=optional_on(args)
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.complete(
        store,
        args.actor,
        args.session,
        trips=args.trips,
        briefing_signed=args.briefing_signed,
        on=optional_on(args),
    )


def _no_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.no_show(store, args.actor, args.session, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = footplate.list_sessions(
        store,
        status=args.status,
        kind=args.kind,
        locomotive_ref=args.locomotive,
        on=optional_on(args),
    )
    return {"sessions": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.show_session(store, args.session, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return footplate.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("footplate", help="footplate experiences")
    sub = cmd.add_subparsers(dest="footplate_command", required=True)

    book = sub.add_parser("book", help="book a footplate session")
    book.add_argument("--kind", choices=footplate.KINDS, required=True)
    book.add_argument("--locomotive", required=True)
    book.add_argument("--instructor", required=True)
    book.add_argument("--participant", required=True)
    book.add_argument("--age", type=int, required=True)
    book.add_argument("--date", required=True)
    book.add_argument("--start", required=True, help="HH:MM")
    book.add_argument("--end", required=True, help="HH:MM")
    book.add_argument("--price", required=True, help="dollars, e.g. 350")
    book.add_argument("--station")
    book.add_argument("--on", help="booking date")
    book.set_defaults(handler=_book)

    pay = sub.add_parser("pay", help="take a payment")
    pay.add_argument("session")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--method", choices=footplate.PAYMENT_METHODS, default="card")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    confirm = sub.add_parser("confirm", help="confirm once the deposit is in")
    confirm.add_argument("session")
    confirm.add_argument("--on")
    confirm.set_defaults(handler=_confirm)

    move = sub.add_parser("reschedule", help="move a session")
    move.add_argument("session")
    move.add_argument("--date", required=True)
    move.add_argument("--start")
    move.add_argument("--end")
    move.add_argument("--on")
    move.set_defaults(handler=_reschedule)

    cancel = sub.add_parser("cancel", help="cancel, refund by notice")
    cancel.add_argument("session")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    complete = sub.add_parser("complete", help="complete a run session")
    complete.add_argument("session")
    complete.add_argument("--trips", type=int, default=1)
    complete.add_argument("--briefing-signed", action="store_true")
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    no_show = sub.add_parser("no-show", help="participant never arrived")
    no_show.add_argument("session")
    no_show.add_argument("--on")
    no_show.set_defaults(handler=_no_show)

    listing = sub.add_parser("list", help="list sessions")
    listing.add_argument("--status", choices=footplate.STATUSES)
    listing.add_argument("--kind", choices=footplate.KINDS)
    listing.add_argument("--locomotive")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one session")
    show.add_argument("session")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="deposits and balances due")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="footplate totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
