"""CLI handlers for water columns and boiler-water treatment."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import water
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _ph_tenths(text: str) -> int:
    try:
        value = Decimal(text.strip()) * 10
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid pH: {text!r}") from exc
    if value != value.to_integral_value():
        raise ValidationError(f"pH is finer than a tenth: {text!r}")
    return int(value)


def _add_column(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.add_column(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        source=args.source,
        flow_litres_per_min=args.flow,
        tank_capacity_litres=args.tank_capacity or 0,
        dose_rate_ml_per_kl=args.dose_rate or 250,
    )


def _sample(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.record_sample(
        store,
        args.actor,
        args.column,
        sampled_by_ref=args.by,
        hardness_mg_l=args.hardness,
        ph_tenths=_ph_tenths(args.ph),
        chloride_mg_l=args.chloride,
        on=optional_on(args),
        note=args.note or "",
    )


def _refill(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.refill_tank(
        store,
        args.actor,
        args.column,
        litres=args.litres,
        on=optional_on(args),
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        note=args.note or "",
    )


def _deliver(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.deliver_chemical(
        store,
        args.actor,
        quantity_ml=args.quantity_ml,
        cost_cents=parse_money_cents(args.cost),
        supplier=args.supplier or "",
        on=optional_on(args),
    )


def _waste(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.waste_chemical(
        store,
        args.actor,
        quantity_ml=args.quantity_ml,
        reason=args.reason,
        on=optional_on(args),
    )


def _chemical(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.chemical_view(store)


def _fill(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.fill_locomotive(
        store,
        args.actor,
        args.column,
        locomotive_ref=args.locomotive,
        litres=args.litres,
        steaming_ref=args.steaming,
        on=optional_on(args),
        note=args.note or "",
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.set_column_status(
        store,
        args.actor,
        args.column,
        status=args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _columns(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = water.list_columns(
        store, station_ref=args.station, status=args.status, on=optional_on(args)
    )
    return {"columns": rows, "count": len(rows)}


def _column(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.show_column(store, args.column, on=optional_on(args))


def _fills(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = water.list_fills(
        store,
        locomotive_ref=args.locomotive,
        column_ref=args.column,
        from_date=parse_date(args.from_date) if args.from_date else None,
        to_date=parse_date(args.to_date) if args.to_date else None,
    )
    return {"fills": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return water.report(
        store,
        from_date=parse_date(args.from_date) if args.from_date else None,
        to_date=parse_date(args.to_date) if args.to_date else None,
        on=optional_on(args),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "water", help="water columns and boiler-water treatment"
    )
    sub = cmd.add_subparsers(dest="water_command", required=True)

    add = sub.add_parser("add-column", help="register a water column")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--station", required=True)
    add.add_argument("--source", required=True)
    add.add_argument("--flow", type=int, required=True, help="litres per minute")
    add.add_argument("--tank-capacity", type=int, help="litres (tank source)")
    add.add_argument("--dose-rate", type=int, help="ml per kilolitre")
    add.set_defaults(handler=_add_column)

    sample = sub.add_parser("sample", help="record a water sample and its verdict")
    sample.add_argument("column")
    sample.add_argument("--by", required=True)
    sample.add_argument("--hardness", type=int, required=True, help="mg/l")
    sample.add_argument("--ph", required=True)
    sample.add_argument("--chloride", type=int, required=True, help="mg/l")
    sample.add_argument("--on")
    sample.add_argument("--note")
    sample.set_defaults(handler=_sample)

    refill = sub.add_parser("refill", help="refill a column's tank")
    refill.add_argument("column")
    refill.add_argument("--litres", type=int, required=True)
    refill.add_argument("--cost")
    refill.add_argument("--on")
    refill.add_argument("--note")
    refill.set_defaults(handler=_refill)

    deliver = sub.add_parser("deliver-chemical", help="treatment chemical in")
    deliver.add_argument("--quantity-ml", type=int, required=True)
    deliver.add_argument("--cost", required=True)
    deliver.add_argument("--supplier")
    deliver.add_argument("--on")
    deliver.set_defaults(handler=_deliver)

    waste = sub.add_parser("waste-chemical", help="write chemical off")
    waste.add_argument("--quantity-ml", type=int, required=True)
    waste.add_argument("--reason", required=True)
    waste.add_argument("--on")
    waste.set_defaults(handler=_waste)

    chemical = sub.add_parser("chemical", help="treatment chemical stock")
    chemical.set_defaults(handler=_chemical)

    fill = sub.add_parser("fill", help="fill a steam locomotive, dosed")
    fill.add_argument("column")
    fill.add_argument("--locomotive", required=True)
    fill.add_argument("--litres", type=int, required=True)
    fill.add_argument("--steaming")
    fill.add_argument("--on")
    fill.add_argument("--note")
    fill.set_defaults(handler=_fill)

    status = sub.add_parser("status", help="out of service, back, decommission")
    status.add_argument("column")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    columns = sub.add_parser("columns", help="list water columns")
    columns.add_argument("--station")
    columns.add_argument("--status")
    columns.add_argument("--on")
    columns.set_defaults(handler=_columns)

    column = sub.add_parser("column", help="show one water column")
    column.add_argument("column")
    column.add_argument("--on")
    column.set_defaults(handler=_column)

    fills = sub.add_parser("fills", help="list locomotive fills")
    fills.add_argument("--locomotive")
    fills.add_argument("--column")
    fills.add_argument("--from", dest="from_date")
    fills.add_argument("--to", dest="to_date")
    fills.set_defaults(handler=_fills)

    due = sub.add_parser("due", help="samples due, failing, low tank/chemical")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="water and chemical totals")
    report.add_argument("--from", dest="from_date")
    report.add_argument("--to", dest="to_date")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
