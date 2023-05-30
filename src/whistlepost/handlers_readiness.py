"""CLI handlers for operating-day readiness."""

from __future__ import annotations

import argparse
from typing import Any

from . import readiness
from .store import Store
from .values import parse_date


def _open(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.open_day(
        store, args.actor, on=parse_date(args.on), duty_officer=args.officer
    )


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.assess(store, args.actor, args.day)


def _accept(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.accept_check(
        store, args.actor, args.day, args.check, note=args.note
    )


def _sign_off(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.sign_off(store, args.actor, args.day)


def _stand_down(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.stand_down(store, args.actor, args.day, note=args.note)


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.show(store, args.day)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = readiness.list_days(store, status=args.status)
    return {"operating_days": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return readiness.readiness_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("day", help="operating-day readiness")
    sub = cmd.add_subparsers(dest="day_command", required=True)

    open_cmd = sub.add_parser("open", help="open an operating day")
    open_cmd.add_argument("--on", required=True)
    open_cmd.add_argument("--officer", required=True)
    open_cmd.set_defaults(handler=_open)

    assess = sub.add_parser("assess", help="derive readiness checks")
    assess.add_argument("day")
    assess.set_defaults(handler=_assess)

    accept = sub.add_parser("accept", help="accept a caution with a reason")
    accept.add_argument("day")
    accept.add_argument("check", type=int)
    accept.add_argument("--note", required=True)
    accept.set_defaults(handler=_accept)

    sign = sub.add_parser("sign-off", help="sign the day off to run")
    sign.add_argument("day")
    sign.set_defaults(handler=_sign_off)

    down = sub.add_parser("stand-down", help="stand the day down")
    down.add_argument("day")
    down.add_argument("--note", required=True)
    down.set_defaults(handler=_stand_down)

    show = sub.add_parser("show", help="show one operating day")
    show.add_argument("day")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="list operating days")
    listing.add_argument("--status")
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="readiness totals over a period")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
