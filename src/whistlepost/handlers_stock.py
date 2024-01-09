"""CLI handlers for locomotives and vehicles."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import stock
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_tonnes_kg


def _deci_kn(text: str) -> int:
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValidationError(f"invalid tractive effort: {text!r}") from exc
    deci = value * 10
    if not value.is_finite() or deci != deci.to_integral_value():
        raise ValidationError(f"tractive effort finer than 0.1kN: {text!r}")
    return int(deci)


def _loco_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    loco = stock.add_locomotive(
        store,
        args.actor,
        number=args.number,
        name=args.name,
        kind=args.kind,
        wheel_arrangement=args.wheel_arrangement,
        built_year=args.built_year,
        weight_kg=parse_tonnes_kg(args.weight_t),
        max_trailing_kg=parse_tonnes_kg(args.max_trailing_t),
        max_speed_kmh=args.max_speed,
        tractive_effort_deci_kn=_deci_kn(args.tractive_effort_kn),
        boiler_cert_expires=parse_date(args.boiler_cert) if args.boiler_cert else None,
        exam_due=parse_date(args.exam_due),
        home_station=args.home,
    )
    return {"locomotive": loco}


def _loco_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "locomotives": stock.list_locomotives(
            store, status=args.status, on=optional_on(args)
        )
    }


def _loco_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"locomotive": stock.show_locomotive(store, args.ref, on=optional_on(args))}


def _loco_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "locomotive": stock.set_locomotive_status(
            store, args.actor, args.ref, args.status, on=optional_on(args)
        )
    }


def _loco_papers(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "locomotive": stock.renew_locomotive_papers(
            store,
            args.actor,
            args.ref,
            exam_due=parse_date(args.exam_due) if args.exam_due else None,
            boiler_cert_expires=(
                parse_date(args.boiler_cert) if args.boiler_cert else None
            ),
        )
    }


def _vehicle_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    vehicle = stock.add_vehicle(
        store,
        args.actor,
        number=args.number,
        kind=args.kind,
        seats=args.seats,
        payload_kg=parse_tonnes_kg(args.payload_t) if args.payload_t else 0,
        weight_kg=parse_tonnes_kg(args.weight_t),
        length_m=args.length_m,
        brake_type=args.brake,
        exam_due=parse_date(args.exam_due),
        home_station=args.home,
    )
    return {"vehicle": vehicle}


def _vehicle_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "vehicles": stock.list_vehicles(store, status=args.status, on=optional_on(args))
    }


def _vehicle_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"vehicle": stock.show_vehicle(store, args.ref, on=optional_on(args))}


def _vehicle_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "vehicle": stock.set_vehicle_status(
            store, args.actor, args.ref, args.status, on=optional_on(args)
        )
    }


def _vehicle_exam(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "vehicle": stock.renew_vehicle_exam(
            store, args.actor, args.ref, exam_due=parse_date(args.exam_due)
        )
    }


def _expiring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return stock.expiring_papers(
        store, within_days=args.within_days, on=optional_on(args)
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    loco = subparsers.add_parser("locomotive", help="locomotives")
    loco_sub = loco.add_subparsers(dest="locomotive_command", required=True)

    add = loco_sub.add_parser("add", help="add a locomotive")
    add.add_argument("number")
    add.add_argument("--kind", choices=stock.LOCO_KINDS, required=True)
    add.add_argument("--wheel-arrangement", required=True, help="e.g. 2-6-2")
    add.add_argument("--weight-t", required=True)
    add.add_argument("--max-trailing-t", required=True)
    add.add_argument("--max-speed", type=int, required=True, help="km/h")
    add.add_argument("--tractive-effort-kn", required=True)
    add.add_argument("--exam-due", required=True, help="YYYY-MM-DD")
    add.add_argument("--boiler-cert", help="boiler certificate expiry (steam only)")
    add.add_argument("--name")
    add.add_argument("--built-year", type=int)
    add.add_argument("--home", help="home station code")
    add.set_defaults(handler=_loco_add)

    listing = loco_sub.add_parser("list", help="list locomotives")
    listing.add_argument("--status", choices=sorted(stock.STOCK_STATUSES))
    listing.add_argument("--on", help="fitness date YYYY-MM-DD")
    listing.set_defaults(handler=_loco_list)

    show = loco_sub.add_parser("show", help="show one locomotive")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_loco_show)

    status = loco_sub.add_parser("status", help="change locomotive status")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(stock.STOCK_STATUSES))
    status.add_argument("--on")
    status.set_defaults(handler=_loco_status)

    papers = loco_sub.add_parser("papers", help="renew exam / boiler certificate")
    papers.add_argument("ref")
    papers.add_argument("--exam-due")
    papers.add_argument("--boiler-cert")
    papers.set_defaults(handler=_loco_papers)

    vehicle = subparsers.add_parser("vehicle", help="carriages, vans and wagons")
    vehicle_sub = vehicle.add_subparsers(dest="vehicle_command", required=True)

    add = vehicle_sub.add_parser("add", help="add a vehicle")
    add.add_argument("number")
    add.add_argument("--kind", choices=stock.VEHICLE_KINDS, required=True)
    add.add_argument("--weight-t", required=True)
    add.add_argument("--length-m", type=int, required=True)
    add.add_argument("--brake", choices=stock.BRAKE_TYPES, required=True)
    add.add_argument("--exam-due", required=True)
    add.add_argument("--seats", type=int, default=0)
    add.add_argument("--payload-t")
    add.add_argument("--home")
    add.set_defaults(handler=_vehicle_add)

    listing = vehicle_sub.add_parser("list", help="list vehicles")
    listing.add_argument("--status", choices=sorted(stock.STOCK_STATUSES))
    listing.add_argument("--on")
    listing.set_defaults(handler=_vehicle_list)

    show = vehicle_sub.add_parser("show", help="show one vehicle")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_vehicle_show)

    status = vehicle_sub.add_parser("status", help="change vehicle status")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(stock.STOCK_STATUSES))
    status.add_argument("--on")
    status.set_defaults(handler=_vehicle_status)

    exam = vehicle_sub.add_parser("exam", help="renew a vehicle exam")
    exam.add_argument("ref")
    exam.add_argument("--exam-due", required=True)
    exam.set_defaults(handler=_vehicle_exam)

    stock_cmd = subparsers.add_parser("stock", help="whole-fleet views")
    stock_sub = stock_cmd.add_subparsers(dest="stock_command", required=True)
    expiring = stock_sub.add_parser("expiring", help="certificates/exams expiring soon")
    expiring.add_argument("--within-days", type=int, default=90)
    expiring.add_argument("--on")
    expiring.set_defaults(handler=_expiring)
