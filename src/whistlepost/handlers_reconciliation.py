"""CLI handlers for the day-end financial close."""

from __future__ import annotations

import argparse
from typing import Any

from . import reconciliation
from .store import Store
from .values import parse_date, parse_money_cents


def _open(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.open_close(
        store,
        args.actor,
        on=parse_date(args.on),
        tolerance_cents=parse_money_cents(args.tolerance),
    )


def _build(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.build(store, args.actor, args.close)


def _count(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.count_line(
        store,
        args.actor,
        args.close,
        source=args.source,
        method=args.method,
        counted_cents=parse_money_cents(args.amount),
        note=args.note or "",
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.close_day(store, args.actor, args.close, note=args.note or "")


def _reopen(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.reopen(store, args.actor, args.close, note=args.note)


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.show(store, args.close)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = reconciliation.list_closes(store, status=args.status)
    return {"day_closes": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return reconciliation.close_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("close", help="day-end financial close")
    sub = cmd.add_subparsers(dest="close_command", required=True)

    open_cmd = sub.add_parser("open", help="open a day close")
    open_cmd.add_argument("--on", required=True)
    open_cmd.add_argument("--tolerance", default="5")
    open_cmd.set_defaults(handler=_open)

    build = sub.add_parser("build", help="derive expected lines")
    build.add_argument("close")
    build.set_defaults(handler=_build)

    count = sub.add_parser("count", help="count one expected line")
    count.add_argument("close")
    count.add_argument("source")
    count.add_argument("method")
    count.add_argument("amount")
    count.add_argument("--note")
    count.set_defaults(handler=_count)

    close = sub.add_parser("sign", help="sign the close off")
    close.add_argument("close")
    close.add_argument("--note")
    close.set_defaults(handler=_close)

    reopen = sub.add_parser("reopen", help="reopen a signed close")
    reopen.add_argument("close")
    reopen.add_argument("--note", required=True)
    reopen.set_defaults(handler=_reopen)

    show = sub.add_parser("show", help="show one day close")
    show.add_argument("close")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="list day closes")
    listing.add_argument("--status")
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="close totals over a period")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
