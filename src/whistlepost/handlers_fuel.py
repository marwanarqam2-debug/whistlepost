"""CLI handlers for coal, diesel and water stocks."""

from __future__ import annotations

import argparse
from typing import Any

from . import fuel
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _configure(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "stock": fuel.configure_stock(
            store,
            args.actor,
            station=args.station,
            commodity=args.commodity,
            capacity=args.capacity,
            reorder_level=args.reorder_level,
            opening_quantity=args.opening,
            unit_cost_cents=parse_money_cents(args.unit_cost) if args.unit_cost else 0,
        )
    }


def _delivery(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "movement": fuel.record_delivery(
            store,
            args.actor,
            station=args.station,
            commodity=args.commodity,
            quantity=args.quantity,
            unit_cost_cents=parse_money_cents(args.unit_cost) if args.unit_cost else 0,
            on=_on(args),
            note=args.note or "",
        )
    }


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "movement": fuel.record_issue(
            store,
            args.actor,
            station=args.station,
            commodity=args.commodity,
            quantity=args.quantity,
            locomotive=args.locomotive,
            service=args.service,
            on=_on(args),
            note=args.note or "",
        )
    }


def _adjust(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "movement": fuel.record_adjustment(
            store,
            args.actor,
            station=args.station,
            commodity=args.commodity,
            delta=args.delta,
            reason=args.reason,
            on=_on(args),
        )
    }


def _stock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "stocks": fuel.list_stocks(store, low_only=args.low, commodity=args.commodity)
    }


def _movements(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "movements": fuel.list_movements(
            store,
            commodity=args.commodity,
            locomotive=args.locomotive,
            limit=args.limit,
        )
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "fuel": fuel.fuel_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("fuel", help="coal, diesel and water stocks")
    sub = cmd.add_subparsers(dest="fuel_command", required=True)

    configure = sub.add_parser("configure", help="create or resize a station stock")
    configure.add_argument("station")
    configure.add_argument("commodity", choices=fuel.COMMODITIES)
    configure.add_argument("--capacity", type=int, required=True)
    configure.add_argument("--reorder-level", type=int, default=0)
    configure.add_argument("--opening", type=int, default=0)
    configure.add_argument("--unit-cost", help="cost per kg/litre e.g. 0.35")
    configure.set_defaults(handler=_configure)

    delivery = sub.add_parser("delivery", help="record a delivery into stock")
    delivery.add_argument("station")
    delivery.add_argument("commodity", choices=fuel.COMMODITIES)
    delivery.add_argument("quantity", type=int)
    delivery.add_argument("--unit-cost", help="cost per kg/litre e.g. 0.35")
    delivery.add_argument("--on", help="date YYYY-MM-DD")
    delivery.add_argument("--note")
    delivery.set_defaults(handler=_delivery)

    issue = sub.add_parser("issue", help="issue fuel/water to a locomotive")
    issue.add_argument("station")
    issue.add_argument("commodity", choices=fuel.COMMODITIES)
    issue.add_argument("quantity", type=int)
    issue.add_argument("--locomotive", required=True)
    issue.add_argument("--service", help="service code it fuelled")
    issue.add_argument("--on", help="date YYYY-MM-DD")
    issue.add_argument("--note")
    issue.set_defaults(handler=_issue)

    adjust = sub.add_parser("adjust", help="stocktake correction (signed)")
    adjust.add_argument("station")
    adjust.add_argument("commodity", choices=fuel.COMMODITIES)
    adjust.add_argument("delta", type=int)
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--on", help="date YYYY-MM-DD")
    adjust.set_defaults(handler=_adjust)

    stock = sub.add_parser("stock", help="current stocks")
    stock.add_argument("--commodity", choices=fuel.COMMODITIES)
    stock.add_argument("--low", action="store_true", help="only at/below reorder")
    stock.set_defaults(handler=_stock)

    movements = sub.add_parser("movements", help="recent movements")
    movements.add_argument("--commodity", choices=fuel.COMMODITIES)
    movements.add_argument("--locomotive")
    movements.add_argument("--limit", type=int, default=100)
    movements.set_defaults(handler=_movements)

    report = sub.add_parser("report", help="deliveries, issues, consumption")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
