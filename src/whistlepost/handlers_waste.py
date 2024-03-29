"""CLI handlers for the waste book."""

from __future__ import annotations

import argparse
from typing import Any

from . import waste
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _add_stream(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.add_stream(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        category=args.category,
        station_ref=args.station,
        container=args.container or "skip",
        capacity_kg=args.capacity_kg,
        max_storage_days=args.max_storage_days,
        registered_on=optional_on(args),
    )


def _stream_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.set_stream_status(
        store,
        args.actor,
        args.stream,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _add_carrier(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.add_carrier(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        licence_no=args.licence,
        licence_expires=parse_date(args.licence_expires),
        hazardous_licensed=args.hazardous,
        registered_on=optional_on(args),
    )


def _carrier_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.set_carrier_status(
        store,
        args.actor,
        args.carrier,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _renew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.renew_licence(
        store,
        args.actor,
        args.carrier,
        licence_no=args.licence,
        licence_expires=parse_date(args.licence_expires),
        hazardous_licensed=True if args.hazardous else None,
        on=optional_on(args),
    )


def _deposit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.deposit(
        store,
        args.actor,
        args.stream,
        kg=args.kg,
        by_ref=args.by,
        on=optional_on(args),
        source_note=args.source or "",
        contaminated=args.contaminated,
    )


def _collect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.collect(
        store,
        args.actor,
        args.stream,
        carrier_ref=args.carrier,
        kg=args.kg,
        on=optional_on(args),
        consignment_note=args.consignment or "",
        destination=args.destination,
        cost_cents=args.cost_cents or 0,
        ticket_ref=args.ticket or "",
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = waste.list_streams(
        store,
        status=args.status,
        category=args.category,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"streams": rows, "count": len(rows)}


def _carriers(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = waste.list_carriers(store, status=args.status, on=optional_on(args))
    return {"carriers": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.show_stream(store, args.stream, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waste.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("waste", help="waste streams, carriers, collections")
    sub = cmd.add_subparsers(dest="waste_command", required=True)

    add = sub.add_parser("add", help="register a waste stream and its container")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--category", required=True)
    add.add_argument("--station", required=True)
    add.add_argument("--container")
    add.add_argument("--capacity-kg", type=int, required=True)
    add.add_argument("--max-storage-days", type=int)
    add.add_argument("--on")
    add.set_defaults(handler=_add_stream)

    status = sub.add_parser("status", help="close or reopen a stream")
    status.add_argument("stream")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_stream_status)

    carrier = sub.add_parser("carrier-add", help="register a waste carrier")
    carrier.add_argument("code")
    carrier.add_argument("name")
    carrier.add_argument("--licence", required=True)
    carrier.add_argument("--licence-expires", required=True)
    carrier.add_argument("--hazardous", action="store_true")
    carrier.add_argument("--on")
    carrier.set_defaults(handler=_add_carrier)

    carrier_status = sub.add_parser("carrier-status", help="suspend or close a carrier")
    carrier_status.add_argument("carrier")
    carrier_status.add_argument("status")
    carrier_status.add_argument("--reason")
    carrier_status.add_argument("--on")
    carrier_status.set_defaults(handler=_carrier_status)

    renew = sub.add_parser("carrier-renew", help="renew a carrier licence")
    renew.add_argument("carrier")
    renew.add_argument("--licence", required=True)
    renew.add_argument("--licence-expires", required=True)
    renew.add_argument("--hazardous", action="store_true")
    renew.add_argument("--on")
    renew.set_defaults(handler=_renew)

    deposit = sub.add_parser("deposit", help="put waste in a container")
    deposit.add_argument("stream")
    deposit.add_argument("--kg", type=int, required=True)
    deposit.add_argument("--by", required=True)
    deposit.add_argument("--source")
    deposit.add_argument("--contaminated", action="store_true")
    deposit.add_argument("--on")
    deposit.set_defaults(handler=_deposit)

    collect = sub.add_parser("collect", help="a carrier takes waste away")
    collect.add_argument("stream")
    collect.add_argument("--carrier", required=True)
    collect.add_argument("--kg", type=int, help="defaults to everything stored")
    collect.add_argument("--destination", required=True)
    collect.add_argument("--consignment", help="hazardous consignment note number")
    collect.add_argument("--cost-cents", type=int)
    collect.add_argument("--ticket")
    collect.add_argument("--on")
    collect.set_defaults(handler=_collect)

    listing = sub.add_parser("list", help="list waste streams")
    listing.add_argument("--status")
    listing.add_argument("--category")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    carriers = sub.add_parser("carriers", help="list waste carriers")
    carriers.add_argument("--status")
    carriers.add_argument("--on")
    carriers.set_defaults(handler=_carriers)

    show = sub.add_parser("show", help="show one stream and its history")
    show.add_argument("stream")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="collections due and licences expiring")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="waste totals and recycling rate")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
