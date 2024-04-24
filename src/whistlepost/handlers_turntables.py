"""CLI handlers for the turntable book."""

from __future__ import annotations

import argparse
from typing import Any

from . import turntables
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_tonnes_kg


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.add_table(
        store,
        args.actor,
        code=args.code,
        station_ref=args.station,
        kind=args.kind or "turntable",
        drive=args.drive or "manual",
        deck_length_mm=args.deck_length_mm,
        capacity_kg=parse_tonnes_kg(args.capacity_t),
        built_year=args.built_year,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.set_status(
        store,
        args.actor,
        args.table,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.record_inspection(
        store,
        args.actor,
        args.table,
        by_ref=args.by,
        verdict=args.verdict,
        on=optional_on(args),
        note=args.note or "",
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.report_defect(
        store,
        args.actor,
        args.table,
        severity=args.severity,
        description=args.description,
        by_ref=args.by,
        on=optional_on(args),
    )


def _remedy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.remedy_defect(
        store,
        args.actor,
        args.defect,
        by_ref=args.by,
        remedy_note=args.note,
        cost_cents=args.cost_cents or 0,
        on=optional_on(args),
    )


def _lockout(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.lock_out(
        store,
        args.actor,
        args.table,
        by_ref=args.by,
        reason=args.reason,
        starts_on=optional_on(args),
        ends_on=parse_date(args.ends) if args.ends else None,
    )


def _release(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.release_lockout(
        store,
        args.actor,
        args.lockout,
        by_ref=args.by,
        on=optional_on(args),
    )


def _turn(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.turn_locomotive(
        store,
        args.actor,
        args.table,
        locomotive_ref=args.loco,
        operator_ref=args.operator,
        loco_length_mm=args.length_mm,
        wind_kmh=args.wind_kmh,
        turned_degrees=args.degrees or 180,
        from_road=args.from_road or "",
        to_road=args.to_road or "",
        on=optional_on(args),
        note=args.note or "",
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = turntables.list_tables(
        store,
        status=args.status,
        kind=args.kind,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"tables": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.show_table(store, args.table, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return turntables.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "turntable", help="turntables, traversers and turning movements"
    )
    sub = cmd.add_subparsers(dest="turntable_command", required=True)

    add = sub.add_parser("add", help="register a turntable or traverser")
    add.add_argument("code")
    add.add_argument("--station", required=True)
    add.add_argument("--kind", help="turntable or traverser")
    add.add_argument("--drive", help="manual, vacuum or electric")
    add.add_argument("--deck-length-mm", type=int, required=True)
    add.add_argument("--capacity-t", required=True)
    add.add_argument("--built-year", type=int)
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="withdraw a table")
    status.add_argument("table")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    inspect = sub.add_parser("inspect", help="record a table inspection")
    inspect.add_argument("table")
    inspect.add_argument("--by", required=True)
    inspect.add_argument(
        "--verdict", required=True, help="pass, pass_with_defects or fail"
    )
    inspect.add_argument("--note")
    inspect.add_argument("--on")
    inspect.set_defaults(handler=_inspect)

    defect = sub.add_parser("defect", help="report a defect on a table")
    defect.add_argument("table")
    defect.add_argument("--severity", required=True)
    defect.add_argument("--description", required=True)
    defect.add_argument("--by", required=True)
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    remedy = sub.add_parser("remedy", help="remedy a defect")
    remedy.add_argument("defect")
    remedy.add_argument("--by", required=True)
    remedy.add_argument("--note", required=True)
    remedy.add_argument("--cost-cents", type=int)
    remedy.add_argument("--on")
    remedy.set_defaults(handler=_remedy)

    lockout = sub.add_parser("lockout", help="lock a table out of use")
    lockout.add_argument("table")
    lockout.add_argument("--by", required=True)
    lockout.add_argument("--reason", required=True)
    lockout.add_argument("--ends", help="last locked-out day, YYYY-MM-DD")
    lockout.add_argument("--on", help="first locked-out day")
    lockout.set_defaults(handler=_lockout)

    release = sub.add_parser("release", help="release a lockout")
    release.add_argument("lockout")
    release.add_argument("--by", required=True)
    release.add_argument("--on")
    release.set_defaults(handler=_release)

    turn = sub.add_parser("turn", help="turn a locomotive on a table")
    turn.add_argument("table")
    turn.add_argument("--loco", required=True)
    turn.add_argument("--operator", required=True)
    turn.add_argument(
        "--length-mm",
        type=int,
        required=True,
        help="locomotive length as presented, with or without tender",
    )
    turn.add_argument("--wind-kmh", type=int)
    turn.add_argument("--degrees", type=int)
    turn.add_argument("--from-road")
    turn.add_argument("--to-road")
    turn.add_argument("--note")
    turn.add_argument("--on")
    turn.set_defaults(handler=_turn)

    listing = sub.add_parser("list", help="list turntables")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one table and its history")
    show.add_argument("table")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="unfit tables, inspections due, lockouts")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="turntable totals and movements")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
