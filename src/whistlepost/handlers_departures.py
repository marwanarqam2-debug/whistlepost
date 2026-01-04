"""CLI handlers for departure boards and journey planning."""

from __future__ import annotations

import argparse
from typing import Any

from . import departures
from .handler_helpers import optional_on
from .store import Store
from .values import parse_time_minutes


def _board(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return departures.board(store, args.station, on=optional_on(args))


def _next(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return departures.next_departures(
        store,
        args.station,
        on=optional_on(args),
        after_min=parse_time_minutes(args.after) if args.after else 0,
        limit=args.limit,
    )


def _journey(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return departures.journey(
        store,
        args.from_station,
        args.to_station,
        on=optional_on(args),
        after_min=parse_time_minutes(args.after) if args.after else 0,
        min_connection_min=args.min_connection,
    )


def _day(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return departures.timetable_day(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "departures", help="departure boards and journey planning"
    )
    sub = cmd.add_subparsers(dest="departures_command", required=True)

    board = sub.add_parser("board", help="one station's board for a day")
    board.add_argument("station")
    board.add_argument("--on")
    board.set_defaults(handler=_board)

    nxt = sub.add_parser("next", help="next catchable trains from a station")
    nxt.add_argument("station")
    nxt.add_argument("--on")
    nxt.add_argument("--after", help="HH:MM")
    nxt.add_argument("--limit", type=int, default=5)
    nxt.set_defaults(handler=_next)

    journey = sub.add_parser("journey", help="direct and one-change journey options")
    journey.add_argument("from_station")
    journey.add_argument("to_station")
    journey.add_argument("--on")
    journey.add_argument("--after", help="HH:MM")
    journey.add_argument(
        "--min-connection",
        type=int,
        default=departures.DEFAULT_MIN_CONNECTION_MIN,
    )
    journey.set_defaults(handler=_journey)

    day = sub.add_parser("day", help="the whole day's public timetable")
    day.add_argument("--on")
    day.set_defaults(handler=_day)
