"""CLI handlers for crew fatigue."""

from __future__ import annotations

import argparse
from typing import Any

from . import fatigue
from .store import Store
from .values import parse_date


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fatigue.fatigue_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        min_rest_minutes=args.min_rest_hours * 60,
        max_week_minutes=args.max_week_hours * 60,
        max_consecutive_days=args.max_consecutive_days,
    )


def _person(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fatigue.person_fatigue(
        store,
        args.person,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        min_rest_minutes=args.min_rest_hours * 60,
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "fatigue", help="crew hours, rest breaches and consecutive days"
    )
    sub = cmd.add_subparsers(dest="fatigue_command", required=True)

    report = sub.add_parser("report", help="per-person hours and flags over a window")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.add_argument("--min-rest-hours", type=int, default=12)
    report.add_argument("--max-week-hours", type=int, default=60)
    report.add_argument("--max-consecutive-days", type=int, default=6)
    report.set_defaults(handler=_report)

    person = sub.add_parser("person", help="one person's turns with rest before each")
    person.add_argument("person")
    person.add_argument("--from", dest="from_date", required=True)
    person.add_argument("--to", dest="to_date", required=True)
    person.add_argument("--min-rest-hours", type=int, default=12)
    person.set_defaults(handler=_person)
