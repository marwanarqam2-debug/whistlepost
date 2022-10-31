"""CLI handlers for the block register."""

from __future__ import annotations

import argparse
from typing import Any

from . import block
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _accept(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return block.accept_train(
        store,
        args.actor,
        section_ref=args.section,
        service_ref=args.service,
        signalman_ref=args.signalman,
        accepted_min=parse_time_minutes(args.at),
        on=_on(args),
    )


def _enter(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return block.enter_section(
        store,
        args.actor,
        movement_ref=args.movement,
        entered_min=parse_time_minutes(args.at),
    )


def _clear(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return block.clear_section(
        store,
        args.actor,
        movement_ref=args.movement,
        cleared_min=parse_time_minutes(args.at),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return block.cancel_movement(
        store, args.actor, movement_ref=args.movement, reason=args.reason
    )


def _state(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return block.section_state(store, args.section)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = block.list_movements(
        store, on=_on(args), section_ref=args.section, status=args.status
    )
    return {"movements": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return block.block_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "block", help="signalman's block register for token sections"
    )
    sub = cmd.add_subparsers(dest="block_command", required=True)

    accept = sub.add_parser("accept", help="accept a train into a section")
    accept.add_argument("--section", required=True)
    accept.add_argument("--service", required=True)
    accept.add_argument("--signalman", required=True)
    accept.add_argument("--at", required=True, help="acceptance time HH:MM")
    accept.add_argument("--on", help="service date when the code repeats")
    accept.set_defaults(handler=_accept)

    enter = sub.add_parser("enter", help="train entering section")
    enter.add_argument("movement")
    enter.add_argument("--at", required=True)
    enter.set_defaults(handler=_enter)

    clear = sub.add_parser("clear", help="train out of section, token back")
    clear.add_argument("movement")
    clear.add_argument("--at", required=True)
    clear.set_defaults(handler=_clear)

    cancel = sub.add_parser("cancel", help="cancel an accepted movement")
    cancel.add_argument("movement")
    cancel.add_argument("--reason", required=True)
    cancel.set_defaults(handler=_cancel)

    state = sub.add_parser("state", help="is the section occupied, and by what")
    state.add_argument("section")
    state.set_defaults(handler=_state)

    listing = sub.add_parser("list", help="register entries")
    listing.add_argument("--on")
    listing.add_argument("--section")
    listing.add_argument("--status", choices=block.STATUSES)
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="occupations and irregularities")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
