"""CLI handlers for fares and bookings."""

from __future__ import annotations

import argparse
from typing import Any

from . import tickets
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _fare_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "fare": tickets.add_fare(
            store,
            args.actor,
            code=args.code,
            name=args.name,
            category=args.category,
            journey=args.journey,
            price_cents=parse_money_cents(args.price),
            group_min=args.group_min,
        )
    }


def _fare_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"fares": tickets.list_fares(store, status=args.status)}


def _fare_price(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "fare": tickets.set_fare_price(
            store, args.actor, args.ref, parse_money_cents(args.price)
        )
    }


def _fare_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"fare": tickets.set_fare_status(store, args.actor, args.ref, args.status)}


def _booking_create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "booking": tickets.create_booking(
            store,
            args.actor,
            service_ref=args.service,
            fare_ref=args.fare,
            customer_name=args.customer,
            party_size=args.party,
            contact=args.contact or "",
            on=_on(args),
        )
    }


def _booking_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "bookings": tickets.list_bookings(
            store, service_ref=args.service, status=args.status, on=_on(args)
        )
    }


def _booking_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"booking": tickets.show_booking(store, args.ref)}


def _booking_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "booking": tickets.set_booking_status(
            store, args.actor, args.ref, args.status, on=_on(args)
        )
    }


def _booking_amend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "booking": tickets.amend_booking(
            store, args.actor, args.ref, party_size=args.party
        )
    }


def _availability(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"availability": tickets.availability(store, args.service, on=_on(args))}


def _revenue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "revenue": tickets.revenue_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    fare = subparsers.add_parser("fare", help="ticket fares")
    fare_sub = fare.add_subparsers(dest="fare_command", required=True)

    add = fare_sub.add_parser("add", help="add a fare product")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--category", choices=tickets.FARE_CATEGORIES, required=True)
    add.add_argument("--journey", choices=tickets.JOURNEY_KINDS, required=True)
    add.add_argument("--price", required=True, help="e.g. 12.50")
    add.add_argument("--group-min", type=int, default=1)
    add.set_defaults(handler=_fare_add)

    listing = fare_sub.add_parser("list", help="list fares")
    listing.add_argument("--status", choices=sorted(tickets.FARE_STATUSES))
    listing.set_defaults(handler=_fare_list)

    price = fare_sub.add_parser(
        "price", help="reprice a fare (sold tickets keep theirs)"
    )
    price.add_argument("ref")
    price.add_argument("price")
    price.set_defaults(handler=_fare_price)

    status = fare_sub.add_parser("status", help="active/retired")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(tickets.FARE_STATUSES))
    status.set_defaults(handler=_fare_status)

    booking = subparsers.add_parser("booking", help="passenger bookings")
    booking_sub = booking.add_subparsers(dest="booking_command", required=True)

    create = booking_sub.add_parser("create", help="reserve seats on a train")
    create.add_argument("service")
    create.add_argument("--fare", required=True)
    create.add_argument("--customer", required=True)
    create.add_argument("--party", type=int, required=True)
    create.add_argument("--contact")
    create.add_argument("--on", help="service date YYYY-MM-DD")
    create.set_defaults(handler=_booking_create)

    listing = booking_sub.add_parser("list", help="list bookings")
    listing.add_argument("--service")
    listing.add_argument("--status", choices=sorted(tickets.BOOKING_STATUSES))
    listing.add_argument("--on")
    listing.set_defaults(handler=_booking_list)

    show = booking_sub.add_parser("show", help="show one booking")
    show.add_argument("ref")
    show.set_defaults(handler=_booking_show)

    status = booking_sub.add_parser("status", help="paid/checked_in/cancelled")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(tickets.BOOKING_STATUSES))
    status.add_argument("--on", help="cancellation date for refund tiers")
    status.set_defaults(handler=_booking_status)

    amend = booking_sub.add_parser("amend", help="change party size (unpaid only)")
    amend.add_argument("ref")
    amend.add_argument("--party", type=int, required=True)
    amend.set_defaults(handler=_booking_amend)

    availability = booking_sub.add_parser("availability", help="seats left on a train")
    availability.add_argument("service")
    availability.add_argument("--on")
    availability.set_defaults(handler=_availability)

    revenue = booking_sub.add_parser("revenue", help="takings over a date range")
    revenue.add_argument("--from", dest="from_date", required=True)
    revenue.add_argument("--to", dest="to_date", required=True)
    revenue.set_defaults(handler=_revenue)
