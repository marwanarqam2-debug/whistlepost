"""CLI handlers for timetable robustness."""

from __future__ import annotations

import argparse
from typing import Any

from . import robustness
from .store import Store
from .values import parse_date


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return robustness.robustness_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        min_slack_minutes=args.min_slack_minutes,
        min_turnaround_minutes=args.min_turnaround_minutes,
        min_crossing_minutes=args.min_crossing_minutes,
    )


def _service(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return robustness.service_robustness(
        store,
        args.service,
        on=parse_date(args.on) if args.on else None,
        min_slack_minutes=args.min_slack_minutes,
        min_turnaround_minutes=args.min_turnaround_minutes,
        min_crossing_minutes=args.min_crossing_minutes,
    )


def _thresholds(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--min-slack-minutes", type=int, default=5)
    parser.add_argument("--min-turnaround-minutes", type=int, default=15)
    parser.add_argument("--min-crossing-minutes", type=int, default=5)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "robustness", help="timetable slack, turnrounds and crossings"
    )
    sub = cmd.add_subparsers(dest="robustness_command", required=True)

    report = sub.add_parser(
        "report", help="slack, turnrounds, crossings and absorption"
    )
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    _thresholds(report)
    report.set_defaults(handler=_report)

    service = sub.add_parser(
        "service", help="one service's slack, sections and crossings"
    )
    service.add_argument("service")
    service.add_argument("--on", default=None)
    _thresholds(service)
    service.set_defaults(handler=_service)
