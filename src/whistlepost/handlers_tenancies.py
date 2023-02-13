"""CLI handlers for station units and tenancies."""

from __future__ import annotations

import argparse
from typing import Any

from . import tenancies
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _unit_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.add_unit(
        store,
        args.actor,
        code=args.code,
        station_ref=args.station,
        name=args.name,
        kind=args.kind,
        area_sqm=args.area_sqm,
        notes=args.notes or "",
    )


def _unit_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.set_unit_status(store, args.actor, args.unit, status=args.status)


def _units(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = tenancies.list_units(store, station_ref=args.station, on=_on(args))
    return {"units": rows, "count": len(rows)}


def _reserve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.reserve_tenancy(
        store,
        args.actor,
        unit_ref=args.unit,
        tenant_ref=args.tenant,
        starts_on=parse_date(args.from_date),
        ends_on=parse_date(args.to_date),
        monthly_rent_cents=parse_money_cents(args.monthly_rent),
        deposit_cents=parse_money_cents(args.deposit) if args.deposit else 0,
        break_on=parse_date(args.break_on) if args.break_on else None,
        notes=args.notes or "",
    )


def _activate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.activate_tenancy(
        store,
        args.actor,
        args.tenancy,
        deposit_paid_cents=parse_money_cents(args.deposit_paid),
        method=args.method,
        on=_on(args),
    )


def _charge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.charge_rent(store, args.actor, args.tenancy, on=_on(args))


def _review(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.review_rent(
        store,
        args.actor,
        args.tenancy,
        new_monthly_cents=parse_money_cents(args.monthly_rent),
        from_on=parse_date(args.from_date),
    )


def _end(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.end_tenancy(
        store,
        args.actor,
        args.tenancy,
        reason=args.reason,
        dilapidations_cents=(
            parse_money_cents(args.dilapidations) if args.dilapidations else 0
        ),
        on=_on(args),
        early=args.early,
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = tenancies.list_tenancies(
        store, status=args.status, unit_ref=args.unit, on=_on(args)
    )
    return {"tenancies": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.show_tenancy(store, args.tenancy, on=_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.tenancies_due(store, on=_on(args), within_days=args.within_days)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return tenancies.tenancies_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("tenancy", help="station units and tenancies")
    sub = cmd.add_subparsers(dest="tenancy_command", required=True)

    unit = sub.add_parser("unit-add", help="a lettable unit at a station")
    unit.add_argument("code")
    unit.add_argument("--station", required=True)
    unit.add_argument("--name", required=True)
    unit.add_argument("--kind", choices=tenancies.UNIT_KINDS, required=True)
    unit.add_argument("--area-sqm", type=int, required=True)
    unit.add_argument("--notes")
    unit.set_defaults(handler=_unit_add)

    unit_status = sub.add_parser("unit-status", help="close or reopen a unit")
    unit_status.add_argument("unit")
    unit_status.add_argument("--status", choices=tenancies.UNIT_STATUSES, required=True)
    unit_status.set_defaults(handler=_unit_status)

    units = sub.add_parser("units", help="the lettable units")
    units.add_argument("--station")
    units.add_argument("--on")
    units.set_defaults(handler=_units)

    reserve = sub.add_parser("reserve", help="let a unit to a tenant")
    reserve.add_argument("unit")
    reserve.add_argument("--tenant", required=True)
    reserve.add_argument("--from", dest="from_date", required=True)
    reserve.add_argument("--to", dest="to_date", required=True)
    reserve.add_argument("--monthly-rent", required=True)
    reserve.add_argument("--deposit")
    reserve.add_argument("--break-on")
    reserve.add_argument("--notes")
    reserve.set_defaults(handler=_reserve)

    activate = sub.add_parser("activate", help="deposit paid exactly; keys handed over")
    activate.add_argument("tenancy")
    activate.add_argument("--deposit-paid", required=True)
    activate.add_argument("--method", choices=tenancies.PAYMENT_METHODS, default="bank")
    activate.add_argument("--on")
    activate.set_defaults(handler=_activate)

    charge = sub.add_parser("charge", help="invoice rent periods that have started")
    charge.add_argument("tenancy")
    charge.add_argument("--on")
    charge.set_defaults(handler=_charge)

    review = sub.add_parser("review", help="rent review for unbilled periods")
    review.add_argument("tenancy")
    review.add_argument("--monthly-rent", required=True)
    review.add_argument("--from", dest="from_date", required=True)
    review.set_defaults(handler=_review)

    end = sub.add_parser("end", help="end a tenancy and settle the deposit")
    end.add_argument("tenancy")
    end.add_argument("--reason", required=True)
    end.add_argument("--dilapidations")
    end.add_argument("--early", action="store_true", help="use the break clause")
    end.add_argument("--on")
    end.set_defaults(handler=_end)

    listing = sub.add_parser("list", help="the tenancy book")
    listing.add_argument("--status", choices=tenancies.TENANCY_STATUSES)
    listing.add_argument("--unit")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one tenancy with its rent periods")
    show.add_argument("tenancy")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="expiring, arrears, unbilled rent, vacancies")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=90)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="rent roll, arrears and occupancy")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
