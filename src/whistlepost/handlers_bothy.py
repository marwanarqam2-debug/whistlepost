"""CLI handlers for the bothy."""

from __future__ import annotations

import argparse
from typing import Any

from . import bothy
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _room_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.add_room(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        max_occupants=args.max_occupants,
        station_ref=args.station,
        deposit_cents=parse_money_cents(args.deposit) if args.deposit else 0,
        notes=args.notes or "",
    )


def _rooms(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = bothy.list_rooms(store, station_ref=args.station, status=args.status)
    return {"rooms": rows, "count": len(rows)}


def _room_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.show_room(store, args.room)


def _room_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.set_room_status(store, args.actor, args.room, status="closed")


def _room_reopen(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.set_room_status(store, args.actor, args.room, status="open")


def _bed_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.add_bed(
        store,
        args.actor,
        args.room,
        label=args.label,
        kind=args.kind,
        notes=args.notes or "",
    )


def _beds(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = bothy.list_beds(store, room_ref=args.room, status=args.status)
    return {"beds": rows, "count": len(rows)}


def _bed_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.set_bed_status(store, args.actor, args.bed, status=args.status)


def _book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.book(
        store,
        args.actor,
        bed_ref=args.bed,
        person_ref=args.person,
        check_in_on=parse_date(args.check_in),
        check_out_on=parse_date(args.check_out),
        shift_ref=args.shift,
        notes=args.notes or "",
    )


def _bookings(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = bothy.list_bookings(
        store,
        status=args.status,
        person_ref=args.person,
        room_ref=args.room,
        from_date=parse_date(args.from_date) if args.from_date else None,
        to_date=parse_date(args.to_date) if args.to_date else None,
    )
    return {"bookings": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.show_booking(store, args.booking)


def _deposit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.record_deposit(store, args.actor, args.booking, on=optional_on(args))


def _check_in(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.check_in(store, args.actor, args.booking, on=optional_on(args))


def _check_out(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.check_out(
        store,
        args.actor,
        args.booking,
        key_returned=args.key_returned,
        deduction_cents=parse_money_cents(args.deduction) if args.deduction else 0,
        deduction_reason=args.deduction_reason or "",
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.cancel_booking(store, args.actor, args.booking, on=optional_on(args))


def _no_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.mark_no_show(store, args.actor, args.booking, on=optional_on(args))


def _clean(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.record_cleaning(
        store,
        args.actor,
        args.room,
        cleaner=args.cleaner,
        kind=args.kind,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _occupancy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.occupancy(store, on=optional_on(args), room_ref=args.room)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return bothy.bothy_report(
        store, from_date=parse_date(args.from_date), to_date=parse_date(args.to_date)
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("bothy", help="volunteer overnight accommodation")
    sub = cmd.add_subparsers(dest="bothy_command", required=True)

    room = sub.add_parser("room-add", help="register a bunk room")
    room.add_argument("code")
    room.add_argument("name")
    room.add_argument(
        "--max-occupants",
        type=int,
        required=True,
        help="the fire limit, which may be under the bed count",
    )
    room.add_argument("--station")
    room.add_argument("--deposit", help="key deposit, e.g. 20.00")
    room.add_argument("--notes")
    room.set_defaults(handler=_room_add)

    rooms = sub.add_parser("rooms", help="the bothy room register")
    rooms.add_argument("--station")
    rooms.add_argument("--status", choices=bothy.ROOM_STATUSES)
    rooms.set_defaults(handler=_rooms)

    room_show = sub.add_parser("room-show", help="one room, its beds and cleanings")
    room_show.add_argument("room")
    room_show.set_defaults(handler=_room_show)

    close = sub.add_parser("room-close", help="close a room to bookings")
    close.add_argument("room")
    close.set_defaults(handler=_room_close)

    reopen = sub.add_parser("room-reopen", help="reopen a closed room")
    reopen.add_argument("room")
    reopen.set_defaults(handler=_room_reopen)

    bed = sub.add_parser("bed-add", help="add a bed to a room")
    bed.add_argument("room")
    bed.add_argument("label")
    bed.add_argument("--kind", choices=bothy.BED_KINDS, required=True)
    bed.add_argument("--notes")
    bed.set_defaults(handler=_bed_add)

    beds = sub.add_parser("beds", help="the bed register")
    beds.add_argument("--room")
    beds.add_argument("--status", choices=bothy.BED_STATUSES)
    beds.set_defaults(handler=_beds)

    bed_status = sub.add_parser("bed-status", help="take a bed in or out of service")
    bed_status.add_argument("bed", help="bed id or ROOM/LABEL")
    bed_status.add_argument("--status", choices=bothy.BED_STATUSES, required=True)
    bed_status.set_defaults(handler=_bed_status)

    book = sub.add_parser("book", help="book a bed for a volunteer")
    book.add_argument("bed", help="bed id or ROOM/LABEL")
    book.add_argument("person")
    book.add_argument("--check-in", required=True)
    book.add_argument("--check-out", required=True)
    book.add_argument("--shift", help="the duty shift this stay serves")
    book.add_argument("--notes")
    book.set_defaults(handler=_book)

    bookings = sub.add_parser("bookings", help="the booking book")
    bookings.add_argument("--status", choices=bothy.BOOKING_STATUSES)
    bookings.add_argument("--person")
    bookings.add_argument("--room")
    bookings.add_argument("--from", dest="from_date")
    bookings.add_argument("--to", dest="to_date")
    bookings.set_defaults(handler=_bookings)

    show = sub.add_parser("show", help="one booking in full")
    show.add_argument("booking")
    show.set_defaults(handler=_show)

    deposit = sub.add_parser("deposit", help="record the key deposit paid")
    deposit.add_argument("booking")
    deposit.add_argument("--on")
    deposit.set_defaults(handler=_deposit)

    check_in = sub.add_parser("check-in", help="check a guest in and issue the key")
    check_in.add_argument("booking")
    check_in.add_argument("--on")
    check_in.set_defaults(handler=_check_in)

    check_out = sub.add_parser("check-out", help="check a guest out, refund deposit")
    check_out.add_argument("booking")
    check_out.add_argument(
        "--key-returned",
        action="store_true",
        help="the key is back in the warden's hand",
    )
    check_out.add_argument("--deduction", help="amount kept, e.g. 5.00")
    check_out.add_argument("--deduction-reason")
    check_out.add_argument("--on")
    check_out.set_defaults(handler=_check_out)

    cancel = sub.add_parser("cancel", help="cancel a booking, refund any deposit")
    cancel.add_argument("booking")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    no_show = sub.add_parser("no-show", help="mark a guest who never arrived")
    no_show.add_argument("booking")
    no_show.add_argument("--on")
    no_show.set_defaults(handler=_no_show)

    clean = sub.add_parser("clean", help="record a room cleaning")
    clean.add_argument("room")
    clean.add_argument("--cleaner", required=True)
    clean.add_argument("--kind", choices=bothy.CLEANING_KINDS, default="turnaround")
    clean.add_argument("--notes")
    clean.add_argument("--on")
    clean.set_defaults(handler=_clean)

    occupancy = sub.add_parser("occupancy", help="who is in on a night")
    occupancy.add_argument("--on")
    occupancy.add_argument("--room")
    occupancy.set_defaults(handler=_occupancy)

    report = sub.add_parser("report", help="nights, deposits and occupancy")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
