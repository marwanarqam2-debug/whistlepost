"""CLI handlers for steamings and boiler washouts."""

from __future__ import annotations

import argparse
from typing import Any

from . import steamings
from .store import Store
from .values import parse_date, parse_km_metres, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _light_up(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return steamings.light_up(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        driver_ref=args.driver,
        fireman_ref=args.fireman,
        purpose=args.purpose,
        lit_up_min=parse_time_minutes(args.at),
        on=_on(args),
    )


def _dispose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return steamings.dispose(
        store,
        args.actor,
        steaming_ref=args.steaming,
        disposed_min=parse_time_minutes(args.at),
        distance_m=parse_km_metres(args.distance_km),
        coal_kg=args.coal_kg,
        water_litres=args.water_litres,
        notes=args.notes or "",
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return steamings.cancel_steaming(
        store, args.actor, steaming_ref=args.steaming, reason=args.reason
    )


def _washout(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return steamings.record_washout(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        washed_by_ref=args.by,
        washed_on=_on(args),
        notes=args.notes or "",
    )


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return steamings.check_steaming(store, args.locomotive, on=_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = steamings.washouts_due(store, on=_on(args))
    return {"due": rows, "count": len(rows)}


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = steamings.list_steamings(
        store,
        locomotive_ref=args.locomotive,
        on=_on(args),
        status=args.status,
    )
    return {"steamings": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return steamings.steamings_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "steaming", help="steamings, disposal and boiler washouts"
    )
    sub = cmd.add_subparsers(dest="steaming_command", required=True)

    light = sub.add_parser("light-up", help="light up a steam locomotive")
    light.add_argument("locomotive")
    light.add_argument("--driver", required=True)
    light.add_argument("--fireman", required=True)
    light.add_argument("--purpose", choices=steamings.PURPOSES, default="service")
    light.add_argument("--at", required=True, help="lit-up time HH:MM")
    light.add_argument("--on")
    light.set_defaults(handler=_light_up)

    dispose = sub.add_parser("dispose", help="dispose with coal, water and miles used")
    dispose.add_argument("steaming")
    dispose.add_argument("--at", required=True)
    dispose.add_argument("--distance-km", required=True)
    dispose.add_argument("--coal-kg", type=int, required=True)
    dispose.add_argument("--water-litres", type=int, required=True)
    dispose.add_argument("--notes")
    dispose.set_defaults(handler=_dispose)

    cancel = sub.add_parser("cancel", help="cancel a lit steaming")
    cancel.add_argument("steaming")
    cancel.add_argument("--reason", required=True)
    cancel.set_defaults(handler=_cancel)

    washout = sub.add_parser("washout", help="record a boiler washout")
    washout.add_argument("locomotive")
    washout.add_argument("--by", required=True)
    washout.add_argument("--on")
    washout.add_argument("--notes")
    washout.set_defaults(handler=_washout)

    check = sub.add_parser("check", help="may this locomotive steam today, and why not")
    check.add_argument("locomotive")
    check.add_argument("--on")
    check.set_defaults(handler=_check)

    due = sub.add_parser("due", help="washouts due or overdue")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    listing = sub.add_parser("list", help="the shed book")
    listing.add_argument("--locomotive")
    listing.add_argument("--on")
    listing.add_argument("--status", choices=steamings.STATUSES)
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="coal, water and miles")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
