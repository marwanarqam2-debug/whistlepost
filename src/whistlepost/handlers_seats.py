"""CLI handlers for reserved seats."""

from __future__ import annotations

import argparse
from typing import Any

from . import seats
from .errors import ValidationError
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _seat_numbers(text: str) -> list[int]:
    numbers = []
    for part in text.split(","):
        part = part.strip()
        if not part.isdigit():
            raise ValidationError(f"invalid seat number: {part!r}")
        numbers.append(int(part))
    return numbers


def _reserve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    if args.auto:
        if args.vehicle or args.seats:
            raise ValidationError("--auto picks the carriage and seats itself")
        return seats.auto_reserve(
            store,
            args.actor,
            booking_ref=args.booking,
            count=args.count,
            on=_on(args),
        )
    if not args.vehicle or not args.seats:
        raise ValidationError("name --vehicle and --seats, or use --auto")
    return seats.reserve_seats(
        store,
        args.actor,
        booking_ref=args.booking,
        vehicle_ref=args.vehicle,
        seat_numbers=_seat_numbers(args.seats),
        on=_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return seats.pay_seats(
        store,
        args.actor,
        booking_ref=args.booking,
        amount_cents=parse_money_cents(args.amount),
        on=_on(args),
    )


def _release(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return seats.release_seats(
        store,
        args.actor,
        booking_ref=args.booking,
        codes=args.codes.split(",") if args.codes else None,
        reason=args.reason or "released by holder",
        on=_on(args),
    )


def _booking(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return seats.booking_seats(store, args.booking)


def _map(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return seats.seat_map(store, args.service, on=_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return seats.seat_report(
        store, from_date=parse_date(args.from_date), to_date=parse_date(args.to_date)
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("seat", help="reserved seats in a named carriage")
    sub = cmd.add_subparsers(dest="seat_command", required=True)

    reserve = sub.add_parser("reserve", help="reserve named seats, or --auto a block")
    reserve.add_argument("--booking", required=True)
    reserve.add_argument("--vehicle", help="carriage number")
    reserve.add_argument("--seats", help="seat numbers, e.g. 12,13,14")
    reserve.add_argument(
        "--auto",
        action="store_true",
        help="first contiguous block that keeps the party together",
    )
    reserve.add_argument("--count", type=int, help="with --auto: how many seats")
    reserve.add_argument("--on")
    reserve.set_defaults(handler=_reserve)

    pay = sub.add_parser("pay", help="pay exactly for the booking's held seats")
    pay.add_argument("--booking", required=True)
    pay.add_argument("--amount", required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    release = sub.add_parser("release", help="release seats back to the pool")
    release.add_argument("--booking", required=True)
    release.add_argument("--codes", help="reservation codes, comma separated")
    release.add_argument("--reason")
    release.add_argument("--on")
    release.set_defaults(handler=_release)

    booking = sub.add_parser("booking", help="a booking's reserved seats")
    booking.add_argument("booking")
    booking.set_defaults(handler=_booking)

    seat_map = sub.add_parser("map", help="the guard's seat map for a service")
    seat_map.add_argument("service")
    seat_map.add_argument("--on", help="service date when the code repeats")
    seat_map.set_defaults(handler=_map)

    report = sub.add_parser("report", help="reserved share, fees and refunds")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
