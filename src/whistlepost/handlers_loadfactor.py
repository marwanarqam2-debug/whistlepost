"""CLI handlers for load factor reporting."""

from __future__ import annotations

import argparse
from typing import Any

from . import loadfactor
from .store import Store
from .values import parse_date


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return loadfactor.load_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        sellout_percent=args.sellout,
        empty_percent=args.empty,
    )


def _fullest(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return loadfactor.service_load(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        limit=args.limit,
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("loadfactor", help="how full the trains ran")
    sub = cmd.add_subparsers(dest="loadfactor_command", required=True)

    report = sub.add_parser(
        "report", help="load, seat-km and revenue per seat-km by cut"
    )
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.add_argument(
        "--sellout", type=int, default=loadfactor.DEFAULT_SELLOUT_PERCENT
    )
    report.add_argument("--empty", type=int, default=loadfactor.DEFAULT_EMPTY_PERCENT)
    report.set_defaults(handler=_report)

    fullest = sub.add_parser("fullest", help="fullest services in a period")
    fullest.add_argument("--from", dest="from_date", required=True)
    fullest.add_argument("--to", dest="to_date", required=True)
    fullest.add_argument("--limit", type=int, default=20)
    fullest.set_defaults(handler=_fullest)
