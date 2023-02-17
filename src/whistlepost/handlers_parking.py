"""CLI handlers for station car parking."""

from __future__ import annotations

import argparse
from typing import Any

from . import parking
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _park_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.add_park(
        store,
        args.actor,
        code=args.code,
        station_ref=args.station,
        name=args.name,
        capacity=args.capacity,
        daily_rate_cents=parse_money_cents(args.daily_rate),
        accessible_bays=args.accessible_bays,
        ev_bays=args.ev_bays,
        overstay_hourly_cents=(
            parse_money_cents(args.overstay_hourly) if args.overstay_hourly else 0
        ),
        max_stay_hours=args.max_stay_hours,
    )


def _park_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.set_park_status(store, args.actor, args.park, status=args.status)


def _parks(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = parking.list_parks(store, on=_on(args))
    return {"car_parks": rows, "count": len(rows)}


def _permit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.sell_permit(
        store,
        args.actor,
        park_ref=args.park,
        vehicle_reg=args.vehicle_reg,
        holder=args.holder,
        kind=args.kind,
        from_on=parse_date(args.from_date),
        to_on=parse_date(args.to_date),
        fee_cents=parse_money_cents(args.fee) if args.fee else 0,
        customer_ref=args.customer,
    )


def _permit_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.cancel_permit(store, args.actor, args.permit, on=parse_date(args.on))


def _enter(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.enter(
        store,
        args.actor,
        park_ref=args.park,
        vehicle_reg=args.vehicle_reg,
        on=parse_date(args.on),
        entered_minutes=parse_time_minutes(args.at),
        bay_kind=args.bay,
        blue_badge=args.blue_badge,
        electric=args.electric,
    )


def _leave(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.leave(
        store,
        args.actor,
        args.stay,
        left_minutes=parse_time_minutes(args.at),
        paid_cents=parse_money_cents(args.paid),
    )


def _occupancy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.occupancy(store, args.park, on=parse_date(args.on))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parking.parking_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("parking", help="station car parking")
    sub = cmd.add_subparsers(dest="parking_command", required=True)

    park_add = sub.add_parser("park-add", help="add a station car park")
    park_add.add_argument("code")
    park_add.add_argument("--station", required=True)
    park_add.add_argument("--name", required=True)
    park_add.add_argument("--capacity", type=int, required=True)
    park_add.add_argument("--daily-rate", required=True, help="money, e.g. 6")
    park_add.add_argument("--accessible-bays", type=int, default=0)
    park_add.add_argument("--ev-bays", type=int, default=0)
    park_add.add_argument("--overstay-hourly", help="money per hour")
    park_add.add_argument("--max-stay-hours", type=int, default=12)
    park_add.set_defaults(handler=_park_add)

    park_status = sub.add_parser("park-status", help="open or close a park")
    park_status.add_argument("park")
    park_status.add_argument("--status", choices=("open", "closed"), required=True)
    park_status.set_defaults(handler=_park_status)

    parks = sub.add_parser("parks", help="car parks and bays free")
    parks.add_argument("--on")
    parks.set_defaults(handler=_parks)

    permit = sub.add_parser("permit", help="sell a parking permit")
    permit.add_argument("park")
    permit.add_argument("vehicle_reg")
    permit.add_argument("--holder", required=True)
    permit.add_argument("--kind", choices=parking.PERMIT_KINDS, required=True)
    permit.add_argument("--from", dest="from_date", required=True)
    permit.add_argument("--to", dest="to_date", required=True)
    permit.add_argument("--fee", help="money, invoiced once-only")
    permit.add_argument("--customer")
    permit.set_defaults(handler=_permit)

    cancel = sub.add_parser("permit-cancel", help="cancel a permit")
    cancel.add_argument("permit")
    cancel.add_argument("--on", required=True)
    cancel.set_defaults(handler=_permit_cancel)

    enter = sub.add_parser("enter", help="a car comes in")
    enter.add_argument("park")
    enter.add_argument("vehicle_reg")
    enter.add_argument("--on", required=True)
    enter.add_argument("--at", required=True, help="HH:MM")
    enter.add_argument("--bay", choices=parking.BAY_KINDS, default="standard")
    enter.add_argument("--blue-badge", action="store_true")
    enter.add_argument("--electric", action="store_true")
    enter.set_defaults(handler=_enter)

    leave = sub.add_parser("leave", help="a car leaves and pays exact")
    leave.add_argument("stay")
    leave.add_argument("--at", required=True, help="HH:MM")
    leave.add_argument("--paid", required=True, help="money, exact")
    leave.set_defaults(handler=_leave)

    occupancy = sub.add_parser("occupancy", help="bays taken and free")
    occupancy.add_argument("park")
    occupancy.add_argument("--on", required=True)
    occupancy.set_defaults(handler=_occupancy)

    report = sub.add_parser("report", help="stays, permits and revenue")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
