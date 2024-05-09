"""CLI handlers for the lamp room book."""

from __future__ import annotations

import argparse
from typing import Any

from . import lamps
from .handler_helpers import optional_on
from .store import Store


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.add_lamp(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        power=args.power,
        station_ref=args.station,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.set_status(
        store,
        args.actor,
        args.lamp,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _service(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.record_service(
        store,
        args.actor,
        args.lamp,
        by_ref=args.by,
        result=args.result,
        fuel_level_ml=args.fuel_level_ml,
        battery_percent=args.battery_percent,
        wick_trimmed=bool(args.wick_trimmed),
        on=optional_on(args),
        note=args.note or "",
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.report_defect(
        store,
        args.actor,
        args.lamp,
        severity=args.severity,
        description=args.description,
        by_ref=args.by,
        on=optional_on(args),
    )


def _remedy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.remedy_defect(
        store,
        args.actor,
        args.defect,
        by_ref=args.by,
        remedy_note=args.note,
        cost_cents=args.cost_cents or 0,
        on=optional_on(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.issue_lamp(
        store,
        args.actor,
        args.lamp,
        holder_ref=args.to,
        service_ref=args.service,
        fuel_ml=args.fuel_ml,
        on=optional_on(args),
        note=args.note or "",
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.return_lamp(
        store,
        args.actor,
        args.lamp,
        condition_in=args.condition or "good",
        on=optional_on(args),
        note=args.note or "",
    )


def _fuel_deliver(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.deliver_fuel(
        store,
        args.actor,
        args.station,
        ml=args.ml,
        by_ref=args.by,
        cost_cents=args.cost_cents or 0,
        on=optional_on(args),
        note=args.note or "",
    )


def _fuel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    if args.station:
        return lamps.fuel_report(store, args.station, on=optional_on(args))
    return lamps.fuel_report(store, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = lamps.list_lamps(
        store,
        status=args.status,
        kind=args.kind,
        power=args.power,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"lamps": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.show_lamp(store, args.lamp, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lamps.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("lamp", help="lamps, issues and paraffin stock")
    sub = cmd.add_subparsers(dest="lamp_command", required=True)

    add = sub.add_parser("add", help="register a lamp in a home lamp room")
    add.add_argument("code")
    add.add_argument(
        "--kind", required=True, help="tail, head, signal, hand or platform"
    )
    add.add_argument("--power", required=True, help="oil or electric")
    add.add_argument("--station", required=True, help="home station")
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="withdraw a lamp")
    status.add_argument("lamp")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    service = sub.add_parser("service", help="record a lamp service")
    service.add_argument("lamp")
    service.add_argument("--by", required=True)
    service.add_argument("--result", required=True, help="pass or fail")
    service.add_argument("--fuel-level-ml", type=int)
    service.add_argument("--battery-percent", type=int)
    service.add_argument("--wick-trimmed", action="store_true")
    service.add_argument("--note")
    service.add_argument("--on")
    service.set_defaults(handler=_service)

    defect = sub.add_parser("defect", help="report a defect on a lamp")
    defect.add_argument("lamp")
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

    issue = sub.add_parser("issue", help="issue a lamp to a person")
    issue.add_argument("lamp")
    issue.add_argument("--to", required=True)
    issue.add_argument("--service", help="train service code for that date")
    issue.add_argument("--fuel-ml", type=int, help="paraffin top-up drawn")
    issue.add_argument("--note")
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)

    ret = sub.add_parser("return", help="take a lamp back")
    ret.add_argument("lamp")
    ret.add_argument("--condition", help="good, damaged, empty or flat_battery")
    ret.add_argument("--note")
    ret.add_argument("--on")
    ret.set_defaults(handler=_return)

    deliver = sub.add_parser("fuel-deliver", help="paraffin delivery to a station")
    deliver.add_argument("station")
    deliver.add_argument("--ml", type=int, required=True)
    deliver.add_argument("--by", required=True)
    deliver.add_argument("--cost-cents", type=int)
    deliver.add_argument("--note")
    deliver.add_argument("--on")
    deliver.set_defaults(handler=_fuel_deliver)

    fuel = sub.add_parser("fuel", help="paraffin stock by station")
    fuel.add_argument("--station")
    fuel.add_argument("--on")
    fuel.set_defaults(handler=_fuel)

    listing = sub.add_parser("list", help="list lamps")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--power")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one lamp and its history")
    show.add_argument("lamp")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="unfit lamps, overdue defects, low stock")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="lamp totals and paraffin stock")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
