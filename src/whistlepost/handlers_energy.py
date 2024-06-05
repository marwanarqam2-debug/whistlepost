"""CLI handlers for utilities, generation and carbon."""

from __future__ import annotations

import argparse
from typing import Any

from . import energy
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _meter_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.add_meter(
        store,
        args.actor,
        station_ref=args.station,
        utility=args.utility,
        serial=args.serial,
        tariff_cents_per_unit=parse_money_cents(args.tariff),
        standing_charge_cents_per_day=(
            parse_money_cents(args.standing_charge) if args.standing_charge else 0
        ),
        unit=args.unit,
        dial_digits=args.dial_digits,
        is_submeter=bool(args.submeter),
        parent_ref=args.parent,
        installed_on=parse_date(args.installed_on) if args.installed_on else None,
        on=optional_on(args),
    )


def _meter_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.set_meter_status(
        store,
        args.actor,
        args.meter,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _meter_tariff(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.update_meter_tariff(
        store,
        args.actor,
        args.meter,
        tariff_cents_per_unit=parse_money_cents(args.tariff),
        standing_charge_cents_per_day=parse_money_cents(args.standing_charge),
        on=optional_on(args),
    )


def _meter_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.list_meters(
        store, utility=args.utility, status=args.status, station_ref=args.station
    )
    return {"meters": rows, "count": len(rows)}


def _meter_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.show_meter(store, args.meter, on=optional_on(args))


def _reading_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.record_reading(
        store,
        args.actor,
        args.meter,
        read_on=parse_date(args.read_on),
        value_units=args.value,
        estimated=bool(args.estimated),
        on=optional_on(args),
    )


def _reading_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.list_readings(
        store,
        args.meter,
        from_on=parse_date(args.from_on) if args.from_on else None,
        to_on=parse_date(args.to_on) if args.to_on else None,
    )
    return {"readings": rows, "count": len(rows)}


def _bill_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.record_bill(
        store,
        args.actor,
        args.meter,
        period_from=parse_date(args.from_on),
        period_to=parse_date(args.to_on),
        due_on=parse_date(args.due),
        units_billed=args.units,
        amount_cents=parse_money_cents(args.amount),
        on=optional_on(args),
    )


def _bill_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.set_bill_status(
        store,
        args.actor,
        args.bill,
        args.status,
        explanation=args.explanation or "",
        paid_amount_cents=(
            parse_money_cents(args.paid_amount) if args.paid_amount else None
        ),
        on=optional_on(args),
    )


def _bill_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.list_bills(
        store,
        status=args.status,
        meter_ref=args.meter,
        overdue_only=bool(args.overdue),
        on=optional_on(args),
    )
    return {"bills": rows, "count": len(rows)}


def _bill_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.show_bill(store, args.bill, on=optional_on(args))


def _array_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.add_array(
        store,
        args.actor,
        station_ref=args.station,
        name=args.name,
        capacity_watts=args.capacity_watts,
        installed_on=parse_date(args.installed_on),
        export_percent=args.export_percent,
        export_rate_cents_per_kwh=parse_money_cents(args.export_rate),
        on=optional_on(args),
    )


def _array_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.set_array_status(
        store,
        args.actor,
        args.array,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _array_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.list_arrays(store, status=args.status, station_ref=args.station)
    return {"arrays": rows, "count": len(rows)}


def _array_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.show_array(store, args.array, on=optional_on(args))


def _generation_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.record_generation(
        store,
        args.actor,
        args.array,
        read_on=parse_date(args.read_on),
        cumulative_kwh=args.cumulative,
        on=optional_on(args),
    )


def _factor_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.add_carbon_factor(
        store,
        args.actor,
        utility=args.utility,
        grams_per_unit=args.grams,
        effective_from=parse_date(args.effective_from),
        source=args.source or "",
    )


def _factor_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.list_carbon_factors(store, utility=args.utility)
    return {"carbon_factors": rows, "count": len(rows)}


def _carbon_report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.carbon_report(
        store,
        from_on=parse_date(args.from_on),
        to_on=parse_date(args.to_on),
        operating_days=args.operating_days,
    )


def _project_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.add_project(
        store,
        args.actor,
        station_ref=args.station,
        utility=args.utility,
        kind=args.kind,
        title=args.title,
        cost_cents=parse_money_cents(args.cost),
        expected_annual_saving_units=args.saving_units,
        expected_annual_saving_cents=parse_money_cents(args.saving),
        meter_ref=args.meter,
    )


def _project_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.set_project_status(
        store,
        args.actor,
        args.project,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _project_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.list_projects(
        store, status=args.status, station_ref=args.station, utility=args.utility
    )
    return {"projects": rows, "count": len(rows)}


def _project_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.show_project(store, args.project)


def _anomalies(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = energy.detect_anomalies(
        store, on=optional_on(args), station_ref=args.station
    )
    return {"anomalies": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return energy.report(
        store,
        from_on=parse_date(args.from_on) if args.from_on else None,
        to_on=parse_date(args.to_on) if args.to_on else None,
        on=optional_on(args),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "energy", help="utility meters, bills, solar generation and carbon"
    )
    sub = cmd.add_subparsers(dest="energy_command", required=True)

    add = sub.add_parser("meter-add", help="add a utility supply point/meter")
    add.add_argument("--station", required=True)
    add.add_argument("--utility", required=True, help="electricity, gas or water")
    add.add_argument("--serial", required=True, help="meter serial number")
    add.add_argument("--tariff", required=True, help="per unit, e.g. 0.30")
    add.add_argument("--standing-charge", help="per day, e.g. 0.50")
    add.add_argument("--unit", help="kwh or m3 (derived from utility)")
    add.add_argument("--dial-digits", type=int, help="dial digits, for rollover")
    add.add_argument("--submeter", action="store_true")
    add.add_argument("--parent", help="main meter this submeter sits behind")
    add.add_argument("--installed-on")
    add.add_argument("--on")
    add.set_defaults(handler=_meter_add)

    status = sub.add_parser("meter-status", help="retire or revive a meter")
    status.add_argument("meter")
    status.add_argument("status", help="active or retired")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_meter_status)

    tariff = sub.add_parser("meter-tariff", help="new tariff for future readings")
    tariff.add_argument("meter")
    tariff.add_argument("--tariff", required=True, help="per unit, e.g. 0.32")
    tariff.add_argument("--standing-charge", required=True, help="per day")
    tariff.add_argument("--on")
    tariff.set_defaults(handler=_meter_tariff)

    listing = sub.add_parser("meter-list", help="list meters")
    listing.add_argument("--utility")
    listing.add_argument("--status")
    listing.add_argument("--station")
    listing.set_defaults(handler=_meter_list)

    show = sub.add_parser("meter-show", help="show a meter, readings and bills")
    show.add_argument("meter")
    show.add_argument("--on")
    show.set_defaults(handler=_meter_show)

    reading = sub.add_parser("reading-add", help="record a cumulative reading")
    reading.add_argument("meter")
    reading.add_argument("--read-on", required=True)
    reading.add_argument("--value", type=int, required=True, help="dial value")
    reading.add_argument("--estimated", action="store_true")
    reading.add_argument("--on")
    reading.set_defaults(handler=_reading_add)

    readings = sub.add_parser("reading-list", help="list a meter's readings")
    readings.add_argument("meter")
    readings.add_argument("--from", dest="from_on")
    readings.add_argument("--to", dest="to_on")
    readings.set_defaults(handler=_reading_list)

    bill = sub.add_parser("bill-add", help="record a supplier bill")
    bill.add_argument("meter")
    bill.add_argument("--from", dest="from_on", required=True)
    bill.add_argument("--to", dest="to_on", required=True)
    bill.add_argument("--due", required=True)
    bill.add_argument("--units", type=int, required=True)
    bill.add_argument("--amount", required=True, help="e.g. 123.45")
    bill.add_argument("--on")
    bill.set_defaults(handler=_bill_add)

    bstatus = sub.add_parser("bill-status", help="query or pay a bill")
    bstatus.add_argument("bill")
    bstatus.add_argument("status", help="issued, queried or paid")
    bstatus.add_argument("--explanation", help="variance/payment explanation")
    bstatus.add_argument("--paid-amount", help="if not the billed amount")
    bstatus.add_argument("--on")
    bstatus.set_defaults(handler=_bill_status)

    blist = sub.add_parser("bill-list", help="list bills")
    blist.add_argument("--status")
    blist.add_argument("--meter")
    blist.add_argument("--overdue", action="store_true")
    blist.add_argument("--on")
    blist.set_defaults(handler=_bill_list)

    bshow = sub.add_parser("bill-show", help="show a bill and its reconciliation")
    bshow.add_argument("bill")
    bshow.add_argument("--on")
    bshow.set_defaults(handler=_bill_show)

    array = sub.add_parser("array-add", help="add a solar/generation array")
    array.add_argument("--station", required=True)
    array.add_argument("--name", required=True)
    array.add_argument("--capacity-watts", type=int, required=True)
    array.add_argument("--installed-on", required=True)
    array.add_argument("--export-percent", type=int, required=True)
    array.add_argument("--export-rate", required=True, help="per kWh, e.g. 0.15")
    array.add_argument("--on")
    array.set_defaults(handler=_array_add)

    astatus = sub.add_parser("array-status", help="retire or revive an array")
    astatus.add_argument("array")
    astatus.add_argument("status", help="active or retired")
    astatus.add_argument("--reason")
    astatus.add_argument("--on")
    astatus.set_defaults(handler=_array_status)

    alist = sub.add_parser("array-list", help="list generation arrays")
    alist.add_argument("--status")
    alist.add_argument("--station")
    alist.set_defaults(handler=_array_list)

    ashow = sub.add_parser("array-show", help="show an array and its generation")
    ashow.add_argument("array")
    ashow.add_argument("--on")
    ashow.set_defaults(handler=_array_show)

    generation = sub.add_parser(
        "generation-add", help="record a cumulative generation reading"
    )
    generation.add_argument("array")
    generation.add_argument("--read-on", required=True)
    generation.add_argument("--cumulative", type=int, required=True, help="kWh")
    generation.add_argument("--on")
    generation.set_defaults(handler=_generation_add)

    factor = sub.add_parser("carbon-factor-add", help="add a carbon factor")
    factor.add_argument("--utility", required=True)
    factor.add_argument("--grams", type=int, required=True, help="g CO2e per unit")
    factor.add_argument("--effective-from", required=True)
    factor.add_argument("--source")
    factor.set_defaults(handler=_factor_add)

    flist = sub.add_parser("carbon-factor-list", help="list carbon factors")
    flist.add_argument("--utility")
    flist.set_defaults(handler=_factor_list)

    carbon = sub.add_parser("carbon-report", help="carbon for a period")
    carbon.add_argument("--from", dest="from_on", required=True)
    carbon.add_argument("--to", dest="to_on", required=True)
    carbon.add_argument("--operating-days", type=int)
    carbon.set_defaults(handler=_carbon_report)

    project = sub.add_parser("project-add", help="propose an efficiency project")
    project.add_argument("--station", required=True)
    project.add_argument("--utility", required=True)
    project.add_argument(
        "--kind", required=True, help="led, insulation, heat_pump or draught"
    )
    project.add_argument("--title", required=True)
    project.add_argument("--cost", required=True, help="e.g. 2500.00")
    project.add_argument(
        "--saving-units",
        type=int,
        required=True,
        help="expected annual saving in units",
    )
    project.add_argument(
        "--saving", required=True, help="expected annual saving, e.g. 400.00"
    )
    project.add_argument("--meter", help="meter savings verify against")
    project.set_defaults(handler=_project_add)

    pstatus = sub.add_parser("project-status", help="move a project on")
    pstatus.add_argument("project")
    pstatus.add_argument("status", help="proposed, approved, installed or verified")
    pstatus.add_argument("--reason")
    pstatus.add_argument("--on")
    pstatus.set_defaults(handler=_project_status)

    plist = sub.add_parser("project-list", help="list efficiency projects")
    plist.add_argument("--status")
    plist.add_argument("--station")
    plist.add_argument("--utility")
    plist.set_defaults(handler=_project_list)

    pshow = sub.add_parser("project-show", help="show a project and payback")
    pshow.add_argument("project")
    pshow.set_defaults(handler=_project_show)

    anomalies = sub.add_parser("anomalies", help="consumption spikes")
    anomalies.add_argument("--station")
    anomalies.add_argument("--on")
    anomalies.set_defaults(handler=_anomalies)

    due = sub.add_parser(
        "due", help="overdue bills, stale meters, spikes, underperformance"
    )
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="consumption, generation, carbon")
    report.add_argument("--from", dest="from_on")
    report.add_argument("--to", dest="to_on")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
