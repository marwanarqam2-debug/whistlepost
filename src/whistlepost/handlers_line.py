"""CLI handlers for stations, sections and the line summary."""

from __future__ import annotations

import argparse
from typing import Any

from . import line
from .store import Store
from .values import parse_km_metres


def _station_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    station = line.add_station(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        milepost_m=parse_km_metres(args.milepost_km),
        platforms=args.platforms,
        has_loop=args.loop,
        has_water=args.water,
        has_coal=args.coal,
        opened_year=args.opened_year,
    )
    return {"station": station}


def _station_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"stations": line.list_stations(store, status=args.status)}


def _station_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"station": line.show_station(store, args.ref)}


def _station_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "station": line.set_station_status(store, args.actor, args.ref, args.status)
    }


def _section_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    section = line.add_section(
        store,
        args.actor,
        code=args.code,
        from_station=args.from_station,
        to_station=args.to_station,
        length_m=parse_km_metres(args.length_km),
        track=args.track,
        gradient_denominator=args.gradient,
        speed_limit_kmh=args.speed_limit,
        token_block=not args.no_token,
    )
    return {"section": section}


def _section_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"sections": line.list_sections(store, status=args.status)}


def _section_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"section": line.show_section(store, args.ref)}


def _section_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "section": line.set_section_status(store, args.actor, args.ref, args.status)
    }


def _line_summary(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"line": line.line_summary(store)}


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    station = subparsers.add_parser("station", help="stations and stops")
    station_sub = station.add_subparsers(dest="station_command", required=True)

    add = station_sub.add_parser("add", help="add a station")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--milepost-km", required=True, help="distance from datum, km")
    add.add_argument("--platforms", type=int, default=1)
    add.add_argument("--loop", action="store_true", help="passing loop present")
    add.add_argument("--water", action="store_true", help="water column present")
    add.add_argument("--coal", action="store_true", help="coaling stage present")
    add.add_argument("--opened-year", type=int)
    add.set_defaults(handler=_station_add)

    listing = station_sub.add_parser("list", help="list stations by milepost")
    listing.add_argument("--status", choices=sorted(line.STATION_STATUSES))
    listing.set_defaults(handler=_station_list)

    show = station_sub.add_parser("show", help="show one station")
    show.add_argument("ref", help="station code or id")
    show.set_defaults(handler=_station_show)

    status = station_sub.add_parser("status", help="change station status")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(line.STATION_STATUSES))
    status.set_defaults(handler=_station_status)

    section = subparsers.add_parser("section", help="line sections")
    section_sub = section.add_subparsers(dest="section_command", required=True)

    add = section_sub.add_parser("add", help="add a section between stations")
    add.add_argument("code")
    add.add_argument("from_station")
    add.add_argument("to_station")
    add.add_argument("--length-km", required=True)
    add.add_argument("--track", choices=line.TRACK_KINDS, default="single")
    add.add_argument(
        "--gradient", type=int, default=0, help="ruling gradient 1 in N (0 = level)"
    )
    add.add_argument("--speed-limit", type=int, default=40, help="km/h")
    add.add_argument("--no-token", action="store_true", help="no token/block working")
    add.set_defaults(handler=_section_add)

    listing = section_sub.add_parser("list", help="list sections")
    listing.add_argument("--status", choices=sorted(line.SECTION_STATUSES))
    listing.set_defaults(handler=_section_list)

    show = section_sub.add_parser("show", help="show one section")
    show.add_argument("ref")
    show.set_defaults(handler=_section_show)

    status = section_sub.add_parser("status", help="change section status")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(line.SECTION_STATUSES))
    status.set_defaults(handler=_section_status)

    line_cmd = subparsers.add_parser("line", help="whole-line views")
    line_sub = line_cmd.add_subparsers(dest="line_command", required=True)
    summary = line_sub.add_parser("summary", help="line totals and extremes")
    summary.set_defaults(handler=_line_summary)
