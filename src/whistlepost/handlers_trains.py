"""CLI handlers for formations and services."""

from __future__ import annotations

import argparse
from typing import Any

from . import trains
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _formation_create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "formation": trains.create_formation(
            store,
            args.actor,
            code=args.code,
            purpose=args.purpose,
            locomotive=args.locomotive,
        )
    }


def _formation_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "formation": trains.add_vehicle_to_formation(
            store, args.actor, args.formation, args.vehicle, position=args.position
        )
    }


def _formation_remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "formation": trains.remove_vehicle_from_formation(
            store, args.actor, args.formation, args.vehicle
        )
    }


def _formation_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "formations": trains.list_formations(store, status=args.status, on=_on(args))
    }


def _formation_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"formation": trains.show_formation(store, args.ref, on=_on(args))}


def _formation_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "formation": trains.set_formation_status(
            store, args.actor, args.ref, args.status, on=_on(args)
        )
    }


def _service_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "service": trains.plan_service(
            store,
            args.actor,
            code=args.code,
            service_date=parse_date(args.date),
            formation_ref=args.formation,
            from_station=args.from_station,
            to_station=args.to_station,
            depart_min=parse_time_minutes(args.depart),
            arrive_min=parse_time_minutes(args.arrive),
            kind=args.kind,
        )
    }


def _service_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "services": trains.list_services(
            store,
            on=parse_date(args.date) if args.date else None,
            status=args.status,
        )
    }


def _service_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"service": trains.show_service(store, args.ref, on=_on(args))}


def _service_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "service": trains.set_service_status(
            store, args.actor, args.ref, args.status, on=_on(args)
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    formation = subparsers.add_parser("formation", help="train formations")
    formation_sub = formation.add_subparsers(dest="formation_command", required=True)

    create = formation_sub.add_parser("create", help="create a draft formation")
    create.add_argument("code")
    create.add_argument("--purpose", choices=trains.PURPOSES, required=True)
    create.add_argument("--locomotive", required=True)
    create.set_defaults(handler=_formation_create)

    add = formation_sub.add_parser("add", help="add a vehicle to a draft formation")
    add.add_argument("formation")
    add.add_argument("vehicle")
    add.add_argument("--position", type=int)
    add.set_defaults(handler=_formation_add)

    remove = formation_sub.add_parser("remove", help="remove a vehicle")
    remove.add_argument("formation")
    remove.add_argument("vehicle")
    remove.set_defaults(handler=_formation_remove)

    listing = formation_sub.add_parser("list", help="list formations")
    listing.add_argument("--status", choices=sorted(trains.FORMATION_STATUSES))
    listing.add_argument("--on")
    listing.set_defaults(handler=_formation_list)

    show = formation_sub.add_parser("show", help="show one formation")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_formation_show)

    status = formation_sub.add_parser("status", help="draft/ready/disbanded")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(trains.FORMATION_STATUSES))
    status.add_argument("--on")
    status.set_defaults(handler=_formation_status)

    service = subparsers.add_parser("service", help="timetabled and special trains")
    service_sub = service.add_subparsers(dest="service_command", required=True)

    plan = service_sub.add_parser("plan", help="plan a service")
    plan.add_argument("code")
    plan.add_argument("--date", required=True)
    plan.add_argument("--formation", required=True)
    plan.add_argument("--from", dest="from_station", required=True)
    plan.add_argument("--to", dest="to_station", required=True)
    plan.add_argument("--depart", required=True, help="HH:MM")
    plan.add_argument("--arrive", required=True, help="HH:MM")
    plan.add_argument("--kind", choices=trains.SERVICE_KINDS, default="timetabled")
    plan.set_defaults(handler=_service_plan)

    listing = service_sub.add_parser("list", help="list services")
    listing.add_argument("--date")
    listing.add_argument("--status", choices=sorted(trains.SERVICE_STATUSES))
    listing.set_defaults(handler=_service_list)

    show = service_sub.add_parser("show", help="show one service")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_service_show)

    status = service_sub.add_parser("status", help="change service status")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(trains.SERVICE_STATUSES))
    status.add_argument("--on")
    status.set_defaults(handler=_service_status)
