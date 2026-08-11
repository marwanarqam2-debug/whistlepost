"""CLI handlers for lineside trespass and crime."""

from __future__ import annotations

import argparse
from typing import Any

from . import trespass
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.record_incident(
        store,
        args.actor,
        kind=args.kind,
        description=args.description,
        reported_by_ref=args.by,
        section_ref=args.section,
        station_ref=args.station,
        trains_affected=args.trains_affected,
        delay_minutes=args.delay_minutes,
        police_ref=args.police_ref or "",
        on=optional_on(args),
    )


def _action_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.add_action(
        store,
        args.actor,
        args.incident,
        kind=args.kind,
        title=args.title,
        owner_ref=args.owner,
        due_on=parse_date(args.due),
        on=optional_on(args),
    )


def _action_done(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.complete_action(
        store, args.actor, args.action, on=optional_on(args)
    )


def _action_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.cancel_action(store, args.actor, args.action, on=optional_on(args))


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.close_incident(
        store,
        args.actor,
        args.incident,
        status=args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = trespass.list_incidents(
        store, status=args.status, kind=args.kind, on=optional_on(args)
    )
    return {"incidents": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.show_incident(store, args.incident, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return trespass.trespass_report(
        store, on=optional_on(args), window_days=args.window_days
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "trespass", help="lineside trespass/crime incidents and actions"
    )
    sub = cmd.add_subparsers(dest="trespass_command", required=True)

    record = sub.add_parser("record", help="record an incident at a place")
    record.add_argument("--kind", choices=trespass.INCIDENT_KINDS, required=True)
    record.add_argument("--section")
    record.add_argument("--station")
    record.add_argument("--by", required=True)
    record.add_argument("--description", required=True)
    record.add_argument("--trains-affected", type=int, default=0)
    record.add_argument("--delay-minutes", type=int, default=0)
    record.add_argument("--police-ref")
    record.add_argument("--on")
    record.set_defaults(handler=_record)

    action = sub.add_parser("action", help="follow-up actions")
    action_sub = action.add_subparsers(dest="action_command", required=True)
    add = action_sub.add_parser("add", help="plan a follow-up action")
    add.add_argument("incident")
    add.add_argument("title")
    add.add_argument("--kind", choices=trespass.ACTION_KINDS, required=True)
    add.add_argument("--owner", required=True)
    add.add_argument("--due", required=True)
    add.add_argument("--on")
    add.set_defaults(handler=_action_add)
    for name, handler in (("done", _action_done), ("cancel", _action_cancel)):
        cmd_action = action_sub.add_parser(name, help=f"{name} an action")
        cmd_action.add_argument("action")
        cmd_action.add_argument("--on")
        cmd_action.set_defaults(handler=handler)

    close = sub.add_parser("close", help="close an incident")
    close.add_argument("incident")
    close.add_argument(
        "--status", choices=("closed", "no_further_action"), default="closed"
    )
    close.add_argument("--reason")
    close.add_argument("--on")
    close.set_defaults(handler=_close)

    listing = sub.add_parser("list", help="incidents on the book")
    listing.add_argument("--status", choices=tuple(trespass.INCIDENT_STATUSES))
    listing.add_argument("--kind", choices=trespass.INCIDENT_KINDS)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one incident with its actions")
    show.add_argument("incident")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    report = sub.add_parser("report", help="hotspots and overdue actions")
    report.add_argument("--on")
    report.add_argument("--window-days", type=int, default=trespass.DEFAULT_WINDOW_DAYS)
    report.set_defaults(handler=_report)
