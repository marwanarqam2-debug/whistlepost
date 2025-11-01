"""CLI handlers for the fleet availability forecast."""

from __future__ import annotations

import argparse
from typing import Any

from . import fleetcast
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fleetcast.create_forecast(
        store,
        args.actor,
        from_date=parse_date(args.from_date),
        weeks=args.weeks,
        required_locomotives=args.required_locomotives,
        required_carriages=args.required_carriages,
        notes=args.notes or "",
    )


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fleetcast.show_forecast(store, args.forecast)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = fleetcast.list_forecasts(store, status=args.status)
    return {"forecasts": rows, "count": len(rows)}


def _publish(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fleetcast.set_forecast_status(store, args.actor, args.forecast, "published")


def _discard(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fleetcast.set_forecast_status(store, args.actor, args.forecast, "discarded")


def _compare(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fleetcast.compare_forecasts(store, args.older, args.newer)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fleetcast.fleetcast_report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("fleetcast", help="fleet availability forecast by week")
    sub = cmd.add_subparsers(dest="fleetcast_command", required=True)

    create = sub.add_parser(
        "create", help="derive a forecast snapshot from the fleet books"
    )
    create.add_argument("--from", dest="from_date", required=True)
    create.add_argument("--weeks", type=int, required=True)
    create.add_argument("--required-locomotives", type=int, required=True)
    create.add_argument("--required-carriages", type=int, required=True)
    create.add_argument("--notes")
    create.set_defaults(handler=_create)

    show = sub.add_parser("show", help="one forecast with every asset-week line")
    show.add_argument("forecast")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="forecasts on the book")
    listing.add_argument("--status", choices=tuple(fleetcast.STATUSES))
    listing.set_defaults(handler=_list)

    publish = sub.add_parser("publish", help="freeze a draft as the current forecast")
    publish.add_argument("forecast")
    publish.set_defaults(handler=_publish)

    discard = sub.add_parser("discard", help="discard a draft forecast")
    discard.add_argument("forecast")
    discard.set_defaults(handler=_discard)

    compare = sub.add_parser(
        "compare", help="name every asset-week that moved between forecasts"
    )
    compare.add_argument("older")
    compare.add_argument("newer")
    compare.set_defaults(handler=_compare)

    report = sub.add_parser("report", help="the published forecast covering a date")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
