"""CLI handlers for first aid."""

from __future__ import annotations

import argparse
from typing import Any

from . import firstaid
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _unit_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.add_unit(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        location=args.location,
        station_ref=args.station,
        serial_no=args.serial_no or "",
        pads_expires_on=parse_date(args.pads_expires) if args.pads_expires else None,
        battery_expires_on=(
            parse_date(args.battery_expires) if args.battery_expires else None
        ),
        contents_complete_on=(
            parse_date(args.contents_complete) if args.contents_complete else None
        ),
        notes=args.notes or "",
    )


def _units(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = firstaid.list_units(
        store,
        kind=args.kind,
        station_ref=args.station,
        status=args.status,
        on=optional_on(args),
    )
    return {"units": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.show_unit(store, args.unit, on=optional_on(args))


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.check_unit(
        store,
        args.actor,
        args.unit,
        checker=args.checker,
        result=args.result,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _use(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.record_use(
        store,
        args.actor,
        args.unit,
        summary=args.summary,
        shocks_delivered=args.shocks,
        items_taken=args.items_taken or "",
        on=optional_on(args),
    )


def _pads(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.replace_pads(
        store,
        args.actor,
        args.unit,
        pads_expires_on=parse_date(args.pads_expires),
        battery_expires_on=(
            parse_date(args.battery_expires) if args.battery_expires else None
        ),
        on=optional_on(args),
    )


def _restock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.restock_kit(store, args.actor, args.unit, on=optional_on(args))


def _retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.retire_unit(store, args.actor, args.unit, reason=args.reason)


def _qualification(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.record_qualification(
        store,
        args.actor,
        args.person,
        qualification=args.qualification,
        completed_on=parse_date(args.completed_on),
        expires_on=parse_date(args.expires_on) if args.expires_on else None,
    )


def _aiders(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = firstaid.list_first_aiders(
        store, on=optional_on(args), current_only=not args.all
    )
    return {"first_aiders": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.firstaid_due(
        store, on=optional_on(args), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return firstaid.firstaid_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "firstaid", help="defibrillators, kits and first aiders"
    )
    sub = cmd.add_subparsers(dest="firstaid_command", required=True)

    unit = sub.add_parser("unit-add", help="register a first-aid unit")
    unit.add_argument("code")
    unit.add_argument("--kind", choices=firstaid.UNIT_KINDS, required=True)
    unit.add_argument("--location", required=True)
    unit.add_argument("--station")
    unit.add_argument("--serial-no")
    unit.add_argument("--pads-expires")
    unit.add_argument("--battery-expires")
    unit.add_argument("--contents-complete")
    unit.add_argument("--notes")
    unit.set_defaults(handler=_unit_add)

    units = sub.add_parser("units", help="the first-aid unit register")
    units.add_argument("--kind", choices=firstaid.UNIT_KINDS)
    units.add_argument("--station")
    units.add_argument("--status", choices=firstaid.UNIT_STATUSES)
    units.add_argument("--on")
    units.set_defaults(handler=_units)

    show = sub.add_parser("show", help="one unit with checks and uses")
    show.add_argument("unit")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    check = sub.add_parser("check", help="record a unit check")
    check.add_argument("unit")
    check.add_argument("--checker", required=True)
    check.add_argument("--result", choices=firstaid.CHECK_RESULTS, required=True)
    check.add_argument("--notes")
    check.add_argument("--on")
    check.set_defaults(handler=_check)

    use = sub.add_parser("use", help="record a unit being used")
    use.add_argument("unit")
    use.add_argument("--summary", required=True)
    use.add_argument("--shocks", type=int)
    use.add_argument("--items-taken")
    use.add_argument("--on")
    use.set_defaults(handler=_use)

    pads = sub.add_parser("pads-replace", help="fit new AED pads")
    pads.add_argument("unit")
    pads.add_argument("--pads-expires", required=True)
    pads.add_argument("--battery-expires")
    pads.add_argument("--on")
    pads.set_defaults(handler=_pads)

    restock = sub.add_parser("restock", help="restock a kit after use")
    restock.add_argument("unit")
    restock.add_argument("--on")
    restock.set_defaults(handler=_restock)

    retire = sub.add_parser("retire", help="retire a unit")
    retire.add_argument("unit")
    retire.add_argument("--reason", required=True)
    retire.set_defaults(handler=_retire)

    qual = sub.add_parser("qualification", help="record a first-aid qualification")
    qual.add_argument("person")
    qual.add_argument("--qualification", choices=firstaid.QUALIFICATIONS, required=True)
    qual.add_argument("--completed-on", required=True)
    qual.add_argument("--expires-on")
    qual.set_defaults(handler=_qualification)

    aiders = sub.add_parser("aiders", help="qualified first aiders")
    aiders.add_argument("--on")
    aiders.add_argument("--all", action="store_true", help="include expired")
    aiders.set_defaults(handler=_aiders)

    due = sub.add_parser("due", help="overdue checks and expiring consumables")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=90)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="coverage, checks and uses")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
