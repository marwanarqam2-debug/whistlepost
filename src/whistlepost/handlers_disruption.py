"""CLI handlers for disruption and recovery."""

from __future__ import annotations

import argparse
from typing import Any

from . import disruption
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_time_minutes


def _declare(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return disruption.declare(
        store,
        args.actor,
        kind=args.kind,
        on=parse_date(args.on),
        starts_min=parse_time_minutes(args.at),
        summary=args.summary,
        section_ref=args.section,
        station_ref=args.station,
        expected_clear_min=(
            parse_time_minutes(args.expected_clear) if args.expected_clear else None
        ),
    )


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return disruption.assess(
        store,
        args.actor,
        args.disruption,
        service_ref=args.service,
        impact=args.impact,
        delay_minutes=args.delay_minutes,
        turn_station_ref=args.turn_at,
        note=args.note or "",
    )


def _announce(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return disruption.announce(
        store,
        args.actor,
        args.disruption,
        announced_min=parse_time_minutes(args.at),
        channel=args.channel,
        message=args.message,
        next_update_min=(
            parse_time_minutes(args.next_update) if args.next_update else None
        ),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return disruption.set_status(
        store,
        args.actor,
        args.disruption,
        status=args.status,
        cleared_min=(parse_time_minutes(args.cleared_at) if args.cleared_at else None),
    )


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return disruption.show(store, args.disruption)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = disruption.list_disruptions(
        store,
        on=optional_on(args),
        status=args.status,
    )
    return {"disruptions": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return disruption.disruption_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("disruption", help="disruption and recovery")
    sub = cmd.add_subparsers(dest="disruption_command", required=True)

    declare = sub.add_parser("declare", help="declare a disruption")
    declare.add_argument("--kind", choices=disruption.KINDS, required=True)
    declare.add_argument("--on", required=True)
    declare.add_argument("--at", required=True, help="HH:MM it started")
    declare.add_argument("--summary", required=True)
    place = declare.add_mutually_exclusive_group(required=True)
    place.add_argument("--section")
    place.add_argument("--station")
    declare.add_argument("--expected-clear", help="HH:MM")
    declare.set_defaults(handler=_declare)

    assess = sub.add_parser("assess", help="recovery decision for a service")
    assess.add_argument("disruption")
    assess.add_argument("service")
    assess.add_argument("--impact", choices=disruption.IMPACTS, required=True)
    assess.add_argument("--delay-minutes", type=int, default=0)
    assess.add_argument("--turn-at", help="loop station for a short turn")
    assess.add_argument("--note")
    assess.set_defaults(handler=_assess)

    announce = sub.add_parser("announce", help="log a passenger announcement")
    announce.add_argument("disruption")
    announce.add_argument("--at", required=True, help="HH:MM")
    announce.add_argument("--channel", choices=disruption.CHANNELS, required=True)
    announce.add_argument("--message", required=True)
    announce.add_argument("--next-update", help="HH:MM promised")
    announce.set_defaults(handler=_announce)

    status = sub.add_parser("status", help="recovering, cleared, stood down")
    status.add_argument("disruption")
    status.add_argument(
        "--status",
        choices=tuple(disruption.STATUSES),
        required=True,
    )
    status.add_argument("--cleared-at", help="HH:MM the line reopened")
    status.set_defaults(handler=_status)

    show = sub.add_parser("show", help="one disruption in full")
    show.add_argument("disruption")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="disruptions, newest day last")
    listing.add_argument("--on")
    listing.add_argument("--status", choices=tuple(disruption.STATUSES))
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="disruption and recovery totals")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
