"""CLI handlers for fire safety."""

from __future__ import annotations

import argparse
from typing import Any

from . import fire
from .handler_helpers import optional_on
from .store import Store


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.add_equipment(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        station_ref=args.station,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        location_note=args.location or "",
        capacity=args.capacity or "",
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.set_status(
        store,
        args.actor,
        args.equipment,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.record_check(
        store,
        args.actor,
        args.equipment,
        kind=args.kind,
        result=args.result,
        checked_by_ref=args.by,
        on=optional_on(args),
        note=args.note or "",
    )


def _discharge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.record_discharge(
        store,
        args.actor,
        args.equipment,
        reason=args.reason,
        reported_by_ref=args.by,
        on=optional_on(args),
        note=args.note,
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.report_defect(
        store,
        args.actor,
        args.equipment,
        severity=args.severity,
        description=args.description,
        reported_by_ref=args.by,
        on=optional_on(args),
    )


def _remedy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.remedy_defect(
        store,
        args.actor,
        args.defect,
        remedied_by_ref=args.by,
        note=args.note,
        cost_cents=args.cost_cents or 0,
        on=optional_on(args),
    )


def _drill(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.record_drill(
        store,
        args.actor,
        station_ref=args.station,
        scenario=args.scenario,
        led_by_ref=args.by,
        people_present=args.present,
        people_evacuated=args.evacuated,
        evacuation_minutes=args.minutes,
        on=optional_on(args),
        note=args.note or "",
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = fire.list_equipment(
        store,
        kind=args.kind,
        status=args.status,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"equipment": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.show_equipment(store, args.equipment, on=optional_on(args))


def _readiness(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.station_readiness(store, args.station, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return fire.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("fire", help="fire equipment, checks and drills")
    sub = cmd.add_subparsers(dest="fire_command", required=True)

    add = sub.add_parser("add", help="register fire equipment")
    add.add_argument("code")
    add.add_argument("--kind", required=True)
    add.add_argument("--station")
    add.add_argument("--locomotive")
    add.add_argument("--vehicle")
    add.add_argument("--location", help="where exactly it stands")
    add.add_argument("--capacity", help="e.g. 9l, 6kg")
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="withdraw fire equipment")
    status.add_argument("equipment")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    check = sub.add_parser("check", help="record a routine or service check")
    check.add_argument("equipment")
    check.add_argument("--kind", required=True, help="routine or service")
    check.add_argument("--result", required=True, help="pass or fail")
    check.add_argument("--by", required=True)
    check.add_argument("--on")
    check.add_argument("--note")
    check.set_defaults(handler=_check)

    discharge = sub.add_parser("discharge", help="record an extinguisher discharge")
    discharge.add_argument("equipment")
    discharge.add_argument("--reason", required=True)
    discharge.add_argument("--by", required=True)
    discharge.add_argument("--note", required=True)
    discharge.add_argument("--on")
    discharge.set_defaults(handler=_discharge)

    defect = sub.add_parser("defect", help="report a fire equipment defect")
    defect.add_argument("equipment")
    defect.add_argument("--severity", required=True)
    defect.add_argument("--description", required=True)
    defect.add_argument("--by", required=True)
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    remedy = sub.add_parser("remedy", help="close a fire defect with its remedy")
    remedy.add_argument("defect")
    remedy.add_argument("--by", required=True)
    remedy.add_argument("--note", required=True)
    remedy.add_argument("--cost-cents", type=int)
    remedy.add_argument("--on")
    remedy.set_defaults(handler=_remedy)

    drill = sub.add_parser("drill", help="record a station fire drill")
    drill.add_argument("station")
    drill.add_argument("--scenario", required=True)
    drill.add_argument("--by", required=True)
    drill.add_argument("--present", type=int, required=True)
    drill.add_argument("--evacuated", type=int, required=True)
    drill.add_argument("--minutes", type=int, required=True)
    drill.add_argument("--on")
    drill.add_argument("--note")
    drill.set_defaults(handler=_drill)

    listing = sub.add_parser("list", help="list fire equipment")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one piece of fire equipment")
    show.add_argument("equipment")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    readiness = sub.add_parser("readiness", help="is a station ready for a fire?")
    readiness.add_argument("station")
    readiness.add_argument("--on")
    readiness.set_defaults(handler=_readiness)

    due = sub.add_parser("due", help="overdue checks, defects and stations")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="fire totals, discharges and drills")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
