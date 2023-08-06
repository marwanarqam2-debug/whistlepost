"""CLI handlers for the yard and shunting book."""

from __future__ import annotations

import argparse
from typing import Any

from . import yard
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_time_minutes


def _add_siding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.add_siding(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        kind=args.kind,
        capacity_m=args.capacity,
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.inspect_siding(
        store,
        args.actor,
        args.siding,
        inspector_ref=args.inspector,
        passed=not args.fail,
        on=optional_on(args),
        note=args.note or "",
    )


def _block(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.block_siding(
        store, args.actor, args.siding, reason=args.reason, on=optional_on(args)
    )


def _unblock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.unblock_siding(
        store,
        args.actor,
        args.siding,
        cleared_by_ref=args.cleared_by,
        on=optional_on(args),
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.close_siding(store, args.actor, args.siding)


def _place(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.place_stock(
        store,
        args.actor,
        args.siding,
        vehicle_ref=args.vehicle,
        locomotive_ref=args.locomotive,
        placed_by_ref=args.by,
        on=optional_on(args),
        note=args.note or "",
    )


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.plan_move(
        store,
        args.actor,
        vehicle_ref=args.vehicle,
        locomotive_ref=args.locomotive,
        to_siding_ref=args.to,
        shunter_ref=args.shunter,
        planned_on=parse_date(args.date),
        planned_min=parse_time_minutes(args.at) if args.at else 9 * 60,
        reason=args.reason or "",
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.complete_move(
        store,
        args.actor,
        args.move,
        brake_test_passed=True if args.brake_test_passed else None,
        on=optional_on(args),
        note=args.note or "",
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.cancel_move(store, args.actor, args.move, note=args.note)


def _fail(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.fail_move(store, args.actor, args.move, note=args.note)


def _sidings(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = yard.list_sidings(
        store, station_ref=args.station, status=args.status, on=optional_on(args)
    )
    return {"sidings": rows, "count": len(rows)}


def _siding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.show_siding(store, args.siding, on=optional_on(args))


def _moves(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = yard.list_moves(store, status=args.status)
    return {"moves": rows, "count": len(rows)}


def _move(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.show_move(store, args.move)


def _where(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.where_is(
        store, vehicle_ref=args.vehicle, locomotive_ref=args.locomotive
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return yard.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("yard", help="sidings, placements and shunting")
    sub = cmd.add_subparsers(dest="yard_command", required=True)

    add = sub.add_parser("add-siding", help="register a siding")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--station", required=True)
    add.add_argument("--kind", required=True)
    add.add_argument("--capacity", type=int, required=True, help="metres")
    add.set_defaults(handler=_add_siding)

    inspect = sub.add_parser("inspect", help="examine a siding (fail blocks it)")
    inspect.add_argument("siding")
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--fail", action="store_true")
    inspect.add_argument("--on")
    inspect.add_argument("--note")
    inspect.set_defaults(handler=_inspect)

    block = sub.add_parser("block", help="block a siding for other work")
    block.add_argument("siding")
    block.add_argument("--reason", required=True)
    block.add_argument("--on")
    block.set_defaults(handler=_block)

    unblock = sub.add_parser("unblock", help="reopen a blocked siding")
    unblock.add_argument("siding")
    unblock.add_argument("--cleared-by", required=True)
    unblock.add_argument("--on")
    unblock.set_defaults(handler=_unblock)

    close = sub.add_parser("close-siding", help="close an empty siding")
    close.add_argument("siding")
    close.set_defaults(handler=_close)

    place = sub.add_parser("place", help="record stock standing in a siding")
    place.add_argument("siding")
    place.add_argument("--vehicle")
    place.add_argument("--locomotive")
    place.add_argument("--by", required=True)
    place.add_argument("--on")
    place.add_argument("--note")
    place.set_defaults(handler=_place)

    plan = sub.add_parser("plan", help="plan a shunt move (no --to takes it out)")
    plan.add_argument("--vehicle")
    plan.add_argument("--locomotive")
    plan.add_argument("--to")
    plan.add_argument("--shunter", required=True)
    plan.add_argument("--date", required=True)
    plan.add_argument("--at", help="HH:MM")
    plan.add_argument("--reason")
    plan.set_defaults(handler=_plan)

    complete = sub.add_parser("complete", help="complete a planned shunt")
    complete.add_argument("move")
    complete.add_argument("--brake-test-passed", action="store_true")
    complete.add_argument("--on")
    complete.add_argument("--note")
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel a planned shunt")
    cancel.add_argument("move")
    cancel.add_argument("--note", required=True)
    cancel.set_defaults(handler=_cancel)

    fail = sub.add_parser("fail", help="record a shunt abandoned (e.g. brake test)")
    fail.add_argument("move")
    fail.add_argument("--note", required=True)
    fail.set_defaults(handler=_fail)

    sidings = sub.add_parser("sidings", help="list sidings and occupancy")
    sidings.add_argument("--station")
    sidings.add_argument("--status")
    sidings.add_argument("--on")
    sidings.set_defaults(handler=_sidings)

    siding = sub.add_parser("siding", help="show one siding")
    siding.add_argument("siding")
    siding.add_argument("--on")
    siding.set_defaults(handler=_siding)

    moves = sub.add_parser("moves", help="list shunt moves")
    moves.add_argument("--status")
    moves.set_defaults(handler=_moves)

    move = sub.add_parser("move", help="show one shunt move")
    move.add_argument("move")
    move.set_defaults(handler=_move)

    where = sub.add_parser("where", help="where a vehicle or locomotive stands")
    where.add_argument("--vehicle")
    where.add_argument("--locomotive")
    where.set_defaults(handler=_where)

    due = sub.add_parser("due", help="blocked, overdue, full, stale, unplaced")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="yard totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
