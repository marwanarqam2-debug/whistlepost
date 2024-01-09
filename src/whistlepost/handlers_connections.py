"""CLI handlers for protected connections."""

from __future__ import annotations

import argparse
from typing import Any

from . import connections
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _protect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return connections.protect(
        store,
        args.actor,
        inbound_ref=args.inbound,
        outbound_ref=args.outbound,
        on=parse_date(args.on),
        min_change_minutes=args.min_change,
        hold_max_minutes=args.hold_max,
    )


def _hold(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return connections.hold(
        store, args.actor, args.connection, minutes=args.minutes, note=args.note or ""
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return connections.close(
        store,
        args.actor,
        args.connection,
        status=args.status,
        note=args.note or "",
    )


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return connections.show(store, args.connection)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = connections.list_protections(
        store,
        on=optional_on(args),
        status=args.status,
    )
    return {"connections": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return connections.connection_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("connection", help="protected connections")
    sub = cmd.add_subparsers(dest="connection_command", required=True)

    protect = sub.add_parser("protect", help="protect a change of trains")
    protect.add_argument("inbound")
    protect.add_argument("outbound")
    protect.add_argument("--on", required=True)
    protect.add_argument("--min-change", type=int, default=5)
    protect.add_argument("--hold-max", type=int, default=10)
    protect.set_defaults(handler=_protect)

    hold = sub.add_parser("hold", help="hold the outbound for the inbound")
    hold.add_argument("connection")
    hold.add_argument("--minutes", type=int, required=True)
    hold.add_argument("--note")
    hold.set_defaults(handler=_hold)

    close = sub.add_parser("close", help="release a made connection or miss it")
    close.add_argument("connection")
    close.add_argument("--status", choices=("released", "missed"), required=True)
    close.add_argument("--note")
    close.set_defaults(handler=_close)

    show = sub.add_parser("show", help="verdict for one connection")
    show.add_argument("connection")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="protected connections")
    listing.add_argument("--on")
    listing.add_argument("--status", choices=tuple(connections.STATUSES))
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="connection totals")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
